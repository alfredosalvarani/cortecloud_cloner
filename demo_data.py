"""Dados realistas de demonstração (3 tipos de projeto + central com vínculo pendente)."""
from __future__ import annotations

from typing import List

from src.models import (
    Central,
    FitaBordaAplicada,
    Material,
    Modulo,
    Peca,
    Projeto,
    TipoMaterial,
    TipoProjeto,
    Usinagem,
)


def obter_centrais_demo() -> List[Central]:
    return [
        Central(
            id="central_origem_01",
            nome="Madeireira Paulista (Itapira)",
            cidade="Itapira - SP",
            linha_producao_padrao="Linha Módulos 3D CNC",
            vinculo_pendente=False,
            status_vinculo="aceito",
        ),
        Central(
            id="central_destino_02",
            nome="GMAD Campinas",
            cidade="Campinas - SP",
            linha_producao_padrao="Linha Módulos Express",
            vinculo_pendente=False,
            status_vinculo="aceito",
        ),
        Central(
            id="central_destino_03",
            nome="Madeiranit Leme",
            cidade="Leme - SP",
            linha_producao_padrao="Linha Módulos 3D",
            vinculo_pendente=True,
            status_vinculo="pendente",
        ),
    ]


def obter_projetos_demo() -> List[Projeto]:
    centrais = obter_centrais_demo()
    origem = centrais[0]

    materiais = {
        "ch_branco_18": Material(
            id="ch_branco_18",
            codigo="DUR-BTX-18",
            nome="MDF Branco TX Duratex 18mm",
            tipo=TipoMaterial.CHAPA,
            fabricante="Duratex",
            espessura_mm=18.0,
            largura_mm=1840,
            comprimento_mm=2750,
            acabamento="TX",
        ),
        "ch_freijo_18": Material(
            id="ch_freijo_18",
            codigo="ARA-FRJ-18",
            nome="MDF Freijó Puro Arauco 18mm",
            tipo=TipoMaterial.CHAPA,
            fabricante="Arauco",
            espessura_mm=18.0,
            largura_mm=1850,
            comprimento_mm=2750,
            acabamento="Poro",
            tem_veio=True,
        ),
        "ch_grafite_15": Material(
            id="ch_grafite_15",
            codigo="GUA-GRF-15",
            nome="MDF Grafite Matt Guararapes 15mm",
            tipo=TipoMaterial.CHAPA,
            fabricante="Guararapes",
            espessura_mm=15.0,
            largura_mm=1850,
            comprimento_mm=2750,
            acabamento="Matt",
        ),
        "ch_fundo_6": Material(
            id="ch_fundo_6",
            codigo="DUR-BTX-06",
            nome="MDF Branco TX Duratex 6mm",
            tipo=TipoMaterial.CHAPA,
            fabricante="Duratex",
            espessura_mm=6.0,
            largura_mm=1840,
            comprimento_mm=2750,
            acabamento="TX",
        ),
        "ft_branco_22": Material(
            id="ft_branco_22",
            codigo="FIT-BR-22045",
            nome="Fita de Borda Branco TX 22x0.45mm",
            tipo=TipoMaterial.FITA,
            espessura_mm=0.45,
            largura_mm=22.0,
            acabamento="TX",
        ),
        "ft_freijo_22": Material(
            id="ft_freijo_22",
            codigo="FIT-FRJ-221",
            nome="Fita de Borda Freijó Puro Arauco 22x1mm",
            tipo=TipoMaterial.FITA,
            espessura_mm=1.0,
            largura_mm=22.0,
            fabricante="Arauco",
        ),
        "comp_dobr": Material(
            id="comp_dobr",
            codigo="DOB-AM-110",
            nome="Dobradiça Reta 110 com Amortecedor",
            tipo=TipoMaterial.COMPONENTE,
            fabricante="FGVTN",
        ),
    }

    cozinha_modulos = Projeto(
        id="PRJ-2026-0142",
        titulo="Cozinha Planejada Apt 402",
        central_origem=origem,
        cliente_nome="Mariana Souza",
        grupo_preco="Marceneiro Ouro",
        linha_producao="Linha Módulos 3D CNC",
        observacoes="Projeto em Serviço com Módulos. Conferir sentido do veio no Freijó.",
        modalidade=TipoProjeto.MODULOS.value,
        materiais=materiais,
        modulos=[
            Modulo(
                id="M1",
                nome="Balcão Pia 2 Portas",
                categoria="Cozinha",
                largura_mm=1200,
                altura_mm=850,
                profundidade_mm=580,
                endpoint_criacao="https://cortecloud.com.br/api/services/modules",
                payload_bruto={
                    "company_id": "central_origem_01",
                    "name": "Balcão Pia 2 Portas",
                    "dimensions": {"width": 1200, "height": 850, "depth": 580},
                    "body": {
                        "material_id": "ch_branco_18",
                        "material_name": "MDF Branco TX Duratex 18mm",
                        "tape_id": "ft_branco_22",
                    },
                    "back_panel": {"panel_id": "ch_fundo_6", "thickness_mm": 6, "recesso_mm": 12},
                    "doors": [
                        {
                            "side": "left",
                            "material_id": "ch_freijo_18",
                            "material_name": "MDF Freijó Puro Arauco 18mm",
                            "edge_id": "ft_freijo_22",
                            "hardware_id": "comp_dobr",
                            "hinges_count": 2,
                        },
                        {
                            "side": "right",
                            "material_id": "ch_freijo_18",
                            "material_name": "MDF Freijó Puro Arauco 18mm",
                            "edge_id": "ft_freijo_22",
                            "hardware_id": "comp_dobr",
                            "hinges_count": 2,
                        },
                    ],
                },
            ),
            Modulo(
                id="M2",
                nome="Aéreo 1 Prateleira",
                categoria="Cozinha",
                largura_mm=1200,
                altura_mm=700,
                profundidade_mm=350,
                endpoint_criacao="https://cortecloud.com.br/api/services/modules",
                payload_bruto={
                    "company_id": "central_origem_01",
                    "name": "Aéreo 1 Prateleira",
                    "dimensions": {"width": 1200, "height": 700, "depth": 350},
                    "shelves": [
                        {
                            "index": 1,
                            "height_from_base_mm": 340,
                            "material_id": "ch_grafite_15",
                            "material_name": "MDF Grafite Matt Guararapes 15mm",
                            "fita_c1": "ft_branco_22",
                        }
                    ],
                },
            ),
        ],
        pecas=[
            Peca(
                id="P1",
                quantidade=2,
                comprimento_mm=832,
                largura_mm=580,
                material_id="ch_branco_18",
                funcao="Lateral Balcão",
                modulo_id="M1",
                fitas=FitaBordaAplicada(c1_material_id="ft_branco_22", l1_material_id="ft_branco_22"),
                usinagens=[Usinagem(tipo="minifix", descricao="4 furos minifix topo")],
            ),
            Peca(
                id="P2",
                quantidade=2,
                comprimento_mm=710,
                largura_mm=596,
                material_id="ch_freijo_18",
                funcao="Porta Balcão",
                modulo_id="M1",
                fitas=FitaBordaAplicada(
                    c1_material_id="ft_freijo_22",
                    c2_material_id="ft_freijo_22",
                    l1_material_id="ft_freijo_22",
                    l2_material_id="ft_freijo_22",
                ),
                usinagens=[Usinagem(tipo="dobradica", descricao="2 canecos 35mm")],
            ),
            Peca(
                id="P3",
                quantidade=1,
                comprimento_mm=1164,
                largura_mm=330,
                material_id="ch_grafite_15",
                funcao="Prateleira Aéreo",
                modulo_id="M2",
                fitas=FitaBordaAplicada(c1_material_id="ft_branco_22"),
            ),
            Peca(
                id="P4",
                quantidade=1,
                comprimento_mm=1180,
                largura_mm=820,
                material_id="ch_fundo_6",
                funcao="Fundo Balcão",
                modulo_id="M1",
            ),
        ],
        componentes_extras=[{"material_id": "comp_dobr", "quantidade": 4, "descricao": "Portas Balcão Pia"}],
    )

    closet_completo = Projeto(
        id="PRJ-2026-0188",
        titulo="Closet Suíte Master",
        central_origem=origem,
        cliente_nome="Carlos Eduardo",
        modalidade=TipoProjeto.COMPLETO.value,
        materiais={"ch_branco_18": materiais["ch_branco_18"]},
        pecas=[
            Peca(id="C1", quantidade=4, comprimento_mm=2200, largura_mm=550, material_id="ch_branco_18", funcao="Lateral Closet")
        ],
    )

    tiras_full = Projeto(
        id="PRJ-2026-0205",
        titulo="Lote Tiras Painel Sala",
        central_origem=origem,
        cliente_nome="Obra Centro",
        modalidade=TipoProjeto.TIRAS.value,
        materiais={"ch_freijo_18": materiais["ch_freijo_18"]},
        pecas=[
            Peca(id="T1", quantidade=10, comprimento_mm=2700, largura_mm=120, material_id="ch_freijo_18", funcao="Tira Ripado")
        ],
    )

    return [cozinha_modulos, closet_completo, tiras_full]


