"""Game monitor tests: which running game counts as "the" game (focus, 15 s delay, closing).
Fake processes and a fake clock - nothing real is inspected."""
import os, sys, tempfile
os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import TwitchGameChanger as M

PROCS = {}          # pid -> exe path
FG = {"pid": None}  # focused window's pid
M.list_pids = lambda: list(PROCS)
M.process_exe = lambda pid: PROCS.get(pid)
M.foreground_pid = lambda: FG["pid"]

events = []
mon = M.Monitor(lambda kind, p: events.append((kind, p)))
games = [M.Game("Elden Ring", ["Steam"], ["/g/elden"]), M.Game("Hades", ["Steam"], ["/g/hades"]),
         M.Game("Celeste", ["Steam"], ["/g/celeste"])]
mon.set_games(games, set())
OBS, ELDEN, HADES, CELESTE = 10, 20, 30, 40
EXE = {OBS: "/apps/obs64.exe", ELDEN: "/g/elden/eldenring.exe", HADES: "/g/hades/Hades.exe", CELESTE: "/g/celeste/Celeste.exe"}
clock = {"t": 1000.0}


def tick(sec=3.0):
    clock["t"] += sec
    mon._tick(False, now=clock["t"])
    return mon.current


def start(pid):
    PROCS[pid] = EXE[pid]


def close(pid):
    PROCS.pop(pid, None)


start(OBS); FG["pid"] = OBS
assert tick() is None

# one game: used immediately, even while OBS has focus
start(ELDEN)
assert tick() == "Elden Ring"

# a second game starts but you stay in OBS: keep the current game
start(HADES)
for _ in range(10):
    assert tick() == "Elden Ring"

# you focus Hades: nothing for 15 s, then switch
FG["pid"] = HADES
assert tick() == "Elden Ring"          # focus starts counting here (t0)
for _ in range(4):
    assert tick() == "Elden Ring"      # t0+3 .. t0+12
assert tick() == "Hades"               # t0+15
assert events[-1] == ("game", ("Hades", "Elden Ring"))

# brief alt-tab back to Elden Ring resets the clock ("in a row")
FG["pid"] = ELDEN
assert tick() == "Hades"
FG["pid"] = HADES
assert tick() == "Hades"
FG["pid"] = ELDEN
assert tick(3) == "Hades"              # clock starts again
FG["pid"] = OBS
assert tick(3) == "Hades"              # non-game window: keep current, and the clock resets
FG["pid"] = ELDEN
for _ in range(5):                     # t1 .. t1+12
    assert tick() == "Hades"
assert tick() == "Elden Ring"          # t1+15

# a non-game window for a long time never switches
FG["pid"] = OBS
for _ in range(20):
    assert tick() == "Elden Ring"

# current game closes while others run: pick the focused one...
start(CELESTE)
assert tick() == "Elden Ring"
FG["pid"] = HADES
close(ELDEN)
assert tick() == "Hades", mon.current

# ...otherwise the newest one
start(ELDEN)          # newest now
assert tick() == "Hades"
FG["pid"] = OBS
close(HADES)
assert tick() == "Elden Ring", mon.current   # Elden Ring started after Celeste

# last game closes: grace period, then nothing
close(ELDEN); close(CELESTE)
assert tick(3) == "Elden Ring"
assert tick(6) is None
assert events[-1] == ("game", (None, "Elden Ring"))

# real foreground_pid() exists and is safe to call on any OS
import importlib
R = importlib.reload(M)
assert R.foreground_pid() is None or isinstance(R.foreground_pid(), int)
print("ALL MONITOR TESTS PASSED")
