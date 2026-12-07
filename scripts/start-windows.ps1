[CmdletBinding()]
param(
    [ValidateSet('Start', 'Diagnose', 'Repair')]
    [string]$Action = 'Start',
    [switch]$SkipModelDownloads,
    [switch]$WithoutOllama,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'windows-common.ps1')

$project = Split-Path -LiteralPath $PSScriptRoot
$logDirectory = Join-Path $project 'logs'
Push-Location -LiteralPath $project
$transcribing = $false
$bootstrapLock = $null
try {
    $null = [IO.Directory]::CreateDirectory($logDirectory)
    try {
        $bootstrapLock = [IO.File]::Open((Join-Path $logDirectory 'windows-bootstrap.lock'),
            [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    }
    catch [IO.IOException] {
        throw 'Another setup, diagnostic or repair is running, or the log directory is unavailable.'
    }
    Update-StudioPath
    $marker = Join-Path $project '.desktop-ready'
    $runtimeKey = @('desktop-v1') + @(
        'requirements.txt', 'requirements-desktop.txt' |
            ForEach-Object { (Get-FileHash -LiteralPath (Join-Path $project $_) -Algorithm SHA256).Hash }
    )
    $stamp = $runtimeKey -join ':'
    $ready = (Test-Path -LiteralPath $marker -PathType Leaf) -and
             (([string](Get-Content -LiteralPath $marker -Raw)).Trim() -eq $stamp) -and
             (Test-Path -LiteralPath (Join-Path $project '.venv\Scripts\pythonw.exe') -PathType Leaf) -and
             (Get-StudioApplication 'ffmpeg.exe') -and (Get-StudioApplication 'ffprobe.exe')
    if ($Action -eq 'Diagnose' -or $Action -eq 'Repair' -or -not $ready) {
        Start-Transcript -LiteralPath (Join-Path $logDirectory 'windows-bootstrap.log') -Append | Out-Null
        $transcribing = $true
    }

    if ($Action -eq 'Diagnose') {
        foreach ($tool in 'winget.exe', 'ffmpeg.exe', 'ffprobe.exe', 'ollama.exe') {
            $found = Get-StudioApplication $tool
            if ($found) { Write-Host "$tool  $($found.Source)" }
            else { Write-Host "$tool  missing" }
        }
        $python = Get-StudioPython $project
        & $python -m app.main doctor
        $diagnosisCode = $LASTEXITCODE
        & $python -c 'from PySide6 import QtWidgets, QtMultimedia'
        if ($diagnosisCode -ne 0 -or $LASTEXITCODE -ne 0) {
            throw 'Diagnostics found a problem. Run the AI Shorts Studio Repair shortcut.'
        }
        Write-Host 'Core desktop prerequisites passed. The JSON above includes GPU and Ollama status.'
        return
    }

    if ($Action -eq 'Repair' -or -not $ready) {
        if (Test-Path -LiteralPath $marker) { Remove-Item -LiteralPath $marker }
        $options = @{
            Desktop = $true
            Repair = ($Action -eq 'Repair')
            SkipModelDownloads = [bool]$SkipModelDownloads
            WithoutOllama = [bool]$WithoutOllama
        }
        & (Join-Path $PSScriptRoot 'setup.ps1') @options
        if (-not $SkipModelDownloads -and -not $WithoutOllama) {
            Set-Content -LiteralPath $marker -Value $stamp -Encoding ASCII
        }
    }

    if (-not $NoLaunch) { & (Join-Path $PSScriptRoot 'desktop.ps1') }
}
catch {
    Write-Host "Setup or startup failed: $($_.Exception.Message)"
    Write-Host "Diagnostics log: $(Join-Path $project 'logs\windows-bootstrap.log')"
    Write-Host 'Use the AI Shorts Studio Diagnose or Repair shortcut.'
    exit 1
}
finally {
    if ($transcribing) { Stop-Transcript | Out-Null }
    if ($bootstrapLock) { $bootstrapLock.Dispose() }
    Pop-Location
}
