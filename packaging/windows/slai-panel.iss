; Inno Setup 6 script for the Windows installer (needs 6.3 or later for x64compatible).
; build.ps1 compiles it once PyInstaller has filled dist\SLAI Panel\:
;
;   iscc /DAppVersion=0.2.0 /DAppNumericVersion=0.2.0.0 "/DBuildDir=<repo>\dist\SLAI Panel"
;        "/DOutputDir=<repo>\dist" [/DChineseIsl=<path>\ChineseSimplified.isl] slai-panel.iss
;
; Saved as UTF-8 with a byte-order mark: without it the compiler reads the file in the system
; code page and the Chinese text is garbled.

#if Ver < EncodeVer(6, 3, 0, 0)
  #error Inno Setup 6.3 or later is required
#endif
#ifndef AppVersion
  #error Pass the version: iscc /DAppVersion=x.y.z slai-panel.iss
#endif
#ifndef BuildDir
  #define BuildDir "..\..\dist\SLAI Panel"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif

#define AppName "SLAI 算力面板"
#define AppExeName "SLAI Panel.exe"
#define RepoUrl "https://github.com/Beiciccc/slai-sensecore-panel"
#define RunKey "Software\Microsoft\Windows\CurrentVersion\Run"
#define RunValue "SLAI Panel"

; Simplified Chinese is not among the languages Inno Setup ships, so build.ps1 downloads the
; translation (pinned) and passes it in; a compiler that does ship it is used as is.
#ifdef ChineseIsl
  #define ChineseMessages ChineseIsl
#else
  #if FileExists(AddBackslash(CompilerPath) + "Languages\ChineseSimplified.isl")
    #define ChineseMessages "compiler:Languages\ChineseSimplified.isl"
  #endif
#endif

[Setup]
; Never change the AppId: upgrades and the uninstaller find the installation by it.
AppId={{8410C795-3F99-47AA-82E7-B6B7261EE895}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName} contributors
AppPublisherURL={#RepoUrl}
AppSupportURL={#RepoUrl}/issues
AppUpdatesURL={#RepoUrl}/releases
#ifdef AppNumericVersion
VersionInfoVersion={#AppNumericVersion}
#endif
VersionInfoDescription={#AppName} 安装程序
; Per-user install: no administrator rights, nothing outside the user's profile.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\SLAI Panel
DisableProgramGroupPage=yes
; Both task boxes start unticked on every run, upgrades and silent installs included. After
; installing, the app owns these settings (the tray menu switches autostart on and off), so
; the installer must not re-apply the choice remembered from an earlier install. An unticked
; task leaves an existing Run value and desktop shortcut as they are.
UsePreviousTasks=no
SetupIconFile=..\..\scpanel\desktop\icons\app.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
; Held by the running tray app (scpanel/desktop/win32.py); the demo copy holds the second one.
AppMutex=SCPanelDesktop,SCPanelDesktopDemo
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=SLAI-Panel-Setup-{#AppVersion}-x64
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=auto
SetupLogging=yes

[Languages]
#ifdef ChineseMessages
Name: "chinesesimplified"; MessagesFile: "{#ChineseMessages}"
#endif
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
; All texts used below are defined here for every language, so nothing depends on which
; standard messages a (third-party) translation happens to contain.
#ifdef ChineseMessages
chinesesimplified.ShortcutsGroup=附加快捷方式：
chinesesimplified.DesktopIconTask=创建桌面快捷方式
chinesesimplified.StartupGroup=启动选项：
chinesesimplified.AutostartTask=开机自动启动
chinesesimplified.LaunchNow=立即运行 {#AppName}
#endif
english.ShortcutsGroup=Additional shortcuts:
english.DesktopIconTask=Create a desktop shortcut
english.StartupGroup=Startup:
english.AutostartTask=Start automatically when I sign in (开机自动启动)
english.LaunchNow=Run {#AppName} now

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIconTask}"; GroupDescription: "{cm:ShortcutsGroup}"; Flags: unchecked
Name: "autostart"; Description: "{cm:AutostartTask}"; GroupDescription: "{cm:StartupGroup}"; Flags: unchecked

[InstallDelete]
; A newer build may drop files from the bundled runtime; start that folder afresh.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
; Same value the app's own "开机自动启动" switch writes (scpanel/desktop/autostart.py).
Root: HKCU; Subkey: "{#RunKey}"; ValueType: string; ValueName: "{#RunValue}"; ValueData: """{app}\{#AppExeName}"" --background"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchNow}"; Flags: nowait postinstall skipifsilent

[Code]
// The program a Run-key command starts: the quoted first word, or the text up to a space.
function RunTarget(const Command: String): String;
var
  P: Integer;
begin
  Result := Trim(Command);
  if (Length(Result) > 0) and (Result[1] = '"') then
  begin
    Delete(Result, 1, 1);
    P := Pos('"', Result);
    if P > 0 then
      Result := Copy(Result, 1, P - 1);
  end
  else
  begin
    P := Pos(' ', Result);
    if P > 0 then
      Result := Copy(Result, 1, P - 1);
  end;
end;

// The app can switch autostart on by itself, so the value may exist although the task was not
// ticked. Remove it whenever it starts this installation or a program that no longer exists;
// a copy run from source or from a portable folder keeps its own entry.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Command: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  if not RegQueryStringValue(HKEY_CURRENT_USER, '{#RunKey}', '{#RunValue}', Command) then
    Exit;
  if (Pos(Lowercase(ExpandConstant('{app}')), Lowercase(Command)) > 0) or
     not FileExists(RunTarget(Command)) then
    RegDeleteValue(HKEY_CURRENT_USER, '{#RunKey}', '{#RunValue}');
end;
