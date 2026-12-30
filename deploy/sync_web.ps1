param(
    [string]$RemoteHost = "ubuntu-pc",
    [string]$RemoteDir = "~/jarvis"
)

$ErrorActionPreference = "Stop"
$DeployDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $DeployDir
$WebDir = Join-Path $ProjectRoot "web"
$DistDir = Join-Path $WebDir "dist"

Write-Host "==> Building React/Vite PWA in $WebDir ..." -ForegroundColor Cyan
Push-Location $WebDir
try {
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) {
        throw "Frontend build failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

$IndexFile = Join-Path $DistDir "index.html"
if (-not (Test-Path $IndexFile)) {
    throw "Expected build artifact not found: $IndexFile"
}

$TempTar = Join-Path $env:TEMP "jarvis_web_dist.tar.gz"
if (Test-Path $TempTar) {
    Remove-Item $TempTar -Force
}

Write-Host "==> Packaging ONLY web/dist static assets ..." -ForegroundColor Cyan
Push-Location $DistDir
try {
    tar -czf $TempTar .
    if ($LASTEXITCODE -ne 0) {
        throw "tar packaging of web/dist failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

Write-Host "==> Uploading web/dist to $RemoteHost`:$RemoteDir/web/dist ..." -ForegroundColor Cyan
ssh $RemoteHost "mkdir -p $RemoteDir/web/dist"
if ($LASTEXITCODE -ne 0) {
    throw "Remote mkdir failed with exit code $LASTEXITCODE"
}

scp $TempTar "$RemoteHost`:$RemoteDir/jarvis_web_dist.tar.gz"
if ($LASTEXITCODE -ne 0) {
    throw "scp upload failed with exit code $LASTEXITCODE"
}

# Replace ONLY files inside web/dist; never touch .env, data/, logs/, or Python source.
ssh $RemoteHost "cd $RemoteDir && rm -rf web/dist/* && tar -xzf jarvis_web_dist.tar.gz -C web/dist && rm -f jarvis_web_dist.tar.gz && test -f web/dist/index.html && ls -lh web/dist/index.html"
if ($LASTEXITCODE -ne 0) {
    throw "Remote extraction or verification failed with exit code $LASTEXITCODE"
}

Remove-Item $TempTar -Force -ErrorAction SilentlyContinue
Write-Host "==> Synced web/dist to $RemoteHost`:$RemoteDir/web/dist cleanly!" -ForegroundColor Green
