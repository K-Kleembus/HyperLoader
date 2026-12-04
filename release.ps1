# Publishes a new HyperLoader version as GitHub release (installed copies then offer the update).
#   1. raise VERSION in hyperloader\version.py
#   2. commit your changes
#   3. powershell -ExecutionPolicy Bypass -File release.ps1 [-Notes "What's new"]
param([string]$Notes = "")
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location $root
$py = Join-Path $root '.venv\Scripts\python.exe'
$ver = (& $py -c "from hyperloader.version import VERSION; print(VERSION)").Trim()
$repo = (& $py -c "from hyperloader.version import UPDATE_REPO; print(UPDATE_REPO)").Trim()
$tag = "v$ver"

if (git status --porcelain) { throw 'There are uncommitted changes - commit them first.' }
$ErrorActionPreference = 'Continue'
gh release view $tag --repo $repo *> $null
$exists = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = 'Stop'
if ($exists) { throw "Release $tag already exists - raise VERSION in hyperloader\version.py." }

& "$root\build.ps1"
$zip = Join-Path $root "release\HyperLoader-$ver.zip"
$legacy = Join-Path $root "release\HyperLoader-$ver-legacy-update.zip"

$ErrorActionPreference = 'Continue'   # git writes progress to stderr
git push 2>&1 | Write-Host
$ErrorActionPreference = 'Stop'
if (-not $Notes) { $Notes = "HyperLoader $ver" }
$Notes += "`n`nDownload **HyperLoader-$ver.zip**. The *legacy-update* zip is only used by the automatic update of version 1.1.x."
# The 1.1.x updater takes the FIRST zip of a release, so the legacy zip is uploaded first, then the normal one.
gh release create $tag $legacy --repo $repo --title "HyperLoader $ver" --notes $Notes --target (git rev-parse HEAD)
if ($LASTEXITCODE -ne 0) { throw 'Release failed' }
gh release upload $tag $zip --repo $repo
if ($LASTEXITCODE -ne 0) { throw 'Upload of the zip failed' }
# (no double quotes inside --jq: Windows PowerShell strips them from native arguments)
$first = gh api "repos/$repo/releases/tags/$tag" --jq '.assets[].name' | Where-Object { $_ -like '*.zip' } | Select-Object -First 1
if ($first -notlike '*legacy*') { Write-Host "WARNING: first zip asset is $first - 1.1.x updaters would pick it" -ForegroundColor Yellow }
Write-Host "Published: $tag" -ForegroundColor Green
