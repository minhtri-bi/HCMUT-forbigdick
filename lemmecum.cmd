@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "UV_BIN="
for /f "delims=" %%I in ('where uv 2^>nul') do (
  if not defined UV_BIN set "UV_BIN=%%I"
)
if not defined UV_BIN if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV_BIN=%USERPROFILE%\.local\bin\uv.exe"
if not defined UV_BIN if exist "%USERPROFILE%\.cargo\bin\uv.exe" set "UV_BIN=%USERPROFILE%\.cargo\bin\uv.exe"

if not defined UV_BIN (
  echo [!] Chua tim thay cong cu "uv".
  set /p "INSTALL_UV=Ban co muon cai uv ngay bang installer chinh thuc cua Astral? [Y/N]: "
  if /i not "%INSTALL_UV%"=="Y" (
    echo     Ban co the tu cai uv 1 lan bang PowerShell:
    echo     powershell -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex"
    exit /b 1
  )
  powershell -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex"
  if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV_BIN=%USERPROFILE%\.local\bin\uv.exe"
  if not defined UV_BIN if exist "%USERPROFILE%\.cargo\bin\uv.exe" set "UV_BIN=%USERPROFILE%\.cargo\bin\uv.exe"
)

if not defined UV_BIN (
  echo [!] Van chua tim thay uv. Hay mo lai cua so terminal roi chay lai: lemmecum
  exit /b 1
)

echo Dang khoi dong Lich Bach Khoa (100%% Chi doc tren 127.0.0.1)...
"%UV_BIN%" run --locked hcmut-plan web %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [!] Ung dung dung voi ma loi %RC%.
  exit /b %RC%
)
