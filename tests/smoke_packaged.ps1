param(
    [Parameter(Mandatory=$true)][string]$Bundle,
    [Parameter(Mandatory=$true)][string]$WorkDirectory
)

$ErrorActionPreference = 'Stop'
$bundlePath = (Get-Item -LiteralPath $Bundle).FullName
$workPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($WorkDirectory)
$exe = Join-Path $bundlePath 'SubtitleTool.exe'
$database = Join-Path $bundlePath 'data\subtitle-index.sqlite3'
if ((Test-Path -LiteralPath $workPath) -or (Test-Path -LiteralPath $database)) {
    throw 'Use a new work directory and a fresh copy of the package.'
}
$null = New-Item -ItemType Directory -Path $workPath
$fixture = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'fixtures\packaged_subtitle.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$fixtureVideo = Join-Path $PSScriptRoot 'fixtures\packaged_subtitle.mp4'

function Invoke-FrozenCli([string[]]$Arguments) {
    $lines = & $exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Packaged command $($Arguments[0]) exited $LASTEXITCODE." }
    return ($lines -join "`n") | ConvertFrom-Json
}

$savedEnvironment = @{}
foreach ($name in 'Path','PYTHONHOME','PYTHONPATH','VIRTUAL_ENV') {
    $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name)
}
$savedEncoding = [Console]::OutputEncoding
Push-Location -LiteralPath $workPath
try {
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new()
    $env:Path = "$env:SystemRoot\System32;$env:SystemRoot"
    foreach ($name in 'PYTHONHOME','PYTHONPATH','VIRTUAL_ENV') {
        [Environment]::SetEnvironmentVariable($name, $null)
    }
    $videoName = 'fixture.mp4'
    $video = Join-Path $bundlePath $videoName
    Copy-Item -LiteralPath $fixtureVideo -Destination $video

    $ocr = Invoke-FrozenCli -Arguments (@('ocr', $videoName, '--region') + $fixture.region + @('--fps', '2'))
    $item = $ocr.occurrences | Where-Object { $_.text -eq $fixture.text } | Select-Object -First 1
    if (!$item -or $ocr.ocr_calls -le 0) { throw 'Packaged OCR did not recognize the expected subtitle.' }

    $tsv = Join-Path $workPath 'ocr.tsv'
    $row = [string]::Format([Globalization.CultureInfo]::InvariantCulture,
        "fixture`t{0}`t{1}`t{2}", [object[]]@($item.start, $item.end, $item.text))
    Set-Content -LiteralPath $tsv -Value $row -Encoding UTF8
    $build = Invoke-FrozenCli -Arguments @('index', 'build', '--annotations', $tsv, '--work', 'Fixture', '--episode', '01', '--video', $videoName)
    if ($build.occurrences -ne 1 -or $build.vectors_computed -ne 1 -or !(Test-Path -LiteralPath $database)) {
        throw 'Packaged index did not write the subtitle and vector beside the executable.'
    }

    $queryFile = Join-Path $workPath 'query.json'
    $search = Invoke-FrozenCli -Arguments @('index', 'search', $fixture.query)
    $keyword = Invoke-FrozenCli -Arguments @('index', 'search', $fixture.text, '--mode', 'keyword')
    if ($search.results[0].text -ne $fixture.text -or $keyword.results[0].text -ne $fixture.text -or
        $search.results[0].occurrences[0].path -ne $videoName) {
        throw 'Packaged semantic or keyword search did not retrieve the subtitle.'
    }
    $search | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $queryFile -Encoding UTF8

    $screenshots = Join-Path $workPath 'screenshots'
    $export = Invoke-FrozenCli -Arguments @('screenshots', $queryFile, '--rank', '1', '--occurrence', '1', '--output', $screenshots)
    if ($export.episode -ne '01' -or $export.candidates.Count -ne 3 -or ($export.candidates | Where-Object {
        $_.time -lt $item.start -or $_.time -gt $item.end -or !(Test-Path -LiteralPath $_.path)
    }) -or (Test-Path -LiteralPath (Join-Path $workPath 'data'))) {
        throw 'Packaged screenshots or portable data paths are incorrect.'
    }
    [PSCustomObject]@{
        ocr_calls = $ocr.ocr_calls
        indexed_occurrences = $build.occurrences
        semantic_rank = 1
        keyword_rank = 1
        database = $database
        screenshot_times = @($export.candidates.time)
    } | ConvertTo-Json
} finally {
    Pop-Location
    [Console]::OutputEncoding = $savedEncoding
    foreach ($name in $savedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name])
    }
}
