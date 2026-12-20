# Links the plugin into KiCad on Windows, so edits here are picked up by "Refresh Plugins".
# Usage: powershell -ExecutionPolicy Bypass -File install.ps1 [KiCad version, default 10.0]
param([string]$Version = "10.0")
$ErrorActionPreference = "Stop"
$documents = [Environment]::GetFolderPath("MyDocuments")
$plugins = Join-Path $documents "KiCad\$Version\scripting\plugins"
$link = Join-Path $plugins "studio_render"
$source = Join-Path $PSScriptRoot "studio_render"
New-Item -ItemType Directory -Force -Path $plugins | Out-Null
if (Test-Path $link) {
    $item = Get-Item $link -Force
    if (-not ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        Write-Error "$link already exists and is not a link. Move it away first."
    }
    $item.Delete()
}
# A junction needs no administrator rights, unlike a symbolic link.
New-Item -ItemType Junction -Path $link -Target $source | Out-Null
Write-Host "Installed: $link"
