# Publishes a new HyperLoader version as GitHub release (installed copies then offer the update).
#   1. raise VERSION in hyperloader\version.py
#   2. commit your changes
#   3. powershell -ExecutionPolicy Bypass -File release.ps1 [-Notes "Was ist neu"]
param([string]$Notes = "")
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location $root
$py = Join-Path $root '.venv\Scripts\python.exe'
$ver = (& $py -c "from hyperloader.version import VERSION; print(VERSION)").Trim()
$repo = (& $py -c "from hyperloader.version import UPDATE_REPO; print(UPDATE_REPO)").Trim()
$tag = "v$ver"

if (git status --porcelain) { throw 'Es gibt noch nicht committete Änderungen - erst committen.' }
$ErrorActionPreference = 'Continue'
gh release view $tag --repo $repo *> $null
$exists = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = 'Stop'
if ($exists) { throw "Release $tag gibt es schon - VERSION in hyperloader\version.py erhöhen." }

& "$root\build.ps1"
$zip = Join-Path $root "release\HyperLoader-$ver.zip"

$ErrorActionPreference = 'Continue'   # git writes progress to stderr
git push 2>&1 | Write-Host
$ErrorActionPreference = 'Stop'
if (-not $Notes) { $Notes = "HyperLoader $ver" }
gh release create $tag $zip --repo $repo --title "HyperLoader $ver" --notes $Notes --target (git rev-parse HEAD)
if ($LASTEXITCODE -ne 0) { throw 'Release fehlgeschlagen' }
Write-Host "Veröffentlicht: $tag" -ForegroundColor Green
