$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location (Join-Path $Root "frontend")
Write-Host "Starting DFAB AI Quotation frontend from:" (Get-Location)
Write-Host "Open http://localhost:3000/ (old /upload bookmarks redirect to the same app)."
npm run release:install -- --if-needed
if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed (exit $LASTEXITCODE)." }
npm run dev
