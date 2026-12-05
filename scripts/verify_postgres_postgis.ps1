<#
.SYNOPSIS
  Verifies PostgreSQL 18 + PostGIS 3.7 installation by creating a test database,
  enabling PostGIS, and running SELECT version(); and SELECT PostGIS_Full_Version();
  Prompts securely for password in memory only; never stores or logs passwords.
#>
$ErrorActionPreference = 'Stop'
$Psql = 'C:\Program Files\PostgreSQL\18\bin\psql.exe'
if (-not (Test-Path $Psql)) {
    Write-Error "psql.exe not found at $Psql"
    exit 1
}

$sec = Read-Host -AsSecureString "Enter password for PostgreSQL user 'postgres'"
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try {
    $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)

    Write-Host "`n--- 1. Checking PostgreSQL version() ---" -ForegroundColor Cyan
    $ver = & $Psql -h 127.0.0.1 -p 5432 -U postgres -d postgres -t -A -c "SELECT version();"
    if ($LASTEXITCODE -ne 0) { throw "Failed to connect to PostgreSQL on 127.0.0.1:5432" }
    Write-Host $ver

    Write-Host "`n--- 2. Creating test database 'gis_verify' (if needed) ---" -ForegroundColor Cyan
    $exists = & $Psql -h 127.0.0.1 -p 5432 -U postgres -d postgres -t -A -c "SELECT 1 FROM pg_database WHERE datname = 'gis_verify';"
    if ("$exists".Trim() -ne '1') {
        & $Psql -h 127.0.0.1 -p 5432 -U postgres -d postgres -c "CREATE DATABASE gis_verify;"
    } else {
        Write-Host "Database 'gis_verify' already exists."
    }

    Write-Host "`n--- 3. Enabling PostGIS and checking PostGIS_Full_Version() ---" -ForegroundColor Cyan
    & $Psql -h 127.0.0.1 -p 5432 -U postgres -d gis_verify -c "CREATE EXTENSION IF NOT EXISTS postgis;"
    $pgis = & $Psql -h 127.0.0.1 -p 5432 -U postgres -d gis_verify -t -A -c "SELECT PostGIS_Full_Version();"
    if ($LASTEXITCODE -ne 0) { throw "PostGIS verification failed" }
    Write-Host $pgis
    Write-Host "`nPostgreSQL & PostGIS verification succeeded." -ForegroundColor Green
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
