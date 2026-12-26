"""
GameCue (was Twitch Game Changer)
Automatically switches your Twitch and Kick category to the game you're playing.

v2 is pure Python standard library (no requests / psutil / pystray / Pillow /
cryptography), so the app is smaller, starts faster and uses less RAM and CPU
while it sits in the tray all day.
"""
import base64
import collections
import ctypes
import hashlib
import json
import math
import os
import queue
import re
import socket
import struct
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, font as tkfont


try:
    from icons import ICONS
except Exception:  # logos are optional, the UI still works without them
    ICONS = {}

IS_WIN = sys.platform == "win32"
if IS_WIN:
    import winreg
    from ctypes import wintypes

# ----------------------------------------------------------------------------
# App constants
# ----------------------------------------------------------------------------
APP_NAME = "GameCue"   # the repo, exe, installer file and data folder keep the old name, so updates and sign-ins still work
APP_VERSION = "1.0"
ICON_FILE = "Gamecue.ico"   # made from Gamecue.png
GITHUB_REPO = "abdullah-alk/gamecue"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"
INSTALLER_ASSET = "GameCueInstaller.exe"            # the only file the updater will ever run
OLD_APP_ASSET = "TwitchGameChangerInstaller.exe"    # releases of Twitch Game Changer (up to 2.0.2), in the same repo
SUMS_ASSET = "SHA256SUMS.txt"                        # published next to it by the release workflow
FEEDBACK_URL = "https://www.instagram.com/m84t1/"
STARTUP_MODE = "--startup" in sys.argv
INSTANCE_PORT = 47615

JUST_CHATTING = ("509658", "Just Chatting")
GAMES_DEMOS = ("66082", "Games + Demos")

if IS_WIN:
    APP_DIR = Path(os.getenv("APPDATA") or Path.home()) / "TwitchGameChanger"
else:
    APP_DIR = Path.home() / ".config" / "TwitchGameChanger"
APP_DIR.mkdir(parents=True, exist_ok=True)
TWITCH_FILE = APP_DIR / "twitch_config.json"
EXCLUDED_FILE = APP_DIR / "excluded_games.json"
GAMES_FILE = APP_DIR / "games_cache.json"
SETTINGS_FILE = APP_DIR / "settings.json"
CATEGORY_CACHE_FILE = APP_DIR / "category_cache.json"
PROFILES_FILE = APP_DIR / "game_profiles.json"
UPDATE_CHECK_FILE = APP_DIR / "last_update_check.json"
TITLE_FILE = APP_DIR / "title_before_game.json"   # your title from before a game's profile changed it
KICK_FILE = APP_DIR / "kick_config.json"
KICK_CATEGORY_CACHE_FILE = APP_DIR / "kick_category_cache.json"
KICK_TITLE_FILE = APP_DIR / "kick_title_before_game.json"
ART_DIR = APP_DIR / "art"


def resource_path(name):
    """Find a bundled file (PyInstaller, install dir or source dir)."""
    bases = [getattr(sys, "_MEIPASS", None), os.path.dirname(sys.executable),
             os.path.dirname(os.path.abspath(__file__)), os.getcwd()]
    for b in bases:
        if b and os.path.exists(os.path.join(b, name)):
            return os.path.join(b, name)
    return None


# ----------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------
def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, data):
    try:
        tmp = Path(str(path) + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
    except Exception:
        pass


def read_text(path):
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "ignore")
    return raw.decode("utf-8-sig", "ignore")


def listdir(path):
    try:
        return os.listdir(path)
    except OSError:
        return []


def npath(p):
    return os.path.normcase(os.path.normpath(p))


_TRADEMARKS = re.compile(r"[\u2122\u00ae\u00a9]")


def clean_name(name):
    return re.sub(r"\s+", " ", _TRADEMARKS.sub("", name or "")).strip()


def name_key(name):
    return re.sub(r"[^a-z0-9]+", "", clean_name(name).lower())


TOKEN_HOSTS = {"id.twitch.tv", "api.twitch.tv", "id.kick.com", "api.kick.com"}


def http(method, url, params=None, data=None, json_body=None, headers=None, timeout=10):
    """Tiny urllib wrapper. Returns (status, parsed_json_or_None). status 0 = network error."""
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        return 0, None  # never talk plain http
    if headers and "Authorization" in headers and parts.hostname not in TOKEN_HOSTS:
        return 0, None  # a sign-in token is only ever sent to Twitch or Kick
    hdrs = {"User-Agent": f"TwitchGameChanger/{APP_VERSION}", "Accept": "application/json"}
    hdrs.update(headers or {})
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode()
        hdrs["Content-Type"] = "application/json"
    elif data is not None:
        body = urllib.parse.urlencode(data).encode()
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, (e.read() or b"")
    except Exception:
        return 0, None
    try:
        return status, (json.loads(raw) if raw else None)
    except ValueError:
        return status, None


def unix_time(iso):
    """'2026-12-24T10:00:00Z' as a Unix time, 0 if it isn't one."""
    import calendar
    try:
        return max(0, calendar.timegm(time.strptime((iso or "")[:19], "%Y-%m-%dT%H:%M:%S")))
    except ValueError:
        return 0


# ----------------------------------------------------------------------------
# Token protection (Windows DPAPI - tied to your Windows account)
# ----------------------------------------------------------------------------
if IS_WIN:
    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32")
    _kernel32 = ctypes.WinDLL("kernel32")
    _crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_BLOB),
                                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_BLOB)]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_BLOB), ctypes.c_void_p, ctypes.POINTER(_BLOB),
                                            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_BLOB)]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _blob(data):
        buf = ctypes.create_string_buffer(data, len(data))
        return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _dpapi(data, encrypt, entropy=None):
        blob_in, _keep = _blob(data)
        ent, _keep2 = _blob(entropy) if entropy else (None, None)
        blob_out = _BLOB()
        fn = _crypt32.CryptProtectData if encrypt else _crypt32.CryptUnprotectData
        if not fn(ctypes.byref(blob_in), None, ctypes.byref(ent) if ent else None, None, None, 0x01,
                  ctypes.byref(blob_out)):
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            _kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


# Extra secret mixed into the encryption, so other programs running as you can't
# simply ask Windows to decrypt the token without knowing it belongs to this app.
DPAPI_ENTROPY = b"TwitchGameChanger/token/v2"


def protect(text):
    if not text:
        return None
    if IS_WIN:
        try:
            out = _dpapi(text.encode(), True, DPAPI_ENTROPY)
            if out:
                return "dpapi2:" + base64.b64encode(out).decode()
        except Exception:
            pass
    return "b64:" + base64.b64encode(text.encode()).decode()


def unprotect(value):
    if not value:
        return None
    try:
        if value.startswith("dpapi2:"):
            out = _dpapi(base64.b64decode(value[7:]), False, DPAPI_ENTROPY) if IS_WIN else None
            return out.decode() if out else None
        if value.startswith("dpapi:"):
            out = _dpapi(base64.b64decode(value[6:]), False) if IS_WIN else None
            return out.decode() if out else None
        if value.startswith("b64:"):
            return base64.b64decode(value[4:]).decode()
    except Exception:
        return None
    return _legacy_decrypt(value)


def _legacy_decrypt(value):
    """Read tokens saved by v1.x so upgrading users stay signed in when possible."""
    import hashlib
    import platform
    import uuid
    key = hashlib.sha256((str(uuid.getnode()) + platform.node()).encode()).digest()
    try:
        from cryptography.fernet import Fernet  # only present if the user has it installed
        return Fernet(base64.urlsafe_b64encode(key)).decrypt(value.encode()).decode()
    except Exception:
        pass
    try:
        enc = base64.b64decode(value.encode())
        dec = bytes(b ^ key[i % len(key)] for i, b in enumerate(enc)).decode()
        if dec.isalnum():
            return dec
    except Exception:
        pass
    return value if value.isalnum() else None


# ----------------------------------------------------------------------------
# Game model
# ----------------------------------------------------------------------------
class Game:
    __slots__ = ("name", "platforms", "dirs", "exes", "manual")

    def __init__(self, name, platforms=None, dirs=None, exes=None, manual=False):
        self.name = name
        self.platforms = list(platforms or [])
        self.dirs = list(dirs or [])
        self.exes = list(exes or [])
        self.manual = manual

    def add(self, platform=None, d=None, exe=None):
        if platform and platform not in self.platforms:
            self.platforms.append(platform)
        if d and npath(d) not in {npath(x) for x in self.dirs}:
            self.dirs.append(d)
        if exe and npath(exe) not in {npath(x) for x in self.exes}:
            self.exes.append(exe)

    def to_dict(self):
        return {"name": self.name, "platforms": self.platforms, "dirs": self.dirs,
                "exes": self.exes, "manual": self.manual}

    @classmethod
    def from_dict(cls, d):
        if "platforms" in d:  # v2 format
            return cls(d["name"], d.get("platforms"), d.get("dirs"), d.get("exes"), d.get("manual", False))
        # v1 format: name/path/platform/exe_path/alt_paths
        g = cls(d.get("name", "?"), manual=d.get("platform") == "Other")
        for p in (d.get("platform") or "Other").split(" + "):
            g.add(platform=p.strip())
        for p in [d.get("path")] + list(d.get("alt_paths") or []):
            if p and p.lower().endswith(".exe"):
                g.add(exe=p)
            elif p:
                g.add(d=p)
        if d.get("exe_path"):
            g.add(exe=d["exe_path"])
        g.dirs = [x for x in g.dirs if is_specific_dir(x)]
        return g


def load_games():
    data = read_json(GAMES_FILE, None)
    if data is None:
        return None
    items = data.get("games", []) if isinstance(data, dict) else data
    games = {}
    for d in items:
        try:
            g = Game.from_dict(d)
        except Exception:
            continue
        if name_key(g.name) in LAUNCHER_ONLY:
            g.dirs, g.exes = [], []
        g.name = current_name(g.name)  # a renamed game keeps its folders, just gets today's name
        k = name_key(g.name)
        if k in games:
            for d_ in g.dirs:
                games[k].add(d=d_)
            for e in g.exes:
                games[k].add(exe=e)
            for p_ in g.platforms:
                games[k].add(platform=p_)
        else:
            games[k] = g
    return list(games.values())


def save_games(games):
    write_json(GAMES_FILE, {"version": 2, "games": [g.to_dict() for g in games]})


# Folders that are too broad to treat as "this folder = this game"
BROAD_DIRS = {"program files", "program files (x86)", "windows", "users", "games", "steamlibrary",
              "steam", "steamapps", "common", "epic games", "xboxgames", "riot games", "gog galaxy",
              "gog games", "programdata", "ea games", "ubisoft", "ubisoft game launcher", "battle.net",
              "windowsapps", "appdata", "desktop", "downloads", "documents"}


def is_specific_dir(d):
    try:
        parts = Path(d).parts
    except Exception:
        return False
    if len(parts) < 2 or parts[-1].lower() in BROAD_DIRS:
        return False
    if npath(d) in (npath(str(Path.home())), npath(os.environ.get("WINDIR", r"C:\Windows"))):
        return False
    return True


# Popular games detected by their process name even if they were never scanned.
KNOWN_EXES = {
    "marvel-win64-shipping.exe": "Marvel Rivals",
    "marvelrivals-win64-shipping.exe": "Marvel Rivals",
    "valorant-win64-shipping.exe": "VALORANT",
    "fortniteclient-win64-shipping.exe": "Fortnite",
    "league of legends.exe": "League of Legends",
    "cs2.exe": "Counter-Strike",
    "dota2.exe": "Dota 2",
    "r5apex.exe": "Apex Legends",
    "r5apex_dx12.exe": "Apex Legends",
    "overwatch.exe": "Overwatch",
    "gta5.exe": "Grand Theft Auto V",
    "gta5_enhanced.exe": "Grand Theft Auto V",
    "rdr2.exe": "Red Dead Redemption 2",
    "rocketleague.exe": "Rocket League",
    "robloxplayerbeta.exe": "Roblox",
    "minecraft.windows.exe": "Minecraft",
    "eldenring.exe": "ELDEN RING",
    "nightreign.exe": "ELDEN RING NIGHTREIGN",
    "destiny2.exe": "Destiny 2",
    "tslgame.exe": "PUBG: BATTLEGROUNDS",
    "rainbowsix.exe": "Tom Clancy's Rainbow Six Siege",
    "rainbowsix_vulkan.exe": "Tom Clancy's Rainbow Six Siege",
    "project8.exe": "Deadlock",
    "wow.exe": "World of Warcraft",
    "hearthstone.exe": "Hearthstone",
    "diablo iv.exe": "Diablo IV",
    "sc2_x64.exe": "StarCraft II",
    "cyberpunk2077.exe": "Cyberpunk 2077",
    "witcher3.exe": "The Witcher 3: Wild Hunt",
    "rustclient.exe": "Rust",
    "deadbydaylight-win64-shipping.exe": "Dead by Daylight",
    "escapefromtarkov.exe": "Escape from Tarkov",
    "bg3.exe": "Baldur's Gate 3",
    "bg3_dx11.exe": "Baldur's Gate 3",
    "helldivers2.exe": "HELLDIVERS 2",
    "palworld-win64-shipping.exe": "Palworld",
    "genshinimpact.exe": "Genshin Impact",
    "starrail.exe": "Honkai: Star Rail",
    "zenlesszonezero.exe": "Zenless Zone Zero",
    "warframe.x64.exe": "Warframe",
    "fallguys_client_game.exe": "Fall Guys",
    "among us.exe": "Among Us",
    "phasmophobia.exe": "Phasmophobia",
    "lethal company.exe": "Lethal Company",
    "terraria.exe": "Terraria",
    "stardew valley.exe": "Stardew Valley",
    "lostark.exe": "Lost Ark",
    "huntgame.exe": "Hunt: Showdown 1896",
    "sotgame.exe": "Sea of Thieves",
    "osu!.exe": "osu!",
    "vrchat.exe": "VRChat",
    "narakabladepoint.exe": "NARAKA: BLADEPOINT",
    "monsterhunterwilds.exe": "Monster Hunter Wilds",
    "brawlhalla.exe": "Brawlhalla",
    "eurotrucks2.exe": "Euro Truck Simulator 2",
}

# Games that were officially renamed: old name_key -> today's name. Saved libraries, hidden
# games and profiles under the old name are moved over when they load.
GAME_RENAMES = {
    "overwatch2": "Overwatch",  # Blizzard dropped the "2" in February 2026
    # Java and Bedrock are one game (and one Twitch category): both editions show up as "Minecraft"
    "minecraftlauncher": "Minecraft",
    "minecraftjavaedition": "Minecraft",
    "minecraftbedrockedition": "Minecraft",
    "minecraftjavabedrockedition": "Minecraft",
    "minecraftjavabedrockeditionforpc": "Minecraft",
    "minecraftforwindows": "Minecraft",
    "minecraftwindows10edition": "Minecraft",
    "minecraftforwindows10": "Minecraft",
}
# Launchers that a scan lists as a game: they still put the game in your library, but their own
# folders never count as playing it (Minecraft itself is found by its game window and exe).
LAUNCHER_ONLY = {"minecraftlauncher"}
# Older names a game may still be listed under on Twitch or Steam (name_key -> names). These are
# tried after the real name; they're the same game, not a sequel, so the sequel rule doesn't apply.
ALSO_KNOWN_AS = {
    "overwatch": ["Overwatch 2"],
}


def current_name(name):
    return GAME_RENAMES.get(name_key(name), name)


def known_names(name):
    return [name] + [n for n in ALSO_KNOWN_AS.get(name_key(name), []) if name_key(n) != name_key(name)]


def same_game(name, candidate):
    """Is `candidate` (a Twitch category / Steam listing) this game, under its name or an older one?"""
    return any(category_matches(n, candidate) for n in known_names(name))


# Twitch uses a different name for some games
CATEGORY_ALIASES = {
    "counter-strike 2": "Counter-Strike",
    "counter-strike: global offensive": "Counter-Strike",
    "little nightmares enhanced edition": "Little Nightmares II Enhanced Edition",
    "pubg": "PUBG: BATTLEGROUNDS",
}

# Extra words that only name an edition of the same game. Anything else (a sequel number,
# a subtitle, "Remastered"...) means a different Twitch category.
_EDITION_SUFFIX = re.compile(
    r"^(?:the )?(?:(?:digital )?(?:definitive|deluxe|complete|enhanced|ultimate|gold|standard|premium|special|"
    r"anniversary|collectors|legendary|launch|game of the year|goty|steam|windows|pc|java|bedrock) edition|"
    r"goty|game of the year|directors cut)$")
FALLBACK_TTL = 3 * 24 * 3600  # look "Games + Demos" games up again after 3 days
MATCH_VERSION = 2             # bump when matching gets smarter: "Games + Demos" answers are asked again


_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "xi": "11", "xii": "12",
          "xiii": "13", "xiv": "14", "xv": "15", "xvi": "16"}   # not "i", "v" or "x": those are often words or letters


def _words(name):
    """Comparable words: accents dropped, "&" is "and", Roman numerals are numbers
    ("Slay the Spire 2" and "Slay the Spire II" give the same words)."""
    s = unicodedata.normalize("NFKD", clean_name(name)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"['\u2019`]", "", s.replace("&", " and "))
    return [_ROMAN.get(w, w) for w in re.sub(r"[^a-z0-9]+", " ", s).split()]


def numeral_variant(name):
    """The same name with its numbers written the other way ("Spire 2" <-> "Spire II"), or None."""
    arabic = {v: k.upper() for k, v in _ROMAN.items()}
    out, changed = [], False
    for tok in re.split(r"(\s+)", name):
        low = tok.lower()
        if low in _ROMAN:
            tok, changed = _ROMAN[low], True
        elif tok in arabic:
            tok, changed = arabic[tok], True
        out.append(tok)
    return "".join(out) if changed else None


def category_matches(query, candidate):
    """True if Twitch category `candidate` is clearly the game `query`: the same name, or the
    same name plus/minus an edition suffix. "Portal 2" is not "Portal"; "Hades" is not "Hades II"."""
    a, b = _words(query), _words(candidate)
    if not a or not b:
        return False
    if a == b or name_key(query) == name_key(candidate):
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if long_[:len(short)] != short:
        return False
    return bool(_EDITION_SUFFIX.match(" ".join(long_[len(short):])))


def strip_edition(name):
    """'Elden Ring Deluxe Edition' -> 'Elden Ring' (unchanged if there's no edition suffix)."""
    toks = clean_name(name).split()
    for i in range(1, len(toks)):
        base = " ".join(toks[:i]).rstrip(" :-\u2013\u2014,")
        if base and _words(base) and category_matches(base, name) and name_key(base) != name_key(name):
            return base
    return clean_name(name)


# ----------------------------------------------------------------------------
# Game profiles: an optional stream title and tags per game. Stored apart from the game
# list (keyed by name_key), so rescans that rebuild the list never lose them.
# ----------------------------------------------------------------------------
TITLE_MAX, TAGS_MAX, TAG_MAX = 140, 10, 25  # Twitch's limits (Kick allows 10 tags too)


def load_profiles():
    data = read_json(PROFILES_FILE, {}) or {}
    raw = data.get("profiles", {}) if isinstance(data, dict) else {}
    out = {}
    for k, v in (raw.items() if isinstance(raw, dict) else []):
        if not isinstance(v, dict):
            continue
        prof, err = validate_profile(v.get("title") or "", ", ".join(v.get("tags") or []))
        if prof and not err:
            prof["name"] = current_name(str(v.get("name") or k))
            out[name_key(prof["name"])] = prof  # a renamed game's profile moves to its new name
    return out


def save_profiles(profiles):
    write_json(PROFILES_FILE, {"version": 1, "profiles": profiles})


def validate_profile(title, tags_text):
    """Check a profile against Twitch's limits. Returns (profile or None, error message or None).
    Empty fields are left out of the profile; a profile with nothing in it is None."""
    title = (title or "").strip()
    if len(title) > TITLE_MAX:
        return None, f"The title can be up to {TITLE_MAX} characters (it has {len(title)})."
    tags, seen = [], set()
    for raw in re.split(r"[,\n]", tags_text or ""):
        tag = raw.strip().lstrip("#")
        if not tag:
            continue
        if any(ch.isspace() for ch in tag):
            return None, f"Tags can't contain spaces: \"{tag}\". Separate tags with commas."
        if not tag.isalnum():
            return None, f"Tags can only use letters and numbers: \"{tag}\"."
        if len(tag) > TAG_MAX:
            return None, f"Each tag can be up to {TAG_MAX} characters: \"{tag}\"."
        if tag.lower() not in seen:
            seen.add(tag.lower())
            tags.append(tag)
    if len(tags) > TAGS_MAX:
        return None, f"You can use up to {TAGS_MAX} tags (you have {len(tags)})."
    prof = {}
    if title:
        prof["title"] = title
    if tags:
        prof["tags"] = tags
    return (prof or None), None


# ----------------------------------------------------------------------------
# Game scanner
# ----------------------------------------------------------------------------
def get_drives():
    if not IS_WIN:
        return ["/"]
    drives = []
    try:
        k32 = ctypes.windll.kernel32
        mask = k32.GetLogicalDrives()
        for i, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
            if mask & (1 << i):
                root = f"{letter}:\\"
                if k32.GetDriveTypeW(ctypes.c_wchar_p(root)) in (2, 3):  # removable / fixed only
                    drives.append(root)
    except Exception:
        drives = [f"{c}:\\" for c in "CDEFGH" if os.path.isdir(f"{c}:\\")]
    return drives


def reg_value(hive, path, name, view=0):
    try:
        with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def reg_subkeys(hive, path, view=0):
    try:
        with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as k:
            i = 0
            while True:
                try:
                    yield winreg.EnumKey(k, i)
                except OSError:
                    return
                i += 1
    except OSError:
        return


def _strip(p):
    return (p or "").strip().strip('"').rstrip("\\/") if p else None


class Scanner:
    NON_GAME = re.compile(r"redistributable|dedicated server|\bsdk\b|soundtrack|^proton|steam linux runtime|"
                          r"steamvr|wallpaper engine|steamworks|^spacewar$|\btest server\b|\bpublic test\b", re.I)
    RIOT_NAMES = {"valorant": "VALORANT", "league_of_legends": "League of Legends",
                  "bacon": "Legends of Runeterra", "lor": "Legends of Runeterra"}
    BLIZZARD = {"overwatch": "Overwatch", "overwatch 2": "Overwatch", "world of warcraft": "World of Warcraft",
                "diablo iii": "Diablo III", "diablo iv": "Diablo IV", "hearthstone": "Hearthstone",
                "starcraft ii": "StarCraft II", "starcraft": "StarCraft", "warcraft iii": "Warcraft III: Reforged",
                "heroes of the storm": "Heroes of the Storm", "diablo ii resurrected": "Diablo II: Resurrected",
                "call of duty": "Call of Duty"}

    def __init__(self):
        self._uninstall = None
        self._drives = None

    def drives(self):
        if self._drives is None:
            self._drives = get_drives()
        return self._drives

    def scan(self, excluded, progress=lambda label: None):
        steps = [("Steam", self.steam), ("Epic Games", self.epic), ("GOG", self.gog),
                 ("Battle.net", self.battlenet), ("Riot Games", self.riot), ("Xbox", self.xbox),
                 ("EA", self.ea), ("Ubisoft", self.ubisoft)]
        raw = []
        for label, fn in steps:
            progress(label)
            if not IS_WIN:
                continue
            try:
                raw.extend(fn())
            except Exception:
                pass
        self._uninstall = None
        return merge_games(raw, excluded)

    # -- registry "Programs and Features" entries (used by Battle.net, EA, Ubisoft)
    def uninstall(self):
        if self._uninstall is not None:
            return self._uninstall
        out, seen = [], set()
        base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
        for hive, view in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
                           (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
                           (winreg.HKEY_CURRENT_USER, 0)):
            for sub in reg_subkeys(hive, base, view):
                if sub.lower() in seen:
                    continue
                vals = {"_key": sub}
                try:
                    with winreg.OpenKey(hive, base + "\\" + sub, 0, winreg.KEY_READ | view) as k:
                        for n in ("DisplayName", "Publisher", "InstallLocation"):
                            try:
                                vals[n] = winreg.QueryValueEx(k, n)[0]
                            except OSError:
                                pass
                except OSError:
                    continue
                seen.add(sub.lower())
                out.append(vals)
        self._uninstall = out
        return out

    def steam(self):
        root = steam_root()
        if not root:
            return []
        libs = [os.path.normpath(root)]
        vdf = read_text(os.path.join(root, "steamapps", "libraryfolders.vdf"))
        for m in re.finditer(r'"path"\s+"([^"]+)"', vdf):
            p = os.path.normpath(m.group(1).replace("\\\\", "\\"))
            if npath(p) not in {npath(x) for x in libs}:
                libs.append(p)
        out = []
        for lib in libs:
            apps = os.path.join(lib, "steamapps")
            for fn in listdir(apps):
                if not (fn.startswith("appmanifest_") and fn.endswith(".acf")):
                    continue
                txt = read_text(os.path.join(apps, fn))
                name = _vdf_field(txt, "name")
                inst = _vdf_field(txt, "installdir")
                if not name or not inst or self.NON_GAME.search(name):
                    continue
                gdir = os.path.join(apps, "common", inst)
                if os.path.isdir(gdir):
                    out.append((name, "Steam", gdir, None))
        return out

    def epic(self):
        base = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                            "Epic", "EpicGamesLauncher", "Data", "Manifests")
        out = []
        for fn in listdir(base):
            if not fn.lower().endswith(".item"):
                continue
            d = read_json(os.path.join(base, fn), None)
            if not isinstance(d, dict) or d.get("bIsIncompleteInstall"):
                continue
            cats = [str(c).lower() for c in d.get("AppCategories") or []]
            if cats and "games" not in cats:
                continue  # Unreal Engine, plugins, ...
            app, main = d.get("AppName"), d.get("MainGameAppName")
            if app and main and app != main:
                continue  # DLC
            name, loc = d.get("DisplayName"), _strip(d.get("InstallLocation"))
            if not name or not loc or not os.path.isdir(loc):
                continue
            exe = d.get("LaunchExecutable")
            out.append((name, "Epic Games", loc, os.path.join(loc, exe) if exe else None))
        return out

    def gog(self):
        out = []
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            base = r"SOFTWARE\GOG.com\Games"
            for sub in reg_subkeys(winreg.HKEY_LOCAL_MACHINE, base, view):
                key = base + "\\" + sub
                if reg_value(winreg.HKEY_LOCAL_MACHINE, key, "dependsOn", view):
                    continue  # DLC
                name = reg_value(winreg.HKEY_LOCAL_MACHINE, key, "gameName", view)
                path = _strip(reg_value(winreg.HKEY_LOCAL_MACHINE, key, "path", view))
                exe = reg_value(winreg.HKEY_LOCAL_MACHINE, key, "exe", view)
                if name and path and os.path.isdir(path):
                    out.append((name, "GOG", path, os.path.join(path, exe) if exe else None))
        return out

    def riot(self):
        out = []
        meta = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Riot Games", "Metadata")
        for prod in listdir(meta):
            if prod.startswith("riot_client"):
                continue
            txt = read_text(os.path.join(meta, prod, prod + ".product_settings.yaml"))
            m = re.search(r'product_install_full_path:\s*"?([^"\r\n]+?)"?\s*$', txt, re.M)
            if not m:
                continue
            path = os.path.normpath(m.group(1).strip())
            if not os.path.isdir(path):
                continue
            pid = prod.split(".")[0].lower()
            folder = os.path.basename(path)
            if folder.lower() == "live":
                folder = os.path.basename(os.path.dirname(path))
            out.append((self.RIOT_NAMES.get(pid, folder), "Riot Games", path, None))
        # fallback: look for "Riot Games" folders
        for drive in self.drives():
            for base in ("", "Program Files", "Program Files (x86)", "Games"):
                root = os.path.join(drive, base, "Riot Games")
                for sub in listdir(root):
                    low = sub.lower()
                    if low in ("riot client", "metadata", "vanguard", "riot vanguard") or not os.path.isdir(os.path.join(root, sub)):
                        continue
                    name = {"valorant": "VALORANT", "lor": "Legends of Runeterra"}.get(low, sub)
                    out.append((name, "Riot Games", os.path.join(root, sub), None))
        return out

    def battlenet(self):
        out = []
        for e in self.uninstall():
            if "blizzard" not in (e.get("Publisher") or "").lower():
                continue
            name, loc = clean_name(e.get("DisplayName")), _strip(e.get("InstallLocation"))
            if not name or name.lower().startswith("battle.net") or not loc or not os.path.isdir(loc):
                continue
            out.append((self.BLIZZARD.get(name.lower(), name), "Battle.net", loc, None))
        for drive in self.drives():
            for base in ("", "Program Files (x86)", "Program Files", "Games"):
                root = os.path.join(drive, base)
                for sub in listdir(root):
                    if sub.lower() in self.BLIZZARD and os.path.isdir(os.path.join(root, sub)):
                        out.append((self.BLIZZARD[sub.lower()], "Battle.net", os.path.join(root, sub), None))
        return out

    def xbox(self):
        roots = []
        for drive in self.drives():
            try:
                with open(os.path.join(drive, ".GamingRoot"), "rb") as f:
                    data = f.read()
                if data[:4] == b"RGBX":
                    for rel in data[8:].decode("utf-16-le", "ignore").split("\x00"):
                        rel = rel.strip().lstrip("\\/")
                        if rel:
                            roots.append(os.path.join(drive, rel))
            except OSError:
                pass
            for rel in ("XboxGames", "Xbox Games", "Xbox", os.path.join("Games", "Xbox")):
                roots.append(os.path.join(drive, rel))
        out, seen = [], set()
        for root in roots:
            if npath(root) in seen or not os.path.isdir(root):
                continue
            seen.add(npath(root))
            for sub in listdir(root):
                content = os.path.join(root, sub, "Content")
                if not os.path.isdir(content):
                    continue
                cfg = read_text(os.path.join(content, "MicrosoftGame.config"))
                name, exe = sub, None
                m = re.search(r'DefaultDisplayName\s*=\s*"([^"]+)"', cfg)
                if m and not m.group(1).lower().startswith("ms-resource"):
                    name = m.group(1)
                m = re.search(r'<Executable\b[^>]*\bName\s*=\s*"([^"]+)"', cfg)
                if m:
                    exe = os.path.join(content, m.group(1))
                out.append((name, "Xbox", content, exe))
        return out

    def ea(self):
        out = []
        skip = ("ea app", "ea desktop", "origin", "ea")
        for e in self.uninstall():
            if "electronic arts" not in (e.get("Publisher") or "").lower():
                continue
            name, loc = clean_name(e.get("DisplayName")), _strip(e.get("InstallLocation"))
            if not name or name.lower() in skip or name.lower().startswith("ea app") or not loc or not os.path.isdir(loc):
                continue
            out.append((name, "EA", loc, None))
        return out

    def ubisoft(self):
        out = []
        names = {e["_key"].lower(): e.get("DisplayName") for e in self.uninstall()}
        base = r"SOFTWARE\Ubisoft\Launcher\Installs"
        for sub in reg_subkeys(winreg.HKEY_LOCAL_MACHINE, base, winreg.KEY_WOW64_32KEY):
            d = _strip(reg_value(winreg.HKEY_LOCAL_MACHINE, base + "\\" + sub, "InstallDir", winreg.KEY_WOW64_32KEY))
            if not d or not os.path.isdir(d):
                continue
            name = names.get(f"uplay install {sub}".lower()) or os.path.basename(os.path.normpath(d))
            out.append((name, "Ubisoft", os.path.normpath(d), None))
        return out


