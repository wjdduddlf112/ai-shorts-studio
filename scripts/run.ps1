[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$InputPath,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'windows-common.ps1')

$resolved = (Resolve-Path -LiteralPath $InputPath).ProviderPath
$project = Split-Path -LiteralPath $PSScriptRoot
Push-Location -LiteralPath $project
try {
    Update-StudioPath
    $python = Get-StudioPython $project
    $arguments = @('-m', 'app.main', 'process', $resolved)
    if ($Force) { $arguments += '--force' }
    & $python @arguments
    exit $LASTEXITCODE
}
finally { Pop-Location }
