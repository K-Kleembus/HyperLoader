# Publishes tools\HyperLoaderSetup.exe in the fixed GitHub release "installer" (a pre-release, so it is never
# "latest" and the app's update check ignores it). Its download link never changes:
#   https://github.com/K-Kleembus/HyperLoader/releases/download/installer/HyperLoaderSetup.exe
# Only needed when the setup itself changed (build.ps1 recompiles it then): commit tools\HyperLoaderSetup.exe
# and tools\HyperLoaderSetup.exe.source first, then run
#   powershell -ExecutionPolicy Bypass -File publish-installer.ps1
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location $root
$py = Join-Path $root '.venv\Scripts\python.exe'
$repo = (& $py -c "from hyperloader.version import UPDATE_REPO; print(UPDATE_REPO)").Trim()
$setup = Join-Path $root 'tools\HyperLoaderSetup.exe'
if (-not (Test-Path $setup)) { throw 'tools\HyperLoaderSetup.exe is missing - run build.ps1 first.' }
if (git status --porcelain -- tools) { throw 'tools\ has uncommitted changes - commit the setup first.' }

$ErrorActionPreference = 'Continue'
gh release view installer --repo $repo *> $null
$exists = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = 'Stop'
if ($exists) {
    gh release upload installer $setup --repo $repo --clobber
} else {
    $notes = "Installs the latest HyperLoader for the current user (no admin rights needed) and adds it to the Start menu. " +
             "HyperLoader then keeps itself up to date."
    gh release create installer $setup --repo $repo --title 'HyperLoader Setup' --notes $notes `
        --prerelease --latest=false --target (git rev-parse HEAD)
}
if ($LASTEXITCODE -ne 0) { throw 'Publishing the setup failed' }
$hash = (Get-FileHash $setup -Algorithm SHA256).Hash
Write-Host "Published HyperLoaderSetup.exe (SHA256 $hash)" -ForegroundColor Green
