$ErrorActionPreference = 'Stop'
$sec = Read-Host -AsSecureString "Enter password for PostgreSQL user 'postgres' (in memory only)"
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try {
    $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    $RepoRoot = Split-Path -Parent $PSScriptRoot
    Set-Location $RepoRoot
    $py = if (Test-Path '.\.venv313\Scripts\python.exe') { '.\.venv313\Scripts\python.exe' } else { '.\.venv\Scripts\python.exe' }
    & $py -m pytest tests\test_core_unit.py tests\test_postgis_integration.py -v
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
