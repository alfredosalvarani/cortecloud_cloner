@echo off
chcp 65001 >nul
echo === Instalando CorteCloud Cloner ===
python -m venv .venv
call .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
playwright install chromium
echo.
echo Instalacao concluida!
echo Para testar em modo demo: python main.py --demo
echo Para executar normalmente:  python main.py
pause
