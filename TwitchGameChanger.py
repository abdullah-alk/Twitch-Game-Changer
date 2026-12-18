"""
Twitch Game Changer 2.0
Automatically switches your Twitch category to the game you're playing.

v2 is pure Python standard library (no requests / psutil / pystray / Pillow /
cryptography), so the app is smaller, starts faster and uses less RAM and CPU
while it sits in the tray all day.
"""
import base64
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
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib
from pathlib import Path

import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog

try:
    from icons import ICONS
except Exception:  # icons are optional, the UI still works without them
    ICONS = {}

IS_WIN = sys.platform == "win32"
if IS_WIN:
    import winreg
    from ctypes import wintypes

# ----------------------------------------------------------------------------
# App constants
# ----------------------------------------------------------------------------
APP_NAME = "Twitch Game Changer"
APP_VERSION = "2.0.0"
GITHUB_REPO = "abdullah-alk/Twitch-Game-Changer"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"
INSTALLER_ASSET = "TwitchGameChangerInstaller.exe"  # the only file the updater will ever run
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


TOKEN_HOSTS = {"id.twitch.tv", "api.twitch.tv"}


def http(method, url, params=None, data=None, json_body=None, headers=None, timeout=10):
    """Tiny urllib wrapper. Returns (status, parsed_json_or_None). status 0 = network error."""
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        return 0, None  # never talk plain http
    if headers and "Authorization" in headers and parts.hostname not in TOKEN_HOSTS:
        return 0, None  # a Twitch token is only ever sent to Twitch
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
}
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


def _words(name):
    s = re.sub(r"['\u2019`]", "", clean_name(name).lower())
    return re.sub(r"[^a-z0-9]+", " ", s).split()


