$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONDONTWRITEBYTECODE = "1"
python -B packaging/make_icon.py
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed" }
$icon = Join-Path $root "packaging/cursor_atlas.ico"
$version = Join-Path $root "packaging/version_info.txt"
$entry = Join-Path $root "run.py"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging/build_updater_helper.ps1
if ($LASTEXITCODE -ne 0) { throw "Updater helper build failed" }
$updater = Join-Path $root "dist/helpers/CursorAtlasUpdater.exe"
python -B -m PyInstaller --noconfirm --clean --onedir --windowed `
  --name CursorAtlas `
  --icon $icon `
  --version-file $version `
  --add-binary "$updater;." `
  --distpath dist `
  --workpath build/pyinstaller `
  --specpath build/pyinstaller `
  --exclude-module matplotlib --exclude-module scipy --exclude-module pandas `
  $entry
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }
$zip = Join-Path $root "dist/CursorAtlas-0.8.2-win64.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path (Join-Path $root "dist/CursorAtlas") -DestinationPath $zip -CompressionLevel Optimal
Write-Host "Built: $(Join-Path $root 'dist/CursorAtlas/CursorAtlas.exe')"
Write-Host "Archive: $zip"
