@echo off
chcp 65001 >nul
echo ============================================
echo   CorteCloud Cloner - Build Windows (.exe)
echo ============================================

if not exist ".venv\Scripts\python.exe" (
    echo [1/5] Criando ambiente virtual...
    python -m venv .venv
)

call .venv\Scripts\activate.bat
echo [2/5] Instalando dependencias e PyInstaller...
pip install -r requirements.txt pyinstaller
if errorlevel 1 exit /b 1

echo [3/5] Baixando Chromium para incluir no pacote...
set "PLAYWRIGHT_BROWSERS_PATH=0"
python -m playwright install chromium
if errorlevel 1 exit /b 1

echo [4/5] Gerando executavel com PyInstaller...
pyinstaller --clean --noconfirm cortecloud_cloner.spec
if errorlevel 1 exit /b 1
dist\CorteCloudCloner\CorteCloudCloner.exe --playwright-smoke-test
if errorlevel 1 exit /b 1

echo [5/5] Gerando instalador (Inno Setup)...
set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if exist "%ISCC%" (
    for /f "delims=" %%v in ('python -c "from src import __version__; print(__version__)"') do set "APP_VER=%%v"
    "%ISCC%" /DMyAppVersion=%APP_VER% installer\cortecloud_cloner.iss
    echo.
    echo Instalador pronto em: dist\installer\CorteCloudCloner-Setup-%APP_VER%.exe
) else (
    echo Inno Setup nao encontrado. O executavel portatil esta em: dist\CorteCloudCloner\CorteCloudCloner.exe
)
pause
