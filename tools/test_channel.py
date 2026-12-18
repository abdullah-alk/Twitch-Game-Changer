"""Channel update tests: manual category protection, game profiles, live-only mode and VOD markers.
A fake Twitch API that remembers the channel - no real network calls."""
import os, sys, tempfile, threading, time
from unittest import mock
os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import TwitchGameChanger as M

CATS = {"ELDEN RING": "er", "Hades": "hd", "Art": "art", "Minecraft": "mc"}
CH = {}
API = {"read_fail": False, "patch_fail": False}
PATCHES = []
STREAM = {"live": False, "fail": False, "calls": 0}
MARKERS, MARKER = [], {"status": 200}


def reset(game_id="509658", name="Just Chatting"):
    CH.clear(); CH.update(game_id=game_id, game_name=name, title="old title", tags=["Old"])
    PATCHES.clear()
    API.update(read_fail=False, patch_fail=False)


def fake_http(method, url, params=None, data=None, json_body=None, headers=None, timeout=10):
    path = url.split("?")[0]
    if path.endswith("/helix/games"):
        n = params.get("name")
        return 200, {"data": [{"id": CATS[n], "name": n}] if n in CATS else []}
    if path.endswith("/helix/search/categories"):
        return 200, {"data": []}
    if path.endswith("/helix/streams") and method == "GET":
        STREAM["calls"] += 1
        assert params == {"user_id": "42"}
        if STREAM["fail"]:
            return 0, None
        return 200, {"data": [{"type": "live", "user_id": "42"}] if STREAM["live"] else []}
    if path.endswith("/helix/streams/markers") and method == "POST":
        MARKERS.append(json_body)
        return MARKER["status"], ({"data": [{"id": "m1"}]} if MARKER["status"] == 200 else {"message": "x"})
    if path.endswith("/helix/channels") and method == "GET":
        return (0, None) if API["read_fail"] else (200, {"data": [dict(CH)]})
    if path.endswith("/helix/channels") and method == "PATCH":
        if API["patch_fail"]:
            return 0, None
        PATCHES.append(dict(json_body))
        CH["game_id"] = json_body["game_id"]
        CH["game_name"] = next((k for k, v in CATS.items() if v == json_body["game_id"]),
                               "Just Chatting" if json_body["game_id"] == M.JUST_CHATTING[0] else "?")
        CH.update({k: v for k, v in json_body.items() if k in ("title", "tags")})
        return 204, None
    return 404, None


M.http = fake_http
t = M.Twitch()
t.access, t.refresh_token, t.user_id, t.validated_at = "acc", "ref", "42", time.time()
posts = []
SET = {"live_only": False}
w = M.CategoryWorker(t, lambda kind, p=None: posts.append((kind, p)), settings=lambda: SET, start=False)


def run(game, force=True):
    posts.clear()
    return w.process({"game": game, "force": force})


def kinds():
    return [k for k, _ in posts]


# ---- 6. manual category protection
reset()
assert run("ELDEN RING", force=True) == "done" and CH["game_id"] == "er" and t.app_set_id == "er"
# game closes, category is still what the app set -> Just Chatting
assert run(None, force=False) == "done" and CH["game_id"] == M.JUST_CHATTING[0]
# you change it by hand while playing -> closing the game leaves it alone
run("ELDEN RING", force=True)
CH.update(game_id="art", game_name="Art"); PATCHES.clear()
assert run(None, force=False) == "done" and PATCHES == [] and CH["game_id"] == "art"
assert ("category_kept", ("Art", None)) in posts
# alt-tab between games that were already running: protected the same way
reset(); run("ELDEN RING"); run("Hades")
assert run("ELDEN RING", force=False) == "done" and CH["game_id"] == "er"     # untouched -> follows you
CH.update(game_id="art", game_name="Art"); PATCHES.clear()
assert run("Hades", force=False) == "done" and PATCHES == [] and CH["game_id"] == "art"
# a fresh launch still sets the category, manual or not
assert run("Hades", force=True) == "done" and CH["game_id"] == "hd"
# category can't be read -> nothing changes, and it's retried
API["read_fail"] = True; PATCHES.clear()
assert run(None, force=False) == "retry" and PATCHES == []
API["read_fail"] = False
# ...and that retry is dropped when a new game starts (real worker thread)
reset(); run("ELDEN RING")
API["read_fail"] = True; PATCHES.clear()
tw = M.CategoryWorker(t, lambda *a: None)
tw.RETRY = 0.2
tw.request(None, force=False)
time.sleep(0.5)
assert PATCHES == []
tw.request("Hades", force=True)
time.sleep(0.3)
API["read_fail"] = False
time.sleep(1.0)
assert [p["game_id"] for p in PATCHES] == ["hd"], PATCHES   # no late "Just Chatting" from the old retry

