# Verify the downloaded archive without invoking the host's Python.
$ErrorActionPreference = 'Stop'
$archive = (Resolve-Path 'dist/GridToGIF-Windows-x64.zip').Path
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash.ToLowerInvariant()
$expected = (Get-Content -Raw 'dist/GridToGIF-Windows-x64.sha256').Trim()
if ($expected -cne "$hash  GridToGIF-Windows-x64.zip") { throw 'Archive SHA-256 mismatch' }

$base = Join-Path $env:RUNNER_TEMP "한글 경로 $([guid]::NewGuid())"
Expand-Archive -LiteralPath $archive -DestinationPath $base
$exe = Join-Path $base 'GridToGIF/GridToGIF.exe'
if (!(Test-Path (Join-Path $base 'GridToGIF/QUICKSTART-ko.txt'))) { throw 'Missing guide' }
$report = [ordered]@{sha256=$hash; os=[Environment]::OSVersion.VersionString}
foreach ($scale in 100,125,150) {
    $work = (New-Item -ItemType Directory -Path (Join-Path $base "실행 $scale")).FullName
    $info = [Diagnostics.ProcessStartInfo]::new($exe, "--check-package $scale")
    $info.UseShellExecute = $false
    $info.WorkingDirectory = $work
    $info.Environment.Clear()
    foreach ($key in 'SystemRoot','WINDIR','TEMP','TMP','USERPROFILE','SystemDrive','COMSPEC','PROCESSOR_ARCHITECTURE') {
        $info.Environment[$key] = [Environment]::GetEnvironmentVariable($key)
    }
    $info.Environment['PATH'] = "$env:SystemRoot\System32;$env:SystemRoot"
    $info.Environment['APPDATA'] = $work
    $info.Environment['LOCALAPPDATA'] = $work
    $proc = [Diagnostics.Process]::Start($info)
    if (!$proc.WaitForExit(100000)) {
        $proc.Kill($true)
        throw "Timeout at $scale%"
    }
    if ($proc.ExitCode -ne 0) {
        $log = Join-Path $work 'check-error.txt'
        if (Test-Path $log) { Get-Content $log }
        throw "Check failed at $scale%"
    }
    $check = Get-Content -Raw (Join-Path $work 'check.json') | ConvertFrom-Json
    if ($check.scale -ne $scale -or $check.tabs -ne 4 -or $check.outputs -ne 7 -or
        $check.frame_ms -ne 200 -or !$check.pixels -or !$check.recovery -or !$check.tk_scale_switch) {
        throw "Incomplete check at $scale%"
    }
    $report["$scale"] = $check
}
$report | ConvertTo-Json -Depth 4 | Tee-Object -FilePath 'dist/GridToGIF-Windows-2022.json'
