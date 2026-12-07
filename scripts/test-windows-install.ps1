$ErrorActionPreference = 'Stop'
$project = Split-Path -LiteralPath $PSScriptRoot
$proof = Join-Path $project 'windows-proof'
$null = [IO.Directory]::CreateDirectory($proof)
$installer = @(Get-ChildItem -Path (Join-Path $project 'dist\*.exe') -File)
if ($installer.Count -ne 1) { throw 'Expected one Windows installer in dist.' }

$unrelated = Join-Path $env:RUNNER_TEMP 'AI Shorts Studio unrelated directory'
$null = [IO.Directory]::CreateDirectory($unrelated)
$sentinel = Join-Path $unrelated 'existing.txt'
Set-Content -LiteralPath $sentinel -Value 'keep existing content'
$process = Start-Process -FilePath $installer[0].FullName -ArgumentList "/S /D=$unrelated" -PassThru -Wait
if ($process.ExitCode -ne 2 -or (Get-Content -LiteralPath $sentinel) -ne 'keep existing content' -or
    (Test-Path -LiteralPath (Join-Path $unrelated '.studio-installed'))) {
    throw 'The installer did not protect an unrelated directory.'
}

$target = Join-Path $env:RUNNER_TEMP 'AI Shorts Studio install 검증'
$process = Start-Process -FilePath $installer[0].FullName -ArgumentList "/S /D=$target" -PassThru -Wait
if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $target '.studio-installed'))) {
    throw "The silent installer failed with exit $($process.ExitCode)."
}
$launcher = Join-Path $target 'AI Shorts Studio.cmd'
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) { throw 'Launcher was not installed.' }
$shortcuts = Join-Path ([Environment]::GetFolderPath('Programs')) 'AI Shorts Studio'
foreach ($name in 'AI Shorts Studio', 'AI Shorts Studio Diagnose', 'AI Shorts Studio Repair', 'Uninstall') {
    if (-not (Test-Path -LiteralPath (Join-Path $shortcuts "$name.lnk") -PathType Leaf)) {
        throw "Start menu shortcut $name is missing."
    }
}

$venv = Join-Path $target '.venv'
$null = [IO.Directory]::CreateDirectory($venv)
Set-Content -LiteralPath (Join-Path $venv 'recovery-test.txt') -Value 'preserve me'
$bootstrap = Join-Path $target 'scripts\start-windows.ps1'
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $bootstrap -Action Repair -WithoutOllama -SkipModelDownloads -NoLaunch
if ($LASTEXITCODE -ne 0) { throw "Installed repair failed with exit $LASTEXITCODE." }
if (-not (Get-ChildItem -LiteralPath $target -Directory -Filter '.venv-backup-*' |
        Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'recovery-test.txt') })) {
    throw 'Repair failed to preserve the incomplete environment.'
}
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $bootstrap -Action Start -WithoutOllama -SkipModelDownloads -NoLaunch
if ($LASTEXITCODE -ne 0) { throw "Installed startup setup failed with exit $LASTEXITCODE." }
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $bootstrap -Action Diagnose
if ($LASTEXITCODE -ne 0) { throw "Installed diagnostics failed with exit $LASTEXITCODE." }

$python = Join-Path $venv 'Scripts\python.exe'
$priorPythonPath = $env:PYTHONPATH
Push-Location -LiteralPath $target
try {
    $env:PYTHONPATH = $target
    & $python (Join-Path $PSScriptRoot 'windows-smoke.py') $proof
    if ($LASTEXITCODE -ne 0) { throw "Installed video pipeline failed with exit $LASTEXITCODE." }
    $screenshot = Join-Path $proof 'gui-windows.png'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $target 'scripts\desktop.ps1') -SmokeScreenshot $screenshot
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $screenshot -PathType Leaf)) {
        $desktopLog = Join-Path $target 'logs\desktop.log'
        if (Test-Path -LiteralPath $desktopLog) { Get-Content -LiteralPath $desktopLog -Tail 30 }
        throw "Installed desktop launch or video preview failed with exit $LASTEXITCODE."
    }
}
finally {
    $env:PYTHONPATH = $priorPythonPath
    Pop-Location
}

$uninstaller = Join-Path $target 'Uninstall.exe'
$process = Start-Process -FilePath $uninstaller -ArgumentList "/S _?=$target" -PassThru -Wait
if ($process.ExitCode -ne 0) { throw "Uninstall failed with exit $($process.ExitCode)." }
foreach ($removed in $launcher, (Join-Path $target 'app'), $venv, $shortcuts) {
    if (Test-Path -LiteralPath $removed) { throw "Uninstall left $removed." }
}
foreach ($kept in 'input\Windows-smoke.mp4', 'output', 'logs\windows-bootstrap.log', 'config\default.yaml') {
    if (-not (Test-Path -LiteralPath (Join-Path $target $kept))) { throw "Uninstall removed $kept." }
}
if (-not (Get-ChildItem -LiteralPath (Join-Path $target 'output') -Recurse -File -Filter 'short_01.mp4')) {
    throw 'Uninstall removed the rendered short.'
}
Write-Host 'Windows installer, repair, diagnostics, short rendering, GUI preview, and uninstall passed.'
