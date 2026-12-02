param(
    [string]$InstallDir = ""
)

$ErrorActionPreference = "Stop"
if (-not $InstallDir) { $InstallDir = Join-Path (Split-Path -Parent $PSScriptRoot) "dist\LightShield" }
$resolved = (Resolve-Path -LiteralPath $InstallDir).Path
$target = Join-Path $resolved "LightShield.exe"
if (-not (Test-Path -LiteralPath $target)) {
    throw "LightShield executable not found: $target"
}

$name = [string]::Concat([char]0x8F7B, [char]0x76FE, " LightShield.lnk")
$description = [Text.Encoding]::UTF8.GetString(
    [Convert]::FromBase64String("5byA5rqQ6L276YeP5YyW5a6J5YWo6Ieq5qOAICsg6Ziy5b6h5Yqg5Zu65bel5YW3")
)
$desktop = [Environment]::GetFolderPath("Desktop")
$programs = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
$shell = New-Object -ComObject WScript.Shell

foreach ($directory in @($desktop, $programs)) {
    $shortcutPath = Join-Path $directory $name
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $target
    $shortcut.WorkingDirectory = $resolved
    $shortcut.IconLocation = "$target,0"
    $shortcut.Description = $description
    $shortcut.Save()
    Write-Output "SHORTCUT=$shortcutPath"
}
