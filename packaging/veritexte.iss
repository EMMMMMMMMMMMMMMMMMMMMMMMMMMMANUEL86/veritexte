; Installateur Windows de VériTexte (Inno Setup 6).
; Construction : pyinstaller packaging\veritexte.spec, puis
;   iscc /DAppVersion=0.6.0 packaging\veritexte.iss
; Installation pour l'utilisateur seul, sans droits d'administrateur.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6F1A2C3D-8B4E-4F5A-9C7D-2E3F4A5B6C7D}
AppName=VériTexte
AppVersion={#AppVersion}
AppVerName=VériTexte {#AppVersion}
AppPublisher=VériTexte
DefaultDirName={autopf}\VeriTexte
DefaultGroupName=VériTexte
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=VeriTexte-{#AppVersion}-Windows-installation
SetupIconFile=build-icons\veritexte.ico
UninstallDisplayIcon={app}\VeriTexte.exe
UninstallDisplayName=VériTexte
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\VeriTexte\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\VériTexte"; Filename: "{app}\VeriTexte.exe"
Name: "{group}\{cm:UninstallProgram,VériTexte}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\VériTexte"; Filename: "{app}\VeriTexte.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VeriTexte.exe"; Description: "{cm:LaunchProgram,VériTexte}"; Flags: nowait postinstall skipifsilent

; La base de comparaison et les modèles (%LOCALAPPDATA%\VeriTexte) sont gardés à la
; désinstallation : ils servent si l'application est réinstallée.
