@echo off
REM IconForge launcher for Windows. Double-click to start; the UI opens in your browser.
cd /d "%~dp0"

where uv >nul 2>nul
if errorlevel 1 (
  echo Installing uv ^(Python manager^)...
  powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex"
  set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

git pull --rebase --autostash >nul 2>nul


uv run iconforge %*
pause
