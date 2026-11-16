; OV 双层 PDF 转换器 - Inno Setup 安装脚本（简体中文向导）
; 升级机制：AppId 固定 → 新版安装包直接覆盖旧版（保留程序目录下的 data/ 与 logs/）
; 注意：本文件必须保存为 UTF-8 with BOM（中文字符串）。
;
; 版本号必须与 backend/app/version.py 的 APP_VERSION 一致！
; desktop/build_release.py 构建前会交叉校验，不一致会直接以中文报错停止构建。

#define MyAppName "OV双层PDF转换器"
#define MyAppVersion "1.2.3"
#define MyAppPublisher "OV"
#define MyAppExeName "OV双层PDF转换器.exe"
#define MyAppComments "把扫描件 / 图片 / PDF 转成可搜索的双层 PDF（可复制文字），本机离线运行、不联网。"

[Setup]
AppId={{8A1C3B2D-4E5F-46A0-9B8C-7D6E5F4A3B2C}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppComments={#MyAppComments}
DefaultDirName={localappdata}\Programs\{#MyAppName}
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
; 按当前用户安装：不需要管理员权限，也不弹 UAC
PrivilegesRequired=lowest
; 产物路径与 desktop/build_release.py 的约定一致（release/ 是编译产物目录，已 gitignore）
OutputDir=..\release\installer
OutputBaseFilename={#MyAppName}_Setup_{#MyAppVersion}
SetupIconFile=icon.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#MyAppName} {#MyAppVersion}
UninstallDisplayIcon={app}\{#MyAppExeName}
; 升级时若旧程序还在运行：让 Windows 重启管理器接管 + 安装前主动结束旧实例（见 [Code]）
CloseApplications=yes
RestartApplications=no
; 安装前展示「安装前必读」（首次怎么用、数据在哪、升级/卸载行为）
InfoBeforeFile=安装前必读.txt
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} 安装程序
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}

; 简体中文向导。相对路径以本 .iss 所在目录为基准（desktop\Languages\ChineseSimplified.isl）；
; Inno Setup 安装目录自带的 Languages 里没有简体中文，所以不能用 compiler: 前缀。
[Languages]
Name: "chinesesimplified"; MessagesFile: "Languages\ChineseSimplified.isl"

[Tasks]
; 默认勾选：普通用户几乎都要桌面图标
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加图标："

[Files]
; 绿色版目录（onedir：exe + _internal + 使用说明-先读我.txt）整体装进 {app}
Source: "..\release\green\{#MyAppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即运行 {#MyAppName}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\使用说明-先读我.txt"; Description: "查看使用说明（第一次用请先看）"; Flags: postinstall shellexec skipifsilent unchecked

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /F /IM ""{#MyAppExeName}"" /T >nul 2>&1"; Flags: runhidden; RunOnceId: "KillApp"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  // 升级/安装前关闭正在运行的实例，避免文件占用
  Exec(ExpandConstant('{cmd}'),
    '/C taskkill /F /IM "{#MyAppExeName}" /T >nul 2>&1',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := '';
end;