def steam_root():
    if not IS_WIN:
        return None
    for hive, path, val, view in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath", 0),
                                  (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath", winreg.KEY_WOW64_32KEY),
                                  (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath", winreg.KEY_WOW64_64KEY)):
        v = reg_value(hive, path, val, view)
        if v and os.path.isdir(v):
            return v
    return next((p for p in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam") if os.path.isdir(p)), None)


def steam_appid(game):
    """Find a Steam game's app id from its install folder (steamapps/common/<dir>)."""
    for d in game.dirs:
        p = Path(d)
        if p.parent.name.lower() == "common" and p.parent.parent.name.lower() == "steamapps":
            apps = str(p.parent.parent)
            for fn in listdir(apps):
                if fn.startswith("appmanifest_") and fn.endswith(".acf"):
                    txt = read_text(os.path.join(apps, fn))
                    if (_vdf_field(txt, "installdir") or "").lower() == p.name.lower():
                        return _vdf_field(txt, "appid") or fn[12:-4]
    return None


def _vdf_field(txt, key):
    m = re.search(r'"%s"\s+"((?:[^"\\]|\\.)*)"' % key, txt, re.I)
    return m.group(1).replace('\\"', '"').replace("\\\\", "\\") if m else None


def merge_games(raw, excluded):
    """Combine scan results; the same game on several launchers becomes one entry."""
    games = {}
    for name, platform, d, exe in raw:
        name = clean_name(name)
        launcher_only = name_key(name) in LAUNCHER_ONLY
        name = current_name(name)
        if not name or name_key(name) in excluded:
            continue
        if d and not is_specific_dir(d):
            d = None
        if launcher_only:
            d = exe = None
        elif not d and not exe:
            continue
        g = games.setdefault(name_key(name), Game(name))
        g.add(platform, d, exe)
    return sorted(games.values(), key=lambda g: g.name.lower())


# ----------------------------------------------------------------------------
# Process listing (ctypes on Windows, /proc elsewhere - no psutil needed)
# ----------------------------------------------------------------------------
if IS_WIN:
    _pk32 = ctypes.WinDLL("kernel32")
    _pk32.K32EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    _pk32.K32EnumProcesses.restype = wintypes.BOOL
    _pk32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _pk32.OpenProcess.restype = wintypes.HANDLE
    _pk32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD)]
    _pk32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _pk32.CloseHandle.argtypes = [wintypes.HANDLE]
    _pk32.CloseHandle.restype = wintypes.BOOL

    def list_pids():
        n = 2048
        while True:
            arr = (wintypes.DWORD * n)()
            got = wintypes.DWORD()
            if not _pk32.K32EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got)):
                return []
            count = got.value // ctypes.sizeof(wintypes.DWORD)
            if count < n:
                return arr[:count]
            n *= 2

    def process_exe(pid):
        if pid in (0, 4):
            return None
        h = _pk32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if _pk32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value
            return None
        finally:
            _pk32.CloseHandle(h)

    _pu32 = ctypes.WinDLL("user32")
    _pu32.GetForegroundWindow.argtypes = []
    _pu32.GetForegroundWindow.restype = wintypes.HWND
    _pu32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _pu32.GetWindowThreadProcessId.restype = wintypes.DWORD

    _pu32.IsWindowVisible.argtypes = [wintypes.HWND]
    _pu32.IsWindowVisible.restype = wintypes.BOOL
    _pu32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _pu32.GetWindowTextLengthW.restype = ctypes.c_int
    _pu32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _pu32.GetWindowTextW.restype = ctypes.c_int
    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _pu32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _pu32.EnumWindows.restype = wintypes.BOOL

    def window_titles(pids):
        """Titles of the visible top-level windows of `pids`: {pid: [title, ...]}."""
        want, out = set(pids), {}

        def cb(hwnd, _):
            try:
                if not _pu32.IsWindowVisible(hwnd):
                    return True
                pid = wintypes.DWORD()
                _pu32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value in want:
                    n = _pu32.GetWindowTextLengthW(hwnd)
                    if n > 0:
                        buf = ctypes.create_unicode_buffer(n + 1)
                        _pu32.GetWindowTextW(hwnd, buf, n + 1)
                        if buf.value:
                            out.setdefault(pid.value, []).append(buf.value)
            except Exception:
                pass
            return True
        if want:
            _pu32.EnumWindows(_WNDENUMPROC(cb), 0)
        return out

    _pk32.GetCurrentThread.argtypes = []
    _pk32.GetCurrentThread.restype = wintypes.HANDLE
    _pk32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
    _pk32.SetThreadPriority.restype = wintypes.BOOL

    def background_priority():
        """Run the calling thread in Windows background mode: lowest CPU, disk and memory priority,
        so a scan never competes with your game or OBS."""
        try:
            return bool(_pk32.SetThreadPriority(_pk32.GetCurrentThread(), 0x00010000))  # THREAD_MODE_BACKGROUND_BEGIN
        except Exception:
            return False

    def foreground_pid():
        """PID of the window you're using right now, or None."""
        hwnd = _pu32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        if not _pu32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
            return None
        return pid.value or None
else:
    def list_pids():
        return [int(p) for p in listdir("/proc") if p.isdigit()]

    def process_exe(pid):
        try:
            return os.readlink(f"/proc/{pid}/exe")
        except OSError:
            return None

    def foreground_pid():
        return None

    def background_priority():
        return False

    def window_titles(pids):
        return {}


# ----------------------------------------------------------------------------
# Game monitor
# ----------------------------------------------------------------------------
class Monitor:
    """Watches running processes. Only *new* processes are inspected each tick, so the
    loop costs almost nothing even when it runs all day."""
    INTERVAL = 3.0       # seconds between checks
    GRACE = 6.0          # seconds a game must be gone before we call it closed
    FOCUS_SWITCH = 15.0  # seconds another running game must stay focused before we switch to it
    FLUSH_EVERY = 100    # re-inspect every process every 5 minutes (handles PID reuse)
    IGNORE = re.compile(r"^unins|uninstall|crash(report|handler|pad|sender|_?reporter)|bugreport|errorreport|"
                        r"^setup|installer|redist|prereq|dxsetup|launcher|updater|patcher|webhelper|"
                        r"easyanticheat|battleye|^beservice|cefprocess|cefsharp|webview|dotnet", re.I)

    JAVA_EXES = {"javaw.exe", "java.exe"}
    # Minecraft: Java Edition's game window ("Minecraft 1.21", "Minecraft* 1.20.1 - Singleplayer"),
    # not the server window or a launcher
    MINECRAFT_TITLE = re.compile(r"^Minecraft(?![\s:*-]*(?:server|launcher))(?:[\s:*]|$)", re.I)

    def __init__(self, post):
        self.post = post
        self.minecraft = "Minecraft"   # library name for Minecraft, None when it's hidden
        self.java_pids = set()         # Java processes whose window hasn't said "Minecraft" (yet)
        self.seen_exe = {}             # game name -> the exe it was seen running from
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.dirs, self.exes, self.known = [], {}, {}
        self.pid_game = {}
        self.running = {}        # game name -> first seen
        self.current = None
        self._empty_since = None
        self._last_names = None
        self._focus = None       # (other game you're focused on, since when)
        self._had_turn = set()   # running games that have already been "the" game since they started

    @property
    def active(self):
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    def set_games(self, games, excluded_keys):
        dirs, exes = [], {}
        for g in games:
            for d in g.dirs:
                dirs.append((npath(d).rstrip("\\/") + os.sep, g.name))
            for e in g.exes:
                exes[npath(e)] = g.name
        dirs.sort(key=lambda t: -len(t[0]))
        library = {name_key(g.name): g.name for g in games}
        known = {}
        for exe, title in KNOWN_EXES.items():
            k = name_key(title)
            if k not in excluded_keys:
                known[exe] = library.get(k, title)
        mc = name_key("Minecraft")
        with self._lock:
            self.dirs, self.exes, self.known = dirs, exes, known
            self.minecraft = None if mc in excluded_keys else library.get(mc, "Minecraft")
            self.pid_game = {}
            self.java_pids = set()

    def match(self, exe):
        n = npath(exe)
        base = os.path.basename(exe).lower()
        if n in self.exes:
            return self.exes[n]
        if self.IGNORE.search(base):
            return None
        for prefix, name in self.dirs:
            if n.startswith(prefix):
                return name
        return self.known.get(base)

    def start(self):
        if self.active:
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        with self._lock:
            self.pid_game = {}
            self.java_pids = set()
        self.running = {}
        self._last_names = None
        self._focus = None
        self._had_turn = set()
        if self.current is not None:
            self.current = None

    def _run(self, stop):
        tick = 0
        while not stop.is_set():
            try:
                self._tick(flush=tick > 0 and tick % self.FLUSH_EVERY == 0)
            except Exception:
                pass
            tick += 1
            stop.wait(self.INTERVAL)

    def _tick(self, flush, now=None):
        with self._lock:
            if flush:
                self.pid_game = {}
            pids = list_pids()
            alive = set(pids)
            for pid in [p for p in self.pid_game if p not in alive]:
                del self.pid_game[pid]
            self.java_pids &= alive
            if flush:
                self.java_pids = set()
            for pid in pids:
                if pid not in self.pid_game:
                    exe = process_exe(pid)
                    self.pid_game[pid] = self.match(exe) if exe else None
                    if self.pid_game[pid] and exe.lower().endswith(".exe"):
                        self.seen_exe.setdefault(self.pid_game[pid], exe)
                    if exe and not self.pid_game[pid] and os.path.basename(exe).lower() in self.JAVA_EXES:
                        self.java_pids.add(pid)
            if self.java_pids and self.minecraft:
                # Java's window can show up long after the process starts: look again every tick
                for pid, titles in window_titles(self.java_pids).items():
                    if pid in self.java_pids and any(self.MINECRAFT_TITLE.match(t.strip())
                                                     and "launcher" not in t.lower() for t in titles):
                        self.pid_game[pid] = self.minecraft
                        self.java_pids.discard(pid)
            names = {g for g in self.pid_game.values() if g}
            fg = foreground_pid()
            focused = self.pid_game.get(fg) if fg else None
        now = time.time() if now is None else now
        for n in names:
            self.running.setdefault(n, now)
        for n in [n for n in self.running if n not in names]:
            del self.running[n]
        self._had_turn &= set(self.running)  # a game that closed starts fresh next time

        if self.running:
            self._empty_since = None
            target = self._pick(focused, now)
        elif self.current is None:
            target = None
        else:
            if self._empty_since is None:
                self._empty_since = now
            target = None if now - self._empty_since >= self.GRACE else self.current
        if target is None or len(self.running) < 2:
            self._focus = None

        if names != self._last_names:
            self._last_names = names
            self.post("running", sorted(names))
        if target != self.current:
            prev, self.current = self.current, target
            # "launched": this game wasn't "the" game yet since it started. Only then is its category
            # (and profile) set no matter what; switching back to a game you already played is not.
            launched = target is not None and target not in self._had_turn
            if target is not None:
                self._had_turn.add(target)
            self.post("game", (target, prev, launched))

    def _pick(self, focused, now):
        """Which running game is "the" game. `focused` is the game whose window has focus
        (None when it's OBS, Discord, a browser...)."""
        if len(self.running) == 1:
            return next(iter(self.running))
        if self.current not in self.running:  # nothing yet, or the current game just closed
            self._focus = None
            return focused if focused in self.running else max(self.running, key=self.running.get)
        if not focused or focused == self.current:
            self._focus = None  # a non-game window or the current game: keep it
            return self.current
        if not self._focus or self._focus[0] != focused:
            self._focus = (focused, now)  # another game got focus: start the clock
        if now - self._focus[1] >= self.FOCUS_SWITCH:
            self._focus = None
            return focused
        return self.current


