"""Kick: sign-in through the browser, category/title/tags, live status, followers and chat events.
A fake Kick API; the only real connection is the sign-in callback to this PC. Chat payloads are real ones."""
import os, sys, tempfile, threading, time, json, base64, hashlib, urllib.error, urllib.parse, urllib.request
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # APP_DIR is under APPDATA on Windows
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import TwitchGameChanger as M
M.KICK_RELAY = "https://relay.example"
M.Kick.CLIENT_ID, M.Kick.TOKEN_URL = "cid", M.KICK_RELAY + "/token"

real_http = M.http
CATS = {"Counter-Strike 2": 9, "Hades": 7, "Red Dead Redemption II": 109, "Just Chatting": 15, "Games + Demos": 242}
CH = {}
API = {"active": True, "scope": "user:read channel:read channel:write", "refresh": True, "down": False, "site": True, "v2": True}
calls, PATCHES = [], []


def reset():
    CH.clear()
    CH.update(broadcaster_user_id=42, slug="streamer", stream_title="old title", category={"id": 15, "name": "Just Chatting"},
              stream={"is_live": False, "viewer_count": 0, "start_time": "0001-01-01T00:00:00Z", "custom_tags": ["Old"]})
    PATCHES.clear()


def fake_http(method, url, params=None, data=None, json_body=None, headers=None, timeout=10):
    calls.append((method, url, params, data))
    if API["down"]:
        return 0, None
    if url == "https://relay.example/token":
        assert not headers and "client_secret" not in data        # the app has no secret to send
        if API.get("relay_down"):
            return 502, {"error": "relay_keys"}
        if data["grant_type"] == "refresh_token":
            return (200, {"access_token": "acc2", "refresh_token": "ref2", "expires_in": 7200}) if API["refresh"] else (401, None)
        want = base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest()).decode().rstrip("=")
        ok = data["code"] == "good" and want == API["challenge"] and data["redirect_uri"] == M.Kick.REDIRECT
        return (200, {"access_token": "acc1", "refresh_token": "ref1", "expires_in": 7200}) if ok else (400, None)
    if url.endswith("/token/introspect"):
        return 200, {"data": {"active": True, "client_id": "cid", "scope": API["scope"], "exp": time.time() + 7000}
                     if API["active"] else {"active": False}}
    if url == "https://relay.example/revoke":
        return 200, None
    if url.endswith("/v1/channels"):
        if method == "GET":
            c = json.loads(json.dumps(CH))
            if API.get("blank") and not c["stream"]["is_live"]:      # what the real API answers while you're offline
                c.update(category={"id": 0, "name": "", "thumbnail": ""}, stream_title="")
            return 200, {"data": [c]}
        PATCHES.append(dict(json_body))
        if "category_id" in json_body:
            CH["category"] = {"id": json_body["category_id"], "name": {v: k for k, v in CATS.items()}[json_body["category_id"]]}
        CH["stream_title"] = json_body.get("stream_title", CH["stream_title"])
        CH["stream"]["custom_tags"] = json_body.get("custom_tags", CH["stream"]["custom_tags"])
        return 204, None
    if url.endswith("/v2/categories"):
        n = params["name"]
        return 200, {"data": [{"id": CATS[n], "name": n, "thumbnail": ""}] if n in CATS and API["v2"] else []}
    if url.endswith("/v1/categories"):
        return 200, {"data": [{"id": i, "name": n} for n, i in CATS.items() if params["q"].lower() in n.lower()]}
    if url.startswith("https://kick.com/api/v2/channels/streamer") and API["site"]:
        return 200, {"id": 5, "chatroom": {"id": 6}, "followers_count": str(API["followers"]), "subscriber_badges": [
            {"months": 1, "badge_image": {"src": "https://files.kick.com/b1.png"}},
            {"months": 6, "badge_image": {"src": "https://files.kick.com/b6.png"}},
            {"months": 9, "badge_image": {"src": "https://evil.example/b9.png"}}]}
    return 404, None


M.http = fake_http
reset()
k = M.Kick()
assert not k.connected


