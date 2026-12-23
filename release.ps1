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
# build.ps1 recompiles the launcher/installer when their source changed: the release must not carry exes
# that aren't committed (the tag would point at a commit without them)
if (git status --porcelain) { throw 'The build changed tracked files (launcher/installer?) - commit them, then run again.' }
$zip = Join-Path $root "release\HyperLoader-$ver.zip"
$legacy = Join-Path $root "release\HyperLoader-$ver-legacy-update.zip"

$ErrorActionPreference = 'Continue'   # git writes progress to stderr
git push 2>&1 | Write-Host
$pushed = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = 'Stop'
if (-not $pushed) { throw 'git push failed - the release would point at a commit GitHub does not have.' }
if (-not $Notes) { $Notes = "HyperLoader $ver" }
# The notes are only "what's new" (other pages show them as such) - no download hints in there.
# The 1.1.x updater takes the FIRST zip of a release, so the legacy zip is uploaded first, then the normal one.
# Created as a draft and published only once every file is up: a published release without HyperLoader.zip
# would make releases/latest/download/HyperLoader.zip (the web installer) answer 404 in the meantime.
gh release create $tag $legacy --repo $repo --title "HyperLoader $ver" --notes $Notes --target (git rev-parse HEAD) --draft
if ($LASTEXITCODE -ne 0) { throw 'Release failed' }
# Fixed asset names (HyperLoaderSetup.exe downloads releases/latest/download/HyperLoader.zip and checks the .sha256)
$up = Join-Path $root "release\upload-$ver"
New-Item -ItemType Directory -Force $up | Out-Null
Copy-Item $zip "$up\HyperLoader.zip" -Force
$hash = (Get-FileHash "$up\HyperLoader.zip" -Algorithm SHA256).Hash.ToLower()
[IO.File]::WriteAllText("$up\HyperLoader.zip.sha256", "$hash  HyperLoader.zip`n")
gh release upload $tag "$up\HyperLoader.zip" "$up\HyperLoader.zip.sha256" --repo $repo
if ($LASTEXITCODE -ne 0) { throw "Upload of the zip failed - the release $tag is still a draft (delete it or upload again)." }
Remove-Item $up -Recurse -Force
gh release edit $tag --repo $repo --draft=false --latest
if ($LASTEXITCODE -ne 0) { throw "Publishing failed - the release $tag is still a draft." }
# (no double quotes inside --jq: Windows PowerShell strips them from native arguments)
$first = gh api "repos/$repo/releases/tags/$tag" --jq '.assets[].name' | Where-Object { $_ -like '*.zip' } | Select-Object -First 1
if ($first -notlike '*legacy*') { Write-Host "WARNING: first zip asset is $first - 1.1.x updaters would pick it" -ForegroundColor Yellow }
Write-Host "Published: $tag" -ForegroundColor Green
