"""Play button: each game starts through its own launcher, and only known links / the game's own exes run.
Fake launcher files and a fake opener - nothing is ever started."""
import os, sys, json, tempfile
from unittest import mock
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # APP_DIR is under APPDATA on Windows
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import TwitchGameChanger as M

T = tempfile.mkdtemp()


def mk(*p):
    path = os.path.join(T, *p); os.makedirs(path, exist_ok=True); return path


def touch(path, size=10):
    os.makedirs(os.path.dirname(path), exist_ok=True); open(path, "wb").write(b"x" * size); return path


os.environ["PROGRAMDATA"] = mk("ProgramData")
opened = []


def opener(target, args="", cwd=None):
    opened.append((target, args, cwd))


def launch(game, fail=()):
    opened.clear()
    def op(target, args="", cwd=None):
        if any(f in target for f in fail):
            raise OSError("no handler")
        opener(target, args, cwd)
    return M.launch_game(game, opener=op)


# Steam: via steam://rungameid/<appid>
lib = mk("Steam", "steamapps")
open(os.path.join(lib, "appmanifest_1145360.acf"), "w").write('"AppState"\n{\n "appid" "1145360"\n "installdir" "Hades"\n}')
hades = M.Game("Hades", ["Steam"], [mk("Steam", "steamapps", "common", "Hades")])
assert launch(hades) and opened == [("steam://rungameid/1145360", "", None)]

# Epic: launcher link from the manifest that owns the install folder
fn_dir = mk("Epic", "Fortnite")
man = mk("ProgramData", "Epic", "EpicGamesLauncher", "Data", "Manifests")
json.dump({"InstallLocation": fn_dir, "AppName": "Fortnite", "CatalogNamespace": "fn", "CatalogItemId": "4fe7"},
          open(os.path.join(man, "a.item"), "w"))
fortnite = M.Game("Fortnite", ["Epic Games"], [fn_dir])
assert launch(fortnite) and opened[0][0] == "com.epicgames.launcher://apps/fn%3A4fe7%3AFortnite?action=launch&silent=true"

# Riot: the Riot Client with the right product
rc = touch(os.path.join(mk("Riot Games", "Riot Client"), "RiotClientServices.exe"))
json.dump({"rc_default": rc}, open(os.path.join(mk("ProgramData", "Riot Games"), "RiotClientInstalls.json"), "w"))
val = M.Game("VALORANT", ["Riot Games"], [mk("Riot Games", "VALORANT", "live")])
assert launch(val) and opened == [(os.path.normpath(rc), "--launch-product=valorant --launch-patchline=live", os.path.dirname(rc))]

# Xbox / PC Game Pass: gamelaunchhelper.exe in the Content folder
content = mk("XboxGames", "Forza", "Content")
helper = touch(os.path.join(content, "gamelaunchhelper.exe"))
touch(os.path.join(content, "ForzaHorizon5.exe"), 5_000_000)
forza = M.Game("Forza Horizon 5", ["Xbox"], [content])
assert launch(forza) and opened[0][0] == helper

# anything else: the game's main exe, started in its own folder
gdir = mk("Games", "Celeste")
main = touch(os.path.join(gdir, "Celeste.exe"), 3_000_000)
touch(os.path.join(gdir, "UnityCrashHandler64.exe"), 9_000_000)   # never the crash handler
celeste = M.Game("Celeste", ["Other"], [gdir], manual=True)
assert launch(celeste) and opened == [(main, "", gdir)]

# a launcher that isn't installed / refuses: fall back to the next way
assert launch(M.Game("Hades", ["Steam"], hades.dirs + [gdir]), fail=("steam://",)) and opened[0][0] == main

# nothing to start -> False, nothing opened
assert not launch(M.Game("Ghost", ["Steam"], [mk("Empty")])) and opened == []

# safety: an exe outside the game's folders, or an unknown link, is never run
with mock.patch.object(M, "launch_candidates", lambda g: iter([("exe", touch(os.path.join(mk("Elsewhere"), "evil.exe")), ""),
                                                                ("uri", "file:///C:/evil.exe"),
                                                                ("uri", "javascript:alert(1)")])):
    assert not launch(celeste) and opened == []
assert all(s.endswith(("/rungameid/", "/apps/", "/launch/")) for s in M.LAUNCH_SCHEMES)
# no opener on other OSes
assert M.launch_game(celeste) is False or M.IS_WIN

# ---- the app: already-running games aren't started again; failures say so
app = mock.MagicMock(); app.running_names = {"Hades"}
M.App.play_game(app, hades)
app.toast.show.assert_called_once_with("Hades is already running", "info")
import threading
app = mock.MagicMock(); app.running_names = set()
done = threading.Event()
app.post.side_effect = lambda kind, p=None: (p(), done.set())
with mock.patch.object(M, "launch_game", lambda g: False):
    M.App.play_game(app, celeste)
    assert done.wait(2)
assert app.toast.show.call_args_list[-1][0] == ("Couldn't start Celeste, open it from its launcher", "error")
print("LAUNCH TESTS PASSED")
