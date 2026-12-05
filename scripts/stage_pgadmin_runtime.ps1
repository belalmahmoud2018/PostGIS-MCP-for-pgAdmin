<#
.SYNOPSIS
  Stages a completely self-contained custom pgAdmin 4 runtime (Electron + embedded Python 3.15.2 +
  bundled web/ with postgis_mcp + PostgreSQL 18 client DLLs) into dist\staged_pgadmin.
  Zero dev dependencies required on the target Windows machine.
#>
param(
    [string]$PythonVersion = '3.15.2',
    [string]$ElectronVersion = '44.7.0',
    [string]$PgBinDir = 'C:\Program Files\PostgreSQL\18\bin'
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Downloads = Join-Path $Root 'downloads'
$Stage = Join-Path $Root 'dist\staged_pgadmin'
$PgAdminSrc = Join-Path $Root 'pgadmin_custom\pgadmin4'
$PgAdminVenv = Join-Path $Root 'pgadmin_custom\.venv'

New-Item -ItemType Directory -Force -Path $Downloads | Out-Null
if (Test-Path $Stage) {
    Write-Host "Cleaning previous staged pgAdmin..."
    Remove-Item -Path $Stage -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $Stage | Out-Null

# 1. Stage Embedded Python 3.15.2
$PyEmbedZip = Join-Path $Downloads "python-$PythonVersion-embed-amd64.zip"
if (-not (Test-Path $PyEmbedZip)) {
    Write-Host "Downloading Python $PythonVersion embeddable zip..."
    curl.exe -f -L --silent --show-error -o $PyEmbedZip "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
    if ($LASTEXITCODE -ne 0) { throw "Failed to download Python embeddable zip" }
}

$PyStage = Join-Path $Stage 'python'
New-Item -ItemType Directory -Force -Path (Join-Path $PyStage 'Lib') | Out-Null
tar -x -f $PyEmbedZip -C $PyStage
if ($LASTEXITCODE -ne 0) { throw "Failed to unpack Python embeddable zip" }

Write-Host "Copying pgAdmin Python site-packages..."
$SrcSite = Join-Path $PgAdminVenv 'Lib\site-packages'
$DstSite = Join-Path $PyStage 'Lib\site-packages'
robocopy $SrcSite $DstSite /E /R:2 /W:2 /NFL /NDL /NP /XD __pycache__ tests test | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy site-packages failed with code $LASTEXITCODE" }

# Enable site-packages in embedded Python ._pth
$PthFile = Get-ChildItem $PyStage -Filter 'python*._pth' | Select-Object -First 1
if (-not $PthFile) { throw "Could not find python*._pth in $PyStage" }
$pthLines = Get-Content $PthFile.FullName | Where-Object { $_ -ne '#import site' }
if ($pthLines -notcontains 'import site') { $pthLines += 'import site' }
if ($pthLines -notcontains '..\web') { $pthLines += '..\web' }
Set-Content -Path $PthFile.FullName -Value $pthLines -Encoding ASCII

# 2. Stage Web directory (already bundled by yarn run bundle)
$WebStage = Join-Path $Stage 'web'
Write-Host "Copying bundled web directory..."
robocopy (Join-Path $PgAdminSrc 'web') $WebStage /S /R:2 /W:2 /NFL /NDL /NP /XD node_modules .yarn regression tests feature_tests __pycache__ .cache | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy web failed with code $LASTEXITCODE" }

# Remove dev-only files from staged web
foreach ($f in @('config_local.py', 'pgadmin4.db', 'yarn.lock', '.yarnrc.yml', 'package.json', 'jest.config.js', 'babel.cfg', 'babel.config.json', 'webpack.config.js', 'webpack.shim.js', '.eslintrc.js', '.editorconfig')) {
    $fp = Join-Path $WebStage $f
    if (Test-Path $fp) { Remove-Item $fp -Force }
}

# Write isolated config_distro.py so custom pgAdmin never collides with any existing pgAdmin install
$DistroCfg = @"
import os
from pathlib import Path

SERVER_MODE = False
_BASE_DIR = Path(os.environ.get('LOCALAPPDATA', str(Path.home() / 'AppData' / 'Local'))) / 'PostGISMCP' / 'pgadmin4_profile'
_BASE_DIR.mkdir(parents=True, exist_ok=True)
SQLITE_PATH = str(_BASE_DIR / 'pgadmin4.db')
SESSION_DB_PATH = str(_BASE_DIR / 'sessions')
STORAGE_DIR = str(_BASE_DIR / 'storage')
LOG_FILE = str(_BASE_DIR / 'pgadmin4.log')
DEFAULT_BINARY_PATHS = {
    'pg': r'$PgBinDir',
    'ppas': ''
}
"@
Set-Content -Path (Join-Path $WebStage 'config_distro.py') -Value $DistroCfg -Encoding UTF8

# 3. Stage Electron Runtime
$ElectronZip = Join-Path $Downloads "electron-v$ElectronVersion-win32-x64.zip"
if (-not (Test-Path $ElectronZip)) {
    Write-Host "Downloading Electron v$ElectronVersion win32-x64..."
    curl.exe -f -L --silent --show-error -o $ElectronZip "https://github.com/electron/electron/releases/download/v$ElectronVersion/electron-v$ElectronVersion-win32-x64.zip"
    if ($LASTEXITCODE -ne 0) { throw "Failed to download Electron" }
}

$RuntimeStage = Join-Path $Stage 'runtime'
New-Item -ItemType Directory -Force -Path $RuntimeStage | Out-Null
tar -x -f $ElectronZip -C $RuntimeStage
if ($LASTEXITCODE -ne 0) { throw "Failed to extract Electron" }

Move-Item -Force (Join-Path $RuntimeStage 'electron.exe') (Join-Path $RuntimeStage 'PostGISMCP-pgAdmin4.exe')

$AppStage = Join-Path $RuntimeStage 'resources\app'
New-Item -ItemType Directory -Force -Path $AppStage | Out-Null
Copy-Item -Recurse -Force (Join-Path $PgAdminSrc 'runtime\assets') (Join-Path $AppStage 'assets')
Copy-Item -Recurse -Force (Join-Path $PgAdminSrc 'runtime\src') (Join-Path $AppStage 'src')
Copy-Item -Force (Join-Path $PgAdminSrc 'runtime\.yarnrc.yml') $AppStage
Copy-Item -Force (Join-Path $PgAdminSrc 'runtime\yarn.lock') $AppStage

# Isolate Electron userData & single-instance lock from standard pgAdmin 4
$pkgObj = Get-Content (Join-Path $PgAdminSrc 'runtime\package.json') -Raw | ConvertFrom-Json
$pkgObj.name = 'postgismcp-pgadmin4'
$pkgObj.description = 'PostGIS MCP for pgAdmin (Custom pgAdmin 4 Distribution)'
$pkgJson = $pkgObj | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText((Join-Path $AppStage 'package.json'), $pkgJson, [System.Text.UTF8Encoding]::new($false))

# Install only the 3 production runtime dependencies (axios, electron-context-menu, electron-store)
$toolsBin = Join-Path $Root '.tools\bin'
if (Test-Path $toolsBin) { $env:PATH = "$toolsBin;$env:PATH" }
Push-Location $AppStage
try {
    yarn workspaces focus --production
    if ($LASTEXITCODE -ne 0) { throw "yarn workspaces focus --production failed" }
} finally {
    Pop-Location
}
if (Test-Path (Join-Path $AppStage '.yarn')) { Remove-Item -Recurse -Force (Join-Path $AppStage '.yarn') }
if (Test-Path (Join-Path $AppStage 'yarn.lock')) { Remove-Item -Force (Join-Path $AppStage 'yarn.lock') }
if (Test-Path (Join-Path $AppStage '.yarnrc.yml')) { Remove-Item -Force (Join-Path $AppStage '.yarnrc.yml') }

# 4. Stage PostgreSQL client libs/tools into runtime\ (and LICENSE)
Copy-Item -Force (Join-Path $PgAdminSrc 'LICENSE') (Join-Path $Stage 'LICENSE-pgAdmin4.txt')
if (Test-Path $PgBinDir) {
    foreach ($f in @('libpq.dll', 'libintl-9.dll', 'libiconv-2.dll', 'liblz4.dll', 'libzstd.dll', 'zlib1.dll', 'pg_dump.exe', 'pg_dumpall.exe', 'pg_restore.exe', 'psql.exe')) {
        $srcF = Join-Path $PgBinDir $f
        if (Test-Path $srcF) { Copy-Item -Force $srcF $RuntimeStage }
    }
    Get-ChildItem $PgBinDir -Filter 'libcrypto-*-x64.dll' | ForEach-Object { Copy-Item -Force $_.FullName $RuntimeStage }
    Get-ChildItem $PgBinDir -Filter 'libssl-*-x64.dll' | ForEach-Object { Copy-Item -Force $_.FullName $RuntimeStage }
}

Write-Host "Staged custom pgAdmin 4 runtime successfully at $Stage" -ForegroundColor Green
