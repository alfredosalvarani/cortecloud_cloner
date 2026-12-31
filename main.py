"""Ponto de entrada do CorteCloud Cloner."""
from __future__ import annotations

import argparse
import ctypes
import os
import sys
import tempfile
from pathlib import Path

from src import __version__


def _configurar_icone_barra_tarefas_windows() -> None:
    """Define um AppUserModelID próprio para o Windows exibir o ícone do Cloner na barra de tarefas."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("cortecloud.cloner.desktop")
        except Exception:
            # Falha silenciosa em ambientes restritos sem impedir a abertura da interface
            pass


def _testar_playwright() -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content("<title>CorteCloud Cloner</title>")
            if page.title() != "CorteCloud Cloner" or page.evaluate("1 + 1") != 2:
                raise RuntimeError("O teste do Chromium não foi concluído.")
        finally:
            browser.close()


def _configurar_caminho_navegadores_playwright() -> None:
    if getattr(sys, "frozen", False):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "0")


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
    parser.add_argument(
        "--playwright-smoke-test",
        action="store_true",
        help="Abre o Chromium em modo headless para validar a instalação.",
    )
    args = parser.parse_args()
    _configurar_caminho_navegadores_playwright()

    if args.playwright_smoke_test:
        try:
            _testar_playwright()
        except Exception as error:
            message = f"Falha no teste do Chromium: {error}"
            log_path = Path(
                os.environ.get("CORTECLOUD_SMOKE_TEST_LOG")
                or Path(tempfile.gettempdir()) / "cortecloud-playwright-smoke.log"
            )
            log_path.write_text(f"{type(error).__name__}: {error}\n", encoding="utf-8")
            if sys.stderr is not None:
                try:
                    print(message, file=sys.stderr)
                except (OSError, ValueError):
                    pass
            raise SystemExit(1) from error
    elif args.cli:
        from src.cli import executar_cli

        executar_cli(demo=args.demo, debug=args.debug)
    else:
        _configurar_icone_barra_tarefas_windows()
        from src.gui import executar_gui

        executar_gui(demo=args.demo, debug=args.debug)


if __name__ == "__main__":
    main()
