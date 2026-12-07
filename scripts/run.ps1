[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$InputPath,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$resolved = (Resolve-Path -LiteralPath $InputPath).Path
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) { throw 'Run scripts\setup.ps1 first.' }
    $arguments = @('-m', 'app.main', 'process', $resolved)
    if ($Force) { $arguments += '--force' }
    & '.venv\Scripts\python.exe' @arguments
    exit $LASTEXITCODE
}
finally { Pop-Location }
