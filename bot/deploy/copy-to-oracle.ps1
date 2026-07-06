# Copy CursorBinance to Oracle VM from Windows PowerShell.
# Usage:
#   .\copy-to-oracle.ps1 -Ip "132.145.x.x" -KeyPath "$env:USERPROFILE\Downloads\oracle-bot.key"

param(
    [Parameter(Mandatory = $true)]
    [string] $Ip,

    [Parameter(Mandatory = $true)]
    [string] $KeyPath
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
if (-not (Test-Path "$ProjectRoot\bot\bot.py")) {
    $ProjectRoot = "d:\CursorBinance"
}

$ExcludeDirs = @(
    "node_modules", ".next", ".venv", "__pycache__", ".pytest_cache", "logs", "state"
)

Write-Host "Project: $ProjectRoot"
Write-Host "Target:  ubuntu@${Ip}:/opt/cursorbinance/"

ssh -i $KeyPath -o StrictHostKeyChecking=accept-new "ubuntu@$Ip" `
    "sudo mkdir -p /opt/cursorbinance && sudo chown ubuntu:ubuntu /opt/cursorbinance"

function Fix-UnixLineEndings {
    param([string] $Root)
    Get-ChildItem -Path $Root -Recurse -Filter *.sh -File | ForEach-Object {
        $text = [IO.File]::ReadAllText($_.FullName) -replace "`r`n", "`n" -replace "`r", "`n"
        [IO.File]::WriteAllText($_.FullName, $text, [Text.UTF8Encoding]::new($false))
    }
}

function Copy-TreeWithoutJunk {
    param(
        [string] $Source,
        [string] $Dest
    )
    $robocopyArgs = @(
        $Source, $Dest,
        "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/NC", "/NS", "/NP"
    )
    foreach ($dir in $ExcludeDirs) {
        $robocopyArgs += "/XD"
        $robocopyArgs += $dir
    }
    & robocopy @robocopyArgs | Out-Null
    # robocopy exit codes 0-7 mean success (files copied or nothing to do)
    if ($LASTEXITCODE -gt 7) {
        throw "robocopy failed copying $Source -> $Dest (exit $LASTEXITCODE)"
    }
}

# rsync is best when available (Git for Windows / WSL)
$rsync = Get-Command rsync -ErrorAction SilentlyContinue
if ($rsync) {
    Write-Host 'Using rsync (skips node_modules, .next, .venv, logs, state)...'
    $excludeArgs = $ExcludeDirs | ForEach-Object { "--exclude", $_ }
    & rsync -avz @excludeArgs `
        -e "ssh -i $KeyPath" `
        "$ProjectRoot/bot" "$ProjectRoot/dashboard" "$ProjectRoot/PROJECT_SPEC.md" `
        "ubuntu@${Ip}:/opt/cursorbinance/"
} else {
    Write-Host 'rsync not found - staging a slim copy (excludes node_modules, .next, etc.)...'
    $StageRoot = Join-Path $env:TEMP ("cursorbinance-deploy-{0}" -f ([Guid]::NewGuid().ToString('N').Substring(0, 8)))
    try {
        New-Item -ItemType Directory -Path "$StageRoot\bot" -Force | Out-Null
        New-Item -ItemType Directory -Path "$StageRoot\dashboard" -Force | Out-Null

        Copy-TreeWithoutJunk -Source "$ProjectRoot\bot" -Dest "$StageRoot\bot"
        Copy-TreeWithoutJunk -Source "$ProjectRoot\dashboard" -Dest "$StageRoot\dashboard"
        Copy-Item "$ProjectRoot\PROJECT_SPEC.md" "$StageRoot\" -Force
        Fix-UnixLineEndings -Root $StageRoot

        Write-Host 'Uploading staged files (few MB, not node_modules)...'
        scp -i $KeyPath -r `
            "$StageRoot\bot" `
            "$StageRoot\dashboard" `
            "$StageRoot\PROJECT_SPEC.md" `
            "ubuntu@${Ip}:/opt/cursorbinance/"
    } finally {
        if (Test-Path $StageRoot) {
            Remove-Item -Recurse -Force $StageRoot
        }
    }
}

Write-Host "Done. Next: ssh -i `"$KeyPath`" ubuntu@$Ip"
Write-Host '       cd /opt/cursorbinance; chmod +x bot/deploy/install_on_vm.sh; ./bot/deploy/install_on_vm.sh'