def sign_in(back, expect_404=False):
    """Start a sign-in and act as the browser coming back with `back`."""
    d, err = k.start_device_flow()
    assert err is None
    u = urllib.parse.urlsplit(d["verification_uri"])
    q = dict(urllib.parse.parse_qsl(u.query))
    assert u.hostname == "id.kick.com" and q["redirect_uri"] == "http://localhost:47616/callback"
    assert q["code_challenge_method"] == "S256" and set(q["scope"].split()) == M.Kick.NEEDS and q["client_id"] == "cid"
    API["challenge"] = q["code_challenge"]
    out = []
    th = threading.Thread(target=lambda: out.append(k.poll_device_flow(d, threading.Event())))
    th.start()
    base = f"http://127.0.0.1:{M.Kick.PORT}"
    try:                                             # another page can't finish the sign-in: wrong state
        urllib.request.urlopen(base + "/callback?code=good&state=wrong", timeout=5)
        assert False
    except urllib.error.HTTPError as e:
        assert e.code == 404
    assert not d["got"]
    urllib.request.urlopen(base + "/callback?" + urllib.parse.urlencode(dict(back, state=q["state"])), timeout=5).read()
    th.join(5)
    return out[0]


# ---- sign-in
assert sign_in({"error": "access_denied"}) == (False, "denied") and not k.connected
assert sign_in({"code": "bad"}) == (False, "refused") and not k.connected
API["scope"] = "user:read"
assert sign_in({"code": "good"}) == (False, "wrong_token") and not k.connected
API["scope"] = " ".join(M.Kick.NEEDS)
assert sign_in({"code": "good"}) == (True, "ok") and k.connected and (k.login, k.user_id) == ("streamer", "42")
raw = open(M.KICK_FILE).read()
assert not any(x in raw for x in ("acc1", "ref1"))                     # nothing in plain text
assert not os.path.exists(M.TWITCH_FILE)                                       # Twitch's sign-in is its own file
k2 = M.Kick(); assert (k2.access, k2.refresh_token) == ("acc1", "ref1")
d, _ = k.start_device_flow(); assert k.start_device_flow() == (None, "busy")   # the port is taken: a clear reason
ev = threading.Event(); ev.set(); assert k.poll_device_flow(d, ev) == (False, "cancelled")
d, err = k.start_device_flow(); assert err is None; d["expires_at"] = 0         # ...and free again after a cancel
assert k.poll_device_flow(d, threading.Event()) == (False, "expired")
assert real_http("GET", "https://kick.com/x", headers={"Authorization": "Bearer t"}) == (0, None)   # only the API gets tokens
print("KICK SIGN-IN TESTS PASSED")

# ---- category, title, tags
assert k.apply("Counter-Strike") == (True, "Counter-Strike 2") and PATCHES[-1] == {"category_id": 9}
assert k.apply("Red Dead Redemption 2")[1] == "Red Dead Redemption II"
assert k.apply("My Weird Indie") == (True, "Games + Demos") and PATCHES[-1] == {"category_id": 242}
API["v2"] = False; assert k.apply("Hades", {"title": " Runs ", "tags": ["Rogue"]}) == (True, "Hades"); API["v2"] = True
assert PATCHES[-1] == {"category_id": 7, "stream_title": "Runs", "custom_tags": ["Rogue"]}
assert k.get_channel() == {"game_id": "7", "game_name": "Hades", "title": "Runs", "tags": ["Rogue"]}
assert not os.path.exists(M.CATEGORY_CACHE_FILE) and os.path.exists(M.KICK_CATEGORY_CACHE_FILE)   # ids never mix
API["down"] = True; assert k.apply("Celeste") == (False, "Can't reach Kick") and k.connected; API["down"] = False
assert M.name_key("Celeste") not in k.categories

