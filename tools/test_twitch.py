import os, sys, threading, tempfile
os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import TwitchGameChanger as M
calls = []
state = {"token_valid": True, "refresh_ok": True, "client_id": M.Twitch.CLIENT_ID, "scopes": ["channel:manage:broadcast"], "device_reply": None}
def fake_http(method, url, params=None, data=None, json_body=None, headers=None, timeout=10):
    calls.append((method, url.split("?")[0], params, data, json_body))
    if url.endswith("/oauth2/device"): return 200, {"device_code": "dc", "user_code": "ABCDWXYZ", "interval": 0, "expires_in": 120,
                                                    "verification_uri": state.get("vuri", "https://www.twitch.tv/activate?public=true&device-code=ABCDWXYZ")}
    if url.endswith("/oauth2/token"):
        if data["grant_type"].endswith("device_code"):
            if state["device_reply"]: return state["device_reply"]
            n = sum(1 for c in calls if c[1].endswith("/token"))
            return (400, {"message": "authorization_pending"}) if n < 2 else (200, {"access_token": "acc1", "refresh_token": "ref1", "expires_in": 14000})
        return (200, {"access_token": "acc2", "refresh_token": "ref2", "expires_in": 14000}) if state["refresh_ok"] else (400, {"message": "Invalid refresh token"})
    if url.endswith("/oauth2/validate"):
        return (200, {"client_id": state["client_id"], "scopes": state["scopes"], "user_id": "42", "login": "streamer", "expires_in": 13000}) if state["token_valid"] else (401, None)
    if "/helix/games" in url:
        return 200, {"data": [{"id": "1", "name": "VALORANT"}]} if params["name"] == "VALORANT" else {"data": []}
    if "/helix/search/categories" in url:
        if params["query"] == "Counter-Strike": return 200, {"data": [{"id": "9", "name": "Counter-Strike Sharpshooter"}, {"id": "32399", "name": "Counter-Strike"}]}
        if params["query"] == "My Weird Indie": return 200, {"data": []}
        return 200, {"data": [{"id": "5", "name": params["query"] + " Remastered"}]}
    if "/helix/channels" in url and method == "PATCH":
        if headers["Authorization"] == "Bearer acc1" and state.get("expire_once"):
            state["expire_once"] = False; return 401, None
        return 204, None
    return 404, None
M.http = fake_http
t = M.Twitch()
assert not t.connected
# token from another app / without our permission is refused and nothing is saved
state["client_id"] = "someone-else"
d, err = t.start_device_flow(); assert err is None and "device-code=ABCDWXYZ" in d["verification_uri"]
assert t.poll_device_flow(d, threading.Event()) == (False, "wrong_token") and not t.connected
state["client_id"] = M.Twitch.CLIENT_ID; state["scopes"] = ["user:read:email"]; calls.clear()
assert t.poll_device_flow(d, threading.Event()) == (False, "wrong_token") and not t.connected
state["scopes"] = ["channel:manage:broadcast"]
# declined / expired give clear reasons
state["device_reply"] = (400, {"message": "authorization_declined"}); assert t.poll_device_flow(d, threading.Event()) == (False, "denied")
state["device_reply"] = (400, {"message": "invalid device code"}); assert t.poll_device_flow(d, threading.Event()) == (False, "expired")
ev = threading.Event(); ev.set(); assert t.poll_device_flow(d, ev) == (False, "cancelled")
state["device_reply"] = None; calls.clear()
# a non-Twitch activation link is never opened
state["vuri"] = "https://evil.example/activate"; d2, _ = t.start_device_flow(); assert d2["verification_uri"] == "https://www.twitch.tv/activate"
state.pop("vuri")
d, err = t.start_device_flow()
assert t.poll_device_flow(d, threading.Event()) == (True, "ok")
assert t.connected and t.user_id == "42" and t.login == "streamer"
# tokens are not stored in plain text
raw = open(M.TWITCH_FILE).read(); assert "acc1" not in raw and "ref1" not in raw
t2 = M.Twitch(); assert t2.access == "acc1" and t2.refresh_token == "ref1"
assert t.apply("VALORANT") == (True, "VALORANT")
assert t.apply("Counter-Strike 2") == (True, "Counter-Strike")     # alias + best match
assert t.apply("My Weird Indie") == (True, "Games + Demos")          # unknown -> Games + Demos
assert t.apply(None) == (True, "Just Chatting")
n = len(calls); t.apply("VALORANT"); assert not any("/helix/games" in c[1] for c in calls[n:]), "category cached"
# expired access token -> refresh + retry
state["expire_once"] = True
assert t.apply("VALORANT") == (True, "VALORANT") and t.access == "acc2"
# refresh token revoked -> disconnected, asks to reconnect
state.update(token_valid=False, refresh_ok=False); t.validated_at = 0
ok, msg = t.apply("VALORANT"); assert not ok and not t.connected and t.lost_login, (ok, msg)
# losing the permission later signs you out
t3 = M.Twitch(); state["token_valid"] = True
t3.access, t3.refresh_token, t3.validated_at = "x", "y", 0
state["scopes"] = []; assert not t3.validate(force=True) and not t3.connected and t3.lost_login
# http guard: tokens never go to other hosts, never over plain http
import TwitchGameChanger as real
print("ALL TWITCH TESTS PASSED")
import importlib
R = importlib.reload(M)  # real http()
assert R.http("GET", "https://example.com/x", headers={"Authorization": "Bearer secret"}) == (0, None)
assert R.http("GET", "http://id.twitch.tv/oauth2/validate") == (0, None)
assert R.protect("abc").startswith(("dpapi2:", "b64:")) and R.unprotect(R.protect("abc")) == "abc"
print("SAFETY GUARDS PASSED")
