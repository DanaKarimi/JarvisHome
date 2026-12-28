param(
    [string]$RemoteHost = "ubuntu-pc",
    [string]$RemoteDir = "~/jarvis"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "==> Preparing remote directory $RemoteHost`:$RemoteDir ..." -ForegroundColor Cyan
ssh $RemoteHost "mkdir -p $RemoteDir/config $RemoteDir/core $RemoteDir/memory $RemoteDir/brain $RemoteDir/tools $RemoteDir/skills $RemoteDir/proactive $RemoteDir/family $RemoteDir/multimodal $RemoteDir/adapters $RemoteDir/scripts $RemoteDir/deploy $RemoteDir/api $RemoteDir/iot $RemoteDir/web $RemoteDir/tablet-bridge $RemoteDir/tests"

$TempTar = Join-Path $env:TEMP "jarvis_sync.tar.gz"
if (Test-Path $TempTar) {
    Remove-Item $TempTar -Force
}

Write-Host "==> Packaging project files (excluding runtime data, builds, secrets, and caches) ..." -ForegroundColor Cyan
Push-Location $ProjectRoot
try {
    tar -czf $TempTar `
        --exclude=".venv" `
        --exclude="__pycache__" `
        --exclude="*.pyc" `
        --exclude=".git" `
        --exclude=".pytest_cache" `
        --exclude=".env" `
        --exclude=".env.local" `
        --exclude=".env.production" `
        --exclude="logs" `
        --exclude="data" `
        --exclude="uploads" `
        --exclude="workspaces" `
        --exclude="node_modules" `
        --exclude="web/node_modules" `
        --exclude="dist" `
        --exclude="web/dist" `
        --exclude="*.tsbuildinfo" `
        --exclude="*.key" `
        --exclude="*.pem" `
        --exclude="*.db" `
        --exclude="*.sqlite*" `
        .
    if ($LASTEXITCODE -ne 0) {
        throw "tar packaging failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

Write-Host "==> Uploading archive to $RemoteHost`:$RemoteDir ..." -ForegroundColor Cyan
scp $TempTar "$RemoteHost`:$RemoteDir/jarvis_sync.tar.gz"
if ($LASTEXITCODE -ne 0) {
    throw "scp upload failed with exit code $LASTEXITCODE"
}

Write-Host "==> Extracting archive on $RemoteHost ..." -ForegroundColor Cyan
ssh $RemoteHost "cd $RemoteDir && tar -xzf jarvis_sync.tar.gz && rm -f jarvis_sync.tar.gz"
if ($LASTEXITCODE -ne 0) {
    throw "remote extraction failed with exit code $LASTEXITCODE"
}

Remove-Item $TempTar -Force -ErrorAction SilentlyContinue
Write-Host "==> Sync to $RemoteHost`:$RemoteDir completed successfully!" -ForegroundColor Green
