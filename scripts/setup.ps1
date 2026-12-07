[CmdletBinding()]
param(
    [switch]$SkipModelDownloads,
    [switch]$WithoutOllama,
    [switch]$Desktop,
    [switch]$Repair
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'windows-common.ps1')

function Install-Tool([string]$PackageId) {
    $winget = Get-StudioApplication 'winget.exe'
    if (-not $winget) {
        throw "Install $PackageId and add it to PATH, or install Windows App Installer to enable winget."
    }
    & $winget.Source install --id $PackageId --exact --source winget --accept-source-agreements --accept-package-agreements
    if ($LASTEXITCODE -ne 0) { throw "winget failed for $PackageId (exit $LASTEXITCODE)." }
    Update-StudioPath
}

function Get-Python311Path([string]$Executable, [string[]]$LauncherArgs = @()) {
    $probe = "import sys, sysconfig; print(sys.executable if sys.version_info[:2] == (3, 11) and sysconfig.get_platform() == 'win-amd64' else '')"
    try {
        $found = & $Executable @LauncherArgs -X utf8 -c $probe 2>$null
        if ($LASTEXITCODE -eq 0 -and $found -and (Test-Path -LiteralPath $found -PathType Leaf)) {
            return $found
        }
    }
    catch {
        # Missing Launcher versions and Windows Store aliases can exit with stderr.
    }
    return $null
}

function Find-Python311 {
    $launcher = Get-StudioApplication 'py.exe'
    if ($launcher) {
        $path = Get-Python311Path $launcher.Source @('-3.11-64')
        if ($path) { return $path }
    }
    $candidates = @(
        Get-StudioApplication 'python3.11.exe'
        Get-StudioApplication 'python.exe'
    )
    foreach ($candidate in $candidates) {
        if ($candidate) {
            $path = Get-Python311Path $candidate.Source
            if ($path) { return $path }
        }
    }
    return $null
}

function Test-Ollama([string]$Url) {
    try {
        $response = Invoke-RestMethod -Uri "$Url/api/tags" -TimeoutSec 2 -MaximumRedirection 0
        return ($response.PSObject.Properties.Name -contains 'models')
    }
    catch { return $false }
}