# ---- the app sends the right kind of request
app = mock.MagicMock()
app.settings = dict(M.DEFAULT_SETTINGS)
app.twitch.connected = True
app.profiles = {}
M.App.handle(app, "game", ("Hades", None, True))
app.worker.request.assert_called_with("Hades", force=True, profile=None)
M.App.handle(app, "game", ("ELDEN RING", "Hades", False))
app.worker.request.assert_called_with("ELDEN RING", force=False, profile=None)
M.App.handle(app, "game", (None, "ELDEN RING", False))
app.worker.request.assert_called_with(None, force=False)
app.worker.request.reset_mock(); app.settings["back_to_chatting"] = False
M.App.handle(app, "game", (None, "ELDEN RING", False))
app.worker.request.assert_not_called()
print("MANUAL CATEGORY TESTS PASSED")

# ---- 7. game profiles
V = M.validate_profile
assert V("", "") == (None, None)                                   # nothing filled in = no profile
assert V("  Chill run  ", "") == ({"title": "Chill run"}, None)     # empty tags are left out
assert V("", "English, #FPS,english , Chill") == ({"tags": ["English", "FPS", "Chill"]}, None)
assert V("x" * 140, "")[1] is None and "140" in V("x" * 141, "")[1]
assert "spaces" in V("", "No Backseat")[1]
assert "letters and numbers" in V("", "no-backseat")[1]
assert "25" in V("", "a" * 26)[1] and V("", "a" * 25)[1] is None
assert "10 tags" in V("", ",".join(f"t{i}" for i in range(11)))[1]
assert V("", "\u0639\u0631\u0628\u064a")[1] is None                         # non-English letters are fine

# only filled-in fields are sent; no profile -> title and tags never touched
reset(); run("ELDEN RING")
assert PATCHES[-1] == {"game_id": "er"} and CH["title"] == "old title" and CH["tags"] == ["Old"]
w.process({"game": "Hades", "force": True, "profile": {"title": "Hades runs", "name": "Hades"}})
assert PATCHES[-1] == {"game_id": "hd", "title": "Hades runs"} and CH["tags"] == ["Old"]
w.process({"game": "ELDEN RING", "force": True, "profile": {"tags": ["Souls", "Blind"]}})
assert PATCHES[-1] == {"game_id": "er", "tags": ["Souls", "Blind"]} and CH["title"] == "Hades runs"
w.process({"game": "Hades", "force": True, "profile": {"title": "   ", "tags": []}})
assert PATCHES[-1] == {"game_id": "hd"}                               # blanks are never sent
# closing the game doesn't restore the old title/tags
run(None, force=False)
assert PATCHES[-1] == {"game_id": M.JUST_CHATTING[0]} and CH["title"] == "Hades runs"

# profile goes with a launch only, never with an alt-tab
app.worker.request.reset_mock()
app.profiles = {M.name_key("Hades"): {"name": "Hades", "title": "Hades runs"}}
M.App.handle(app, "game", ("Hades", None, True))
app.worker.request.assert_called_with("Hades", force=True, profile={"name": "Hades", "title": "Hades runs"})
M.App.handle(app, "game", ("Hades", "ELDEN RING", False))
app.worker.request.assert_called_with("Hades", force=False, profile=None)

