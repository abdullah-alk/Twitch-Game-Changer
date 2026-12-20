"""Game art: where icons and covers come from, and in what order. Fake files, fake Steam store,
fake imaging - nothing is downloaded or drawn."""
import os, sys, tempfile, json, time
from unittest import mock
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # APP_DIR is under APPDATA on Windows
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import TwitchGameChanger as M

T = tempfile.mkdtemp()


def mk(*p):
    path = os.path.join(T, *p); os.makedirs(path, exist_ok=True); return path


def touch(path, size=10):
    os.makedirs(os.path.dirname(path), exist_ok=True); open(path, "wb").write(b"x" * size); return path


# ---- icons: best source first
gdir = mk("Games", "Hollow Knight")
launch = touch(os.path.join(gdir, "hollow_knight.exe"), 1000)
named = touch(os.path.join(gdir, "HollowKnight.exe"), 2000)
touch(os.path.join(gdir, "UnityCrashHandler64.exe"), 9_000_000)
deep = touch(os.path.join(gdir, "bin", "x64", "hk_main.exe"), 50_000_000)
ico = touch(os.path.join(gdir, "goggame-1308320804.ico"))
other_ico = touch(os.path.join(gdir, "aaa.ico"))
ran = touch(os.path.join(gdir, "bin", "hk_real.exe"))
g = M.Game("Hollow Knight", ["GOG"], [gdir], [launch])
src = M.icon_sources(g, seen_exe=ran)
assert src[0] == ran                       # the exe it was really seen running from
assert src[1] == launch                    # the launcher's own exe for it
assert named in src[:3]                    # an exe named like the game
assert src.index(named) < src.index(ico)
# no exe named like the game: the folder's biggest real exe is the main-exe guess, before .ico files
g2dir = mk("Games", "Odd")
odd = touch(os.path.join(g2dir, "bin", "x64", "engine_main.exe"), 50_000_000)
touch(os.path.join(g2dir, "tool.exe"), 1000)
oico = touch(os.path.join(g2dir, "game.ico"))
s2 = M.icon_sources(M.Game("Some Odd Game", ["Other"], [g2dir], [launch]))
assert s2[0] == launch and s2.index(odd) < s2.index(oico), s2
assert src.index(ico) < src.index(other_ico)              # GOG's own .ico before other .ico files
assert not any("CrashHandler" in s for s in src)
assert M.icon_sources(M.Game("Nothing", [], [mk("Empty")])) == []

# Xbox: logo images from MicrosoftGame.config, biggest first, any scale suffix
content = mk("XboxGames", "Halo", "Content")
open(os.path.join(content, "MicrosoftGame.config"), "w", encoding="utf-16").write(
    '<Game><ShellVisuals DefaultDisplayName="Halo" Square150x150Logo="Assets\\Logo150.png" '
    'StoreLogo="Assets\\StoreLogo.png" /></Game>')
big = touch(os.path.join(content, "Assets", "Logo150.scale-200.png"), 900)
small = touch(os.path.join(content, "Assets", "Logo150.scale-100.png"), 300)
store = touch(os.path.join(content, "Assets", "StoreLogo.png"), 100)
logos = M._xbox_logos(content)
assert logos == [big, small, store], logos

# ---- covers: your own Steam art first, then Steam's cache, CDN, Twitch
steam = mk("Steam")
M.steam_root = lambda: steam
lib = mk("Steam", "steamapps")
open(os.path.join(lib, "appmanifest_367520.acf"), "w").write('"AppState"\n{\n "appid" "367520"\n "installdir" "Hollow Knight"\n}')
sg = M.Game("Hollow Knight", ["Steam"], [mk("Steam", "steamapps", "common", "Hollow Knight")])
custom = touch(os.path.join(steam, "userdata", "123", "config", "grid", "367520p.png"))
newcache = touch(os.path.join(steam, "appcache", "librarycache", "367520", "ab12", "library_600x900.jpg"))
cs = M.cover_sources(sg)
assert cs[0] == ("file", custom)
assert ("file", newcache) in cs
assert [k for k, _ in cs].index("url") > [v for _, v in cs].index(newcache)
assert ("twitch", None) in cs and ("steam_search", None) not in cs     # Steam game: no store search needed
eg = M.Game("Hades", ["Epic Games"], [mk("Epic", "Hades")])
assert M.cover_sources(eg) == [("twitch", None), ("steam_search", None)]

# Steam store search: exact (or edition) matches only, never a sequel
STORE = {}
M.http = lambda method, url, params=None, **kw: (200, {"items": STORE.get(params["term"], [])}) \
    if url.startswith("https://store.steampowered.com/api/storesearch/") else (404, None)
STORE["Hades"] = [{"id": 1145350, "name": "Hades II"}, {"id": 1145360, "name": "Hades"}]
STORE["Portal 2"] = [{"id": 400, "name": "Portal"}]
STORE["Elden Ring Deluxe Edition"] = [{"id": 1245620, "name": "ELDEN RING"}]
assert M.steam_store_appid("Hades") == "1145360"
assert M.steam_store_appid("Portal 2") is None
assert M.steam_store_appid("Elden Ring Deluxe Edition") == "1245620"
assert M.steam_store_appid("Unknown Indie") is None

# the cover worker walks the sources until one works
os.makedirs(M.ART_DIR, exist_ok=True)
tw = mock.MagicMock(); tw.box_art.return_value = None; tw.connected = False
store_ = M.ArtStore(tw, lambda *a: None, 30, 150, 200)
img = mock.MagicMock(); img.fit_png.return_value = True
fetched = []
with mock.patch.object(M, "download", lambda url, dst, **kw: fetched.append(url) or "1145360" in url):
    assert store_._make_cover(img, eg, "hades")
assert fetched and "1145360" in fetched[0]                 # Epic game, cover found through the Steam store
fetched.clear()
with mock.patch.object(M, "download", lambda url, dst, **kw: fetched.append(url) or False):
    assert not store_._make_cover(img, M.Game("Unknown Indie", ["GOG"], [mk("x")]), "u")
assert fetched == []                                       # nothing matched: nothing downloaded
img.fit_png.side_effect = lambda s, d, w, h: s == custom
assert store_._make_cover(img, sg, "hk")                    # your custom Steam art wins

# seeing a game run from an exe retries a missing icon with that exe
store_.index["icon:hollowknight"] = {"ok": False, "t": time.time(), "v": M.ArtStore.VERSION}
store_.request = mock.MagicMock()
store_.note_exe(g, ran)
store_.request.assert_called_once_with("icon", g)
store_.request.reset_mock(); store_.note_exe(g, ran)
store_.request.assert_not_called()                          # same exe again: nothing to do

# older art is made again (cache version), and its files are cleaned up
assert str(store_.path("icon", "x")).endswith(f"_v{M.ArtStore.VERSION}.png")
old = touch(os.path.join(M.ART_DIR, "icon_hades_30.png")); keep = touch(str(store_.path("icon", "hades")))
store_._clean_old()
assert not os.path.exists(old) and os.path.exists(keep)
print("ART TESTS PASSED")