$project = Split-Path -LiteralPath $PSScriptRoot
Push-Location -LiteralPath $project
$previousOllamaHost = $env:OLLAMA_HOST
$previousOllamaCloud = $env:OLLAMA_NO_CLOUD
try {
    Update-StudioPath
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $candidateVenv = Join-Path $project '.venv'
    $venvPython = Join-Path $candidateVenv 'Scripts\python.exe'
    $reinstall = $false
    if ($Repair -and (Test-Path -LiteralPath $candidateVenv)) {
        if ((Test-Path -LiteralPath (Join-Path $candidateVenv 'pyvenv.cfg') -PathType Leaf) -and
            (Test-Path -LiteralPath $venvPython -PathType Leaf) -and (Get-Python311Path $venvPython)) {
            $reinstall = $true
        }
        else {
            $backup = "$candidateVenv-backup-$([DateTime]::UtcNow.ToString('yyyyMMddHHmmssfff'))"
            Move-Item -LiteralPath $candidateVenv -Destination $backup
            Write-Host "Backed up the incomplete environment to $backup"
        }
    }
    if (-not (Test-Path -LiteralPath $candidateVenv)) {
        $python311 = Find-Python311
        if (-not $python311) {
            Install-Tool 'Python.Python.3.11'
            $python311 = Find-Python311
        }
        if (-not $python311) {
            throw 'Python 3.11 x64 is missing. Check PATH and reopen PowerShell before retrying.'
        }
        & $python311 -m venv $candidateVenv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create .venv. Move the incomplete directory aside before retrying.' }
    }
    $python = Get-StudioPython $project
    if (-not (Get-Python311Path $python) -or -not (Test-Path -LiteralPath (Join-Path $candidateVenv 'pyvenv.cfg') -PathType Leaf)) {
        throw 'The existing .venv is broken or uses the wrong Python. Move it aside and rerun setup.'
    }

    if (-not (Get-StudioApplication 'ffmpeg.exe') -or -not (Get-StudioApplication 'ffprobe.exe')) {
        Install-Tool 'Gyan.FFmpeg'
    }

    $pipOptions = @('-m', 'pip', 'install', '--only-binary=:all:')
    if ($reinstall) { $pipOptions += '--force-reinstall' }
    $pipOptions += @('-r', (Join-Path $project 'requirements.txt'))
    if ($Desktop) { $pipOptions += @('-r', (Join-Path $project 'requirements-desktop.txt')) }
    & $python @pipOptions
    if ($LASTEXITCODE -ne 0) { throw 'Could not install Python wheels. Check pip output and internet access.' }
    if ($Desktop) {
        & $python -c 'from PySide6 import QtWidgets, QtMultimedia'
        if ($LASTEXITCODE -ne 0) { throw 'Could not load the PySide6 desktop runtime.' }
    }
    & $python -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency check failed.' }
    & $python -c 'import av, cv2, ctranslate2, faster_whisper, onnxruntime'
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not load Python runtime libraries. Check the error above and install Microsoft Visual C++ Redistributable x64 if required.'
    }

    $doctorJson = & $python -m app.main doctor
    $doctorExit = $LASTEXITCODE
    $doctorJson | Write-Output
    if ($doctorExit -ne 0) { throw 'FFmpeg and FFprobe must be on PATH with the ass filter and libx264 encoder.' }
    $doctor = ($doctorJson | Out-String | ConvertFrom-Json)
    Write-Host "Recommended Whisper: $($doctor.whisper.model), $($doctor.whisper.device), $($doctor.whisper.compute_type)"
    if (-not $WithoutOllama) { Write-Host "Recommended Ollama model: $($doctor.suggested_ollama_model)" }
    if (-not $doctor.korean_font) { Write-Warning 'Install a Korean font, such as Malgun Gothic, before rendering.' }

    if (-not $WithoutOllama) {
        if (-not (Get-StudioApplication 'ollama.exe')) { Install-Tool 'Ollama.Ollama' }
        $ollama = Get-StudioApplication 'ollama.exe'
        if (-not $ollama) { throw 'Ollama is missing from PATH. Open a new PowerShell and retry.' }
        $env:OLLAMA_HOST = $doctor.ollama_url
        $env:OLLAMA_NO_CLOUD = '1'
        if (-not $doctor.ollama_running -and -not (Test-Ollama $doctor.ollama_url)) {
            Start-Process -FilePath $ollama.Source -ArgumentList 'serve' -WindowStyle Hidden
            for ($attempt = 0; $attempt -lt 20; $attempt++) {
                Start-Sleep -Seconds 1
                if (Test-Ollama $doctor.ollama_url) { break }
                if ($attempt -eq 19) { throw "Local Ollama did not start at $($doctor.ollama_url)." }
            }
        }
    }

    if (-not $SkipModelDownloads) {
        & $python -m app.main prepare
        if ($LASTEXITCODE -ne 0) { throw 'Could not prepare Faster-Whisper.' }
        if (-not $WithoutOllama) {
            & $ollama.Source pull $doctor.suggested_ollama_model
            if ($LASTEXITCODE -ne 0) { throw "Could not download $($doctor.suggested_ollama_model)." }
        }
    }
    if ($Desktop) { Write-Host 'Setup complete. Double-click AI Shorts Studio.cmd.' }
    else { Write-Host 'Setup complete. Run scripts\run.ps1 or scripts\watch.ps1.' }
}
finally {
    $env:OLLAMA_HOST = $previousOllamaHost
    $env:OLLAMA_NO_CLOUD = $previousOllamaCloud
    Pop-Location
}
