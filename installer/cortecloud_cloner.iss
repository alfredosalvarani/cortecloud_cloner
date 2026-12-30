; Instalador Windows (Inno Setup) para o CorteCloud Cloner
#ifndef MyAppVersion
  #define MyAppVersion "0.1.0-beta"
#endif

[Setup]
AppId={{8F6E3D2C-9A14-4B7E-A2E1-7C4B9E30D115}
AppName=CorteCloud Cloner
AppVersion={#MyAppVersion}
AppPublisher=CorteCloud Cloner
DefaultDirName={autopf}\CorteCloud Cloner
DefaultGroupName=CorteCloud Cloner
DisableProgramGroupPage=yes
OutputDir=..\dist\installer
OutputBaseFilename=CorteCloudCloner-Setup-{#MyAppVersion}
SetupIconFile=..\assets\cloner.ico
UninstallDisplayIcon={app}\CorteCloudCloner.exe
Compression=lzma
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\CorteCloudCloner\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\CorteCloud Cloner"; Filename: "{app}\CorteCloudCloner.exe"
Name: "{group}\Desinstalar CorteCloud Cloner"; Filename: "{uninstallexe}"
Name: "{autodesktop}\CorteCloud Cloner"; Filename: "{app}\CorteCloudCloner.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\CorteCloudCloner.exe"; Description: "{cm:LaunchProgram,CorteCloud Cloner}"; Flags: nowait postinstall skipifsilent
