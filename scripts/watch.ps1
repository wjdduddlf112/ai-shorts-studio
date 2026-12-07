[CmdletBinding()]
param([switch]$Once)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'windows-common.ps1')

$project = Split-Path -LiteralPath $PSScriptRoot
Push-Location -LiteralPath $project
try {
    Update-StudioPath
    $python = Get-StudioPython $project
    $arguments = @('-m', 'app.main', 'watch')
    if ($Once) { $arguments += '--once' }
    & $python @arguments
    exit $LASTEXITCODE
}
finally { Pop-Location }
