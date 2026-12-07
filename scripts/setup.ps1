[CmdletBinding()]
param(
    [switch]$SkipModelDownloads,
    [switch]$WithoutOllama
)

$ErrorActionPreference = 'Stop'

function Update-ToolPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$env:Path;$machine;$user"
    @(
        "$env:LOCALAPPDATA\Microsoft\WinGet\Links",
        "$env:LOCALAPPDATA\Programs\Python\Launcher",
        "$env:LOCALAPPDATA\Programs\Python\Python311",
        "$env:LOCALAPPDATA\Programs\Ollama",
        "$env:ProgramFiles\Ollama"
    ) | Where-Object { Test-Path -LiteralPath $_ } | ForEach-Object { $env:Path += ";$_" }
}

function Install-Tool([string]$PackageId) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "Install $PackageId and add the executable to PATH, or install Windows App Installer to enable winget."
    }
    & winget install --id $PackageId --exact --source winget --accept-source-agreements --accept-package-agreements
    if ($LASTEXITCODE -ne 0) { throw "winget failed for $PackageId (exit $LASTEXITCODE)." }
    Update-ToolPath
}

function Find-Python311 {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        try {
            $path = & $launcher.Source -3.11 -c 'import sys; print(sys.executable)' 2>$null
            if ($LASTEXITCODE -eq 0 -and $path) { return $path }
        } catch { }
    }
    foreach ($name in @('python3.11.exe', 'python.exe')) {
        $candidate = Get-Command $name -ErrorAction SilentlyContinue
        if ($candidate) {
            $version = & $candidate.Source --version 2>$null
            if ($LASTEXITCODE -eq 0 -and $version -match '^Python 3\.11\.') { return $candidate.Source }
        }
    }
    $typical = "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"
    if (Test-Path -LiteralPath $typical) { return $typical }
    return $null
}

Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    Update-ToolPath
    $python311 = Find-Python311
    if (-not $python311) {
        Install-Tool 'Python.Python.3.11'
        $python311 = Find-Python311
        if (-not $python311) { throw 'Python 3.11 is missing after installation. Open a new PowerShell and retry.' }
    }
    if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue) -or
        -not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
        Install-Tool 'Gyan.FFmpeg'
    }
    if (-not $WithoutOllama -and -not (Get-Command ollama -ErrorAction SilentlyContinue)) {
        Install-Tool 'Ollama.Ollama'
    }
    if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
        & $python311 -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python virtual environment.' }
    }
    $python = (Resolve-Path '.venv\Scripts\python.exe').Path
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Could not install Python dependencies.' }

    $env:PYTHONUTF8 = '1'
    $OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    if (-not $WithoutOllama) {
        $ollama = Get-Command ollama -ErrorAction SilentlyContinue
        if (-not $ollama) { throw 'Ollama is missing from PATH. Open a new PowerShell and retry.' }
        try { $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2 }
        catch {
            $env:OLLAMA_NO_CLOUD = '1'
            $env:OLLAMA_HOST = '127.0.0.1:11434'
            Start-Process -FilePath $ollama.Source -ArgumentList 'serve' -WindowStyle Hidden
            for ($attempt = 0; $attempt -lt 20; $attempt++) {
                Start-Sleep -Seconds 1
                try { $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2; break }
                catch { if ($attempt -eq 19) { throw 'Local Ollama did not start on port 11434.' } }
            }
        }
    }

    $doctor = & $python -m app.main doctor
    if ($LASTEXITCODE -ne 0) { throw "FFmpeg, FFprobe, libass and libx264 are required. Doctor output: $doctor" }
    $doctor | Write-Output
    if (-not $SkipModelDownloads) {
        & $python -m app.main prepare
        if ($LASTEXITCODE -ne 0) { throw 'Could not prepare Faster-Whisper.' }
        if (-not $WithoutOllama) {
            $model = ($doctor | Out-String | ConvertFrom-Json).suggested_ollama_model
            & $ollama.Source pull $model
            if ($LASTEXITCODE -ne 0) { throw "Could not download $model." }
        }
    }
    Write-Host 'Setup complete. Run scripts\run.ps1 or scripts\watch.ps1.'
}
finally { Pop-Location }
