# Builds PC Monitor into release\PC Monitor.zip (folder build) and release\PC Monitor.exe (single file).
# Needs: pip install pyinstaller
$ErrorActionPreference = 'Continue'  # PyInstaller logs to stderr; failures are caught by exit code
$root = $PSScriptRoot
$src = Join-Path $root 'standalone'
$out = Join-Path $root 'release'
$common = @('--noconfirm', '--windowed', '--noupx', '--name', 'PC Monitor', '--icon', 'pc_monitor.ico',
            '--add-data', 'pc_monitor.ico;.', '--version-file', 'version_info.txt')

Push-Location $src
try {
    python -m PyInstaller @common --onedir --distpath dist_folder --workpath build_folder pc_monitor.pyw
    if ($LASTEXITCODE) { throw 'Folder build failed' }
    python -m PyInstaller @common --onefile pc_monitor.pyw
    if ($LASTEXITCODE) { throw 'Single-file build failed' }
} finally { Pop-Location }

New-Item -ItemType Directory -Force $out | Out-Null
Copy-Item (Join-Path $src 'README-dist.txt') (Join-Path $src 'dist_folder\PC Monitor\README.txt') -Force
Compress-Archive -Path (Join-Path $src 'dist_folder\PC Monitor') -DestinationPath (Join-Path $out 'PC Monitor.zip') -Force
Copy-Item (Join-Path $src 'dist\PC Monitor.exe') (Join-Path $out 'PC Monitor.exe') -Force
Get-ChildItem $out | ForEach-Object { '{0}  {1:N1} MB' -f $_.Name, ($_.Length / 1MB) }
