; OV 双层 PDF 转换器 - Inno Setup 安装脚本
; 升级机制：AppId 固定 → 新版安装包直接覆盖旧版（保留用户配置与输出目录）
; 注意：本文件必须保存为 UTF-8 with BOM（中文字符串）

#define MyAppName "OV双层PDF转换器"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "OV"
#define MyAppExeName "OV双层PDF转换器.exe"

[Setup]
AppId={{8A1C3B2D-4E5F-46A0-9B8C-7D6E5F4A3B2C}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
; 产物路径与 desktop/build_release.py 的约定一致（release/ 是编译产物目录，已 gitignore）
OutputDir=..\release\installer
OutputBaseFilename={#MyAppName}_Setup_{#MyAppVersion}
SetupIconFile=icon.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExeName}

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加图标："; Flags: unchecked

[Files]
Source: "..\release\green\{#MyAppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即运行 {#MyAppName}"; Flags: nowait postinstall skipifsilent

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

// 原生窗口依赖 Edge WebView2 Runtime（Win11 内置，Win10 通常随 Edge 安装）。
// 缺失不阻断安装：启动器会自动降级为 Edge/Chrome 的“应用窗口”模式。
function WebView2Installed(): Boolean;
var
  Version: String;
begin
  Result :=
    RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) or
    RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) or
    RegQueryStringValue(HKCU, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (not WebView2Installed()) then
    MsgBox('未检测到 Microsoft Edge WebView2 运行时。' + #13#10 + #13#10 +
           '程序照常可用：会自动改用 Edge / Chrome 的“应用窗口”模式打开' +
           '（独立窗口、无地址栏、无标签页，效果与原生窗口接近）。' + #13#10 + #13#10 +
           '想要原生窗口体验，请安装免费的 WebView2 Runtime 后重启程序。',
           mbInformation, MB_OK);
end;
