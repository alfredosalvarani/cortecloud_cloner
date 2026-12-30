"""Ponto de entrada do CorteCloud Cloner."""
from __future__ import annotations

import argparse
import ctypes
import sys

from src import __version__


def _configurar_icone_barra_tarefas_windows() -> None:
    """Define um AppUserModelID próprio para o Windows exibir o ícone do Cloner na barra de tarefas."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("cortecloud.cloner.desktop")
        except Exception:
            # Falha silenciosa em ambientes restritos sem impedir a abertura da interface
            pass


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Clonador inteligente de projetos entre centrais do CorteCloud."
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"CorteCloud Cloner v{__version__}",
    )
    parser.add_argument(
        "--cli",
        action="store_true",
        help="Executa no terminal interativo (Rich) em vez da interface gráfica desktop.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Executa em modo de demonstração offline com dados fictícios de marcenaria.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Exibe o navegador Playwright, ativa logs de rede e habilita o botão 'Salvar Debug Rede'.",
    )
    args = parser.parse_args()

    if args.cli:
        from src.cli import executar_cli

        executar_cli(demo=args.demo, debug=args.debug)
    else:
        _configurar_icone_barra_tarefas_windows()
        from src.gui import executar_gui

        executar_gui(demo=args.demo, debug=args.debug)


if __name__ == "__main__":
    main()
