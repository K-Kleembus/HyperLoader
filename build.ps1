# Builds the shareable HyperLoader folder + zip.
#   Result:  build\dist\HyperLoader\            (the finished program)
#            release\HyperLoader-<version>.zip  (send this to friends / upload as GitHub release)
#            release\HyperLoader-<version>-legacy-update.zip  (same files in the old layout, only for the
#                     updater of 1.1.x, which expects runtime\ and app\ at the top of the update)
#
# Layout (no PyInstaller - its exe gets falsely flagged by antivirus):
#   HyperLoader.exe   tiny C# launcher (compiled with the csc.exe that ships with Windows)
#   README.txt
#   Output\           everything the user produces
#   System\runtime\   portable Python 3.12 + PySide6
#   System\app\       the source code
#   System\bin\       yt-dlp, ffmpeg, deno, uv
# Personal stuff (System\data\, System\engines\, System\models\, contents of Output\) is NOT included.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location $root
$py = Join-Path $root '.venv\Scripts\python.exe'
$uv = Join-Path $root 'bin\uv.exe'
foreach ($f in $py, $uv) { if (-not (Test-Path $f)) { throw "$f is missing" } }

$ver = (& $py -c "from hyperloader.version import VERSION; print(VERSION)").Trim()
Write-Host "Building HyperLoader $ver ..." -ForegroundColor Cyan

$dist = Join-Path $root 'build\dist\HyperLoader'
$sys = Join-Path $dist 'System'
if (Test-Path $dist) { Remove-Item -Recurse -Force $dist }
New-Item -ItemType Directory -Force $dist, $sys, "$sys\bin", "$dist\Output" | Out-Null

# ---- 1. portable python runtime -------------------------------------------------------------
$pyStore = Join-Path $root 'build\python'
$env:UV_PYTHON_INSTALL_DIR = $pyStore
$env:UV_PYTHON_INSTALL_BIN = '0'
$env:UV_PYTHON_INSTALL_REGISTRY = '0'
$env:UV_CACHE_DIR = Join-Path $root 'build\uv-cache'
$ErrorActionPreference = 'Continue'  # uv writes progress to stderr
& $uv python install 3.12 2>&1 | Write-Host
$ErrorActionPreference = 'Stop'
# On FAT32/exFAT drives uv can't create its "minor version" junction and exits with an error,
# although python itself was installed fine -> check for python.exe instead of the exit code.
$src = Get-ChildItem $pyStore -Directory | Where-Object { $_.Name -like 'cpython-3.12.*' -and (Test-Path "$($_.FullName)\python.exe") } |
    Sort-Object { [version]($_.Name -replace '^cpython-(\d+\.\d+\.\d+).*$', '$1') } | Select-Object -Last 1  # 3.12.10 > 3.12.9
if (-not $src) { throw 'Python download failed' }
Write-Host "Runtime: $($src.Name)"
Copy-Item $src.FullName "$sys\runtime" -Recurse
Get-ChildItem "$sys\runtime" -Filter 'EXTERNALLY-MANAGED' -Recurse | Remove-Item -Force

# ---- 2. dependencies (only the Qt parts we use) --------------------------------------------
$ErrorActionPreference = 'Continue'
& $uv pip install --python "$sys\runtime\python.exe" --break-system-packages -r "$root\requirements.txt" 2>&1 | Write-Host
$code = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
if ($code -ne 0) { throw 'Package install failed' }

# ---- 3. slim down ------------------------------------------------------------------------------
$lib = "$sys\runtime\Lib"
foreach ($d in 'test', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'lib2to3') {
    if (Test-Path "$lib\$d") { Remove-Item -Recurse -Force "$lib\$d" }
}
$qt = "$lib\site-packages\PySide6"
foreach ($d in 'translations', 'qml', 'include', 'typesystems', 'glue', 'scripts', 'doc', 'examples') {
    if (Test-Path "$qt\$d") { Remove-Item -Recurse -Force "$qt\$d" }
}
foreach ($pattern in 'Qt6Quick*', 'Qt6Qml*', 'Qt6Pdf*', 'Qt6Designer*', 'Qt6Charts*', 'Qt6DataVis*', 'Qt6Multimedia*',
                     'Qt6Sql*', 'Qt6Test*', 'Qt6Location*', 'Qt6Positioning*', 'Qt6WebSockets*', 'Qt6Bluetooth*',
                     'Qt6Nfc*', 'Qt6Sensors*', 'Qt6SerialPort*', 'Qt63D*', 'Qt6ShaderTools*', 'Qt6Help*', 'Qt6Scxml*',
                     'Qt6SpatialAudio*', 'Qt6TextToSpeech*', 'Qt6RemoteObjects*', 'Qt6Graphs*', 'Qt6HttpServer*',
                     'Qt6VirtualKeyboard*', 'Qt6Quick3D*', 'QtQuick*', 'QtQml*', 'QtPdf*', 'QtDesigner*', 'QtCharts*',
                     'QtMultimedia*', 'QtSql*', 'QtTest*', 'Qt3D*', 'QtHelp*', 'QtLocation*', 'QtPositioning*',
                     'QtBluetooth*', 'QtNfc*', 'QtSensors*', 'QtSerialPort*', 'QtScxml*', 'QtTextToSpeech*',
                     'QtRemoteObjects*', 'QtGraphs*', 'QtHttpServer*', 'QtWebSockets*', 'QtSpatialAudio*',
                     'QtDataVisualization*', 'opengl32sw.dll', '*.pyi', 'assistant.exe', 'designer.exe',
                     'linguist.exe', 'lupdate.exe', 'lrelease.exe', 'qmlls.exe', 'balsam*.exe', 'qsb.exe') {
    Get-ChildItem $qt -Filter $pattern -Recurse -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}
