# Changelog

All notable changes to GameCue are listed here. It started as Twitch Game Changer, whose versions (up to 2.0.2) are listed below 1.0.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).


## 1.0

The first version of GameCue, the successor to Twitch Game Changer 2.0.2.

### Added
- **Kick,** next to Twitch or on its own. Everything works on both: category switching, title and tags per game, your title coming back, *Only while I'm live*, viewers and uptime, chat, and stream activity.
  - Click **Connect with Kick** in **Settings**, approve it on kick.com, and it's connected.
  - Chat shows Kick, 7TV and global BetterTTV emotes, and sub, level and event badges. With both accounts connected, each line shows where it came from.
  - Kick doesn't tell apps who followed you, only how many followers you have, so new followers show as "Someone followed". It doesn't mark first-time chatters either.

### Changed
- **A new icon,** also shown next to the name in the app.
- **The app is now called GameCue.** Your games, settings and Twitch sign-in are kept. Version numbers start again at 1.0, so the old app won't offer it as an update: run the new installer once.

## 2.0.2

### Added
- **A new interface,** rebuilt from scratch with three tabs:
  - **Live:** what's on air, your chat, stream activity and the switches you use mid-stream.
  - **Games:** covers or a list, with search, a platform filter and hidden games. Clicking a game opens its panel (profile, play, hide) on the right.
  - **Settings:** your Twitch account, stream tools, behaviour and updates.

  It's still plain Windows UI with no web engine, so it uses about 24 MB of memory with the window open or in the tray.