# the same worker as Twitch: your own category is kept, your title comes back
reset(); posts = []; SET = {}
w = M.CategoryWorker(k, lambda kind, p=None: posts.append((kind, p)), settings=lambda: SET, start=False)
go = lambda game, force=True, profile=None: w.process({"game": game, "force": force, "profile": profile})
assert go("Hades", profile={"title": "Runs"}) == "done" and CH["stream_title"] == "Runs"
assert go(None, force=False) == "done" and CH["stream_title"] == "old title" and CH["category"]["id"] == 15
go("Hades"); CH["category"] = {"id": 109, "name": "Red Dead Redemption II"}
assert go(None, force=False) == "done" and CH["category"]["id"] == 109 and posts[-1][0] == "category_kept"
SET["live_only"] = True; PATCHES.clear()
assert go("Hades") == "wait_live" and not PATCHES
CH["stream"].update(is_live=True, viewer_count=7, start_time="2026-12-24T10:00:00Z")
assert go("Hades") == "done" and PATCHES == [{"category_id": 7}]
assert k.stream_info() == {"live": True, "viewers": 7, "since": 1798106400}

# offline, Kick reports a blank category and title: that isn't you picking another one
SET.clear(); reset(); API["blank"] = True; k.last_title = ""; M.write_json(k.TITLE_FILE, {})
go("Hades"); assert go(None, force=False) == "done" and CH["category"]["id"] == 15 and posts[-1] == ("category", (True, "Just Chatting", None))
go("Hades", profile={"title": "Runs"}); go(None, force=False)
assert "title" not in (M.read_json(k.TITLE_FILE, {}) or {})                     # a blank is never saved as your title
SET["fixed_title"] = "Test"; go("Hades"); go(None, force=False); assert CH["stream_title"] == "Test"
SET.clear(); go("Hades", profile={"title": "Runs"}); assert CH["stream_title"] == "Runs"
go(None, force=False); assert CH["stream_title"] == "Test"                     # a title the app knows still comes back
k.app_set_id = None; PATCHES.clear(); go(None, force=False); assert not PATCHES  # nothing set by the app: left alone
go("Hades"); CH["stream"]["is_live"] = True; CH["category"] = {"id": 109, "name": "Red Dead Redemption II"}
go(None, force=False); assert CH["category"]["id"] == 109                       # live, your own pick still stays
API["blank"] = False; CH["stream"].update(is_live=True, viewer_count=7)

# ---- token upkeep
k.validated_at = 0; API["active"] = False
assert k.validate() and k.access == "acc2"                                     # expired: renewed
API["relay_down"] = True; k.validated_at = 0
assert not k.validate() and k.connected                                       # the relay is broken: nobody is signed out
API["relay_down"] = False
API["refresh"] = False; k.validated_at = 0
assert not k.validate() and not k.connected and k.lost_login
API.update(refresh=True, active=True)
k.access = "acc1"; k.disconnect(); time.sleep(0.2)
assert not k.connected and any(c[1].endswith("/revoke") and c[3] == {"token": "acc1"} for c in calls)
print("KICK CHANNEL TESTS PASSED")

# ---- followers: a count, not names
k.login = "streamer"; API["followers"] = 100; seen = []
fw = M.FollowWatch(k, lambda kind, p: seen.append(p["text"]))
steps = iter([102, 101, 102]); n = []
fw.stop_ev.wait = lambda t: (n.append(t), API.update(followers=next(steps, 102)), fw.stop_ev.set() if len(n) > 3 else None)
fw._run()
assert seen == ["Someone followed"] * 2, seen                                  # an unfollow and refollow isn't news
API["site"] = False; assert k.followers() is None and k.chat_badges() == {}; API["site"] = True

