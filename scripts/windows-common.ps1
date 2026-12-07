function Update-StudioPath {
    $locations = @(
        $env:Path
        [Environment]::GetEnvironmentVariable('Path', 'Machine')
        [Environment]::GetEnvironmentVariable('Path', 'User')
    )
    if ($env:LOCALAPPDATA) {
        $locations += @(
            (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links')
            (Join-Path $env:LOCALAPPDATA 'Programs\Python\Launcher')
            (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311')
            (Join-Path $env:LOCALAPPDATA 'Programs\Ollama')
        )
    }
    if ($env:ProgramFiles) {
        $locations += Join-Path $env:ProgramFiles 'Ollama'
    }
    $separator = [IO.Path]::PathSeparator
    $entries = $locations | Where-Object { $_ } | ForEach-Object { $_.Split($separator) }
    $env:Path = ($entries | Where-Object { $_ } | Select-Object -Unique) -join $separator
}

function Get-StudioApplication([string]$Name) {
    Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
}

function Get-StudioPython([string]$ProjectRoot) {
    $python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw 'Run scripts\setup.ps1 to create the project environment.'
    }
    return $python
}
