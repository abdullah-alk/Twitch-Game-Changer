# Twitch Game Changer 2.0

![Library](images/library.png)

## New look
- Black and gray design with gradients: gradient sidebar, a "Now playing" card and gradient dialogs, with a dark Windows title bar.
- Animations: the menu highlight slides between pages, pages slide in, list rows fade in one after another, buttons and switches animate, and the "detection on" dot pulses. When a game is detected the card glows green, and toasts slide in.
- Easier to read:
  - The "Now playing" card shows which game is running and which Twitch category is set right now (for example "Updated 2 min ago").
  - Every message is in plain words, like "Marvel Rivals detected" or "Sign-in expired - please reconnect".
  - Platform filter chips show a count for each platform, and an empty library shows a helpful message.
- Real icons instead of emojis: [Lucide](https://lucide.dev) (ISC) for the interface and [Simple Icons](https://simpleicons.org) (CC0) for the platform logos. They are built into `icons.py` as small PNGs, so the app doesn't need an image library.
- Text is sharp on high-DPI (125%, 150%, 200%) screens instead of blurry.
- Hiding a game is instant and has an **Undo** button. No more confirmation pop-ups.

## Game icons and grid view
![Grid](images/grid.png)
- **Every game shows its own icon** in the list and on the "Now playing" card. The icon comes from the game's main exe, which the app finds automatically and which works for Steam, Epic, Xbox and the other platforms.
- **A list/grid switch** next to the search box. Grid view shows a **cover banner** for every game:
  1. Steam's local cover cache. This covers both of Steam's folder layouts and needs no internet.
  2. Steam's public image server.
  3. Twitch box art, once Twitch is connected. A cover is only used when it matches the game exactly, so a game never gets the wrong cover.
  4. Otherwise, a clean generated cover.
- **Hovering over a card** lifts it slightly and shows its hide button. Running games get a green *PLAYING* badge.
- **Light on resources:**
  - Icons and covers are made once in the background and saved as small PNGs in `%APPDATA%\TwitchGameChanger\art`.
  - Images are only fetched for games you actually scroll to, and the list and grid only draw the rows on screen.
  - JPGs are converted with Windows' built-in GDI+, so the app still needs no extra packages.

## Connecting Twitch: easier and safer
![Twitch](images/twitch.png)
- **Click once to connect.** "Connect with Twitch" opens twitch.tv with your code already filled in. You check that the code matches, then click *Activate* and *Authorize*. The app notices by itself and comes back to the front, with no copying or typing.
- **"Get started" checklist** on the Library page: *Connect Twitch → Find your games → Turn on detection*. It shows one clear "do this next" button and disappears once everything is set up. After you connect, the app switches detection on, scans if your library is empty, and sets the category for the game you're playing right now.
- **Plain explanations at each step.** Before you connect, the app shows exactly what permission it asks for and why. While you approve, it shows a live countdown until the code expires. If something goes wrong it says what happened and offers "Try again": you declined, the code expired, there's no internet, or Twitch had an error.
- **Safety**
  - Uses Twitch's device sign-in, the flow Twitch recommends for desktop apps. Your password never touches the app, and no secret key is built into it.
  - Asks for **one permission only**, `channel:manage:broadcast`.
  - Before saving anything, the app checks with Twitch that the new token was issued **to this app** and has **only that permission**. Otherwise it throws the token away.
  - The hourly check with Twitch signs you out if that permission is ever removed.
  - The token is encrypted with Windows DPAPI plus an app-specific secret, so it's tied to your Windows account and to this app.
  - The token is only ever sent to `id.twitch.tv` or `api.twitch.tv`, and only over HTTPS. The app only opens activation links on twitch.tv.
  - Disconnecting cancels the sign-in on Twitch's side too.

## Better game detection
- **Detection by install folder.** Any process started from a game's folder counts as that game. This works for Marvel Rivals, VALORANT, Fortnite and Unreal "-Shipping" games without special code. Launchers, crash reporters, anti-cheat and installers are ignored.
- **Over 50 popular games are recognised by their process name**, even if a scan never found them (VALORANT, CS2, LoL, Apex, Overwatch 2, Rocket League and others).
- Per platform:
  - **Steam:** reads every library folder properly. Skips tools, soundtracks, Proton, redistributables, Wallpaper Engine and dedicated servers.
  - **Epic Games:** uses the launch exe from the manifest. Skips DLC, Unreal Engine and broken installs.
  - **GOG:** checks both registry views and skips DLC.
  - **Riot Games:** reads Riot's own install metadata, then falls back to looking for "Riot Games" folders.
  - **Battle.net:** reads installed programs, so custom install folders work. Overwatch is named "Overwatch 2".
  - **Xbox:** reads the Xbox app's `.GamingRoot` file and the default `XboxGames` folder (v1 never found that folder). It also uses the game's real name and exe from `MicrosoftGame.config`.
  - **New: EA app and Ubisoft Connect.**
- A game on several launchers shows up once and is detected from any of them.
- Switching between two running games now works. When the current game closes, the category moves to the other game instead of jumping to Just Chatting.
- Twitch categories are found by exact name first (`helix/games`), then by best match. The result is cached, so each game is looked up only once.
- If you're offline, category changes are retried automatically.

## Lighter
- **No third-party packages at all.** `requests`, `psutil`, `pystray`, `Pillow` and `cryptography` are replaced by the standard library: `urllib`, plus `ctypes` for the Windows APIs. The exe is smaller and starts faster.
- The monitor only checks *new* processes on each pass (v1 re-read every process every 4 s). The old forced `gc.collect()` calls are gone.
- Animations pause and the event loop slows down while the app sits in the tray.
- Measured on a test machine: about 0.3% of one CPU core while in the tray and about 45 MB of RAM.
- Only one copy runs at a time. Opening the app again just shows the window that's already running.

## Safer
- Tray notifications are **silent**, so they don't make a sound on your stream.

## Upgrading from 1.x
- Your games, hidden games and settings carry over.
- If your 1.x sign-in can't be read (it used the `cryptography` package), the Twitch tab asks you to connect again. You only have to do this once.

## Building the exe and installer (free)
You need two free tools: **Python 3.11+** (tick "Add Python to PATH") and **[Inno Setup 6](https://jrsoftware.org/isinfo.php)**.

1. Open a terminal in this folder and install PyInstaller:

   ```
   pip install pyinstaller
   ```

2. Build the app:

   ```
   pyinstaller TwitchGameChanger.spec
   ```

   The result is `dist\TwitchGameChanger\TwitchGameChanger.exe`.
3. Open `installer.iss` in Inno Setup and click **Build → Compile**. The installer is created at `Output\TwitchGameChangerInstaller.exe`.

**About the build:**
- It's a folder build, not one big exe. It starts faster and antivirus tools flag it far less.
- The exe carries version details under *Properties → Details*, read from `APP_VERSION`.
- Pillow and cryptography are kept out of the build even if they're installed on your PC.

**About the installer:**
- It installs for the current user by default, so there's no admin prompt, and silent auto-updates work. People can still choose "all users".
- Upgrading from 1.x works: it uses the same app ID and reuses the old install mode and folder.
- It only ever closes Twitch Game Changer. The 1.x installer also force-closed every Python program on the PC.
- When uninstalling, it asks whether to keep your games, settings and Twitch sign-in.

**Automatic releases on GitHub (free):**
- `.github/workflows/release.yml` builds the exe and the installer on GitHub's Windows machines, then attaches them to a release.
- To publish a version, set `APP_VERSION`, then push a matching tag (`git tag v2.0.1 && git push origin v2.0.1`). The build stops if the tag and `APP_VERSION` don't match.
- The workflow expects these files at the repository root. GitHub only runs workflows from the root `.github` folder.

**The "Windows protected your PC" warning** appears because the app isn't code-signed. Signing removes it:
- **SignPath.io** is free for open-source projects.
- **Azure Trusted Signing** costs about $10 a month.

The other tools:
- `tools/build_icons.py` rebuilds `icons.py`.
- `tools/test_scan.py` and `tools/test_twitch.py` test the scanners and the Twitch logic with fake data.