# ---- chat
got = []
c = M.KickChat("Streamer", None, lambda kind, p=None: got.append((kind, p)), emotes_on=True, twitch=k)
c.emotes = M.Emotes("42", "kick"); c.emotes.names = {"catJAM": "https://cdn.7tv.app/x/1x.gif"}; c.emotes.fetch = lambda u: None
c.badges = k.chat_badges(); assert c.badges == {1: "https://files.kick.com/b1.png", 6: "https://files.kick.com/b6.png"}
c._send = lambda m: got.append(("chat_msg", m))
E_ = "App\\Events\\"
c._event(E_ + "ChatMessageEvent", {"id": "m1", "content": "hi [emote:37226:KEKW] catJAM", "type": "message", "sender": {
    "id": 1, "username": "nixo_m5", "slug": "nixo-m5", "identity": {"color": "#4CFF75",
        "badges": [{"type": "subscriber", "text": "Subscriber", "count": 11}, {"type": "vip", "text": "VIP"}],
        "badges_v2": [{"name": "level", "image_url": "https://ext.cdn.kick.com/chat/badges/43.png", "selected": True},
                      {"name": "x", "image_url": "https://evil.example/x.png", "selected": True}]}}})
m = got.pop()[1]
assert m["parts"] == [("t", "hi "), ("e", "https://files.kick.com/emotes/37226/fullsize", "KEKW"), ("t", " "),
                      ("e", "https://cdn.7tv.app/x/1x.gif", "catJAM")], m["parts"]
assert m["badges"] == ["https://files.kick.com/b6.png", "https://ext.cdn.kick.com/chat/badges/43.png"], m["badges"]
assert (m["login"], m["name"], m["color"]) == ("nixo-m5", "nixo_m5", "#4CFF75")
c._event(E_ + "MessageDeletedEvent", {"id": "x", "message": {"id": "m1"}, "aiModerated": False})
c._event(E_ + "UserBannedEvent", {"user": {"slug": "nixo-m5"}})
c._event(E_ + "ChatroomClearEvent", {"id": "x"})
assert got == [("chat_delete", "m1"), ("chat_clear", "nixo-m5"), ("chat_clear", None)]
got.clear()
c._event(E_ + "SubscriptionEvent", {"chatroom_id": 4338066, "username": "STARK8l8", "months": 25})
c._event("GiftedSubscriptionsEvent", {"gifter_username": "G", "gifted_usernames": ["a"], "gifted_total": 50, "chunk_details": {"chunk_index": 0, "total_chunks": 2}})
c._event("GiftedSubscriptionsEvent", {"gifter_username": "G", "gifted_usernames": ["b"], "gifted_total": 50, "chunk_details": {"chunk_index": 1, "total_chunks": 2}})
c._event(E_ + "StreamHostedEvent", {"user": {"username": "H"}, "message": {"numberOfViewers": 1200}})
c._event("KicksGifted", {"sender": {"username": "K"}, "gift": {"name": "Hell Yeah", "amount": 500}, "message": "gg"})
assert [(p["kind"], p["text"]) for kind, p in got if kind == "stream_event"] == [
    ("sub", "STARK8l8 subscribed for 25 months"), ("gift", "G gifted 50 subs"),
    ("raid", "H is hosting you with 1,200 viewers"), ("cheer", "K sent Hell Yeah (500 Kicks)")]
assert sum(kind == "chat_msg" and bool(p["event"]) for kind, p in got) == 4

# a WebSocket message: masked when sent, split frames joined, pings answered
import io
ws = M.WebSocket.__new__(M.WebSocket); sent = []
ws.sock = type("S", (), {"sendall": lambda self, b: sent.append(b)})()
ws.f = io.BytesIO(b"\x01\x02he\x89\x01p\x80\x03llo" + b"\x81\x7e\x01\x00" + b"x" * 256 + b"\x88\x00")
assert ws.recv() == "hello" and ws.recv() == "x" * 256 and ws.recv() is None
f = sent[0]; assert f[:2] == b"\x8a\x81" and f[6] ^ f[2] == ord("p")
for bad in ("ws://a.kick.com/", "wss://kick.com.evil.example/"):
    try: M.WebSocket(bad, ""); assert False
    except OSError as e: assert "not a Kick address" in str(e)
# shrinking averages solid pixels only, so edges don't turn dark
px = bytes((200, 100, 0, 255)); no = bytes(4)
assert M.shrink(4, 2, px + no + no + no + px + no + no + no, 2) == bytes((200, 100, 0, 127)) + no
print("KICK CHAT TESTS PASSED")