# ----------------------------------------------------------------------------
# Twitch
# ----------------------------------------------------------------------------
class Twitch:
    NAME = "Twitch"
    FILE, CACHE_FILE, TITLE_FILE = TWITCH_FILE, CATEGORY_CACHE_FILE, TITLE_FILE
    JUST_CHATTING, FALLBACK, ALIASES = JUST_CHATTING, GAMES_DEMOS, CATEGORY_ALIASES
    CLIENT_ID = "bx6wngghort5hzinkao14iokr4gj43"
    SCOPES = "channel:manage:broadcast"            # required: older sign-ins have only this
    FOLLOWERS = "moderator:read:followers"         # optional: new followers in the activity feed
    ASK = f"{SCOPES} {FOLLOWERS}"                   # what a new sign-in asks for
    TOKEN_URL = "https://id.twitch.tv/oauth2/token"

    def __init__(self):
        c = read_json(self.FILE, {}) or {}
        self.login = c.get("channel_name") or ""
        self.user_id = c.get("user_id")
        self.access = unprotect(c.get("access_token"))
        self.refresh_token = unprotect(c.get("refresh_token"))
        self.validated_at = 0
        self.expires_at = 0
        self.lock = threading.RLock()
        self.categories = self._load_categories()
        self.lost_login = False
        self.app_set_id = None   # category ID this app last set on the channel (None = nothing yet)
        if c.get("access_token") and not self.access and not self.refresh_token:
            self.lost_login = True  # v1 token we couldn't read - ask to reconnect

    @property
    def connected(self):
        return bool(self.access or self.refresh_token)

    def _config(self):
        return {"version": 2, "enabled": self.connected, "channel_name": self.login, "user_id": self.user_id,
                "access_token": protect(self.access), "refresh_token": protect(self.refresh_token)}

    def save(self):
        write_json(self.FILE, self._config())

    def _app_auth(self):
        return {"client_id": self.CLIENT_ID}

    def _revoke(self, tok):
        http("POST", "https://id.twitch.tv/oauth2/revoke", data={"client_id": self.CLIENT_ID, "token": tok}, timeout=6)

    def disconnect(self):
        """Forget the tokens now; revoke the old one in the background."""
        with self.lock:
            tok = self.access
            self.access = self.refresh_token = None
            self.user_id, self.login = None, ""
            self.save()
        if tok:
            threading.Thread(target=self._revoke, args=(tok,), daemon=True).start()

    # -- device code sign-in (Twitch's recommended flow for desktop apps: no password and
    #    no client secret ever pass through this app, you approve on twitch.tv itself)
    def start_device_flow(self):
        """Returns (data, error). data['verification_uri'] already contains the code."""
        st, d = http("POST", "https://id.twitch.tv/oauth2/device",
                     data={"client_id": self.CLIENT_ID, "scopes": self.ASK})
        if st == 200 and d and d.get("device_code") and d.get("user_code"):
            uri = d.get("verification_uri") or ""
            if urllib.parse.urlsplit(uri).hostname not in ("www.twitch.tv", "twitch.tv"):
                d["verification_uri"] = "https://www.twitch.tv/activate"
            d["expires_at"] = time.time() + int(d.get("expires_in", 1800))
            return d, None
        return None, ("offline" if st == 0 else "refused")

    def poll_device_flow(self, d, cancel):
        """Wait for you to approve on twitch.tv. Returns (ok, reason)."""
        interval = max(1, int(d.get("interval", 5)))
        deadline = d.get("expires_at") or time.time() + 1800
        while time.time() < deadline:
            if cancel.wait(interval):
                return False, "cancelled"
            st, t = http("POST", self.TOKEN_URL, data={
                "client_id": self.CLIENT_ID, "scopes": self.ASK, "device_code": d["device_code"],
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
            if cancel.is_set():
                return False, "cancelled"
            if st == 200 and t and t.get("access_token"):
                return self._accept_tokens(t)
            msg = str((t or {}).get("message", "")).lower()
            if st == 0 or "pending" in msg:
                continue  # not approved yet (or a network blip) - keep waiting
            if "slow_down" in msg:
                interval += 5
            elif "denied" in msg or "declined" in msg:
                return False, "denied"
            elif "invalid" in msg or "expired" in msg:
                return False, "expired"
            elif st >= 500:
                continue
            else:
                return False, "refused"
        return False, "expired"

    def _accept_tokens(self, t):
        """Keep the new tokens only after Twitch confirms they belong to this app
        and carry exactly the permission we asked for."""
        st, info = http("GET", "https://id.twitch.tv/oauth2/validate",
                        headers={"Authorization": "OAuth " + t["access_token"]}, timeout=8)
        if st != 200 or not info:
            return False, ("offline" if st == 0 else "refused")
        if info.get("client_id") != self.CLIENT_ID or self.SCOPES not in (info.get("scopes") or []):
            return False, "wrong_token"
        with self.lock:
            now = time.time()
            self.access = t["access_token"]
            self.refresh_token = t.get("refresh_token")
            self.user_id = info.get("user_id")
            self.login = info.get("login") or ""
            self.scopes = set(info.get("scopes") or [])
            exp = int(info.get("expires_in") or t.get("expires_in") or 0)
            self.expires_at = now + exp if exp else 0
            self.validated_at = now
            self.lost_login = False
            self.save()
        return True, "ok"

    # -- token upkeep
    def _refresh(self):
        if not self.refresh_token:
            return False
        st, d = http("POST", self.TOKEN_URL, data=dict(self._app_auth(), grant_type="refresh_token",
                                                        refresh_token=self.refresh_token))
        if st == 200 and d and d.get("access_token"):
            self.access = d["access_token"]
            self.refresh_token = d.get("refresh_token", self.refresh_token)
            self.expires_at = time.time() + int(d.get("expires_in", 14000))
            self.validated_at = time.time()
            self.save()
            return True
        if st in (400, 401):
            self.access = self.refresh_token = None
            self.lost_login = True
            self.save()
        return False

    def validate(self, force=False):
        with self.lock:
            if not self.access:
                ok = self._refresh()
                return self.validate(force=True) if ok and not self.user_id else ok
            now = time.time()
            if not force and now - self.validated_at < 3000 and (not self.expires_at or now < self.expires_at - 600):
                return True
            st, d = http("GET", "https://id.twitch.tv/oauth2/validate",
                         headers={"Authorization": "OAuth " + self.access}, timeout=8)
            if st == 200 and d:
                if d.get("client_id") != self.CLIENT_ID or self.SCOPES not in (d.get("scopes") or []):
                    self.access = self.refresh_token = None  # permission was changed/removed
                    self.lost_login = True
                    self.save()
                    return False
                self.validated_at = now
                self.scopes = set(d.get("scopes") or [])
                exp = int(d.get("expires_in") or 0)
                self.expires_at = now + exp if exp else 0
                changed = (d.get("user_id"), d.get("login")) != (self.user_id, self.login)
                self.user_id = d.get("user_id") or self.user_id
                self.login = d.get("login") or self.login
                if changed:
                    self.save()
                if exp and exp < 900:
                    self._refresh()
                return True
            if st == 401:
                return self._refresh()
            return st == 0  # offline: keep the token, the request will be retried

    def _api(self, method, url, **kw):
        for attempt in range(2):
            h = {"Authorization": "Bearer " + (self.access or ""), "Client-Id": self.CLIENT_ID}
            st, d = http(method, url, headers=h, **kw)
            if st == 401 and attempt == 0 and self._refresh():
                continue
            return st, d
        return 0, None

    @classmethod
    def _load_categories(cls):
        """Cache: name_key -> {id, name, art, at, fallback}. 2.0.0 stored [id, name, art?] lists;
        those are kept but re-checked against the matching rules the next time they're used."""
        raw = read_json(cls.CACHE_FILE, {}) or {}
        out = {}
        if not isinstance(raw, dict):
            return out
        for k, v in raw.items():
            try:
                if isinstance(v, list) and len(v) >= 2:
                    out[k] = {"id": str(v[0]), "name": str(v[1]), "art": v[2] if len(v) > 2 else None,
                              "at": 0, "fallback": str(v[0]) == GAMES_DEMOS[0], "legacy": True}
                elif isinstance(v, dict) and v.get("id") and v.get("name"):
                    out[k] = v
            except Exception:
                pass
        return out

    def _save_categories(self):
        write_json(self.CACHE_FILE, self.categories)

    @classmethod
    def _query(cls, game):
        return cls.ALIASES.get(clean_name(game).lower(), clean_name(game))

    def _cached(self, game):
        """The cached entry for `game` if it's still good, else None (and drops it)."""
        with self.lock:
            key = name_key(game)
            e = self.categories.get(key)
            if not e:
                return None
            if e.get("fallback"):
                good = (not e.get("legacy") and e.get("mv") == MATCH_VERSION
                        and time.time() - float(e.get("at") or 0) < FALLBACK_TTL)
            else:
                good = not e.get("legacy") or same_game(self._query(game), e["name"])
                if good and e.get("legacy"):
                    e.pop("legacy", None)
                    e["at"] = time.time()
                    self._save_categories()
            if not good:
                del self.categories[key]
                self._save_categories()
                return None
            return e

    def _lookup(self, query):
        """Ask Twitch. Returns (id, name, art, fallback) or None if Twitch couldn't be reached."""
        names = []
        for n in known_names(query):  # today's name first, then older names Twitch may still use
            for q in (n, strip_edition(n), numeral_variant(n), numeral_variant(strip_edition(n))):
                if q and name_key(q) not in {name_key(x) for x in names}:
                    names.append(q)
        for q in names:
            st, d = self._api("GET", "https://api.twitch.tv/helix/games", params={"name": q})
            if st == 200:
                for g in (d or {}).get("data") or []:
                    if same_game(query, g.get("name", "")):
                        return g["id"], g["name"], g.get("box_art_url") or "", False
            elif st != 400:
                return None  # offline / Twitch error: don't remember anything
        for n in known_names(query):
            st, d = self._api("GET", "https://api.twitch.tv/helix/search/categories", params={"query": n, "first": 20})
            if st != 200:
                return None
            items = [i for i in ((d or {}).get("data") or []) if i.get("id") and i.get("name")]
            best = (next((i for i in items if name_key(i["name"]) == name_key(n)), None)
                    or next((i for i in items if same_game(query, i["name"])), None))
            if best:
                return best["id"], best["name"], best.get("box_art_url") or "", False
        # Last try: the name before a subtitle, when Twitch lists it under exactly that name
        # ("Vampire Crawlers: The Turbo Wildcard from Vampire Survivors" -> "Vampire Crawlers").
        # Two words at least, so a bare series name like "Halo" is never picked for a spin-off.
        head = re.split(r"\s*(?::|\s[-\u2013\u2014]\s)\s*", clean_name(query), maxsplit=1)[0]
        if head != clean_name(query) and len(_words(head)) >= 2:
            for q in filter(None, (head, numeral_variant(head))):
                st, d = self._api("GET", "https://api.twitch.tv/helix/games", params={"name": q})
                if st == 200:
                    for g in (d or {}).get("data") or []:
                        if category_matches(head, g.get("name", "")):
                            return g["id"], g["name"], g.get("box_art_url") or "", False
                elif st != 400:
                    return None
        return GAMES_DEMOS[0], GAMES_DEMOS[1], "", True

    def find_category(self, game):
        e = self._cached(game)
        if e:
            return e["id"], e["name"]
        found = self._lookup(self._query(game))
        if not found:
            return None
        cid, cname, art, fallback = found
        with self.lock:
            self.categories[name_key(game)] = {"id": cid, "name": cname, "art": art, "at": time.time(),
                                               "fallback": fallback, "mv": MATCH_VERSION}
            self._save_categories()
        return cid, cname

    def box_art(self, game, w, h):
        """URL of the game's Twitch box art (portrait cover), or None."""
        e = self._cached(game)
        if not e and self.connected:
            with self.lock:
                if self.validate():
                    self.find_category(game)
            e = self._cached(game)
        if not e or e.get("fallback"):
            return None
        if e.get("art") is None and self.connected:
            st, d = self._api("GET", "https://api.twitch.tv/helix/games", params={"id": e["id"]})
            if st == 200 and d and d.get("data"):
                with self.lock:
                    e["art"] = d["data"][0].get("box_art_url") or ""
                    self._save_categories()
        url = e.get("art") or ""
        return url.replace("{width}", str(w)).replace("{height}", str(h)) if url else None

    def _patch(self, category_id=None, title=None, tags=None):
        """Change the channel; what's empty is never sent. Returns the HTTP status (204 = done)."""
        body = {"game_id": category_id, "title": title, "tags": tags}
        return self._api("PATCH", f"https://api.twitch.tv/helix/channels?broadcaster_id={self.user_id}",
                         json_body={k: v for k, v in body.items() if v})[0]

    def apply(self, game, profile=None):
        """Set the channel category for `game` (None = Just Chatting), plus the profile's title and
        tags if it has them (empty ones are never sent). Returns (ok, category name or error)."""
        with self.lock:
            if not self.connected:
                return False, f"{self.NAME} isn't connected"
            if not self.validate() or not self.user_id:
                return False, (f"Please reconnect {self.NAME}" if not self.connected else f"Can't reach {self.NAME}")
            cat = self.JUST_CHATTING if game is None else self.find_category(game)
            if not cat:
                return False, f"Can't reach {self.NAME}"
            profile = profile or {}
            st = self._patch(cat[0], (profile.get("title") or "").strip(), list(profile.get("tags") or []))
            if st == 204:
                self.app_set_id = str(cat[0])
                return True, cat[1]
            return False, f"{self.NAME} said no (error {st})" if st else f"Can't reach {self.NAME}"

    def set_title(self, title):
        with self.lock:
            return bool(self.validate() and self.user_id) and self._patch(title=title) == 204

    def get_channel(self):
        """The channel's current {game_id, game_name, title, tags}, or None if it can't be read."""
        with self.lock:
            if not self.validate() or not self.user_id:
                return None
            st, d = self._api("GET", "https://api.twitch.tv/helix/channels", params={"broadcaster_id": self.user_id})
            if st == 200 and d and d.get("data"):
                c = d["data"][0]
                return {"game_id": str(c.get("game_id") or ""), "game_name": c.get("game_name") or "",
                        "title": c.get("title") or "", "tags": list(c.get("tags") or [])}
            return None

    def is_live(self):
        """True/False from Twitch's Get Streams, or None if it can't be checked right now."""
        with self.lock:
            if not self.validate() or not self.user_id:
                return None
            st, d = self._api("GET", "https://api.twitch.tv/helix/streams", params={"user_id": self.user_id})
            if st == 200 and d is not None and isinstance(d.get("data"), list):
                return any(x.get("type", "live") == "live" for x in d["data"])
            return None

    scopes = frozenset()   # filled in by validate()
    FOLLOW_EVERY = 5       # seconds; Twitch allows 800 requests a minute

    @property
    def can_followers(self):
        return self.FOLLOWERS in self.scopes

    def followers(self):
        """Newest followers [(user_id, name)], newest first, or None if it can't be checked."""
        with self.lock:
            if not self.validate() or not self.user_id or not self.can_followers:
                return None
            st, d = self._api("GET", "https://api.twitch.tv/helix/channels/followers",
                              params={"broadcaster_id": self.user_id, "first": "20"})
            if st != 200 or d is None or not isinstance(d.get("data"), list):
                return None
            return [(x.get("user_id"), x.get("user_name") or x.get("user_login") or "Someone") for x in d["data"]]

    def chat_badges(self):
        """{"set/version": image url} for Twitch's global badges and your channel's own (subs, bits)."""
        out = {}
        with self.lock:
            if not self.validate() or not self.user_id:
                return out
            for url, kw in (("https://api.twitch.tv/helix/chat/badges/global", {}),
                            ("https://api.twitch.tv/helix/chat/badges", {"params": {"broadcaster_id": self.user_id}})):
                st, d = self._api("GET", url, **kw)
                if st == 200 and d and isinstance(d.get("data"), list):
                    for bset in d["data"]:
                        for v in bset.get("versions") or ():
                            if v.get("image_url_1x"):
                                out[f"{bset.get('set_id')}/{v.get('id')}"] = v["image_url_1x"]
        return out

    def stream_info(self):
        """{"live", "viewers", "since"} from Get Streams, or None if it can't be checked right now.
        since: when the stream went live, as a Unix time (0 if unknown)."""
        with self.lock:
            if not self.validate() or not self.user_id:
                return None
            st, d = self._api("GET", "https://api.twitch.tv/helix/streams", params={"user_id": self.user_id})
            if st != 200 or d is None or not isinstance(d.get("data"), list):
                return None
            live = next((x for x in d["data"] if x.get("type", "live") == "live"), None)
            return {"live": bool(live), "viewers": int((live or {}).get("viewer_count") or 0),
                    "since": unix_time((live or {}).get("started_at"))}

    def current_category(self):
        c = self.get_channel()
        return (c or {}).get("game_name") or None


KICK_CDN = ("https://files.kick.com/", "https://ext.cdn.kick.com/")
KICK_CLIENT_ID = "01MAQQXW0CT1YSVV770XC7VB6M"   # public, from kick.com/settings/developer
KICK_RELAY = "https://gamecue-kick.gamecue.workers.dev"       # https address of relay/worker.mjs, which holds the Client Secret


def kick_site(slug):
    """A channel's public page data from kick.com (what a logged-out visitor's browser loads), or None.
    The official API has no chat room id, follower count or sub badges; without this only those are missing."""
    st, d = http("GET", f"https://kick.com/api/v2/channels/{urllib.parse.quote(slug)}")
    return d if st == 200 and isinstance(d, dict) else None


class Kick(Twitch):
    """The same job on Kick. Kick has no device sign-in: its token endpoint always wants the app's client
    secret, which can't ship inside the app. The relay (relay/worker.mjs) adds it; everything else goes to Kick."""
    NAME = "Kick"
    FILE, CACHE_FILE, TITLE_FILE = KICK_FILE, KICK_CATEGORY_CACHE_FILE, KICK_TITLE_FILE
    JUST_CHATTING, FALLBACK = ("15", "Just Chatting"), ("242", "Games + Demos")
    ALIASES = {
        "counter-strike": "Counter-Strike 2",   # what cs2.exe is called on Twitch
        "grand theft auto v": "Grand Theft Auto V (GTA)",
        "grand theft auto v legacy": "Grand Theft Auto V (GTA)",
        "grand theft auto v enhanced": "Grand Theft Auto V (GTA)",
        "grand theft auto vi": "Grand Theft Auto VI (GTA)",
        "pubg": "PUBG: Battlegrounds",
        "tom clancy's rainbow six siege": "Rainbow Six Siege",
    }
    NEEDS = {"user:read", "channel:read", "channel:write"}
    AUTH, API = "https://id.kick.com/oauth", "https://api.kick.com/public"
    CLIENT_ID, TOKEN_URL = KICK_CLIENT_ID, KICK_RELAY + "/token"
    PORT = 47616
    REDIRECT = f"http://localhost:{PORT}/callback"
    SIGN_IN_TIME = 600

    def _app_auth(self):
        return {}      # the relay adds the app's id and secret

    def _revoke(self, tok):
        http("POST", KICK_RELAY + "/revoke", data={"token": tok}, timeout=6)

    # -- sign-in: the browser comes back to this PC with a one-time code (OAuth 2.1 with PKCE)
    def start_device_flow(self):
        import secrets
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        verifier, state, got = secrets.token_urlsafe(48), secrets.token_urlsafe(24), {}

        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                ok = u.path == "/callback" and secrets.compare_digest(q.get("state", "").encode(), state.encode())
                if ok:
                    got.update(q)
                body = (f"<!DOCTYPE html><title>{APP_NAME}</title><p>All done here. You can close this tab and go back "
                        f"to {APP_NAME}." if ok else "Not found").encode()
                self.send_response(200 if ok else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        class Server(ThreadingHTTPServer):
            allow_reuse_address = False   # on Windows "reuse" would let another program share the port
        try:
            srv = Server(("127.0.0.1", self.PORT), Handler)
        except OSError:
            return None, "busy"
        srv.timeout = 0.3
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        uri = self.AUTH + "/authorize?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": self.CLIENT_ID, "redirect_uri": self.REDIRECT,
            "scope": " ".join(sorted(self.NEEDS)), "code_challenge": challenge, "code_challenge_method": "S256",
            "state": state})
        return {"verification_uri": uri, "expires_at": time.time() + self.SIGN_IN_TIME, "server": srv, "got": got,
                "verifier": verifier}, None

    def poll_device_flow(self, d, cancel):
        with d["server"] as srv:
            while not d["got"]:
                if cancel.is_set():
                    return False, "cancelled"
                if time.time() > d["expires_at"]:
                    return False, "expired"
                srv.handle_request()
        if not d["got"].get("code"):
            return False, "denied" if d["got"].get("error") == "access_denied" else "refused"
        st, t = http("POST", self.TOKEN_URL, data=dict(
            self._app_auth(), grant_type="authorization_code", code=d["got"]["code"], redirect_uri=self.REDIRECT,
            code_verifier=d["verifier"]))
        if st == 200 and t and t.get("access_token"):
            return self._accept_tokens(t)
        return False, "offline" if st == 0 else "refused"

    def _introspect(self, tok):
        st, d = http("POST", self.AUTH + "/token/introspect", data={}, headers={"Authorization": "Bearer " + tok}, timeout=8)
        return st, (d or {}).get("data") or {}

    def _allowed(self, info):
        return info.get("client_id") == self.CLIENT_ID and self.NEEDS <= set((info.get("scope") or "").split())

    def _accept_tokens(self, t):
        st, info = self._introspect(t["access_token"])
        if st != 200:
            return False, ("offline" if st == 0 else "refused")
        if not info.get("active") or not self._allowed(info):
            return False, "wrong_token"
        with self.lock:
            before = self.access, self.refresh_token
            self.access, self.refresh_token = t["access_token"], t.get("refresh_token")
            self.expires_at, self.validated_at = float(info.get("exp") or 0), time.time()
            if not self._whoami():
                self.access, self.refresh_token = before
                return False, "refused"
            self.lost_login = False
            self.save()
        return True, "ok"

    def _whoami(self):
        c = self._channel()
        if c:
            self.user_id, self.login = str(c.get("broadcaster_user_id") or ""), c.get("slug") or ""
        return bool(c and self.user_id and self.login)

    def validate(self, force=False):
        with self.lock:
            now = time.time()
            if self.access and (force or now - self.validated_at > 3000 or not self.expires_at):
                st, info = self._introspect(self.access)
                if st == 200 and info.get("active"):
                    if not self._allowed(info):
                        self.access = self.refresh_token = None   # permission was changed/removed
                        self.lost_login = True
                        self.save()
                        return False
                    self.validated_at, self.expires_at = now, float(info.get("exp") or 0)
                elif st in (200, 401):
                    self.expires_at = 1      # no longer valid: renew it below
                else:
                    return st == 0           # offline: keep the token, the request will be retried
            if not self.access or now > self.expires_at - 600:
                if not self._refresh() and (not self.access or time.time() > self.expires_at):
                    return False
            return bool(self.user_id) or self._whoami()

    # -- the channel
    def _channel(self):
        st, d = self._api("GET", self.API + "/v1/channels")
        return d["data"][0] if st == 200 and d and d.get("data") else None

    def _my_channel(self):
        with self.lock:
            return self._channel() if self.validate() and self.user_id else None

    def _patch(self, category_id=None, title=None, tags=None):
        body = {"category_id": int(category_id) if category_id else None, "stream_title": title, "custom_tags": tags}
        st = self._api("PATCH", self.API + "/v1/channels", json_body={k: v for k, v in body.items() if v})[0]
        if st == 204 and title:
            self.last_title = title
        return st

    last_title = ""   # the newest title this app saw or set

    def get_channel(self):
        c = self._my_channel()
        if not c:
            return None
        cat, stream, title = c.get("category") or {}, c.get("stream") or {}, c.get("stream_title") or ""
        game_id = str(cat.get("id") or "")
        if not stream.get("is_live"):   # offline, Kick reports both as blank whatever they are: not a change you made
            game_id, title = game_id or self.app_set_id or "", title or self.last_title
        self.last_title = title or self.last_title
        return {"game_id": game_id, "game_name": cat.get("name") or "", "title": title,
                "tags": list(stream.get("custom_tags") or [])}

    def stream_info(self):
        c = self._my_channel()
        if not c:
            return None
        s = c.get("stream") or {}
        live = bool(s.get("is_live"))
        return {"live": live, "viewers": int(s.get("viewer_count") or 0) if live else 0,
                "since": unix_time(s.get("start_time")) if live else 0}

    def is_live(self):
        return (self.stream_info() or {}).get("live")

    def _lookup(self, query):
        names = []
        for n in known_names(query):
            for q in (n, strip_edition(n), numeral_variant(n), numeral_variant(strip_edition(n))):
                if q and name_key(q) not in {name_key(x) for x in names}:
                    names.append(q)
        # /v1 is the older word search: Kick calls it deprecated, so it's only a second try and may disappear
        for path, key in (("/v2/categories", "name"), ("/v1/categories", "q")):
            for q in names:
                st, d = self._api("GET", self.API + path, params={key: q.replace(",", " ")})
                if st in (0, 401, 403, 429) or st >= 500:
                    return None
                items = [i for i in (((d or {}).get("data") or []) if st == 200 else []) if i.get("id") and i.get("name")]
                best = (next((i for i in items if name_key(i["name"]) == name_key(q)), None)
                        or next((i for i in items if same_game(query, i["name"])), None))
                if best:
                    return str(best["id"]), best["name"], best.get("thumbnail") or "", False
        return self.FALLBACK[0], self.FALLBACK[1], "", True

    can_followers = True
    FOLLOW_EVERY = 20   # seconds: this one is kick.com's own page data, so ask gently

    def followers(self):
        """Kick only publishes how many followers you have, not who: each new highest count is one entry."""
        d = kick_site(self.login) if self.login else None
        try:
            n = int(d["followers_count"])
        except (TypeError, KeyError, ValueError):
            return None
        return [(i, "Someone") for i in range(n, max(0, n - 20), -1)]

    def chat_badges(self):
        """{months: image url} of the channel's own subscriber badges."""
        d = kick_site(self.login) or {}
        return {int(b["months"]): b["badge_image"]["src"] for b in d.get("subscriber_badges") or ()
                if b.get("months") and (b.get("badge_image") or {}).get("src", "").startswith(KICK_CDN)}


class CategoryWorker:
    """One background thread that applies the newest wanted category, retrying if offline.

    A request is either *forced* (a game was just launched: set its category) or *protected*
    (switching back to a game that was already running, or a game closed): then the channel's
    category is read first, and only changed if it's still the one this app set. If you picked
    something else on Twitch yourself, it's left alone.

    A launch also carries the game's profile (title/tags), so it's applied once per launch,
    together with the category - never on an alt-tab.

    With "Only switch while I'm live" on, nothing is changed on Twitch until Get Streams says
    you're live; the request waits and live status is checked about once a minute."""
    _NONE = object()
    RETRY = 20.0       # seconds between retries
    LIVE_POLL = 60.0   # seconds between "are you live yet?" checks

    def __init__(self, twitch, post, settings=None, start=True):
        self.twitch, self.post = twitch, post
        self.settings = settings or (lambda: {})
        self.cv = threading.Condition()
        self.pending = self._NONE
        self.held = None          # request being handled or waiting to be tried again
        self.unapplied = {}       # game -> profile: launches replaced before they could be applied
        self.gen = 0
        if start:
            threading.Thread(target=self._run, daemon=True).start()

    def request(self, game, force=True, profile=None, category=True):
        with self.cv:
            prev = self.pending if self.pending is not self._NONE else self.held
            if prev and prev["force"] and prev["game"] is not None:
                self.unapplied[prev["game"]] = prev.get("profile")
            if game is None:
                self.unapplied.clear()  # every game closed: those launches are over
            elif force:
                self.unapplied.pop(game, None)
            elif game in self.unapplied:
                # its launch never reached Twitch (e.g. you weren't live yet): it still counts as one
                force, profile = True, self.unapplied.pop(game)
            self.pending = {"game": game, "force": force, "profile": profile, "category": category}
            self.gen += 1
            self.cv.notify()

    def wake(self):
        """Settings changed: try a waiting request again now."""
        with self.cv:
            self.cv.notify()

    def _run(self):
        while True:
            with self.cv:
                while self.pending is self._NONE:
                    self.cv.wait()
                req, gen = self.pending, self.gen
                self.pending = self._NONE
                self.held = req
            try:
                res = self.process(req)
            except Exception:
                res = "retry"
            with self.cv:
                if res != "done" and self.twitch.connected:
                    self.cv.wait(timeout=self.LIVE_POLL if res == "wait_live" else self.RETRY)
                    if self.pending is self._NONE and self.gen == gen:  # a newer request replaces the retry
                        self.pending = req
                if self.held is req:
                    self.held = None

    def process(self, req):
        """Handle one request. Returns "done", "retry" or "wait_live"."""
        t, game = self.twitch, req["game"]
        if not t.connected:
            self.post("category", (False, f"{t.NAME} isn't connected", game))
            return "done"
        if not req.get("category", True) and not self._title_target():
            return "done"       # nothing to put back, and the category stays
        if self.settings().get("live_only"):
            live = t.is_live()
            if live is not True:
                self.post("live_wait", "offline" if live is False else "unknown")
                return "wait_live"  # change nothing until we know you're live
        self.post("live_wait", None)
        res = self._titles(req)
        if res != "done" or not req.get("category", True):
            return res
        self.post("category_busy", game)
        if not req["force"]:
            chan = t.get_channel()  # what's set now, to protect a category you picked yourself
            if chan is None:
                if not t.connected:
                    self.post("category", (False, f"Please reconnect {t.NAME}", game))
                    return "done"
                self.post("category", (False, f"Can't read your {t.NAME} category, retrying", game))
                return "retry"  # never change what we can't see
            if not t.app_set_id or chan["game_id"] != t.app_set_id:
                self.post("category_kept", (chan["game_name"], game))
                return "done"
        ok, info = t.apply(game, req.get("profile"))
        new_title = ((req.get("profile") or {}).get("title") or "").strip()
        if ok and new_title:
            saved = read_json(t.TITLE_FILE, {}) or {}
            if "title" in saved:
                write_json(t.TITLE_FILE, dict(saved, set=new_title))
        if ok:
            with self.cv:
                self.unapplied.pop(game, None)
                if self.held is req:
                    self.held = None  # applied: a newer request mustn't count it as unapplied
        self.post("category", (ok, info, game))
        return "done" if ok else "retry"


    def _title_target(self):
        """The title to go back to when a game closes: the fixed one, else the one from before."""
        fixed = (self.settings().get("fixed_title") or "").strip()
        return fixed or (read_json(self.twitch.TITLE_FILE, {}) or {}).get("title")

    def _titles(self, req):
        """Remember your title before a profile replaces it; put it back when the game closes
        (or a game without a profile title starts). Returns "done" or "retry"."""
        t, game = self.twitch, req["game"]
        new_title = ((req.get("profile") or {}).get("title") or "").strip()
        saved = read_json(t.TITLE_FILE, {}) or {}
        if game is not None and new_title:
            if "title" not in saved:
                chan = t.get_channel()
                if chan is None:
                    return "retry"      # never overwrite a title we couldn't save first
                if chan["title"]:       # Kick doesn't tell it while you're offline
                    write_json(t.TITLE_FILE, {"title": chan["title"], "set": None})
            return "done"               # apply() sends the profile title
        launched_plain = game is not None and req["force"] and "title" in saved
        if game is not None and not launched_plain:
            return "done"               # alt-tab between running games: titles stay
        fixed = (self.settings().get("fixed_title") or "").strip() if game is None else ""
        target = fixed or saved.get("title")
        if not target:
            return "done"
        chan = t.get_channel()
        if chan is None:
            return "retry"
        # the saved title only comes back if the profile's title is still up (you didn't change it yourself)
        if (fixed or saved.get("set") in (None, chan["title"])) and chan["title"] != target:
            if not t.set_title(target):
                return "retry"
        if "title" in saved:
            write_json(t.TITLE_FILE, {})
        return "done"


# ----------------------------------------------------------------------------
# Game art: icons from the game's exe, covers from Steam / Twitch.
# Uses Windows' own GDI+ to read JPGs (no Pillow needed) and caches PNGs on disk.
# ----------------------------------------------------------------------------
def png_bytes(w, h, rgba):
    """Minimal PNG encoder (RGBA, 8-bit)."""
    stride = w * 4
    raw = b"".join(b"\x00" + rgba[y * stride:(y + 1) * stride] for y in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def find_main_exe(game):
    """Best guess at the game's main executable (for its icon)."""
    for e in game.exes:
        if os.path.isfile(e) and not Monitor.IGNORE.search(os.path.basename(e)):
            return e
    gk = name_key(game.name)
    best, best_score = None, -1
    skip_dirs = {"redist", "_commonredist", "redistributables", "directx", "vcredist", "dotnet", "support",
                 "installers", "easyanticheat", "battleye", "engine", "__installer", "_installer", "prereqs"}
    for d in game.dirs:
        seen = 0
        for root, dirs, files in os.walk(d):
            depth = root[len(d):].count(os.sep)
            dirs[:] = [x for x in dirs if x.lower() not in skip_dirs] if depth < 4 else []
            for f in files:
                if not f.lower().endswith(".exe") or Monitor.IGNORE.search(f):
                    continue
                seen += 1
                path = os.path.join(root, f)
                stem = name_key(os.path.splitext(f)[0].replace("-Win64-Shipping", ""))
                try:
                    size = os.path.getsize(path)
                except OSError:
                    continue
                score = min(size / 1e6, 60) + (100 if stem and (stem in gk or gk in stem) else 0) \
                    + (25 if "shipping" in f.lower() else 0) - depth * 3
                if score > best_score:
                    best, best_score = path, score
            if seen > 400:
                break
    return best


# ----------------------------------------------------------------------------
# Launching a game: through its own launcher when there is one (so sign-in, DRM and
# updates work), otherwise its exe. Only links and exes built from local launcher data.
# ----------------------------------------------------------------------------
LAUNCH_SCHEMES = ("steam://rungameid/", "com.epicgames.launcher://apps/", "uplay://launch/")
RIOT_PRODUCTS = {"VALORANT": "valorant", "League of Legends": "league_of_legends", "Legends of Runeterra": "bacon"}
BATTLENET_CODES = {"Overwatch": "Pro", "World of Warcraft": "WoW", "Diablo IV": "Fen", "Diablo III": "D3",
                   "Hearthstone": "WTCG", "StarCraft II": "S2", "StarCraft": "S1", "Heroes of the Storm": "Hero",
                   "Diablo II: Resurrected": "OSI", "Warcraft III: Reforged": "W3"}


def _in_dirs(path, dirs):
    n = npath(path)
    return any(n == npath(d) or n.startswith(npath(d).rstrip("\\/") + os.sep) for d in dirs)


def _epic_uri(game):
    base = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Epic", "EpicGamesLauncher", "Data", "Manifests")
    for fn in listdir(base):
        if not fn.lower().endswith(".item"):
            continue
        d = read_json(os.path.join(base, fn), None)
        loc = _strip(d.get("InstallLocation")) if isinstance(d, dict) else None
        if not loc or not _in_dirs(loc, game.dirs) or not d.get("AppName"):
            continue
        q = lambda v: urllib.parse.quote(str(v), safe="")
        if d.get("CatalogNamespace") and d.get("CatalogItemId"):
            return (f"com.epicgames.launcher://apps/{q(d['CatalogNamespace'])}%3A{q(d['CatalogItemId'])}"
                    f"%3A{q(d['AppName'])}?action=launch&silent=true")
        return f"com.epicgames.launcher://apps/{q(d['AppName'])}?action=launch&silent=true"
    return None


def _riot_client():
    data = read_json(os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Riot Games",
                                  "RiotClientInstalls.json"), {}) or {}
    for k in ("rc_default", "rc_live"):
        p = data.get(k) if isinstance(data, dict) else None
        if p and str(p).lower().endswith(".exe") and os.path.isfile(p):
            return os.path.normpath(p)
    return None


def _battlenet_exe():
    if not IS_WIN:
        return None
    for e in Scanner().uninstall():
        if (e.get("DisplayName") or "").lower() == "battle.net" and _strip(e.get("InstallLocation")):
            p = os.path.join(_strip(e["InstallLocation"]), "Battle.net.exe")
            if os.path.isfile(p):
                return p
    p = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Battle.net", "Battle.net.exe")
    return p if os.path.isfile(p) else None


def _ubisoft_uri(game):
    if not IS_WIN:
        return None
    base = r"SOFTWARE\Ubisoft\Launcher\Installs"
    for sub in reg_subkeys(winreg.HKEY_LOCAL_MACHINE, base, winreg.KEY_WOW64_32KEY):
        d = _strip(reg_value(winreg.HKEY_LOCAL_MACHINE, base + "\\" + sub, "InstallDir", winreg.KEY_WOW64_32KEY))
        if sub.isdigit() and d and _in_dirs(d, game.dirs):
            return f"uplay://launch/{sub}/0"
    return None


def launch_candidates(game):
    """Ways to start `game`, best first: ("uri", link) or ("exe", path, arguments)."""
    plats = game.platforms or []
    if "Steam" in plats:
        appid = steam_appid(game)
        if appid and appid.isdigit():
            yield "uri", f"steam://rungameid/{appid}"
    if "Epic Games" in plats:
        uri = _epic_uri(game)
        if uri:
            yield "uri", uri
    if "Riot Games" in plats and game.name in RIOT_PRODUCTS:
        client = _riot_client()
        if client:
            yield "exe", client, f"--launch-product={RIOT_PRODUCTS[game.name]} --launch-patchline=live"
    if "Battle.net" in plats and game.name in BATTLENET_CODES:
        bnet = _battlenet_exe()
        if bnet:
            yield "exe", bnet, f'--exec="launch {BATTLENET_CODES[game.name]}"'
    if "Ubisoft" in plats:
        uri = _ubisoft_uri(game)
        if uri:
            yield "uri", uri
    if "Xbox" in plats:  # PC Game Pass titles start through their helper
        for d in game.dirs:
            helper = os.path.join(d, "gamelaunchhelper.exe")
            if os.path.isfile(helper):
                yield "exe", helper, ""
    exe = find_main_exe(game)
    if exe:
        yield "exe", exe, ""


def _start(target, args="", cwd=None):
    os.startfile(target, "open", args or "", cwd)  # Windows only; also handles games that need admin


def launch_game(game, opener=None):
    """Start `game`. Returns True if something was started. Never runs anything but a known
    launcher link, a launcher's exe, or an exe inside the game's own folders."""
    opener = opener or (_start if IS_WIN else None)
    if not opener:
        return False
    for c in launch_candidates(game):
        try:
            if c[0] == "uri":
                if not c[1].startswith(LAUNCH_SCHEMES):
                    continue
                opener(c[1])
                return True
            path, args = c[1], c[2]
            if not path.lower().endswith(".exe") or not os.path.isfile(path):
                continue
            launcher = path in (_riot_client(), _battlenet_exe())
            if not launcher and not _in_dirs(path, game.dirs) and npath(path) not in {npath(e) for e in game.exes}:
                continue
            opener(path, args, os.path.dirname(path))
            return True
        except Exception:
            continue  # this way didn't work: try the next one
    return False


# ----------------------------------------------------------------------------
# Where game art comes from (best first). Kept separate from the image code so it's testable.
# ----------------------------------------------------------------------------
def _top_files(d, exts, limit=200):
    out = []
    for f in listdir(d)[:limit]:
        if f.lower().endswith(exts) and os.path.isfile(os.path.join(d, f)):
            out.append(os.path.join(d, f))
    return out


def _xbox_logos(d):
    """Logo images listed in an Xbox / Game Pass game's MicrosoftGame.config (largest first)."""
    cfg = read_text(os.path.join(d, "MicrosoftGame.config"))
    out = []
    for attr in ("Square150x150Logo", "StoreLogo", "Square44x44Logo"):
        m = re.search(attr + r'\s*=\s*"([^"]+)"', cfg)
        if not m:
            continue
        rel = m.group(1).replace("\\", os.sep).replace("/", os.sep)
        base, ext = os.path.splitext(os.path.join(d, rel))
        folder = os.path.dirname(base)
        stem = os.path.basename(base).lower()
        found = [os.path.join(folder, f) for f in listdir(folder)
                 if f.lower().startswith(stem) and f.lower().endswith(ext.lower() or ".png")]
        found.sort(key=lambda f: -os.path.getsize(f))
        out += found
    return out


def icon_sources(game, seen_exe=None):
    """Files a game's icon can come from, best first: the exe it really ran from, its launch exe,
    an exe named like the game, the main exe, its .ico files, then Xbox logos."""
    out, seen = [], set()

    def add(p):
        if p and os.path.isfile(p) and npath(p) not in seen and not Monitor.IGNORE.search(os.path.basename(p)):
            seen.add(npath(p))
            out.append(p)
    add(seen_exe)
    for e in game.exes:
        add(e)
    gk = name_key(game.name)
    for d in game.dirs:
        for e in _top_files(d, (".exe",)):
            stem = name_key(os.path.splitext(os.path.basename(e))[0])
            if stem and len(stem) >= 3 and (stem in gk or gk in stem):
                add(e)
    add(find_main_exe(Game(game.name, game.platforms, game.dirs)))  # the folder's main exe, by its own merits
    for d in game.dirs:
        for f in sorted(_top_files(d, (".ico",)), key=lambda f: (not os.path.basename(f).lower().startswith("goggame"), f)):
            add(f)
        for f in _xbox_logos(d):
            add(f)
    return out


def steam_custom_grid(appid):
    """The cover you picked yourself in Steam (Library > Manage > Set custom artwork), if any."""
    root = steam_root()
    if not root or not appid:
        return []
    out = []
    users = os.path.join(root, "userdata")
    for u in listdir(users):
        grid = os.path.join(users, u, "config", "grid")
        for ext in (".png", ".jpg", ".jpeg"):
            p = os.path.join(grid, f"{appid}p{ext}")
            if os.path.isfile(p):
                out.append(p)
    return out


def steam_store_appid(name):
    """Look a non-Steam game up on the Steam store, for its cover. Only an exact (or edition-suffix)
    name match counts, like Twitch categories. Returns the app id or None."""
    for term in known_names(name):
        st, d = http("GET", "https://store.steampowered.com/api/storesearch/",
                     params={"term": term, "l": "english", "cc": "US"}, timeout=8)
        if st != 200 or not isinstance(d, dict):
            return None
        for item in d.get("items") or []:
            if item.get("id") and same_game(name, str(item.get("name") or "")):
                return str(item["id"])
    return None


def cover_sources(game):
    """Where a game's cover can come from, best first: ("file", path), ("url", url) or ("twitch", None)."""
    appid = steam_appid(game) if "Steam" in game.platforms else None
    out = [("file", p) for p in steam_custom_grid(appid)]
    root = steam_root()
    if appid and root:
        lc = os.path.join(root, "appcache", "librarycache")
        out += [("file", os.path.join(lc, f"{appid}_library_600x900_2x.jpg")),
                ("file", os.path.join(lc, f"{appid}_library_600x900.jpg"))]
        for r, _dirs, files in os.walk(os.path.join(lc, appid)):  # newer Steam: librarycache/<appid>/...
            out += [("file", os.path.join(r, f)) for f in sorted(files) if f.startswith("library_600x900")]
    if appid:
        out += steam_cdn_covers(appid)
    out.append(("twitch", None))
    if not appid:
        out.append(("steam_search", None))  # Epic / GOG / Xbox... games that are also on Steam
    return out


def steam_asset_covers(appid):
    """Newer Steam games keep their cover under a hashed path that only the store API knows."""
    q = {"ids": [{"appid": int(appid)}], "context": {"language": "english", "country_code": "US"},
         "data_request": {"include_assets": True}}
    st, d = http("GET", "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/",
                 params={"input_json": json.dumps(q)}, timeout=8)
    items = ((d or {}).get("response") or {}).get("store_items") or [] if st == 200 and isinstance(d, dict) else []
    a = (items[0].get("assets") or {}) if items else {}
    fmt = str(a.get("asset_url_format") or "")
    if not fmt.startswith(f"steam/apps/{appid}/"):
        return []
    return [("url", "https://shared.akamai.steamstatic.com/store_item_assets/" + fmt.replace("${FILENAME}", a[k]))
            for k in ("library_capsule_2x", "library_capsule")
            if re.fullmatch(r"[0-9a-f]{40}/[\w.-]+", str(a.get(k) or ""))]


def steam_cdn_covers(appid):
    return [("steam_assets", appid), ("url", f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{appid}/library_600x900_2x.jpg"),
            ("url", f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_600x900_2x.jpg"),
            ("url", f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_600x900.jpg")]


if IS_WIN:
    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                    ("Data4", ctypes.c_ubyte * 8)]

    class _ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                    ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]

    class _BITMAP(ctypes.Structure):
        _fields_ = [("bmType", wintypes.LONG), ("bmWidth", wintypes.LONG), ("bmHeight", wintypes.LONG),
                    ("bmWidthBytes", wintypes.LONG), ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD),
                    ("bmBits", ctypes.c_void_p)]

    class _BITMAPINFO(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD), ("bmiColors", wintypes.DWORD * 4)]

    class _WinImaging:
        """Icon extraction (user32/gdi32) and JPG/PNG scaling (GDI+), all via ctypes."""

        def __init__(self):
            W = wintypes
            u = self.u = ctypes.WinDLL("user32")
            g = self.gdi = ctypes.WinDLL("gdi32")
            u.PrivateExtractIconsW.argtypes = [W.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                               ctypes.POINTER(W.HICON), ctypes.POINTER(W.UINT), W.UINT, W.UINT]
            u.PrivateExtractIconsW.restype = W.UINT
            u.GetIconInfo.argtypes = [W.HICON, ctypes.POINTER(_ICONINFO)]
            u.GetIconInfo.restype = W.BOOL
            u.DestroyIcon.argtypes = [W.HICON]
            u.GetDC.argtypes = [W.HWND]
            u.GetDC.restype = W.HDC
            u.ReleaseDC.argtypes = [W.HWND, W.HDC]
            g.GetObjectW.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p]
            g.GetObjectW.restype = ctypes.c_int
            g.GetDIBits.argtypes = [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p,
                                    ctypes.POINTER(_BITMAPINFO), W.UINT]
            g.GetDIBits.restype = ctypes.c_int
            g.DeleteObject.argtypes = [W.HANDLE]

            gp = self.gp = ctypes.WinDLL("gdiplus")

            class _StartupInput(ctypes.Structure):
                _fields_ = [("GdiplusVersion", ctypes.c_uint32), ("DebugEventCallback", ctypes.c_void_p),
                            ("SuppressBackgroundThread", W.BOOL), ("SuppressExternalCodecs", W.BOOL)]
            vp, P = ctypes.c_void_p, ctypes.POINTER
            gp.GdiplusStartup.argtypes = [P(ctypes.c_size_t), P(_StartupInput), vp]
            gp.GdipCreateBitmapFromFile.argtypes = [W.LPCWSTR, P(vp)]
            gp.GdipGetImageWidth.argtypes = [vp, P(ctypes.c_uint)]
            gp.GdipGetImageHeight.argtypes = [vp, P(ctypes.c_uint)]
            gp.GdipCreateBitmapFromScan0.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, vp, P(vp)]
            gp.GdipGetImageGraphicsContext.argtypes = [vp, P(vp)]
            gp.GdipSetInterpolationMode.argtypes = [vp, ctypes.c_int]
            gp.GdipSetPixelOffsetMode.argtypes = [vp, ctypes.c_int]
            gp.GdipDrawImageRectRectI.argtypes = [vp, vp] + [ctypes.c_int] * 9 + [vp, vp, vp]
            gp.GdipDeleteGraphics.argtypes = [vp]
            gp.GdipDisposeImage.argtypes = [vp]
            gp.GdipSaveImageToFile.argtypes = [vp, W.LPCWSTR, P(_GUID), vp]
            self.token = ctypes.c_size_t()
            si = _StartupInput(1, None, False, False)
            if gp.GdiplusStartup(ctypes.byref(self.token), ctypes.byref(si), None) != 0:
                raise OSError("GDI+ unavailable")
            self.png = _GUID(0x557CF406, 0x1A04, 0x11D3, (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))

        def _bits(self, hdc, hbm, w, h):
            bmi = _BITMAPINFO()
            bmi.biSize = 40
            bmi.biWidth, bmi.biHeight = w, -h  # top-down rows
            bmi.biPlanes, bmi.biBitCount, bmi.biCompression = 1, 32, 0
            buf = (ctypes.c_ubyte * (w * h * 4))()
            if not self.gdi.GetDIBits(hdc, hbm, 0, h, buf, ctypes.byref(bmi), 0):
                return None
            return bytearray(buf)

        def icon_png(self, exe, size, dst):
            hicon = wintypes.HICON()
            if not self.u.PrivateExtractIconsW(exe, 0, size, size, ctypes.byref(hicon), None, 1, 0) or not hicon:
                return False
            ii = _ICONINFO()
            try:
                if not self.u.GetIconInfo(hicon, ctypes.byref(ii)) or not ii.hbmColor:
                    return False
                bm = _BITMAP()
                self.gdi.GetObjectW(ii.hbmColor, ctypes.sizeof(_BITMAP), ctypes.byref(bm))
                w, h = bm.bmWidth, abs(bm.bmHeight)
                hdc = self.u.GetDC(None)
                try:
                    px_ = self._bits(hdc, ii.hbmColor, w, h)
                    if px_ is None:
                        return False
                    if not any(px_[3::4]):  # old icon without alpha: use the mask
                        mask = self._bits(hdc, ii.hbmMask, w, h) if ii.hbmMask else None
                        for i in range(0, len(px_), 4):
                            px_[i + 3] = 0 if (mask and mask[i]) else 255
                finally:
                    self.u.ReleaseDC(None, hdc)
                px_[0::4], px_[2::4] = px_[2::4], px_[0::4]  # BGRA -> RGBA
                with open(dst, "wb") as f:
                    f.write(png_bytes(w, h, bytes(px_)))
                return True
            finally:
                for hbm in (ii.hbmColor, ii.hbmMask):
                    if hbm:
                        self.gdi.DeleteObject(hbm)
                self.u.DestroyIcon(hicon)

        def fit_png(self, src, dst, w, h):
            gp, vp = self.gp, ctypes.c_void_p
            img = vp()
            if gp.GdipCreateBitmapFromFile(src, ctypes.byref(img)) != 0 or not img:
                return False
            try:
                iw, ih = ctypes.c_uint(), ctypes.c_uint()
                gp.GdipGetImageWidth(img, ctypes.byref(iw))
                gp.GdipGetImageHeight(img, ctypes.byref(ih))
                if not iw.value or not ih.value:
                    return False
                scale = max(w / iw.value, h / ih.value)
                sw, sh = int(round(w / scale)), int(round(h / scale))
                sx, sy = (iw.value - sw) // 2, (ih.value - sh) // 2
                bmp, gr = vp(), vp()
                if gp.GdipCreateBitmapFromScan0(w, h, 0, 0x26200A, None, ctypes.byref(bmp)) != 0:
                    return False
                try:
                    gp.GdipGetImageGraphicsContext(bmp, ctypes.byref(gr))
                    gp.GdipSetInterpolationMode(gr, 7)   # high quality bicubic
                    gp.GdipSetPixelOffsetMode(gr, 2)     # high quality
                    gp.GdipDrawImageRectRectI(gr, img, 0, 0, w, h, sx, sy, sw, sh, 2, None, None, None)
                    gp.GdipDeleteGraphics(gr)
                    return gp.GdipSaveImageToFile(bmp, dst, ctypes.byref(self.png), None) == 0
                finally:
                    gp.GdipDisposeImage(bmp)
            finally:
                gp.GdipDisposeImage(img)


class Imaging:
    """Game art via Windows' own APIs. Elsewhere (tests, other OS) there is simply no art."""

    def __init__(self):
        self.win = None
        if IS_WIN:
            try:
                self.win = _WinImaging()
            except Exception:
                self.win = None

    def icon_png(self, src, size, dst):
        """Icon from an exe/.ico (or a logo image), sharp at `size`: extracted large, then scaled
        down with high-quality bicubic instead of letting Windows pick a blurry small one."""
        if not self.win:
            return False
        try:
            if not src.lower().endswith((".exe", ".ico")):
                return self.win.fit_png(src, dst, size, size)
            tmp = dst + ".big.png"
            try:
                if self.win.icon_png(src, 256, tmp) and self.win.fit_png(tmp, dst, size, size):
                    return True
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            return bool(self.win.icon_png(src, size, dst))
        except Exception:
            return False

    def fit_png(self, src, dst, w, h):
        try:
            return bool(self.win and self.win.fit_png(src, dst, w, h))
        except Exception:
            return False


def download(url, dst, limit=8 * 1024 * 1024):
    if urllib.parse.urlsplit(url).scheme != "https":
        return False
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"TwitchGameChanger/{APP_VERSION}"})
        with urllib.request.urlopen(req, timeout=15) as r:
            if r.status != 200:
                return False
            data = r.read(limit + 1)
        if len(data) > limit or len(data) < 256:
            return False
        with open(dst, "wb") as f:
            f.write(data)
        return True
    except Exception:
        return False


class ArtStore:
    """Finds, converts and caches game icons and covers in a background thread.
    The UI only ever loads small ready-made PNGs from disk."""
    RETRY_AFTER = 7 * 24 * 3600
    MISSES = 2    # bump when there are new places to find art: games without any are tried once more
    VERSION = 3   # bump when art gets better or changes size: older cached images and misses are made again

    def __init__(self, twitch, post, icon_px, cover_w, cover_h):
        ART_DIR.mkdir(parents=True, exist_ok=True)
        self.twitch, self.post = twitch, post
        self.icon_px, self.cover_w, self.cover_h = icon_px, cover_w, cover_h
        self.index = read_json(ART_DIR / "index.json", {}) or {}
        self.lock = threading.Lock()
        self.q = queue.PriorityQueue()
        self.seq = 0
        self.pending = set()
        self.images = {}       # (kind, key) -> PNG path, or None for a known miss
        self.remade = set()
        self.seen_exe = {}     # key -> exe the game was seen running from
        self._thread = None

    def path(self, kind, key):
        size = f"{self.icon_px}" if kind == "icon" else f"{self.cover_w}x{self.cover_h}"
        return ART_DIR / f"{kind}_{key}_{size}_v{self.VERSION}.png"

    def get(self, kind, game):
        """Logic thread: path of the ready-made PNG, or None (and queue the work)."""
        key = name_key(game.name)
        ik = (kind, key)
        if ik in self.images:
            return self.images[ik]
        p = self.path(kind, key)
        if p.exists():
            self.images[ik] = str(p)
            return self.images[ik]
        with self.lock:
            entry = self.index.get(f"{kind}:{key}")
        if entry:
            fresh = (time.time() - entry.get("t", 0) < self.RETRY_AFTER and entry.get("v") == self.VERSION
                     and (entry.get("ok") or entry.get("m") == self.MISSES))
            twitch_new = kind == "cover" and self.twitch.connected and not entry.get("tw")
            remake = entry.get("ok") and ik not in self.remade   # made before, at another size
            if remake:
                self.remade.add(ik)
            if fresh and not twitch_new and not remake:
                self.images[ik] = None
                return None
        self.request(kind, game)
        return None

    def request(self, kind, game):
        key = name_key(game.name)
        if (kind, key) in self.pending:
            return
        self.pending.add((kind, key))
        self.seq += 1
        snapshot = Game(game.name, game.platforms, game.dirs, game.exes, game.manual)
        self.q.put((0 if kind == "icon" else 1, self.seq, kind, key, snapshot))
        if not self._thread:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def note_exe(self, game, exe):
        """UI thread: the game was seen running from `exe`. If it has no icon yet, try that exe."""
        key = name_key(game.name)
        if not exe or self.seen_exe.get(key) == exe:
            return
        self.seen_exe[key] = exe
        with self.lock:
            entry = self.index.get(f"icon:{key}")
        if entry and not entry.get("ok"):
            self.images.pop(("icon", key), None)
            self.request("icon", game)

    def forget_misses(self):
        """After connecting Twitch, try again for games that had no cover."""
        self.images = {k: v for k, v in self.images.items() if v is not None}

    def loaded(self, kind, key):
        """UI thread: forget the cached miss so the next draw picks the file up."""
        self.pending.discard((kind, key))
        self.images.pop((kind, key), None)

    def _clean_old(self):
        """Delete art made by older versions (it's only a cache; it's made again, better)."""
        suffix = f"_v{self.VERSION}.png"
        for f in listdir(ART_DIR):
            if f.startswith(("icon_", "cover_")) and f.endswith(".png") and not f.endswith(suffix):
                try:
                    os.remove(ART_DIR / f)
                except OSError:
                    pass

    def _run(self):
        self._clean_old()
        imaging = Imaging()
        while True:
            _, _, kind, key, game = self.q.get()
            ok = False
            try:
                ok = self._make_icon(imaging, game, key) if kind == "icon" else self._make_cover(imaging, game, key)
            except Exception:
                ok = False
            with self.lock:
                self.index[f"{kind}:{key}"] = {"ok": ok, "t": time.time(), "tw": self.twitch.connected, "v": self.VERSION,
                                               "m": self.MISSES}
                write_json(ART_DIR / "index.json", self.index)
            self.post("art", (kind, key))

    def _make_icon(self, imaging, game, key):
        dst = str(self.path("icon", key))
        return any(imaging.icon_png(src, self.icon_px, dst) for src in icon_sources(game, self.seen_exe.get(key)))

    def _make_cover(self, imaging, game, key):
        dst = str(self.path("cover", key))
        tmp = str(ART_DIR / f"_dl_{key}.img")
        big = self.cover_w > 285
        sources = cover_sources(game)
        while sources:
            kind, src = sources.pop(0)
            if kind == "file":
                if os.path.isfile(src) and imaging.fit_png(src, dst, self.cover_w, self.cover_h):
                    return True
                continue
            if kind == "steam_assets":
                sources = steam_asset_covers(src) + sources
                continue
            if kind == "steam_search":
                appid = steam_store_appid(game.name)
                if appid:
                    sources = steam_cdn_covers(appid) + sources
                continue
            if kind == "twitch":
                src = self.twitch.box_art(game.name, 570 if big else 285, 760 if big else 380)
                if not src:
                    continue
            try:
                if download(src, tmp) and imaging.fit_png(tmp, dst, self.cover_w, self.cover_h):
                    return True
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        return False


