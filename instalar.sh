#!/usr/bin/env bash
set -e
echo "=== Instalando CorteCloud Cloner ==="
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
playwright install chromium
echo ""
echo "Instalação concluída!"
echo "Para testar em modo demo: python main.py --demo"
echo "Para executar normalmente:  python main.py"
