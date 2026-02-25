; ============================================
; Elysium Node - Inno Setup Installer Script
; ============================================
; Build: iscc elysium_setup.iss
; Requires: Inno Setup 6.x (https://jrsoftware.org/isinfo.php)

#define MyAppName "Elysium"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Elysium Network"
#define MyAppURL "https://elysium.network"
#define MyAppExeName "ElysiumNode.exe"

[Setup]
AppId={{B8F3A2E1-7D4C-4E5F-9A1B-3C6D8E2F4A7B}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={localappdata}\Elysium
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=ElysiumSetup
SetupIconFile=images\elysium_icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
WizardImageFile=images\wizard_image.bmp
WizardSmallImageFile=images\wizard_small.bmp
VersionInfoVersion={#MyAppVersion}.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=Elysium Node Installer
VersionInfoProductName={#MyAppName}
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "portuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; Main executable
Source: "dist\ElysiumNode.exe"; DestDir: "{app}"; Flags: ignoreversion

; Python source files (used by the embedded runtime)
Source: "elysium_app.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "elysium_node.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "elysium_runner.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "elysium_crypto.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "elysium_logging.py"; DestDir: "{app}"; Flags: ignoreversion

; ELS ML SDK library
Source: "els\*"; DestDir: "{app}\els"; Flags: ignoreversion recursesubdirs createallsubdirs

; Images and assets
Source: "images\elysium_icon.ico"; DestDir: "{app}\images"; Flags: ignoreversion
Source: "images\els_logo_cropped.png"; DestDir: "{app}\images"; Flags: ignoreversion
Source: "images\els_logo-removebg-preview.png"; DestDir: "{app}\images"; Flags: ignoreversion

; Config template (don't overwrite if exists)
Source: "elysium_config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\images\elysium_icon.ico"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\images\elysium_icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Clean up runtime, jobs, workspace, and configs on uninstall
Type: filesandordirs; Name: "{app}\elysium_runtime"
Type: filesandordirs; Name: "{app}\jobs"
Type: filesandordirs; Name: "{app}\workspace"
Type: filesandordirs; Name: "{app}\models"
Type: filesandordirs; Name: "{app}\logs"
Type: files; Name: "{app}\elysium_config.json"
Type: files; Name: "{app}\.first_run_complete"
Type: files; Name: "{app}\master_public_key.pem"
Type: dirifempty; Name: "{app}"

[Code]
// Show a custom message after uninstall completes
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    // Remove any leftover directories
    DelTree(ExpandConstant('{app}\elysium_runtime'), True, True, True);
    DelTree(ExpandConstant('{app}\jobs'), True, True, True);
    DelTree(ExpandConstant('{app}\workspace'), True, True, True);
    DelTree(ExpandConstant('{app}'), True, True, True);
  end;
end;
