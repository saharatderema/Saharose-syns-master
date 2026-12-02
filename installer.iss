; ============================================================
; SAHARose Sync Master v1.0.0 - Inno Setup Script
; Creates: installer\Setup_SAHARoseSyncMaster.exe
; ============================================================

#define AppName "SAHARose Sync Master"
#define AppVersion "1.0.0"
#define AppPublisher "SAHARose"
#define AppExeName "SAHARoseSyncMaster.exe"

[Setup]
AppId={{8F3A6B21-5C7D-4E9A-B1D2-7A9C4E5F6B30}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\SAHARoseSyncMaster
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=installer
OutputBaseFilename=Setup_SAHARoseSyncMaster
SetupIconFile=app_icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
DisableDirPage=no
AllowNoIcons=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "สร้างไอคอนบนหน้าจอ Desktop"; GroupDescription: "ไอคอนเพิ่มเติม:"; Flags: checkedonce
Name: "autostart"; Description: "เปิดโปรแกรมอัตโนมัติทุกครั้งที่เปิดเครื่อง Windows (Auto-Start)"; GroupDescription: "ตัวเลือกเพิ่มเติม:"

[Files]
Source: "dist\SAHARoseSyncMaster\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "config.example.json"; DestDir: "{app}"; DestName: "config.json"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "setup_district_db.sql"; DestDir: "{app}"; Flags: ignoreversion
Source: "setup_hostatom_db.sql"; DestDir: "{app}"; Flags: ignoreversion
Source: "sql\setup_mapping_primary_keys.sql"; DestDir: "{app}\sql"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\โฟลเดอร์โปรแกรม"; Filename: "{app}"
Name: "{group}\ถอนการติดตั้ง {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: autostart

[Run]
Filename: "{app}\{#AppExeName}"; Description: "เปิดใช้งาน {#AppName} ทันที"; Flags: nowait postinstall skipifsilent
