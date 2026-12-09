[CmdletBinding()]
param(
    [ValidatePattern('^\d+\.\d+\.\d+$')]
    [string]$Version = '0.8.1',
    [string]$OutputDirectory = 'dist'
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -LiteralPath $PSScriptRoot
$compiler = (Get-Command makensis.exe -CommandType Application -ErrorAction SilentlyContinue |
    Select-Object -First 1).Source
if (-not $compiler) {
    $programFiles = [Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    $compiler = Join-Path $programFiles 'NSIS\makensis.exe'
}
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw 'Install NSIS 3.x or add makensis.exe to PATH.'
}
$project = (Resolve-Path -LiteralPath $project).ProviderPath
Push-Location -LiteralPath $project
try {
    if (-not [IO.Path]::IsPathRooted($OutputDirectory)) {
        $OutputDirectory = Join-Path $project $OutputDirectory
    }
    $output = [IO.Path]::GetFullPath($OutputDirectory)
    $null = [IO.Directory]::CreateDirectory($output)
    & $compiler /V3 "/DAPPVERSION=$Version" "/DOUTPUT_DIR=$output" 'packaging\windows.nsi'
    if ($LASTEXITCODE -ne 0) { throw "NSIS failed with exit code $LASTEXITCODE." }
    $installer = Join-Path $output "AI-Shorts-Studio-$Version-win-x64.exe"
    $digest = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
    Set-Content -LiteralPath "$installer.sha256" -Value "$digest  $([IO.Path]::GetFileName($installer))" -Encoding ASCII
    Write-Output $installer
}
finally { Pop-Location }
