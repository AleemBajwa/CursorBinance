# Run once in PowerShell (Admin not required):
#   cd D:\CursorBinance
#   .\fix-ssh-key.ps1

$key = "D:\CursorBinance\ssh-key-2026-05-23.key"
if (-not (Test-Path $key)) {
    Write-Error "Key not found: $key"
    exit 1
}

icacls $key /inheritance:r
icacls $key /remove "Authenticated Users" 2>$null
icacls $key /remove "Users" 2>$null
icacls $key /remove "BUILTIN\Users" 2>$null
icacls $key /grant:r "$($env:USERNAME):(R)"

Write-Host "Key permissions fixed. Test with:"
Write-Host "ssh -i `"$key`" ubuntu@161.118.222.3"
