"""Motor inteligente de correspondência e sugestão de materiais para marcenaria.

Combina:
1. Extração automática de atributos do nome (fabricante, espessura em mm, acabamento, substrato).
2. Famílias semânticas de cores e padrões amadeirados (ex.: Freijó, Carvalho, Branco, Grafite).
3. Similaridade textual fuzzy (rapidfuzz quando instalado, fallback para difflib).
4. Score ponderado (0 a 100%) com justificativas legíveis para o usuário.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Dict, List, Optional, Set, Tuple

try:
    from rapidfuzz import fuzz  # type: ignore

    _HAS_RAPIDFUZZ = True
except ImportError:
    _HAS_RAPIDFUZZ = False

from .models import Material, SugestaoMaterial, TipoMaterial

FABRICANTES = [
    "duratex",
    "arauco",
    "guararapes",
    "eucatex",
    "berneck",
    "sudati",
    "greenplac",
    "masisa",
    "flora",
    "placas do brasil",
    "leo",
    "rehaux",
    "rehau",
    "proadec",
    "tegnor",
    "hafele",
    "hettich",
    "blum",
    "fgvtn",
    "jomer",
]

ACABAMENTOS = [
    "tx",
    "bp",
    "matt",
    "fosco",
    "gloss",
    "alto brilho",
    "brilho",
    "lacca",
    "laca",
    "cristallo",
    "seda",
    "ultra",
    "cru",
    "naval",
    "rh",
    "2f",
    "1f",
    "dupla face",
    "uma face",
    "texturizado",
    "liso",
    "poro",
    "natural",
]

FAMILIAS_COR: Dict[str, Set[str]] = {
    "branco": {"branco", "neve", "gelo", "polar", "diamond", "giz", "off white", "offwhite", "supremo", "alaska", "cotton"},
    "preto": {"preto", "onix", "black", "ebano", "obsidian", "noite", "carvao"},
    "cinza": {"cinza", "grafite", "chumbo", "concreto", "cimento", "titanio", "antracite", "urbano", "argila", "sagrado", "cristal", "platina"},
    "bege_areia": {"bege", "areia", "fendi", "fend", "camurca", "gianduia", "champagne", "arena", "nude", "palha", "creme", "baunilha"},
    "amadeirado_claro": {"freijo", "carvalho", "laminado", "tauari", "pinus", "faia", "bordo", "curupixa", "mel", "puro", "natural"},
    "amadeirado_escuro": {"nogueira", "imbuia", "wengue", "tabaco", "louro", "sucupira", "jacaranda", "ebano", "castanho", "amendoa", "havana"},
    "verde": {"verde", "salvia", "oliva", "musgo", "floresta", "esmeralda", "menta", "jade"},
    "azul": {"azul", "marinho", "petroleo", "denim", "safira", "anil", "cobalto"},
}

SUBSTRATOS = ["mdf", "mdp", "compensado", "osb", "eucadur", "hdf"]


def _normalizar_texto(texto: str) -> str:
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto.lower())
    sem_acento = "".join(c for c in nfkd if not unicodedata.combining(c))
    sem_pontuacao = re.sub(r"[^a-z0-9.,]+", " ", sem_acento)
    return re.sub(r"\s+", " ", sem_pontuacao).strip()


def _extrair_espessura_mm(texto: str) -> Optional[float]:
    norm = _normalizar_texto(texto)
    # Ex: "18mm", "15 mm", "0,45mm", "2.5 mm"
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*mm\b", norm)
    if m:
        return float(m.group(1).replace(",", "."))
    # Ex: fita "22x0.45" ou "22 x 1,0"
    m_fita = re.search(r"\b\d{2,3}\s*x\s*(\d+(?:[.,]\d+)?)\b", norm)
    if m_fita:
        return float(m_fita.group(1).replace(",", "."))
    return None


def _extrair_largura_fita_mm(texto: str) -> Optional[float]:
    norm = _normalizar_texto(texto)
    m = re.search(r"\b(\d{2,3})\s*x\s*\d+(?:[.,]\d+)?\b", norm)
    if m:
        return float(m.group(1))
    return None


def _extrair_termo_lista(norm: str, termos: List[str]) -> Optional[str]:
    for termo in termos:
        if re.search(rf"\b{re.escape(termo)}\b", norm):
            return termo
    return None


def _extrair_familias_cor(norm: str) -> Set[str]:
    encontradas = set()
    for familia, palavras in FAMILIAS_COR.items():
        for palavra in palavras:
            if re.search(rf"\b{re.escape(palavra)}\b", norm):
                encontradas.add(familia)
                break
    return encontradas


def _similaridade_fuzzy(a: str, b: str) -> float:
    """Retorna similaridade entre 0 e 100."""
    if not a or not b:
        return 0.0
    if _HAS_RAPIDFUZZ:
        return float(fuzz.token_set_ratio(a, b) * 0.65 + fuzz.ratio(a, b) * 0.35)
    ratio_direto = difflib.SequenceMatcher(None, a, b).ratio()
    tokens_a = set(a.split())
    tokens_b = set(b.split())
    if tokens_a and tokens_b:
        inter = len(tokens_a & tokens_b)
        jaccard = inter / len(tokens_a | tokens_b)
        return float((ratio_direto * 0.55 + jaccard * 0.45) * 100.0)
    return float(ratio_direto * 100.0)


def enriquecer_atributos(mat: Material) -> Dict[str, object]:
    norm_nome = _normalizar_texto(mat.nome)
    norm_fab = _normalizar_texto(mat.fabricante)
    norm_acab = _normalizar_texto(mat.acabamento)
    combinado = f"{norm_nome} {norm_fab} {norm_acab}".strip()

    esp = mat.espessura_mm if mat.espessura_mm is not None else _extrair_espessura_mm(combinado)
    fab = norm_fab or _extrair_termo_lista(combinado, FABRICANTES) or ""
    acab = norm_acab or _extrair_termo_lista(combinado, ACABAMENTOS) or ""
    sub = _extrair_termo_lista(combinado, SUBSTRATOS) or ""
    largura_fita = mat.largura_mm if mat.tipo == TipoMaterial.FITA else _extrair_largura_fita_mm(combinado)
    familias = _extrair_familias_cor(combinado)

    # Nome limpo sem fabricante/espessura para comparar cor/padrão puro
    tokens_ignorar = set(FABRICANTES + SUBSTRATOS + ["mm", "de", "com", "para"])
    tokens_cor = [
        t for t in norm_nome.split()
        if t not in tokens_ignorar and not re.fullmatch(r"\d+(?:[.,]\d+)?(?:mm)?", t)
    ]

    return {
        "norm_nome": norm_nome,
        "nome_core": " ".join(tokens_cor),
        "espessura_mm": esp,
        "largura_fita_mm": largura_fita,
        "fabricante": fab,
        "acabamento": acab,
        "substrato": sub,
        "familias": familias,
    }


def is_match_exato(origem: Material, candidato: Material) -> bool:
    if not candidato.ativo:
        return False
    if origem.tipo != candidato.tipo:
        return False

    # 1. Mesmo código de fabricante/ERP (quando ambos têm código significativo)
    if origem.codigo and candidato.codigo:
        cod_a = _normalizar_texto(origem.codigo)
        cod_b = _normalizar_texto(candidato.codigo)
        if cod_a and cod_a == cod_b:
            return True

    attr_a = enriquecer_atributos(origem)
    attr_b = enriquecer_atributos(candidato)

    # 2. Mesmo nome normalizado e mesma espessura
    if attr_a["norm_nome"] == attr_b["norm_nome"]:
        esp_a = attr_a["espessura_mm"]
        esp_b = attr_b["espessura_mm"]
        if esp_a is None or esp_b is None or abs(float(esp_a) - float(esp_b)) < 0.05:
            return True

    return False


def calcular_sugestao(origem: Material, candidato: Material) -> SugestaoMaterial:
    motivos: List[str] = []

    if is_match_exato(origem, candidato):
        return SugestaoMaterial(
            material=candidato,
            score=100.0,
            exato=True,
            motivos=["Correspondência exata disponível na central de destino"],
        )

    attr_a = enriquecer_atributos(origem)
    attr_b = enriquecer_atributos(candidato)

    # Penalidade forte se tipo for diferente (ex: chapa vs fita)
    if origem.tipo != candidato.tipo:
        return SugestaoMaterial(
            material=candidato,
            score=0.0,
            exato=False,
            motivos=[f"Tipo incompatível ({candidato.tipo.value} ≠ {origem.tipo.value})"],
        )

    score = 0.0

    # 1. Similaridade do nome / padrão (até 40 pontos)
    sim_core = _similaridade_fuzzy(str(attr_a["nome_core"]), str(attr_b["nome_core"]))
    score += sim_core * 0.40
    if sim_core >= 75:
        motivos.append(f"Nome/padrão muito próximo ({sim_core:.0f}%)")
    elif sim_core >= 50:
        motivos.append(f"Nome/padrão parecido ({sim_core:.0f}%)")

    # 2. Espessura (até 25 pontos)
    esp_a = attr_a["espessura_mm"]
    esp_b = attr_b["espessura_mm"]
    if esp_a is not None and esp_b is not None:
        diff = abs(float(esp_a) - float(esp_b))
        if diff < 0.05:
            score += 25.0
            motivos.append(f"Mesma espessura ({esp_b:g}mm)")
        elif diff <= 0.6 and origem.tipo == TipoMaterial.FITA:
            score += 14.0
            motivos.append(f"Espessura de fita próxima ({esp_b:g}mm vs {esp_a:g}mm)")
        elif diff <= 3.0 and origem.tipo == TipoMaterial.CHAPA:
            score += 8.0
            motivos.append(f"Espessura diferente ({esp_b:g}mm vs {esp_a:g}mm)")
        else:
            score -= 10.0
            motivos.append(f"Espessura distante ({esp_b:g}mm vs {esp_a:g}mm)")
    elif esp_a is None and esp_b is None:
        score += 10.0

    # 3. Família semântica de cor/madeira (até 15 pontos)
    fam_a: Set[str] = attr_a["familias"]  # type: ignore
    fam_b: Set[str] = attr_b["familias"]  # type: ignore
    if fam_a and fam_b:
        comum = fam_a & fam_b
        if comum:
            score += 15.0
            nomes_fam = ", ".join(sorted(f.replace("_", " ") for f in comum))
            motivos.append(f"Mesma família visual ({nomes_fam})")

    # 4. Fabricante (até 8 pontos)
    if attr_a["fabricante"] and attr_b["fabricante"]:
        if attr_a["fabricante"] == attr_b["fabricante"]:
            score += 8.0
            motivos.append(f"Mesmo fabricante ({str(attr_b['fabricante']).title()})")

    # 5. Substrato (MDF vs MDP) (até 7 pontos)
    if attr_a["substrato"] and attr_b["substrato"]:
        if attr_a["substrato"] == attr_b["substrato"]:
            score += 7.0
            motivos.append(f"Mesmo substrato ({str(attr_b['substrato']).upper()})")
        else:
            score -= 5.0
            motivos.append(f"Substrato diferente ({str(attr_b['substrato']).upper()})")

    # 6. Acabamento (TX, Matt, Gloss, etc.) (até 5 pontos)
    if attr_a["acabamento"] and attr_b["acabamento"]:
        if attr_a["acabamento"] == attr_b["acabamento"]:
            score += 5.0
            motivos.append(f"Mesmo acabamento ({str(attr_b['acabamento']).upper()})")

    # 7. Bônus/ajuste para fita de mesma largura (ex: 22mm)
    if origem.tipo == TipoMaterial.FITA:
        l_a = attr_a["largura_fita_mm"]
        l_b = attr_b["largura_fita_mm"]
        if l_a and l_b and abs(float(l_a) - float(l_b)) < 0.5:
            score += 5.0
            motivos.append(f"Mesma largura de fita ({l_b:g}mm)")

    # Penalidade leve se estiver sem estoque
    if candidato.estoque is not None and candidato.estoque <= 0:
        score -= 8.0
        motivos.append("Atenção: sem estoque informado")

    score_final = max(0.0, min(99.5, round(score, 1)))
    if not motivos:
        motivos.append("Sugestão baseada em proximidade geral")

    return SugestaoMaterial(
        material=candidato,
        score=score_final,
        exato=False,
        motivos=motivos,
    )


def encontrar_melhores_substitutos(
    origem: Material,
    catalogo_destino: List[Material],
    limite: int = 5,
    incluir_inativos: bool = False,
) -> Tuple[Optional[Material], List[SugestaoMaterial]]:
    """
    Retorna (match_exato_ou_None, lista_ordenada_de_sugestoes).
    """
    candidatos = [
        m for m in catalogo_destino
        if (incluir_inativos or m.ativo) and m.tipo == origem.tipo
    ]

    for cand in candidatos:
        if is_match_exato(origem, cand):
            return cand, [
                SugestaoMaterial(
                    material=cand,
                    score=100.0,
                    exato=True,
                    motivos=["Correspondência exata disponível na central de destino"],
                )
            ]

    sugestoes = [calcular_sugestao(origem, cand) for cand in candidatos]
    sugestoes.sort(key=lambda s: s.score, reverse=True)
    return None, sugestoes[:limite]


def buscar_no_catalogo(
    termo: str,
    catalogo: List[Material],
    tipo: Optional[TipoMaterial] = None,
    limite: int = 20,
) -> List[Material]:
    """Busca rápida por texto livre no catálogo da central destino."""
    norm_termo = _normalizar_texto(termo)
    base = [m for m in catalogo if m.ativo and (tipo is None or m.tipo == tipo)]
    if not norm_termo:
        return base[:limite]

    pontuados = []
    for m in base:
        alvo = _normalizar_texto(f"{m.codigo} {m.nome} {m.fabricante} {m.acabamento}")
        if norm_termo in alvo:
            score = 100.0
        else:
            score = _similaridade_fuzzy(norm_termo, alvo)
        pontuados.append((score, m))

    pontuados.sort(key=lambda x: x[0], reverse=True)
    return [m for _, m in pontuados[:limite]]