- **Twitch chat (optional),** with Twitch, 7TV and BetterTTV emotes and chat badges (broadcaster, moderator, VIP, verified, and your channel's sub and bits badges).
  - The chat box sits on the **Live** tab. **Open** (or clicking the chat) adds a **Chat** tab with the full chat. Close it with the × on the tab.
  - Animated 7TV and BetterTTV emotes play, decoded by the app itself, so they cost little memory. Up to 40 play at a time; the rest show still. *Animated emotes* turns them off.
  - Chat is read anonymously, like a logged-out viewer, so it needs no extra permission. Messages deleted by moderators disappear here too, and only the last 300 lines are kept.
- **Stream activity (optional):** new followers, subs, gifted subs, raids and cheers, listed on the **Live** tab next to the chat.
  - New followers need one extra permission, *Read your followers* (`moderator:read:followers`). If you signed in before 2.0.2, the feed shows an **Allow** button: approve once on twitch.tv. Everything else works without it.
  - Raids also send a notification.
- **Viewer count and stream uptime (optional)** on the **Live** tab, checked every 10 seconds.
- **First-time chatters** show up in the activity feed (marked *New*), so you can greet them.
- **Chat and activity are faster:** chat messages no longer wait in line behind emote downloads, and new followers are checked every 5 seconds instead of every 30.
- **Each stream tool is only loaded while it's on:** with chat, activity and viewers all off, nothing connects and no memory is used for them. With chat on in a busy channel the app uses about 40–65 MB.
- **Your stream title comes back after a game.** When a game's profile changes your title, the title you had before is saved first. When the game closes, it's put back.
  - Example: your title is "Good morning", Overwatch's profile sets "Road to Top 500", and closing Overwatch brings back "Good morning".
  - Starting a game without a profile title brings it back too. Two profile games in a row still go back to your first title.
  - If you change the title yourself during the game, your change stays.
  - The saved title survives an app restart (`title_before_game.json`), and it's never overwritten if Twitch can't be read first.
  - This also works with *Back to Just Chatting* off: then only the title comes back, not the category.
- **Fixed title when a game closes (optional):** type it in *Title when a game closes* on the **Live** tab and press **Save**. Every game close then sets that title. Leave it empty to go back to your title from before the game.
- **Send a test notification** button in Settings.
- **Play button:** hover over a game in the list or grid and click play to start it. Games start through their own launcher, so sign-in, DRM and updates still work: Steam, Epic Games, the Riot Client, Battle.net, Ubisoft Connect and Xbox (PC Game Pass). Everything else starts from its own exe. Only launcher links and exes inside the game's folders are ever run.
- **Better covers and icons:**
  - Covers use your own custom Steam artwork first, then Steam's newer cache layout. Games from Epic, GOG, Xbox and others that are also on Steam get their cover from the Steam store, matched by exact name, so it's never a different game's cover.
  - Icons are extracted at a large size and scaled down smoothly, so they're sharp instead of blurry. More sources are tried: the exe the game was actually seen running from, an exe named like the game, the game's `.ico` files and Xbox logos.
  - Old cached art is made again once with the better sources.
- **Hourly game scan:** newly installed games are found automatically. The scan runs once an hour, only when no game is running (otherwise it tries again 10 minutes later). It runs at Windows background priority, so it never competes with your game or OBS. It's the same scan as the **Scan for games** button (new games are added and uninstalled ones removed), just silent: you only get a toast when it finds something new.

### Changed
- **Lighter in the tray:** about 6× less CPU while the window is hidden (0.50% → 0.08% of one core in a 60-game test), and about 9 MB less memory. The event check runs once a second when hidden, the full process re-check runs every 5 minutes instead of every minute, icons keep only your screen's size in memory, and at most 90 covers stay loaded at a time.
- **Notifications** now show whenever the window isn't in front, not only when it's hidden in the tray. They're still silent. Failed category changes now notify too.
- **Smoother animations:** panels slide in and hover states fade, without stutter.
- **The Live tab's layout:** chat and stream activity sit side by side for quick access, with *While streaming* below them. The *This session* list is gone.

- **Building the installer yourself** now takes the version from `APP_VERSION` automatically, instead of a separate number in `installer.iss` that could go stale.

### Removed
- **VOD markers** and the *"Add a VOD marker when the game changes"* setting.

### Fixed
- **Hiding a game and bringing it back** no longer leaves the Games tab stuck on an empty *Hidden* view. The game reappears right away.
- **Missing covers and icons:** art saved at an older size is made again once, instead of showing an empty tile.
- **Overwatch:** Blizzard renamed Overwatch 2 to *Overwatch* in February 2026. The app now shows it as Overwatch and finds its Twitch category and cover whether Twitch or Steam list it as "Overwatch" or "Overwatch 2". Your library entry, hidden-games entry and game profile move to the new name by themselves. Renamed games are a short list in the code, so future renames are a one-line fix.

## [2.0.1] - 2026-12-18

### Added
- **Minecraft: Java Edition** is detected. It runs as `javaw.exe` or `java.exe`, so the app checks the title of that process's game window ("Minecraft 1.21", "Minecraft* 1.20.1"…), even when the window appears long after the process starts. Launchers, the server window and other Java programs are ignored.
- **Game profiles:** an optional stream title and tags per game. Hover over a game (list or grid) and click the pencil.
  - Applied with the category each time you launch that game. Empty fields are never sent, and games without a profile never touch your title or tags.
  - Nothing is restored when the game closes. Twitch's limits are checked in the dialog: a 140-character title, and up to 10 tags of 25 letters or numbers each.
  - Saved in `game_profiles.json`, so a rescan never loses them.
- **"Only switch while I'm live"** setting, off by default. When it's on, nothing changes on Twitch until you're live, which is checked about once a minute. Going live with a game already running applies its category and profile within about a minute. The *Now playing* card says "Waiting for you to go live".
- **VOD markers:** after the category changes, a stream marker such as "Now playing: Elden Ring" is added so the moment is easy to find in your VOD. On by default (*"Add a VOD marker when the game changes"*). There's no marker when nothing really changed, and a failed marker (offline, VODs off) is silent.

### Changed
- **Your own category choice is respected.** When a game closes, or when you alt-tab back to a game that was already running, the app first reads your channel's category. It only changes it if it's still the one the app set. If you picked something else on Twitch, it's left alone. Launching a game still sets its category.
- **The Twitch page scrolls,** so every setting stays reachable in small windows.
- The `channel:manage:broadcast` permission is now used for the title, tags and stream markers as well as the category. **No new permission is needed,** and you don't have to reconnect.

### Fixed
- **Two games running:** the category now follows the game you're actually playing. If you focus another running game for 15 seconds in a row, it switches to it. Focusing OBS, Discord or a browser keeps the current game. Before, the first game kept the category for as long as it was open.
- **Wrong Twitch categories:** a game is only matched to a category with the same name, or the same name with an edition suffix such as "Definitive Edition" or "GOTY". A different sequel is never a match ("Portal 2" is not "Portal", and "Hades" is not "Hades II"). Anything else uses *Games + Demos*, and those games are looked up again after 3 days. Network errors are no longer cached, and saved categories from 2.0.0 that break these rules are looked up again.

### Security
- **The updater only accepts the real installer.** It downloads only a release file named exactly `TwitchGameChangerInstaller.exe`, and never falls back to another `.exe`.
- **Updates are verified before they run.** The installer's SHA-256 is checked against the release's `SHA256SUMS.txt`. If the checksum is missing, broken or different, the file is deleted, nothing runs, and the app points you to the release page. Downloads are HTTPS only, including redirects.

## [2.0.0] - 2026-12-04

A complete rebuild with a new look, much better game detection, an easier and safer Twitch sign-in, and a lighter app.

### Added
- **Get started checklist** on the Library page: *Connect Twitch → Find your games → Turn on detection*. It shows one "do this next" button and disappears once setup is done.
- **"Now playing" card**, showing the running game, the current Twitch category and when it last changed (for example "Updated 2 min ago").
- **Game icons** in the list and on the "Now playing" card, taken from each game's own exe.
- **Grid view with cover banners**, switched on from a list/grid button next to the search box.
  - Covers come from Steam's local cache first, then Steam's image server, then Twitch box art.
  - Games without art get a generated cover.
  - Hovering over a card lifts it and shows its hide button. Running games get a *PLAYING* badge.
- **New platforms:** EA app and Ubisoft Connect.
- **Recognition of 50+ popular games by process name.** VALORANT, CS2, League of Legends, Fortnite, Apex Legends and others are detected even if a scan never found them.
- **Platform filter chips** with a count per platform, and a "+N more" menu when there are many.
- **Undo** when hiding a game.
- **Settings:**
  - "Switch to Just Chatting when I close a game".
  - "Show a notification when a game is detected". Notifications are silent, so nothing makes a sound on stream.
- **Single instance:** opening the app again brings up the copy that's already running.
- **Automatic first scan** on first launch.
- **Retries:** category changes are retried automatically if you're briefly offline.
- **Release workflow** (`.github/workflows/release.yml`) that builds the exe and installer on GitHub and publishes them.
- **Tests** for the scanners and the Twitch logic (`tools/test_scan.py`, `tools/test_twitch.py`).

### Changed
- **New design:**
  - Black and gray gradients, with icons from Lucide and Simple Icons instead of emojis.
  - Animations: the menu highlight slides between pages, pages slide in, list rows fade in, and buttons and switches animate.
  - A dark Windows title bar, plain-language messages, and sharp text on high-DPI screens.
- **Detection by install folder:** any game process started from a game's folder counts as that game. Launchers, crash reporters, anti-cheat and installers are ignored. This replaces the hard-coded special cases for Marvel Rivals, VALORANT and Fortnite.
- **Smarter scanners for every platform:**
  - **Steam:** reads every library folder, and skips tools, soundtracks, Proton, redistributables and dedicated servers.
  - **Epic Games:** uses the launch exe from each game's manifest, and skips DLC, Unreal Engine and broken installs.
  - **GOG:** checks both registry views and skips DLC.
  - **Riot Games:** reads Riot's own install metadata.
  - **Battle.net:** reads installed programs, so custom folders work, and names Overwatch "Overwatch 2".
  - **Xbox:** reads the Xbox app's `.GamingRoot` file and each game's `MicrosoftGame.config` for its real name and exe.
- **Switching between two running games:** when you close one, the category moves to the other instead of jumping to Just Chatting.
- **Twitch category lookup:** exact name first (`helix/games`), then the closest match. Results are cached, so each game is looked up only once.
- **Twitch sign-in:**
  - "Connect with Twitch" opens twitch.tv with the code already filled in.
  - A live countdown shows how long the code is valid.
  - Failures get clear messages (declined, expired, offline, Twitch error) and a "Try again" button.
  - After connecting, the app switches itself on and sets the category for the game you're playing.
- **Twitch tokens** are checked with `oauth2/validate` once an hour, and refreshed automatically before they expire.
- **Build:**
  - Folder build instead of a single exe, so it starts faster and antivirus tools flag it far less.
  - The exe now carries version details, read from `APP_VERSION`.
- **Installer:**
  - Installs for the current user by default, so there's no admin prompt and silent updates work. "All users" is still available.
  - Asks before deleting your data when uninstalling.
  - The output file is named `TwitchGameChangerInstaller.exe`.

### Removed
- **All third-party packages.** `requests`, `psutil`, `pystray`, `Pillow` and `cryptography` are replaced by the Python standard library, plus Windows APIs through `ctypes`. The download is smaller and the app starts faster.
- **The full-drive Marvel Rivals scan**, which walked every drive up to six folders deep. Folder detection makes it unnecessary.
- **Forced `gc.collect()` calls** in the monitor loop.

### Fixed
- **Update checks** ran every 60 seconds instead of once a day.
- **Xbox:** games in the default `XboxGames` folder were never found.
- **Riot:** the scan listed every file in every Riot game folder, which made scans slow.
- **Closing one of two running games** switched the category to Just Chatting while the other game was still running.
- **The Twitch sign-in window** was created from a background thread, which could freeze or crash the app.
- **The installer** force-closed every `python.exe` and `pythonw.exe` on the PC, not just this app.
- **The tray icon** disappeared when `icon.ico` wasn't next to the exe. It's now bundled, with the exe's own icon as a fallback.
- **Two copies** of the app could run at the same time and both change the category.

### Security
- **Twitch's device sign-in.** Your password never touches the app, and no secret key is built into it.
- **Token checks.** A new sign-in is saved only after Twitch confirms the token was issued to this app with exactly the `channel:manage:broadcast` permission. The hourly check signs you out if that permission is removed.
- **Encryption.** Tokens are encrypted with Windows DPAPI plus an app-specific secret, replacing the old machine-ID key.
- **Where tokens go.** They're only ever sent to `id.twitch.tv` and `api.twitch.tv`, and only over HTTPS. Only twitch.tv activation links are opened.
- **Disconnecting** cancels the token with Twitch.

### Upgrade notes
- Run the new installer over 1.x. Your game library, hidden games and settings are kept.
- Your 1.x Twitch sign-in may not carry over, because it was encrypted with the `cryptography` package. If not, the Twitch tab asks you to connect again. It takes about 10 seconds.

## [1.0.6] and earlier

- First releases: Windows app that changes the Twitch category to the running game, and back to *Just Chatting* when it closes.
- Game scanning for Steam, Epic Games, GOG, Riot Games, Battle.net and Xbox, plus games added by hand.
- Twitch device sign-in with automatic token refresh.
- Library search, platform filter, excluded-games manager, tray icon, start with Windows, and auto-updater.

[1.0]: https://github.com/abdullah-alk/gamecue/compare/2.0.2...v1.0
[2.0.2]: https://github.com/abdullah-alk/gamecue/compare/2.0.1...v2.0.2
[2.0.1]: https://github.com/abdullah-alk/gamecue/compare/2.0.0...2.0.1
[2.0.0]: https://github.com/abdullah-alk/gamecue/compare/1.0.6...2.0.0
[1.0.6]: https://github.com/abdullah-alk/gamecue/releases/tag/1.0.6
