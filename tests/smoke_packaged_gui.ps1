param(
    [Parameter(Mandatory=$true)][string]$Bundle,
    [Parameter(Mandatory=$true)][string]$WorkDirectory
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Windows.Forms,System.Drawing
if (!('PackageSaveDialog' -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class PackageSaveDialog {
    [DllImport("user32.dll")]
    public static extern bool PostMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    public static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, string text);
}
"@
}
$root = (Get-Item -LiteralPath $Bundle).FullName
$output = (Get-Item -LiteralPath $WorkDirectory).FullName
$png = Join-Path $output '窗口 导出.png'
if (Test-Path -LiteralPath $png) { throw "Use a fresh output filename: $png" }
if (!(Test-Path -LiteralPath (Join-Path $root 'data/subtitle-index.sqlite3'))) {
    throw 'First run smoke_packaged.ps1 on this copy of the package.'
}

function Wait-Element([scriptblock]$Probe, [string]$Description) {
    $until = [DateTime]::UtcNow.AddSeconds(45)
    do {
        $element = & $Probe
        if ($null -ne $element) { return $element }
        Start-Sleep -Milliseconds 130
    } while ([DateTime]::UtcNow -lt $until -and !$process.HasExited)
    throw "Could not find $Description (process exited: $($process.HasExited))."
}

function Find-Element($Parent, $Property, $Value) {
    $condition = [Windows.Automation.PropertyCondition]::new($Property, $Value)
    $Parent.FindFirst([Windows.Automation.TreeScope]::Descendants, $condition)
}

function By-Id([string]$Id) {
    Wait-Element {
        Find-Element $window ([Windows.Automation.AutomationElement]::AutomationIdProperty) $Id
    } $Id
}

function Press($Element) {
    Write-Verbose ("Activate {0} {1}" -f $Element.Current.AutomationId,$Element.Current.Name)
    $pattern = $null
    if ($Element.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
        $pattern.Invoke()
    } else {
        $Element.GetCurrentPattern([Windows.Automation.TogglePattern]::Pattern).Toggle()
    }
}

# 在子进程创建前清理开发环境路径，测试脚本仍使用系统自带的自动化接口。
$start = [Diagnostics.ProcessStartInfo]::new()
$start.FileName = Join-Path $root '台词检索.exe'
$start.WorkingDirectory = $output
$start.UseShellExecute = $false
$start.EnvironmentVariables['Path'] = "$env:SystemRoot\System32;$env:SystemRoot"
foreach ($name in 'PYTHONHOME','PYTHONPATH','VIRTUAL_ENV') { $start.EnvironmentVariables.Remove($name) }
$timer = [Diagnostics.Stopwatch]::StartNew()
$process = [Diagnostics.Process]::Start($start)
try {
    $window = Wait-Element {
        $process.Refresh()
        if ($process.MainWindowHandle -ne [IntPtr]::Zero) {
            [Windows.Automation.AutomationElement]::FromHandle($process.MainWindowHandle)
        }
    } 'desktop window'
    $query = By-Id 'query'
    $submit = By-Id 'submit-search'
    $null = Wait-Element { if ($submit.Current.IsEnabled) { $true } } 'search ready'
    $ready = $timer.Elapsed.TotalSeconds
    Write-Verbose ('Search ready in {0:N2} s' -f $ready)
    $query.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).SetValue('事情办妥了')
    Press $submit
    $preview = Wait-Element {
        $condition = [Windows.Automation.PropertyCondition]::new(
            [Windows.Automation.AutomationElement]::ControlTypeProperty, [Windows.Automation.ControlType]::Button)
        $window.FindAll([Windows.Automation.TreeScope]::Descendants, $condition) |
            Where-Object { $_.Current.Name -like '预览截图*' } | Select-Object -First 1
    } 'search result preview'
    Press $preview
    $next = By-Id 'frame-next'
    $null = Wait-Element { if ($next.Current.IsEnabled) { $true } } 'candidate'
    Press $next
    $null = Wait-Element {
        Find-Element $window ([Windows.Automation.AutomationElement]::NameProperty) '00:00.792'
    } 'next frame 00:00.792'
    $save = By-Id 'frame-save'
    Press $save
    $dialog = Wait-Element {
        Find-Element $window ([Windows.Automation.AutomationElement]::ClassNameProperty) '#32770'
    } 'Windows save dialog'
    $hostBox = Find-Element $dialog ([Windows.Automation.AutomationElement]::AutomationIdProperty) 'FileNameControlHost'
    $edit = Find-Element $hostBox ([Windows.Automation.AutomationElement]::ClassNameProperty) 'Edit'
    if (!$edit.Current.NativeWindowHandle -or $dialog.Current.ProcessId -ne $process.Id) {
        throw 'Invalid native filename edit control.'
    }
    if ([PackageSaveDialog]::SendMessage($edit.Current.NativeWindowHandle,0x0c,0,$png) -eq [IntPtr]::Zero) { throw 'Cannot fill filename.' }
    if (![PackageSaveDialog]::PostMessage($dialog.Current.NativeWindowHandle,0x111,1,0)) { throw 'Cannot confirm save.' }
    $null = Wait-Element { if ((Test-Path -LiteralPath $png) -and $save.Current.IsEnabled) { $true } } 'saved PNG'
    $expected = Join-Path $output 'reference.rgb'
    $actual = Join-Path $output 'export.rgb'
    $tool = Join-Path $root 'bin/ffmpeg.exe'
    & $tool -v error -nostdin -i (Join-Path $root 'fixture.mp4') -vf "select='eq(n,19)'" -frames:v 1 -pix_fmt rgb24 -f rawvideo $expected
    if ($LASTEXITCODE) { throw 'Reference frame decode failed.' }
    & $tool -v error -nostdin -i $png -pix_fmt rgb24 -f rawvideo $actual
    if ($LASTEXITCODE -or (Get-FileHash $expected).Hash -ne (Get-FileHash $actual).Hash) {
        throw 'Saved pixels differ from original frame 19.'
    }
    Write-Output ("Ready in {0:N2} s; search, step to frame 19, save and original RGB match." -f $ready)
    $current = [Windows.Forms.Clipboard]::GetDataObject()
    if ($null -ne $current -and $current.GetFormats().Count -gt 0) {
        throw 'Clipboard is occupied. Empty it before testing copy.'
    }
    Press (By-Id 'frame-copy')
    $null = Wait-Element { if ([Windows.Forms.Clipboard]::ContainsData('PNG')) { $true } } 'copied PNG'
    $stream = [Windows.Forms.Clipboard]::GetData('PNG')
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $copied = [BitConverter]::ToString($sha.ComputeHash($stream.ToArray())).Replace('-','')
    } finally {
        $stream.Dispose()
        $sha.Dispose()
    }
    if ($copied -ne (Get-FileHash $png).Hash) { throw 'Clipboard PNG differs from saved file.' }
    Write-Output 'Clipboard PNG matches saved PNG byte for byte.'
} finally {
    $process.Refresh()
    if (!$process.HasExited) {
        $null = $process.CloseMainWindow()
        if (!$process.WaitForExit(5000)) { $process.Kill(); $process.WaitForExit() }
    }
    $process.Dispose()
}