Get-ChildItem "$sys\runtime" -Include '__pycache__' -Recurse -Directory | Remove-Item -Recurse -Force

# ---- 4. app source -------------------------------------------------------------------------------
New-Item -ItemType Directory -Force "$sys\app" | Out-Null
Copy-Item "$root\main.py" "$sys\app\main.py"
Copy-Item "$root\hyperloader" "$sys\app\hyperloader" -Recurse
Get-ChildItem "$sys\app" -Include '__pycache__' -Recurse -Directory | Remove-Item -Recurse -Force

# ---- 5. launcher exe -----------------------------------------------------------------------------
& $py tools\make_icon.py
if ($LASTEXITCODE -ne 0) { throw 'Icon build failed' }
# The compiled launcher is kept in the repo (tools\HyperLoader.exe) and only rebuilt when launcher.cs or
# the icon change. So every release ships the byte-identical file: once Microsoft has confirmed it as clean
# (false positive report), later releases don't trigger antivirus heuristics again.
$launcher = Join-Path $root 'tools\HyperLoader.exe'
$stampFile = Join-Path $root 'tools\HyperLoader.exe.source'
$stamp = (Get-FileHash "$root\tools\launcher.cs").Hash + ' ' + (Get-FileHash "$root\hyperloader\assets\icon.ico").Hash
if (-not (Test-Path $launcher) -or -not (Test-Path $stampFile) -or (Get-Content $stampFile -Raw).Trim() -ne $stamp) {
    Write-Host 'launcher: source changed, compiling a new HyperLoader.exe (commit tools\HyperLoader.exe + .source)'
    $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    & $csc /nologo /target:winexe /optimize+ /codepage:65001 "/win32icon:$root\hyperloader\assets\icon.ico" `
        "/out:$launcher" /r:System.Windows.Forms.dll /r:System.Drawing.dll "$root\tools\launcher.cs"
    if ($LASTEXITCODE -ne 0) { throw 'Launcher build failed' }
    Set-Content -Path $stampFile -Value $stamp -Encoding ASCII
}
Copy-Item $launcher "$dist\HyperLoader.exe"

# ---- 5b. web installer (HyperLoaderSetup.exe) ----------------------------------------------------------
# Same idea as the launcher: kept in the repo, rebuilt only when its source or the icon change. It's not part of
# the zip; publish-installer.ps1 puts it into the fixed GitHub release "installer".
$setup = Join-Path $root 'tools\HyperLoaderSetup.exe'
$setupStampFile = Join-Path $root 'tools\HyperLoaderSetup.exe.source'
$setupStamp = (@('tools\setup.cs', 'tools\setup.manifest', 'hyperloader\assets\icon.ico', 'hyperloader\assets\icon.png') |
    ForEach-Object { (Get-FileHash "$root\$_").Hash }) -join ' '
if (-not (Test-Path $setup) -or -not (Test-Path $setupStampFile) -or (Get-Content $setupStampFile -Raw).Trim() -ne $setupStamp) {
    Write-Host 'setup: source changed, compiling a new HyperLoaderSetup.exe (commit it + .source, then publish-installer.ps1)'
    $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    & $csc /nologo /target:winexe /optimize+ /codepage:65001 "/win32icon:$root\hyperloader\assets\icon.ico" `
        "/win32manifest:$root\tools\setup.manifest" "/resource:$root\hyperloader\assets\icon.ico,HyperLoader.ico" `
        "/resource:$root\hyperloader\assets\icon.png,HyperLoader.png" "/out:$setup" `
        /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.IO.Compression.dll `
        /r:System.IO.Compression.FileSystem.dll "$root\tools\setup.cs"
    if ($LASTEXITCODE -ne 0) { throw 'Setup build failed' }
    Set-Content -Path $setupStampFile -Value $setupStamp -Encoding ASCII
}
# the same file is the uninstaller: shipped in System\app so every update brings the newest (the app's own
# Uninstall button runs it, and the app copies it over the installer's System\Uninstall.exe)
Copy-Item $setup "$sys\app\Uninstall.exe" -Force

# ---- 6. tools + docs -----------------------------------------------------------------------------
foreach ($t in 'yt-dlp.exe', 'ffmpeg.exe', 'deno.exe', 'uv.exe') {
    $s = Join-Path $root "bin\$t"
    if (-not (Test-Path $s)) { throw "bin\$t is missing" }
    Copy-Item $s "$sys\bin\$t" -Force
}
Copy-Item "$root\README.txt" "$dist\README.txt" -Force

# ---- 7. zip --------------------------------------------------------------------------------------
New-Item -ItemType Directory -Force "$root\release" | Out-Null
$zip = Join-Path $root "release\HyperLoader-$ver.zip"
$legacy = Join-Path $root "release\HyperLoader-$ver-legacy-update.zip"
foreach ($z in $zip, $legacy) { if (Test-Path $z) { Remove-Item $z } }
Write-Host 'Packing zip ...'
& tar.exe -a -c -f $zip -C "$root\build\dist" HyperLoader
if ($LASTEXITCODE -ne 0) { throw 'Zip failed' }
Write-Host 'Packing legacy update zip ...'
& tar.exe -a -c -f $legacy -C $sys runtime app bin -C $dist HyperLoader.exe README.txt Output
if ($LASTEXITCODE -ne 0) { throw 'Legacy zip failed' }
$mb = [math]::Round((Get-Item $zip).Length / 1MB)
$size = [math]::Round(((Get-ChildItem $dist -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB)
Write-Host "Done: $zip ($mb MB, $size MB unpacked)" -ForegroundColor Green
