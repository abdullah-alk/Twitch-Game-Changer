; --- GameCue (was Twitch Game Changer) installer (Inno Setup 6, free: https://jrsoftware.org/isinfo.php) ---
;
; Build the app first:   pyinstaller GameCue.spec
; Then compile this file in Inno Setup (or:  iscc installer.iss). The version is read from APP_VERSION.
;
; - Installs for the current user by default: no admin / UAC prompt, and silent
;   auto-updates just work. People can still pick "all users" on the first page.
; - Upgrading from 1.x keeps working: Setup reuses the previous install mode/folder.
; - Only ever closes GameCue itself - never other programs.

#define MyAppName "GameCue"
#define OldAppName "Twitch Game Changer"
; The version comes from APP_VERSION in GameCue.py, so a local build can never carry a
; stale number. The release workflow passes /DMyAppVersion=... itself, which skips this.
#ifndef MyAppVersion
  #define MyAppVersion ""
  #define VerFile
  #define VerLine
  ; #expr assigns the outer variables: in Inno Setup 7 a #define inside a #sub stays local to it
  #sub ReadVersionLine
    #expr VerLine = FileRead(VerFile)
    #if Pos('APP_VERSION = "', VerLine) == 1
      #expr MyAppVersion = Copy(VerLine, 16, Pos('"', Copy(VerLine, 16)) - 1)
    #endif
  #endsub
  #for {VerFile = FileOpen(AddBackslash(SourcePath) + "GameCue.py"); \
        VerFile && !FileEof(VerFile) && MyAppVersion == ""; ""} ReadVersionLine
  #if VerFile
    #expr FileClose(VerFile)
  #endif
  #if MyAppVersion == ""
    #error Couldn't read APP_VERSION from GameCue.py
  #endif
#endif
#define MyAppPublisher "M84T1"
#define MyAppURL "https://github.com/abdullah-alk/gamecue"
#define MyAppExeName "GameCue.exe"
#define OldAppExeName "TwitchGameChanger.exe"

[Setup]
; Same AppId as Twitch Game Changer, so GameCue replaces it instead of installing twice
AppId={{A1B2C3D4-E5F6-7890-ABCD-EF1234567890}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\GameCue
DefaultGroupName={#MyAppName}
; an upgrade would otherwise keep using the old name's Start menu folder
UsePreviousGroup=no
DisableProgramGroupPage=yes
AllowNoIcons=yes
; per-user install by default; "all users" still offered in a dialog
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
UsePreviousPrivileges=yes
OutputDir=Output
; the app's auto-updater looks for exactly this name (INSTALLER_ASSET)
OutputBaseFilename=GameCueInstaller
SetupIconFile=Gamecue.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
; Not ultra64: that build is flagged by Microsoft Defender's machine-learning check (Bearfoos.A!ml)
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
WizardSizePercent=110
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} Setup
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
; close the running app (via Windows Restart Manager) and start it again after updating
CloseApplications=yes
CloseApplicationsFilter={#MyAppExeName}
RestartApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startupicon"; Description: "Start automatically with &Windows (recommended)"; GroupDescription: "Startup:"

[InstallDelete]
; 1.x was a single exe; 2.x is a folder build - remove leftovers from older versions
Type: files; Name: "{app}\TwitchGameChangerInstaller_Update.exe"
Type: filesandordirs; Name: "{app}\_internal"
Type: files; Name: "{app}\icon.ico"
Type: files; Name: "{app}\{#OldAppExeName}"
; shortcuts under the old name (new ones are made below)
Type: files; Name: "{autostartup}\{#OldAppName}.lnk"
Type: files; Name: "{autodesktop}\{#OldAppName}.lnk"
Type: files; Name: "{autoprograms}\{#OldAppName}\{#OldAppName}.lnk"
Type: dirifempty; Name: "{autoprograms}\{#OldAppName}"

[Files]
Source: "dist\GameCue\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "Gamecue.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\Gamecue.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\Gamecue.ico"; Tasks: desktopicon
Name: "{autostartup}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--startup"; Tasks: startupicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Open {#MyAppName} now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /IM {#MyAppExeName} /F"; Flags: runhidden; RunOnceId: "StopApp"

[Code]
// Make sure the app isn't running before files are replaced. Only our own exe (new or old name) is
// touched; Restart Manager (CloseApplications above) normally handles this already.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Result := '';
  Exec(ExpandConstant('{cmd}'), '/C taskkill /IM {#MyAppExeName} & taskkill /IM {#OldAppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(800);
  Exec(ExpandConstant('{cmd}'), '/C taskkill /IM {#MyAppExeName} /F & taskkill /IM {#OldAppExeName} /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

// Ask before deleting the user's games, settings and sign-ins.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{userappdata}\TwitchGameChanger');
    // silent uninstalls always keep the data
    if DirExists(DataDir) and (not UninstallSilent) then
      if MsgBox('Also delete your game library, settings and sign-ins?' + #13#10 + #13#10 +
                'Choose No to keep them for a future reinstall.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
