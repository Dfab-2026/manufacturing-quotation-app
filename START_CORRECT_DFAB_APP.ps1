Write-Host "Starting DFAB Manufacturing Quotation frontend..." -ForegroundColor Cyan
Set-Location "$PSScriptRoot\frontend"
npm run release:install -- --if-needed
if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed (exit $LASTEXITCODE)." }
npm run dev
