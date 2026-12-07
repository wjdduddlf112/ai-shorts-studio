[CmdletBinding()]
param([switch]$Once)

$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) { throw 'Run scripts\setup.ps1 first.' }
    $arguments = @('-m', 'app.main', 'watch')
    if ($Once) { $arguments += '--once' }
    & '.venv\Scripts\python.exe' @arguments
    exit $LASTEXITCODE
}
finally { Pop-Location }
