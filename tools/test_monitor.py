"""Game monitor tests: which running game counts as "the" game (focus, 15 s delay, closing).
Fake processes and a fake clock - nothing real is inspected."""
import os, sys, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # APP_DIR is under APPDATA on Windows
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import TwitchGameChanger as M

PROCS = {}          # pid -> exe path
FG = {"pid": None}  # focused window's pid
M.list_pids = lambda: list(PROCS)
M.process_exe = lambda pid: PROCS.get(pid)
M.foreground_pid = lambda: FG["pid"]
TITLES = {}         # pid -> visible window titles
TITLE_CALLS = []
def fake_titles(pids):
    TITLE_CALLS.append(set(pids))
    return {p: TITLES[p] for p in pids if p in TITLES}
M.window_titles = fake_titles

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
assert events[-1] == ("game", ("Elden Ring", None, True))      # launched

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
assert events[-1] == ("game", ("Hades", "Elden Ring", True))  # Hades' first turn counts as its launch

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
assert events[-1] == ("game", ("Elden Ring", "Hades", False))  # alt-tab back: not a launch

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
assert events[-1] == ("game", ("Hades", "Elden Ring", False))  # was already running

# ...otherwise the newest one
start(ELDEN)          # newest now
assert tick() == "Hades"
FG["pid"] = OBS
close(HADES)
assert tick() == "Elden Ring", mon.current   # Elden Ring started after Celeste
assert events[-1] == ("game", ("Elden Ring", "Hades", True))   # restarted since its last turn: a new launch

# last game closes: grace period, then nothing
close(ELDEN); close(CELESTE)
assert tick(3) == "Elden Ring"
assert tick(6) is None
assert events[-1] == ("game", (None, "Elden Ring", False))

# ---- Minecraft: Java Edition (javaw.exe / java.exe, recognised by its window title)
events.clear(); FG["pid"] = OBS
MC, LAUNCHER, SERVER, IDE, MC2 = 50, 51, 52, 53, 54
PROCS.update({MC: "/Users/me/.minecraft/runtime/java-runtime-gamma/bin/javaw.exe",
              LAUNCHER: "/Program Files/ATLauncher/jre/bin/javaw.exe",
              SERVER: "/Program Files/Java/jdk-21/bin/java.exe",
              IDE: "/Program Files/JetBrains/jbr/bin/java.exe"})
TITLES.update({LAUNCHER: ["ATLauncher"], SERVER: ["Minecraft server"], IDE: ["IntelliJ IDEA - Minecraft Mod"]})
assert tick() is None                           # no Minecraft window yet: java processes aren't a game
assert TITLE_CALLS[-1] == {MC, LAUNCHER, SERVER, IDE}
for _ in range(5):
    assert tick() is None                       # rechecked every tick while unmatched
TITLES[MC] = ["Minecraft* 1.20.1"]              # the game window appears long after the process started
assert tick() == "Minecraft"
assert TITLE_CALLS[-1] == {MC, LAUNCHER, SERVER, IDE}
assert tick() == "Minecraft" and TITLE_CALLS[-1] == {LAUNCHER, SERVER, IDE}   # matched one isn't rechecked
close(MC); tick(); tick(6)
assert mon.current is None
TITLES[LAUNCHER] = ["Minecraft Launcher"]
assert tick() is None                           # launchers and servers never count
# no Java processes left unmatched -> no window enumeration at all
close(LAUNCHER); close(SERVER); close(IDE)
n = len(TITLE_CALLS); tick(); tick()
assert len(TITLE_CALLS) == n
# reuse the library's Minecraft entry
mon.set_games(games + [M.Game("Minecraft", ["Other"], ["/g/mc"])], set())
PROCS[MC2] = "/java/bin/javaw.exe"; TITLES[MC2] = ["Minecraft 1.21.4 - Singleplayer"]
assert tick() == "Minecraft"
close(MC2); tick(); tick(6)
# hidden Minecraft is never detected (and its windows aren't even looked at)
mon.set_games(games, {M.name_key("Minecraft")})
PROCS[MC2] = "/java/bin/javaw.exe"
n = len(TITLE_CALLS)
for _ in range(3):
    assert tick() is None
assert len(TITLE_CALLS) == n
close(MC2)
print("MINECRAFT TESTS PASSED")

# real foreground_pid() exists and is safe to call on any OS
import importlib
R = importlib.reload(M)
assert R.foreground_pid() is None or isinstance(R.foreground_pid(), int)
assert R.window_titles({1, 2}) == {} or not R.IS_WIN
print("ALL MONITOR TESTS PASSED")