# profiles are kept in their own file and survive a rescan that rebuilds the game list
real = mock.MagicMock()
real.profiles = {}
real.pages = {"library": mock.MagicMock()}
M.App.set_profile(real, M.Game("Hades", ["Steam"], ["/g/hades"]), {"title": "Hades runs", "tags": ["Roguelike"]})
M.App.set_profile(real, M.Game("Celeste", ["Steam"], ["/g/celeste"]), {"title": "gone soon"})
M.App.set_profile(real, M.Game("Celeste", ["Steam"], ["/g/celeste"]), None)          # Clear profile
assert set(M.load_profiles()) == {"hades"}
scan = mock.MagicMock()
scan.games = [M.Game("Hades", ["Steam"], ["/g/hades"], manual=False), M.Game("Mine", ["Other"], ["/m"], manual=True)]
scan.profiles = M.load_profiles()
scan.settings = dict(M.DEFAULT_SETTINGS)
scan.excluded_keys.return_value = set()
found = [M.Game("HADES", ["Epic Games"], ["/e/hades"])]             # new objects, even a different spelling
M.App.finish_scan(scan, found)
assert [g.name for g in scan.games] == ["HADES", "Mine"]
assert M.load_profiles() == scan.profiles == {"hades": {"name": "Hades", "title": "Hades runs", "tags": ["Roguelike"]}}
assert scan.profiles.get(M.name_key(scan.games[0].name))["title"] == "Hades runs"
# a broken profiles file never breaks the app
open(M.PROFILES_FILE, "w").write("{not json")
assert M.load_profiles() == {}
import json
json.dump({"version": 1, "profiles": {"x": {"title": "y" * 500}, "ok": {"tags": ["A"]}, "bad": "str"}}, open(M.PROFILES_FILE, "w"))
assert M.load_profiles() == {"ok": {"name": "ok", "tags": ["A"]}}
print("PROFILE TESTS PASSED")

# ---- 8. only switch while I'm live
reset(); STREAM.update(live=False, fail=False, calls=0)
assert run("ELDEN RING") == "done" and STREAM["calls"] == 0          # setting OFF: works as before, no live checks
SET["live_only"] = True; PATCHES.clear()
assert run("Hades") == "wait_live" and PATCHES == [] and ("live_wait", "offline") in posts
assert run(None, force=False) == "wait_live" and PATCHES == []      # closing a game changes nothing either
STREAM["fail"] = True
assert run("Hades") == "wait_live" and PATCHES == [] and ("live_wait", "unknown") in posts   # unknown = change nothing
STREAM.update(fail=False, live=True)
assert w.process({"game": "Hades", "force": True, "profile": {"title": "live!"}}) == "done"
assert PATCHES == [{"game_id": "hd", "title": "live!"}] and ("live_wait", None) in posts

# going live with a game already running: applied (with its profile) on the next check
reset(); STREAM.update(live=False, calls=0)
lw_posts = []
lw = M.CategoryWorker(t, lambda k, p=None: lw_posts.append((k, p)), settings=lambda: SET)
lw.LIVE_POLL = 0.3
lw.request("ELDEN RING", force=True, profile={"tags": ["Souls"]})
time.sleep(1.0)
assert PATCHES == [] and 2 <= STREAM["calls"] <= 5, STREAM               # polls, roughly every LIVE_POLL
STREAM["live"] = True
time.sleep(0.6)
assert PATCHES == [{"game_id": "er", "tags": ["Souls"]}], PATCHES
n = STREAM["calls"]; time.sleep(0.7)
assert STREAM["calls"] == n                                            # nothing waiting -> no more polling

# launches that waited while offline aren't lost when you alt-tab between games
reset(); STREAM.update(live=False); t.app_set_id = None
lw.request("ELDEN RING", force=True, profile={"title": "souls"})
time.sleep(0.1)
lw.request("Hades", force=True)
time.sleep(0.1)
lw.request("ELDEN RING", force=False)        # alt-tab back: still its first real launch
STREAM["live"] = True
time.sleep(0.6)
assert PATCHES == [{"game_id": "er", "title": "souls"}], PATCHES
lw.request("Hades", force=False)             # Hades' launch never went out either -> set now
time.sleep(0.3)
assert PATCHES[-1] == {"game_id": "hd"}, PATCHES
lw.request("ELDEN RING", force=False)        # a real alt-tab now: protected, profile not re-applied
time.sleep(0.3)
assert PATCHES[-1] == {"game_id": "er"}, PATCHES

