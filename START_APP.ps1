$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
# Repair incomplete dependencies using the committed lockfile before launching.
Push-Location "$PSScriptRoot\frontend"
try {
    npm run release:install -- --if-needed
    if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed (exit $LASTEXITCODE). See npm output above." }
} finally { Pop-Location }
Start-Process powershell -ArgumentList '-NoExit','-ExecutionPolicy','Bypass','-File',("`"{0}\START_BACKEND.ps1`"" -f $PSScriptRoot)
Start-Process powershell -ArgumentList '-NoExit','-Command',"Set-Location '$PSScriptRoot\frontend'; npm run dev"
