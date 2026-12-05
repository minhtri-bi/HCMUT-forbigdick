@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where uv >nul 2>&1
if errorlevel 1 (
  echo [!] Chua tim thay cong cu "uv".
  echo     Hay cai dat uv 1 lan bang PowerShell:
  echo     powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  echo.
  pause
  exit /b 1
)

echo Dang khoi dong Lich Bach Khoa (100%% Chi doc tren 127.0.0.1)...
uv run --locked hcmut-plan web
if errorlevel 1 (
  echo.
  echo [!] Ung dung dung voi ma loi %ERRORLEVEL%.
  pause
)
