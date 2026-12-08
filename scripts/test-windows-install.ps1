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
$previous = Join-Path $env:RUNNER_TEMP 'AI-Shorts-Studio-0.5.1-win-x64.exe'
Invoke-WebRequest -Uri 'https://github.com/wjdduddlf112/ai-shorts-studio/releases/download/v0.5.1/AI-Shorts-Studio-0.5.1-win-x64.exe' -OutFile $previous
$previousDigest = '5e5aba90bc63c80a72fb17266a794dfe867ffdb28459cb266a0056873c53e924'
if ((Get-FileHash -LiteralPath $previous -Algorithm SHA256).Hash -ne $previousDigest) {
    throw 'The previous installer did not match its published checksum.'
}
$process = Start-Process -FilePath $previous -ArgumentList "/S /D=$target" -PassThru -Wait
$marker = Join-Path $target '.studio-installed'
if ($process.ExitCode -ne 0 -or (Get-Content -LiteralPath $marker) -ne '0.5.1') {
    throw 'Could not install v0.5.1 before the upgrade test.'
}
$config = Join-Path $target 'config\default.yaml'
Add-Content -LiteralPath $config -Value '# Keep this v0.5.1 configuration'
$configDigest = (Get-FileHash -LiteralPath $config).Hash
$account = Join-Path $env:LOCALAPPDATA 'AI Shorts Studio\YouTube\upgrade-test-account.dat'
& python -c "from app.youtube_auth import Vault; Vault().write('upgrade-test-account', {'channel': {'id': 'upgrade-test-channel'}, 'refresh_token': 'upgrade-test-fixture'})"
if ($LASTEXITCODE -ne 0) { throw 'Could not seed the encrypted upgrade fixture.' }
$accountDigest = (Get-FileHash -LiteralPath $account).Hash
foreach ($folder in 'input', 'output', 'models', 'cache', '.venv') {
    $data = Join-Path $target $folder
    $null = [IO.Directory]::CreateDirectory($data)
    Set-Content -LiteralPath (Join-Path $data 'recovery-test.txt') -Value 'preserve me'
}
$process = Start-Process -FilePath $installer[0].FullName -ArgumentList "/S /D=$target" -PassThru -Wait
$expectedVersion = $installer[0].Name -replace '^AI-Shorts-Studio-(.*)-win-x64\.exe$', '$1'
if ($process.ExitCode -ne 0 -or (Get-Content -LiteralPath $marker) -ne $expectedVersion) {
    throw "The v0.5.1 upgrade failed with exit $($process.ExitCode)."
}
if ((Get-FileHash -LiteralPath $config).Hash -ne $configDigest) { throw 'Upgrade changed the previous configuration.' }
if ((Get-FileHash -LiteralPath $account).Hash -ne $accountDigest) { throw 'Upgrade changed the encrypted channel connection.' }
foreach ($folder in 'input', 'output', 'models', 'cache', '.venv') {
    if ((Get-Content -LiteralPath (Join-Path $target "$folder\recovery-test.txt")) -ne 'preserve me') {
        throw "Upgrade did not preserve $folder."
    }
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
& $python -m yt_dlp --version
if ($LASTEXITCODE -ne 0) { throw 'The installed yt-dlp runtime did not start.' }
& (Join-Path $venv 'Scripts\deno.exe') --version
if ($LASTEXITCODE -ne 0) { throw 'The installed Deno runtime did not start.' }
$priorPythonPath = $env:PYTHONPATH
Push-Location -LiteralPath $target
try {
    $env:PYTHONPATH = $target
    & $python (Join-Path $PSScriptRoot 'windows-smoke.py') $proof
    if ($LASTEXITCODE -ne 0) { throw "Installed video pipeline failed with exit $LASTEXITCODE." }
    & $python -c "from app.youtube_auth import Vault; assert Vault().read('upgrade-test-account')['channel']['id'] == 'upgrade-test-channel'"
    if ($LASTEXITCODE -ne 0) { throw 'The installed runtime could not read the preserved channel connection.' }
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
Write-Host 'Windows v0.5.1 upgrade, repair, diagnostics, yt-dlp runtime, short rendering, GUI preview, and uninstall passed.'
