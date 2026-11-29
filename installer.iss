; ============================================================
; SAHARose Sync Master v1.0.0 - Inno Setup Script
; Creates: Output\SAHARose_Sync_Master_v1.0.0_Setup.exe
; ============================================================

#define AppName "SAHARose Sync Master"
#define AppVersion "1.0.0"
#define AppPublisher "SAHARose"
#define AppExeName "SAHARose_Sync_Master.exe"
#define SourceDir "d:\xampp\htdocs\www\bypass"

[Setup]
AppId={{8F3A6B21-5C7D-4E9A-B1D2-7A9C4E5F6B30}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName=C:\SAHARose_Sync_Master
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#SourceDir}\Output
OutputBaseFilename=SAHARose_Sync_Master_v1.0.0_Setup
SetupIconFile={#SourceDir}\app_icon.ico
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
Source: "{#SourceDir}\dist\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#SourceDir}\setup_district_db.sql"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\setup_hostatom_db.sql"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\โฟลเดอร์โปรแกรม"; Filename: "{app}"
Name: "{group}\ถอนการติดตั้ง {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: autostart

[Run]
Filename: "{app}\{#AppExeName}"; Description: "เปิดใช้งาน {#AppName} ทันที"; Flags: nowait postinstall skipifsilent
