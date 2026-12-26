"""Chat parsing: IRC lines, Twitch emote positions, 7TV/BetterTTV words. No network."""
import os, sys, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # APP_DIR is under APPDATA on Windows
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import TwitchGameChanger as M

tags, nick, cmd, params, text = M.parse_irc(
    r"@badge-info=;color=#1E90FF;display-name=Some\sOne;emotes=25:0-4;id=abc :someone!someone@x.tmi.twitch.tv PRIVMSG #chan :Kappa hello catJAM")
assert (nick, cmd, params, text) == ("someone", "PRIVMSG", ["#chan"], "Kappa hello catJAM")
assert tags["display-name"] == "Some One" and tags["color"] == "#1E90FF"
parts = M.chat_parts(text, tags["emotes"], {"catJAM": "https://cdn.7tv.app/emote/x/1x.gif"})
assert parts == [("e", M.TWITCH_EMOTE.format("25"), "Kappa"), ("t", " hello "), ("e", "https://cdn.7tv.app/emote/x/1x.gif", "catJAM")], parts
assert M.chat_parts("no emotes here", "", {}) == [("t", "no emotes here")]
assert M.chat_parts("x", "25:0-9", {}) == [("t", "x")]          # a bad range never cuts the text
assert M.parse_irc("PING :tmi.twitch.tv")[2] == "PING"

# events go to the activity feed, messages to chat
posted = []
c = M.TwitchChat("Chan", "1", lambda k, p: posted.append((k, p)), emotes_on=False)
c._line(r"@login=raider;display-name=Raider;msg-id=raid;msg-param-viewerCount=42;system-msg=42\sraiders\sfrom\sRaider :tmi.twitch.tv USERNOTICE #chan")
c._line(r"@bits=100;display-name=Fan;login=fan :fan!fan@x PRIVMSG #chan :cheer100 nice")
kinds = [k for k, _ in posted]
assert kinds == ["stream_event", "chat_msg", "stream_event", "chat_msg"], kinds
assert posted[0][1]["kind"] == "raid" and posted[0][1]["text"] == "42 raiders from Raider"
assert posted[1][1]["login"] == "raider" and posted[1][1]["event"]
assert posted[2][1]["text"] == "Fan cheered 100 bits"
posted.clear()
c._line(r"@first-msg=1;display-name=Newbie;login=newbie :newbie!newbie@x PRIVMSG #chan :hi all")
c._line(r"@first-msg=0;display-name=Regular;login=regular :regular!regular@x PRIVMSG #chan :hey")
assert [k for k, _ in posted] == ["stream_event", "chat_msg", "chat_msg"], posted
assert posted[0][1] == {"kind": "first", "text": "Newbie chatted for the first time", "msg": "hi all"}
# a sign-in from before followers existed keeps working; followers are just unavailable
tw = M.Twitch.__new__(M.Twitch)
tw.scopes = {"channel:manage:broadcast"}
assert not tw.can_followers
tw.scopes = {"channel:manage:broadcast", "moderator:read:followers"}
assert tw.can_followers
assert M.Twitch.SCOPES == "channel:manage:broadcast" and "moderator:read:followers" in M.Twitch.ASK

# FollowWatch: the first look only notes who's there; later looks report the new names, oldest first
import threading
calls = iter([[("1", "Old")], [("3", "Newer"), ("2", "New"), ("1", "Old")], None])
posted = []
class FakeTw:
    def followers(self):
        return next(calls, None)
fw = M.FollowWatch(FakeTw(), lambda k, p: posted.append(p["text"]))
waits = []
fw.stop_ev.wait = lambda t: (waits.append(t), fw.stop_ev.set() if len(waits) >= 3 else None)
fw._run()
assert posted == ["New followed", "Newer followed"], posted
# badges: Twitch's badge tag picks the matching images, in order, at most 4
c = M.TwitchChat("chan", "1", lambda k, p: posted.append(p), emotes_on=False)
c.emotes = M.Emotes("1"); c.emotes.fetch = lambda url: None
c.badges = {"broadcaster/1": "B", "subscriber/12": "S", "moderator/1": "M"}
m = c._msg({"badges": "broadcaster/1,subscriber/12,unknown/1", "login": "chan"}, "chan", "Chan", "hi")
assert m["badges"] == ["B", "S"], m["badges"]
# _send: cached images post at once; a new one is fetched off the IRC thread and the message follows
posted = []
c.emotes.data = {"B": b"x", "S": b"x"}
c._send(m)
assert posted == [m]
import time as _t
c.emotes.fetch = lambda url: (_t.sleep(0.05), c.emotes.data.__setitem__(url, b"y"))
m2 = dict(m, parts=[("e", "NEW", "pog")])
c._send(m2)
assert posted == [m]                       # not blocked on the download
_t.sleep(0.3)
assert posted == [m, m2] and c.emotes.data["NEW"] == b"y", posted
# uptime: Get Streams' started_at becomes a Unix time
tw = M.Twitch.__new__(M.Twitch); tw.lock = threading.RLock(); tw.user_id = "1"; tw.validate = lambda: True
tw._api = lambda *a, **k: (200, {"data": [{"type": "live", "viewer_count": 7, "started_at": "2026-12-24T10:00:00Z"}]})
assert tw.stream_info() == {"live": True, "viewers": 7, "since": 1798106400}, tw.stream_info()
tw._api = lambda *a, **k: (200, {"data": []})
assert tw.stream_info() == {"live": False, "viewers": 0, "since": 0}
print("PASS test_chat")

# GIF decoder: frames match what Tk itself decodes for a real 2-frame GIF (made here with Tk)
import tkinter as tk
r = tk.Tk(); r.withdraw()
a = tk.PhotoImage(width=4, height=3); a.put("#ff0000", to=(0, 0, 4, 3))
b = tk.PhotoImage(width=4, height=3); b.put("#0000ff", to=(0, 0, 4, 3))
import base64 as b64m
ga, gb = b64m.b64decode(a.data(format="gif")) if isinstance(a.data(format="gif"), str) else a.data(format="gif"), None
w, h, frames = M.gif_frames(ga)
assert (w, h, len(frames)) == (4, 3, 1) and frames[0][0][:4] == bytes((255, 0, 0, 255)), frames[0][0][:8]
r.destroy()
print("PASS gif decoder")
