; Abridge Windows Setup Wizard (Inno Setup)
#define MyAppName "Abridge"
#define MyAppVersion "0.2.0"
#define MyAppPublisher "itsF4LCON"
#define MyAppURL "https://github.com/itsF4LCON/Abridge"
#define MyAppExeName "Abridge.exe"
#ifndef SourceDir
  #define SourceDir "..\dist\Abridge"
#endif

[Setup]
AppId={{8E9D5C42-3B1A-4D7E-9A2F-4C6B1D8E9A12}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=Abridge-Setup-{#MyAppVersion}
SetupIconFile=..\assets_abridge.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"
Name: "vcamdriver"; Description: "Install Abridge Webcam virtual camera driver (no OBS required)"; GroupDescription: "Virtual Camera:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
; Set DirectShow FriendlyName to "Abridge Webcam" after registering UnityCaptureFilter64.dll
Root: HKLM64; Subkey: "SOFTWARE\Classes\CLSID\{{860BB310-5D01-11d0-BD3B-00A0C911CE86}}\Instance\{{5C2CD55C-92AD-4999-8666-912BD3E70010}}"; ValueType: string; ValueName: "FriendlyName"; ValueData: "Abridge Webcam"; Tasks: vcamdriver
Root: HKLM64; Subkey: "SOFTWARE\Classes\CLSID\{{5C2CD55C-92AD-4999-8666-912BD3E70010}}"; ValueType: string; ValueName: ""; ValueData: "Abridge Webcam"; Tasks: vcamdriver

[Run]
; Register the bundled virtual webcam driver silently during setup
Filename: "{sys}\regsvr32.exe"; Parameters: "/s ""{app}\_internal\drivers\UnityCaptureFilter64.dll"""; Flags: runhidden waituntilterminated; Tasks: vcamdriver
; Re-apply the FriendlyName right after regsvr32 (since regsvr32 writes "Unity Video Capture")
Filename: "{sys}\reg.exe"; Parameters: "add ""HKLM\SOFTWARE\Classes\CLSID\{{860BB310-5D01-11d0-BD3B-00A0C911CE86}}\Instance\{{5C2CD55C-92AD-4999-8666-912BD3E70010}}"" /v FriendlyName /t REG_SZ /d ""Abridge Webcam"" /f"; Flags: runhidden waituntilterminated; Tasks: vcamdriver
Filename: "{sys}\reg.exe"; Parameters: "add ""HKLM\SOFTWARE\Classes\CLSID\{{5C2CD55C-92AD-4999-8666-912BD3E70010}}"" /ve /t REG_SZ /d ""Abridge Webcam"" /f"; Flags: runhidden waituntilterminated; Tasks: vcamdriver
; Launch Abridge at the end of the wizard
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\regsvr32.exe"; Parameters: "/s /u ""{app}\_internal\drivers\UnityCaptureFilter64.dll"""; Flags: runhidden waituntilterminated; RunOnceId: "UnregAbridgeVCam"
