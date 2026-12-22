param(
    [Parameter(Mandatory=$true)][string]$Bundle
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes

$root = (Get-Item -LiteralPath $Bundle).FullName
$exe = Join-Path $root '台词检索.exe'
# 首次运行确认后，Windows 可能清除程序入口自身的下载标记。
$markedFiles = @(
    'pythonnet/runtime/Python.Runtime.dll'
    'webview/lib/Microsoft.Web.WebView2.Core.dll'
    'webview/lib/Microsoft.Web.WebView2.WinForms.dll'
)
foreach ($file in $markedFiles) {
    $path = Join-Path $root $file
    $zone = Get-Content -LiteralPath $path -Stream Zone.Identifier
    if ($zone -notcontains 'ZoneId=3') {
        throw "Expected an Internet download mark: $path"
    }
}

# 从资源管理器打开待验收的程序，再核对真正的检索界面。
$query = [Windows.Automation.PropertyCondition]::new(
    [Windows.Automation.AutomationElement]::AutomationIdProperty, 'query')
$deadline = [DateTime]::UtcNow.AddSeconds(45)
do {
    $desktop = Get-Process -Name '台词检索' -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -eq $exe -and $_.MainWindowHandle -ne [IntPtr]::Zero } |
        Select-Object -First 1
    if ($desktop) {
        $window = [Windows.Automation.AutomationElement]::FromHandle($desktop.MainWindowHandle)
        $field = $window.FindFirst([Windows.Automation.TreeScope]::Descendants, $query)
        if ($field -and $field.Current.IsEnabled) {
            Write-Output 'PASS: desktop search field is available with Internet download marks preserved.'
            return
        }
    }
    Start-Sleep -Milliseconds 250
} while ([DateTime]::UtcNow -lt $deadline)
throw "Desktop search field did not appear: $exe"
