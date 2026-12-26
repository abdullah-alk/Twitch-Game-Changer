<img src="Gamecue.png" width="160" alt="GameCue logo">

# GameCue

**[Vibe Coded but the idea is kinda mine] Your Twitch and Kick category switches by itself when you start a game, and goes back to "Just Chatting" when you stop.** It can also set a stream title and tags per game, and show your chat and stream activity.
No more "you're still in Just Chatting" messages in chat.


GameCue is a small Windows app that sits in your tray:

- It finds the games installed on your PC.
- It notices when one of them starts.
- It sets your category on Twitch, Kick or both to that game.

It's built to run all day while you stream, using almost no CPU or memory.

**[Download the latest version](https://github.com/abdullah-alk/gamecue/releases/latest)** · **[Send feedback on Instagram](https://www.instagram.com/m84t1/)**

---

## Features

- **Automatic category switching.** Start a game and your category changes. Close it and you go back to *Just Chatting* (you can turn that off).
  - **Two games open?** It follows the one you're playing: switch to the other game and keep it in focus for 15 seconds. Clicking over to OBS, Discord or your browser never changes it.
  - **Changed your category by hand?** It stays. When a game closes, or you go back to a game that was already running, the app only switches if the category is still the one it set. Launching a game always sets that game's category.
- **Game profiles (optional):** give a game its own stream title and tags. They're applied together with the category when you launch that game. Empty fields are never touched.
  - When the game closes, your title from before is put back (unless you changed it yourself meanwhile).
  - Or set a fixed title for every game close, on the **Live** tab.
- **Only switch while I'm live (optional):** nothing changes on your channel until you go live. Go live with a game already running and its category is set within about a minute.
- **Finds your games on every major launcher:** Steam, Epic Games, GOG, Battle.net, Riot Games, Xbox (PC Game Pass), EA app and Ubisoft Connect.
  - Games in custom install folders are found too.
  - New installs are picked up by themselves: a quiet scan runs once an hour, at low priority, and only when no game is running.
  - A game installed on several launchers shows up once.
  - Anything else can be added in two clicks.
- **Reliable detection:**
  - Any game process started from a game's install folder counts as that game.
  - Launchers, crash reporters and anti-cheat programs are ignored.
  - More than 50 popular games (VALORANT, CS2, LoL, Fortnite, Apex and more) are recognised even if they were never scanned.
  - **Minecraft: Java Edition** is recognised by its game window, including modded versions. Launchers and other Java programs are ignored.
- **The right category, never a random one.**
  - Only the same name counts, or the same name with an edition suffix like "Deluxe Edition" or "GOTY".
  - A different sequel never counts: *Portal 2* is never set as *Portal*.
  - Games that Twitch or Kick doesn't list use *Games + Demos*, and are checked again after 3 days.
- **Stream tools (each optional, and only loaded while it's on):**
  - **Chat** from Twitch and Kick on the Live tab, with their own, 7TV and BetterTTV emotes (animated too) and chat badges. **Open** gives it a full tab.
  - **Stream activity:** new followers, subs, gifted subs, raids, cheers, and first-time chatters so you can greet them.
  - **Viewer count and stream uptime,** refreshed every 10 seconds.
- **Your library, your way:**
  - Switch between a **list with game icons** and a **grid with cover banners**.
  - Search, filter by platform, and hide games with one click (with **Undo**).
- **Easy and safe sign-in.** See [Privacy & safety](#privacy--safety).
- **Made for streaming:**
  - Notifications are silent, so nothing goes "ding" on stream, and only show when the app's window isn't in front.
  - The app can start with Windows and lives in the tray.
  - It updates itself when a new version is out, and checks the installer's SHA-256 checksum before running it.
- **Lightweight:** no extra runtimes or packages, about 24 MB of memory (more with chat on), and about 0.3% of one CPU core while in the tray.

## Install

1. Download **`GameCueInstaller.exe`** from the [Releases page](https://github.com/abdullah-alk/gamecue/releases/latest).
2. Run it. No admin rights are needed.
3. Leave **"Start automatically with Windows"** ticked if you want it ready every time you stream.

> **"Windows protected your PC"?** The app isn't code-signed yet, so Windows shows this for new downloads. Click **More info → Run anyway**.
>
> To check that the file really came from this repository:
> `gh attestation verify GameCueInstaller.exe --repo abdullah-alk/gamecue`

**Coming from Twitch Game Changer?** GameCue is its successor, starting again at 1.0. The old app won't update to it by itself, so run this installer once: it replaces the old app and keeps your games and settings.

## How to use

On first launch the app scans your PC for games. A **Finish setting up** card on the **Live** tab then walks you through three steps:

1. **Connect Twitch.**
   - Click **Connect**. Twitch opens in your browser with your code already filled in.
   - Check that it matches the code shown in **Settings**, then click **Activate** and **Authorize**.
   - The app notices by itself and comes back to the front.

   **Or connect Kick** (or both). Click **Connect with Kick** in **Settings**, approve it on kick.com, and you're done.

2. **Find your games.** This happens on first launch. After that the app quietly looks for newly installed games once an hour (never while you're playing), or you can click **Scan for games** on the **Games** tab any time.
3. **Turn on game detection.** It's the switch at the top right, and it's on by default.

That's it. Start a game and the **Live** tab shows it *On air* with its cover art, how long it's been running, and the category your channel is set to.

**The three tabs**
- **Live:** what's on air right now, your chat and stream activity (if you turned them on), and the settings you change mid-stream.
- **Games:** your library as covers or a list. Search with **Ctrl F**, filter by platform, or pick **Hidden** to see hidden games.
- **Settings:** your Twitch and Kick accounts, stream tools, behaviour and updates.

A **Chat** tab appears when you click **Open** on the chat box, and goes away with its ×.

**Tips**
- **A game wasn't found?** Click **Add game** and pick its install folder in the panel that opens. Anything launched from that folder counts as that game.
- **Hide something that isn't a game:** hover over it and click the eye icon. You can bring it back from the **Hidden** filter.
- **Start a game from the app:** hover over it and click the play button. It starts through its own launcher (Steam, Epic, Riot Client, Battle.net, Ubisoft Connect, Xbox), or its exe for everything else.
- **Set a title and tags for a game:** click the game (or its pencil) to open its panel, and fill in only what you want changed. Games with a profile show a *Profile* badge.
- **Closing the window keeps the app running in the tray.** Right-click the tray icon to quit or to turn detection on and off.
- **Behaviour** (on the Live tab and in Settings):
  - Turn off *"Back to Just Chatting"* to keep the last game's category.
  - Turn on *"Only while I'm live"* if you don't want anything changed while you're offline.
  - Turn notifications on or off.
  - *Title when a game closes:* leave it empty to get your previous title back, or type a fixed one.
- **Chat, activity and viewers** are switched on in **Settings → Stream tools**.

## Privacy & safety

- **You sign in on twitch.tv.** The app uses Twitch's device sign-in, the flow Twitch recommends for desktop apps. Your password never touches the app, and no secret key is built into it.
- **Two permissions:**
  - *Manage your broadcast* (`channel:manage:broadcast`), required. The app uses it to change your category, set and restore your title and tags, and read your current category so it never overwrites one you picked yourself.
  - *Read your followers* (`moderator:read:followers`), only used for new followers in the stream activity feed. Sign-ins from before Twitch Game Changer 2.0.2 don't have it, and everything else keeps working without it.

  Checking whether you're live, the viewer count and chat badges need no extra permission. Chat is read anonymously, like a logged-out viewer.
- **On Kick** you sign in on kick.com and approve three permissions: `user:read`, `channel:read` and `channel:write`. Kick requires a secret key from the app at sign-in, renewal and disconnect, so those three go through a small server of ours that adds it. It stores and logs nothing, and its code is in `relay/`. Everything else goes straight from your PC to Kick.
- **Tokens are checked.** Before saving a sign-in, the app confirms with Twitch or Kick that the token was made for this app and can manage your broadcast. The app checks again every hour.
- **Stored encrypted.** The sign-in is encrypted with Windows DPAPI, which ties it to your Windows account and this app. It's only ever sent to the site it belongs to (for Kick, also through the sign-in server above), and only over HTTPS.
- **Disconnect any time.** Disconnecting also cancels the sign-in on Twitch's or Kick's side.
- **No tracking or telemetry.** The app only talks to:
  - Twitch, for your category, title and tags, to check whether you're live, and for chat, activity and viewers if you turned them on.
  - Kick, for the same things. Chat, emotes, badges and the follower count come from kick.com's public pages, read like a logged-out visitor.
  - 7TV and BetterTTV, for chat emotes, only while chat is on. Only your Twitch or Kick user ID is sent.
  - GitHub, to check for updates.
  - Steam's and Twitch's image servers, for game covers.
  - Steam's store search, to find covers for games from other launchers. Only the game's name is sent.
- **Your data stays on your PC** in `%APPDATA%\TwitchGameChanger`. The uninstaller asks whether to delete it.

## Build it yourself

Everything you need is free.

1. Install **Python 3.11+**, ticking "Add Python to PATH".
2. Open a terminal in this folder and install PyInstaller:

   ```
   pip install pyinstaller
   ```

3. Build the app. The result is at `dist\TwitchGameChanger\TwitchGameChanger.exe`.

   ```
   pyinstaller TwitchGameChanger.spec
   ```

4. Open `installer.iss` in **[Inno Setup](https://jrsoftware.org/isinfo.php)** and click **Build → Compile**. The installer is created at `Output\GameCueInstaller.exe`.

Or let GitHub do it: push a tag that is `v` plus `APP_VERSION`, such as `v1.0` for `APP_VERSION = "1.0"`. The tag **must start with `v`**, because the workflow in `.github/workflows/release.yml` only runs for `v*.*` tags. It then builds the installer and publishes it with `SHA256SUMS.txt`, which the app's updater needs.

**Project layout**

| File | What it is |
|---|---|
| `TwitchGameChanger.py` | The whole app: scanner, game monitor, Twitch, tray and UI. Standard library only. |
| `relay/` | The Kick sign-in server, a Cloudflare Worker. `wrangler deploy` puts it online, and `node relay/test_worker.mjs` tests it. |
| `icons.py` | Built-in UI icons as small PNGs, generated by `tools/build_icons.py`. |
| `TwitchGameChanger.spec` | PyInstaller build settings. |
| `installer.iss` | Inno Setup installer script. |
| `tools/test_*.py` | Tests with fake launchers, fake processes, a fake Twitch API and a fake GitHub. Run each one with `python tools/test_scan.py`, `python tools/test_monitor.py`, `python tools/test_twitch.py`, `python tools/test_kick.py`, `python tools/test_channel.py`, `python tools/test_update.py`, `python tools/test_autoscan.py`, `python tools/test_launch.py` and `python tools/test_art.py`. |

## FAQ

**Does it work with OBS or Streamlabs?**
Yes. It changes the category on Twitch or Kick itself, so it works whatever you stream with.

**Does it slow down my games?**
No. Each check only looks at newly started processes and takes almost no time. Animations pause while the app is in the tray.

**My game shows the wrong category, or *Games + Demos*.**
The app only uses a category with the game's exact name. Hide the game and add it again with **Add game**, using the exact name Twitch or Kick uses for it.

**Is it open source?**
Yes, under the [MIT License](LICENSE).

## Credits

- UI icons: [Lucide](https://lucide.dev) (ISC License).
- Platform logos: [Simple Icons](https://simpleicons.org) (CC0 1.0).
- Platform names and logos belong to their owners and are only used to show where a game is installed.
- Made by **M84T1**. Feedback is welcome on [Instagram](https://www.instagram.com/m84t1/).
