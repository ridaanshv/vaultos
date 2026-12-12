@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-vaultos.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
  echo.
  echo VaultOS exited with error code %EXIT_CODE%.
  pause
)
exit /b %EXIT_CODE%