# ----------------------------------------------------------------------------
# Updates
# ----------------------------------------------------------------------------
def parse_version(v):
    try:
        parts = (v or "").lstrip("vV").split(".")
        return tuple(int(re.sub(r"\D", "", p) or 0) for p in (parts + ["0", "0"])[:3])
    except Exception:
        return (0, 0, 0)


def check_for_update(force=False):
    last = (read_json(UPDATE_CHECK_FILE, {}) or {}).get("last_check", 0)
    if not force and time.time() - last < 24 * 3600:
        return None
    st, d = http("GET", GITHUB_API_URL, timeout=10)
    write_json(UPDATE_CHECK_FILE, {"last_check": time.time()})
    if st != 200 or not d:
        return {"error": True} if force else None
    latest = d.get("tag_name", "")
    if parse_version(latest) <= parse_version(APP_VERSION) or release_asset(d, OLD_APP_ASSET):
        return {"available": False}
    exe = release_asset(d, INSTALLER_ASSET)
    return {"available": True, "version": latest.lstrip("vV"), "notes": d.get("body") or "",
            "url": exe, "sums": release_asset(d, SUMS_ASSET), "page": d.get("html_url") or RELEASES_URL}


def release_asset(release, name):
    """Download URL of the release file called exactly `name` (HTTPS only), or None."""
    for a in release.get("assets") or []:
        url = a.get("browser_download_url") or ""
        if a.get("name") == name and urllib.parse.urlsplit(url).scheme == "https":
            return url
    return None


class UpdateError(Exception):
    """An update problem with a message that can be shown as-is."""


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise UpdateError("The download tried to leave HTTPS, so it was stopped.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_url(url, timeout):
    if urllib.parse.urlsplit(url or "").scheme != "https":
        raise UpdateError("The download tried to leave HTTPS, so it was stopped.")
    opener = urllib.request.build_opener(_HttpsOnlyRedirect)
    return opener.open(urllib.request.Request(url, headers={"User-Agent": f"TwitchGameChanger/{APP_VERSION}"}),
                       timeout=timeout)


def parse_sums(text, name):
    """The SHA-256 listed for `name` in a SHA256SUMS file (lowercase hex), or None."""
    for line in (text or "").splitlines():
        m = re.match(r"^\s*([0-9A-Fa-f]{64})\s+\*?(.+?)\s*$", line)
        if m and m.group(2) == name:
            return m.group(1).lower()
    return None


def download_update(url, sums_url, progress):
    """Download the installer and check it against the release's SHA256SUMS.txt.
    Returns its path, or raises UpdateError. A file that fails the check is deleted."""
    bad_sums = "This release's checksum is missing or broken, so the update can't be verified and wasn't installed."
    if not url:
        raise UpdateError("No installer attached to this release. Use the release page.")
    if not sums_url:
        raise UpdateError(bad_sums)
    try:
        with _open_url(sums_url, 20) as r:
            raw = r.read(65537)
    except UpdateError:
        raise
    except urllib.error.HTTPError as e:
        raise UpdateError(bad_sums if e.code == 404 else "Download failed. Check your internet and try again.")
    except Exception:
        raise UpdateError("Download failed. Check your internet and try again.")
    expected = parse_sums(raw.decode("utf-8", "replace") if len(raw) <= 65536 else "", INSTALLER_ASSET)
    if not expected:
        raise UpdateError(bad_sums)

    target = APP_DIR / "TwitchGameChangerInstaller_Update.exe"
    ok = False
    try:
        h = hashlib.sha256()
        try:
            with _open_url(url, 60) as r, open(target, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    if total:
                        progress(min(1.0, done / total))
        except UpdateError:
            raise
        except Exception:
            raise UpdateError("Download failed. Check your internet and try again.")
        if h.hexdigest() != expected:
            raise UpdateError("The download doesn't match the release's checksum. "
                              "It was deleted and not run. Get the update from the release page.")
        ok = True
        return str(target)
    finally:
        if not ok:
            try:
                os.remove(target)
            except OSError:
                pass


# ----------------------------------------------------------------------------
# Windows niceties: tray icon, dark title bar, DPI (all via ctypes)
# ----------------------------------------------------------------------------
class Tray:
    """Native Windows tray icon (replaces pystray + Pillow)."""
    WM_TRAY = 0x8001
    WM_WAKE = 0x8002

    def __init__(self, tooltip, on_event, menu_items):
        self.tooltip = tooltip
        self.on_event = on_event
        self.menu_items = menu_items
        self.hwnd = None
        self.ok = False
        self._ready = threading.Event()
        self._jobs = queue.Queue()

    def start(self):
        if not IS_WIN:
            return False
        threading.Thread(target=self._run, daemon=True).start()
        self._ready.wait(5)
        return self.ok

    def notify(self, title, text):
        self._jobs.put(("balloon", title, text))
        self._wake()

    def set_tooltip(self, text):
        self._jobs.put(("tip", text))
        self._wake()

    def stop(self):
        if self.hwnd:
            self.u32.PostMessageW(self.hwnd, 0x0010, 0, 0)  # WM_CLOSE

    def _wake(self):
        if self.hwnd:
            self.u32.PostMessageW(self.hwnd, self.WM_WAKE, 0, 0)

    def _run(self):
        try:
            self._setup()
        except Exception:
            self.ok = False
            self._ready.set()
            return
        msg = wintypes.MSG()
        while self.u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self.u32.TranslateMessage(ctypes.byref(msg))
            self.u32.DispatchMessageW(ctypes.byref(msg))

    def _setup(self):
        W = wintypes
        LRESULT = ctypes.c_ssize_t
        u32 = self.u32 = ctypes.WinDLL("user32")
        sh = self.sh = ctypes.WinDLL("shell32")
        k32 = ctypes.WinDLL("kernel32")
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON),
                        ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH), ("lpszMenuName", W.LPCWSTR),
                        ("lpszClassName", W.LPCWSTR)]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [("cbSize", W.DWORD), ("hWnd", W.HWND), ("uID", W.UINT), ("uFlags", W.UINT),
                        ("uCallbackMessage", W.UINT), ("hIcon", W.HICON), ("szTip", ctypes.c_wchar * 128),
                        ("dwState", W.DWORD), ("dwStateMask", W.DWORD), ("szInfo", ctypes.c_wchar * 256),
                        ("uVersion", W.UINT), ("szInfoTitle", ctypes.c_wchar * 64), ("dwInfoFlags", W.DWORD),
                        ("guidItem", ctypes.c_ubyte * 16), ("hBalloonIcon", W.HICON)]
        self.NID = NOTIFYICONDATAW

        u32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        u32.DefWindowProcW.restype = LRESULT
        u32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        u32.RegisterClassW.restype = W.ATOM
        u32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
        u32.CreateWindowExW.restype = W.HWND
        u32.GetMessageW.argtypes = [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
        u32.GetMessageW.restype = ctypes.c_int
        u32.TranslateMessage.argtypes = [ctypes.POINTER(W.MSG)]
        u32.DispatchMessageW.argtypes = [ctypes.POINTER(W.MSG)]
        u32.DispatchMessageW.restype = LRESULT
        u32.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        u32.PostMessageW.restype = W.BOOL
        u32.DestroyWindow.argtypes = [W.HWND]
        u32.PostQuitMessage.argtypes = [ctypes.c_int]
        u32.CreatePopupMenu.restype = W.HMENU
        u32.AppendMenuW.argtypes = [W.HMENU, W.UINT, ctypes.c_size_t, W.LPCWSTR]
        u32.TrackPopupMenu.argtypes = [W.HMENU, W.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND, ctypes.c_void_p]
        u32.TrackPopupMenu.restype = ctypes.c_int
        u32.DestroyMenu.argtypes = [W.HMENU]
        u32.SetForegroundWindow.argtypes = [W.HWND]
        u32.GetCursorPos.argtypes = [ctypes.POINTER(W.POINT)]
        u32.RegisterWindowMessageW.argtypes = [W.LPCWSTR]
        u32.RegisterWindowMessageW.restype = W.UINT
        u32.LoadImageW.argtypes = [W.HINSTANCE, W.LPCWSTR, W.UINT, ctypes.c_int, ctypes.c_int, W.UINT]
        u32.LoadImageW.restype = W.HANDLE
        u32.LoadIconW.argtypes = [W.HINSTANCE, ctypes.c_void_p]
        u32.LoadIconW.restype = W.HICON
        sh.Shell_NotifyIconW.argtypes = [W.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        sh.Shell_NotifyIconW.restype = W.BOOL
        sh.ExtractIconExW.argtypes = [W.LPCWSTR, ctypes.c_int, ctypes.POINTER(W.HICON), ctypes.POINTER(W.HICON), W.UINT]
        sh.ExtractIconExW.restype = W.UINT
        k32.GetModuleHandleW.argtypes = [W.LPCWSTR]
        k32.GetModuleHandleW.restype = W.HMODULE

        self._taskbar_created = u32.RegisterWindowMessageW("TaskbarCreated")
        self._proc = WNDPROC(self._wndproc)  # keep a reference!
        hinst = k32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "TwitchGameChangerTray"
        u32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = u32.CreateWindowExW(0, wc.lpszClassName, APP_NAME, 0, 0, 0, 0, 0, None, None, hinst, None)
        if not self.hwnd:
            raise OSError("tray window")

        self.hicon = None
        ico = resource_path(ICON_FILE)
        if ico:
            self.hicon = u32.LoadImageW(None, ico, 1, 0, 0, 0x10 | 0x40)  # IMAGE_ICON, LR_LOADFROMFILE|LR_DEFAULTSIZE
        if not self.hicon and getattr(sys, "frozen", False):
            small = W.HICON()
            if sh.ExtractIconExW(sys.executable, 0, None, ctypes.byref(small), 1) and small.value:
                self.hicon = small.value
        if not self.hicon:
            self.hicon = u32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
        self.ok = bool(self._add())
        self._ready.set()

    def _nid(self, flags):
        nid = self.NID()
        nid.cbSize = ctypes.sizeof(self.NID)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = self.WM_TRAY
        nid.hIcon = self.hicon
        nid.szTip = self.tooltip[:127]
        return nid

    def _add(self):
        return self.sh.Shell_NotifyIconW(0, ctypes.byref(self._nid(0x1 | 0x2 | 0x4)))  # NIM_ADD

    def _wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg == self.WM_TRAY:
                ev = lp & 0xFFFF
                if ev in (0x0202, 0x0203):  # left click / double click
                    self.on_event("open")
                elif ev in (0x0205, 0x007B):  # right click / context menu
                    self._menu(hwnd)
                return 0
            if msg == self.WM_WAKE:
                self._drain()
                return 0
            if msg == self._taskbar_created:  # Explorer restarted
                self._add()
                return 0
            if msg == 0x0010:  # WM_CLOSE
                self.u32.DestroyWindow(hwnd)
                return 0
            if msg == 0x0002:  # WM_DESTROY
                self.sh.Shell_NotifyIconW(2, ctypes.byref(self._nid(0)))  # NIM_DELETE
                self.u32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return self.u32.DefWindowProcW(hwnd, msg, wp, lp)

    def _drain(self):
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                return
            if job[0] == "tip":
                self.tooltip = job[1]
                self.sh.Shell_NotifyIconW(1, ctypes.byref(self._nid(0x4)))  # NIM_MODIFY tip
            elif job[0] == "balloon":
                nid = self._nid(0x10)  # NIF_INFO
                nid.szInfoTitle = job[1][:63]
                nid.szInfo = job[2][:255]
                nid.dwInfoFlags = 0x1 | 0x10  # NIIF_INFO | NIIF_NOSOUND (no "ding" on stream)
                self.sh.Shell_NotifyIconW(1, ctypes.byref(nid))

    def _menu(self, hwnd):
        menu = self.u32.CreatePopupMenu()
        actions = {}
        for i, entry in enumerate(self.menu_items(), start=1):
            if entry is None:
                self.u32.AppendMenuW(menu, 0x800, 0, None)  # separator
                continue
            label, action, checked = entry
            actions[i] = action
            self.u32.AppendMenuW(menu, 0x0 | (0x8 if checked else 0), i, label)
        pt = wintypes.POINT()
        self.u32.GetCursorPos(ctypes.byref(pt))
        self.u32.SetForegroundWindow(hwnd)
        cmd = self.u32.TrackPopupMenu(menu, 0x100 | 0x80 | 0x2, pt.x, pt.y, 0, hwnd, None)
        self.u32.PostMessageW(hwnd, 0, 0, 0)
        self.u32.DestroyMenu(menu)
        if cmd in actions:
            self.on_event(actions[cmd])


# ----------------------------------------------------------------------------
# Stream tools (each one is off until you switch it on in Settings; off = no thread, no socket)
# ----------------------------------------------------------------------------
def irc_unescape(v):
    out, i = [], 0
    while i < len(v):
        c = v[i]
        if c == "\\" and i + 1 < len(v):
            out.append({"s": " ", ":": ";", "\\": "\\", "r": "\r", "n": "\n"}.get(v[i + 1], v[i + 1]))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def parse_irc(line):
    """'@tags :prefix CMD params :trailing' -> (tags, nick, cmd, params, trailing)."""
    tags = {}
    if line.startswith("@"):
        raw, _, line = line[1:].partition(" ")
        for kv in raw.split(";"):
            k, _, v = kv.partition("=")
            tags[k] = irc_unescape(v)
    nick = ""
    if line.startswith(":"):
        prefix, _, line = line[1:].partition(" ")
        nick = prefix.split("!", 1)[0]
    trailing = None
    if " :" in line:
        line, trailing = line.split(" :", 1)
    elif line.startswith(":"):
        line, trailing = "", line[1:]
    parts = line.split()
    return tags, nick, (parts[0] if parts else ""), parts[1:], trailing


TWITCH_EMOTE = "https://static-cdn.jtvnw.net/emoticons/v2/{}/static/dark/1.0"


def chat_parts(text, emote_tag, names):
    """Split a message into ("t", text) and ("e", url, code) parts. Twitch's own emotes come by
    position in the emotes tag; 7TV/BetterTTV emotes are whole words found in `names`."""
    spans = []
    for part in (emote_tag or "").split("/"):
        eid, _, ranges = part.partition(":")
        for r in ranges.split(",") if eid and ranges else ():
            a, _, b = r.partition("-")
            if a.isdigit() and b.isdigit():
                spans.append((int(a), int(b), TWITCH_EMOTE.format(eid)))
    spans.sort()
    out = []

    def words(s):
        for w in re.split(r"(\s+)", s):
            if not w:
                continue
            url = names.get(w) if not w.isspace() else None
            if url:
                out.append(("e", url, w))
            elif out and out[-1][0] == "t":
                out[-1] = ("t", out[-1][1] + w)
            else:
                out.append(("t", w))
    i = 0
    for a, b, url in spans:
        if a < i or b >= len(text):
            continue
        words(text[i:a])
        out.append(("e", url, text[a:b + 1]))
        i = b + 1
    words(text[i:])
    return out


def lzw_decode(data, min_size, npix):
    """GIF's LZW: codes -> colour indexes."""
    clear = 1 << min_size
    eoi = clear + 1
    base = [bytes([i]) for i in range(clear)] + [b"", b""]
    dic, size, prev = list(base), min_size + 1, None
    out = bytearray()
    acc = nb = i = 0
    while len(out) < npix:
        while nb < size:
            if i >= len(data):
                return out
            acc |= data[i] << nb
            nb += 8
            i += 1
        code = acc & ((1 << size) - 1)
        acc >>= size
        nb -= size
        if code == clear:
            dic, size, prev = list(base), min_size + 1, None
            continue
        if code == eoi:
            break
        if code < len(dic):
            entry = dic[code]
            if prev is not None:
                dic.append(prev + entry[:1])
        elif prev is not None:
            entry = prev + prev[:1]
            dic.append(entry)
        else:
            break
        out += entry
        prev = entry
        if len(dic) == 1 << size and size < 12:
            size += 1
    return out


def gif_frames(data, max_frames=48):
    """A GIF as full RGBA frames [(rgba, delay_ms)], composited the way browsers do. (w, h, frames)."""
    if data[:6] not in (b"GIF87a", b"GIF89a") or len(data) < 13:
        return None
    w, h, flags = struct.unpack("<HHB", data[6:11])
    pos, gct = 13, None
    if flags & 0x80:
        n = 3 << ((flags & 7) + 1)
        gct, pos = data[pos:pos + n], pos + n
    canvas = bytearray(w * h * 4)
    frames, delay, disposal, trans = [], 100, 0, None
    while pos < len(data) and len(frames) < max_frames:
        b = data[pos]
        pos += 1
        if b == 0x21:                                   # extension
            label = data[pos]
            pos += 1
            if label == 0xF9 and pos + 4 < len(data):  # graphic control: delay, disposal, transparency
                packed, d = data[pos + 1], data[pos + 2] | data[pos + 3] << 8
                delay, disposal = (d * 10 if d >= 2 else 100), (packed >> 2) & 7
                trans = data[pos + 4] if packed & 1 else None
            while pos < len(data) and data[pos]:
                pos += data[pos] + 1
            pos += 1
        elif b == 0x2C:                                 # an image
            x, y, fw, fh, f2 = struct.unpack("<HHHHB", data[pos:pos + 9])
            pos += 9
            ct = gct
            if f2 & 0x80:
                n = 3 << ((f2 & 7) + 1)
                ct, pos = data[pos:pos + n], pos + n
            min_code = data[pos]
            pos += 1
            chunks = []
            while pos < len(data) and data[pos]:
                chunks.append(data[pos + 1:pos + 1 + data[pos]])
                pos += data[pos] + 1
            pos += 1
            if not ct:
                return None
            idx = lzw_decode(b"".join(chunks), min_code, fw * fh)
            rows = list(range(fh))
            if f2 & 0x40:                                # interlaced row order
                rows = list(range(0, fh, 8)) + list(range(4, fh, 8)) + list(range(2, fh, 4)) + list(range(1, fh, 2))
            before = bytes(canvas) if disposal == 3 else None
            for r, row in enumerate(rows):
                cy = y + row
                if cy >= h:
                    continue
                line = idx[r * fw:(r + 1) * fw]
                for col, ci in enumerate(line):
                    cx = x + col
                    if ci == trans or cx >= w or ci * 3 + 2 >= len(ct):
                        continue
                    o = (cy * w + cx) * 4
                    canvas[o:o + 4] = bytes((ct[ci * 3], ct[ci * 3 + 1], ct[ci * 3 + 2], 255))
            frames.append((bytes(canvas), delay))
            if disposal == 2:                            # clear this frame's area for the next one
                for row in range(y, min(h, y + fh)):
                    o = (row * w + x) * 4
                    canvas[o:o + min(fw, w - x) * 4] = bytes(min(fw, w - x) * 4)
            elif disposal == 3 and before is not None:
                canvas[:] = before
            delay, disposal, trans = 100, 0, None
        else:
            break
    return w, h, frames


def shrink(w, h, rgba, k):
    """RGBA pixels at 1/k size: every k x k block becomes its average colour."""
    out = bytearray()
    for y in range(0, h // k * k, k):
        rows = [rgba[r * w * 4:(r + 1) * w * 4] for r in range(y, y + k)]
        for x in range(0, w // k * k * 4, k * 4):
            block = b"".join([row[x:x + k * 4] for row in rows])
            alpha = block[3::4]
            n = sum(alpha) // 255          # GIF pixels are either solid or empty (and then all zero)
            out += bytes((sum(block[0::4]) // n, sum(block[1::4]) // n, sum(block[2::4]) // n,
                          sum(alpha) // (k * k))) if n else b"\0\0\0\0"
    return bytes(out)


class Emotes:
    """Twitch, 7TV and BetterTTV emotes. Only the names are loaded up front; an image is downloaded
    the first time it appears in chat, as PNG (or GIF when animated: Tk shows its first frame)."""
    MAX_BYTES = 1024 * 1024

    def __init__(self, user_id, platform="twitch"):
        self.user_id, self.platform = user_id, platform
        self.imaging = Imaging() if platform == "kick" else None   # Kick's images only come in full size
        self.names = {}     # code -> image url
        self.data = {}      # url -> bytes or None
        self.lock = threading.Lock()

    def _json(self, url):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read(4 * 1024 * 1024))
        except Exception:
            return None

    def load(self):
        names = {}
        bttv = [self._json("https://api.betterttv.net/3/cached/emotes/global") or []]
        u = {}                   # BetterTTV has no Kick channels, only its global emotes work there
        if self.platform == "twitch":
            u = self._json(f"https://api.betterttv.net/3/cached/users/twitch/{self.user_id}") or {}
        bttv.append((u.get("channelEmotes") or []) + (u.get("sharedEmotes") or []))
        for group in bttv:
            for e in group if isinstance(group, list) else ():
                if e.get("code") and e.get("id"):
                    names[e["code"]] = f"https://cdn.betterttv.net/emote/{e['id']}/1x"
        sets = [(self._json("https://7tv.io/v3/emote-sets/global") or {}).get("emotes")]
        sets.append(((self._json(f"https://7tv.io/v3/users/{self.platform}/{self.user_id}") or {}).get("emote_set") or {}).get("emotes"))
        for group in sets:     # 7TV last: a channel's 7TV emote wins over a BetterTTV one with the same name
            for e in group or ():
                host = (e.get("data") or {}).get("host") or {}
                files = {f.get("name") for f in host.get("files") or ()}
                pick = next((f for f in ("1x.png", "1x.gif") if f in files), None)
                if e.get("name") and host.get("url") and pick:
                    names[e["name"]] = "https:" + host["url"] + "/" + pick if host["url"].startswith("//") else host["url"] + "/" + pick
        self.names = names

    MAX_ANIM_PIXELS = 128 * 64

    def _animated(self, b):
        """An animated GIF becomes ready-made PNG frames (Tk's own GIF frame loading uses ~10 MB each)."""
        g = gif_frames(b)
        if not g or len(g[2]) < 2 or g[0] * g[1] > self.MAX_ANIM_PIXELS:
            return None
        w, h, frames = g
        k = round(h / self.EMOTE_H) if self.imaging else 1
        if k > 1:
            frames = [(shrink(w, h, rgba, k), d) for rgba, d in frames]
            w, h = w // k, h // k
        return {"frames": [(base64.b64encode(png_bytes(w, h, rgba)).decode(), d) for rgba, d in frames]}

    EMOTE_H, BADGE_H = 32, 18

    def _still(self, b, height):
        """A full-size Kick image as a small PNG, or None."""
        w, h = struct.unpack(">II", b[16:24]) if b.startswith(b"\x89PNG") else struct.unpack("<HH", b[6:10])
        if not w or not h or max(w, h) > 4096:
            return None
        import tempfile
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            src, dst = os.path.join(d, "a"), os.path.join(d, "b.png")
            with open(src, "wb") as f:
                f.write(b)
            if not self.imaging.fit_png(src, dst, max(1, min(height * 4, round(w * height / h))), height):
                return None
            with open(dst, "rb") as f:
                return f.read()

    def fetch(self, url):
        with self.lock:
            if url in self.data:
                return
        b = None
        try:
            req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=6) as r:
                b = r.read(self.MAX_BYTES + 1)
            if len(b) > self.MAX_BYTES or not (b.startswith(b"\x89PNG") or b.startswith(b"GIF8")):
                b = None
            elif b.startswith(b"GIF8"):
                b = self._animated(b) or b
            if self.imaging and isinstance(b, bytes) and url.startswith(KICK_CDN):
                b = self._still(b, self.EMOTE_H if "/emotes/" in url else self.BADGE_H)
        except Exception:
            b = None
        with self.lock:
            if len(self.data) > 2000:
                self.data.clear()
            self.data[url] = b


class TwitchChat:
    """Reads your channel's chat anonymously (Twitch IRC over TLS, no extra permission). Messages go to
    the chat view; subs, gifts, raids and cheers also go to the activity feed."""
    HOST, PORT = "irc.chat.twitch.tv", 6697
    PLATFORM = "twitch"
    EVENT_KINDS = {"sub": "sub", "resub": "sub", "subgift": "gift", "submysterygift": "gift",
                   "giftpaidupgrade": "sub", "primepaidupgrade": "sub", "raid": "raid", "announcement": "note"}

    def __init__(self, login, user_id, post, emotes_on, twitch=None):
        self.login, self.post, self.twitch = login.lower(), post, twitch
        self.emotes = Emotes(user_id, self.PLATFORM) if emotes_on and user_id else None
        self.badges = {}    # "set/version" -> image url
        self.stop_ev = threading.Event()
        self.sock = None
        self.wait = 2       # seconds before connecting again; doubles while it keeps failing

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.stop_ev.set()
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass

    def _run(self):
        if self.emotes:
            self.emotes.load()
            if self.twitch:
                try:
                    self.badges = self.twitch.chat_badges()
                except Exception:
                    self.badges = {}
        while not self.stop_ev.is_set():
            self.post("chat_state", "connecting")
            try:
                self._session()
            except Exception:
                pass
            finally:
                try:
                    self.sock and self.sock.close()
                except OSError:
                    pass
            if self.stop_ev.is_set():
                return
            self.post("chat_state", "offline")
            self.stop_ev.wait(self.wait)
            self.wait = min(60, self.wait * 2)

    def _session(self):
        """Connect and read until the connection ends."""
        import ssl
        import random
        raw = socket.create_connection((self.HOST, self.PORT), timeout=15)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=self.HOST)
        self.sock.settimeout(400)   # Twitch pings about every 5 minutes
        nick = f"justinfan{random.randint(10000, 99999)}"
        self.sock.sendall(f"CAP REQ :twitch.tv/tags twitch.tv/commands\r\nPASS SCHMOOPIIE\r\nNICK {nick}\r\n"
                          f"JOIN #{self.login}\r\n".encode())
        buf = b""
        while not self.stop_ev.is_set():
            chunk = self.sock.recv(65536)
            if not chunk:
                return
            buf += chunk
            *lines, buf = buf.split(b"\r\n")
            for ln in lines:
                self._line(ln.decode("utf-8", "replace"))
            self.wait = 2

    def _line(self, line):
        if line.startswith("PING"):
            self.sock.sendall(b"PONG :tmi.twitch.tv\r\n")
            return
        tags, nick, cmd, params, text = parse_irc(line)
        if cmd == "ROOMSTATE" or cmd == "366":
            self.post("chat_state", "connected")
        elif cmd == "PRIVMSG" and text is not None:
            if text.startswith("\x01ACTION ") and text.endswith("\x01"):
                text = text[8:-1]
            name = tags.get("display-name") or nick
            if tags.get("bits"):
                n = int(tags["bits"]) if tags["bits"].isdigit() else 0
                self.post("stream_event", {"kind": "cheer", "text": f"{name} cheered {n:,} bit{'s' if n != 1 else ''}",
                                           "msg": text})
            if tags.get("first-msg") == "1":   # Twitch flags someone's first message ever in this channel
                self.post("stream_event", {"kind": "first", "text": f"{name} chatted for the first time", "msg": text})
            self._send(self._msg(tags, nick, name, text))
        elif cmd == "USERNOTICE":
            kind = self.EVENT_KINDS.get(tags.get("msg-id"))
            system = tags.get("system-msg") or ""
            if kind:
                ev = {"kind": kind, "text": system, "msg": text or ""}
                if kind == "raid":
                    ev["viewers"] = tags.get("msg-param-viewerCount")
                self.post("stream_event", ev)
                m = self._msg(tags, nick, tags.get("display-name") or nick, text or "")
                m["event"] = system
                self._send(m)
        elif cmd == "CLEARCHAT":
            self.post("chat_clear", text.lower() if text else None)
        elif cmd == "CLEARMSG":
            self.post("chat_delete", tags.get("target-msg-id"))

    def _msg(self, tags, nick, name, text):
        parts = chat_parts(text, tags.get("emotes"), self.emotes.names if self.emotes else {})
        badges = []
        if self.emotes:
            badges = [self.badges[b] for b in (tags.get("badges") or "").split(",") if b in self.badges][:4]
        else:
            parts = [("t", "".join(p[-1] if p[0] == "e" else p[1] for p in parts))]
        return {"id": tags.get("id"), "login": tags.get("login") or nick, "name": name, "badges": badges, "color": tags.get("color") or "", "parts": parts}

    EMOTE_WAIT = 1.0   # seconds a message with a never-seen emote waits for its image

    def _send(self, m):
        """Post a message right away, or, if it has images not downloaded yet, from a helper thread once
        they are (all at once, at most EMOTE_WAIT), so the IRC reader never stalls on a download."""
        todo = [u for u in dict.fromkeys(m["badges"] + [p[1] for p in m["parts"] if p[0] == "e"])
                if self.emotes and u not in self.emotes.data]
        if not todo:
            self.post("chat_msg", m)
            return

        def work():
            ts = [threading.Thread(target=self.emotes.fetch, args=(u,), daemon=True) for u in todo]
            for t in ts:
                t.start()
            end = time.monotonic() + self.EMOTE_WAIT
            for t in ts:
                t.join(max(0, end - time.monotonic()))
            self.post("chat_msg", m)
        threading.Thread(target=work, daemon=True).start()


class WebSocket:
    """Just enough of a WebSocket client (RFC 6455) to read a chat."""
    MAX = 4 * 1024 * 1024

    def __init__(self, url, origin):
        import ssl
        u = urllib.parse.urlsplit(url)
        if u.scheme != "wss" or not (u.hostname or "").endswith(".kick.com"):
            raise OSError("not a Kick address")
        raw = socket.create_connection((u.hostname, u.port or 443), timeout=15)
        try:
            self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname)
            self.sock.sendall((f"GET {u.path or '/'} HTTP/1.1\r\nHost: {u.hostname}\r\nOrigin: {origin}\r\n"
                               "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                               f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\n\r\n").encode())
            self.f = self.sock.makefile("rb")
            if b" 101 " not in self.f.readline(1024):
                raise OSError("no websocket")
            while self.f.readline(8192).strip():
                pass
        except Exception:
            raw.close()
            raise

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)   # wakes the reader: close() alone waits for its next message
        finally:
            self.sock.close()

    def send(self, text, op=1):
        b = text if isinstance(text, bytes) else text.encode()
        mask, n = os.urandom(4), len(b)
        size = bytes([0x80 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536 else b"\xff" + struct.pack(">Q", n)
        self.sock.sendall(bytes([0x80 | op]) + size + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(b)))

    def _read(self, n):
        b = self.f.read(n)
        if len(b) < n:
            raise OSError("connection closed")
        return b

    def recv(self):
        """The next text message, or None once the server closes."""
        out = b""
        while True:
            a, n = self._read(2)
            n &= 127
            if n > 125:
                n = struct.unpack(">H", self._read(2))[0] if n == 126 else struct.unpack(">Q", self._read(8))[0]
            if n + len(out) > self.MAX:
                raise OSError("message too big")
            b, op = self._read(n), a & 15
            if op == 8:
                return None
            if op == 9:
                self.send(b, 10)
            elif op < 3:
                out += b
                if a & 0x80:
                    return out.decode("utf-8", "replace")


KICK_EMOTE = re.compile(r"\[emote:(\d+):([^\]]*)\]")


class KickChat(TwitchChat):
    """Your Kick chat, read like a logged-out visitor on kick.com does (its official API only sends chat to
    web servers). Kick can change this without notice; the category, title and tags don't depend on it."""
    PLATFORM = "kick"
    REALTIME = "https://web.kick.com/api/v1/realtime"

    def _token(self, cid):
        st, d = http("POST", self.REALTIME + "/auth/connection", json_body={"client_id": cid})
        return d["data"]["token"]

    def _session(self):
        import uuid
        site = kick_site(self.login)
        room, chan, cid = site["chatroom"]["id"], site["id"], str(uuid.uuid4())
        st, d = http("POST", self.REALTIME + "/connection", json_body={
            "client": {"id": cid, "type": "web"}, "capabilities": {"accepted_providers": [{"provider": "centrifugo"}]}})
        url = next(c["credentials"]["url"] for c in d["data"]["connections"] if c["provider"] == "centrifugo")
        ws = self.sock = WebSocket(url, "https://kick.com")
        ws.sock.settimeout(90)   # the server pings about every 25 seconds
        ws.send(json.dumps({"id": 1, "connect": {"token": self._token(cid), "name": "js"}}))
        subs = (f"chatrooms.{room}.v2", f"chatrooms.{room}", f"chatroom_{room}", f"channel_{chan}")
        renew = None
        while not self.stop_ev.is_set():
            text = ws.recv()
            if text is None:
                return
            for line in text.split("\n"):
                m = json.loads(line) if line.strip() else None
                if m is None:
                    continue
                if not m:                        # {} is a ping, answered the same way
                    ws.send("{}")
                    if renew and time.monotonic() > renew:
                        renew = None
                        ws.send(json.dumps({"id": 3, "refresh": {"token": self._token(cid)}}))
                elif "error" in m:
                    raise OSError("refused")
                elif "connect" in m or "refresh" in m:
                    r = m.get("connect") or m.get("refresh") or {}
                    if r.get("ttl"):
                        renew = time.monotonic() + max(60, r["ttl"] - 120)
                    if "connect" in m:
                        for s in subs:
                            ws.send(json.dumps({"id": 2, "subscribe": {"channel": s}}))
                        self.post("chat_state", "connected")
                        self.wait = 2
                else:
                    ev = ((m.get("push") or {}).get("pub") or {}).get("data") or {}
                    try:
                        data = ev.get("data")
                        self._event(ev.get("event") or "", json.loads(data) if isinstance(data, str) else data or {})
                    except (KeyError, TypeError, ValueError, AttributeError):
                        pass                     # one odd event never drops the connection

    def _event(self, name, d):
        name = name.rsplit("\\", 1)[-1]
        if name == "ChatMessageEvent":
            self._send(self._chat(d))
        elif name == "MessageDeletedEvent":
            self.post("chat_delete", d["message"]["id"])
        elif name == "UserBannedEvent":
            self.post("chat_clear", d["user"]["slug"])
        elif name == "ChatroomClearEvent":
            self.post("chat_clear", None)
        elif name == "SubscriptionEvent":
            n = int(d.get("months") or 1)
            self._activity("sub", d["username"], f"{d['username']} subscribed" + (f" for {n} months" if n > 1 else ""))
        elif name == "GiftedSubscriptionsEvent":
            if (d.get("chunk_details") or {}).get("chunk_index"):
                return                           # a big gift comes in parts: only the first one counts
            who, n = d.get("gifter_username") or "Someone", int(d.get("gifted_total") or len(d.get("gifted_usernames") or ()) or 1)
            self._activity("gift", who, f"{who} gifted {n:,} sub{'' if n == 1 else 's'}")
        elif name == "StreamHostedEvent":
            who, n = d["user"]["username"], int(d["message"].get("numberOfViewers") or 0)
            self._activity("raid", who, f"{who} is hosting you with {n:,} viewer{'' if n == 1 else 's'}")
        elif name == "KicksGifted":
            who, g = d["sender"]["username"], d["gift"]
            self._activity("cheer", who, f"{who} sent {g.get('name') or 'a gift'} ({int(g.get('amount') or 0):,} Kicks)",
                           d.get("message") or "")

    def _activity(self, kind, who, text, msg=""):
        self.post("stream_event", {"kind": kind, "text": text, "msg": msg})
        self._send({"id": None, "login": who.lower(), "name": who, "badges": [], "color": "", "parts": [("t", msg)],
                    "event": text})

    def _chat(self, d):
        who, parts, text = d["sender"], [], d.get("content") or ""
        ident = who.get("identity") or {}
        names, at = self.emotes.names if self.emotes else {}, 0
        for e in KICK_EMOTE.finditer(text):
            parts += chat_parts(text[at:e.start()], "", names) if e.start() > at else []
            parts.append(("e", f"{KICK_CDN[0]}emotes/{e[1]}/fullsize", e[2]) if self.emotes else ("t", e[2]))
            at = e.end()
        parts += chat_parts(text[at:], "", names) if at < len(text) else []
        badges = []
        if self.emotes:
            for b in ident.get("badges") or ():
                have = [m for m in self.badges if m <= int(b.get("count") or 0)] if b.get("type") == "subscriber" else []
                badges += [self.badges[max(have)]] if have else []
            badges += [b["image_url"] for b in ident.get("badges_v2") or ()
                       if str(b.get("image_url") or "").startswith(KICK_CDN) and b.get("selected", True)]
        return {"id": d.get("id"), "login": who.get("slug") or who["username"], "name": who["username"],
                "badges": badges[:4], "color": ident.get("color") or "", "parts": parts}


class FollowWatch:
    """New followers, from Twitch's follower list every few seconds (the first look only notes who's there)."""
    EVERY = 5   # seconds; Twitch allows 800 requests a minute

    def __init__(self, twitch, post):
        self.twitch, self.post = twitch, post
        self.stop_ev = threading.Event()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.stop_ev.set()

    def _run(self):
        seen = None
        while not self.stop_ev.is_set():
            try:
                got = self.twitch.followers()
            except Exception:
                got = None
            if got is not None and not self.stop_ev.is_set():
                if seen is not None:
                    for uid, name in reversed(got):
                        if uid not in seen:
                            self.post("stream_event", {"kind": "follow", "text": f"{name} followed", "msg": ""})
                seen = (seen or set()) | {uid for uid, _ in got}
                if len(seen) > 5000:
                    seen = {uid for uid, _ in got}
            self.stop_ev.wait(self.EVERY)


class ViewerWatch:
    """Your viewer count and uptime, from Twitch's Get Streams every few seconds."""
    EVERY = 10   # seconds; Twitch itself refreshes viewer_count about this often or slower

    def __init__(self, twitch, post):
        self.twitch, self.post = twitch, post
        self.stop_ev = threading.Event()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.stop_ev.set()

    def _run(self):
        while not self.stop_ev.is_set():
            try:
                info = self.twitch.stream_info()
            except Exception:
                info = None
            if not self.stop_ev.is_set():
                self.post("viewers", info)
            self.stop_ev.wait(self.EVERY)


def dark_title_bar(hwnd, color="#0b0b0d"):
    """Dark caption bar (Windows 10/11) so the window frame matches the page."""
    if not IS_WIN or not hwnd:
        return
    try:
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new / old builds)
            if dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attr, ctypes.byref(on), 4) == 0:
                break
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        cref = ctypes.c_int(r | (g << 8) | (b << 16))
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 35, ctypes.byref(cref), 4)  # caption colour (Win11)
    except Exception:
        pass


