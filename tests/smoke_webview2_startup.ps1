param(
    [Parameter(Mandatory=$true)][string]$Bundle,
    [switch]$ExpectMissing
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes

$root = (Get-Item -LiteralPath $Bundle).FullName
$exe = Join-Path $root '台词检索.exe'
$log = Join-Path $root 'data/desktop.log'
$expectedMessage = '请安装 Microsoft Edge WebView2 Runtime 后重新打开。'
$expectedLog = '桌面检索需要 Microsoft Edge WebView2 Runtime。安装后请重新启动。'

$before = ''
if (Test-Path -LiteralPath $log) {
    $before = [string](Get-Content -LiteralPath $log -Raw -Encoding UTF8)
}
$automation = [Windows.Automation.AutomationElement]
$scope = [Windows.Automation.TreeScope]
$property = $automation::AutomationIdProperty
$value = 'query'
if ($ExpectMissing) {
    $property = $automation::NameProperty
    $value = $expectedMessage
}
$target = [Windows.Automation.PropertyCondition]::new($property, $value)

$process = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru
try {
    $owner = [Windows.Automation.PropertyCondition]::new($automation::ProcessIdProperty, $process.Id)
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    $element = $null
    do {
        foreach ($candidate in $automation::RootElement.FindAll($scope::Children, $owner)) {
            $element = $candidate.FindFirst($scope::Descendants, $target)
            if ($element) {
                break
            }
        }
        if ($element) { break }
        Start-Sleep -Milliseconds 200
    } while ([DateTime]::UtcNow -lt $deadline -and !$process.HasExited)
    if (!$element) { throw "Expected startup element was not found: $value ($exe)" }

    if ($ExpectMissing) {
        $message = $element.Current.Name
        if (!$process.CloseMainWindow()) { throw 'Could not close the confirmed startup dialog' }
        if (!$process.WaitForExit(10000) -or $process.ExitCode -ne 1) {
            throw "Missing-runtime startup did not exit with code 1: $exe"
        }
        $after = [string](Get-Content -LiteralPath $log -Raw -Encoding UTF8)
        if (!$after.StartsWith($before, [StringComparison]::Ordinal) -or
            !$after.Substring($before.Length).Contains($expectedLog)) {
            throw "Missing-runtime startup did not append the expected log: $log"
        }
        Write-Output "PASS dialog: $message"
        Write-Output "PASS desktop.log: $expectedLog"
        Write-Output "PASS exit code: $($process.ExitCode)"
    } else {
        if (!$element.Current.IsEnabled) { throw 'The desktop search field is disabled' }
        Write-Output 'PASS installed WebView2: desktop search field is available'
    }
} finally {
    if (!$process.HasExited) {
        if (!$process.CloseMainWindow() -or !$process.WaitForExit(5000)) {
            $process.Kill()
            $process.WaitForExit()
        }
    }
    $process.Dispose()
}
