"""Updater tests: only the real installer is offered, and it's verified before it runs.
A fake GitHub API and fake downloads - no real network calls."""
import os, sys, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # APP_DIR is under APPDATA on Windows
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


# ---- only an asset named exactly GameCueInstaller.exe is accepted
info = release(asset("Something.exe"), asset("GameCueInstaller.exe"), asset("SHA256SUMS.txt"))
assert info["available"] and info["url"] == "https://github.com/dl/GameCueInstaller.exe"
for bad in (asset("Something.exe"), asset("GameCueInstaller-portable.exe"),
            asset("gamecueinstaller.exe"), asset("GameCueInstaller.exe.zip"),
            asset("GameCueInstaller.exe", "http://github.com/dl/x.exe")):   # plain http
    info = release(bad, asset("SHA256SUMS.txt"))
    assert info["available"] and info["url"] is None, (bad, info)   # -> "use the release page"
info = release()
assert info["url"] is None and info["page"] == "https://github.com/r/9"
RELEASE.pop("html_url"); RELEASE["tag_name"] = "v9.0.1"
assert M.check_for_update(force=True)["page"] == M.RELEASES_URL     # release page button always works
assert release(asset("GameCueInstaller.exe"), tag=M.APP_VERSION) == {"available": False}
# the old app's higher-numbered releases are never offered as an update
assert release(asset(M.OLD_APP_ASSET), asset("SHA256SUMS.txt"), tag="2.0.2") == {"available": False}
print("INSTALLER ASSET TESTS PASSED")

# ---- the installer's SHA-256 is checked before it's run
import hashlib, io, urllib.error
INSTALLER = b"MZ fake installer " * 5000
GOOD = hashlib.sha256(INSTALLER).hexdigest()
FILES, OPENED = {}, []
EXE_URL, SUMS_URL = "https://github.com/dl/GameCueInstaller.exe", "https://github.com/dl/SHA256SUMS.txt"


class Resp(io.BytesIO):
    def __init__(self, data):
        super().__init__(data); self.headers = {"Content-Length": str(len(data))}


def fake_open(url, timeout):
    OPENED.append(url)
    if M.urllib.parse.urlsplit(url).scheme != "https":
        raise M.UpdateError("The download tried to leave HTTPS, so it was stopped.")
    v = FILES.get(url)
    if v is None:
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
    if isinstance(v, Exception):
        raise v
    return Resp(v)


real_open = M._open_url
M._open_url = fake_open
target = M.APP_DIR / "TwitchGameChangerInstaller_Update.exe"


def run(sums, sums_url=SUMS_URL, exe_url=EXE_URL):
    FILES.clear(); OPENED.clear()
    FILES[exe_url] = INSTALLER
    if sums is not None:
        FILES[SUMS_URL] = sums
    prog = []
    try:
        return M.download_update(exe_url, sums_url, prog.append), prog
    except M.UpdateError as e:
        return e, prog


# success (the workflow writes an uppercase hash and two spaces)
path, prog = run(f"{GOOD.upper()}  GameCueInstaller.exe\r\n".encode("ascii"))
assert path == str(target) and open(path, "rb").read() == INSTALLER and prog[-1] == 1.0
assert OPENED == [SUMS_URL, EXE_URL]
os.remove(path)

def failed(res, word):
    err, _ = res
    assert isinstance(err, M.UpdateError) and word in str(err), err
    assert not target.exists(), "a file that wasn't verified must be deleted"

# different checksum: downloaded, then deleted and never returned
failed(run(f"{'0' * 64}  GameCueInstaller.exe".encode()), "doesn't match")
assert OPENED == [SUMS_URL, EXE_URL]
# missing: no SHA256SUMS.txt asset, a 404, or no line for the installer -> the installer isn't even downloaded
failed(run(None, sums_url=None), "missing or broken"); assert OPENED == []
failed(run(None), "missing or broken"); assert OPENED == [SUMS_URL]
failed(run(f"{GOOD}  SomethingElse.exe".encode()), "missing or broken"); assert OPENED == [SUMS_URL]
# malformed
for bad in (b"", b"not a checksum file", f"{GOOD[:-1]}  GameCueInstaller.exe".encode(),
            f"{GOOD}zz  GameCueInstaller.exe".encode(), b"x" * 70000):
    failed(run(bad), "missing or broken")
# network drop mid-way leaves nothing behind
FILES.clear()
res = run(f"{GOOD}  GameCueInstaller.exe".encode())
FILES[EXE_URL] = OSError("connection reset")
assert not isinstance(res[0], M.UpdateError)
os.remove(res[0])
try:
    M.download_update(EXE_URL, SUMS_URL, lambda f: None); assert False
except M.UpdateError as e:
    assert "Download failed" in str(e) and not target.exists()
# HTTPS only
failed(run(f"{GOOD}  GameCueInstaller.exe".encode(), exe_url="http://github.com/dl/i.exe"), "HTTPS")
M._open_url = real_open
for u in ("http://github.com/x", "ftp://github.com/x", "", None):
    try:
        real_open(u, 1); assert False
    except M.UpdateError:
        pass
r = M._HttpsOnlyRedirect()
try:
    r.redirect_request(M.urllib.request.Request("https://github.com/a"), None, 302, "", {}, "http://evil.example/x.exe")
    assert False
except M.UpdateError:
    pass
assert r.redirect_request(M.urllib.request.Request("https://github.com/a"), None, 302, "", {},
                          "https://objects.githubusercontent.com/x").full_url.startswith("https://")
print("CHECKSUM TESTS PASSED")
