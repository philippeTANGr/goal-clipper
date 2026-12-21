; 进球视频剪辑 GoalClipper 安装包脚本
; 生成：ISCC.exe packaging\GoalClipper.iss
; 产物：release\Setup-GoalClipper-20261130.exe

#define AppName "进球视频剪辑"
#define AppVersion "2026.12.21"
#define AppExe "GoalClipper.exe"
#define AppId "{{8E5C2B7A-3F61-4C2E-9B0A-71D4C5A6E3F9}"
; 待打包的程序目录（含 exe、内置模型、ffmpeg、说明文档）
#define SrcDir "D:\GoalClipper"

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=GoalClipper
DefaultDirName={autopf}\GoalClipper
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\release
OutputBaseFilename=Setup-GoalClipper-20261221
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
AllowNoIcons=yes
VersionInfoVersion=2026.12.21.0
VersionInfoCompany=GoalClipper
VersionInfoDescription={#AppName} 安装程序
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}

[Languages]
Name: "chs"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{group}\安装与使用说明"; Filename: "{app}\安装与使用说明.txt"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "立即启动 {#AppName}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\安装与使用说明.txt"; Description: "查看安装与使用说明"; Flags: postinstall shellexec unchecked
