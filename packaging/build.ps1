param(
    [string]$Python = "py",
    [switch]$RebuildIcons
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $root ".venv-packaging"
$venvPython = Join-Path $venv "Scripts\python.exe"
$dist = Join-Path $root "dist"
$work = Join-Path $root "build\pyinstaller"

if (-not (Test-Path -LiteralPath $venvPython)) {
    & $Python -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "Failed to create $venv" }
}

$stopwatch = [Diagnostics.Stopwatch]::StartNew()
Push-Location $root
try {
    & $venvPython -m pip install -e ".[web,desktop,packaging]" "pyinstaller>=6.0"
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }

    $icon = Join-Path $root "packaging\icons\app.ico"
    if ($RebuildIcons -or -not (Test-Path -LiteralPath $icon)) {
        & $venvPython packaging/build_icons.py
        if ($LASTEXITCODE -ne 0) {
            throw "Icon regeneration requires native Cairo (libcairo-2.dll); use the existing app.ico or install GTK"
        }
    }

    & $venvPython -m PyInstaller packaging/lightshield.spec --noconfirm --clean --distpath $dist --workpath $work
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

    Copy-Item -LiteralPath (Join-Path $root "README.md") -Destination (Join-Path $dist "LightShield\README.txt") -Force
} finally {
    Pop-Location
}

$bytes = (Get-ChildItem -LiteralPath (Join-Path $dist "LightShield") -Recurse -File |
    Measure-Object -Property Length -Sum).Sum
Write-Output ("BUILD_SECONDS={0:N1}" -f $stopwatch.Elapsed.TotalSeconds)
Write-Output "DIST_BYTES=$bytes"
Write-Output "DIST_EXE=$dist\LightShield\LightShield.exe"