# turning the setting off releases a waiting change right away
reset(); STREAM.update(live=False)
lw.LIVE_POLL = 30
lw.request("Hades", force=True)
time.sleep(0.3)
assert PATCHES == []
SET["live_only"] = False; lw.wake()
time.sleep(0.3)
assert PATCHES == [{"game_id": "hd"}], PATCHES
print("LIVE-ONLY TESTS PASSED")

# the setting is OFF by default, and changing it wakes up a waiting change
assert M.DEFAULT_SETTINGS["live_only"] is False
app.worker.wake.reset_mock()
with mock.patch.object(M, "write_json"):
    M.App.set_setting(app, "live_only", False)
app.worker.wake.assert_called_once()
assert app.live_wait is None
print("LIVE-ONLY SETTING TESTS PASSED")

# ---- 9. VOD markers
SET.update(live_only=False, markers=True); STREAM.update(live=True, fail=False)
reset(); MARKERS.clear(); MARKER["status"] = 200
assert run("ELDEN RING") == "done"
assert MARKERS == [{"user_id": "42", "description": "Now playing: ELDEN RING"}]
assert run("ELDEN RING") == "done" and len(MARKERS) == 1          # category didn't really change -> no marker
assert run(None, force=False) == "done" and MARKERS[-1]["description"] == "Just Chatting"
long_name = "A" * 200
CATS[long_name] = "long"
run(long_name)
assert len(MARKERS[-1]["description"]) == 140 and MARKERS[-1]["description"].startswith("Now playing: AAA")
# markers fail when offline / VODs are off / anything else: never an error, never affects the category
for status in (404, 400, 401, 403, 500, 0):
    reset(); MARKERS.clear(); MARKER["status"] = status
    assert run("Hades") == "done" and CH["game_id"] == "hd" and len(MARKERS) == 1   # tried once, not retried
    assert ("category", (True, "Hades", "Hades")) in posts
    assert not any(k == "category" and not p[0] for k, p in posts), posts
    assert not any(k == "toast" for k, p in posts)
M.Twitch._api_real = M.Twitch._api
def boom(self, method, url, **kw):
    if "markers" in url:
        raise RuntimeError("network exploded")
    return M.Twitch._api_real(self, method, url, **kw)
M.Twitch._api = boom
reset()
assert run("ELDEN RING") == "done" and CH["game_id"] == "er"           # even an exception is swallowed
M.Twitch._api = M.Twitch._api_real
MARKER["status"] = 200
# no duplicate from a retry: the PATCH went through but its reply was lost
reset(); MARKERS.clear()
API["patch_fail"] = True
assert run("Hades") == "retry" and MARKERS == []
API["patch_fail"] = False
CH.update(game_id="hd", game_name="Hades")                             # ...because Twitch did apply it
assert run("Hades") == "done" and MARKERS == []
# channel can't be read before a launch: the category is still set, but no marker (can't tell if it changed)
reset(); MARKERS.clear(); API["read_fail"] = True
assert run("ELDEN RING") == "done" and CH["game_id"] == "er" and MARKERS == []
API["read_fail"] = False
# setting off -> no markers, and no extra read before a launch
SET["markers"] = False; reset(); MARKERS.clear()
assert run("Hades") == "done" and MARKERS == []
assert M.DEFAULT_SETTINGS["markers"] is True
# live-only + markers: the marker comes with the change once you're live
SET.update(markers=True, live_only=True); STREAM["live"] = False; reset(); MARKERS.clear()
assert run("Hades") == "wait_live" and MARKERS == []
STREAM["live"] = True
assert run("Hades") == "done" and [m["description"] for m in MARKERS] == ["Now playing: Hades"]
print("MARKER TESTS PASSED")
