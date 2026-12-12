; Inno Setup 6 script for the Gapbox installer. Built by tools/build-release.ps1, which passes:
;   /DAppVersion=<VERSION>  /DAppDir=<PyInstaller output folder>  /DOutDir=<release folder>
;   /DWizardImage=<tall wizard image>
; Defaults below let it also compile on its own from this folder.

#define AppName "Gapbox"
#define AppExe "Gapbox.exe"
#define AppUrl "https://github.com/drakeoriginal/gapbox"
#ifndef AppVersion
  #define AppVersion Trim(FileRead(FileOpen(AddBackslash(SourcePath) + "..\VERSION")))
#endif
#ifndef AppDir
  #define AppDir AddBackslash(SourcePath) + "..\out\build\dist\Gapbox"
#endif
#ifndef OutDir
  #define OutDir AddBackslash(SourcePath) + "..\out\release"
#endif
#ifndef WizardImage
  #define WizardImage AddBackslash(SourcePath) + "..\assets\branding\gapbox_icon-256.png"
#endif

[Setup]
; Never change AppId: it ties upgrades and the uninstaller to earlier versions.
AppId={{6B0E3F1A-4C7D-4E59-9A2B-8D1F5C3E7A90}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=drakeoriginal
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}/security/advisories/new
AppUpdatesURL={#AppUrl}/releases
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} installer
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 2004 or newer (Hyper-V and HCS features Gapbox relies on)
MinVersion=10.0.19041
LicenseFile=..\LICENSE
OutputDir={#OutDir}
OutputBaseFilename=GapboxSetup-{#AppVersion}
SetupIconFile=gapbox.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern dark windows11 hidebevels
WizardBackColor=#0F0E11
WizardImageFile={#WizardImage}
WizardSmallImageFile=..\assets\branding\gapbox_icon-256.png
Compression=lzma2/ultra64
SolidCompression=yes
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel2=This installs [name/ver] on this PC.%n%nGapbox runs Windows games in a virtual machine that has no network connection. When the installer finishes, Gapbox opens and guides you through a one-time setup.%n%nClose other programs before you continue.

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"

[InstallDelete]
; Clear the runtime of an earlier version so no stale files are left behind.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#AppDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "Gapbox.App"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "Gapbox.App"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName}"; Flags: nowait postinstall skipifsilent runasoriginaluser

[UninstallRun]
; Stop the elevated runner if it is still going, so its files can be removed.
Filename: "{sys}\taskkill.exe"; Parameters: "/F /T /IM {#AppExe}"; Flags: runhidden; RunOnceId: "StopGapbox"

[Code]
#include "datafolder.iss"

// The data folders (virtual disks, downloads, settings) are kept unless their removal is confirmed. A data folder
// moved to another drive is named in the default folder's config.json, so it is read before anything is removed.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data, Moved, Where: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Data := ExpandConstant('{commonappdata}\{#AppName}');
    Moved := GapboxMovedData(Data);
    if not DirExists(Moved) then
      Moved := '';
    if UninstallSilent or (not DirExists(Data) and (Moved = '')) then
      Exit;
    Where := Data;
    if Moved <> '' then
      if DirExists(Data) then
        Where := Data + ' and ' + Moved
      else
        Where := Moved;
    if MsgBox('Remove your Gapbox data too?' + #13#10 + #13#10 +
              'This deletes the virtual machine disks, the Windows download and the settings in ' + Where + '.',
              mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    begin
      if Moved <> '' then
        GapboxRemoveData(Moved);
      if DirExists(Data) then
        DelTree(Data, True, True, True);
    end;
  end;
end;
