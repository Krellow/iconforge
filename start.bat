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

REM With an NVIDIA GPU, install the AI features (background removal, upscaling).
REM Fast when already installed; --inexact keeps other extras such as dev tools.
where nvidia-smi >nul 2>nul
if not errorlevel 1 (
  uv sync --extra ai --inexact
  if errorlevel 1 echo GPU features could not be installed; starting without them.
)

uv run iconforge %*
pause
