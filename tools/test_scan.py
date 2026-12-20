import os, sys, json, types, tempfile, importlib
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
T = tempfile.mkdtemp()
def mk(*p):
    path = os.path.join(T, *p); os.makedirs(path, exist_ok=True); return path
def wr(path, text, enc="utf-8"):
    os.makedirs(os.path.dirname(path), exist_ok=True); open(path, "w", encoding=enc).write(text)

# ---- fake winreg
REG = {}
class Key:
    def __init__(s, path): s.path = path
    def __enter__(s): return s
    def __exit__(s, *a): pass
fw = types.ModuleType("winreg")
fw.HKEY_LOCAL_MACHINE, fw.HKEY_CURRENT_USER = "HKLM", "HKCU"
fw.KEY_READ, fw.KEY_WOW64_64KEY, fw.KEY_WOW64_32KEY = 1, 0x100, 0x200
def OpenKey(h, path, res=0, access=0):
    k = (h if isinstance(h, str) else h.path) + "\\" + path if isinstance(h, str) else h.path + "\\" + path
    k = k.lower()
    if not any(r == k or r.startswith(k + "\\") for r in REG): raise OSError
    return Key(k)
def QueryValueEx(k, n):
    try: return (REG[k.path][n], 1)
    except KeyError: raise OSError
def EnumKey(k, i):
    subs = sorted({r[len(k.path)+1:].split("\\")[0] for r in REG if r.startswith(k.path + "\\")})
    if i >= len(subs): raise OSError
    return subs[i]
fw.OpenKey, fw.QueryValueEx, fw.EnumKey = OpenKey, QueryValueEx, EnumKey
def reg(_k, **vals): REG.setdefault(_k.lower(), {}).update(vals)

os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # APP_DIR is under APPDATA on Windows
import TwitchGameChanger as M
M.winreg = fw
M.IS_WIN = True  # only for Scanner.scan's guard

# ---- Steam
steam = mk("Steam"); lib2 = mk("D", "SteamLibrary")
reg(r"HKCU\Software\Valve\Steam", SteamPath=steam)
wr(os.path.join(steam, "steamapps", "libraryfolders.vdf"), '"libraryfolders"\n{\n "0"\n {\n  "path"  "%s"\n }\n "1"\n {\n  "path"  "%s"\n }\n}' % (steam.replace("\\","\\\\"), lib2))
def acf(lib, appid, name, inst):
    wr(os.path.join(lib, "steamapps", f"appmanifest_{appid}.acf"), '"AppState"\n{\n\t"appid"\t\t"%s"\n\t"name"\t\t"%s"\n\t"installdir"\t\t"%s"\n}' % (appid, name, inst))
    mk(lib, "steamapps", "common", inst)
acf(steam, 730, "Counter-Strike 2", "Counter-Strike Global Offensive")
acf(lib2, 2767030, "Marvel Rivals", "MarvelRivals")
acf(lib2, 228980, "Steamworks Common Redistributables", "Steamworks Shared")
acf(lib2, 1, "Wallpaper Engine", "wallpaper_engine")
acf(lib2, 2, "Half-Life 2: Soundtrack", "hl2ost")

# ---- Epic
os.environ["PROGRAMDATA"] = mk("ProgramData")
man = mk("ProgramData", "Epic", "EpicGamesLauncher", "Data", "Manifests")
fn_dir = mk("Epic Games", "Fortnite"); mr_dir = mk("Epic Games", "MarvelRivalsjKtnW")
json.dump({"DisplayName":"Fortnite","InstallLocation":fn_dir,"LaunchExecutable":"FortniteGame/Binaries/Win64/FortniteClient-Win64-Shipping.exe","AppCategories":["public","games","applications"],"AppName":"Fortnite","MainGameAppName":"Fortnite"}, open(os.path.join(man,"a.item"),"w"))
json.dump({"DisplayName":"Marvel Rivals","InstallLocation":mr_dir,"AppCategories":["games"]}, open(os.path.join(man,"b.item"),"w"))
json.dump({"DisplayName":"Unreal Engine","InstallLocation":mk("UE_5.4"),"AppCategories":["engines"]}, open(os.path.join(man,"c.item"),"w"))
json.dump({"DisplayName":"Some DLC","InstallLocation":fn_dir,"AppName":"dlc1","MainGameAppName":"Fortnite","AppCategories":["games"]}, open(os.path.join(man,"d.item"),"w"))
open(os.path.join(man,"e.item"),"w").write("not json")

# ---- GOG
w3 = mk("GOG Games", "The Witcher 3 Wild Hunt GOTY")
reg(r"HKLM\SOFTWARE\GOG.com\Games\1495134320", gameName="The Witcher® 3: Wild Hunt", path=w3, exe=os.path.join(w3, "bin", "x64", "witcher3.exe"))
reg(r"HKLM\SOFTWARE\GOG.com\Games\999", gameName="Witcher DLC", path=w3, exe="x.exe", dependsOn="1495134320")

