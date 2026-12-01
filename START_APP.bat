@echo off
setlocal
cd /d "%~dp0"
echo Checking locked frontend dependencies...
pushd "frontend"
call npm run release:install -- --if-needed
if errorlevel 1 (
  echo Frontend dependency installation failed. See npm output above.
  popd
  pause
  exit /b 1
)
popd
start "DFAB FastAPI" cmd /k call "%~dp0START_BACKEND.bat"
start "DFAB Frontend" cmd /k "cd /d ""%~dp0frontend"" && npm run dev"
echo Backend and frontend start commands launched.
