"""Interface de linha de comando interativa com Rich (com suporte a Serviço com Módulos)."""
from __future__ import annotations

from typing import List, Optional, Tuple

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, IntPrompt, Prompt
from rich.table import Table

from . import __version__
from .cloner import ProjetoCloner
from .cortecloud_client import CorteCloudClient
from .material_matcher import buscar_no_catalogo
from .models import Material, Projeto, SugestaoMaterial

console = Console()


def resolver_material_cli(
    origem: Material,
    sugestoes: List[SugestaoMaterial],
    catalogo_destino: List[Material],
    motivo: str,
) -> Tuple[Optional[Material], bool]:
    console.print()
    console.print(
        Panel(
            f"[bold yellow]IMPORTAÇÃO PAUSADA — Material indisponível na central de destino[/bold yellow]\n\n"
            f"[bold]Motivo:[/bold] {motivo}\n"
            f"[bold]Origem:[/bold] {origem.nome}  "
            f"[dim](Tipo: {origem.tipo.value} | Código: {origem.codigo or '-'} | "
            f"Espessura: {f'{origem.espessura_mm:g}mm' if origem.espessura_mm else '-'})[/dim]",
            title="Substituição Inteligente de Material",
            border_style="yellow",
        )
    )

    tabela = Table(title="Melhores sugestões similares disponíveis")
    tabela.add_column("#", justify="right", style="cyan", no_wrap=True)
    tabela.add_column("Afinidade", justify="right", style="green")
    tabela.add_column("Material na Central Destino", style="bold")
    tabela.add_column("Código", style="dim")
    tabela.add_column("Por que é similar")

    for i, sug in enumerate(sugestoes, start=1):
        tabela.add_row(
            str(i),
            f"{sug.score:.0f}%",
            sug.material.nome,
            sug.material.codigo or "-",
            " · ".join(sug.motivos[:3]),
        )
    console.print(tabela)

    console.print("[dim]Opções: digite o número da sugestão, 'b' para buscar outro material no catálogo, ou 'p' para pular.[/dim]")
    while True:
        escolha = Prompt.ask("Qual material deseja usar?", default="1").strip().lower()
        if escolha == "p":
            return None, False
        if escolha == "b":
            termo = Prompt.ask("Buscar no catálogo destino (cor, nome, espessura ou código)")
            encontrados = buscar_no_catalogo(termo, catalogo_destino, tipo=origem.tipo, limite=10)
            if not encontrados:
                console.print("[red]Nenhum material encontrado para esse termo.[/red]")
                continue
            for idx, m in enumerate(encontrados, start=1):
                console.print(f"  [cyan]{idx}[/cyan]. {m.nome} [dim]({m.codigo or '-'})[/dim]")
            num = IntPrompt.ask("Escolha o número", default=1)
            if 1 <= num <= len(encontrados):
                lembrar = Confirm.ask("Salvar essa substituição para próximos clones nesta central?", default=True)
                return encontrados[num - 1], lembrar
        elif escolha.isdigit():
            idx = int(escolha)
            if 1 <= idx <= len(sugestoes):
                lembrar = Confirm.ask("Salvar essa substituição para próximos clones nesta central?", default=True)
                return sugestoes[idx - 1].material, lembrar
        console.print("[red]Opção inválida. Tente novamente.[/red]")


def _exibir_relatorio(novo_projeto: Projeto, relatorio) -> None:
    console.print()
    tabela = Table(title=f"Resumo do Clone: {novo_projeto.titulo}")
    tabela.add_column("Métrica", style="bold")
    tabela.add_column("Valor", justify="right")
    tabela.add_row("Modalidade", relatorio.modalidade)
    tabela.add_row("Central de Origem", relatorio.central_origem)
    tabela.add_row("Central de Destino", relatorio.central_destino)
    tabela.add_row("Módulos Paramétricos Clonados", str(relatorio.total_modulos))
    tabela.add_row("Campos de Material Remapeados nos Módulos", str(relatorio.campos_modulo_substituidos))
    tabela.add_row("Total de Peças Clonadas", str(relatorio.total_pecas))
    tabela.add_row("Materiais com Match Exato", str(relatorio.materiais_exatos))
    tabela.add_row("Materiais Substituídos", str(relatorio.materiais_substituidos))
    tabela.add_row("Materiais Ignorados", str(relatorio.materiais_ignorados))
    if relatorio.arquivo_modulos_replay:
        tabela.add_row("Pacote Replay de Módulos", relatorio.arquivo_modulos_replay)
    if relatorio.arquivo_exportado:
        tabela.add_row("Snapshot JSON Exportado", relatorio.arquivo_exportado)
    console.print(tabela)


