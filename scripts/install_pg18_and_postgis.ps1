#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Cleans leftover C:\Program Files\PostgreSQL\17 and 18 folders and launches
  official PostgreSQL 18.7-3 and PostGIS 3.7.0-3 installers interactively.
  Does NOT store or log any database passwords.
#>

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Downloads = Join-Path $RepoRoot 'downloads'
$PgInstaller = Join-Path $Downloads 'postgresql-18.7-3-windows-x64.exe'
$PostgisInstaller = Join-Path $Downloads 'postgis-bundle-pg18x64-setup-3.7.0-3.exe'

Write-Host "=== 1. Cleaning leftover PostgreSQL 17/18 folders ===" -ForegroundColor Cyan
foreach ($dir in @('C:\Program Files\PostgreSQL\17', 'C:\Program Files\PostgreSQL\18')) {
    if (Test-Path $dir) {
        Write-Host "Removing leftover folder: $dir"
        Remove-Item -Path $dir -Recurse -Force
    }
}
if ((Test-Path 'C:\Program Files\PostgreSQL') -and ((Get-ChildItem 'C:\Program Files\PostgreSQL').Count -eq 0)) {
    Remove-Item 'C:\Program Files\PostgreSQL' -Force
}

Write-Host ""
Write-Host "=== 2. Launching Official PostgreSQL 18.7-3 Installer ===" -ForegroundColor Cyan
Write-Host "Keep default path: C:\Program Files\PostgreSQL\18" -ForegroundColor Yellow
Write-Host "Keep default port: 5432" -ForegroundColor Yellow
Write-Host "Enter and remember your 'postgres' superuser password." -ForegroundColor Yellow
Write-Host "Uncheck 'Launch Stack Builder at exit' (we will run PostGIS installer next)." -ForegroundColor Yellow
$p1 = Start-Process -FilePath $PgInstaller -Wait -PassThru
if ($p1.ExitCode -ne 0) {
    Write-Warning "PostgreSQL installer exited with code $($p1.ExitCode)."
}

Write-Host ""
Write-Host "=== 3. Launching Official PostGIS 3.7.0-3 Installer for PostgreSQL 18 ===" -ForegroundColor Cyan
Write-Host "Select 'PostGIS' component and destination: C:\Program Files\PostgreSQL\18" -ForegroundColor Yellow
$p2 = Start-Process -FilePath $PostgisInstaller -Wait -PassThru
if ($p2.ExitCode -ne 0) {
    Write-Warning "PostGIS installer exited with code $($p2.ExitCode)."
}

Write-Host ""
Write-Host "=== Done! Checking PostgreSQL service and port 5432 ===" -ForegroundColor Green
Get-Service *postg* -ErrorAction SilentlyContinue | Format-Table Name, DisplayName, Status -AutoSize
Get-NetTCPConnection -LocalPort 5432 -ErrorAction SilentlyContinue | Select-Object LocalAddress, LocalPort, State
Pause