def single_instance():
    """Returns a listening socket if we're the first instance, None if another one is running."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if IS_WIN:
            s.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", 0x4), 1)
        s.bind(("127.0.0.1", INSTANCE_PORT))
        s.listen(4)
        return s
    except OSError:
        s.close()
    try:
        with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=1.5) as c:
            c.sendall(b"show")
        return None
    except OSError:
        return False  # couldn't tell - just run


def ago(ts):
    if not ts:
        return ""
    s = int(time.time() - ts)
    if s < 45:
        return "just now"
    if s < 3600:
        return f"{max(1, s // 60)} min ago"
    h = s // 3600
    return f"{h} hour{'s' if h > 1 else ''} ago"


# ============================================================================
# App state lives on one logic thread (Loop); the Tk window (View, below) only draws the snapshots
# it's sent and turns clicks into Api calls.
# ============================================================================
class Loop:
    """A tiny event loop with Tk's after() API, so the app logic runs on one thread."""

    def __init__(self):
        self._jobs = []            # heap of (when, seq, fn)
        self._seq = 0
        self._cv = threading.Condition()
        self._cancelled = set()

    def after(self, ms, fn):
        with self._cv:
            self._seq += 1
            import heapq
            heapq.heappush(self._jobs, (time.monotonic() + ms / 1000, self._seq, fn))
            self._cv.notify()
            return self._seq

    def after_cancel(self, job):
        with self._cv:
            self._cancelled.add(job)

    def run_forever(self, stop):
        import heapq
        while not stop.is_set():
            with self._cv:
                now = time.monotonic()
                if not self._jobs or self._jobs[0][0] > now:
                    self._cv.wait(min(1.0, self._jobs[0][0] - now) if self._jobs else 1.0)
                    continue
                _, seq, fn = heapq.heappop(self._jobs)
                if seq in self._cancelled:
                    self._cancelled.discard(seq)
                    continue
            try:
                fn()
            except Exception:
                pass


class Toast:
    """Messages at the bottom of the window, with an optional action (e.g. Undo)."""

    def __init__(self, ui):
        self.ui = ui
        self.actions = {}
        self.n = 0

    def show(self, text, kind="ok", action=None, ms=3800):
        self.n += 1
        if action:
            self.actions = {self.n: action[1]}   # only the newest toast's action can still run
        self.ui.push("toast", {"id": self.n, "text": text, "kind": kind, "action": action[0] if action else None, "ms": ms})

    def run(self, tid):
        fn = self.actions.pop(tid, None)
        if fn:
            fn()


class UI:
    """Sends state to the window. Safe from any thread: messages queue up until the View takes them."""

    def __init__(self):
        self.view = None

    def push(self, kind, data=None):
        if self.view:
            self.view.push(kind, data)


ALLOWED_LINKS = ("https://www.twitch.tv/", "https://twitch.tv/", "https://kick.com/", "https://github.com/", "https://www.instagram.com/")


class Api:
    """What the window may call. Every method only posts work to the logic thread, or answers
    right away from values that don't change (validation)."""

    def __init__(self, app):
        self._app = app

    def _do(self, fn, *args):
        self._app.post("call", lambda: fn(*args))

    def request_art(self, kind, key):
        app = self._app
        self._do(lambda: app.ui.push("art_path", (kind, key, app.art_path(kind, key))))

    def set_setting(self, key, value):
        if key == "fixed_title":
            value = str(value or "").strip()
            if len(value) > TITLE_MAX:
                return {"error": f"The title can be up to {TITLE_MAX} characters (it has {len(value)})."}
        if key in ("back_to_chatting", "live_only", "notifications", "view", "chat_anim", "fixed_title") + EXTRAS:
            self._do(self._app.set_setting_ui, key, value)
        return {"ok": True}

    def set_detection(self, on):
        self._do(self._app.set_detection, bool(on))

    def scan(self):
        self._do(self._app.scan)

    def play(self, key):
        self._do(self._app.with_game, key, self._app.play_game)

    def hide(self, key):
        self._do(self._app.with_game, key, self._app.hide_game)

    def restore(self, name):
        self._do(self._app.restore_game, str(name))

    def save_profile(self, key, title, tags):
        """Validated here, answered right away so the form can show the error."""
        prof, err = validate_profile(str(title or ""), str(tags or ""))
        if err:
            return {"error": err}
        self._do(self._app.with_game, key, lambda g: self._app.set_profile(g, prof))
        return {"ok": True}

    def clear_profile(self, key):
        self._do(self._app.with_game, key, lambda g: self._app.set_profile(g, None))

    def add_game(self, name, folder):
        name, folder = clean_name(str(name or "")), str(folder or "")
        if not folder or not os.path.isdir(folder):
            return {"error": "Choose the folder the game is installed in"}
        if not is_specific_dir(folder):
            return {"error": "That folder is too general (it holds many programs). Pick the game's own folder"}
        if not name:
            return {"error": "Type the game's name"}
        self._do(self._app.add_manual_game, name, folder)
        return {"ok": True}

    def connect(self, key):
        self._do(self._app.connect, key)

    def cancel_connect(self, key):
        self._do(self._app.cancel_connect, key)

    def open_activation(self, key):
        self._do(self._app.open_activation, key)

    def disconnect(self, key):
        self._do(self._app.disconnect, key)

    def check_updates(self):
        self._do(self._app.on_update_click)

    def install_update(self):
        self._do(self._app.install_update)

    def test_notification(self):
        self._do(self._app.test_notification)

    def toast_action(self, tid):
        self._do(self._app.toast.run, int(tid))

    def open_url(self, url):
        url = str(url)
        if url.startswith(ALLOWED_LINKS):
            webbrowser.open(url)

    def feedback(self):
        webbrowser.open(FEEDBACK_URL)

    def channel(self, key):
        login = self._app.links[key].api.login
        if login:
            webbrowser.open({"twitch": "https://twitch.tv/", "kick": "https://kick.com/"}[key] + urllib.parse.quote(login))


DEFAULT_SETTINGS = {"detection": True, "back_to_chatting": True, "notifications": True, "tray_hint_shown": False,
                    "setup_done": False, "view": "grid", "live_only": False, "fixed_title": "",
                    "chat": False, "activity": False, "viewers": False, "chat_anim": True}   # stream tools: off = never loaded
EXTRAS = ("chat", "activity", "viewers")


class Link:
    """One platform in the app: its sign-in, its category, and its chat, viewers and followers."""

    def __init__(self, key, api, chat_class, app):
        self.key, self.api, self.chat_class = key, api, chat_class
        self.post = lambda kind, p=None: app.post("link", (self, kind, p))
        self.worker = CategoryWorker(api, self.post, settings=lambda: app.settings)
        self.status = {}         # the category line: name, at, busy, error, kept
        self.live_wait = None    # "offline"/"unknown" while a change waits for you to go live
        self.device = None       # the sign-in while it runs
        self.device_cancel = None
        self.error = None
        self.chat = None           # while chat or the activity feed is on
        self.chat_state = None
        self.viewer_watch = None   # ViewerWatch while the viewer count is on
        self.follow_watch = None   # FollowWatch while the activity feed is on (and allowed)
        self.stream = None         # {"live", "viewers", "since"}

    def stop_tools(self):
        for t in (self.chat, self.viewer_watch, self.follow_watch):
            if t:
                t.stop()

    def snapshot(self, settings):
        a, st = self.api, dict(self.status)
        if st.get("at"):
            st["ago"] = ago(st["at"])
        return {"name": a.NAME, "connected": a.connected, "login": a.login, "lost_login": a.lost_login,
                "followers_ok": a.can_followers, "checked": ago(a.validated_at) or "Not yet", "error": self.error,
                "device": {"code": self.device.get("user_code", ""), "expires_at": self.device.get("expires_at", 0)}
                if self.device else None,
                "category": st, "live_wait": self.live_wait if settings.get("live_only") else None,
                "chat_state": self.chat_state if self.chat else None,
                "stream": self.stream if settings["viewers"] else None}


