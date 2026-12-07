[CmdletBinding()]
param([string]$SmokeScreenshot)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'windows-common.ps1')

$project = Split-Path -LiteralPath $PSScriptRoot
Update-StudioPath
$python = Get-StudioPython $project
& $python -c 'from PySide6 import QtWidgets, QtMultimedia'
if ($LASTEXITCODE -ne 0) {
    throw 'Run powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Desktop first.'
}
$pythonw = Join-Path (Split-Path -LiteralPath $python) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    throw 'The pythonw.exe launcher is missing. Recreate the project environment with setup.ps1 -Desktop.'
}
if ($SmokeScreenshot) {
    $arguments = '-m app.desktop --smoke-screenshot "{0}"' -f $SmokeScreenshot
    $process = Start-Process -FilePath $pythonw -ArgumentList $arguments -WorkingDirectory $project -PassThru -Wait
    if ($process.ExitCode -ne 0) { throw "Desktop smoke test failed with exit $($process.ExitCode)." }
}
else {
    Start-Process -FilePath $pythonw -ArgumentList @('-m', 'app.desktop') -WorkingDirectory $project
}