def executar_cli(demo: bool = False, debug: bool = False) -> None:
    console.print(
        Panel(
            "[bold cyan]CorteCloud Cloner[/bold cyan]\n"
            "Clonagem inteligente de projetos (incluindo Serviço com Módulos) entre centrais",
            expand=False,
        )
    )

    if demo:
        from demo_data import (
            obter_catalogo_destino_demo,
            obter_centrais_demo,
            obter_projetos_demo,
        )

        console.print("[yellow]Modo DEMO ativo (Serviço com Módulos offline).[/yellow]\n")
        centrais = obter_centrais_demo()
        projeto_escolhido = obter_projetos_demo()[0]
        central_destino = centrais[1]
        console.print(f"[bold]Projeto de origem:[/bold] {projeto_escolhido.titulo} ({projeto_escolhido.central_origem.nome})")
        console.print(f"[bold]Módulos detectados:[/bold] {len(projeto_escolhido.modulos)}")
        console.print(f"[bold]Central de destino:[/bold] {central_destino.nome}")

        catalogo_destino = obter_catalogo_destino_demo(central_destino.id)
        cloner = ProjetoCloner()
        novo_projeto, relatorio = cloner.clonar(
            projeto_origem=projeto_escolhido,
            central_destino=central_destino,
            catalogo_destino=catalogo_destino,
            resolver_material=resolver_material_cli,
            ao_progredir=lambda msg, pct: console.print(f"[dim][{pct:3.0f}%] {msg}[/dim]"),
        )
        _exibir_relatorio(novo_projeto, relatorio)
        return

    email = Prompt.ask("E-mail do CorteCloud (deixe em branco para login manual no navegador)", default="")
    senha = Prompt.ask("Senha (deixe em branco para login manual)", password=True, default="") if email else ""

    client = CorteCloudClient(headless=False, debug=debug)
    try:
        console.print("Abrindo navegador...")
        client.iniciar()
        if not client.login(email=email, senha=senha):
            console.print("[red]Tempo limite de login atingido.[/red]")
            return

        centrais = client.listar_centrais()
        if len(centrais) < 2:
            console.print("[yellow]Aviso: menos de 2 centrais detectadas automaticamente. Navegue até as centrais no CorteCloud.[/yellow]")
            return

        for i, c in enumerate(centrais, start=1):
            console.print(f"  [cyan]{i}[/cyan]. {c.nome} ({c.cidade})")
        idx_origem = IntPrompt.ask("Escolha o número da central de ORIGEM", default=1)
        idx_destino = IntPrompt.ask("Escolha o número da central de DESTINO", default=2)
        central_origem = centrais[idx_origem - 1]
        central_destino = centrais[idx_destino - 1]

        projetos = client.listar_projetos()
        if not projetos:
            console.print("[red]Nenhum projeto encontrado automaticamente.[/red]")
            return
        for i, p in enumerate(projetos, start=1):
            console.print(f"  [cyan]{i}[/cyan]. {p['titulo']} [dim](ID: {p['id']})[/dim]")
        idx_proj = IntPrompt.ask("Escolha o projeto para clonar", default=1)
        proj_info = projetos[idx_proj - 1]

        projeto_origem = client.extrair_projeto(proj_info["id"], central_origem)
        catalogo_destino = client.listar_materiais_central(central_destino)

        cloner = ProjetoCloner()
        novo_projeto, relatorio = cloner.clonar(
            projeto_origem=projeto_origem,
            central_destino=central_destino,
            catalogo_destino=catalogo_destino,
            resolver_material=resolver_material_cli,
            ao_progredir=lambda msg, pct: console.print(f"[dim][{pct:3.0f}%] {msg}[/dim]"),
        )
        _exibir_relatorio(novo_projeto, relatorio)

        if Confirm.ask("Deseja abrir a nova central e enviar o projeto/módulos agora?", default=True):
            if novo_projeto.modalidade == "servico_com_modulos" and novo_projeto.modulos:
                res = client.criar_projeto_com_modulos(novo_projeto, central_destino)
                console.print(
                    f"[green]Módulos enviados via replay: {res['modulos_enviados']}/{res['modulos_total']}[/green]"
                )
                for falha in res.get("falhas", []):
                    console.print(f"  [yellow]Aviso ({falha['modulo']}): {falha['motivo']}[/yellow]")
            else:
                url = client.criar_projeto_na_central(novo_projeto, central_destino)
                console.print(f"[green]Lista de peças copiada para a área de transferência! Página aberta: {url}[/green]")
            Prompt.ask("Pressione Enter quando terminar de conferir no navegador para fechar")
    finally:
        client.fechar()