class App:
    def __init__(self, instance_sock):
        self.root = Loop()          # the logic thread's after() - same API the Tk app had
        self.q = queue.Queue()
        self.visible = True
        self.closing = False
        self.settings = dict(DEFAULT_SETTINGS)
        self.settings.update(read_json(SETTINGS_FILE, {}) or {})
        self.excluded = {current_name(n) for n in (read_json(EXCLUDED_FILE, {}) or {}).get("excluded", [])
                         if name_key(n) not in LAUNCHER_ONLY}   # hiding the launcher never hides the game
        loaded = load_games()
        self.first_run = loaded is None
        self.games = [g for g in (loaded or []) if name_key(g.name) not in self.excluded_keys()]
        self.profiles = load_profiles()   # name_key -> {name, title?, tags?}
        self.links = {"twitch": Link("twitch", Twitch(), TwitchChat, self), "kick": Link("kick", Kick(), KickChat, self)}
        self.monitor = Monitor(self.post)
        self.running_names = set()
        self.update_info = None
        self.update_state = None  # None / {"busy", "progress", "error", "done"} while installing
        self.scanning = None     # None, "manual" (you clicked Scan) or "auto" (the quiet hourly scan)
        self.scan_label = None
        self.on_air_since = None
        self.ui = UI()
        self.toast = Toast(self.ui)
        self.art = ArtStore(self.links["twitch"].api, self.post, *ART_SIZES)
        self._push_job = None
        self.instance_sock = instance_sock
        self.focused = True        # the window is in front (no Windows notifications then)
        self.hidden_games = {}     # name_key -> Game hidden this session, so Restore brings it straight back
        self.stream_events = []    # subs, gifts, raids, cheers, newest first

        self.tray = Tray(APP_NAME, lambda ev: self.post("tray", ev), self.tray_menu)
        self.tray_ok = self.tray.start()
        if instance_sock:
            threading.Thread(target=self._listen, args=(instance_sock,), daemon=True).start()
        self.monitor.set_games(self.games, self.excluded_keys())
        if self.settings["detection"]:
            self.monitor.start()
        self.root.after(150, self._pump)
        self.root.after(600, self._startup_tasks)

    def connected(self):
        return [ln for ln in self.links.values() if ln.api.connected]

    # -- plumbing
    def post(self, kind, payload=None):
        self.q.put((kind, payload))
        self.root.after(0, self._pump)

    def _pump(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                try:
                    self.handle(kind, payload)
                except Exception:
                    pass
        except queue.Empty:
            pass

    def _listen(self, sock):
        while True:
            try:
                c, _ = sock.accept()
                with c:
                    c.settimeout(2)
                    if c.recv(16).startswith(b"show"):
                        self.post("show")
            except Exception:
                time.sleep(1)

    def refresh(self):
        """Send the page a fresh state soon (many changes in a row become one push)."""
        if not self._push_job:
            self._push_job = self.root.after(30, self._push_state)

    def _push_state(self):
        self._push_job = None
        self.ui.push("state", self.snapshot())

    def snapshot(self):
        gs = []
        for g in self.games:
            k = name_key(g.name)
            prof = self.profiles.get(k) or {}
            gs.append({"key": k, "name": g.name, "platforms": g.platforms or ["Other"], "manual": g.manual,
                       "dirs": g.dirs[:4], "playing": g.name in self.running_names,
                       "profile": {"title": prof.get("title", ""), "tags": prof.get("tags", [])} if prof else None})
        return {
            "version": APP_VERSION, "games": gs, "hidden": sorted(self.excluded, key=str.lower),
            "settings": {k: self.settings.get(k) for k in DEFAULT_SETTINGS},
            "twitch": self.links["twitch"].snapshot(self.settings), "kick": self.links["kick"].snapshot(self.settings),
            "current": self.monitor.current if self.settings["detection"] else None,
            "on_air_since": self.on_air_since, "now": time.time(),
            "scanning": self.scanning == "manual", "scan_label": self.scan_label,
            "update": self.update_info if (self.update_info or {}).get("available") else None,
            "update_state": self.update_state,
            "events": self.stream_events[:30] if self.settings["activity"] else [],
            "setup": {"account": bool(self.connected()), "games": bool(self.games), "detection": self.settings["detection"]},
        }

    def art_path(self, kind, key):
        g = next((g for g in self.games if name_key(g.name) == key), None)
        return self.art.get(kind, g) if g and kind in ("icon", "cover") else None

    def with_game(self, key, fn):
        g = next((g for g in self.games if name_key(g.name) == key), None)
        if g:
            fn(g)

    def _startup_tasks(self):
        if self.first_run:
            self.scan()
        for ln in self.connected():
            self.refresh_current_category(ln)
        threading.Thread(target=lambda: self.post("update", check_for_update()), daemon=True).start()
        self.root.after(self.AUTO_SCAN_EVERY * 1000, self._auto_scan)
        self.apply_extras()
        self._token_upkeep()
        self._tick_ui()

    def _token_upkeep(self):
        for ln in self.connected():
            def work(ln=ln):
                ln.api.validate()
                self.post("call", self.apply_extras)   # now we know which permissions were granted
            threading.Thread(target=work, daemon=True).start()
        self.root.after(30 * 60 * 1000, self._token_upkeep)

    def _tick_ui(self):
        # keeps "Synced 3 min ago" fresh
        if self.visible:
            self.refresh()
        self.root.after(30000, self._tick_ui)

    # -- events from threads
    def handle(self, kind, p):
        if kind == "game":
            game, prev, launched = p
            on = self.connected()
            if game:
                self.on_air_since = time.time()   # on air with this game since now
                self.ui.push("flash")
                self.toast.show(f"{game} detected", "game")
                extra = f", updating your {' and '.join(ln.api.NAME for ln in on)} category" if on else ""
                self.notify(f"{game} detected", f"Now playing {game}{extra}.")
                for ln in on:
                    # a new launch always sets the category; going back to a game that was already
                    # running only does if you haven't picked another category there yourself
                    ln.worker.request(game, force=launched,
                                      profile=self.profiles.get(name_key(game)) if launched else None)
            else:
                self.on_air_since = None
                if prev:
                    self.toast.show(f"{prev} closed", "info")
                for ln in on:
                    ln.worker.request(None, force=False, category=self.settings["back_to_chatting"])
            if self.tray_ok:
                self.tray.set_tooltip(f"{APP_NAME} - " + (f"Playing {game}" if game else "No game running"))
            self.refresh()
        elif kind == "running":
            for n in set(p) - self.running_names:
                g = next((g for g in self.games if g.name == n), None)
                if g:
                    self.art.note_exe(g, self.monitor.seen_exe.get(n))
            self.running_names = set(p)
            self.refresh()
        elif kind == "link":
            self.handle_link(*p)
        elif kind == "scan_progress":
            if self.scanning == "manual":
                self.scan_label = f"Looking for {p} games…"
                self.refresh()
        elif kind == "scan_done":
            self.finish_scan(p)
        elif kind == "update":
            if p and p.get("available"):
                self.update_info = p
                self.refresh()
        elif kind == "update_manual":
            if not p or p.get("error"):
                self.toast.show("Couldn't check for updates", "error")
            elif p.get("available"):
                self.update_info = p
                self.refresh()
                self.ui.push("goto", "settings")
            else:
                self.toast.show(f"You're up to date ({APP_VERSION})", "ok")
        elif kind == "art":
            self.art.loaded(*p)
            self.ui.push("art", {"kind": p[0], "key": p[1]})
        elif kind == "show":
            self.show_window()
        elif kind == "tray":
            if p == "open":
                self.show_window()
            elif p == "toggle":
                self.set_detection(not self.settings["detection"])
            elif p == "quit":
                self.quit()
        elif kind == "call":
            p()

    def handle_link(self, ln, kind, p):
        """Events from one platform's threads."""
        if kind == "category_busy":
            ln.status = dict(ln.status, busy=True, error=None)
        elif kind == "category":
            ok, info, game = p
            if ok:
                ln.status = {"name": info, "at": time.time()}
            else:
                ln.status = dict(ln.status, busy=False, error=info)
                self.notify(f"Couldn't change your {ln.api.NAME} category", str(info))
                if not ln.api.connected:
                    self.toast.show(f"{ln.api.NAME} sign-in expired, reconnect to continue", "warn")
                    self.apply_extras()
        elif kind == "live_wait":
            ln.live_wait = p if self.settings.get("live_only") else None
        elif kind == "category_kept":
            name, game = p
            ln.status = {"name": name or ln.status.get("name"), "at": time.time(), "kept": True}
        elif kind == "current_category":
            if p:
                ln.status = dict(ln.status, name=p)
        elif kind == "device":
            self.device_started(ln, p)
        elif kind == "device_done":
            self.device_finished(ln, p)
        elif kind == "chat_state":
            if ln.chat:
                ln.chat_state = p
        elif kind in ("chat_msg", "chat_clear", "chat_delete"):
            if ln.chat and self.settings["chat"]:
                self.ui.push(kind, dict(p, platform=ln.key) if kind == "chat_msg" else (ln.key, p) if kind == "chat_clear" else p)
            return
        elif kind == "stream_event":
            if self.settings["activity"]:
                self.stream_events.insert(0, dict(p, t=time.time(), platform=ln.key))
                del self.stream_events[50:]
                if p["kind"] == "raid":
                    self.notify("Incoming raid", p["text"])
        elif kind == "viewers":
            if ln.viewer_watch:
                ln.stream = p
        self.refresh()

    # -- library actions
    def excluded_keys(self):
        return {name_key(n) for n in self.excluded}

    def excluded_names(self):
        return list(self.excluded)

    def save_excluded(self):
        write_json(EXCLUDED_FILE, {"excluded": sorted(self.excluded)})

    AUTO_SCAN_EVERY = 3600   # seconds: look for newly installed games once an hour
    AUTO_SCAN_BUSY = 600     # a game is running: try again in 10 minutes instead

    def _auto_scan(self):
        """Hourly quiet rescan. Skipped while you're playing, so it never touches a running game."""
        if self.closing:
            return
        busy = bool(self.scanning or self.monitor.current or self.running_names)
        if not busy:
            self.scan(auto=True)
        self.root.after((self.AUTO_SCAN_BUSY if busy else self.AUTO_SCAN_EVERY) * 1000, self._auto_scan)

    def scan(self, auto=False):
        if self.scanning:
            if self.scanning == "auto" and not auto:  # you clicked Scan during a quiet scan: show it
                self.scanning = "manual"
                self._scan_busy_ui()
            return
        self.scanning = "auto" if auto else "manual"
        if not auto:
            self._scan_busy_ui()
        ex = self.excluded_keys()

        def work():
            if auto:
                background_priority()
            games = Scanner().scan(ex, progress=lambda label: self.post("scan_progress", label))
            self.post("scan_done", games)
        threading.Thread(target=work, daemon=True).start()

    def _scan_busy_ui(self):
        self.scan_label = "Scanning…"
        self.refresh()

    def finish_scan(self, found):
        auto = self.scanning == "auto"
        self.scanning = None
        self.scan_label = None
        hidden = self.excluded_keys()
        found = [g for g in found if name_key(g.name) not in hidden]  # hidden while the scan ran
        before = {name_key(g.name) for g in self.games}
        keys = {name_key(g.name) for g in found}
        if auto and not keys and any(not g.manual for g in self.games):
            return  # the hourly scan found nothing at all: a failed scan, not an empty PC - keep the list
        for g in self.games:  # keep games you added yourself
            if g.manual and name_key(g.name) not in keys and name_key(g.name) not in hidden:
                found.append(g)
        found.sort(key=lambda g: g.name.lower())
        if auto:
            if [g.to_dict() for g in found] == [g.to_dict() for g in self.games]:
                return  # nothing changed: don't touch the file, the list or the game monitor
            self.games = found
            save_games(self.games)
            self.monitor.set_games(self.games, self.excluded_keys())
            self.refresh()
            new = len(keys - before)
            if new:
                self.toast.show(f"Found {new} new game{'s' if new != 1 else ''}", "ok")
            return
        self.games = found
        save_games(self.games)
        self.monitor.set_games(self.games, self.excluded_keys())
        self.refresh()
        new = len(keys - before)
        if self.check_setup_done():
            pass
        elif not self.games:
            self.toast.show("No games found, add one manually", "warn")
        elif new and before:
            self.toast.show(f"Found {new} new game{'s' if new != 1 else ''}", "ok")
        else:
            self.toast.show(f"{len(self.games)} games ready", "ok")
        if self.settings["detection"] and not self.monitor.active:
            self.monitor.start()

    def add_manual_game(self, name, folder):
        k = name_key(name)
        existing = next((g for g in self.games if name_key(g.name) == k), None)
        if existing:
            existing.add("Other", folder)
            existing.manual = True
        else:
            self.games.append(Game(name, ["Other"], [folder], manual=True))
            self.games.sort(key=lambda g: g.name.lower())
        self.excluded = {n for n in self.excluded if name_key(n) != k}
        self.save_excluded()
        save_games(self.games)
        self.monitor.set_games(self.games, self.excluded_keys())
        self.refresh()
        self.toast.show(f"Added {name}", "ok")
        if self.settings["detection"] and not self.monitor.active:
            self.monitor.start()

    def hide_game(self, game):
        idx = self.games.index(game) if game in self.games else len(self.games)
        self.excluded.add(game.name)
        self.hidden_games[name_key(game.name)] = game
        self.games = [g for g in self.games if g is not game]
        self.save_excluded()
        save_games(self.games)
        self.monitor.set_games(self.games, self.excluded_keys())
        self.refresh()

        def undo():
            self.excluded.discard(game.name)
            self.games.insert(min(idx, len(self.games)), game)
            self.save_excluded()
            save_games(self.games)
            self.monitor.set_games(self.games, self.excluded_keys())
            self.refresh()
        self.toast.show(f"{game.name} hidden", "info", action=("Undo", undo), ms=5000)

    def play_game(self, game):
        """Start a game from the library (its launcher does the rest; detection picks it up)."""
        if game.name in self.running_names:
            self.toast.show(f"{game.name} is already running", "info")
            return
        self.toast.show(f"Starting {game.name}…", "game", ms=2600)

        def work():
            ok = launch_game(game)
            if not ok:
                self.post("call", lambda: self.toast.show(
                    f"Couldn't start {game.name}, open it from its launcher", "error"))
        threading.Thread(target=work, daemon=True).start()

    def set_profile(self, game, profile):
        """Save (or with None, remove) the stream title/tags used when `game` launches."""
        k = name_key(game.name)
        if profile:
            self.profiles[k] = dict(profile, name=game.name)
        else:
            self.profiles.pop(k, None)
        save_profiles(self.profiles)
        self.refresh()
        self.toast.show(f"Profile saved for {game.name}" if profile else f"Profile cleared for {game.name}", "ok")

    def restore_game(self, name):
        self.excluded.discard(name)
        self.save_excluded()
        game = self.hidden_games.pop(name_key(name), None)
        if game and all(name_key(g.name) != name_key(name) for g in self.games):
            self.games.append(game)
            self.games.sort(key=lambda g: g.name.lower())
            save_games(self.games)
            self.toast.show(f"{name} is back", "ok")
        else:
            self.scan()   # hidden in an earlier session: the scan finds it again
            self.toast.show(f"{name} restored, looking for it…", "ok")
        self.monitor.set_games(self.games, self.excluded_keys())
        self.refresh()

    # -- settings
    def set_setting(self, key, value):
        self.settings[key] = value
        write_json(SETTINGS_FILE, self.settings)
        if key in EXTRAS:
            self.apply_extras(restart_chat=key == "chat")
        if key == "live_only":
            for ln in self.links.values():
                if not value:
                    ln.live_wait = None
                ln.worker.wake()  # a change that was waiting goes out now (or waits, if turned on)

    def set_setting_ui(self, key, value):
        self.set_setting(key, value if key in ("view", "fixed_title") else bool(value))
        self.refresh()

    def set_detection(self, on, quiet=False):
        self.set_setting("detection", on)
        if on:
            self.monitor.set_games(self.games, self.excluded_keys())
            self.monitor.start()
            if not quiet and not self.check_setup_done():
                self.toast.show("Game detection is on", "ok", ms=2200)
        else:
            self.monitor.stop()
            self.running_names = set()
            self.on_air_since = None
            if not quiet:
                self.toast.show("Game detection is off", "info", ms=2200)
        self.refresh()

    # -- notifications and stream tools
    def notify(self, title, text):
        """A Windows notification, when they're on and the window isn't in front."""
        if self.settings["notifications"] and self.tray_ok and not (self.visible and self.focused):
            self.tray.notify(title, text)

    def test_notification(self):
        if not self.tray_ok:
            self.toast.show("Notifications need the tray icon, which couldn't start", "error")
            return
        self.tray.notify(APP_NAME, "Notifications work. You'll get one when a game is detected.")
        self.toast.show("Test notification sent. Nothing showed up? Check Windows' Do not disturb", "info", ms=6000)

    def apply_extras(self, restart_chat=False):
        """Start or stop the stream tools to match Settings. Off means no thread and no connection."""
        s, stopped = self.settings, []
        for ln in self.links.values():
            a = ln.api
            want_chat = bool((s["chat"] or s["activity"]) and a.connected and a.login)
            if ln.chat and (not want_chat or restart_chat or ln.chat.login != a.login.lower()):
                ln.chat.stop()
                ln.chat, ln.chat_state = None, None
                stopped.append(ln.key)
        if stopped and any(ln.chat for ln in self.links.values()):
            for key in stopped:
                self.ui.push("chat_clear", (key, None))   # the other platform's messages stay
        elif stopped:
            self.ui.push("chat_reset")
        for ln in self.links.values():
            a = ln.api
            if not ln.chat and (s["chat"] or s["activity"]) and a.connected and a.login:
                ln.chat = ln.chat_class(a.login, a.user_id, ln.post, emotes_on=s["chat"], twitch=a)
                ln.chat.start()
            want_viewers = bool(s["viewers"] and a.connected)
            if ln.viewer_watch and not want_viewers:
                ln.viewer_watch.stop()
                ln.viewer_watch, ln.stream = None, None
            elif want_viewers and not ln.viewer_watch:
                ln.viewer_watch = ViewerWatch(a, ln.post)
                ln.viewer_watch.start()
            want_follows = bool(s["activity"] and a.connected and a.can_followers)
            if ln.follow_watch and not want_follows:
                ln.follow_watch.stop()
                ln.follow_watch = None
            elif want_follows and not ln.follow_watch:
                ln.follow_watch = FollowWatch(a, ln.post)
                ln.follow_watch.EVERY = a.FOLLOW_EVERY
                ln.follow_watch.start()
        if not s["activity"]:
            self.stream_events = []
        self.refresh()

    # -- Twitch and Kick
    def refresh_current_category(self, ln):
        def work():
            ln.post("current_category", ln.api.current_category())
        threading.Thread(target=work, daemon=True).start()

    def setup_complete(self):
        return bool(self.connected() and self.games and self.settings["detection"])

    def connect(self, key):
        """Start the sign-in: the platform's own site opens in the browser."""
        ln = self.links[key]
        if ln.device:
            return
        ln.error = None
        self.ui.push("goto", "settings")

        def work():
            ln.post("device", ln.api.start_device_flow())
        threading.Thread(target=work, daemon=True).start()

    def device_started(self, ln, result):
        d, err = result
        if not d:
            ln.error = err
            return
        ln.device = d
        ln.device_cancel = cancel = threading.Event()
        self.open_activation(ln.key)

        def work():
            try:
                res = ln.api.poll_device_flow(d, cancel)
            except Exception:
                res = False, "refused"
            if not cancel.is_set():
                ln.post("device_done", res)
        threading.Thread(target=work, daemon=True).start()

    def device_finished(self, ln, result):
        ok, reason = result
        ln.device = None
        ln.error = None if ok else reason
        if ok:
            self.on_connected(ln)

    def open_activation(self, key):
        d = self.links[key].device
        if d:
            webbrowser.open(d["verification_uri"])

    def cancel_connect(self, key):
        ln = self.links[key]
        if ln.device_cancel:
            ln.device_cancel.set()
        ln.device = ln.error = None
        self.refresh()

    def disconnect(self, key):
        ln = self.links[key]
        ln.api.disconnect()
        ln.status = {}
        self.apply_extras()
        self.toast.show(f"{ln.api.NAME} disconnected, sign-in cancelled", "info")

    def on_connected(self, ln):
        """Signed in: bring the app back to the front and switch everything on."""
        self.show_window()
        self.art.forget_misses()
        self.refresh_current_category(ln)
        self.apply_extras()
        if not self.settings["detection"]:
            self.set_detection(True, quiet=True)
        if not self.games and not self.scanning:
            self.scan()
        if self.monitor.current:
            ln.worker.request(self.monitor.current, profile=self.profiles.get(name_key(self.monitor.current)))
        if not self.check_setup_done():
            self.toast.show(f"{ln.api.NAME} connected as {ln.api.login}", "ok")

    def check_setup_done(self):
        self.refresh()
        if self.setup_complete() and not self.settings.get("setup_done"):
            self.set_setting("setup_done", True)
            self.toast.show("All set, your category now follows your game", "ok", ms=5000)
            self.ui.push("flash")
            return True
        return False

    # -- updates
    def on_update_click(self):
        if self.update_info and self.update_info.get("available"):
            self.ui.push("goto", "settings")
            return
        self.toast.show("Checking for updates…", "info", ms=1500)
        threading.Thread(target=lambda: self.post("update_manual", check_for_update(force=True)), daemon=True).start()

    def install_update(self):
        info = self.update_info
        if not info or not info.get("url") or (self.update_state or {}).get("busy"):
            return
        self.update_state = {"busy": True, "progress": 0}
        self.refresh()

        def progress(f):
            self.post("call", lambda: (self.update_state.update(progress=int(f * 100)), self.refresh()))

        def work():
            try:
                path = download_update(info["url"], info.get("sums"), progress)
                import subprocess
                subprocess.Popen([path, "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"])
                self.post("call", lambda: (self.update_state.update(busy=False, done=True), self.refresh(),
                                           self.root.after(1500, self.quit)))
            except Exception as e:
                msg = str(e) if isinstance(e, UpdateError) else "Download failed. Check your internet and try again."
                self.post("call", lambda: (setattr(self, "update_state", {"error": msg}), self.refresh()))
        threading.Thread(target=work, daemon=True).start()

    # -- window / tray
    def tray_menu(self):
        on = self.settings["detection"]
        return [(f"Open {APP_NAME}", "open", False), ("Game detection", "toggle", on), None, ("Quit", "quit", False)]

    def on_close(self):
        """The window was closed into the tray (the View already hid it)."""
        self.visible = False
        if not self.settings.get("tray_hint_shown"):
            self.tray.notify(APP_NAME, "Still running in the tray. Right-click the icon to quit.")
            self.set_setting("tray_hint_shown", True)

    def show_window(self):
        self.visible = True
        self.ui.push("show")
        self.refresh()

    def quit(self):
        self.closing = True
        self.monitor.stop()
        for ln in self.links.values():
            ln.stop_tools()
        if self.tray_ok:
            self.tray.stop()
        self.ui.push("quit")


# ============================================================================
# Window: native Tk, every screen drawn on canvases. About 40 MB, no browser engine.
# The App above owns all state on its logic thread; the View only draws the snapshots it's sent
# and turns clicks into Api calls.
# ============================================================================
C = {"bg": "#0b0b0d", "panel": "#121215", "panel2": "#17171b", "hover": "#1c1c21", "raised": "#24242b",
     "line": "#222227", "line2": "#2e2e35", "text": "#ededf0", "muted": "#a3a3ad", "dim": "#72727d",
     "faint": "#4b4b55", "live": "#43d394", "live_bg": "#11241b", "amber": "#e8ad3d", "red": "#ef6b6b",
     "twitch_bg": "#241a38", "kick_bg": "#16290f", "btn": "#ededf0", "btn_hi": "#ffffff", "initial": "#34343d"}
S = 1.0          # UI scale from the screen's DPI
ART_SIZES = (40, 168, 224)   # icon px, cover w, h (scaled in main)
PLATFORM_ICON = {"Steam": "p_steam", "Epic Games": "p_epic", "GOG": "p_gog", "Battle.net": "p_battlenet",
                 "Riot Games": "p_riot", "EA": "p_ea", "EA/Origin": "p_ea", "Ubisoft": "p_ubisoft",
                 "Xbox": "p_xbox", "Other": "p_other"}
ERRORS = {   # {n}: Twitch or Kick
    "denied": ("You declined on {n}", "Nothing was changed. Try again when you're ready."),
    "expired": ("The sign-in expired", "It took too long. Start a new one to try again."),
    "offline": ("Can't reach {n}", "Check your internet connection, then try again."),
    "refused": ("{n} had a problem", "{n} didn't accept the request. Try again in a moment."),
    "wrong_token": ("That sign-in can't be used",
                    "{n} didn't grant the permission this app needs. Try again and approve everything it asks for."),
    "busy": ("The sign-in couldn't start",
             f"Another program is using port {Kick.PORT} on this PC. Close it, then try again."),
}
PLATFORMS = ("twitch", "kick")
# Kick's logo on its own 8 x 9 grid (from Simple Icons, CC0)
KICK_LOGO = ("###..###", "###.####", "########", "#######.", "######..", "#######.", "########", "###.####", "###..###")


def px(v):
    return int(round(v * S))


def mix(a, b, t):
    t = max(0.0, min(1.0, t))
    ra, ga, ba = int(a[1:3], 16), int(a[3:5], 16), int(a[5:7], 16)
    rb, gb, bb = int(b[1:3], 16), int(b[3:5], 16), int(b[5:7], 16)
    return "#%02x%02x%02x" % (int(ra + (rb - ra) * t), int(ga + (gb - ga) * t), int(ba + (bb - ba) * t))


def ease(t):
    return 1 - (1 - t) ** 3   # the one curve every motion uses


def plat_name(p):
    return "Added by you" if p == "Other" else p


def plat_line(g):
    return " · ".join(plat_name(p) for p in g["platforms"])


def initial_of(name):
    return next((c.upper() for c in name if c.isalnum()), "?")


def rrect(cv, x1, y1, x2, y2, r, **kw):
    """Rounded rectangle; r is the visible corner radius (Tk's spline spans 2r)."""
    r = max(0, min(2 * r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r, x2, y2 - r,
           x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
           x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


def mask_corners(cv, x1, y1, x2, y2, r, bg, tags=()):
    """Round an image's corners by painting the colour behind it over them (same curve as rrect)."""
    for cx, cy, sx, sy in ((x1, y1, 1, 1), (x2, y1, -1, 1), (x1, y2, 1, -1), (x2, y2, -1, -1)):
        pts = [cx, cy]
        for k in range(9):
            t = k / 8
            pts += [cx + sx * r * (1 - t) ** 2, cy + sy * r * t * t]
        cv.create_polygon(pts, fill=bg, outline="", tags=tags)


def fit_text(text, font, max_w):
    if font.measure(text) <= max_w:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid] + "…") <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


def glyph(cv, name, x, y, color, tags=(), s=16):
    """The few line icons icons.py doesn't have, drawn on a 24-unit grid like Lucide."""
    k, ox, oy = s / 24, x - s / 2, y - s / 2
    w = max(1.0, 1.6 * S)
    P = lambda *v: [ox + v[i] * k if i % 2 == 0 else oy + v[i] * k for i in range(len(v))]
    line = lambda *v: cv.create_line(*P(*v), fill=color, width=w, capstyle="round", joinstyle="round", tags=tags)
    if name == "x":
        line(6, 6, 18, 18), line(18, 6, 6, 18)
    elif name == "check":
        line(5, 12.5, 10, 17, 19, 7)
    elif name == "play":
        cv.create_polygon(*P(8, 5, 19, 12, 8, 19), fill=color, outline=color, width=w, joinstyle="round", tags=tags)
    elif name == "edit":
        line(16, 4, 20, 8, 8.5, 19.5, 4, 20, 4.5, 15.5, 16, 4)
    elif name == "list":
        for yy in (6, 12, 18):
            line(9, yy, 20, yy), line(4, yy, 4.2, yy)
    elif name == "grid":
        for a, b in ((4, 4), (13.5, 4), (4, 13.5), (13.5, 13.5)):
            cv.create_rectangle(*P(a, b, a + 6.5, b + 6.5), outline=color, width=w, tags=tags)
    elif name == "pad":
        cv.create_polygon(*P(6, 7, 18, 7, 22, 15, 19, 18, 15, 15, 9, 15, 5, 18, 2, 15), smooth=True,
                          outline=color, fill="", width=w, tags=tags)
        line(6.5, 11, 9.5, 11), line(8, 9.5, 8, 12.5), line(15.5, 11, 15.6, 11), line(17.5, 10, 17.6, 10)


def ico_png(path, size):
    """The image in an .ico closest to `size`, as PNG bytes for Tk, or None."""
    try:
        with open(path, "rb") as f:
            b = f.read()
        sizes = [struct.unpack("<B11xI", b[6 + 16 * i:22 + 16 * i]) for i in range(struct.unpack("<H", b[4:6])[0])]
        n, at = min(((n, at) for n, at in sizes if n), key=lambda s: abs(s[0] - size))   # 256 px is stored as 0
        rows = [b[at + 40 + y * n * 4:at + 40 + (y + 1) * n * 4] for y in range(n - 1, -1, -1)]
        px_ = bytearray(b"".join(rows))
        px_[0::4], px_[2::4] = px_[2::4], px_[0::4]   # BGRA -> RGBA
        return png_bytes(n, n, bytes(px_))
    except (OSError, struct.error, ValueError, TypeError):
        return None


class Icons:
    """PNG icons from icons.py at the scale closest to this screen."""

    def __init__(self):
        self.key = min(("1.0", "1.5", "2.0"), key=lambda k: abs(float(k) - S))
        self.src = {name: scales.get(self.key) for name, scales in ICONS.items()}
        self.cache = {}

    def __call__(self, name):
        if name in ("kick", "kick_dark") and name not in self.cache:
            u = max(1, round(px(16) / 9))
            img = self.cache[name] = tk.PhotoImage(width=8 * u, height=9 * u)
            for y, row in enumerate(KICK_LOGO):
                for x, c in enumerate(row):
                    if c == "#":
                        img.put("#53fc18" if name == "kick" else C["bg"], to=(x * u, y * u, (x + 1) * u, (y + 1) * u))
        if name == "logo_app" and name not in self.cache:
            png = ico_png(resource_path(ICON_FILE), px(24))
            self.cache[name] = tk.PhotoImage(data=base64.b64encode(png).decode()) if png else None
        if name not in self.cache:
            try:
                self.cache[name] = tk.PhotoImage(data=self.src.pop(name), format="png")
            except Exception:
                self.cache[name] = None
        return self.cache[name]


F = {}


def setup_fonts(root):
    fams = set(tkfont.families(root))
    pick = lambda *names: next((n for n in names if n in fams), "Segoe UI")
    txt = pick("Segoe UI Variable Text", "Segoe UI")
    semi = pick("Segoe UI Variable Text Semibold", "Segoe UI Semibold")
    disp = pick("Segoe UI Variable Display Semib", "Segoe UI Semibold")
    mono = pick("Cascadia Mono", "Consolas")
    spec = {"h1": (disp, 28), "game": (disp, 34), "h2": (semi, 15), "b": (semi, 13), "t": (txt, 13),
            "s": (txt, 12), "sb": (semi, 12), "xs": (txt, 11), "mono": (mono, 12), "monos": (mono, 11),
            "code": (mono, 30), "init": (disp, 60), "brand": (semi, 14)}
    for k, (fam, size) in spec.items():
        F[k] = tkfont.Font(root=root, family=fam, size=-px(size))


class Anim:
    """Tweens on Tk's after(). While anything moves the system timer runs at 1 ms, so frames land
    every ~7 ms (about 140 fps) instead of Windows' default 15.6 ms steps."""

    def __init__(self, root):
        self.root = root
        self.jobs = {}
        self.fast = False

    @property
    def busy(self):
        return bool(self.jobs)

    def _timer(self, on):
        if IS_WIN and on != self.fast:
            try:
                (ctypes.windll.winmm.timeBeginPeriod if on else ctypes.windll.winmm.timeEndPeriod)(1)
                self.fast = on
            except Exception:
                pass

    def run(self, key, ms, fn, done=None):
        self.cancel(key)
        self._timer(True)
        start = time.perf_counter()

        def step():
            t = min(1.0, (time.perf_counter() - start) * 1000 / ms)
            try:
                fn(ease(t))
            except tk.TclError:
                t = 1
            if t < 1:
                self.jobs[key] = self.root.after(7, step)
                return
            self.jobs.pop(key, None)
            if not self.jobs:
                self._timer(False)
            if done:
                done()
        self.jobs[key] = None
        step()

    def cancel(self, key):
        job = self.jobs.pop(key, None)
        if job:
            self.root.after_cancel(job)
        if not self.jobs:
            self._timer(False)


class Board(tk.Canvas):
    """A canvas that's redrawn from scratch on every render, with hover/click helpers.
    Embedded widgets (text fields) are kept across renders so typing and focus survive."""

    def __init__(self, master, view, bg=None, scroll=False):
        super().__init__(master, bg=bg or C["bg"], highlightthickness=0, bd=0)
        self.view, self.fill_bg = view, bg or C["bg"]
        self.n = 0
        self.bound = set()
        self.wins = {}
        self.used = set()
        self.scroll, self.top, self.total = scroll, 0.0, 0
        self.thumb = None
        self.drag = self.auto = None      # dragging the scrollbar / middle-click autoscroll
        self.bar_hot = self.swallow = False
        if scroll:
            self.bind("<ButtonPress-1>", self._press, add="+")
            self.bind("<B1-Motion>", self._bar_drag, add="+")
            self.bind("<ButtonRelease-1>", self._release, add="+")
            self.bind("<Motion>", self._bar_hover, add="+")
            self.bind("<Leave>", lambda e: self._set_bar_hot(False), add="+")
            self.bind("<ButtonPress-2>", self._auto_press, add="+")
            self.bind("<ButtonRelease-2>", self._auto_release, add="+")
            self.bind("<ButtonPress-3>", lambda e: self._auto_stop(), add="+")

    # -- drawing cycle
    def begin(self):
        for i in self.find_all():
            if "win" not in self.gettags(i):
                self.delete(i)
        for t in self.bound:
            for ev in ("<Enter>", "<Leave>", "<ButtonRelease-1>"):
                self.tag_unbind(t, ev)
        self.bound.clear()
        self.n = 0
        self.used = set()
        self.thumb = None
        self.config(cursor="")

    def end(self, height):
        for w, i in self.wins.items():
            self.itemconfigure(i, state="normal" if w in self.used else "hidden")
        if self.scroll:
            vh = self.winfo_height()
            self.total = max(height, vh)
            self.configure(scrollregion=(0, 0, self.winfo_width(), self.total))
            self.scroll_to(min(self.top, self.total - vh), animate=False)

    def tag(self):
        self.n += 1
        return f"h{self.n}"

    def widget(self, w, x, y, width, height):
        self.used.add(w)
        if w in self.wins:
            self.coords(self.wins[w], x, y)
            self.itemconfigure(self.wins[w], width=width, height=height)
        else:
            self.wins[w] = self.create_window(x, y, window=w, anchor="nw", width=width, height=height, tags=("win",))

    def hot(self, tag, cmd, item=None, normal=None, hover=None, enter=None, leave=None):
        self.bound.add(tag)

        def on_enter(_):
            if not self.auto and not self.drag:
                self.config(cursor="hand2")
            if item:
                self.itemconfigure(item, fill=hover)
            if enter:
                enter()

        def on_leave(_):
            if not self.auto and not self.drag:
                self.config(cursor="")
            if item:
                self.itemconfigure(item, fill=normal)
            if leave:
                leave()
        self.tag_bind(tag, "<Enter>", on_enter)
        self.tag_bind(tag, "<Leave>", on_leave)
        if cmd:   # not when the press was on the scrollbar or ended an autoscroll
            self.tag_bind(tag, "<ButtonRelease-1>", lambda e: None if self.swallow else cmd())

    # -- components
    def text(self, x, y, s, font="t", fill=None, anchor="nw", **kw):
        return self.create_text(x, y, text=s, font=F[font], fill=fill or C["text"], anchor=anchor, **kw)

    def panel(self, x1, y1, x2, y2, r=16, fill=None, outline=None):
        return rrect(self, x1, y1, x2, y2, px(r), fill=fill or C["panel"], outline=outline or C["line"])

    BTN = {"primary": ("btn", "btn_hi", "bg", None), "secondary": ("panel2", "hover", "text", "line2"),
           "ghost": (None, "hover", "muted", None), "danger": ("panel2", "hover", "red", "#3a2326"),
           "twitch": ("#9147ff", "#a970ff", "btn_hi", None), "kick": ("#53fc18", "#86fd5d", "bg", None)}

    def button(self, x, y, label, cmd, kind="secondary", icon=None, h=36, anchor="nw", disabled=False, under=None):
        """Draws a button, returns its width. anchor "ne" puts its right edge at x."""
        f = F["sb"] if h < 36 else F["b"]
        iw = px(16) + px(8) if icon else 0
        w = f.measure(label) + iw + px(28 if h >= 36 else 24)
        h = px(h)
        if anchor == "ne":
            x -= w
        fill, hov, fg, ol = self.BTN[kind]
        col = lambda c: C.get(c, c) if c else None
        under = under or self.fill_bg
        fill_c = col(fill) or under
        if disabled:
            fill_c, fg = (mix(fill_c, under, .45), "dim") if kind == "primary" else (fill_c, "dim")
        t = self.tag()
        bg = rrect(self, x, y, x + w, y + h, px(10), fill=fill_c, outline=col(ol) or fill_c, tags=(t,))
        cx = x + px(14 if h >= px(36) else 12)
        if icon:
            if isinstance(icon, str) and icon in ("play", "check", "x", "edit"):
                glyph(self, icon, cx + px(8), y + h / 2, col(fg), tags=(t,))
            else:
                img = self.view.icons(icon)
                if img:
                    self.create_image(cx + px(8), y + h / 2, image=img, tags=(t,))
            cx += iw
        self.text(cx, y + h / 2, label, "sb" if h < px(36) else "b", fill=col(fg), anchor="w", tags=(t,))
        if not disabled:
            self.hot(t, cmd, bg, fill_c, col(hov) if fill else C["hover"])
        return w

    def icon_button(self, x, y, name, cmd, size=32, fill=None, color=None, tags=(), under=None):
        t = self.tag()
        s = px(size)
        base = fill or under or self.fill_bg
        bg = rrect(self, x, y, x + s, y + s, px(8), fill=base, outline=base, tags=(t,) + tuple(tags))
        if name in ("play", "check", "x", "edit", "list", "grid"):
            glyph(self, name, x + s / 2, y + s / 2, color or C["muted"], tags=(t,) + tuple(tags))
        else:
            img = self.view.icons(name)
            if img:
                self.create_image(x + s / 2, y + s / 2, image=img, tags=(t,) + tuple(tags))
        self.hot(t, cmd, bg, base, C["raised"] if fill else C["hover"])
        return t

    def switch(self, x, y, on, cmd):
        """A 36x20 switch whose knob slides when clicked."""
        w, h = px(36), px(20)
        t = self.tag()
        track = rrect(self, x, y, x + w, y + h, h / 2, fill=C["live"] if on else C["raised"], outline="", tags=(t,))
        k = h - px(6)
        kx = lambda v: x + px(3) + (w - k - px(6)) * v
        knob = self.create_oval(kx(on), y + px(3), kx(on) + k, y + px(3) + k, fill="#ffffff", outline="", tags=(t,))

        def click():
            a, b = (1, 0) if on else (0, 1)

            def step(e):
                v = a + (b - a) * e
                self.coords(knob, kx(v), y + px(3), kx(v) + k, y + px(3) + k)
                self.itemconfigure(track, fill=mix(C["raised"], C["live"], v))
            self.view.anim.run(("sw", id(self), x, y), 180, step)
            cmd()
        self.hot(t, click)
        return t

    def dot(self, x, y, color, r=4, tags=()):
        return self.create_oval(x - px(r), y - px(r), x + px(r), y + px(r), fill=color, outline="", tags=tags)

    # -- scrolling
    def wheel(self, delta):
        if not self.scroll:
            return
        vh = self.winfo_height()
        target = max(0, min(self.total - vh, getattr(self, "_target", self.top) - delta / 120 * px(110)))
        self._target = target
        start = self.top
        self.view.anim.run(("scroll", id(self)), 220, lambda e: self.scroll_to(start + (target - start) * e, False),
                           done=lambda: setattr(self, "_target", self.top))

    def scroll_to(self, top, animate=False):
        vh = self.winfo_height()
        self.top = max(0.0, min(float(top), max(0, self.total - vh)))
        self._target = self.top
        if self.total:
            self.yview_moveto(self.top / self.total)
        if self.thumb:
            self.delete(self.thumb)
            self.thumb = None
        if self.total > vh + 1:
            th = max(px(40), vh * vh / self.total)
            ty = self.top + (vh - th) * self.top / (self.total - vh)
            hot = self.bar_hot or self.drag
            x = self.winfo_width() - px(7 if hot else 6)
            self.thumb = self.create_line(x, ty + px(4), x, ty + th - px(4), fill=C["dim"] if hot else C["line2"],
                                          width=px(8 if hot else 4), capstyle="round")

    # -- scrollbar: drag the thumb, or click the track to jump there
    def _bar_geom(self):
        vh = self.winfo_height()
        if self.total <= vh + 1:
            return None
        th = max(px(40), vh * vh / self.total)
        return vh, th, (vh - th) * self.top / (self.total - vh)

    def _on_bar(self, x):
        return self._bar_geom() is not None and x >= self.winfo_width() - px(16)

    def _set_bar_hot(self, hot):
        if hot != self.bar_hot:
            self.bar_hot = hot
            self.scroll_to(self.top)

    def _bar_hover(self, e):
        self._set_bar_hot(self._on_bar(e.x))
        if self.bar_hot and not self.auto:
            self.config(cursor="arrow")

    def _press(self, e):
        self.swallow = False
        if self.auto:                      # any click ends autoscroll, and does nothing else
            self._auto_stop()
            self.swallow = True
            return
        if not self._on_bar(e.x):
            return
        self.swallow = True
        vh, th, ty = self._bar_geom()
        if not ty <= e.y <= ty + th:       # on the track: jump so the thumb centres there
            self.scroll_to((e.y - th / 2) / (vh - th) * (self.total - vh))
        self.drag = (e.y, self.top)
        self.scroll_to(self.top)

    def _bar_drag(self, e):
        if self.drag:
            vh, th, _ = self._bar_geom() or (1, 0, 0)
            y0, top0 = self.drag
            self.scroll_to(top0 + (e.y - y0) * (self.total - vh) / max(1, vh - th))

    def _release(self, e):
        if self.drag:
            self.drag = None
            self.scroll_to(self.top)
        if self.swallow:                   # item clicks fire before this: clear after them
            self.after_idle(lambda: setattr(self, "swallow", False))

    # -- middle click: move the mouse up or down to scroll, like a browser. Click again
    #    (or hold the wheel down while moving, then let go) to stop.
    def _auto_press(self, e):
        if self.auto:
            return self._auto_stop()
        if self._bar_geom() is None:
            return
        self.auto = {"y": e.y_root, "moved": False, "job": None}
        self.config(cursor="sb_v_double_arrow")
        self._auto_tick()

    def _auto_release(self, e):
        if self.auto and self.auto["moved"]:
            self._auto_stop()

    def _auto_tick(self):
        if not self.auto:
            return
        if not self.winfo_viewable():
            return self._auto_stop()
        d = self.winfo_pointery() - self.auto["y"]
        dead = px(12)
        if abs(d) > dead:
            self.auto["moved"] = True
            self.scroll_to(self.top + (abs(d) - dead) * (0.2 if d > 0 else -0.2))
        self.auto["job"] = self.after(16, self._auto_tick)

    def _auto_stop(self):
        if self.auto:
            if self.auto["job"]:
                self.after_cancel(self.auto["job"])
            self.auto = None
            self.config(cursor="")


class Field(tk.Entry):
    """A flat text field with a dim placeholder while it's empty and not focused."""

    def __init__(self, master, bg=None, placeholder=""):
        bg = bg or C["panel2"]
        super().__init__(master, bg=bg, fg=C["text"], insertbackground=C["text"], relief="flat", bd=0,
                         font=F["t"], highlightthickness=0, selectbackground=C["raised"], selectforeground=C["text"])
        self.ph, self.showing = placeholder, False
        self.bind("<FocusIn>", lambda e: self._hide(), add="+")
        self.bind("<FocusOut>", lambda e: self._show(), add="+")
        self._show()

    def _show(self):
        if self.ph and not super().get():
            self.showing = True
            self.insert(0, self.ph)
            self.configure(fg=C["dim"])

    def _hide(self):
        if self.showing:
            self.showing = False
            self.delete(0, "end")
            self.configure(fg=C["text"])

    def get(self):
        return "" if self.showing else super().get()

    def set(self, value):
        self._hide()
        self.delete(0, "end")
        self.insert(0, value)
        if self.focus_get() is not self:
            self._show()


class View:
    def __init__(self, app, root):
        self.app, self.root = app, root
        self.api = Api(app)
        self.S = None
        self.page = "live"
        self.platform = "All"
        self.show_hidden = False
        self.q = ""
        self.drawer = None          # game key, "+add", or None
        self.add_folder = ""
        self.errors = {}
        self.art = {}               # (kind, key) -> PhotoImage | None | "pending"
        self.small = {}             # key -> half-size cover for the side panel
        self.tints = {}             # key -> average colour of its cover
        self.inbox = queue.Queue()
        self.anim = Anim(root)
        self.icons = Icons()
        self.visible = True
        self._job = None
        self.dirty = set()
        self.toast_job = None
        self.animated, self._anim_job = [], None
        self.chat_msgs = collections.deque(maxlen=300)   # what the chat views are built from
        self.chat_box = self.chat_side = None             # the Live tab's box, and the sidebar
        self.emote_imgs = {}                              # emote / badge url -> PhotoImage (None: no image)
        self.tc_item = self.up_item = None
        self.cd_items = {}
        root.configure(bg=C["bg"])

        self.header = Board(root, self)
        self.header.configure(height=px(56))
        self.header.pack(fill="x")
        self.body = tk.Frame(root, bg=C["bg"])
        self.body.pack(fill="both", expand=True)
        self.pages = {n: Board(self.body, self, scroll=True) for n in ("live", "games", "settings")}
        self.pages["chat"] = Board(self.body, self)    # full chat; its tab shows only after you click Open
        self.chat_tab = False
        self.pages["live"].place(x=0, y=0, relwidth=1, relheight=1)
        self.side = Board(self.body, self, bg=C["panel"], scroll=True)
        self.side_open = False
        self.toastc = Board(root, self)

        self.e_search = Field(self.pages["games"], placeholder="Search")
        self.e_search.bind("<KeyRelease>", lambda e: self._search())
        self.e_title = Field(self.side, C["bg"])
        self.e_title.bind("<KeyRelease>", lambda e: self._count())
        self.e_tags = Field(self.side, C["bg"])
        self.e_name = Field(self.side, C["bg"])
        for e in (self.e_title, self.e_tags):
            e.bind("<Return>", lambda ev: self._save_profile())
        self.e_name.bind("<Return>", lambda ev: self._add())
        self.e_fixed = Field(self.pages["live"], C["bg"], placeholder="Empty: your title from before the game")
        self.e_fixed.bind("<Return>", lambda ev: self._save_fixed())
        self.e_fixed.bind("<KeyRelease>", lambda ev: self.render_soon())
        self.fixed_err = None
        self.fixed_seen = None

        for b in list(self.pages.values()) + [self.side]:
            b.bind("<Configure>", lambda e: self.render_soon())
            b.bind("<ButtonRelease-1>", self._empty_click, add="+")
        self.header.bind("<Configure>", lambda e: self.render_soon())
        root.bind_all("<MouseWheel>", self._wheel)
        root.bind("<Control-f>", lambda e: self._focus_search())
        root.bind("<Control-F>", lambda e: self._focus_search())
        root.bind("<Escape>", lambda e: self._escape())
        root.bind("<Map>", lambda e: self._set_visible(True) if e.widget is root else None)
        root.bind("<Unmap>", lambda e: self._set_visible(False) if e.widget is root else None)
        root.protocol("WM_DELETE_WINDOW", self._close)
        self._poll()
        self._tick()

    # ------------------------------------------------------------ plumbing
    def push(self, kind, data):            # any thread
        self.inbox.put((kind, data))

    def _poll(self):
        try:
            while True:
                kind, d = self.inbox.get_nowait()
                self._on(kind, d)
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self.root.after(30 if self.visible else 250, self._poll)

    def _on(self, kind, d):
        if kind == "state":
            self.S = d
            self.render_soon()
        elif kind == "toast":
            self.toast(d)
        elif kind == "art":
            self.art.pop((d["kind"], d["key"]), None)
            self.small.pop(d["key"], None)
            self.tints.pop(d["key"], None)
            self.render_soon()
        elif kind == "art_path":
            k, key, path = d
            img = None
            if path:
                try:
                    img = tk.PhotoImage(file=path)
                except tk.TclError:
                    img = None
            self.art[(k, key)] = img
            self.render_soon()
        elif kind == "chat_msg":
            self.add_chat(d)
        elif kind == "chat_clear":
            self.chat_remove(f"u{d[0]}:{d[1].lower()}" if d[1] else "p" + d[0])
        elif kind == "chat_delete":
            if d:
                self.chat_remove("m" + d)
        elif kind == "chat_reset":
            self.drop_chat()
        elif kind == "goto":
            self.go(d)
        elif kind == "flash":
            self._flash()
        elif kind == "show":
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
            if IS_WIN:
                try:
                    ctypes.windll.user32.SetForegroundWindow(self.hwnd())
                except Exception:
                    pass
        elif kind == "quit":
            self.root.destroy()

    def hwnd(self):
        return ctypes.windll.user32.GetParent(self.root.winfo_id()) if IS_WIN else 0

    def _set_visible(self, on):
        self.visible = on
        self.app.visible = on

    def _close(self):
        if self.app.tray_ok:
            self.root.withdraw()
            self._set_visible(False)
            self.app.post("call", self.app.on_close)
        else:
            self.app.post("call", self.app.quit)

    def _tick(self):
        """Once a second: the on-air timecode and the sign-in countdown (text only, no redraw)."""
        try:
            self.app.focused = self.root.focus_displayof() is not None
            if self.visible and self.S:
                pg = self.pages["live"]
                if self.tc_item and self.page == "live":
                    pg.itemconfigure(self.tc_item, text=self.timecode())
                since = self.live_streams()[1]
                if self.up_item and since and self.page == "live":
                    pg.itemconfigure(self.up_item, text=self.timecode(since))
                for key, item in self.cd_items.items() if self.page == "settings" else ():
                    self.pages["settings"].itemconfigure(item, text=self.countdown(key))
            self.root.after(1000, self._tick)
        except tk.TclError:
            pass

    def art_img(self, kind, key):
        v = self.art.get((kind, key), "missing")
        if v == "missing":
            self.art[(kind, key)] = "pending"
            self.api.request_art(kind, key)
            return None
        return None if v == "pending" else v

    def small_cover(self, key):
        if key not in self.small:
            img = self.art_img("cover", key)
            self.small[key] = img.subsample(2) if img else None
            if not img:
                self.small.pop(key)
        return self.small.get(key)

    def tint(self, key, img):
        """Average colour of a cover, sampled on a small grid (the Live panel is lit with it)."""
        if key not in self.tints:
            r = g = b = n = 0
            w, h = img.width(), img.height()
            for i in range(1, 9):
                for j in range(1, 11):
                    p = img.get(w * i // 9, h * j // 11)
                    r, g, b, n = r + p[0], g + p[1], b + p[2], n + 1
            self.tints[key] = "#%02x%02x%02x" % (r // n, g // n, b // n)
        return self.tints[key]

    # ------------------------------------------------------------ rendering
    def render_soon(self, delay=16):
        if not self._job:
            self._job = self.root.after(delay, self._render)

    def _render(self):
        self._job = None
        if not self.S:
            return
        if self.anim.busy:      # never cut a running animation short: draw right after it
            self._job = self.root.after(40, self._render)
            return
        if not self.S["settings"].get("chat_anim", True) and self.animated:
            self.animated = []      # stop playing; the emotes stay, as still images
            self.emote_imgs = {k: v for k, v in self.emote_imgs.items() if v is not None}
        if not self.S["settings"].get("chat") and (self.chat_box or self.chat_side or self.chat_msgs):
            self.drop_chat()
        self.draw_header()
        self.draw_page(self.page)
        if self.side_open:
            self.draw_side()

    def draw_page(self, name):
        if name == "chat" and not self.chat_tab:
            return
        b = self.pages[name]
        b.begin()
        if name == "live":
            self.tc_item = self.up_item = None
        if name == "settings":
            self.cd_items = {}
        h = getattr(self, "draw_" + name)(b, b.winfo_width())
        b.end(h)

    def go(self, page):
        if page == self.page:
            return
        old, self.page = self.page, page
        new = self.pages[page]
        self.draw_header(animate_from=old)
        new.place(x=0, y=px(10), relwidth=1, relheight=1)
        tk.Misc.tkraise(new)
        if self.side_open:
            tk.Misc.tkraise(self.side)
        self.pages[old].place_forget()
        if self.S:
            new.update_idletasks()
            self.draw_page(page)
        self.anim.run("page", 220, lambda e: new.place_configure(y=px(10) * (1 - e)))

    def _empty_click(self, e):
        b = e.widget
        if getattr(b, "swallow", False) or getattr(b, "drag", None):
            return
        cur = b.find_withtag("current")
        if cur and any(t.startswith("h") for t in b.gettags(cur[0])):
            return
        if self.side_open and b is not self.side:
            self.close_side()

    def _wheel(self, e):
        w = self.root.winfo_containing(e.x_root, e.y_root)
        if isinstance(w, tk.Text):
            return            # the chat scrolls itself
        while w is not None and not isinstance(w, Board):
            w = w.master
        if w is not None:
            w.wheel(e.delta)

    def _focus_search(self):
        self.go("games")
        self.root.after(30, lambda: (self.e_search.focus_set(), self.e_search.select_range(0, "end")))

    def _escape(self):
        if self.side_open:
            self.close_side()
        elif self.root.focus_get() is self.e_search:
            self.e_search.set("")
            self._search()
            self.root.focus_set()

    def _search(self):
        q = self.e_search.get().strip().lower()
        if q != self.q:
            self.q = q
            self.draw_page("games")

    # ------------------------------------------------------------ header
    def draw_header(self, animate_from=None):
        S, hb = self.S, self.header
        if not S:
            return
        W = hb.winfo_width()
        hb.begin()
        hb.create_line(0, px(55), W, px(55), fill=C["line"])
        on, cur = S["settings"]["detection"], S["current"]
        logo = self.icons("logo_app")
        if logo:
            hb.create_image(px(40), px(28), image=logo)
        hb.text(px(60), px(28), APP_NAME, "brand", anchor="w")
        hb.dot(px(60) + F["brand"].measure(APP_NAME) + px(14), px(28), C["live"] if cur else (C["dim"] if on else C["faint"]))
        x = px(206)
        tabs = {}
        names = (("live", "Live"), ("games", "Games")) + ((("chat", "Chat"),) if self.chat_tab else ()) + (
            ("settings", "Settings"),)
        for name, label in names:
            w = F["b"].measure(label) + px(28) + (px(20) if name == "chat" else 0)
            tabs[name] = (x, w)
            x += w + px(4)
        def pill_at(n):
            tx, tw = tabs.get(n, tabs["live"])
            return tx, px(10), tx + tw, px(46)
        pill = rrect(hb, *pill_at(self.page), px(10), fill=C["raised"], outline=C["raised"])
        if animate_from in tabs:
            a, c = pill_at(animate_from), pill_at(self.page)
            ref = [pill]

            def step(e):
                hb.delete(ref[0])
                ref[0] = rrect(hb, *[a[i] + (c[i] - a[i]) * e for i in range(4)], px(10), fill=C["raised"],
                               outline=C["raised"])
                hb.tag_lower(ref[0], "tab")
            self.anim.run("tabs", 220, step)
        for name, (tx, tw) in tabs.items():
            t = hb.tag()
            label = {"live": "Live", "games": "Games", "chat": "Chat", "settings": "Settings"}[name]
            hit = hb.create_rectangle(tx, px(10), tx + tw, px(46), fill="", outline="", tags=(t, "tab"))
            lw = tw - (px(20) if name == "chat" else 0)
            hb.text(tx + lw / 2, px(28), label, "b", fill=C["text"] if name == self.page else C["muted"],
                    anchor="center", tags=(t, "tab"))
            if name == "chat":      # close the Chat tab
                xt = hb.tag()
                hb.create_rectangle(tx + tw - px(30), px(16), tx + tw - px(6), px(40), fill="", outline="",
                                    tags=(xt, "tab"))
                glyph(hb, "x", tx + tw - px(18), px(28), C["dim"], tags=(xt, "tab"), s=px(14))
                hb.hot(xt, self.close_chat_tab)
            if name == "settings" and (not self.linked() or S["update"]):
                hb.dot(tx + tw - px(8), px(22), C["amber"], r=3, tags=(t, "tab"))
            hb.hot(t, lambda n=name: self.go(n))
        sx = W - px(32) - px(36)
        hb.switch(sx, px(18), on, lambda: self.api.set_detection(not on))
        hb.text(sx - px(12), px(20), "Game detection", "sb", anchor="e")
        hb.text(sx - px(12), px(38), "Off" if not on else ("On air" if cur else "Watching for games"), "xs",
                fill=C["dim"], anchor="e")
        hb.end(0)

    # ------------------------------------------------------------ live
    def live_game(self):
        cur = self.S["current"]
        return next((g for g in self.S["games"] if g["name"] == cur), None) if cur else None

    def timecode(self, since=None):
        since = since or self.S.get("on_air_since")
        if not since:
            return ""
        s = max(0, int(time.time() - since))
        return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"

    def linked(self):
        """The connected platforms' state."""
        return [self.S[k] for k in PLATFORMS if self.S[k]["connected"]]

    def live_streams(self):
        """([(platform name, viewers)] that are live, since when)."""
        live = [(p["name"], p["stream"]) for p in self.linked() if (p["stream"] or {}).get("live")]
        return [(n, st["viewers"]) for n, st in live], min((st["since"] for _, st in live if st["since"]), default=0)

    def draw_live(self, b, W):
        S = self.S
        x1, x2, y = px(40), W - px(40), px(28)
        st = S["setup"]
        if not (st["account"] and st["games"] and st["detection"]):
            y = self.draw_setup(b, x1, y, x2) + px(16)
        y = self.draw_onair(b, x1, y, x2) + px(16)

        chat_on, tw_on = S["settings"].get("chat"), bool(self.linked())
        rx = x2 - px(400)
        lx2 = rx - px(16)
        if S["settings"].get("activity"):    # chat and activity side by side, the switches below
            ph = px(380)
            self.draw_chat_box(b, x1, y, lx2, y + ph, chat_on, tw_on)
            self.draw_events(b, rx, y, x2, y + ph)
            y += ph + px(16)
            y = self.draw_streaming(b, x1, y, x2) + px(16)
        else:
            ph = max(self.stream_h(), px(380) if chat_on and tw_on else 0)
            self.draw_chat_box(b, x1, y, lx2, y + ph, chat_on, tw_on)
            self.draw_streaming(b, rx, y, x2, ph)
            y += ph + px(16)
        return y + px(24)

    def stream_h(self):
        return px(48) + px(64) * 3 + px(124)

    def draw_streaming(self, b, x1, y, x2, h=None):
        h = h or self.stream_h()
        b.panel(x1, y, x2, y + h)
        b.text(x1 + px(20), y + px(28), "While streaming", "b", anchor="w")
        rows = (("back_to_chatting", "Back to Just Chatting", "When you close a game"),
                ("live_only", "Only while I'm live", "Nothing changes while you're offline"),
                ("notifications", "Notifications", "Silent, when the window isn't in front"))
        yy = self.toggle_rows(b, x1, y + px(48), x2, rows, first_line=False)
        b.create_line(x1 + 1, yy, x2 - 1, yy, fill=C["line"])
        b.text(x1 + px(20), yy + px(24), "Title when a game closes", "b", anchor="w")
        saved = self.S["settings"].get("fixed_title") or ""
        if saved != self.fixed_seen:      # only when the setting itself changed: never wipes what you're typing
            self.fixed_seen = saved
            self.e_fixed.set(saved)
        typed = self.e_fixed.get().strip()
        if self.fixed_err:
            sub, col = self.fixed_err, C["red"]
        elif typed != saved:
            sub, col = "Press Enter or Save", C["amber"]
        else:
            sub, col = ("Always goes back to this" if saved else "Goes back to your title from before the game"), C["dim"]
        b.text(x1 + px(20), yy + px(44), fit_text(sub, F["s"], x2 - x1 - px(40)), "s", fill=col, anchor="w")
        bw = b.button(x2 - px(20), yy + px(64), "Save", self._save_fixed, "secondary", h=40, anchor="ne",
                      under=C["panel"])
        self.field_box(b, x1 + px(20), yy + px(64), x2 - px(20) - bw - px(8), self.e_fixed)
        return y + h

    def _save_fixed(self):
        r = self.api.set_setting("fixed_title", self.e_fixed.get())
        self.fixed_err = r.get("error")
        if not self.fixed_err:
            self.S["settings"]["fixed_title"] = self.e_fixed.get().strip()
            self.root.focus_set()
        self.render_soon()

    def draw_chat_box(self, b, x1, y1, x2, y2, chat_on, tw_on):
        """Your chat on the Live tab. Clicking it opens the full chat as a sidebar."""
        b.panel(x1, y1, x2, y2)
        t = b.tag()
        b.text(x1 + px(20), y1 + px(28), "Chat", "b", anchor="w", tags=(t,))
        if not chat_on or not tw_on:
            msg = "Read your chat right here, with 7TV and BetterTTV emotes and badges"
            b.text(x1 + px(20), y1 + px(60), msg, "t", fill=C["dim"], anchor="w")
            if not tw_on:
                b.button(x1 + px(20), y1 + px(88), "Connect an account", lambda: self.go("settings"), "secondary", h=32,
                         under=C["panel"])
            else:
                b.button(x1 + px(20), y1 + px(88), "Turn on chat", lambda: self._toggle("chat", True), "primary", h=32,
                         under=C["panel"])
            return
        sub, col = self.chat_status()
        b.text(x1 + px(20) + F["b"].measure("Chat") + px(12), y1 + px(28), sub, "s", fill=col, anchor="w", tags=(t,))
        b.hot(t, self.open_chat)
        w = b.button(x2 - px(12), y1 + px(12), "Open", self.open_chat, "ghost", h=32, anchor="ne", under=C["panel"])
        b.button(x2 - px(12) - w - px(4), y1 + px(12), "Clear", self.clear_chat, "ghost", h=32, anchor="ne",
                 under=C["panel"])
        b.create_line(x1 + 1, y1 + px(56), x2 - 1, y1 + px(56), fill=C["line"])
        b.widget(self.chat_preview(), x1 + px(1), y1 + px(57), x2 - x1 - px(2), y2 - y1 - px(64))

    KIND = {"follow": ("Follow", "#7ab8ff"), "sub": ("Sub", "#9b7bff"), "gift": ("Gift", "#e879a9"), "raid": ("Raid", "#e8ad3d"),
            "cheer": ("Cheer", "#43d394"), "first": ("New", "#5fd3e0"), "note": ("Note", "#a3a3ad")}

    MARK = {"twitch": "twitch_btn", "kick": "kick"}    # which platform a line came from, when both are connected

    def draw_events(self, b, x1, y, x2, y2):
        S = self.S
        ask = S["twitch"]["connected"] and not S["twitch"].get("followers_ok")
        b.panel(x1, y, x2, y2)
        b.text(x1 + px(20), y + px(28), "Stream activity", "b", anchor="w")
        yy = y + px(76)
        if ask:   # signed in before followers were part of the app: one more approval on twitch.tv
            b.button(x2 - px(12), y + px(12), "Allow", lambda: self.api.connect("twitch"), "twitch", h=32, anchor="ne", under=C["panel"])
            b.text(x1 + px(20), y + px(64), fit_text("New followers need one more Twitch permission", F["s"],
                                                      x2 - x1 - px(40)), "s", fill=C["amber"], anchor="w")
            yy += px(28)
        b.create_line(x1 + 1, yy - px(24), x2 - 1, yy - px(24), fill=C["line"])
        evs = S["events"][:max(0, (y2 - yy) // px(36))]
        if not evs:
            msg = ("Connect Twitch or Kick in Settings to see followers, subs, raids and cheers" if not self.linked()
                   else "New followers, subs, gifted subs, raids, cheers and first-time chatters show up here as they happen")
            b.text(x1 + px(20), yy - px(8), msg, "t", fill=C["dim"], anchor="nw", width=x2 - x1 - px(40))
            return y2
        for e in evs:
            label, col = self.KIND.get(e["kind"], self.KIND["note"])
            b.text(x1 + px(20), yy, time.strftime("%H:%M", time.localtime(e["t"])), "monos", fill=C["dim"], anchor="w")
            w = F["xs"].measure(label) + px(16)
            rrect(b, x1 + px(80), yy - px(11), x1 + px(80) + w, yy + px(11), px(6), fill=mix(C["panel"], col, .18),
                  outline=mix(C["panel"], col, .18))
            b.text(x1 + px(80) + w / 2, yy, label, "xs", fill=col, anchor="center")
            text = e["text"] + (f"  ·  {e['msg']}" if e.get("msg") else "")
            mark = self.icons(self.MARK[e["platform"]]) if len(self.linked()) > 1 else None
            if mark:
                b.create_image(x1 + px(80) + w + px(18), yy, image=mark)
                w += px(24)
            b.text(x1 + px(80) + w + px(12), yy, fit_text(text, F["t"], x2 - x1 - w - px(116)), "t", anchor="w")
            yy += px(36)
        return y2

    def toggle_rows(self, b, x1, y, x2, rows, first_line=True, rh=64):
        for i, (key, title, sub) in enumerate(rows):
            if i or first_line:
                b.create_line(x1 + 1, y, x2 - 1, y, fill=C["line"])
            b.text(x1 + px(20), y + px(rh / 2 - 9), title, "b", anchor="w")
            b.text(x1 + px(20), y + px(rh / 2 + 10), sub, "s", fill=C["dim"], anchor="w")
            on = bool(self.S["settings"].get(key))
            b.switch(x2 - px(20) - px(36), y + px(rh / 2 - 10), on, lambda k=key, v=on: self._toggle(k, not v))
            y += px(rh)
        return y

    def _toggle(self, key, value):
        self.S["settings"][key] = value
        self.api.set_setting(key, value)

    def draw_setup(self, b, x1, y, x2):
        S, st = self.S, self.S["setup"]
        h = px(128)
        b.panel(x1, y, x2, y + h)
        b.text(x1 + px(24), y + px(28), "Finish setting up", "h2")
        b.text(x1 + px(24), y + px(54), "Three steps, then your category follows your game", "s", fill=C["dim"],
               width=px(220))
        n = len(S["games"])
        steps = [
            (st["account"], "Connect an account", "Signed in as " + ", ".join(p["login"] for p in self.linked())
             if st["account"] else "Twitch, Kick or both", "Connect", lambda: self.go("settings")),
            (st["games"], "Find your games", f"{n} game{'' if n == 1 else 's'} found" if n
             else ("Scanning…" if S["scanning"] else "Scan this PC"), None if S["scanning"] else "Scan", self.api.scan),
            (st["detection"], "Turn on detection", "Watching for games" if st["detection"]
             else "Switches your category", "Turn on", lambda: self.api.set_detection(True)),
        ]
        cx = x1 + px(288)
        cw = (x2 - cx) / 3
        nxt = False
        for i, (done, title, sub, act, fn) in enumerate(steps):
            sx = cx + cw * i
            b.create_line(sx, y + 1, sx, y + h - 1, fill=C["line"])
            ox, oy = sx + px(36), y + px(32)
            if done:
                b.dot(ox, oy, C["live"], r=12)
                glyph(b, "check", ox, oy, C["bg"], s=px(14))
            else:
                b.create_oval(ox - px(12), oy - px(12), ox + px(12), oy + px(12), outline=C["line2"], width=px(1.5))
                b.text(ox, oy, str(i + 1), "sb", fill=C["muted"], anchor="center")
            b.text(sx + px(60), oy, title, "b", anchor="w")
            b.text(sx + px(60), oy + px(26), sub, "s", fill=C["live"] if done else C["dim"], anchor="w")
            if not done and act and not nxt:
                nxt = True
                b.button(sx + px(60), oy + px(46), act, fn, "primary", h=32, under=C["panel"])
        return y + h

    def draw_onair(self, b, x1, y, x2):
        S = self.S
        on, g = S["settings"]["detection"], self.live_game()
        rows = self.linked() or [S["twitch"]]       # a category line for each platform you're signed in to
        h = px(272) + px(48) * (len(rows) - 1)
        cover = self.art_img("cover", g["key"]) if g else None
        if cover:
            # the panel is lit by the cover's own colour, fading out to the right
            tint = mix(C["panel"], self.tint(g["key"], cover), .30)
            rrect(b, x1, y, x2, y + h, px(16), fill=C["panel"], outline="")
            steps = 48
            span = (x2 - x1) * .85
            for i in range(steps):
                xa = x1 + px(16) + span * i / steps
                b.create_rectangle(xa, y + 1, xa + span / steps + 1, y + h - 1, outline="",
                                   fill=mix(tint, C["panel"], i / steps))
            b.create_rectangle(x1 + 1, y + px(16), x1 + px(17), y + h - px(16), outline="", fill=tint)
            rrect(b, x1 + 1, y + 1, x1 + px(34), y + h - 1, px(16), fill=tint, outline="")
            border = rrect(b, x1, y, x2, y + h, px(16), fill="", outline=C["line"])
            under = tint
        else:
            border = b.panel(x1, y, x2, y + h)
            under = C["panel"]
        self.onair_border = border
        px1, py1 = x1 + px(24), y + px(24)
        cw, ch = ART_SIZES[1], ART_SIZES[2]
        if cover:
            b.create_image(px1, py1, image=cover, anchor="nw")
            mask_corners(b, px1, py1, px1 + cw, py1 + ch, px(12), under)
        else:
            rrect(b, px1, py1, px1 + cw, py1 + ch, px(12), fill=C["panel2"], outline=C["panel2"])
            if g:
                b.text(px1 + cw / 2, py1 + ch / 2, initial_of(g["name"]), "init", fill=C["initial"], anchor="center")
            else:
                glyph(b, "pad", px1 + cw / 2, py1 + ch / 2, C["faint"], s=px(40))
        tx = px1 + cw + px(32)
        tw = x2 - px(24) - tx
        ty = y + px(40)
        if S["settings"].get("viewers") and self.linked():
            live, since = self.live_streams()
            names = " and ".join(p["name"] for p in self.linked())
            if live:
                n = live[0][1]
                label = (f"{n:,} viewer{'' if n == 1 else 's'}" if len(live) == 1
                         else "  ".join(f"{name} {v:,}" for name, v in live))
                b.text(x2 - px(24), ty, label, "mono", fill=C["text"], anchor="e")
                lx = x2 - px(24) - F["mono"].measure(label) - px(12)
                if since:
                    up = self.timecode(since)
                    self.up_item = b.text(lx, ty, up, "mono", fill=C["muted"], anchor="e")
                    lx -= F["mono"].measure(up) + px(12)
                txt = f"Live on {live[0][0]}" if len(live) == 1 else "Live"
                b.text(lx, ty, txt, "sb", fill=C["red"], anchor="e")
                b.dot(lx - F["sb"].measure(txt) - px(10), ty, C["red"])
            elif any(p["stream"] is None for p in self.linked()):
                b.text(x2 - px(24), ty, "Checking viewers…", "s", fill=C["dim"], anchor="e")
            else:
                b.text(x2 - px(24), ty, f"Offline on {names}", "s", fill=C["dim"], anchor="e")
        if not on:
            b.dot(tx + px(4), ty, C["faint"])
            b.text(tx + px(18), ty, "Detection is off", "sb", fill=C["dim"], anchor="w")
        elif g:
            b.dot(tx + px(4), ty, C["live"])
            b.text(tx + px(18), ty, "On air", "sb", fill=C["live"], anchor="w")
            self.tc_item = b.text(tx + px(18) + F["sb"].measure("On air") + px(10), ty, self.timecode(), "mono",
                                  fill=C["muted"], anchor="w")
        else:
            b.dot(tx + px(4), ty, C["dim"])
            b.text(tx + px(18), ty, "Idle", "sb", fill=C["dim"], anchor="w")
        if g:
            b.text(tx, ty + px(20), fit_text(g["name"], F["game"], tw), "game")
            px_ = tx
            for p in g["platforms"]:
                img = self.icons(PLATFORM_ICON.get(p, "p_other"))
                if img:
                    b.create_image(px_ + px(8), ty + px(78), image=img)
                    px_ += px(22)
                b.text(px_, ty + px(78), plat_name(p), "s", fill=C["dim"], anchor="w")
                px_ += F["s"].measure(plat_name(p)) + px(16)
        else:
            title = "Turn on game detection to switch categories automatically" if not on else (
                S["current"] or "Waiting for a game")
            b.text(tx, ty + px(24), title, "h1", fill=C["muted"], width=tw)
            if on:
                b.text(tx, ty + px(78), "Start a game and your category switches to it", "s", fill=C["dim"], anchor="w")
        ly = y + px(152)
        b.create_line(tx, ly, x2 - px(24), ly, fill=mix(C["line"], C["line2"], .5))
        cy = ly + px(42)
        for i, p in enumerate(rows):
            cy = ly + px(42) + px(48) * i
            self.draw_category(b, p, tx, x2, cy)
        if g and g.get("profile"):
            prof = g["profile"]
            yy, xx = cy + px(42), tx
            b.text(xx, yy, "Profile", "xs", fill=C["dim"], anchor="w")
            xx += F["xs"].measure("Profile") + px(8)
            if prof.get("title"):
                s = fit_text(prof["title"], F["s"], x2 - px(24) - xx - px(160))
                b.text(xx, yy, s, "s", fill=C["muted"], anchor="w")
                xx += F["s"].measure(s) + px(8)
            for tag in prof.get("tags") or []:
                w = F["xs"].measure(tag) + px(16)
                if xx + w > x2 - px(24):
                    break
                rrect(b, xx, yy - px(11), xx + w, yy + px(11), px(6), fill=C["raised"], outline=C["raised"])
                b.text(xx + w / 2, yy, tag, "xs", fill=C["muted"], anchor="center")
                xx += w + px(6)
        return y + h

    def draw_category(self, b, p, tx, x2, cy):
        """One platform's current category, and whether it's in step with your game."""
        key = p["name"].lower()
        rrect(b, tx, cy - px(18), tx + px(36), cy + px(18), px(8), fill=C[key + "_bg"], outline=C[key + "_bg"])
        ti = self.icons(self.MARK[key])
        if ti:
            b.create_image(tx + px(18), cy, image=ti)
        c = p["category"]
        b.text(tx + px(52), cy - px(9), f"{p['name']} category", "xs", fill=C["dim"], anchor="w")
        b.text(tx + px(52), cy + px(10), (c.get("name") or "Unknown") if p["connected"] else "Not connected", "b",
               anchor="w")
        if not p["connected"]:
            txt, col = "Connect Twitch or Kick in Settings", C["amber"]
        elif p["live_wait"]:
            txt = "Waiting for you to go live" if p["live_wait"] == "offline" else "Can't check if you're live, retrying"
            col = C["amber"]
        elif c.get("busy"):
            txt, col = "Updating…", C["muted"]
        elif c.get("error"):
            txt, col = c["error"], C["red"]
        elif c.get("kept"):
            txt, col = f"You picked this on {p['name']}, so it stays", C["dim"]
        else:
            txt, col = (f"Synced {c['ago']}" if c.get("ago") else "Changes when a game starts"), C["dim"]
        t = b.tag()
        b.text(x2 - px(24), cy, txt, "s", fill=col, anchor="e", tags=(t,))
        if not p["connected"]:
            b.hot(t, lambda: self.go("settings"))

    def _flash(self):
        """A game was detected: the On-air panel's edge lights up green, then fades back."""
        if self.page != "live" or not getattr(self, "onair_border", None):
            return
        b, item = self.pages["live"], self.onair_border
        self.anim.run("flash", 900, lambda e: b.itemconfigure(item, outline=mix(C["live"], C["line"], e)))

    # ------------------------------------------------------------ games
    def platform_counts(self):
        c = {}
        for g in self.S["games"]:
            for p in g["platforms"]:
                c[p] = c.get(p, 0) + 1
        return [("All", len(self.S["games"]))] + sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))

    def draw_games(self, b, W):
        S = self.S
        x1, x2, y = px(40), W - px(40), px(28)
        if self.show_hidden and not S["hidden"]:   # the last hidden game was restored
            self.show_hidden = False
        b.text(x1, y, "Games", "h1")
        n = len(S["games"])
        plats = len({p for g in S["games"] for p in g["platforms"]})
        listed = [g for g in S["games"] if (not self.q or self.q in g["name"].lower())
                  and (self.platform == "All" or self.platform in g["platforms"])]
        if self.show_hidden:
            sub = "Hidden games are never tracked. Restore one, then scan again to bring it back"
        elif not n:
            sub = "No games yet, scan your PC to find them"
        elif len(listed) != n:
            sub = f"Showing {len(listed)} of {n} games"
        else:
            sub = f"{n} game{'' if n == 1 else 's'} on {plats} platform{'' if plats == 1 else 's'}"
        b.text(x1, y + px(44), sub, "s", fill=C["dim"])
        scanning = S["scanning"]
        w = b.button(x2, y + px(8), (S["scan_label"] or "Scanning…") if scanning else "Scan for games",
                     self.api.scan, "primary", icon=None if scanning else "scan", anchor="ne", disabled=scanning)
        b.button(x2 - w - px(12), y + px(8), "Add game", self.open_add, "secondary", icon="plus", anchor="ne")

        # toolbar: search, platform filters, list/grid switch
        ty = y + px(80)
        rrect(b, x1, ty, x1 + px(240), ty + px(36), px(10), fill=C["panel2"], outline=C["line2"])
        si = self.icons("search")
        if si:
            b.create_image(x1 + px(20), ty + px(18), image=si)
        b.widget(self.e_search, x1 + px(36), ty + px(8), px(150), px(20))
        if not self.q:
            kw = F["monos"].measure("Ctrl F") + px(10)
            rrect(b, x1 + px(232) - kw, ty + px(8), x1 + px(232), ty + px(28), px(5), fill=C["panel"], outline=C["line2"])
            b.text(x1 + px(232) - kw / 2, ty + px(18), "Ctrl F", "monos", fill=C["dim"], anchor="center")
        seg_x = x2 - px(72)
        rrect(b, seg_x, ty, x2, ty + px(36), px(10), fill=C["panel"], outline=C["line2"], tags=("segbg",))
        grid = S["settings"].get("view") != "list"
        kx = seg_x + px(4) + (px(32) if grid else 0)
        knob = rrect(b, kx, ty + px(4), kx + px(32), ty + px(32), px(7), fill=C["raised"], outline=C["raised"])
        for i, mode in enumerate(("list", "grid")):
            t = b.tag()
            bx = seg_x + px(4) + px(32) * i
            b.create_rectangle(bx, ty + px(4), bx + px(32), ty + px(32), fill="", outline="", tags=(t,))
            glyph(b, mode, bx + px(16), ty + px(18), C["text"] if (mode == "grid") == grid else C["dim"], tags=(t,),
                  s=px(16))
            b.hot(t, lambda m=mode: self._set_view(b, knob, m, seg_x, ty))

        chips = self.platform_counts()
        if not any(c[0] == self.platform for c in chips):
            self.platform = "All"
        if S["hidden"]:
            chips.append(("__hidden", len(S["hidden"])))
        cx, cy = x1 + px(252), ty
        limit = seg_x - px(12)
        boxes = []
        for name, count in chips:
            label = "Hidden" if name == "__hidden" else ("All" if name == "All" else plat_name(name))
            img = None if name in ("All", "__hidden") else self.icons(PLATFORM_ICON.get(name, "p_other"))
            w = px(24) + (px(22) if img else 0) + F["b"].measure(label) + px(8) + F["monos"].measure(str(count))
            if cx + w > limit and cx > x1 + px(252):
                cx, cy = x1 + px(252), cy + px(44)
            boxes.append((name, label, img, count, cx, cy, w))
            cx += w + px(4)
        sel = "__hidden" if self.show_hidden else self.platform
        selbox = next((bx for bx in boxes if bx[0] == sel), boxes[0])
        pill = rrect(b, selbox[4], selbox[5], selbox[4] + selbox[6], selbox[5] + px(36), px(10), fill=C["raised"],
                     outline=C["raised"])
        for name, label, img, count, bx, by, w in boxes:
            t = b.tag()
            b.create_rectangle(bx, by, bx + w, by + px(36), fill="", outline="", tags=(t, "chip"))
            xx = bx + px(12)
            if img:
                b.create_image(xx + px(8), by + px(18), image=img, tags=(t,))
                xx += px(22)
            on = name == sel
            b.text(xx, by + px(18), label, "b", fill=C["text"] if on else C["muted"], anchor="w", tags=(t,))
            xx += F["b"].measure(label) + px(8)
            b.text(xx, by + px(18), str(count), "monos", fill=C["dim"], anchor="w", tags=(t,))
            b.hot(t, lambda nm=name, box=(bx, by, w): self._pick_chip(b, pill, selbox, box, nm))
        y = cy + px(56)

        if self.show_hidden:
            return self.draw_hidden(b, x1, y, x2)
        if not listed:
            if n:
                return self.empty(b, x1, y, x2, "No games match", "Try a different search or platform")
            return self.empty(b, x1, y, x2, "No games yet", "Scan this PC to find what's installed",
                              ("Scan for games", self.api.scan))
        return self.draw_grid(b, listed, x1, y, x2) if grid else self.draw_list(b, listed, x1, y, x2)

    def _pick_chip(self, b, pill, a, box, name):
        if name == "__hidden":
            self.show_hidden = True
        else:
            self.show_hidden, self.platform = False, name
        ax, ay, aw = a[4], a[5], a[6]
        bx, by, bw = box

        def step(e):
            x, y_, w = ax + (bx - ax) * e, ay + (by - ay) * e, aw + (bw - aw) * e
            b.delete(pill_ref[0])
            pill_ref[0] = rrect(b, x, y_, x + w, y_ + px(36), px(10), fill=C["raised"], outline=C["raised"])
            b.tag_lower(pill_ref[0], "chip")
        pill_ref = [pill]
        self.anim.run("chip", 200, step, done=lambda: self.draw_page("games"))

    def _set_view(self, b, knob, mode, seg_x, ty):
        if (self.S["settings"].get("view") != "list") == (mode == "grid"):
            return
        self.S["settings"]["view"] = mode
        a, c = (0, 1) if mode == "grid" else (1, 0)
        ref = [knob]

        def step(e):
            x = seg_x + px(4) + px(32) * (a + (c - a) * e)
            b.delete(ref[0])
            ref[0] = rrect(b, x, ty + px(4), x + px(32), ty + px(32), px(7), fill=C["raised"], outline=C["raised"])
            b.tag_raise(ref[0], "segbg")
        self.anim.run("seg", 180, step, done=lambda: self.draw_page("games"))
        self.api.set_setting("view", mode)

    def empty(self, b, x1, y, x2, title, sub, action=None):
        cx = (x1 + x2) / 2
        b.text(cx, y + px(60), title, "h2", anchor="center")
        b.text(cx, y + px(88), sub, "s", fill=C["dim"], anchor="center")
        if action:
            w = F["b"].measure(action[0]) + px(28)
            b.button(cx - w / 2, y + px(116), action[0], action[1], "primary")
        return y + px(200)

    def draw_grid(self, b, games, x1, y, x2):
        cw, ch = ART_SIZES[1], ART_SIZES[2]
        avail = x2 - x1
        cols = max(1, int((avail + px(16)) // (cw + px(16))))
        gap = (avail - cols * cw) / (cols - 1) if cols > 1 else 0   # columns fill the row
        row_h = ch + px(64)
        for i, g in enumerate(games):
            x = x1 + (i % cols) * (cw + gap)
            yy = y + (i // cols) * row_h
            self.card(b, g, x, yy, cw, ch)
        rows = (len(games) + cols - 1) // cols
        return y + rows * row_h + px(24)

    def card(self, b, g, x, y, cw, ch):
        key = g["key"]
        t, tools = b.tag(), b.tag()
        img = self.art_img("cover", key)
        if img:
            b.create_image(x, y, image=img, anchor="nw", tags=(t,))
            mask_corners(b, x, y, x + cw, y + ch, px(12), C["bg"], tags=(t,))
        else:
            rrect(b, x, y, x + cw, y + ch, px(12), fill=C["panel2"], outline=C["panel2"], tags=(t,))
            b.text(x + cw / 2, y + ch * .45, initial_of(g["name"]), "init", fill=C["initial"], anchor="center", tags=(t,))
            b.text(x + cw / 2, y + ch - px(26), g["name"], "xs", fill=C["dim"], anchor="center", justify="center",
                   width=cw - px(24), tags=(t,))
        ring = rrect(b, x, y, x + cw, y + ch, px(12), fill="", outline=C["line"], tags=(t,))
        if g.get("profile"):
            w = F["xs"].measure("Profile") + px(16)
            rrect(b, x + px(8), y + px(8), x + px(8) + w, y + px(30), px(8), fill="#0b0b0d", outline="#0b0b0d", tags=(t,))
            b.text(x + px(8) + w / 2, y + px(19), "Profile", "xs", fill=C["text"], anchor="center", tags=(t,))
        if g["playing"]:
            w = F["xs"].measure("Playing") + px(28)
            rrect(b, x + px(8), y + ch - px(30), x + px(8) + w, y + ch - px(8), px(8), fill=C["live_bg"],
                  outline=C["live_bg"], tags=(t,))
            b.dot(x + px(18), y + ch - px(19), C["live"], r=3, tags=(t,))
            b.text(x + px(26), y + ch - px(19), "Playing", "xs", fill=C["live"], anchor="w", tags=(t,))
        # hover tools: hidden until the pointer is on the card
        tool_tags = (t, tools, "tool")
        b.icon_button(x + cw - px(72), y + px(8), "edit", lambda: self.open_game(key, True), 28, fill="#0b0b0d",
                      color=C["text"], tags=tool_tags)
        b.icon_button(x + cw - px(38), y + px(8), "hide_row", lambda: self.api.hide(key), 28, fill="#0b0b0d",
                      tags=tool_tags)
        if not g["playing"]:
            pt = b.tag()
            r = px(22)
            cxp, cyp = x + cw - px(32), y + ch - px(32)
            disc = b.create_oval(cxp - r, cyp - r, cxp + r, cyp + r, fill=C["btn"], outline="", tags=(pt, t, tools, "tool"))
            glyph(b, "play", cxp + px(1), cyp, C["bg"], tags=(pt, t, tools, "tool"), s=px(20))
            b.hot(pt, lambda: self.api.play(key), disc, C["btn"], C["btn_hi"])
        b.itemconfigure(tools, state="hidden")
        b.text(x, y + ch + px(12), fit_text(g["name"], F["b"], cw), "b", tags=(t,))
        b.text(x, y + ch + px(32), fit_text(plat_line(g), F["s"], cw), "s", fill=C["dim"], tags=(t,))

        def enter():
            b.itemconfigure(tools, state="normal")
            b.itemconfigure(ring, outline=C["line2"])

        def leave():
            b.itemconfigure(tools, state="hidden")
            b.itemconfigure(ring, outline=C["line"])

        def click():
            cur = b.find_withtag("current")
            if not (cur and "tool" in b.gettags(cur[0])):
                self.open_game(key)
        b.hot(t, click, enter=enter, leave=leave)

    def draw_list(self, b, games, x1, y, x2):
        rh = px(60)
        b.create_line(x1, y, x2, y, fill=C["line"])
        for g in games:
            key = g["key"]
            t, tools = b.tag(), b.tag()
            bg = b.create_rectangle(x1, y + 1, x2, y + rh, fill=C["bg"], outline="", tags=(t,))
            b.create_line(x1, y + rh, x2, y + rh, fill=C["line"], tags=(t,))
            tx, ty = x1 + px(12), y + px(10)
            ic = self.art_img("icon", key)
            rrect(b, tx, ty, tx + px(40), ty + px(40), px(8), fill=C["panel2"], outline=C["panel2"], tags=(t,))
            if ic:
                b.create_image(tx + px(20), ty + px(20), image=ic, tags=(t,))
            else:
                b.text(tx + px(20), ty + px(20), initial_of(g["name"]), "sb", fill=C["dim"], anchor="center", tags=(t,))
            meta = plat_line(g) + (" · Profile" if g.get("profile") else "")
            b.text(tx + px(56), y + px(21), fit_text(g["name"], F["b"], x2 - tx - px(300)), "b", anchor="w", tags=(t,))
            b.text(tx + px(56), y + px(40), meta, "s", fill=C["dim"], anchor="w", tags=(t,))
            ax = x2 - px(12)
            tool_tags = (t, tools, "tool")
            for name, fn in (("hide_row", lambda k=key: self.api.hide(k)), ("edit", lambda k=key: self.open_game(k, True))) + (
                    () if g["playing"] else (("play", lambda k=key: self.api.play(k)),)):
                ax -= px(32)
                b.icon_button(ax, y + px(14), name, fn, 32, color=C["text"] if name == "play" else None, tags=tool_tags,
                              under=C["hover"])
                ax -= px(4)
            b.itemconfigure(tools, state="hidden")
            if g["playing"]:
                b.dot(ax - px(80), y + rh / 2, C["live"], r=3, tags=(t,))
                b.text(ax - px(72), y + rh / 2, "Playing", "sb", fill=C["live"], anchor="w", tags=(t,))

            def enter(bg=bg, tools=tools):
                b.itemconfigure(bg, fill=C["hover"])
                b.itemconfigure(tools, state="normal")

            def leave(bg=bg, tools=tools):
                b.itemconfigure(bg, fill=C["bg"])
                b.itemconfigure(tools, state="hidden")

            def click(key=key):
                cur = b.find_withtag("current")
                if not (cur and "tool" in b.gettags(cur[0])):
                    self.open_game(key)
            b.hot(t, click, enter=enter, leave=leave)
            y += rh
        return y + px(24)

    def draw_hidden(self, b, x1, y, x2):
        names = self.S["hidden"]
        if not names:
            return self.empty(b, x1, y, x2, "Nothing hidden", "Hover a game and click the eye icon to hide it")
        rh = px(60)
        b.create_line(x1, y, x2, y, fill=C["line"])
        for name in names:
            b.create_line(x1, y + rh, x2, y + rh, fill=C["line"])
            rrect(b, x1 + px(12), y + px(10), x1 + px(52), y + px(50), px(8), fill=C["panel2"], outline=C["panel2"])
            hi = self.icons("hidden")
            if hi:
                b.create_image(x1 + px(32), y + px(30), image=hi)
            b.text(x1 + px(68), y + rh / 2, fit_text(name, F["b"], x2 - x1 - px(240)), "b", anchor="w")
            b.button(x2 - px(12), y + px(14), "Restore", lambda n=name: self.api.restore(n), icon="restore", h=32,
                     anchor="ne")
            y += rh
        return y + px(24)

    # ------------------------------------------------------------ side panel (one game, or add a game)
    def open_game(self, key, focus=False):
        g = next((g for g in self.S["games"] if g["key"] == key), None)
        if not g:
            return
        self.drawer = key
        self.errors = {}
        prof = g.get("profile") or {}
        self.e_title.set(prof.get("title", ""))
        self.e_tags.set(", ".join(prof.get("tags") or []))
        self.open_side()
        if focus:
            self.root.after(240, self.e_title.focus_set)

    def open_add(self):
        self.drawer = "+add"
        self.errors = {}
        self.add_folder = ""
        self.e_name.set("")
        self.open_side()

    def side_w(self):
        return px(400)

    def open_chat(self):
        """Open: the full chat gets its own tab until you close it."""
        self.chat_tab = True
        if self.side_open:
            self.close_side()
        if self.page == "chat":
            self.draw_page("chat")
        self.go("chat")

    def close_chat_tab(self):
        self.chat_tab = False
        if self.page == "chat":
            self.go("live")
        if self.chat_side:
            self.forget_widget(self.pages["chat"], self.chat_side)
            self.chat_side = None
        self.draw_header()

    def open_side(self):
        dw = self.side_w()
        self.side.top = 0
        was = self.side_open
        self.side_open = True
        W = self.body.winfo_width()
        if was:
            self.side.place_configure(x=W - dw, width=dw)
            self.side.update_idletasks()
            self.draw_side()
            return
        self.side.place(x=W, y=0, width=dw, relheight=1)
        self.side.update_idletasks()
        self.draw_side()
        tk.Misc.tkraise(self.side)
        self.anim.run("side", 240, lambda e: self.side.place_configure(x=W - dw * e))

    def close_side(self):
        if not self.side_open:
            return
        W, dw = self.body.winfo_width(), self.side_w()
        self.side_open = False
        self.drawer = None
        self.root.focus_set()

        self.anim.run("side", 200, lambda e: self.side.place_configure(x=W - dw * (1 - e)),
                      done=self.side.place_forget)

    def draw_side(self):
        b = self.side
        b.begin()
        W = self.side_w()
        b.create_line(0, 0, 0, 10000, fill=C["line"])
        b.icon_button(W - px(48), px(16), "x", self.close_side, 32, under=C["panel"])
        if self.drawer == "+add":
            h = self.draw_add(b, W)
        else:
            g = next((g for g in self.S["games"] if g["key"] == self.drawer), None)
            if not g:
                b.end(0)
                self.close_side()
                return
            h = self.draw_game(b, g, W)
        b.end(h)

    def field_box(self, b, x1, y, x2, widget):
        rrect(b, x1, y, x2, y + px(40), px(10), fill=C["bg"], outline=C["line2"])
        b.widget(widget, x1 + px(12), y + px(10), x2 - x1 - px(24), px(20))

    def draw_game(self, b, g, W):
        x1, x2 = px(24), W - px(24)
        y = px(24)
        img = self.small_cover(g["key"])
        pw, ph = ART_SIZES[1] // 2, ART_SIZES[2] // 2
        if img:
            b.create_image(x1, y, image=img, anchor="nw")
            mask_corners(b, x1, y, x1 + pw, y + ph, px(8), C["panel"])
        else:
            rrect(b, x1, y, x1 + pw, y + ph, px(8), fill=C["panel2"], outline=C["panel2"])
            b.text(x1 + pw / 2, y + ph / 2, initial_of(g["name"]), "h1", fill=C["initial"], anchor="center")
        tx = x1 + pw + px(16)
        b.text(tx, y + px(28), g["name"], "h2", width=x2 - tx - px(24))
        b.text(tx, y + px(28) + F["h2"].metrics("linespace") * min(3, 1 + F["h2"].measure(g["name"]) // max(1, x2 - tx - px(24))) + px(4),
               plat_line(g), "s", fill=C["dim"], width=x2 - tx)
        if g["playing"]:
            b.dot(tx + px(3), y + ph - px(10), C["live"], r=3)
            b.text(tx + px(12), y + ph - px(10), "Playing", "sb", fill=C["live"], anchor="w")
        y += ph + px(20)
        xx = x1
        if not g["playing"]:
            xx += b.button(xx, y, "Play", lambda: self.api.play(g["key"]), "primary", icon="play", under=C["panel"]) + px(8)
        b.button(xx, y, "Hide game", lambda: (self.close_side(), self.api.hide(g["key"])), "ghost", icon="hide_row",
                 under=C["panel"])
        y += px(68)
        b.create_line(x1, y - px(16), x2, y - px(16), fill=C["line"])
        b.text(x1, y, "Game profile", "b")
        y += px(24)
        y = self.wrap(b, x1, y, x2, "Set together with the category when you launch this game. Empty fields are left "
                                    "as they are") + px(16)
        b.text(x1, y, "Stream title", "sb", fill=C["muted"])
        n = len(self.e_title.get().strip())
        self.count_item = b.text(x2, y, f"{n}/140", "monos", fill=C["red"] if n > 140 else C["dim"], anchor="ne")
        self.field_box(b, x1, y + px(22), x2, self.e_title)
        y += px(76)
        b.text(x1, y, "Tags", "sb", fill=C["muted"])
        self.field_box(b, x1, y + px(22), x2, self.e_tags)
        y += px(70)
        y = self.wrap(b, x1, y, x2, "Separate with commas, e.g. English, Chill. Up to 10 tags, letters and numbers only")
        if self.errors.get("profile"):
            y = self.wrap(b, x1, y + px(8), x2, self.errors["profile"], C["red"])
        y += px(16)
        w = b.button(x1, y, "Save profile", self._save_profile, "primary", under=C["panel"])
        if g.get("profile"):
            b.button(x1 + w + px(8), y, "Clear", lambda: self.api.clear_profile(g["key"]), "ghost", under=C["panel"])
        y += px(68)
        b.create_line(x1, y - px(16), x2, y - px(16), fill=C["line"])
        b.text(x1, y, "Install folders", "b")
        y += px(28)
        for d in g["dirs"] or ["None"]:
            y = self.wrap(b, x1, y, x2, d, C["muted"], font="monos") + px(6)
        return y + px(24)

    def wrap(self, b, x1, y, x2, s, fill=None, font="s"):
        item = b.text(x1, y, s, font, fill=fill or C["dim"], width=x2 - x1)
        return b.bbox(item)[3]

    def _count(self):
        if self.side_open and getattr(self, "count_item", None):
            n = len(self.e_title.get().strip())
            try:
                self.side.itemconfigure(self.count_item, text=f"{n}/140", fill=C["red"] if n > 140 else C["dim"])
            except tk.TclError:
                pass

    def _save_profile(self):
        if not self.drawer or self.drawer == "+add":
            return
        r = self.api.save_profile(self.drawer, self.e_title.get(), self.e_tags.get())
        self.errors = {"profile": r["error"]} if r.get("error") else {}
        if not r.get("error"):
            self.root.focus_set()
        self.draw_side()

    def draw_add(self, b, W):
        x1, x2 = px(24), W - px(24)
        y = px(28)
        b.text(x1, y, "Add a game", "h2")
        y = self.wrap(b, x1, y + px(28), x2 - px(24), "For games the scan didn't find. Anything launched from inside its "
                                                    "folder counts as this game") + px(24)
        b.text(x1, y, "Game folder", "sb", fill=C["muted"])
        y += px(22)
        bw = F["b"].measure("Browse") + px(16) + px(8) + px(28)
        rrect(b, x1, y, x2 - bw - px(8), y + px(40), px(10), fill=C["bg"], outline=C["line2"])
        path = self.add_folder or "No folder selected"
        b.text(x1 + px(12), y + px(20), fit_text(path, F["t"], x2 - bw - px(32) - x1), "t",
               fill=C["text"] if self.add_folder else C["dim"], anchor="w")
        b.button(x2, y + px(2), "Browse", self._browse, icon="folder", anchor="ne", under=C["panel"])
        y += px(60)
        b.text(x1, y, "Game name, as it appears on Twitch or Kick", "sb", fill=C["muted"])
        self.field_box(b, x1, y + px(22), x2, self.e_name)
        y += px(72)
        if self.errors.get("add"):
            y = self.wrap(b, x1, y, x2, self.errors["add"], C["red"]) + px(12)
        w = b.button(x1, y, "Add game", self._add, "primary", under=C["panel"])
        b.button(x1 + w + px(8), y, "Cancel", self.close_side, "ghost", under=C["panel"])
        return y + px(60)

    def _browse(self):
        d = filedialog.askdirectory(parent=self.root, title="Choose the game's install folder")
        if d:
            self.add_folder = os.path.normpath(d)
            if not self.e_name.get().strip():
                self.e_name.set(os.path.basename(self.add_folder))
            self.draw_side()

    def _add(self):
        r = self.api.add_game(self.e_name.get(), self.add_folder)
        if r.get("error"):
            self.errors = {"add": r["error"]}
            self.draw_side()
        else:
            self.close_side()

    # ------------------------------------------------------------ settings
    def countdown(self, key):
        dev = self.S[key]["device"]
        if not dev:
            return ""
        left = int(dev["expires_at"] - time.time())
        return f"Expires in {left // 60}:{left % 60:02d}" if left > 0 else "Expired"

    def draw_settings(self, b, W):
        S = self.S
        cw = min(px(760), W - px(80))
        x1 = (W - cw) / 2
        x2 = x1 + cw
        y = px(28)
        b.text(x1, y, "Settings", "h1")
        y += px(76)
        for key in PLATFORMS:
            b.text(x1, y, S[key]["name"], "sb", fill=C["dim"])
            y = self.draw_account(b, x1, y + px(24), x2, key) + px(32)
        b.text(x1, y, "Behaviour", "sb", fill=C["dim"])
        y += px(24)
        rows = (("back_to_chatting", "Switch to Just Chatting when I close a game",
                 "Off keeps the last game's category until you start another one"),
                ("live_only", "Only switch while I'm live",
                 "Nothing changes on your channel until you go live. Checked about once a minute"),
                ("notifications", "Show a notification when a game is detected",
                 "Silent Windows notification when the window isn't in front"))
        b.panel(x1, y, x2, y + px(64) * 3)
        self.toggle_rows(b, x1, y, x2, rows, first_line=False)
        y += px(64) * 3 + px(12)
        w = b.button(x1, y, "Send a test notification", self.api.test_notification, "secondary", h=32)
        hint = self.wrap(b, x1 + w + px(16), y + px(1), x2, "Notifications show when the window isn't in front. Windows "
                         "holds them while Do not disturb is on, which it can switch on by itself during full-screen games")
        y = max(y + px(32), hint) + px(32)
        b.text(x1, y, "Stream tools", "sb", fill=C["dim"])
        y += px(24)
        rows = (("chat", "Chat", "Your chat on the Live tab, with badges and 7TV and BetterTTV emotes"),
                ("activity", "Activity feed", "New followers, subs, gifts, raids, cheers and first-time chatters to greet"),
                ("viewers", "Viewer count and uptime", "On the Live tab while you're live, checked every 10 seconds"))
        if S["settings"].get("chat"):
            rows = rows[:1] + (("chat_anim", "Animated emotes", "Play GIF emotes in chat. Off shows them still and "
                                                             "uses a little less memory"),) + rows[1:]
        b.panel(x1, y, x2, y + px(64) * len(rows))
        self.toggle_rows(b, x1, y, x2, rows, first_line=False)
        y += px(64) * len(rows) + px(12)
        note = "Each one is only loaded while it's on, so off costs no memory or CPU"
        if not self.linked():
            note += ". They need Twitch or Kick connected"
        y = self.wrap(b, x1, y, x2, note) + px(32)
        b.text(x1, y, "Updates", "sb", fill=C["dim"])
        y = self.draw_updates(b, x1, y + px(24), x2)
        return y + px(40)

    def draw_account(self, b, x1, y, x2, key):
        tw = self.S[key]
        N, kick = tw["name"], key == "kick"
        top = y
        item = b.panel(x1, y, x2, y + px(100))
        lx, ly = x1 + px(24), y + px(24)
        rrect(b, lx, ly, lx + px(44), ly + px(44), px(10), fill=C[key + "_bg"], outline=C[key + "_bg"])
        ti = self.icons(self.MARK[key])
        if ti:
            b.create_image(lx + px(22), ly + px(22), image=ti)
        tx, tr = lx + px(64), x2 - px(24)
        y = ly + px(2)
        U = C["panel"]

        def bullet(icon, s, yy, col=None):
            img = self.icons(icon)
            if img:
                b.create_image(tx + px(8), yy + px(9), image=img)
            return self.wrap(b, tx + px(24), yy, tr, s, col or C["dim"]) + px(6)

        if tw["device"]:
            code = tw["device"]["code"]
            code = " ".join(code[i:i + 4] for i in range(0, len(code), 4)) if len(code) > 4 else code
            b.text(tx, y, f"Approve on {N}", "h2")
            y = self.wrap(b, tx, y + px(26), tr, "Kick opened in your browser. Allow access there, and this app connects "
                          "by itself" if kick else "Twitch opened in your browser with the code filled in. Check that it "
                          "matches, then click Activate and Authorize") + px(16)
            if not kick:
                rrect(b, tx, y, tr, y + px(72), px(12), fill=C["bg"], outline=C["line2"])
                b.text(tx + px(20), y + px(36), code, "code", anchor="w")
                b.button(tr - px(16), y + px(18), "Copy", lambda: self._copy(tw["device"]["code"], "Code copied"),
                         icon="copy", anchor="ne", under=C["bg"])
                y += px(88)
            b.text(tx, y + px(8), "Waiting for your approval", "s", fill=C["muted"], anchor="w")
            self.cd_items[key] = b.text(tx + F["s"].measure("Waiting for your approval") + px(12), y + px(8), self.countdown(key),
                                  "monos", fill=C["dim"], anchor="w")
            y += px(32)
            w = b.button(tx, y, f"Open {N} again", lambda: self.api.open_activation(key), key,
                         icon="kick_dark" if kick else "external", under=U)
            b.button(tx + w + px(8), y, "Cancel", lambda: self.api.cancel_connect(key), "ghost", under=U)
            y += px(36)
        elif tw["error"]:
            t, s = ERRORS.get(tw["error"], ERRORS["refused"])
            b.text(tx, y, t.format(n=N), "h2")
            y = self.wrap(b, tx, y + px(26), tr, s.format(n=N)) + px(12)
            y = bullet("shield", f"Your {N} account wasn't changed", y) + px(10)
            w = b.button(tx, y, "Try again", lambda: self.api.connect(key), key, under=U)
            b.button(tx + w + px(8), y, "Back", lambda: self.api.cancel_connect(key), "ghost", under=U)
            y += px(36)
        elif tw["connected"]:
            b.text(tx, y, f"Connected as {tw['login'] or 'your channel'}", "h2")
            y = self.wrap(b, tx, y + px(26), tr, "Your category follows the game you're playing while game detection is "
                                                "on") + px(20)
            colw = (tr - tx) / 3
            for i, (k, v) in enumerate((("Current category", tw["category"].get("name") or "Checking…"),
                                        ("Permission", "Update channel" if kick else
                                         "Broadcast, followers" if tw.get("followers_ok") else "Manage broadcast"),
                                        ("Last checked", tw["checked"]))):
                b.text(tx + colw * i, y, k, "xs", fill=C["dim"])
                b.text(tx + colw * i, y + px(18), fit_text(v, F["b"], colw - px(12)), "b")
            y += px(56)
            y = bullet("lock", f"Stored encrypted on this PC. Disconnecting also cancels the sign-in on {N}'s side",
                       y) + px(12)
            w = b.button(tx, y, "Open my channel", lambda: self.api.channel(key), icon="external", under=U)
            b.button(tx + w + px(8), y, "Disconnect", lambda: self.api.disconnect(key), "danger", icon="logout", under=U)
            y += px(36)
        else:
            b.text(tx, y, f"Connect your {N} account", "h2")
            y = self.wrap(b, tx, y + px(26), tr, f"You approve it on {key}.{'com' if kick else 'tv'}. This app never sees your password") + px(14)
            y = bullet("shield", "It can read your profile and channel, and change your category, title and tags" if kick else
                       "One permission only: “Manage your broadcast”, for your category, title and tags", y)
            y = bullet("lock", "Your sign-in is encrypted on this PC. Our sign-in server passes it to Kick and never stores it"
                       if kick else "Your sign-in is encrypted for your Windows account and never leaves this PC", y)
            if tw["lost_login"]:
                y = self.wrap(b, tx, y, tr, "Your previous sign-in expired or came from an older version, connect again",
                              C["amber"]) + px(6)
            y += px(10)
            w = b.button(tx, y, f"Connect with {N}", lambda: self._connect(key), key,
                         icon="kick_dark" if kick else "twitch_btn", under=U)
            b.text(tx + w + px(16), y + px(18), "You can disconnect any time", "s", fill=C["dim"], anchor="w")
            y += px(36)
        bottom = max(y + px(24), top + px(100))
        b.delete(item)
        p = b.panel(x1, top, x2, bottom)
        b.tag_lower(p)
        return bottom

    def _connect(self, key):
        self.api.connect(key)
        self.toast({"text": f"Opening {self.S[key]['name']}…", "kind": "info", "ms": 1600})

    def _copy(self, text, done):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.toast({"text": done, "kind": "ok", "ms": 1800})

    def draw_updates(self, b, x1, y, x2):
        S, u, us = self.S, self.S["update"], self.S["update_state"] or {}
        top = y
        item = b.panel(x1, y, x2, y + px(80))
        tx, tr = x1 + px(24), x2 - px(24)
        U = C["panel"]
        if u:
            y += px(24)
            b.text(tx, y, f"Version {u.get('version')} is ready", "h2")
            y = self.wrap(b, tx, y + px(26), tr, f"You have {S['version']}. Your games, settings and sign-ins are "
                                                "kept") + px(12)
            notes = (u.get("notes") or "No release notes.").strip()
            lines = notes.splitlines()[:12]
            y = self.wrap(b, tx, y, tr, "\n".join(lines) + ("\n…" if len(notes.splitlines()) > 12 else ""), C["muted"]) + px(12)
            if us.get("busy"):
                p = us.get("progress") or 0
                rrect(b, tx, y, tr, y + px(6), px(3), fill=C["raised"], outline=C["raised"])
                if p:
                    rrect(b, tx, y, tx + (tr - tx) * p / 100, y + px(6), px(3), fill=C["live"], outline=C["live"])
                b.text(tx, y + px(14), f"Downloading… {p}%", "s", fill=C["dim"])
                y += px(40)
            if us.get("done"):
                y = self.wrap(b, tx, y, tr, "Installing, the app will restart") + px(8)
            if us.get("error"):
                y = self.wrap(b, tx, y, tr, us["error"], C["red"]) + px(8)
            if not u.get("url"):
                y = self.wrap(b, tx, y, tr, "No installer attached to this release. Use the release page") + px(8)
            w = b.button(tx, y + px(4), "Try again" if us.get("error") else "Install update", self.api.install_update,
                         "primary", icon="download", disabled=not u.get("url") or us.get("busy") or us.get("done"), under=U)
            if u.get("page"):
                b.button(tx + w + px(8), y + px(4), "Release page", lambda: self.api.open_url(u["page"]), "ghost", under=U)
            y += px(40) + px(24)
        else:
            cy = y + px(40)
            b.text(tx, cy - px(10), APP_NAME, "b", anchor="w")
            b.text(tx + F["b"].measure(APP_NAME) + px(8), cy - px(10), S["version"], "monos", fill=C["dim"],
                   anchor="w")
            b.text(tx, cy + px(10), "Updates are checked automatically and the installer's checksum is verified", "s",
                   fill=C["dim"], anchor="w")
            w = b.button(tr, cy - px(16), "Send feedback", self.api.feedback, "ghost", h=32, anchor="ne", under=U)
            b.button(tr - w - px(8), cy - px(16), "Check for updates", self.api.check_updates, h=32, anchor="ne", under=U)
            y += px(80)
        b.delete(item)
        p = b.panel(x1, top, x2, y)
        b.tag_lower(p)
        return y

    # ------------------------------------------------------------ chat (built only while it's switched on)
    NAME_COLORS = ("#ff7a7a", "#7ab8ff", "#7ee08f", "#f2b45c", "#c592ff", "#ff8fd1", "#5fd6d6", "#e6e36b")
    PREVIEW_LINES, SIDE_LINES = 80, 300

    def chat_status(self):
        on = self.linked()
        if not on:
            return "Connect Twitch or Kick in Settings to read your chat", C["amber"]
        out = []
        for p in on:
            who = f"{p['name']}: {p['login']}" if len(on) > 1 else p["login"]
            out.append(who if p["chat_state"] == "connected" else f"{who} (reconnecting…)" if p["chat_state"] == "offline"
                       else f"{who} (connecting…)")
        return "   ".join(out), C["amber"] if any(p["chat_state"] == "offline" for p in on) else C["dim"]

    def chat_text(self, master, bg, padx):
        txt = tk.Text(master, bg=bg, fg=C["text"], font=F["t"], wrap="word", relief="flat", bd=0,
                      highlightthickness=0, padx=padx, pady=px(8), spacing1=px(3), spacing3=px(3), cursor="arrow",
                      state="disabled", selectbackground=bg, inactiveselectbackground=bg, insertwidth=0, takefocus=0)
        txt.tag_configure("event", background=mix(bg, C["raised"], .7), font=F["sb"], spacing1=px(8), spacing3=px(4))
        txt.names = set()
        return txt

    def chat_preview(self):
        if not self.chat_box:
            self.chat_box = self.chat_text(self.pages["live"], C["panel"], px(20))
            self.chat_box.bind("<ButtonRelease-1>", lambda e: self.open_chat())
            self.fill_chat(self.chat_box, self.PREVIEW_LINES)
        return self.chat_box

    def draw_chat(self, b, W):
        """The Chat tab: the whole chat, full height."""
        H = max(b.winfo_height(), px(300))
        x1, x2 = px(40), W - px(40)
        b.text(x1, px(28), "Chat", "h1")
        sub, col = self.chat_status()
        b.text(x1, px(72), sub, "s", fill=col)
        b.button(x2, px(34), "Clear", self.clear_chat, "ghost", h=32, anchor="ne")
        b.create_line(x1, px(95), x2, px(95), fill=C["line"])
        if not self.chat_side:
            self.chat_side = self.chat_text(b, C["bg"], px(40))
            self.fill_chat(self.chat_side, self.SIDE_LINES)
        b.widget(self.chat_side, 0, px(96), W, H - px(96))
        return H

    def forget_widget(self, board, w):
        i = board.wins.pop(w, None)
        if i:
            board.delete(i)
        w.destroy()

    def chat_views(self):
        return [(t, n) for t, n in ((self.chat_box, self.PREVIEW_LINES), (self.chat_side, self.SIDE_LINES)) if t]

    def fill_chat(self, t, cap):
        for m in list(self.chat_msgs)[-cap:]:
            self.insert_chat(t, m, cap)
        t.see("end")

    def drop_chat(self):
        """Chat switched off (or restarted): the widgets and every emote and badge image go."""
        if self.page == "chat":
            self.go("live")
        self.chat_tab = False
        if self.chat_box:
            self.forget_widget(self.pages["live"], self.chat_box)
        if self.chat_side:
            self.forget_widget(self.pages["chat"], self.chat_side)
        self.chat_box = self.chat_side = None
        self.chat_msgs.clear()
        self.emote_imgs, self.animated = {}, []

    def clear_chat(self):
        self.chat_msgs.clear()
        for t, _ in self.chat_views():
            t.configure(state="normal")
            t.delete("1.0", "end")
            t.configure(state="disabled")

    MAX_ANIMATED = 40   # about 0.8 MB each; past this, emotes show still

    def emote(self, url):
        img = self.emote_imgs.get(url)
        if img is None and url not in self.emote_imgs:
            data, known = None, False
            for ln in self.app.links.values():
                chat = ln.chat
                if chat and chat.emotes and url in chat.emotes.data:
                    data, known = chat.emotes.data[url] or data, True
            try:
                if isinstance(data, dict):        # animated: frames decoded on the chat thread
                    fr = data["frames"]
                    img = tk.PhotoImage(data=fr[0][0])
                    if self.S["settings"].get("chat_anim", True) and len(self.animated) < self.MAX_ANIMATED:
                        frames = [img.copy()] + [tk.PhotoImage(data=f) for f, _ in fr[1:]]
                        delays = [d for _, d in fr]
                        self.animated.append([img, frames, delays, 0, time.perf_counter() + delays[0] / 1000])
                        if not self._anim_job:
                            self._anim_tick()
                elif data:
                    img = tk.PhotoImage(data=base64.b64encode(data).decode())
            except tk.TclError:
                img = None
            if img is not None or known:
                self.emote_imgs[url] = img   # still downloading: not remembered as "no image", so it shows next time
        return img

    def _anim_tick(self):
        self._anim_job = None
        if not self.animated or not (self.chat_box or self.chat_side):
            return
        showing = self.visible and ((self.page == "live" and self.chat_box) or (self.page == "chat" and self.chat_side))
        if showing:
            now = time.perf_counter()
            for a in self.animated:
                shown, frames, delays, i, due = a
                if now >= due:
                    i = (i + 1) % len(frames)
                    shown.tk.call(shown, "copy", frames[i], "-compositingrule", "set")
                    a[3], a[4] = i, now + delays[i] / 1000
        self._anim_job = self.root.after(30 if showing else 500, self._anim_tick)

    def name_tag(self, t, m):
        c = m.get("color") or ""
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", c):
            c = self.NAME_COLORS[zlib.crc32(m["login"].encode()) % len(self.NAME_COLORS)]
        r, g, b_ = int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
        if .299 * r + .587 * g + .114 * b_ < 110:      # too dark to read on the dark background
            c = mix(c, "#ffffff", .45)
        tag = "c" + c.lower()
        if tag not in t.names:
            t.names.add(tag)
            t.tag_configure(tag, foreground=c, font=F["b"])
        return tag

    def add_chat(self, m):
        self.chat_msgs.append(m)
        for t, cap in self.chat_views():
            self.insert_chat(t, m, cap)

    def insert_chat(self, t, m, cap):
        at_end = t.yview()[1] > 0.995
        t.configure(state="normal")
        start = t.index("end-1c")
        if m.get("event"):
            t.insert("end", "  " + m["event"] + "\n", ("event",))
        text = "".join(p[1] if p[0] == "t" else p[2] for p in m["parts"]).strip()
        if text:
            mark = self.icons(self.MARK[m["platform"]]) if len(self.linked()) > 1 else None
            if mark:
                t.image_create("end", image=mark, padx=px(3), align="center")
            for url in m.get("badges") or ():
                img = self.emote(url)
                if img:
                    t.image_create("end", image=img, padx=px(1), align="center")
            if m.get("badges"):
                t.insert("end", " ")
            t.insert("end", m["name"], (self.name_tag(t, m),))
            t.insert("end", "  ")
            for p in m["parts"]:
                img = self.emote(p[1]) if p[0] == "e" else None
                if img:
                    t.image_create("end", image=img, padx=px(1), align="center")
                else:
                    t.insert("end", p[1] if p[0] == "t" else p[2])
            t.insert("end", "\n")
        for tag in self.chat_tags(m):
            t.tag_add(tag, start, "end-1c")
        lines = int(t.index("end-1c").split(".")[0])
        if lines > cap + 40:                    # keep the newest lines only: chat never grows without limit
            t.delete("1.0", f"{lines - cap}.0")
        t.configure(state="disabled")
        if at_end:
            t.see("end")

    @staticmethod
    def chat_tags(m):
        return ("m" + (m.get("id") or ""), f"u{m['platform']}:{(m.get('login') or '').lower()}", "p" + m["platform"])

    def chat_remove(self, tag):
        """A moderator deleted a message, cleared a user or cleared one platform's whole chat."""
        keep = [m for m in self.chat_msgs if tag not in self.chat_tags(m)]
        self.chat_msgs.clear()
        self.chat_msgs.extend(keep)
        for t, _ in self.chat_views():
            r = t.tag_ranges(tag)
            t.configure(state="normal")
            for i in range(len(r) - 2, -1, -2):
                t.delete(r[i], r[i + 1])
            t.configure(state="disabled")

    # ------------------------------------------------------------ toasts
    def toast(self, d):
        tc = self.toastc
        tc.begin()
        kind = d.get("kind") or "info"
        col = {"ok": C["live"], "game": C["live"], "warn": C["amber"], "error": C["red"]}.get(kind, C["muted"])
        text = d["text"]
        tw = F["t"].measure(text)
        aw = (F["sb"].measure(d["action"]) + px(24) + px(8)) if d.get("action") else 0
        w, h = px(16) + px(16) + tw + aw + px(20), px(44)
        tc.configure(width=w, height=h)
        rrect(tc, 0, 0, w - 1, h - 1, px(12), fill=C["raised"], outline=C["line2"])
        tc.dot(px(20), h / 2, col, r=3)
        tc.text(px(32), h / 2, text, "t", anchor="w")
        if d.get("action"):
            tid = d["id"]
            tc.button(w - px(8), px(6), d["action"], lambda: (self.api.toast_action(tid), self._hide_toast()), "ghost",
                      h=32, anchor="ne", under=C["raised"])
        tc.end(0)
        W, H = self.root.winfo_width(), self.root.winfo_height()
        x = (W - w) / 2
        tc.place(x=x, y=H, width=w, height=h)
        tk.Misc.tkraise(tc)
        self.anim.run("toast", 240, lambda e: tc.place_configure(y=H - (h + px(24)) * e))
        if self.toast_job:
            self.root.after_cancel(self.toast_job)
        self.toast_job = self.root.after(d.get("ms") or 3800, self._hide_toast)

    def _hide_toast(self):
        self.toast_job = None
        tc = self.toastc
        if not tc.winfo_ismapped():
            return
        y0, H = tc.winfo_y(), self.root.winfo_height()
        self.anim.run("toast", 200, lambda e: tc.place_configure(y=y0 + (H - y0) * e), done=tc.place_forget)


def enable_dpi_awareness():
    if IS_WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def main():
    global S, ART_SIZES
    sock = single_instance()
    if sock is None:
        return  # already running - we asked it to show itself
    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    S = max(1.0, root.winfo_fpixels("1i") / 96)
    ART_SIZES = (px(40), px(168), px(224))
    setup_fonts(root)
    root.title(APP_NAME)
    ico = resource_path(ICON_FILE)
    if ico:
        try:
            root.iconbitmap(ico)
        except tk.TclError:
            pass
    root.geometry(f"{px(1160)}x{px(760)}")
    root.minsize(px(960), px(640))
    app = App(sock or None)
    view = View(app, root)
    app.ui.view = view
    ICONS.clear()   # the View kept the one scale it uses
    stop = threading.Event()
    threading.Thread(target=app.root.run_forever, args=(stop,), daemon=True).start()
    app.refresh()
    if not (STARTUP_MODE and app.tray_ok):
        root.deiconify()
        root.update_idletasks()
        dark_title_bar(view.hwnd())
    else:
        view._set_visible(False)
    try:
        root.mainloop()
    finally:
        stop.set()
        app.closing = True
        app.monitor.stop()
        if app.tray_ok:
            app.tray.stop()


if __name__ == "__main__":
    main()
