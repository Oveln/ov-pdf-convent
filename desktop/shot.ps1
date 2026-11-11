param(
  [string]$Exe   = "D:\projects\ov-pdf-convent\release\green\OV双层PDF转换器\OV双层PDF转换器.exe",
  [string]$Nav   = "convert",
  [string]$Dir   = "D:\projects\ov-pdf-convent\backend\data\naming\扫描A",
  [string]$Out   = "D:\projects\ov-pdf-convent\docs\img\09-convert-panel.png",
  [int]$WaitSec  = 18
)

Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class WinCap {
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint flags);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
}
"@

$proc = Start-Process -FilePath $Exe -ArgumentList @("--nav=$Nav", $Dir) -PassThru
Write-Output "pid=$($proc.Id)"

$h = [IntPtr]::Zero
for ($i = 0; $i -lt $WaitSec * 4; $i++) {
  Start-Sleep -Milliseconds 250
  $proc.Refresh()
  if ($proc.HasExited) { Write-Output "进程已退出，exit=$($proc.ExitCode)"; break }
  if ($proc.MainWindowHandle -ne [IntPtr]::Zero) { $h = $proc.MainWindowHandle; break }
}
if ($h -eq [IntPtr]::Zero) { Write-Output "未拿到主窗口句柄"; exit 1 }
Write-Output "hwnd=$h"

[WinCap]::ShowWindow($h, 9) | Out-Null      # SW_RESTORE
[WinCap]::SetForegroundWindow($h) | Out-Null
Start-Sleep -Seconds 3

$r = New-Object WinCap+RECT
[WinCap]::GetWindowRect($h, [ref]$r) | Out-Null
$w = $r.Right - $r.Left; $ht = $r.Bottom - $r.Top
Write-Output "rect=${w}x${ht}"

$bmp = New-Object System.Drawing.Bitmap($w, $ht)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$hdc = $g.GetHdc()
[WinCap]::PrintWindow($h, $hdc, 2) | Out-Null   # PW_RENDERFULLCONTENT
$g.ReleaseHdc($hdc)
$g.Dispose()
New-Item -ItemType Directory -Force -Path (Split-Path $Out) | Out-Null
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
Write-Output "saved $Out"
Write-Output "pid_keep=$($proc.Id)"
