"""Stream title: saved before a profile changes it, put back when the game closes, or a fixed title."""
import os, sys, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_channel as T          # reuses its fake Twitch API (its own checks run first)
M, w, CH, SET = T.M, T.w, T.CH, T.SET
OW = {"title": "Road to Top 500"}


def go(game, force=True, profile=None, category=True):
    return w.process({"game": game, "force": force, "profile": profile, "category": category})


def fresh(title="Good morning"):
    T.reset(); CH["title"] = title; M.write_json(M.TITLE_FILE, {}); SET["fixed_title"] = ""


fresh()
assert go("Hades", profile=OW) == "done" and CH["title"] == "Road to Top 500"
go("Hades", force=False)                                    # alt-tab back: title stays
assert CH["title"] == "Road to Top 500"
assert go(None, force=False) == "done" and CH["title"] == "Good morning", CH
assert M.read_json(M.TITLE_FILE, {}) == {}

fresh()                                                     # Back to Just Chatting off: title still comes back
go("Hades", profile=OW); go(None, force=False, category=False)
assert CH["title"] == "Good morning" and CH["game_name"] == "Hades"

fresh()                                                     # you changed the title yourself mid-game: kept
go("Hades", profile=OW); CH["title"] = "my own"; go(None, force=False)
assert CH["title"] == "my own"

fresh()                                                     # fixed title wins, on every close
SET["fixed_title"] = "Chilling"
go("Hades", profile=OW); go(None, force=False)
assert CH["title"] == "Chilling"
go("Minecraft"); go(None, force=False)
assert CH["title"] == "Chilling"

fresh()                                                     # profile game -> game with no profile title
go("Hades", profile=OW); go("Minecraft")
assert CH["title"] == "Good morning"

fresh()                                                     # two profiles in a row: the first title is kept
go("Hades", profile=OW); go("Minecraft", profile={"title": "Building"}); go(None, force=False)
assert CH["title"] == "Good morning"

fresh()                                                     # no profile, no fixed title: title never touched
go("Hades"); n = len(T.PATCHES); go(None, force=False, category=False)
assert len(T.PATCHES) == n and CH["title"] == "Good morning"

fresh()                                                     # can't read the channel: never overwrite the title
T.API["read_fail"] = True
assert go("Hades", profile=OW) == "retry" and CH["title"] == "Good morning"
print("PASS test_title")
