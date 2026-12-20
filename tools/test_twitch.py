import os, sys, threading, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # APP_DIR is under APPDATA on Windows
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import TwitchGameChanger as M
calls = []
GAMES, SEARCH = {}, {}   # extra fake helix/games and search results, by name/query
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
    if state.get("offline") and "/helix/" in url:
        return 0, None
    if "/helix/games" in url and params.get("name") in GAMES:
        return 200, {"data": GAMES[params["name"]]}
    if "/helix/search/categories" in url and params.get("query") in SEARCH:
        return 200, {"data": SEARCH[params["query"]]}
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
# ---- category matching: never a random category
import json, time
assert M.category_matches("Elden Ring Deluxe Edition", "ELDEN RING")
assert M.category_matches("The Witcher 3: Wild Hunt - Game of the Year Edition", "The Witcher 3: Wild Hunt")
assert not M.category_matches("Portal 2", "Portal") and not M.category_matches("Portal", "Portal 2")
assert not M.category_matches("Hades", "Hades II") and not M.category_matches("Hades II", "Hades")
assert not M.category_matches("Skyrim", "Skyrim Remastered")
assert not M.category_matches("Counter-Strike", "Counter-Strike Sharpshooter")

state.update(token_valid=True, refresh_ok=True, scopes=["channel:manage:broadcast"])
def fresh():
    x = M.Twitch(); x.access, x.refresh_token, x.user_id, x.validated_at = "acc2", "ref2", "42", time.time()
    return x
def lookups():
    return sum(1 for c in calls if "/helix/games" in c[1] or "/helix/search" in c[1])

if os.path.exists(M.CATEGORY_CACHE_FILE): os.remove(M.CATEGORY_CACHE_FILE)
c = fresh()
SEARCH["Portal 2"] = [{"id": "p1", "name": "Portal"}, {"id": "p3", "name": "Portal Stories: Mel"}]
assert c.find_category("Portal 2") == M.GAMES_DEMOS               # sequel number differs -> not a match
SEARCH["Hades"] = [{"id": "h2", "name": "Hades II"}]
assert c.find_category("Hades") == M.GAMES_DEMOS
GAMES["ELDEN RING"] = GAMES["Elden Ring"] = [{"id": "er", "name": "ELDEN RING", "box_art_url": "https://x/{width}x{height}"}]
assert c.find_category("Elden Ring Deluxe Edition") == ("er", "ELDEN RING")   # edition suffix is safe
SEARCH["Little Nightmares II Enhanced Edition"] = [{"id": "ln2", "name": "Little Nightmares II"}]
assert c.find_category("Little Nightmares Enhanced Edition") == ("ln2", "Little Nightmares II")  # alias respected
# Overwatch 2 was renamed Overwatch: works whichever name Twitch lists it under,
# while a real sequel number still never matches
GAMES["Overwatch 2"] = [{"id": "ow2", "name": "Overwatch 2"}]
assert c.find_category("Overwatch") == ("ow2", "Overwatch 2")            # Twitch still says "Overwatch 2"
c.categories.clear()
GAMES["Overwatch"] = [{"id": "ow", "name": "Overwatch"}]
assert c.find_category("Overwatch") == ("ow", "Overwatch")                # Twitch renamed it too: today's name first
assert M.same_game("Overwatch", "Overwatch 2") and not M.same_game("Portal", "Portal 2")
assert not M.same_game("Hades", "Hades II")
SEARCH["Overwatch"] = []; SEARCH["Overwatch 2"] = [{"id": "ow2", "name": "Overwatch 2"}]
GAMES.pop("Overwatch"); GAMES.pop("Overwatch 2"); c.categories.clear()
assert c.find_category("Overwatch") == ("ow2", "Overwatch 2")            # found through search under the old name
assert M.current_name("Overwatch 2") == "Overwatch" and M.current_name("Hades") == "Hades"
assert c.box_art("Portal 2", 10, 10) is None                       # never a wrong game's cover

# fallback is cached for 3 days, then looked up again
n = lookups(); assert c.find_category("Portal 2") == M.GAMES_DEMOS and lookups() == n
c.categories[M.name_key("Portal 2")]["at"] -= 4 * 24 * 3600
SEARCH["Portal 2"].append({"id": "p2", "name": "Portal 2"})        # Twitch now lists it
assert c.find_category("Portal 2") == ("p2", "Portal 2") and lookups() > n

# network failures are never cached
state["offline"] = True
assert c.find_category("Brand New Game") is None
assert M.name_key("Brand New Game") not in c.categories
assert M.name_key("Brand New Game") not in json.load(open(M.CATEGORY_CACHE_FILE))
assert c.apply("Brand New Game") == (False, "Can't reach Twitch")
state["offline"] = False
assert c.find_category("Brand New Game") == M.GAMES_DEMOS

# old (2.0.0) cache files still load; entries that break the new rules are dropped
json.dump({"portal2": ["p1", "Portal", ""],              # wrong game -> dropped, looked up again
           "valorant": ["1", "VALORANT"],                  # still right -> kept as-is, no lookup
           "myweirdindie": ["66082", "Games + Demos", ""],  # old fallback has no date -> looked up again
           "junk": "nonsense"}, open(M.CATEGORY_CACHE_FILE, "w"))
SEARCH["Portal 2"] = []
c = fresh()
assert set(c.categories) == {"portal2", "valorant", "myweirdindie"}
n = lookups(); assert c.find_category("VALORANT") == ("1", "VALORANT") and lookups() == n
assert c.find_category("Portal 2") == M.GAMES_DEMOS and lookups() > n
n = lookups(); assert c.find_category("My Weird Indie") == M.GAMES_DEMOS and lookups() > n
saved = json.load(open(M.CATEGORY_CACHE_FILE))
assert saved["portal2"]["fallback"] and saved["valorant"]["name"] == "VALORANT" and "legacy" not in saved["valorant"]
print("CATEGORY MATCHING TESTS PASSED")

# http guard: tokens never go to other hosts, never over plain http
import TwitchGameChanger as real
print("ALL TWITCH TESTS PASSED")
import importlib
R = importlib.reload(M)  # real http()
assert R.http("GET", "https://example.com/x", headers={"Authorization": "Bearer secret"}) == (0, None)
assert R.http("GET", "http://id.twitch.tv/oauth2/validate") == (0, None)
assert R.protect("abc").startswith(("dpapi2:", "b64:")) and R.unprotect(R.protect("abc")) == "abc"
print("SAFETY GUARDS PASSED")
