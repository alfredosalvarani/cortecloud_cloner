@echo off
chcp 65001 >nul
echo ============================================
echo   CorteCloud Cloner - Build Windows (.exe)
echo ============================================

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Criando ambiente virtual...
    python -m venv .venv
)

call .venv\Scripts\activate.bat
echo [2/4] Instalando dependencias e PyInstaller...
pip install -r requirements.txt pyinstaller

echo [3/4] Gerando executavel com PyInstaller...
pyinstaller --clean --noconfirm cortecloud_cloner.spec

echo [4/4] Gerando instalador (Inno Setup)...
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
