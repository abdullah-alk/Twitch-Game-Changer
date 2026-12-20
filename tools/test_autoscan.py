"""Hourly quiet rescan: the same scan as the button, but only when no game runs, at low priority, silently.
The app is a mock - no window, no real scan."""
import os, sys, tempfile, time, threading
from unittest import mock
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # APP_DIR is under APPDATA on Windows
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import TwitchGameChanger as M

G = lambda name, d, manual=False: M.Game(name, ["Other" if manual else "Steam"], [d], manual=manual)


def fake_app(games=(), hidden=()):
    app = mock.MagicMock()
    app.closing = False
    app.scanning = None
    app.games = list(games)
    app.running_names = set()
    app.monitor.current = None
    app.settings = dict(M.DEFAULT_SETTINGS)
    app.excluded_keys.return_value = {M.name_key(h) for h in hidden}
    app.AUTO_SCAN_EVERY, app.AUTO_SCAN_BUSY = M.App.AUTO_SCAN_EVERY, M.App.AUTO_SCAN_BUSY
    return app


assert M.App.AUTO_SCAN_EVERY == 3600

# ---- schedule: once an hour, but never while you're playing
app = fake_app()
M.App._auto_scan(app)
app.scan.assert_called_once_with(auto=True)
app.root.after.assert_called_with(3600 * 1000, app._auto_scan)
for busy in ({"monitor": "ELDEN RING"}, {"running": {"Hades"}}, {"scanning": "manual"}):
    app = fake_app()
    app.monitor.current = busy.get("monitor")
    app.running_names = busy.get("running", set())
    app.scanning = busy.get("scanning")
    M.App._auto_scan(app)
    app.scan.assert_not_called()
    app.root.after.assert_called_with(600 * 1000, app._auto_scan)    # look again in 10 minutes
app = fake_app(); app.closing = True
M.App._auto_scan(app)
app.scan.assert_not_called() and app.root.after.assert_not_called()

# ---- the scan thread drops to background priority (only for the quiet scan)
calls = []
with mock.patch.object(M, "background_priority", lambda: calls.append("low")), \
        mock.patch.object(M, "Scanner") as S:
    S.return_value.scan.return_value = []
    for auto in (True, False):
        app = fake_app()
        done = threading.Event()
        app.post.side_effect = lambda kind, p=None: done.set() if kind == "scan_done" else None
        M.App.scan(app, auto=auto)
        assert done.wait(2)
        assert app.scanning == ("auto" if auto else "manual")
        assert app._scan_busy_ui.called is (not auto)                 # the quiet scan shows nothing
assert calls == ["low"]
assert M.background_priority() in (True, False)

# you click Scan while a quiet scan runs: it becomes a normal, visible scan
app = fake_app(); app.scanning = "auto"
M.App.scan(app)
assert app.scanning == "manual" and app._scan_busy_ui.called

# ---- finishing a quiet scan
saved = []
M.save_games = lambda games: saved.append([g.name for g in games])
celeste, hades = G("Celeste", "/g/c"), G("Hades", "/g/h")
mine = G("My Game", "/m", manual=True)

# nothing changed: no file write, no monitor reset, no redraw, no toast
app = fake_app([celeste, hades, mine]); app.scanning = "auto"
M.App.finish_scan(app, [G("Celeste", "/g/c"), G("Hades", "/g/h")])
assert saved == [] and not app.monitor.set_games.called and not app.toast.show.called
assert app.scanning is None and app.games == [celeste, hades, mine]

# a new game: added quietly, one toast, no list animation
app = fake_app([celeste, mine]); app.scanning = "auto"
M.App.finish_scan(app, [G("Celeste", "/g/c"), G("Hades", "/g/h")])
assert [g.name for g in app.games] == ["Celeste", "Hades", "My Game"] and saved[-1] == ["Celeste", "Hades", "My Game"]
app.monitor.set_games.assert_called_once()
app.refresh.assert_called()                                         # the page gets the new list
app.toast.show.assert_called_once_with("Found 1 new game", "ok")
assert not app._scan_busy_ui.called                                 # never shows "Scanning…"

# the hourly scan is the same scan as the button: uninstalled games go, games you added stay
for mode in ("auto", "manual"):
    app = fake_app([celeste, hades, mine]); app.scanning = mode
    M.App.finish_scan(app, [G("Celeste", "/g/c")])
    assert [g.name for g in app.games] == ["Celeste", "My Game"], mode
# ...except a scan that found nothing at all, which is a failed scan: the hourly one keeps the list
app = fake_app([celeste, hades, mine]); app.scanning = "auto"
M.App.finish_scan(app, [])
assert [g.name for g in app.games] == ["Celeste", "Hades", "My Game"] and app.scanning is None

# a game you hid while the scan was running doesn't come back
app = fake_app([celeste], hidden=["Hades"]); app.scanning = "auto"
M.App.finish_scan(app, [G("Celeste", "/g/c"), G("Hades", "/g/h")])
assert [g.name for g in app.games] == ["Celeste"]
print("AUTO SCAN TESTS PASSED")
