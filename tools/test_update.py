"""Updater tests: only the real installer is offered, and it's verified before it runs.
A fake GitHub API and fake downloads - no real network calls."""
import os, sys, tempfile
os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import TwitchGameChanger as M

RELEASE = {}
M.http = lambda method, url, **kw: (200, RELEASE) if url == M.GITHUB_API_URL else (404, None)


def asset(name, url=None):
    return {"name": name, "browser_download_url": url or f"https://github.com/dl/{name}"}


def release(*assets, tag="v9.0.0"):
    RELEASE.clear()
    RELEASE.update({"tag_name": tag, "body": "notes", "html_url": "https://github.com/r/9", "assets": list(assets)})
    return M.check_for_update(force=True)


# ---- only an asset named exactly TwitchGameChangerInstaller.exe is accepted
info = release(asset("Something.exe"), asset("TwitchGameChangerInstaller.exe"), asset("SHA256SUMS.txt"))
assert info["available"] and info["url"] == "https://github.com/dl/TwitchGameChangerInstaller.exe"
for bad in (asset("Something.exe"), asset("TwitchGameChangerInstaller-portable.exe"),
            asset("twitchgamechangerinstaller.exe"), asset("TwitchGameChangerInstaller.exe.zip"),
            asset("TwitchGameChangerInstaller.exe", "http://github.com/dl/x.exe")):   # plain http
    info = release(bad, asset("SHA256SUMS.txt"))
    assert info["available"] and info["url"] is None, (bad, info)   # -> "use the release page"
info = release()
assert info["url"] is None and info["page"] == "https://github.com/r/9"
RELEASE.pop("html_url"); RELEASE["tag_name"] = "v9.0.1"
assert M.check_for_update(force=True)["page"] == M.RELEASES_URL     # release page button always works
assert release(asset("TwitchGameChangerInstaller.exe"), tag=M.APP_VERSION) == {"available": False}
print("INSTALLER ASSET TESTS PASSED")