def obter_catalogo_destino_demo(central_id: str) -> List[Material]:
    return [
        Material(id="dst_branco_18", codigo="DUR-BTX-18", nome="MDF Branco TX Duratex 18mm", tipo=TipoMaterial.CHAPA, fabricante="Duratex", espessura_mm=18.0, acabamento="TX", estoque=45),
        Material(id="dst_branco_06", codigo="DUR-BTX-06", nome="MDF Branco TX Duratex 6mm", tipo=TipoMaterial.CHAPA, fabricante="Duratex", espessura_mm=6.0, acabamento="TX", estoque=30),
        Material(id="dst_freijo_gua_18", codigo="GUA-FRJ-18", nome="MDF Freijó Natural Guararapes 18mm", tipo=TipoMaterial.CHAPA, fabricante="Guararapes", espessura_mm=18.0, acabamento="Poro", tem_veio=True, estoque=18),
        Material(id="dst_carvalho_ara_18", codigo="ARA-CAR-18", nome="MDF Carvalho Mel Arauco 18mm", tipo=TipoMaterial.CHAPA, fabricante="Arauco", espessura_mm=18.0, acabamento="Poro", tem_veio=True, estoque=22),
        Material(id="dst_grafite_dur_15", codigo="DUR-GRF-15", nome="MDF Grafite Matt Duratex 15mm", tipo=TipoMaterial.CHAPA, fabricante="Duratex", espessura_mm=15.0, acabamento="Matt", estoque=15),
        Material(id="dst_ft_branco_22", codigo="FIT-BR-22045", nome="Fita de Borda Branco TX 22x0.45mm", tipo=TipoMaterial.FITA, espessura_mm=0.45, largura_mm=22.0, acabamento="TX", estoque=100),
        Material(id="dst_ft_freijo_22", codigo="FIT-FRJ-221-G", nome="Fita de Borda Freijó Natural Guararapes 22x1mm", tipo=TipoMaterial.FITA, espessura_mm=1.0, largura_mm=22.0, fabricante="Guararapes", estoque=80),
        Material(id="dst_dobr", codigo="DOB-AM-110", nome="Dobradiça Reta 110 com Amortecedor", tipo=TipoMaterial.COMPONENTE, fabricante="FGVTN", estoque=50),
    ]
