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
w = M.CategoryWorker(t, lambda kind, p=None: posts.append((kind, p)), start=False)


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
M.App.handle(app, "game", ("Hades", None, True))
app.worker.request.assert_called_with("Hades", force=True)
M.App.handle(app, "game", ("ELDEN RING", "Hades", False))
app.worker.request.assert_called_with("ELDEN RING", force=False)
M.App.handle(app, "game", (None, "ELDEN RING", False))
app.worker.request.assert_called_with(None, force=False)
app.worker.request.reset_mock(); app.settings["back_to_chatting"] = False
M.App.handle(app, "game", (None, "ELDEN RING", False))
app.worker.request.assert_not_called()
print("MANUAL CATEGORY TESTS PASSED")