def category_matches(query, candidate):
    """True if Twitch category `candidate` is clearly the game `query`: the same name, or the
    same name plus/minus an edition suffix. "Portal 2" is not "Portal"; "Hades" is not "Hades II"."""
    a, b = _words(query), _words(candidate)
    if not a or not b:
        return False
    if name_key(query) == name_key(candidate):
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
TITLE_MAX, TAGS_MAX, TAG_MAX = 140, 10, 25  # Twitch's limits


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
        return None, f"Twitch allows up to {TAGS_MAX} tags (you have {len(tags)})."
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
        if not name or name_key(name) in excluded:
            continue
        if d and not is_specific_dir(d):
            d = None
        if not d and not exe:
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
    CLIENT_ID = "bx6wngghort5hzinkao14iokr4gj43"
    SCOPES = "channel:manage:broadcast"
    TOKEN_URL = "https://id.twitch.tv/oauth2/token"

    def __init__(self):
        c = read_json(TWITCH_FILE, {}) or {}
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

    def save(self):
        write_json(TWITCH_FILE, {"version": 2, "enabled": self.connected, "channel_name": self.login,
                                 "user_id": self.user_id, "access_token": protect(self.access),
                                 "refresh_token": protect(self.refresh_token)})

    def disconnect(self):
        """Forget the tokens now; revoke the old one with Twitch in the background."""
        with self.lock:
            tok = self.access
            self.access = self.refresh_token = None
            self.user_id, self.login = None, ""
            self.save()
        if tok:
            threading.Thread(target=http, args=("POST", "https://id.twitch.tv/oauth2/revoke"),
                             kwargs={"data": {"client_id": self.CLIENT_ID, "token": tok}, "timeout": 6},
                             daemon=True).start()

    # -- device code sign-in (Twitch's recommended flow for desktop apps: no password and
    #    no client secret ever pass through this app, you approve on twitch.tv itself)
    def start_device_flow(self):
        """Returns (data, error). data['verification_uri'] already contains the code."""
        st, d = http("POST", "https://id.twitch.tv/oauth2/device",
                     data={"client_id": self.CLIENT_ID, "scopes": self.SCOPES})
        if st == 200 and d and d.get("device_code") and d.get("user_code"):
            uri = d.get("verification_uri") or ""
            if urllib.parse.urlsplit(uri).hostname not in ("www.twitch.tv", "twitch.tv"):
                d["verification_uri"] = "https://www.twitch.tv/activate"
            d["expires_at"] = time.time() + int(d.get("expires_in", 1800))
            return d, None
        return None, ("offline" if st == 0 else "twitch")

    def poll_device_flow(self, d, cancel):
        """Wait for you to approve on twitch.tv. Returns (ok, reason)."""
        interval = max(1, int(d.get("interval", 5)))
        deadline = d.get("expires_at") or time.time() + 1800
        while time.time() < deadline:
            if cancel.wait(interval):
                return False, "cancelled"
            st, t = http("POST", self.TOKEN_URL, data={
                "client_id": self.CLIENT_ID, "scopes": self.SCOPES, "device_code": d["device_code"],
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
                return False, "twitch"
        return False, "expired"

    def _accept_tokens(self, t):
        """Keep the new tokens only after Twitch confirms they belong to this app
        and carry exactly the permission we asked for."""
        st, info = http("GET", "https://id.twitch.tv/oauth2/validate",
                        headers={"Authorization": "OAuth " + t["access_token"]}, timeout=8)
        if st != 200 or not info:
            return False, ("offline" if st == 0 else "twitch")
        if info.get("client_id") != self.CLIENT_ID or self.SCOPES not in (info.get("scopes") or []):
            return False, "wrong_token"
        with self.lock:
            now = time.time()
            self.access = t["access_token"]
            self.refresh_token = t.get("refresh_token")
            self.user_id = info.get("user_id")
            self.login = info.get("login") or ""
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
        st, d = http("POST", self.TOKEN_URL, data={"client_id": self.CLIENT_ID, "grant_type": "refresh_token",
                                                    "refresh_token": self.refresh_token})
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

    @staticmethod
    def _load_categories():
        """Cache: name_key -> {id, name, art, at, fallback}. 2.0.0 stored [id, name, art?] lists;
        those are kept but re-checked against the matching rules the next time they're used."""
        raw = read_json(CATEGORY_CACHE_FILE, {}) or {}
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
        write_json(CATEGORY_CACHE_FILE, self.categories)

    @staticmethod
    def _query(game):
        return CATEGORY_ALIASES.get(clean_name(game).lower(), clean_name(game))

    def _cached(self, game):
        """The cached entry for `game` if it's still good, else None (and drops it)."""
        with self.lock:
            key = name_key(game)
            e = self.categories.get(key)
            if not e:
                return None
            if e.get("fallback"):
                good = not e.get("legacy") and time.time() - float(e.get("at") or 0) < FALLBACK_TTL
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
            for q in (n, strip_edition(n)):
                if name_key(q) not in {name_key(x) for x in names}:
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
                                               "fallback": fallback}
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

    def apply(self, game, profile=None):
        """Set the channel category for `game` (None = Just Chatting), plus the profile's title and
        tags if it has them (empty ones are never sent). Returns (ok, category name or error)."""
        with self.lock:
            if not self.connected:
                return False, "Twitch isn't connected"
            if not self.validate() or not self.user_id:
                return False, ("Please reconnect Twitch" if not self.connected else "Can't reach Twitch")
            cat = JUST_CHATTING if game is None else self.find_category(game)
            if not cat:
                return False, "Can't reach Twitch"
            body = {"game_id": cat[0]}
            if profile and (profile.get("title") or "").strip():
                body["title"] = profile["title"].strip()
            if profile and profile.get("tags"):
                body["tags"] = list(profile["tags"])
            st, _ = self._api("PATCH", f"https://api.twitch.tv/helix/channels?broadcaster_id={self.user_id}",
                              json_body=body)
            if st == 204:
                self.app_set_id = str(cat[0])
                return True, cat[1]
            return False, f"Twitch said no (error {st})" if st else "Can't reach Twitch"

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

    def current_category(self):
        c = self.get_channel()
        return (c or {}).get("game_name") or None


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

    def request(self, game, force=True, profile=None):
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
            self.pending = {"game": game, "force": force, "profile": profile}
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
            self.post("category", (False, "Twitch isn't connected", game))
            return "done"
        if self.settings().get("live_only"):
            live = t.is_live()
            if live is not True:
                self.post("live_wait", "offline" if live is False else "unknown")
                return "wait_live"  # change nothing until we know you're live
        self.post("live_wait", None)
        self.post("category_busy", game)
        if not req["force"]:
            chan = t.get_channel()  # what's set now, to protect a category you picked yourself
            if chan is None:
                if not t.connected:
                    self.post("category", (False, "Please reconnect Twitch", game))
                    return "done"
                self.post("category", (False, "Can't read your Twitch category - retrying", game))
                return "retry"  # never change what we can't see
            if not t.app_set_id or chan["game_id"] != t.app_set_id:
                self.post("category_kept", (chan["game_name"], game))
                return "done"
        ok, info = t.apply(game, req.get("profile"))
        if ok:
            with self.cv:
                self.unapplied.pop(game, None)
                if self.held is req:
                    self.held = None  # applied: a newer request mustn't count it as unapplied
        self.post("category", (ok, info, game))
        return "done" if ok else "retry"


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


def steam_cdn_covers(appid):
    return [("url", f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{appid}/library_600x900_2x.jpg"),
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
    VERSION = 2   # bump when art gets better: older cached images and misses are made again

    def __init__(self, twitch, post, icon_px, cover_w, cover_h):
        ART_DIR.mkdir(parents=True, exist_ok=True)
        self.twitch, self.post = twitch, post
        self.icon_px, self.cover_w, self.cover_h = icon_px, cover_w, cover_h
        self.index = read_json(ART_DIR / "index.json", {}) or {}
        self.lock = threading.Lock()
        self.q = queue.PriorityQueue()
        self.seq = 0
        self.pending = set()
        self.images = {}       # (kind, key) -> PhotoImage (UI thread only)
        self.seen_exe = {}     # key -> exe the game was seen running from
        self._thread = None

    def path(self, kind, key):
        size = f"{self.icon_px}" if kind == "icon" else f"{self.cover_w}x{self.cover_h}"
        return ART_DIR / f"{kind}_{key}_{size}_v{self.VERSION}.png"

    MAX_COVERS = 90  # decoded covers kept in memory (a screen shows ~30); others reload from disk

    def get(self, kind, game):
        """UI thread: return a PhotoImage, or None (and queue the work)."""
        key = name_key(game.name)
        ik = (kind, key)
        if ik in self.images:
            img = self.images.pop(ik)
            self.images[ik] = img  # most recently used last
            return img
        p = self.path(kind, key)
        if p.exists():
            try:
                img = tk.PhotoImage(file=str(p))
                self.images[ik] = img
                if kind == "cover":
                    self._trim_covers(img)
                return img
            except tk.TclError:
                pass
        with self.lock:
            entry = self.index.get(f"{kind}:{key}")
        if entry:
            fresh = time.time() - entry.get("t", 0) < self.RETRY_AFTER and entry.get("v") == self.VERSION
            twitch_new = kind == "cover" and self.twitch.connected and not entry.get("tw")
            if fresh and not twitch_new:
                self.images[ik] = None
                return None
        self.request(kind, game)
        return None

    def _trim_covers(self, keep):
        """Forget the least recently used covers beyond MAX_COVERS - never one still on screen."""
        covers = [k for k, v in self.images.items() if k[0] == "cover" and v is not None]
        extra = len(covers) - self.MAX_COVERS
        for k in covers:
            if extra <= 0:
                break
            img = self.images[k]
            try:
                in_use = img is keep or bool(int(img.tk.call("image", "inuse", img.name)))
            except (tk.TclError, ValueError):
                in_use = True
            if not in_use:
                del self.images[k]
                extra -= 1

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
                self.index[f"{kind}:{key}"] = {"ok": ok, "t": time.time(), "tw": self.twitch.connected, "v": self.VERSION}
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
    if parse_version(latest) <= parse_version(APP_VERSION):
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
        raise UpdateError("No installer attached to this release - use the release page.")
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
                              "It was deleted and not run - get the update from the release page.")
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
        ico = resource_path("icon.ico")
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


def enable_dpi_awareness():
    if not IS_WIN:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def dark_title_bar(win, color="#0c0c0e"):
    if not IS_WIN:
        return
    try:
        win.update_idletasks()
        u32 = ctypes.windll.user32
        u32.GetParent.restype = ctypes.c_void_p
        u32.GetParent.argtypes = [ctypes.c_void_p]
        hwnd = u32.GetParent(win.winfo_id())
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


# ============================================================================
# UI
# ============================================================================
C = {
    "bg": "#0c0c0e",
    "side_top": "#1b1b1f",
    "side_bot": "#0e0e10",
    "card": "#141417",
    "card_top": "#1f1f24",
    "card_bot": "#131316",
    "hover": "#1c1c20",
    "input": "#17171a",
    "line": "#26262b",
    "line_hi": "#3a3a41",
    "chip": "#222226",
    "text": "#f4f4f5",
    "muted": "#a1a1aa",
    "dim": "#71717a",
    "faint": "#52525b",
    "accent": "#a970ff",
    "accent_hi": "#bf94ff",
    "accent_bg": "#2a1f3d",
    "green": "#34d399",
    "green_bg": "#11291f",
    "red": "#f87171",
    "amber": "#fbbf24",
}

S = 1.0  # UI scale (set from screen DPI)


def px(v):
    return int(round(v * S))


def _rgb(c):
    return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)


def mix(a, b, t):
    ra, ga, ba = _rgb(a)
    rb, gb, bb = _rgb(b)
    t = max(0.0, min(1.0, t))
    return "#%02x%02x%02x" % (int(ra + (rb - ra) * t), int(ga + (gb - ga) * t), int(ba + (bb - ba) * t))


def ease_out(t):
    return 1 - (1 - t) ** 3


def ease_in_out(t):
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_out_expo(t):
    """Fast start, long soft landing - the curve most modern apps use for things entering."""
    return 1.0 if t >= 1 else 1 - 2 ** (-10 * t)


def ease_out_back(t, s=1.25):
    """A small spring-like overshoot, then settle (iOS / Linear style)."""
    t -= 1
    return 1 + (s + 1) * t ** 3 + s * t ** 2


def round_rect(cv, x1, y1, x2, y2, r, **kw):
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r, x2, y2 - r,
           x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
           x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


def gradient_round(cv, x1, y1, x2, y2, r, c1, c2, tags=(), step=1):
    """Rounded rectangle filled with a vertical gradient (drawn as thin lines)."""
    h = int(y2 - y1)
    q = max(0.5, min(r, (x2 - x1) / 2, h / 2) / 2)  # round_rect's corner curve spans r/2 (see mask_corners)
    for i in range(0, h, step):
        dy = min(i, h - 1 - i) + 0.5
        inset = q * (1 - math.sqrt(dy / q)) ** 2 if dy < q else 0
        cv.create_line(x1 + inset, y1 + i + step / 2, x2 - inset, y1 + i + step / 2, width=step,
                       fill=mix(c1, c2, i / max(1, h - 1)), tags=tags)


def draw_pencil(cv, cx, cy, tags=(), color="#d4d4d8"):
    """Small "edit" pencil drawn with canvas shapes (the icon set has none)."""
    cv.create_line(cx - px(3), cy + px(3), cx + px(5), cy - px(5), fill=color, width=max(2, px(3)), tags=tags)
    cv.create_polygon(cx - px(6.5), cy + px(6.5), cx - px(5.5), cy + px(2.5), cx - px(2.5), cy + px(5.5),
                      fill=color, outline="", tags=tags)


def draw_play(cv, cx, cy, size, tags=(), color="#d4d4d8"):
    """A rounded "play" triangle, optically centred (nudged right like every media app does)."""
    s = size
    cv.create_polygon(cx - s * 0.38, cy - s * 0.5, cx + s * 0.62, cy, cx - s * 0.38, cy + s * 0.5,
                      fill=color, outline=color, width=max(1, px(1.5)), joinstyle="round", tags=tags)


def mask_corners(cv, x1, y1, x2, y2, r, bg, tags=()):
    """Round an image's corners by painting the background colour over them."""
    # round_rect's corners are Tk splines, not circles: a quadratic curve spanning r/2 on each side
    # (measured). Follow that exact curve so the mask meets the border with no sliver.
    h = r / 2
    for cx, cy, sx, sy in ((x1, y1, 1, 1), (x2, y1, -1, 1), (x1, y2, 1, -1), (x2, y2, -1, -1)):
        pts = [cx, cy]
        for k in range(9):
            t = k / 8
            pts += [cx + sx * h * (1 - t) ** 2, cy + sy * h * t * t]
        cv.create_polygon(pts, fill=bg, outline="", tags=tags)


class Anim:
    """Tiny tween helper based on Tk's after()."""

    def __init__(self, widget):
        self.w = widget
        self.jobs = {}

    def run(self, key, ms, fn, done=None, ease=ease_out):
        self.cancel(key)
        start = time.perf_counter()

        def step():
            t = min(1.0, (time.perf_counter() - start) * 1000 / ms)
            try:
                fn(ease(t))
            except tk.TclError:
                self.jobs.pop(key, None)
                return
            if t < 1:
                self.jobs[key] = self.w.after(16, step)
            else:
                self.jobs.pop(key, None)
                if done:
                    done()
        step()

    def cancel(self, key):
        job = self.jobs.pop(key, None)
        if job:
            try:
                self.w.after_cancel(job)
            except Exception:
                pass


class Icons:
    def __init__(self):
        self.key = min(("1.0", "1.5", "2.0"), key=lambda k: abs(float(k) - S))
        self.cache = {}
        # only one scale is ever used on this screen: let the others go
        self.src = {name: scales.get(self.key) for name, scales in ICONS.items()}
        ICONS.clear()

    def __call__(self, name):
        if name not in self.cache:
            try:
                self.cache[name] = tk.PhotoImage(data=self.src.pop(name), format="png")
            except Exception:
                self.cache[name] = None
        return self.cache[name]


ICON = None
F = {}


def setup_fonts(root):
    fams = set(tkfont.families(root))
    ui = next((f for f in ("Segoe UI", "Inter", "Helvetica Neue", "DejaVu Sans") if f in fams), "TkDefaultFont")
    semi = "Segoe UI Semibold" if "Segoe UI Semibold" in fams else ui
    w = "normal" if semi != ui else "bold"
    spec = {"title": (semi, 21, w), "h2": (semi, 13, w), "h3": (semi, 11, w), "body": (ui, 10, "normal"),
            "bodyb": (semi, 10, w), "small": (ui, 9, "normal"), "smallb": (semi, 9, w), "tiny": (semi, 8, w),
            "big": (semi, 17, w), "code": (semi, 30, w), "mono": (semi, 15, w)}
    for k, (fam, size, weight) in spec.items():
        F[k] = tkfont.Font(root=root, family=fam, size=size, weight=weight)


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


def ago(ts):
    if not ts:
        return ""
    s = int(time.time() - ts)
    if s < 45:
        return "just now"
    if s < 3600:
        m = max(1, s // 60)
        return f"{m} min ago"
    h = s // 3600
    return f"{h} hour{'s' if h > 1 else ''} ago"


PLATFORM_ICON = {"Steam": "p_steam", "Epic Games": "p_epic", "GOG": "p_gog", "Battle.net": "p_battlenet",
                 "Riot Games": "p_riot", "EA": "p_ea", "EA/Origin": "p_ea", "Ubisoft": "p_ubisoft",
                 "Xbox": "p_xbox"}


# ---------------------------------------------------------------- widgets
class Button(tk.Canvas):
    STYLES = {
        # fill, hover, text, border
        "primary": ("#ececee", "#ffffff", "#0c0c0e", None),
        "secondary": ("#1a1a1e", "#242429", C["text"], C["line"]),
        "accent": ("#8f4dff", "#a06bff", "#ffffff", None),
        "ghost": (None, "#1c1c20", C["muted"], None),
        "danger": ("#1a1a1e", "#2b1717", C["red"], C["line"]),
    }

    def __init__(self, parent, text, command=None, style="secondary", icon=None, height=36, bg=None, font=None):
        self.bg = bg or parent["bg"]
        super().__init__(parent, height=px(height), bg=self.bg, highlightthickness=0, cursor="hand2", bd=0)
        self.text, self.command, self.style, self.icon_name = text, command, style, icon
        self.font = font or F["bodyb"]
        self.h = px(height)
        self.enabled = True
        self.loading = False
        self._spin = 0
        self._t = 0.0
        self.anim = Anim(self)
        self._layout()
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<ButtonPress-1>", lambda e: self._press(True))
        self.bind("<ButtonRelease-1>", self._release)

    def _layout(self):
        icon = ICON(self.icon_name) if self.icon_name else None
        tw = self.font.measure(self.text) if self.text else 0
        iw = (icon.width() if icon else 0) + (px(8) if icon and self.text else 0)
        pad = px(16) if self.text else px(10)
        self.w = pad * 2 + tw + iw
        self.configure(width=self.w)
        self._draw()

    def _draw(self, scale=1.0):
        self.delete("all")
        fill, hover, fg, border = self.STYLES[self.style]
        base = fill or self.bg
        col = mix(base, hover, self._t)
        if not self.enabled:
            col, fg = mix(base, self.bg, 0.4), C["faint"] if self.style != "primary" else "#5a5a60"
        inset = (1 - scale) * self.h / 2
        round_rect(self, 1 + inset, 1 + inset, self.w - 1 - inset, self.h - 1 - inset, px(9),
                   fill=col, outline=border or col)
        icon = ICON(self.icon_name) if self.icon_name else None
        tw = self.font.measure(self.text) if self.text else 0
        iw = (icon.width() if icon else 0)
        gap = px(8) if icon and self.text else 0
        x = (self.w - (tw + iw + gap)) / 2
        cy = self.h / 2
        if self.loading:
            r = px(7)
            cx = x + iw / 2 if icon else x - px(4)
            self.create_arc(cx - r, cy - r, cx + r, cy + r, start=self._spin, extent=270, style="arc",
                            outline=fg, width=max(1, px(2)))
        elif icon:
            self.create_image(x + iw / 2, cy, image=icon)
        if self.text:
            self.create_text(x + iw + gap, cy, text=self.text, anchor="w", fill=fg, font=self.font)

    def _hover(self, on):
        if not self.enabled:
            return
        start = self._t
        end = 1.0 if on else 0.0

        def step(t):
            self._t = start + (end - start) * t
            self._draw()
        self.anim.run("hover", 140, step)

    def _press(self, down):
        if self.enabled:
            self._draw(0.96 if down else 1.0)

    def _release(self, e):
        self._draw()
        if self.enabled and not self.loading and self.command and 0 <= e.x <= self.w and 0 <= e.y <= self.h:
            self.command()

    def set_text(self, text):
        self.text = text
        self._layout()

    def set_enabled(self, on):
        self.enabled = on
        self.configure(cursor="hand2" if on else "arrow")
        self._draw()

    def set_loading(self, on):
        self.loading = on
        if on:
            self._spinner()
        else:
            self._draw()

    def _spinner(self):
        if not self.loading:
            return
        self._spin = (self._spin - 12) % 360
        try:
            self._draw()
            self.after(30, self._spinner)
        except tk.TclError:
            pass


class Toggle(tk.Canvas):
    def __init__(self, parent, value=False, command=None, bg=None):
        self.bg = bg or parent["bg"]
        super().__init__(parent, width=px(40), height=px(22), bg=self.bg, highlightthickness=0, cursor="hand2")
        self.value, self.command = value, command
        self.pos = 1.0 if value else 0.0
        self.anim = Anim(self)
        self._draw()
        self.bind("<Button-1>", lambda e: self.toggle())

    def _draw(self):
        self.delete("all")
        w, h = px(40), px(22)
        track = mix("#3a3a41", "#22c55e", self.pos)
        round_rect(self, 1, 1, w - 1, h - 1, h / 2, fill=track, outline=track)
        r = h / 2 - px(3)
        cx = px(3) + r + (w - 2 * px(3) - 2 * r) * self.pos
        self.create_oval(cx - r, h / 2 - r, cx + r, h / 2 + r, fill="#ffffff", outline="")

    def set(self, value, animate=True):
        self.value = value
        start, end = self.pos, (1.0 if value else 0.0)

        def step(t):
            self.pos = start + (end - start) * t
            self._draw()
        if animate:
            self.anim.run("knob", 220, step, ease=ease_out_expo)
        else:
            step(1)

    def toggle(self):
        self.set(not self.value)
        if self.command:
            self.command(self.value)


class SearchBox(tk.Canvas):
    def __init__(self, parent, placeholder, on_change, width=260):
        super().__init__(parent, width=px(width), height=px(38), bg=parent["bg"], highlightthickness=0)
        self.w, self.h = px(width), px(38)
        self.placeholder, self.on_change = placeholder, on_change
        self.var = tk.StringVar(value=placeholder)
        self.empty = True
        self.entry = tk.Entry(self, textvariable=self.var, bd=0, relief="flat", bg=C["input"], fg=C["dim"],
                              insertbackground=C["text"], font=F["body"], highlightthickness=0)
        self.focus_t = 0.0
        self.anim = Anim(self)
        self._draw()
        self.create_window(px(38), self.h / 2, window=self.entry, anchor="w", width=self.w - px(48))
        self.var.trace_add("write", lambda *a: None if self.empty else self.on_change(self.var.get()))
        self.entry.bind("<FocusIn>", lambda e: self._focus(True))
        self.entry.bind("<FocusOut>", lambda e: self._focus(False))
        self.entry.bind("<Escape>", lambda e: (self.var.set(""), self.winfo_toplevel().focus_set()))
        self.bind("<Button-1>", lambda e: self.entry.focus_set())

    def value(self):
        return "" if self.empty else self.var.get()

    def _draw(self):
        self.delete("all")
        border = mix(C["line"], "#5b5b64", self.focus_t)
        round_rect(self, 1, 1, self.w - 1, self.h - 1, px(10), fill=C["input"], outline=border)
        icon = ICON("search")
        if icon:
            self.create_image(px(20), self.h / 2, image=icon)

    def _focus(self, on):
        if on and self.empty:
            self.empty = False
            self.var.set("")
            self.entry.configure(fg=C["text"])
        elif not on and not self.var.get():
            self.empty = True
            self.entry.configure(fg=C["dim"])
            self.var.set(self.placeholder)
        start, end = self.focus_t, (1.0 if on else 0.0)

        def step(t):
            self.focus_t = start + (end - start) * t
            self._draw()
        self.anim.run("focus", 160, step)


class ListView(tk.Canvas):
    """Canvas-drawn list/grid: only visible rows are drawn, with hover, smooth scrolling and a
    staggered entrance animation. In grid mode each "row" holds several cards (see `layout`)."""

    def __init__(self, parent, row_h, render, on_click, empty=None):
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0)
        self.row_h = px(row_h)
        self.render, self.on_click, self.empty = render, on_click, empty
        self.layout = None      # optional fn(items, width) -> rows
        self.col_w = None       # grid: width of one card cell (for hover per card)
        self.items, self.rows = [], []
        self.drawn = set()
        self.hover = None
        self.hover_col = None
        self.hl, self.hl_to = {}, {}   # hover level 0..1 per (row, col), eased towards hl_to
        self._hl_job = None
        self._hl_t = 0.0
        self.anim = Anim(self)
        self._target = 0
        self._scrolling = False
        self._resize_job = None
        self._last_w = 0
        self.bind("<Configure>", self._on_resize)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda e: self._set_hover(None, None))
        self.bind("<Button-1>", self._on_button)
        self.bind("<Enter>", lambda e: self._bind_wheel(True))
        self.bind("<Leave>", lambda e: self._bind_wheel(False), add="+")

    def _bind_wheel(self, on):
        if on:
            self.bind_all("<MouseWheel>", self._on_wheel)
            self.bind_all("<Button-4>", lambda e: self._wheel(120))
            self.bind_all("<Button-5>", lambda e: self._wheel(-120))
        else:
            self.unbind_all("<MouseWheel>")
            self.unbind_all("<Button-4>")
            self.unbind_all("<Button-5>")

    def level(self, i, col=None):
        """How hovered row `i` (card `col` in a grid) is right now, 0..1 - for smooth hover effects."""
        return self.hl.get((i, col), 0.0)

    def _hover_to(self, key, target):
        if self.hl.get(key, 0.0) != target or key in self.hl_to:
            self.hl_to[key] = target
            if not self._hl_job:
                self._hl_t = time.perf_counter()
                self._hl_job = self.after(16, self._hover_step)

    def _hover_step(self):
        """Ease every changing hover level towards its target (~120 ms, frame-rate independent)."""
        now = time.perf_counter()
        a = 1 - math.exp(-(now - self._hl_t) / 0.045)
        self._hl_t = now
        rows = set()
        for key, to in list(self.hl_to.items()):
            cur = self.hl.get(key, 0.0)
            cur = to if abs(to - cur) < 0.02 else cur + (to - cur) * a
            if cur == to:
                del self.hl_to[key]
            if cur == 0.0:
                self.hl.pop(key, None)
            else:
                self.hl[key] = cur
            rows.add(key[0])
        for i in rows:
            self.redraw_row(i)
        self.tag_raise("sb")
        self._hl_job = self.after(16, self._hover_step) if self.hl_to else None

    def set_rows(self, items, animate=True):
        self.items = items
        self.hl.clear()
        self.hl_to.clear()
        self.hover = self.hover_col = None
        self._target = 0
        self.yview_moveto(0)
        self.redraw(animate=animate)

    def content_h(self):
        return len(self.rows) * self.row_h

    def redraw(self, animate=False):
        self.delete("all")
        self.drawn.clear()
        w = self.winfo_width()
        if w < 10:
            return
        self._last_w = w
        self.rows = self.layout(self.items, w - px(12)) if self.layout else self.items
        if not self.rows:
            self.configure(scrollregion=(0, 0, w, self.winfo_height()))
            if self.empty:
                self.empty(self, w, self.winfo_height())
            return
        total = max(self.content_h(), self.winfo_height())
        self.configure(scrollregion=(0, 0, w, total))
        self._target = min(self._target, max(0, self.content_h() - self.winfo_height()))
        self._fill()
        self._scrollbar()
        if animate:
            self._entrance()

    def _range(self):
        top, h = self.canvasy(0), self.winfo_height()
        return max(0, int(top // self.row_h) - 1), min(len(self.rows), int((top + h) // self.row_h) + 2)

    def _fill(self):
        if not self.rows:
            return
        first, last = self._range()
        rw = self._last_w - px(12)
        for i in range(first, last):
            if i not in self.drawn:
                self.render(self, i, self.rows[i], i * self.row_h, rw, i == self.hover)
                self.drawn.add(i)
        for i in [i for i in self.drawn if i < first - 4 or i > last + 4]:
            self.delete(f"r{i}")
            self.drawn.discard(i)
        self.tag_raise("sb")

    def redraw_row(self, i):
        if i in self.drawn and 0 <= i < len(self.rows):
            self.delete(f"r{i}")
            self.render(self, i, self.rows[i], i * self.row_h, self._last_w - px(12), i == self.hover)

    def _entrance(self):
        first, last = self._range()
        visible = list(range(first, last))
        off = px(14)
        state = {i: off for i in visible}
        for i in visible:
            self.move(f"r{i}", 0, off)

        def step(t):
            el = t * (260 + 22 * len(visible))
            for k, i in enumerate(visible):
                lt = max(0.0, min(1.0, (el - k * 22) / 260))
                want = off * (1 - ease_out_expo(lt))
                d = want - state[i]
                if d:
                    self.move(f"r{i}", 0, d)
                    state[i] = want
        self.anim.run("enter", 260 + 22 * len(visible), step, ease=lambda t: t)

    def _scrollbar(self):
        self.delete("sb")
        h = self.winfo_height()
        total = self.content_h()
        if total <= h:
            return
        y0 = self.canvasy(0)
        th = max(px(30), h * h / total)
        ty = y0 + (h - th) * (y0 / max(1, total - h))
        x = self._last_w - px(5)
        round_rect(self, x - px(2), ty + px(2), x + px(2), ty + th - px(2), px(2), fill="#3a3a41", outline="", tags="sb")

    def _on_resize(self, e):
        if abs(e.width - self._last_w) < 2 and self.rows:
            self._fill()
            self._scrollbar()
            return
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(40, lambda: self.redraw())

    def _index(self, y):
        i = int(self.canvasy(y) // self.row_h)
        return i if 0 <= i < len(self.rows) else None

    def _col(self, x):
        return int(x // self.col_w) if self.col_w else None

    def _on_motion(self, e):
        self._set_hover(self._index(e.y), self._col(e.x))

    def _set_hover(self, i, col):
        if i == self.hover and col == self.hover_col:
            return
        old = self.hover
        if old is not None:
            self._hover_to((old, self.hover_col), 0.0)
        if i is not None:
            self._hover_to((i, col), 1.0)
        self.hover, self.hover_col = i, col
        if old is not None and old != i:
            self.redraw_row(old)
        if i is not None:
            self.redraw_row(i)
        self._scrollbar()

    def _on_button(self, e):
        i = self._index(e.y)
        if i is not None:
            self.on_click(i, self.rows[i], e.x, self.canvasy(e.y) - i * self.row_h)

    def _on_wheel(self, e):
        self._wheel(e.delta)

    def _wheel(self, delta):
        h = self.winfo_height()
        total = self.content_h()
        if total <= h:
            return
        step = px(110) * (delta / 120)
        self._target = max(0, min(total - h, self._target - step))
        if not self._scrolling:
            self._scrolling = True
            self._smooth()

    def _smooth(self):
        total = max(self.content_h(), self.winfo_height())
        cur = self.canvasy(0)
        diff = self._target - cur
        if abs(diff) < 1:
            self.yview_moveto(self._target / total)
            self._scrolling = False
        else:
            self.yview_moveto((cur + diff * 0.28) / total)
            self.after(14, self._smooth)
        self._fill()
        self._scrollbar()


class ScrollArea(tk.Frame):
    """A vertically scrolling area (mouse wheel + a thin scrollbar) for pages taller than the window."""

    def __init__(self, parent):
        super().__init__(parent, bg=parent["bg"])
        self.cv = tk.Canvas(self, bg=parent["bg"], highlightthickness=0, bd=0, yscrollincrement=px(24))
        self.bar = tk.Canvas(self, width=px(8), bg=parent["bg"], highlightthickness=0, bd=0)
        self.bar.pack(side="right", fill="y", padx=(0, px(6)))
        self.cv.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.cv, bg=parent["bg"])
        self.win = self.cv.create_window(0, 0, window=self.inner, anchor="nw")
        self.tag = f"ScrollArea{id(self)}"
        self.inner.bind("<Configure>", lambda e: self._update())
        self.cv.bind("<Configure>", lambda e: (self.cv.itemconfigure(self.win, width=e.width), self._update()))
        self.bind_class(self.tag, "<MouseWheel>", lambda e: self._wheel(e.delta))
        self.bind_class(self.tag, "<Button-4>", lambda e: self._wheel(120))
        self.bind_class(self.tag, "<Button-5>", lambda e: self._wheel(-120))
        self.tag_tree()

    def tag_tree(self, w=None):
        """Let the mouse wheel scroll from anywhere inside (call again after adding widgets)."""
        w = w or self
        if self.tag not in w.bindtags():
            w.bindtags((self.tag,) + w.bindtags())
        for c in w.winfo_children():
            self.tag_tree(c)

    def _update(self):
        h = self.inner.winfo_reqheight()
        self.cv.configure(scrollregion=(0, 0, self.cv.winfo_width(), h))
        if h <= self.cv.winfo_height():
            self.cv.yview_moveto(0)
        self._draw_bar()

    def _wheel(self, delta):
        if self.inner.winfo_reqheight() > self.cv.winfo_height():
            self.cv.yview_scroll(-1 if delta > 0 else 1, "units")
            self._draw_bar()
        return "break"

    def _draw_bar(self):
        b = self.bar
        b.delete("all")
        top, bot = self.cv.yview()
        if bot - top >= 0.999:
            return
        h = b.winfo_height()
        round_rect(b, px(2), h * top, px(6), max(h * top + px(20), h * bot), px(2), fill="#3a3a41", outline="")


class Toast:
    def __init__(self, root):
        self.root = root
        self.cv = None
        self.job = None
        self.anim = Anim(root)

    def show(self, text, kind="ok", action=None, ms=3800):
        self.hide(now=True)
        icon = ICON({"ok": "ok", "warn": "warn", "error": "error", "info": "info", "game": "game"}.get(kind, "info"))
        font = F["bodyb"]
        tw = font.measure(text)
        aw = F["bodyb"].measure(action[0]) + px(24) if action else 0
        w = px(52) + tw + aw + px(18)
        h = px(48)
        cv = self.cv = tk.Canvas(self.root, width=w, height=h, bg=C["bg"], highlightthickness=0)
        gradient_round(cv, 0, 0, w, h, px(12), "#232328", "#18181b")
        round_rect(cv, 0, 0, w - 1, h - 1, px(12), outline="#34343a", fill="")
        if icon:
            cv.create_image(px(26), h / 2, image=icon)
        cv.create_text(px(46), h / 2, text=text, anchor="w", fill=C["text"], font=font)
        if action:
            ax = px(46) + tw + px(16)
            cv.create_text(ax + px(4), h / 2, text=action[0], anchor="w", fill=C["accent_hi"], font=F["bodyb"], tags="act")
            cv.tag_bind("act", "<Button-1>", lambda e: (action[1](), self.hide()))
            cv.tag_bind("act", "<Enter>", lambda e: cv.configure(cursor="hand2"))
            cv.tag_bind("act", "<Leave>", lambda e: cv.configure(cursor=""))

        def step(t):
            cv.place(relx=1.0, rely=1.0, x=-px(22), y=-px(22) + px(30) * (1 - t), anchor="se")
        self.anim.run("toast", 420, step, ease=lambda t: ease_out_back(t, 1.1))
        self.job = self.root.after(ms, self.hide)

    def hide(self, now=False):
        if self.job:
            self.root.after_cancel(self.job)
            self.job = None
        cv = self.cv
        if not cv:
            return
        self.cv = None
        if now:
            cv.destroy()
            return

        def step(t):
            cv.place(relx=1.0, rely=1.0, x=-px(22), y=-px(22) + px(60) * t, anchor="se")
        self.anim.run("toast_out", 180, step, done=cv.destroy, ease=lambda t: t * t * t)


# ---------------------------------------------------------------- sidebar
class Sidebar(tk.Canvas):
    NAV = [("library", "Library", "library"), ("hidden", "Hidden games", "hidden"), ("twitch", "Twitch", "twitch_nav")]
    W = 236

    def __init__(self, parent, app):
        super().__init__(parent, width=px(self.W), bg=C["side_bot"], highlightthickness=0, bd=0)
        self.app = app
        self.active = "library"
        self.hover = None
        self.ind_y = None
        self.knob = 1.0 if app.settings["detection"] else 0.0
        self.pulse = 0.0
        self.anim = Anim(self)
        self._job = None
        self.bind("<Configure>", lambda e: self._schedule())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._set_hover(None))
        self.bind("<Button-1>", self._click)
        self._pulse_loop()

    def _schedule(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(30, self.draw)

    def nav_y(self, i):
        return px(112) + i * px(44)

    def draw(self):
        self._job = None
        self.delete("all")
        w, h = px(self.W), self.winfo_height()
        band = max(2, px(4))
        for y in range(0, h, band):
            self.create_rectangle(0, y, w, y + band, fill=mix(C["side_top"], C["side_bot"], y / max(1, h)), outline="")
        self.create_line(w - 1, 0, w - 1, h, fill="#1f1f23")
        # logo
        x0, y0, s = px(22), px(26), px(42)
        gradient_round(self, x0, y0, x0 + s, y0 + s, px(12), "#4a4a52", "#1d1d21")
        logo = ICON("logo")
        if logo:
            self.create_image(x0 + s / 2, y0 + s / 2, image=logo)
        self.create_text(x0 + s + px(14), y0 + px(13), text="Game Changer", anchor="w", fill=C["text"], font=F["h3"])
        self.create_text(x0 + s + px(14), y0 + px(31), text="for Twitch", anchor="w", fill=C["dim"], font=F["small"])
        self.create_text(px(24), px(96), text="MENU", anchor="w", fill=C["faint"], font=F["tiny"])
        self._draw_nav()
        self._draw_bottom()

    def _draw_nav(self):
        self.delete("nav")
        w = px(self.W)
        idx = [k for k, _, _ in self.NAV].index(self.active)
        if self.ind_y is None:
            self.ind_y = self.nav_y(idx)
        y = self.ind_y
        round_rect(self, px(12), y, w - px(12), y + px(38), px(10), fill="#26262b", outline="", tags="nav")
        round_rect(self, px(12), y + px(10), px(15), y + px(28), px(2), fill=C["text"], outline="", tags="nav")
        for i, (key, label, icon) in enumerate(self.NAV):
            ny = self.nav_y(i)
            on = key == self.active
            if self.hover == i and not on:
                round_rect(self, px(12), ny, w - px(12), ny + px(38), px(10), fill="#1d1d21", outline="", tags="nav")
            img = ICON(icon + ("_on" if on else ""))
            if img:
                self.create_image(px(38), ny + px(19), image=img, tags="nav")
            self.create_text(px(58), ny + px(19), text=label, anchor="w", font=F["bodyb"] if on else F["body"],
                             fill=C["text"] if on else C["muted"], tags="nav")
            badge = self.app.nav_badge(key)
            if badge:
                bw = F["tiny"].measure(badge) + px(14)
                round_rect(self, w - px(24) - bw, ny + px(10), w - px(24), ny + px(28), px(9),
                           fill="#2c2c32", outline="", tags="nav")
                self.create_text(w - px(24) - bw / 2, ny + px(19), text=badge, fill=C["muted"], font=F["tiny"], tags="nav")

    def _draw_bottom(self):
        self.delete("bottom")
        w, h = px(self.W), self.winfo_height()
        on = self.app.settings["detection"]
        y0 = h - px(158)
        gradient_round(self, px(12), y0, w - px(12), y0 + px(96), px(12), "#202025", "#161619", tags="bottom")
        round_rect(self, px(12), y0, w - px(12), y0 + px(96), px(12), fill="", outline="#2a2a30", tags="bottom")
        self.create_text(px(26), y0 + px(22), text="Game detection", anchor="w", fill=C["text"], font=F["bodyb"], tags="bottom")
        # toggle switch
        tw, th = px(40), px(22)
        tx, ty = w - px(26) - tw, y0 + px(11)
        track = mix("#3a3a41", "#22c55e", self.knob)
        round_rect(self, tx, ty, tx + tw, ty + th, th / 2, fill=track, outline=track, tags=("bottom", "toggle"))
        r = th / 2 - px(3)
        cx = tx + px(3) + r + (tw - 2 * px(3) - 2 * r) * self.knob
        self.create_oval(cx - r, ty + th / 2 - r, cx + r, ty + th / 2 + r, fill="#ffffff", outline="", tags=("bottom", "toggle"))
        # status line with pulsing dot
        dy = y0 + px(52)
        dot = C["green"] if on else C["faint"]
        self.create_oval(px(26), dy - px(4), px(34), dy + px(4), fill=dot, outline="", tags=("bottom", "dot"))
        status = "On - watching for games" if on else "Off - nothing is tracked"
        self.create_text(px(44), dy, text=status, anchor="w", fill=C["muted"], font=F["small"], tags="bottom")
        playing = self.app.monitor.current if on else None
        sub = f"Playing {playing}" if playing else ("Uses almost no CPU" if on else "Turn on to auto-switch")
        self.create_text(px(26), dy + px(22), text=fit_text(sub, F["small"], w - px(56)), anchor="w",
                         fill=C["dim"], font=F["small"], tags="bottom")
        # version / update
        vy = h - px(34)
        self.create_text(px(24), vy, text=f"v{APP_VERSION}", anchor="w", fill=C["faint"], font=F["small"], tags="bottom")
        upd = self.app.update_info
        if upd and upd.get("available"):
            img = ICON("update")
            tx = w - px(24)
            t = self.create_text(tx, vy, text="Update ready", anchor="e", fill=C["green"], font=F["smallb"], tags=("bottom", "upd"))
            if img:
                bx = self.bbox(t)
                self.create_image(bx[0] - px(10), vy, image=img, tags=("bottom", "upd"))
        else:
            self.create_text(w - px(24), vy, text="Check for updates", anchor="e", fill=C["dim"],
                             font=F["small"], tags=("bottom", "upd"))

    def _pulse_loop(self):
        # gentle "live" pulse around the detection dot (~11 fps). It moves one oval instead of
        # re-creating it, and while the window is hidden or detection is off it checks once a second.
        if self.app.settings["detection"] and self.app.visible and self.winfo_height() > px(200):
            self.pulse = (self.pulse + 0.04) % 1.0
            dy = self.winfo_height() - px(158) + px(52)
            pr = px(4) + px(6) * self.pulse
            box = (px(30) - pr, dy - pr, px(30) + pr, dy + pr)
            item = self.find_withtag("pulse")
            if item:
                self.coords(item[0], *box)
                self.itemconfigure(item[0], fill=mix("#1f6f4a", "#1b1b1f", self.pulse))
            else:
                self.create_oval(*box, outline="", fill=mix("#1f6f4a", "#1b1b1f", self.pulse), tags=("bottom", "pulse"))
                self.tag_raise("dot")
            self.after(90, self._pulse_loop)
            return
        if self.find_withtag("pulse"):
            self.delete("pulse")
        self.after(1000, self._pulse_loop)

    def set_active(self, key):
        if key == self.active:
            return
        idx = [k for k, _, _ in self.NAV].index(key)
        self.active = key
        start, end = self.ind_y or self.nav_y(idx), self.nav_y(idx)

        def step(t):
            self.ind_y = start + (end - start) * t
            self._draw_nav()
        self.anim.run("ind", 340, step, ease=ease_out_back)

    def animate_toggle(self, on):
        start, end = self.knob, (1.0 if on else 0.0)

        def step(t):
            self.knob = start + (end - start) * t
            self._draw_bottom()
        self.anim.run("knob", 240, step, ease=ease_out_expo)

    def _nav_at(self, x, y):
        for i in range(len(self.NAV)):
            ny = self.nav_y(i)
            if px(12) <= x <= px(self.W) - px(12) and ny <= y <= ny + px(38):
                return i
        return None

    def _motion(self, e):
        i = self._nav_at(e.x, e.y)
        self._set_hover(i)
        hit = set(self.find_overlapping(e.x, e.y, e.x, e.y))
        over = i is not None or bool(hit & (set(self.find_withtag("toggle")) | set(self.find_withtag("upd"))))
        self.configure(cursor="hand2" if over else "")

    def _set_hover(self, i):
        if i != self.hover:
            self.hover = i
            self._draw_nav()

    def _click(self, e):
        i = self._nav_at(e.x, e.y)
        if i is not None:
            self.app.show_page(self.NAV[i][0])
            return
        hit = set(self.find_overlapping(e.x - 2, e.y - 2, e.x + 2, e.y + 2))
        if hit & set(self.find_withtag("toggle")):
            self.app.set_detection(not self.app.settings["detection"])
        elif hit & set(self.find_withtag("upd")):
            self.app.on_update_click()


# ---------------------------------------------------------------- pages
class Page(tk.Frame):
    def __init__(self, parent, app, title, subtitle=""):
        super().__init__(parent, bg=C["bg"])
        self.app = app
        head = tk.Frame(self, bg=C["bg"])
        head.pack(fill="x", padx=px(32), pady=(px(28), px(16)))
        self.head = head
        left = tk.Frame(head, bg=C["bg"])
        left.pack(side="left", fill="x", expand=True)
        tk.Label(left, text=title, font=F["title"], bg=C["bg"], fg=C["text"]).pack(anchor="w")
        self.subtitle = tk.Label(left, text=subtitle, font=F["body"], bg=C["bg"], fg=C["dim"])
        self.subtitle.pack(anchor="w", pady=(px(2), 0))
        self.actions = tk.Frame(head, bg=C["bg"])
        self.actions.pack(side="right")

    def on_show(self):
        pass


class LibraryPage(Page):
    def __init__(self, parent, app):
        super().__init__(parent, app, "Library")
        self.add_btn = Button(self.actions, "Add game", app.add_game_dialog, icon="plus")
        self.add_btn.pack(side="left", padx=(0, px(10)))
        self.scan_btn = Button(self.actions, "Scan for games", app.scan, style="primary", icon="scan")
        self.scan_btn.pack(side="left")

        self.card = tk.Canvas(self, height=px(104), bg=C["bg"], highlightthickness=0)
        self.card.pack(fill="x", padx=px(32))
        self.card.bind("<Configure>", lambda e: self.draw_card())
        self.glow = 0.0
        self.anim = Anim(self)

        bar = tk.Frame(self, bg=C["bg"])
        bar.pack(fill="x", padx=px(32), pady=(px(20), px(12)))
        self.search = SearchBox(bar, "Search your games", lambda v: self.apply_filter())
        self.search.pack(side="left")
        self.view_toggle = tk.Canvas(bar, width=px(78), height=px(38), bg=C["bg"], highlightthickness=0, cursor="hand2")
        self.view_toggle.pack(side="right", padx=(px(10), 0))
        self.view_toggle.bind("<Button-1>", lambda e: self.set_view("list" if e.x < px(39) else "grid"))
        self.chips = tk.Canvas(bar, height=px(38), bg=C["bg"], highlightthickness=0)
        self.chips.pack(side="left", fill="x", expand=True, padx=(px(14), 0))
        self.chips.bind("<Configure>", lambda e: self.draw_chips())
        self.chips.bind("<Button-1>", self._chip_click)
        self.chips.bind("<Motion>", self._chip_motion)
        self.chips.bind("<Leave>", lambda e: self._chip_hover(None))
        self.platform = "All"
        self.chip_hover = None
        self.chip_boxes = []
        self.overflow = []

        self.list = ListView(self, 64, self.render_row, self.row_click, empty=self.render_empty)
        self.list.pack(fill="both", expand=True, padx=(px(32), px(20)), pady=(0, px(16)))
        self.filtered = []
        self.grid_cell = px(self.CARD_W + self.CARD_GAP)
        self.set_view(app.settings.get("view", "list"), initial=True)

    # -- list / grid switch
    CARD_W, CARD_H, CARD_GAP, NAME_H = 150, 200, 18, 54

    def draw_view_toggle(self):
        cv = self.view_toggle
        cv.delete("all")
        w, h = px(78), px(38)
        round_rect(cv, 1, 1, w - 1, h - 1, px(10), fill=C["input"], outline=C["line"])
        for k, (mode, icon) in enumerate((("list", "view_list"), ("grid", "view_grid"))):
            x0 = px(4) + k * px(35)
            on = self.view == mode
            if on:
                round_rect(cv, x0, px(4), x0 + px(35), h - px(4), px(8), fill="#2a2a30", outline="")
            img = ICON(icon + ("_on" if on else ""))
            if img:
                cv.create_image(x0 + px(17.5), h / 2, image=img)

    def set_view(self, mode, initial=False):
        if not initial and mode == self.view:
            return
        self.view = mode
        if not initial:
            self.app.set_setting("view", mode)
        lv = self.list
        if mode == "grid":
            lv.row_h = px(self.CARD_H + self.NAME_H + self.CARD_GAP + 4)
            lv.col_w = px(self.CARD_W + self.CARD_GAP)
            lv.layout = self.grid_layout
            lv.render = self.render_grid_row
        else:
            lv.row_h = px(64)
            lv.col_w = None
            lv.layout = None
            lv.render = self.render_row
        self.draw_view_toggle()
        if not initial:
            self.apply_filter()

    def grid_layout(self, items, width):
        """As many cards per row as fit; spare space is spread evenly between them."""
        cw, gap = px(self.CARD_W), px(self.CARD_GAP)
        cols = max(1, int((width + gap) // (cw + gap)))
        self.grid_cell = (width - cw) / (cols - 1) if cols > 1 else cw + gap
        self.list.col_w = self.grid_cell
        return [items[i:i + cols] for i in range(0, len(items), cols)]

    def render_grid_row(self, cv, i, games, y, w, hover):
        tag = f"r{i}"
        cw, ch = px(self.CARD_W), px(self.CARD_H)
        cell = self.grid_cell
        for c, g in enumerate(games):
            hov = hover and self.list.hover_col == c
            lift = self.list.level(i, c)
            x = c * cell
            top = y + px(4) - px(4) * lift
            img = self.app.art.get("cover", g)
            if img:
                cv.create_image(x, top, image=img, anchor="nw", tags=tag)
                mask_corners(cv, x, top, x + cw, top + ch, px(12), C["bg"], tag)
            else:
                self._fallback_cover(cv, g, x, top, cw, ch, tag)
            round_rect(cv, x, top, x + cw, top + ch, px(12), fill="", outline=mix("#26262b", "#7a7a84", lift), tags=tag)
            if g.name in self.app.running_names:
                pw = F["tiny"].measure("PLAYING") + px(26)
                round_rect(cv, x + px(8), top + px(8), x + px(8) + pw, top + px(30), px(11), fill="#0f2a1e", outline="#1f6f4a", tags=tag)
                cv.create_oval(x + px(15), top + px(16), x + px(21), top + px(22), fill=C["green"], outline="", tags=tag)
                cv.create_text(x + px(26), top + px(19), text="PLAYING", anchor="w", fill=C["green"], font=F["tiny"], tags=tag)
            if hov:
                bx, by = x + cw - px(22), top + px(22)
                cv.create_oval(bx - px(15), by - px(15), bx + px(15), by + px(15), fill="#0c0c0e", outline="#3a3a41", tags=tag)
                hide = ICON("hide_row_hover")
                if hide:
                    cv.create_image(bx, by, image=hide, tags=tag)
                ex = bx - px(34)
                cv.create_oval(ex - px(15), by - px(15), ex + px(15), by + px(15), fill="#0c0c0e", outline="#3a3a41", tags=tag)
                draw_pencil(cv, ex, by, tag)
                if g.name not in self.app.running_names:
                    pcx, pcy, pr = x + cw / 2, top + ch / 2, px(25)
                    cv.create_oval(pcx - pr, pcy - pr, pcx + pr, pcy + pr, fill="#ececee", outline="", tags=tag)
                    draw_play(cv, pcx, pcy, px(16), tag, color="#0c0c0e")
            cv.create_text(x + px(2), top + ch + px(17), text=fit_text(g.name, F["bodyb"], cw - px(4)), anchor="w",
                           fill=C["text"], font=F["bodyb"], tags=tag)
            ix = x + px(2)
            for p in (g.platforms or ["Other"])[:5]:
                if p == "Other":
                    cv.create_text(ix, top + ch + px(38), text="Added by you", anchor="w", fill=C["dim"], font=F["tiny"], tags=tag)
                    ix += F["tiny"].measure("Added by you") + px(8)
                    continue
                icon = ICON(PLATFORM_ICON.get(p, "p_other"))
                if icon:
                    cv.create_image(ix + icon.width() / 2, top + ch + px(38), image=icon, tags=tag)
                    ix += icon.width() + px(8)

    COVER_TONES = [("#3a3a42", "#121215"), ("#34363e", "#111214"), ("#3c383c", "#141214"),
                   ("#363a3e", "#121416"), ("#3b3b3b", "#131313"), ("#38363f", "#131217")]

    def _fallback_cover(self, cv, g, x, top, cw, ch, tag):
        """A tidy generated cover for games without art."""
        a, b = self.COVER_TONES[zlib.crc32(g.name.encode()) % len(self.COVER_TONES)]
        gradient_round(cv, x, top, x + cw, top + ch, px(12), a, b, tags=tag, step=max(2, px(3)))
        mask_corners(cv, x, top, x + cw, top + ch, px(12), C["bg"], tag)  # same clean corners as real covers
        letter = next((ch_ for ch_ in g.name if ch_.isalnum()), "?").upper()
        cv.create_text(x + cw / 2, top + ch / 2 - px(18), text=letter, fill="#62626b", font=F["code"], tags=tag)
        name = g.name if len(g.name) <= 38 else g.name[:36].rstrip() + "…"
        cv.create_text(x + cw / 2, top + ch - px(36), text=name, width=cw - px(20), justify="center",
                       fill=C["muted"], font=F["smallb"], tags=tag)

    # -- "get started" checklist (shown until Twitch, games and detection are all set up)
    def draw_setup(self, cv, w, h):
        app = self.app
        gradient_round(cv, 0, 0, w, h, px(16), "#221d2b", "#131316")
        round_rect(cv, 0, 0, w - 1, h - 1, px(16), fill="", outline="#2f2840")
        cv.create_text(px(24), h / 2 - px(13), text="GET STARTED", anchor="w", fill=C["accent_hi"], font=F["tiny"])
        cv.create_text(px(24), h / 2 + px(9), text="3 quick steps", anchor="w", fill=C["text"], font=F["h2"])
        n = len(app.games)
        steps = [
            (app.twitch.connected, "Connect Twitch",
             f"Signed in as {app.twitch.login}" if app.twitch.connected else "Approve once on twitch.tv",
             "Connect", app.start_connect),
            (bool(n), "Find your games",
             f"{n} game{'s' if n != 1 else ''} in your library" if n else ("Scanning…" if app.scanning else "Scan this PC - takes seconds"),
             None if app.scanning else "Scan", app.scan),
            (app.settings["detection"], "Turn on detection",
             "Watching for games" if app.settings["detection"] else "Switches your category for you",
             "Turn on", lambda: app.set_detection(True)),
        ]
        x0 = px(176)
        cw = (w - x0 - px(12)) / 3
        next_done = False
        for i, (done, title, sub, action, fn) in enumerate(steps):
            x = x0 + i * cw
            cv.create_line(x - px(10), px(24), x - px(10), h - px(24), fill="#2a2a30")
            cy = h / 2 - px(26)
            r = px(11)
            if done:
                cv.create_oval(x + px(6), cy - r, x + px(6) + 2 * r, cy + r, fill=C["green"], outline="")
                img = ICON("check_dark")
                if img:
                    cv.create_image(x + px(6) + r, cy, image=img)
            else:
                cv.create_oval(x + px(6), cy - r, x + px(6) + 2 * r, cy + r, fill="", outline="#4a4a52", width=max(1, px(1.5)))
                cv.create_text(x + px(6) + r, cy, text=str(i + 1), fill=C["muted"], font=F["smallb"])
            tx = x + px(6) + 2 * r + px(10)
            cv.create_text(tx, cy, text=title, anchor="w", fill=C["text"] if not done else C["muted"], font=F["h3"])
            cv.create_text(tx, cy + px(21), text=fit_text(sub, F["small"], cw - (tx - x) - px(10)), anchor="w",
                           fill=C["green"] if done else C["dim"], font=F["small"])
            if not done and action and not next_done:  # one clear "do this next" button
                next_done = True
                tag = f"act{i}"
                bw = F["smallb"].measure(action) + px(26)
                by = cy + px(52)
                round_rect(cv, tx, by - px(13), tx + bw, by + px(13), px(13), fill="#ececee", outline="", tags=tag)
                cv.create_text(tx + bw / 2, by, text=action, fill="#0c0c0e", font=F["smallb"], tags=tag)
                cv.tag_bind(tag, "<Button-1>", lambda e, f=fn: f())
                cv.tag_bind(tag, "<Enter>", lambda e: cv.configure(cursor="hand2"))
                cv.tag_bind(tag, "<Leave>", lambda e: cv.configure(cursor=""))

    # -- now playing card
    def draw_card(self):
        cv = self.card
        cv.delete("all")
        app = self.app
        h = px(104) if app.setup_complete() else px(128)
        if int(cv.cget("height")) != h:
            cv.configure(height=h)
        w = cv.winfo_width()
        if w < 50:
            return
        if not app.setup_complete():
            self.draw_setup(cv, w, h)
            return
        gradient_round(cv, 0, 0, w, h, px(16), C["card_top"], C["card_bot"])
        border = mix("#2a2a30", "#22c55e", self.glow)
        round_rect(cv, 0, 0, w - 1, h - 1, px(16), fill="", outline=border, width=max(1, px(1.5 if self.glow else 1)))
        game = app.monitor.current if app.settings["detection"] else None
        # icon tile
        tx, ty, ts = px(22), (h - px(56)) / 2, px(56)
        tile_top, tile_bot = ("#2f6b51", "#173528") if game else ("#33333a", "#1d1d21")
        gradient_round(cv, tx, ty, tx + ts, ty + ts, px(14), tile_top, tile_bot)
        gobj = next((g for g in app.games if g.name == game), None) if game else None
        img = (app.art.get("icon", gobj) if gobj else None) or ICON("game" if game else ("chat" if app.settings["detection"] else "game_dim"))
        if img:
            cv.create_image(tx + ts / 2, ty + ts / 2, image=img)
        x = tx + ts + px(18)
        if not app.settings["detection"]:
            label, title, title_col = "GAME DETECTION IS OFF", "Turn it on to switch categories automatically", C["muted"]
        elif game:
            label, title, title_col = "NOW PLAYING", game, C["text"]
        else:
            label, title, title_col = "NOW PLAYING", "No game running", C["muted"]
        right_w = px(270)
        cv.create_text(x, h / 2 - px(14), text=label, anchor="w", fill=C["green"] if game else C["dim"], font=F["tiny"])
        cv.create_text(x, h / 2 + px(9), text=fit_text(title, F["big"], w - x - right_w - px(20)), anchor="w",
                       fill=title_col, font=F["big"])
        # right side: Twitch category
        rx = w - right_w
        cv.create_line(rx - px(18), px(22), rx - px(18), h - px(22), fill="#2a2a30")
        cv.create_text(rx, h / 2 - px(20), text="TWITCH CATEGORY", anchor="w", fill=C["dim"], font=F["tiny"])
        st = app.category_status
        tw = ICON("twitch_btn")
        cat_text = st.get("name") or "Unknown"
        if not app.twitch.connected:
            cat_text, sub, sub_col = "Not connected", "Open the Twitch tab to connect", C["amber"]
        elif app.live_wait and app.settings.get("live_only"):
            sub = "Waiting for you to go live" if app.live_wait == "offline" else "Can't check if you're live - retrying"
            sub_col = C["amber"]
        elif st.get("busy"):
            sub, sub_col = "Updating…", C["accent_hi"]
        elif st.get("error"):
            sub, sub_col = st["error"], C["red"]
        elif st.get("kept"):
            sub, sub_col = "You picked this on Twitch - left as is", C["dim"]
        else:
            sub = f"Updated {ago(st['at'])}" if st.get("at") else "Will change when a game starts"
            sub_col = C["dim"]
        ix = rx
        if tw:
            cv.create_image(rx + tw.width() / 2, h / 2 + px(2), image=tw)
            ix = rx + tw.width() + px(8)
        cv.create_text(ix, h / 2 + px(2), text=fit_text(cat_text, F["h3"], right_w - px(40)), anchor="w",
                       fill=C["text"] if app.twitch.connected else C["muted"], font=F["h3"])
        cv.create_text(rx, h / 2 + px(24), text=fit_text(sub, F["small"], right_w - px(20)), anchor="w",
                       fill=sub_col, font=F["small"])

    def flash_card(self):
        def step(t):
            self.glow = math.sin(t * math.pi * 3) ** 2 * (1 - t) + (1 - t) * 0.2
            self.draw_card()
        self.anim.run("glow", 1600, step, done=lambda: (setattr(self, "glow", 0.0), self.draw_card()), ease=lambda t: t)

    # -- platform chips
    def draw_chips(self):
        cv = self.chips
        cv.delete("all")
        counts = {}
        for g in self.app.games:
            for p in g.platforms:
                counts[p] = counts.get(p, 0) + 1
        items = [("All", len(self.app.games))] + sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        if self.platform not in dict(items):
            self.platform = "All"
        h, gap, avail = px(38), px(8), cv.winfo_width()

        def chip_w(name, n):
            icon = None if name in ("All", "+") else ICON(PLATFORM_ICON.get(name, "p_other"))
            label = f"+{n} more" if name == "+" else f"{name}  {n}"
            return F["smallb"].measure(label) + px(24) + (icon.width() + px(6) if icon else 0)

        widths = [chip_w(*it) for it in items]
        shown = len(items)
        while shown > 1 and sum(widths[:shown]) + gap * shown + (chip_w("+", len(items) - shown) if shown < len(items) else 0) > avail:
            shown -= 1
        visible, self.overflow = items[:shown], items[shown:]
        if any(n == self.platform for n, _ in self.overflow) and len(visible) > 1:  # keep the selected chip visible
            sel = next(it for it in self.overflow if it[0] == self.platform)
            self.overflow = [visible[-1]] + [it for it in self.overflow if it is not sel]
            visible = visible[:-1] + [sel]
        if self.overflow:
            visible.append(("+", len(self.overflow)))
        x = 0
        self.chip_boxes = []
        for name, n in visible:
            on = name == self.platform
            icon = None if name in ("All", "+") else ICON(PLATFORM_ICON.get(name, "p_other"))
            label = f"+{n} more" if name == "+" else ("Added by you" if name == "Other" else name) + f"  {n}"
            w = F["smallb"].measure(label) + px(24) + (icon.width() + px(6) if icon else 0)
            fill = "#ececee" if on else ("#26262b" if self.chip_hover == name else C["input"])
            round_rect(cv, x, px(3), x + w, h - px(3), (h - px(6)) / 2, fill=fill, outline=fill if on else C["line"])
            cx = x + px(12)
            if icon:
                if on:  # dark disc so the white logo stays visible on the light chip
                    cv.create_oval(cx - px(2), h / 2 - icon.height() / 2 - px(2), cx + icon.width() + px(2),
                                   h / 2 + icon.height() / 2 + px(2), fill="#0c0c0e", outline="")
                cv.create_image(cx + icon.width() / 2, h / 2, image=icon)
                cx += icon.width() + px(6)
            cv.create_text(cx, h / 2, text=label, anchor="w", font=F["smallb"], fill="#0c0c0e" if on else C["muted"])
            self.chip_boxes.append((x, x + w, name))
            x += w + gap

    def _chip_at(self, x):
        return next((n for a, b, n in self.chip_boxes if a <= x <= b), None)

    def _chip_motion(self, e):
        self._chip_hover(self._chip_at(e.x))

    def _chip_hover(self, name):
        if name != self.chip_hover:
            self.chip_hover = name
            self.chips.configure(cursor="hand2" if name else "")
            self.draw_chips()

    def _chip_click(self, e):
        name = self._chip_at(e.x)
        if name == "+":
            menu = tk.Menu(self, tearoff=0, bg=C["input"], fg=C["text"], activebackground="#2a2a30",
                           activeforeground=C["text"], bd=0, relief="flat", font=F["body"])
            for pname, n in self.overflow:
                label = "Added by you" if pname == "Other" else pname
                menu.add_command(label=f"{label}   {n}", command=lambda p=pname: self._select_platform(p))
            x0 = next(a for a, b, n in self.chip_boxes if n == "+")
            menu.tk_popup(self.chips.winfo_rootx() + x0, self.chips.winfo_rooty() + px(40))
        elif name:
            self._select_platform(name)

    def _select_platform(self, name):
        if name != self.platform:
            self.platform = name
            self.draw_chips()
            self.apply_filter()

    # -- list
    def apply_filter(self, animate=True):
        q = self.search.value().strip().lower()
        self.filtered = [g for g in self.app.games
                         if (not q or q in g.name.lower()) and (self.platform == "All" or self.platform in g.platforms)]
        self.list.set_rows(self.filtered, animate=animate)
        self.update_subtitle()

    def update_subtitle(self, text=None):
        if text:
            self.subtitle.configure(text=text, fg=C["muted"])
            return
        n = len(self.app.games)
        if not n:
            t = "No games yet - scan your PC to find them"
        elif len(self.filtered) != n:
            t = f"Showing {len(self.filtered)} of {n} games"
        else:
            plats = len({p for g in self.app.games for p in g.platforms})
            t = f"{n} game{'s' if n != 1 else ''} found on {plats} platform{'s' if plats != 1 else ''}"
        self.subtitle.configure(text=t, fg=C["dim"])

    def render_row(self, cv, i, g, y, w, hover):
        tag = f"r{i}"
        h = cv.row_h - px(8)
        playing = g.name in self.app.running_names
        t = self.list.level(i)
        fill = mix(C["card"], C["hover"], t)
        round_rect(cv, 0, y, w, y + h, px(12), fill=fill, outline=mix(fill, "#2e2e34", t), tags=tag)
        # monogram tile
        ts = px(36)
        tx, ty = px(14), y + (h - ts) / 2
        round_rect(cv, tx, ty, tx + ts, ty + ts, px(10), fill=("#1f4a37" if playing else "#222226"), outline="", tags=tag)
        icon = self.app.art.get("icon", g)
        if icon:
            cv.create_image(tx + ts / 2, ty + ts / 2, image=icon, tags=tag)
        else:
            letter = next((ch for ch in g.name if ch.isalnum()), "?").upper()
            cv.create_text(tx + ts / 2, ty + ts / 2, text=letter, fill=(C["green"] if playing else C["muted"]),
                           font=F["h3"], tags=tag)
        x = tx + ts + px(14)
        right = (px(130) if playing else px(56)) + ((px(36) if playing else px(72)) if hover else 0)
        cv.create_text(x, y + h / 2 - px(9), text=fit_text(g.name, F["h3"], w - x - right), anchor="w",
                       fill=C["text"], font=F["h3"], tags=tag)
        # platform chips
        cx = x
        cy = y + h / 2 + px(11)
        for p in (g.platforms or ["Other"])[:4]:
            icon = ICON(PLATFORM_ICON.get(p, "p_other"))
            label = "Added by you" if (p == "Other" and g.manual) else p
            lw = F["tiny"].measure(label)
            cw = lw + px(14) + (icon.width() + px(5) if icon else 0)
            round_rect(cv, cx, cy - px(9), cx + cw, cy + px(9), px(9), fill=C["chip"], outline="", tags=tag)
            ix = cx + px(7)
            if icon:
                cv.create_image(ix + icon.width() / 2, cy, image=icon, tags=tag)
                ix += icon.width() + px(5)
            cv.create_text(ix, cy, text=label, anchor="w", fill=C["muted"], font=F["tiny"], tags=tag)
            cx += cw + px(6)
        if name_key(g.name) in self.app.profiles:
            lw = F["tiny"].measure("Profile")
            round_rect(cv, cx, cy - px(9), cx + lw + px(14), cy + px(9), px(9), fill="#241d33", outline="", tags=tag)
            cv.create_text(cx + px(7), cy, text="Profile", anchor="w", fill=C["accent_hi"], font=F["tiny"], tags=tag)
        # right side
        if playing:
            pw = px(84)
            px0 = w - px(56) - pw - (px(36) if hover else 0)
            round_rect(cv, px0, y + h / 2 - px(12), px0 + pw, y + h / 2 + px(12), px(12), fill=C["green_bg"], outline="", tags=tag)
            cv.create_oval(px0 + px(11), y + h / 2 - px(4), px0 + px(19), y + h / 2 + px(4), fill=C["green"], outline="", tags=tag)
            cv.create_text(px0 + px(26), y + h / 2, text="Playing", anchor="w", fill=C["green"], font=F["smallb"], tags=tag)
        if hover:
            bx = w - px(30)
            round_rect(cv, bx - px(16), y + h / 2 - px(16), bx + px(16), y + h / 2 + px(16), px(9),
                       fill="#26262b", outline="", tags=tag)
            img = ICON("hide_row_hover")
            if img:
                cv.create_image(bx, y + h / 2, image=img, tags=tag)
            ex = w - px(66)
            round_rect(cv, ex - px(16), y + h / 2 - px(16), ex + px(16), y + h / 2 + px(16), px(9),
                       fill="#26262b", outline="", tags=tag)
            draw_pencil(cv, ex, y + h / 2, tag)
            if not playing:
                lx = w - px(102)
                round_rect(cv, lx - px(16), y + h / 2 - px(16), lx + px(16), y + h / 2 + px(16), px(9),
                           fill="#ececee", outline="", tags=tag)
                draw_play(cv, lx, y + h / 2, px(12), tag, color="#0c0c0e")

    def render_empty(self, cv, w, h):
        cy = max(px(120), h / 2 - px(40))
        img = ICON("empty")
        if img:
            cv.create_image(w / 2, cy - px(36), image=img)
        if self.app.games:
            title, sub = "No games match", "Try a different search or platform."
        else:
            title, sub = "No games yet", "Click “Scan for games” to find everything installed on this PC."
        cv.create_text(w / 2, cy + px(10), text=title, fill=C["text"], font=F["h2"])
        cv.create_text(w / 2, cy + px(36), text=sub, fill=C["dim"], font=F["body"])

    def row_click(self, i, g, x, y):
        if self.view == "grid":
            cell, cw = self.grid_cell, px(self.CARD_W)
            c = int(x // cell)
            if c >= len(g):
                return
            lx, ly = x - c * cell, y
            if lx > cw:
                return
            if ly <= px(44) and lx >= cw - px(40):
                self.app.hide_game(g[c])
            elif ly <= px(44) and lx >= cw - px(74):
                self.app.edit_profile(g[c])
            elif math.hypot(lx - cw / 2, ly - px(self.CARD_H) / 2) <= px(28) and g[c].name not in self.app.running_names:
                self.app.play_game(g[c])
            return
        w = self.list._last_w - px(12)
        if x >= w - px(48):
            self.app.hide_game(g)
        elif x >= w - px(84):
            self.app.edit_profile(g)
        elif x >= w - px(120) and g.name not in self.app.running_names:
            self.app.play_game(g)

    def on_show(self):
        self.draw_card()


class HiddenPage(Page):
    def __init__(self, parent, app):
        super().__init__(parent, app, "Hidden games",
                         "Hidden games are never tracked. Restore one, then scan again to bring it back.")
        self.list = ListView(self, 60, self.render_row, self.row_click, empty=self.render_empty)
        self.list.pack(fill="both", expand=True, padx=(px(32), px(20)), pady=(px(4), px(16)))

    def on_show(self):
        names = sorted(self.app.excluded_names(), key=str.lower)
        self.list.set_rows(names)

    def render_row(self, cv, i, name, y, w, hover):
        tag = f"r{i}"
        h = cv.row_h - px(8)
        fill = C["hover"] if hover else C["card"]
        round_rect(cv, 0, y, w, y + h, px(12), fill=fill, outline=("#2e2e34" if hover else fill), tags=tag)
        img = ICON("hide_row")
        if img:
            cv.create_image(px(28), y + h / 2, image=img, tags=tag)
        cv.create_text(px(52), y + h / 2, text=fit_text(name, F["h3"], w - px(200)), anchor="w", fill=C["text"],
                       font=F["h3"], tags=tag)
        bw = px(96)
        bx = w - px(14) - bw
        round_rect(cv, bx, y + h / 2 - px(15), bx + bw, y + h / 2 + px(15), px(9),
                   fill=("#2c2c32" if hover else "#1f1f23"), outline="", tags=tag)
        r = ICON("restore")
        if r:
            cv.create_image(bx + px(20), y + h / 2, image=r, tags=tag)
        cv.create_text(bx + px(34), y + h / 2, text="Restore", anchor="w", fill=C["text"], font=F["smallb"], tags=tag)

    def render_empty(self, cv, w, h):
        cy = max(px(120), h / 2 - px(40))
        img = ICON("empty")
        if img:
            cv.create_image(w / 2, cy - px(36), image=img)
        cv.create_text(w / 2, cy + px(10), text="Nothing hidden", fill=C["text"], font=F["h2"])
        cv.create_text(w / 2, cy + px(36), text="Hover a game in your library and click the eye icon to hide it.",
                       fill=C["dim"], font=F["body"])

    def row_click(self, i, name, x, y):
        if x >= self.list._last_w - px(12) - px(120):
            self.app.restore_game(name)
            self.on_show()


class TwitchPage(Page):
    def __init__(self, parent, app):
        super().__init__(parent, app, "Twitch", "Connect once - the app keeps you signed in and refreshes it safely.")
        self.body = ScrollArea(self)   # the settings no longer fit small windows
        self.body.pack(fill="both", expand=True)
        body = self.body.inner
        self.card = tk.Canvas(body, height=px(210), bg=C["bg"], highlightthickness=0)
        self.card.pack(fill="x", padx=(px(32), px(18)))
        self.card.bind("<Configure>", lambda e: self.draw())
        self.error = None        # reason the last sign-in attempt failed
        self.btns = tk.Frame(body, bg=C["bg"])
        self.btns.pack(fill="x", padx=(px(32), px(18)), pady=(px(14), px(8)))
        self.spin = 0
        self.device = None       # device-flow data while signing in
        self.cancel = None
        self.anim = Anim(self)

        sec = tk.Frame(body, bg=C["bg"])
        sec.pack(fill="x", padx=(px(32), px(18)), pady=(px(18), 0))
        tk.Label(sec, text="BEHAVIOUR", font=F["tiny"], bg=C["bg"], fg=C["faint"]).pack(anchor="w", pady=(0, px(8)))
        self._setting_row(sec, "Switch to Just Chatting when I close a game",
                          "Off = keep the last game's category until you start another one.", "back_to_chatting")
        self._setting_row(sec, "Only switch while I'm live",
                          "On = nothing changes on Twitch until you go live. Checked about once a minute.", "live_only")
        self._setting_row(sec, "Show a notification when a game is detected",
                          "Silent Windows notification while the app is in the tray.", "notifications")

        about = tk.Frame(body, bg=C["bg"])
        about.pack(fill="x", padx=(px(32), px(18)), pady=(px(22), px(24)))
        tk.Label(about, text="ABOUT", font=F["tiny"], bg=C["bg"], fg=C["faint"]).pack(anchor="w", pady=(0, px(8)))
        row = tk.Frame(about, bg=C["bg"])
        row.pack(fill="x")
        tk.Label(row, text=f"{APP_NAME} {APP_VERSION}", font=F["body"], bg=C["bg"], fg=C["muted"]).pack(side="left")
        Button(row, "Send feedback", lambda: webbrowser.open(FEEDBACK_URL), style="ghost", height=32).pack(side="right")
        Button(row, "Check for updates", app.on_update_click, height=32).pack(side="right", padx=(0, px(8)))
        self.body.tag_tree()

    def _setting_row(self, parent, title, sub, key):
        row = tk.Frame(parent, bg=C["card"], highlightthickness=1, highlightbackground=C["line"])
        row.pack(fill="x", pady=(0, px(8)))
        inner = tk.Frame(row, bg=C["card"])
        inner.pack(fill="x", padx=px(16), pady=px(12))
        txt = tk.Frame(inner, bg=C["card"])
        txt.pack(side="left", fill="x", expand=True)
        tk.Label(txt, text=title, font=F["bodyb"], bg=C["card"], fg=C["text"]).pack(anchor="w")
        tk.Label(txt, text=sub, font=F["small"], bg=C["card"], fg=C["dim"]).pack(anchor="w")
        Toggle(inner, self.app.settings[key], lambda v, k=key: self.app.set_setting(k, v), bg=C["card"]).pack(side="right")

    ERRORS = {
        "denied": ("You declined on Twitch", "No problem - nothing was changed. Try again whenever you're ready."),
        "expired": ("The code expired", "Codes last about 30 minutes. Get a fresh one - it only takes a second."),
        "offline": ("Can't reach Twitch", "Check your internet connection, then try again."),
        "twitch": ("Twitch had a problem", "Twitch didn't accept the request. Please try again in a moment."),
        "wrong_token": ("That sign-in can't be used", "Twitch didn't grant the permission we need. Try again and click Authorize."),
    }

    def on_show(self):
        self.draw()
        if self.app.twitch.connected and not self.device:
            self.app.refresh_current_category()

    def draw(self):
        cv = self.card
        cv.delete("all")
        w, h = cv.winfo_width(), px(210)
        if w < 50:
            return
        gradient_round(cv, 0, 0, w, h, px(16), "#231d2e", "#141417")
        round_rect(cv, 0, 0, w - 1, h - 1, px(16), fill="", outline="#2f2840")
        tw = ICON("twitch")
        if tw:
            cv.create_image(px(40), px(40), image=tw)
        for c in self.btns.winfo_children():
            c.destroy()
        if self.device:
            self._draw_waiting(cv, w)
        elif self.error:
            self._draw_error(cv, w)
        elif self.app.twitch.connected:
            self._draw_connected(cv, w)
        else:
            self._draw_intro(cv, w)
        self.body.tag_tree(self.btns)

    def _bullet(self, cv, x, y, icon, text, color=None):
        img = ICON(icon)
        if img:
            cv.create_image(x + img.width() / 2, y, image=img)
        cv.create_text(x + px(26), y, text=fit_text(text, F["small"], self.card.winfo_width() - x - px(50)), anchor="w",
                       fill=color or C["muted"], font=F["small"])

    def _draw_intro(self, cv, w):
        tx = px(68)
        cv.create_text(tx, px(32), text="Connect your Twitch account", anchor="w", fill=C["text"], font=F["h2"])
        cv.create_text(tx, px(56), text=fit_text("Takes about 10 seconds. You approve it on twitch.tv - this app never "
                                                 "sees your password.", F["body"], w - tx - px(24)),
                       anchor="w", fill=C["muted"], font=F["body"])
        self._bullet(cv, tx, px(96), "shield", "One permission only: “Manage your broadcast” - for your category, title and tags.")
        self._bullet(cv, tx, px(124), "lock", "Sign-in happens in your browser. No password or secret key is stored in this app.")
        self._bullet(cv, tx, px(152), "key", "Your sign-in is encrypted for your Windows account and never leaves this PC.")
        if self.app.twitch.lost_login:
            self._bullet(cv, tx, px(184), "warn", "Your previous sign-in expired or came from an older version - please connect again.",
                         C["amber"])
        self.connect_btn = Button(self.btns, "Connect with Twitch", self.connect, style="accent", icon="twitch_btn")
        self.connect_btn.pack(side="left")
        tk.Label(self.btns, text="You can disconnect any time.", font=F["small"], bg=C["bg"], fg=C["dim"]).pack(side="left", padx=px(14))

    def _draw_waiting(self, cv, w):
        tx = px(68)
        cv.create_text(tx, px(32), text="Approve on Twitch", anchor="w", fill=C["text"], font=F["h2"])
        cv.create_text(tx, px(56), text="Twitch opened in your browser with the code already filled in.",
                       anchor="w", fill=C["muted"], font=F["body"])
        for i, (y, text) in enumerate(((px(92), "Check that this code matches the one on Twitch"),
                                       (px(176), "Click Activate, then Authorize - this window updates by itself"))):
            cv.create_oval(tx, y - px(10), tx + px(20), y + px(10), fill="#2c2440", outline="")
            cv.create_text(tx + px(10), y, text=str(i + 1), fill=C["accent_hi"], font=F["tiny"])
            cv.create_text(tx + px(30), y, text=text, anchor="w", fill=C["text"], font=F["bodyb"])
        code = self.device.get("user_code", "")
        shown = "  ".join(code[i:i + 4] for i in range(0, len(code), 4)) if len(code) > 4 else code
        round_rect(cv, tx + px(28), px(108), tx + px(28) + F["code"].measure(shown) + px(32), px(156), px(12),
                   fill="#1a1524", outline="#3b2f55")
        cv.create_text(tx + px(44), px(132), text=shown, anchor="w", fill=C["accent_hi"], font=F["code"])
        # live status on the right
        rx = w - px(250)
        r, cy = px(7), px(34)
        cv.create_arc(rx - r, cy - r, rx + r, cy + r, start=self.spin, extent=270, style="arc",
                      outline=C["accent_hi"], width=max(1, px(2)), tags="spin")
        cv.create_text(rx + px(16), cy, text="Waiting for your approval…", anchor="w", fill=C["muted"], font=F["small"])
        clock = ICON("clock")
        if clock:
            cv.create_image(rx, px(58), image=clock)
        cv.create_text(rx + px(16), px(58), text=self._countdown(), anchor="w", fill=C["dim"], font=F["small"], tags="count")
        Button(self.btns, "Open Twitch again", self.open_activation, style="accent", icon="external").pack(side="left")
        Button(self.btns, "Copy code", self.copy_code, icon="copy").pack(side="left", padx=px(8))
        Button(self.btns, "Cancel", self.cancel_connect, style="ghost").pack(side="left")

    def _draw_error(self, cv, w):
        tx = px(68)
        title, sub = self.ERRORS.get(self.error, self.ERRORS["twitch"])
        cv.create_text(tx, px(32), text=title, anchor="w", fill=C["text"], font=F["h2"])
        cv.create_text(tx, px(56), text=sub, anchor="w", fill=C["muted"], font=F["body"])
        self._bullet(cv, tx, px(96), "shield", "Nothing was saved. Your Twitch account wasn't changed.")
        self.connect_btn = Button(self.btns, "Try again", self.connect, style="accent", icon="twitch_btn")
        self.connect_btn.pack(side="left")
        Button(self.btns, "Back", self.back, style="ghost").pack(side="left", padx=px(8))

    def _draw_connected(self, cv, w):
        tw_ = self.app.twitch
        tx = px(68)
        cv.create_text(tx, px(32), text=f"Connected as {tw_.login or 'your channel'}", anchor="w", fill=C["text"], font=F["h2"])
        cv.create_text(tx, px(56), text="Your category follows the game you're playing while game detection is on.",
                       anchor="w", fill=C["muted"], font=F["body"])
        ok = ICON("ok")
        pw = F["smallb"].measure("Signed in") + px(48)
        bx = w - px(22) - pw
        round_rect(cv, bx, px(18), bx + pw, px(46), px(14), fill="#12261d", outline="")
        if ok:
            cv.create_image(bx + px(18), px(32), image=ok)
        cv.create_text(bx + px(34), px(32), text="Signed in", anchor="w", fill=C["green"], font=F["smallb"])
        cols = [("CURRENT CATEGORY", self.app.category_status.get("name") or "Checking…"),
                ("PERMISSION", "Manage broadcast"),
                ("LAST CHECKED WITH TWITCH", ago(tw_.validated_at) or "Not yet")]
        cw = (w - tx - px(24)) / 3
        for i, (label, value) in enumerate(cols):
            x = tx + i * cw
            cv.create_text(x, px(104), text=label, anchor="w", fill=C["dim"], font=F["tiny"])
            cv.create_text(x, px(128), text=fit_text(value, F["h3"], cw - px(16)), anchor="w", fill=C["text"], font=F["h3"])
        self._bullet(cv, tx, px(176), "lock", "Stored encrypted on this PC. Disconnecting also cancels the sign-in on Twitch's side.")
        Button(self.btns, "Disconnect", self.disconnect, style="danger", icon="logout").pack(side="left")
        Button(self.btns, "Open my channel", lambda: webbrowser.open(f"https://twitch.tv/{tw_.login}")).pack(side="left", padx=px(8))

    def _countdown(self):
        left = int((self.device or {}).get("expires_at", 0) - time.time())
        if left <= 0:
            return "Code expired"
        return f"Code expires in {left // 60}:{left % 60:02d}"

    def _tick(self):
        if not self.device:
            return
        self.spin = (self.spin - 12) % 360
        cv = self.card
        for it in cv.find_withtag("spin"):
            cv.itemconfigure(it, start=self.spin)
        for it in cv.find_withtag("count"):
            cv.itemconfigure(it, text=self._countdown())
        self.after(40, self._tick)

    # -- actions
    def connect(self):
        self.error = None
        btn = getattr(self, "connect_btn", None)
        if btn and btn.winfo_exists():
            btn.set_loading(True)
            btn.set_text("Opening Twitch…")

        def work():
            self.app.post("device", self.app.twitch.start_device_flow())
        threading.Thread(target=work, daemon=True).start()

    def device_started(self, result):
        d, err = result
        if not d:
            self.error = err
            self.draw()
            return
        self.device = d
        self.cancel = threading.Event()
        self.open_activation()
        self.draw()
        self._tick()
        cancel = self.cancel

        def work():
            res = self.app.twitch.poll_device_flow(d, cancel)
            if not cancel.is_set():
                self.app.post("device_done", res)
        threading.Thread(target=work, daemon=True).start()

    def device_finished(self, result):
        ok, reason = result
        self.device = None
        self.error = None if ok else reason
        self.draw()
        if ok:
            self.app.on_twitch_connected()

    def open_activation(self):
        if self.device:
            webbrowser.open(self.device.get("verification_uri") or "https://www.twitch.tv/activate")

    def copy_code(self):
        if self.device:
            self.clipboard_clear()
            self.clipboard_append(self.device.get("user_code", ""))
            self.app.toast.show("Code copied", "ok", ms=1800)

    def cancel_connect(self):
        if self.cancel:
            self.cancel.set()
        self.device = None
        self.draw()

    def back(self):
        self.error = None
        self.draw()

    def disconnect(self):
        self.app.twitch.disconnect()
        self.app.category_status = {}
        self.draw()
        self.app.refresh_all()
        self.app.toast.show("Twitch disconnected - your sign-in was cancelled", "info")


# ---------------------------------------------------------------- dialogs
class Dialog(tk.Toplevel):
    def __init__(self, app, title, width=520, height=360):
        super().__init__(app.root, bg=C["bg"])
        self.app = app
        self.withdraw()
        self.title(title)
        self.resizable(False, False)
        self.transient(app.root)
        ico = resource_path("icon.ico")
        if ico and IS_WIN:
            try:
                self.iconbitmap(ico)
            except Exception:
                pass
        w, h = px(width), px(height)
        r = app.root
        x = r.winfo_rootx() + (r.winfo_width() - w) // 2
        y = r.winfo_rooty() + (r.winfo_height() - h) // 3
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
        self.body = tk.Frame(self, bg=C["bg"])
        self.body.pack(fill="both", expand=True, padx=px(28), pady=px(24))
        self.bind("<Escape>", lambda e: self.destroy())

    def open(self):
        dark_title_bar(self)
        try:
            self.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.deiconify()
        self.after(60, self._grab)
        Anim(self).run("fade", 160, lambda t: self.attributes("-alpha", t))

    def _grab(self):
        try:
            self.grab_set()
            self.focus_force()
        except tk.TclError:
            pass

    def field(self, parent, label):
        tk.Label(parent, text=label, font=F["smallb"], bg=C["bg"], fg=C["muted"]).pack(anchor="w", pady=(px(10), px(6)))
        wrap = tk.Frame(parent, bg=C["input"], highlightthickness=1, highlightbackground=C["line"], highlightcolor="#5b5b64")
        wrap.pack(fill="x")
        e = tk.Entry(wrap, bd=0, relief="flat", bg=C["input"], fg=C["text"], insertbackground=C["text"],
                     font=F["body"], highlightthickness=0)
        e.pack(fill="x", padx=px(12), pady=px(9))
        return e


class AddGameDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Add a game", 540, 372)
        b = self.body
        tk.Label(b, text="Add a game", font=F["big"], bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(b, text="For games the scan didn't find. Pick the folder the game is installed in - "
                         "anything launched from inside it counts as this game.",
                 font=F["small"], bg=C["bg"], fg=C["dim"], justify="left", wraplength=px(480)).pack(anchor="w", pady=(px(4), 0))
        tk.Label(b, text="Game folder", font=F["smallb"], bg=C["bg"], fg=C["muted"]).pack(anchor="w", pady=(px(14), px(6)))
        row = tk.Frame(b, bg=C["bg"])
        row.pack(fill="x")
        self.folder = tk.StringVar()
        lab_wrap = tk.Frame(row, bg=C["input"], highlightthickness=1, highlightbackground=C["line"])
        lab_wrap.pack(side="left", fill="x", expand=True)
        self.folder_label = tk.Label(lab_wrap, text="No folder selected", font=F["body"], bg=C["input"], fg=C["dim"], anchor="w")
        self.folder_label.pack(fill="x", padx=px(12), pady=px(9))
        Button(row, "Browse", self.browse, icon="folder").pack(side="left", padx=(px(8), 0))
        self.name = self.field(b, "Game name (as it appears on Twitch)")
        self.error = tk.Label(b, text="", font=F["small"], bg=C["bg"], fg=C["red"])
        self.error.pack(anchor="w", pady=(px(8), 0))
        btns = tk.Frame(b, bg=C["bg"])
        btns.pack(side="bottom", fill="x")
        Button(btns, "Add game", self.submit, style="primary", icon=None).pack(side="right")
        Button(btns, "Cancel", self.destroy, style="ghost").pack(side="right", padx=(0, px(8)))
        self.name.bind("<Return>", lambda e: self.submit())
        self.open()

    def browse(self):
        d = filedialog.askdirectory(parent=self, title="Choose the game's install folder")
        if d:
            d = os.path.normpath(d)
            self.folder.set(d)
            self.folder_label.configure(text=fit_text(d, F["body"], px(330)), fg=C["text"])
            if not self.name.get().strip():
                self.name.insert(0, os.path.basename(d))
            self.error.configure(text="")

    def submit(self):
        name, folder = clean_name(self.name.get()), self.folder.get()
        if not folder or not os.path.isdir(folder):
            self.error.configure(text="Please choose the folder the game is installed in.")
            return
        if not is_specific_dir(folder):
            self.error.configure(text="That folder is too general (it holds many programs). Pick the game's own folder.")
            return
        if not name:
            self.error.configure(text="Please type the game's name.")
            return
        self.app.add_manual_game(name, folder)
        self.destroy()


class GameProfileDialog(Dialog):
    """Optional stream title and tags, applied together with the category when the game launches."""

    def __init__(self, app, game):
        super().__init__(app, "Game profile", 560, 470)
        self.game = game
        prof = app.profiles.get(name_key(game.name)) or {}
        b = self.body
        tk.Label(b, text=fit_text(game.name, F["big"], px(500)), font=F["big"], bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(b, text="Set when you launch this game, together with its category. Empty fields "
                         "are left as they are on Twitch, and nothing is restored when the game closes.",
                 font=F["small"], bg=C["bg"], fg=C["dim"], justify="left", wraplength=px(500)).pack(anchor="w", pady=(px(4), 0))
        self.title_e = self.field(b, "Stream title")
        self.title_e.insert(0, prof.get("title", ""))
        self.count = tk.Label(b, text="", font=F["tiny"], bg=C["bg"], fg=C["dim"])
        self.count.pack(anchor="e", pady=(px(4), 0))
        self.tags_e = self.field(b, "Tags")
        self.tags_e.insert(0, ", ".join(prof.get("tags", [])))
        tk.Label(b, text=f"Separate with commas, e.g. English, Chill. Up to {TAGS_MAX} tags, {TAG_MAX} characters "
                         "each, letters and numbers only.", font=F["tiny"], bg=C["bg"], fg=C["dim"],
                 justify="left", wraplength=px(500)).pack(anchor="w", pady=(px(6), 0))
        self.error = tk.Label(b, text="", font=F["small"], bg=C["bg"], fg=C["red"], justify="left", wraplength=px(500))
        self.error.pack(anchor="w", pady=(px(8), 0))
        btns = tk.Frame(b, bg=C["bg"])
        btns.pack(side="bottom", fill="x")
        Button(btns, "Save", self.submit, style="primary").pack(side="right")
        Button(btns, "Cancel", self.destroy, style="ghost").pack(side="right", padx=(0, px(8)))
        clear = Button(btns, "Clear profile", self.clear, style="ghost")
        clear.pack(side="left")
        clear.set_enabled(bool(prof))
        self.title_e.bind("<KeyRelease>", lambda e: self._update_count())
        for e in (self.title_e, self.tags_e):
            e.bind("<Return>", lambda ev: self.submit())
        self._update_count()
        self.open()

    def _update_count(self):
        n = len(self.title_e.get().strip())
        self.count.configure(text=f"{n}/{TITLE_MAX}", fg=C["red"] if n > TITLE_MAX else C["dim"])

    def submit(self):
        prof, err = validate_profile(self.title_e.get(), self.tags_e.get())
        if err:
            self.error.configure(text=err)
            return
        self.app.set_profile(self.game, prof)
        self.destroy()

    def clear(self):
        self.app.set_profile(self.game, None)
        self.destroy()


class UpdateDialog(Dialog):
    def __init__(self, app, info):
        super().__init__(app, "Update available", 560, 470)
        self.info = info
        b = self.body
        top = tk.Frame(b, bg=C["bg"])
        top.pack(fill="x")
        img = ICON("update")
        if img:
            tk.Label(top, image=img, bg=C["bg"]).pack(side="left", padx=(0, px(10)))
        tk.Label(top, text=f"Version {info['version']} is ready", font=F["big"], bg=C["bg"], fg=C["text"]).pack(side="left")
        tk.Label(b, text=f"You have {APP_VERSION}. Your games, settings and Twitch sign-in are kept.",
                 font=F["small"], bg=C["bg"], fg=C["dim"]).pack(anchor="w", pady=(px(6), px(12)))
        wrap = tk.Frame(b, bg=C["card"], highlightthickness=1, highlightbackground=C["line"])
        wrap.pack(fill="both", expand=True)
        txt = tk.Text(wrap, bg=C["card"], fg=C["muted"], font=F["small"], bd=0, relief="flat", wrap="word",
                      padx=px(14), pady=px(12), height=8, highlightthickness=0)
        txt.insert("1.0", info.get("notes") or "No release notes.")
        txt.configure(state="disabled")
        txt.pack(fill="both", expand=True)
        self.status = tk.Label(b, text="", font=F["small"], bg=C["bg"], fg=C["muted"])
        self.status.pack(anchor="w", pady=(px(10), px(6)))
        btns = tk.Frame(b, bg=C["bg"])
        btns.pack(fill="x")
        self.install = Button(btns, "Install update", self.do_install, style="primary", icon="download")
        self.install.pack(side="right")
        Button(btns, "Later", self.destroy, style="ghost").pack(side="right", padx=(0, px(8)))
        if info.get("page"):
            Button(btns, "Release page", lambda: webbrowser.open(info["page"]), style="ghost").pack(side="left")
        if not info.get("url"):
            self.install.set_enabled(False)
            self.status.configure(text="No installer attached to this release - use the release page.")
        self.open()

    def do_install(self):
        self.install.set_loading(True)
        self.install.set_text("Downloading…")

        def progress(f):
            self.app.post("call", lambda: self.status.configure(text=f"Downloading… {int(f * 100)}%"))

        def work():
            try:
                path = download_update(self.info["url"], self.info.get("sums"), progress)
                import subprocess
                subprocess.Popen([path, "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"])
                self.app.post("call", lambda: (self.status.configure(text="Installing - the app will restart."),
                                               self.app.root.after(1500, self.app.quit)))
            except Exception as e:
                msg = str(e) if isinstance(e, UpdateError) else "Download failed. Check your internet and try again."

                def fail():
                    self.install.set_loading(False)
                    self.install.set_text("Try again")
                    self.status.configure(text=msg, fg=C["red"], wraplength=px(500), justify="left")
                self.app.post("call", fail)
        threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- app
DEFAULT_SETTINGS = {"detection": True, "back_to_chatting": True, "notifications": True, "tray_hint_shown": False,
                    "setup_done": False, "view": "list", "live_only": False}


class App:
    def __init__(self, root, instance_sock):
        self.root = root
        self.q = queue.Queue()
        self.visible = True
        self.closing = False
        self.settings = dict(DEFAULT_SETTINGS)
        self.settings.update(read_json(SETTINGS_FILE, {}) or {})
        self.excluded = {current_name(n) for n in (read_json(EXCLUDED_FILE, {}) or {}).get("excluded", [])}
        loaded = load_games()
        self.first_run = loaded is None
        self.games = [g for g in (loaded or []) if name_key(g.name) not in self.excluded_keys()]
        self.profiles = load_profiles()   # name_key -> {name, title?, tags?}
        self.twitch = Twitch()
        self.monitor = Monitor(self.post)
        self.worker = CategoryWorker(self.twitch, self.post, settings=lambda: self.settings)
        self.live_wait = None    # "offline"/"unknown" while a change waits for you to go live
        self.running_names = set()
        self.category_status = {}
        self.update_info = None
        self.scanning = None     # None, "manual" (you clicked Scan) or "auto" (the quiet hourly scan)

        root.title(APP_NAME)
        root.configure(bg=C["bg"])
        ico = resource_path("icon.ico")
        try:
            if ico:
                root.iconbitmap(default=ico)
            elif getattr(sys, "frozen", False):
                root.iconbitmap(default=sys.executable)
        except Exception:
            pass
        w, h = px(1120), px(740)
        root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
        root.minsize(px(940), px(620))

        self.art = ArtStore(self.twitch, self.post, px(30), px(LibraryPage.CARD_W), px(LibraryPage.CARD_H))
        self._art_job = None
        self.sidebar = Sidebar(root, self)
        self.sidebar.pack(side="left", fill="y")
        self.main = tk.Frame(root, bg=C["bg"])
        self.main.pack(side="left", fill="both", expand=True)
        self.pages = {"library": LibraryPage(self.main, self), "hidden": HiddenPage(self.main, self),
                      "twitch": TwitchPage(self.main, self)}
        self.page = None
        self.page_anim = Anim(root)
        self.toast = Toast(root)
        self.show_page("library", animate=False)
        self.pages["library"].apply_filter(animate=True)

        self.tray = Tray(APP_NAME, lambda ev: self.post("tray", ev), self.tray_menu)
        self.tray_ok = self.tray.start()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<Unmap>", lambda e: self._vis(e, False))
        root.bind("<Map>", lambda e: self._vis(e, True))

        if instance_sock:
            threading.Thread(target=self._listen, args=(instance_sock,), daemon=True).start()

        self.monitor.set_games(self.games, self.excluded_keys())
        if self.settings["detection"]:
            self.monitor.start()
        self.root.after(200, self._pump)
        self.root.after(600, self._startup_tasks)

    # -- plumbing
    def post(self, kind, payload=None):
        self.q.put((kind, payload))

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
        if not self.closing:
            self.root.after(150 if self.visible else 1000, self._pump)

    def _vis(self, e, on):
        if e.widget is self.root:
            self.visible = on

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

    def _startup_tasks(self):
        dark_title_bar(self.root)
        self.pages["library"].list.redraw(animate=True)
        if self.first_run:
            self.scan()
        if self.twitch.connected:
            self.refresh_current_category()
        threading.Thread(target=lambda: self.post("update", check_for_update()), daemon=True).start()
        self.root.after(self.AUTO_SCAN_EVERY * 1000, self._auto_scan)
        self._token_upkeep()
        self._tick_ui()

    def _token_upkeep(self):
        if self.twitch.connected:
            threading.Thread(target=self.twitch.validate, daemon=True).start()
        self.root.after(30 * 60 * 1000, self._token_upkeep)

    def _tick_ui(self):
        # keeps "Updated 3 min ago" fresh
        if self.visible and self.page == "library":
            self.pages["library"].draw_card()
        self.root.after(30000, self._tick_ui)

    # -- events from threads
    def handle(self, kind, p):
        lib = self.pages["library"]
        if kind == "game":
            game, prev, launched = p
            if game:
                lib.flash_card()
                self.toast.show(f"{game} detected", "game")
                if not self.visible and self.settings["notifications"] and self.tray_ok:
                    extra = " - updating your Twitch category" if self.twitch.connected else ""
                    self.tray.notify(f"{game} detected", f"Now playing {game}{extra}.")
                if self.twitch.connected:
                    # a new launch always sets the category; going back to a game that was already
                    # running only does if you haven't picked another category on Twitch yourself
                    self.worker.request(game, force=launched,
                                        profile=self.profiles.get(name_key(game)) if launched else None)
            else:
                if prev:
                    self.toast.show(f"{prev} closed", "info")
                if self.twitch.connected and self.settings["back_to_chatting"]:
                    self.worker.request(None, force=False)
            if self.tray_ok:
                self.tray.set_tooltip(f"{APP_NAME} - " + (f"Playing {game}" if game else "No game running"))
            lib.draw_card()
            self.sidebar._draw_bottom()
        elif kind == "running":
            for n in set(p) - self.running_names:
                g = next((g for g in self.games if g.name == n), None)
                if g:
                    self.art.note_exe(g, self.monitor.seen_exe.get(n))
            self.running_names = set(p)
            if self.page == "library":
                lib.list.redraw()
        elif kind == "category_busy":
            self.category_status = dict(self.category_status, busy=True, error=None)
            lib.draw_card()
        elif kind == "category":
            ok, info, game = p
            if ok:
                self.category_status = {"name": info, "at": time.time()}
            else:
                self.category_status = dict(self.category_status, busy=False, error=info)
                if not self.twitch.connected:
                    self.toast.show("Twitch sign-in expired - please reconnect", "warn")
            lib.draw_card()
            if self.page == "twitch":
                self.pages["twitch"].draw()
        elif kind == "live_wait":
            self.live_wait = p if self.settings.get("live_only") else None
            lib.draw_card()
        elif kind == "category_kept":
            name, game = p
            self.category_status = {"name": name or self.category_status.get("name"), "at": time.time(), "kept": True}
            lib.draw_card()
            if self.page == "twitch":
                self.pages["twitch"].draw()
        elif kind == "current_category":
            if p:
                self.category_status = dict(self.category_status, name=p)
            lib.draw_card()
            if self.page == "twitch":
                self.pages["twitch"].draw()
        elif kind == "scan_progress":
            if self.scanning == "manual":
                lib.update_subtitle(f"Looking for {p} games…")
        elif kind == "scan_done":
            self.finish_scan(p)
        elif kind == "device":
            self.pages["twitch"].device_started(p)
        elif kind == "device_done":
            self.pages["twitch"].device_finished(p)
            if not p[0]:
                self.sidebar._draw_nav()
        elif kind == "update":
            if p and p.get("available"):
                self.update_info = p
                self.sidebar._draw_bottom()
        elif kind == "update_manual":
            if not p or p.get("error"):
                self.toast.show("Couldn't check for updates", "error")
            elif p.get("available"):
                self.update_info = p
                self.sidebar._draw_bottom()
                UpdateDialog(self, p)
            else:
                self.toast.show(f"You're up to date ({APP_VERSION})", "ok")
        elif kind == "art":
            self.art.loaded(*p)
            if not self._art_job:  # batch redraws while many images arrive
                self._art_job = self.root.after(250, self._art_redraw)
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

    # -- navigation
    def show_page(self, key, animate=True):
        if key == self.page:
            return
        for k, pg in self.pages.items():
            if k != key:
                pg.place_forget()
        pg = self.pages[key]
        self.page = key
        self.sidebar.set_active(key)
        pg.on_show()
        if animate:
            def step(t):
                pg.place(x=px(26) * (1 - t), y=0, relwidth=1, relheight=1)
            self.page_anim.run("page", 300, step, ease=ease_out_expo)
        else:
            pg.place(x=0, y=0, relwidth=1, relheight=1)

    def nav_badge(self, key):
        if key == "library" and self.games:
            return str(len(self.games))
        if key == "hidden" and self.excluded:
            return str(len(self.excluded))
        if key == "twitch" and not self.twitch.connected:
            return "!"
        return None

    def refresh_all(self):
        self.sidebar.draw()
        lib = self.pages["library"]
        lib.draw_card()
        lib.draw_chips()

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
        btn = self.pages["library"].scan_btn
        btn.set_loading(True)
        btn.set_text("Scanning…")
        self.pages["library"].draw_card()

    def finish_scan(self, found):
        auto = self.scanning == "auto"
        self.scanning = None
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
            lib = self.pages["library"]
            lib.apply_filter(animate=False)
            lib.draw_chips()
            self.sidebar.draw()
            new = len(keys - before)
            if new:
                self.toast.show(f"Found {new} new game{'s' if new != 1 else ''}", "ok")
            return
        self.games = found
        save_games(self.games)
        self.monitor.set_games(self.games, self.excluded_keys())
        lib = self.pages["library"]
        lib.scan_btn.set_loading(False)
        lib.scan_btn.set_text("Scan for games")
        lib.apply_filter()
        lib.draw_chips()
        self.sidebar.draw()
        new = len(keys - before)
        if self.check_setup_done():
            pass
        elif not self.games:
            self.toast.show("No games found - add one manually", "warn")
        elif new and before:
            self.toast.show(f"Found {new} new game{'s' if new != 1 else ''}", "ok")
        else:
            self.toast.show(f"{len(self.games)} games ready", "ok")
        if self.settings["detection"] and not self.monitor.active:
            self.monitor.start()

    def add_game_dialog(self):
        AddGameDialog(self)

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
        lib = self.pages["library"]
        lib.apply_filter()
        lib.draw_chips()
        self.sidebar.draw()
        self.toast.show(f"Added {name}", "ok")
        if self.settings["detection"] and not self.monitor.active:
            self.monitor.start()

    def hide_game(self, game):
        idx = self.games.index(game) if game in self.games else len(self.games)
        self.excluded.add(game.name)
        self.games = [g for g in self.games if g is not game]
        self.save_excluded()
        save_games(self.games)
        self.monitor.set_games(self.games, self.excluded_keys())
        lib = self.pages["library"]
        lib.apply_filter(animate=False)
        lib.draw_chips()
        self.sidebar.draw()

        def undo():
            self.excluded.discard(game.name)
            self.games.insert(min(idx, len(self.games)), game)
            self.save_excluded()
            save_games(self.games)
            self.monitor.set_games(self.games, self.excluded_keys())
            lib.apply_filter(animate=False)
            lib.draw_chips()
            self.sidebar.draw()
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
                    f"Couldn't start {game.name} - open it from its launcher", "error"))
        threading.Thread(target=work, daemon=True).start()

    def edit_profile(self, game):
        GameProfileDialog(self, game)

    def set_profile(self, game, profile):
        """Save (or with None, remove) the stream title/tags used when `game` launches."""
        k = name_key(game.name)
        if profile:
            self.profiles[k] = dict(profile, name=game.name)
        else:
            self.profiles.pop(k, None)
        save_profiles(self.profiles)
        self.pages["library"].list.redraw()
        self.toast.show(f"Profile saved for {game.name}" if profile else f"Profile cleared for {game.name}", "ok")

    def restore_game(self, name):
        self.excluded.discard(name)
        self.save_excluded()
        self.monitor.set_games(self.games, self.excluded_keys())
        self.sidebar.draw()
        self.toast.show(f"{name} restored - scan again to see it", "ok", action=("Scan now", lambda: (self.show_page("library"), self.scan())))

    # -- settings
    def set_setting(self, key, value):
        self.settings[key] = value
        write_json(SETTINGS_FILE, self.settings)
        if key == "live_only":
            if not value:
                self.live_wait = None
                self.pages["library"].draw_card()
            self.worker.wake()  # a change that was waiting goes out now (or waits, if turned on)

    def set_detection(self, on, quiet=False):
        self.set_setting("detection", on)
        self.sidebar.animate_toggle(on)
        if on:
            self.monitor.set_games(self.games, self.excluded_keys())
            self.monitor.start()
            if not quiet and not self.check_setup_done():
                self.toast.show("Game detection is on", "ok", ms=2200)
        else:
            self.monitor.stop()
            self.running_names = set()
            self.pages["library"].list.redraw()
            if not quiet:
                self.toast.show("Game detection is off", "info", ms=2200)
        self.pages["library"].draw_card()
        self.root.after(220, self.sidebar._draw_bottom)

    # -- twitch
    def refresh_current_category(self):
        def work():
            self.post("current_category", self.twitch.current_category())
        threading.Thread(target=work, daemon=True).start()

    def _art_redraw(self):
        self._art_job = None
        lib = self.pages["library"]
        if self.page == "library" and self.visible:
            for i in list(lib.list.drawn):
                lib.list.redraw_row(i)
            lib.draw_card()

    def setup_complete(self):
        return bool(self.twitch.connected and self.games and self.settings["detection"])

    def start_connect(self):
        """One click from anywhere: open the Twitch tab and start the sign-in."""
        self.show_page("twitch")
        tp = self.pages["twitch"]
        if not tp.device:
            tp.connect()

    def on_twitch_connected(self):
        """Signed in: bring the app back to the front and switch everything on."""
        self.show_window()
        self.art.forget_misses()
        self.refresh_all()
        self.refresh_current_category()
        if not self.settings["detection"]:
            self.set_detection(True, quiet=True)
        if not self.games and not self.scanning:
            self.scan()
        if self.monitor.current:
            self.worker.request(self.monitor.current, profile=self.profiles.get(name_key(self.monitor.current)))
        if not self.check_setup_done():
            self.toast.show(f"Connected as {self.twitch.login}", "ok")

    def check_setup_done(self):
        lib = self.pages["library"]
        lib.draw_card()
        if self.setup_complete() and not self.settings.get("setup_done"):
            self.set_setting("setup_done", True)
            self.toast.show("You're all set - your category now follows your game", "ok", ms=5000)
            lib.flash_card()
            return True
        return False

    # -- updates
    def on_update_click(self):
        if self.update_info and self.update_info.get("available"):
            UpdateDialog(self, self.update_info)
            return
        self.toast.show("Checking for updates…", "info", ms=1500)
        threading.Thread(target=lambda: self.post("update_manual", check_for_update(force=True)), daemon=True).start()

    # -- window / tray
    def tray_menu(self):
        on = self.settings["detection"]
        return [("Open Twitch Game Changer", "open", False), ("Game detection", "toggle", on), None, ("Quit", "quit", False)]

    def on_close(self):
        if self.tray_ok:
            self.root.withdraw()
            self.visible = False
            if not self.settings.get("tray_hint_shown"):
                self.tray.notify(APP_NAME, "Still running in the tray. Right-click the icon to quit.")
                self.set_setting("tray_hint_shown", True)
        else:
            self.root.iconify()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass
        self.visible = True

    def quit(self):
        self.closing = True
        self.monitor.stop()
        if self.tray_ok:
            self.tray.stop()
        self.root.after(50, self.root.destroy)


def main():
    sock = single_instance()
    if sock is None:
        return  # already running - we asked it to show itself
    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    global S, ICON
    try:
        S = max(1.0, root.winfo_fpixels("1i") / 96.0)
    except Exception:
        S = 1.0
    ICON = Icons()
    setup_fonts(root)
    app = App(root, sock or None)
    if STARTUP_MODE and app.tray_ok:
        app.visible = False
    else:
        root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()