# ---- Riot (metadata yaml)
val = mk("Riot Games", "VALORANT", "live")
wr(os.path.join(os.environ["PROGRAMDATA"], "Riot Games", "Metadata", "valorant.live", "valorant.live.product_settings.yaml"),
   'product_install_full_path: "%s"\nproduct_install_root: "x"\n' % val)

# ---- uninstall entries: Battle.net / EA / Ubisoft
ow = mk("Overwatch"); apex = mk("EA Games", "Apex"); acm = mk("Ubisoft Games", "Assassin's Creed Mirage")
U = r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
reg(U + r"\Overwatch", DisplayName="Overwatch", Publisher="Blizzard Entertainment", InstallLocation=ow)
reg(U + r"\Battle.net", DisplayName="Battle.net", Publisher="Blizzard Entertainment", InstallLocation=mk("Battle.net"))
reg(U + r"\{apex}", DisplayName="Apex Legends", Publisher="Electronic Arts", InstallLocation='"%s\\"' % apex)
reg(U + r"\EA app", DisplayName="EA app", Publisher="Electronic Arts", InstallLocation=mk("EA app"))
reg(U + r"\Uplay Install 7014", DisplayName="Assassin's Creed Mirage", Publisher="Ubisoft")
reg(r"HKLM\SOFTWARE\Ubisoft\Launcher\Installs\7014", InstallDir=acm + "/")
reg(U + r"\Broad", DisplayName="Weird Blizzard Thing", Publisher="Blizzard", InstallLocation=mk("Program Files (x86)"))

# ---- Xbox (.GamingRoot + MicrosoftGame.config)
drive = mk("drive")
data = b"RGBX" + (1).to_bytes(4, "little") + "XboxGames\x00".encode("utf-16-le")
open(os.path.join(drive, ".GamingRoot"), "wb").write(data)
fh5 = mk("drive", "XboxGames", "Forza Horizon 5", "Content")
wr(os.path.join(fh5, "MicrosoftGame.config"), '<?xml version="1.0"?><Game><ExecutableList><Executable Name="ForzaHorizon5.exe" Id="Game"/></ExecutableList><ShellVisuals DefaultDisplayName="Forza Horizon 5" /></Game>', enc="utf-16")
mk("drive", "XboxGames", "GameSave")  # no Content: ignored

sc = M.Scanner(); sc._drives = [drive]
labels = []
games = sc.scan(excluded={M.name_key("Hidden One")}, progress=labels.append)
for g in games: print(f"{g.name:28s} {g.platforms} dirs={len(g.dirs)} exes={[os.path.basename(e) for e in g.exes]}")
names = {g.name for g in games}
expect = {"Counter-Strike 2","Marvel Rivals","Fortnite","The Witcher 3: Wild Hunt","VALORANT","Overwatch","Apex Legends","Assassin's Creed Mirage","Forza Horizon 5"}
assert names == expect, names ^ expect
mr = next(g for g in games if g.name == "Marvel Rivals"); assert mr.platforms == ["Steam","Epic Games"] and len(mr.dirs) == 2
assert labels == ["Steam","Epic Games","GOG","Battle.net","Riot Games","Xbox","EA","Ubisoft"]

# ---- monitor matching
mon = M.Monitor(lambda *a: None)
mon.set_games(games, set())
mr_exe = os.path.join(mr.dirs[1], "MarvelGame", "Marvel", "Binaries", "Win64", "Marvel-Win64-Shipping.exe")
assert mon.match(mr_exe) == "Marvel Rivals"
assert mon.match(os.path.join(mr.dirs[0], "MarvelRivals_Launcher.exe")) is None  # launcher ignored
assert mon.match(os.path.join(fn_dir, "FortniteGame/Binaries/Win64/FortniteClient-Win64-Shipping.exe")) == "Fortnite"
assert mon.match(os.path.join(fn_dir, "UnityCrashHandler64.exe")) is None
assert mon.match("/somewhere/else/VALORANT-Win64-Shipping.exe") == "VALORANT"   # known exe, unscanned location
assert mon.match("/opt/Rust/RustClient.exe") == "Rust"
assert mon.match("/usr/bin/bash") is None
assert mon.match(os.path.join(val, "ShooterGame", "Binaries", "Win64", "VALORANT-Win64-Shipping.exe")) == "VALORANT"
mon.set_games(games, {M.name_key("Rust")})
assert mon.match("/opt/Rust/RustClient.exe") is None  # hidden games are not detected via known exes either

# ---- v1 cache migration + broad dir guard
g = M.Game.from_dict({"name":"Old","path":"C:/Games/Old","platform":"Steam + Epic Games","exe_path":"C:/Games/Old/old.exe","alt_paths":["D:/Old2","D:/Old2/x.exe"]})
assert g.platforms == ["Steam","Epic Games"] and len(g.dirs) == 2 and len(g.exes) == 2, (g.dirs, g.exes)
assert not M.is_specific_dir("/") and not M.is_specific_dir(os.path.expanduser("~"))
assert M.parse_version("v2.0.10") > M.parse_version("2.0.9")
print("ALL SCANNER TESTS PASSED")
