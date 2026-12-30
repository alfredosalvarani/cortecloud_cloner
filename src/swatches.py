"""Utilitários visuais de swatch (amostra de cor/textura) estilo CorteCloud para materiais."""
from __future__ import annotations

import hashlib
import re
import unicodedata
import urllib.request
from io import BytesIO
from pathlib import Path
from typing import Optional

from .models import Material

try:
    from PIL import Image, ImageDraw  # type: ignore

    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False

# Paleta de referência para padrões/cores comuns de MDF e fitas de borda no Brasil
_REGRAS_COR_HEX = [
    (r"\bverde\s*mar\b", "#8FA395"),
    (r"\bverde\s*jade\b", "#5E8475"),
    (r"\bverde\s*salvia\b|\bsalvia\b", "#8A9A86"),
    (r"\bverde\s*oliva\b|\boliva\b", "#6B7449"),
    (r"\bverde\s*musgo\b|\bmusgo\b", "#506247"),
    (r"\bverde\s*menta\b|\bmenta\b", "#9BC1AE"),
    (r"\bverde\b", "#6E8F72"),
    (r"\bazul\s*marinho\b", "#22344D"),
    (r"\bazul\s*petroleo\b|\bpetroleo\b", "#2B5668"),
    (r"\bazul\s*denim\b|\bdenim\b", "#4A6684"),
    (r"\bazul\b", "#4C74A8"),
    (r"\bbranco\s*diamante\b|\bdiamante\b", "#F8F9FA"),
    (r"\bbranco\s*gelo\b|\bgelo\b", "#ECEFF2"),
    (r"\boff\s*white\b|\boffwhite\b", "#EFECE4"),
    (r"\bbranco\b|\bneve\b|\bpolar\b|\bsupremo\b|\balaska\b|\bgiz\b|\bcotton\b", "#F4F4F2"),
    (r"\bpreto\b|\bonix\b|\bblack\b|\bnoite\b|\bobsidian\b|\bcarvao\b", "#25272A"),
    (r"\bgrafite\b|\bchumbo\b|\bantracite\b", "#4A4E54"),
    (r"\bconcreto\b|\bcimento\b|\btitanio\b|\burbano\b", "#7E8287"),
    (r"\bcinza\b|\bplatina\b|\bcristal\b|\bargila\b", "#A3A7AD"),
    (r"\bcanela\s*chess\b|\bcanela\b", "#9E6E47"),
    (r"\bmadeiral\b", "#8D5F3C"),
    (r"\bfresno\b|\bpinus\b|\bfaia\b|\bbordo\b|\btauari\b", "#D6BC96"),
    (r"\bfreijo\b", "#BA8C59"),
    (r"\bcarvalho\b|\blaminado\b|\bmel\b|\bcurupixa\b", "#C59E6E"),
    (r"\bnogueira\b|\bimbuia\b|\btabaco\b|\bwengue\b|\bcastanho\b|\bhavana\b|\bsucupira\b|\bjacaranda\b", "#6E482F"),
    (r"\bamendoa\b|\bamendoeira\b|\bcedro\b|\bmogno\b", "#8F5A38"),
    (r"\bmadeira\b|\bamadeirado\b", "#B08253"),
    (r"\bfendi\b|\bfend\b|\bgianduia\b|\bcamurca\b", "#B7A898"),
    (r"\bareia\b|\barena\b|\bchampagne\b|\bnude\b|\bpalha\b|\bcreme\b|\bbaunilha\b|\bbege\b", "#D8CBB8"),
    (r"\brosa\b|\bterracota\b|\bcoral\b", "#B97D6E"),
    (r"\bamarelo\b|\bmostarda\b", "#D4B24C"),
    (r"\bvermelho\b|\bbordo\b|\bvinho\b", "#8C3A3A"),
    (r"\bcru\b|\bnatural\b", "#CDB38B"),
]

DEFAULT_SWATCH_CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "swatch_cache"


def _norm(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def _hex_valido(valor: str) -> Optional[str]:
    v = (valor or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        return v.upper()
    if re.fullmatch(r"[0-9a-fA-F]{6}", v):
        return f"#{v.upper()}"
    return None


def eh_cor_clara(cor_hex: str) -> bool:
    h = _hex_valido(cor_hex) or "#CCCCCC"
    r = int(h[1:3], 16)
    g = int(h[3:5], 16)
    b = int(h[5:7], 16)
    luminancia = 0.299 * r + 0.587 * g + 0.114 * b
    return luminancia >= 175


def resolver_cor_hex(material: Material) -> str:
    """Retorna uma cor hexadecimal aproximada para exibir o swatch do material."""
    meta = material.metadata or {}
    for chave in ("cor_hex", "color_hex", "hex", "cor", "color"):
        val = meta.get(chave)
        if isinstance(val, str):
            val_hex = _hex_valido(val)
            if val_hex:
                return val_hex

    texto = _norm(f"{material.nome} {meta.get('textura', '')} {material.acabamento}")
    for padrao, cor in _REGRAS_COR_HEX:
        if re.search(padrao, texto):
            return cor

    # Fallback determinístico e suave caso seja uma cor/padrão desconhecido
    return "#9AA2AB" if material.tipo.value == "fita" else "#B8BEC6"


def obter_url_imagem_material(material: Material) -> Optional[str]:
    meta = material.metadata or {}
    for chave in ("imagem_url", "image_url", "thumbnail", "thumb", "textura", "texture"):
        val = meta.get(chave)
        if isinstance(val, str) and val.strip().startswith(("http://", "https://")):
            return val.strip()
    return None


def carregar_imagem_swatch_pil(
    material: Material,
    tamanho: int = 44,
    cache_dir: Optional[Path] = None,
    timeout: float = 4.0,
):
    """Baixa (com cache local) e recorta em quadrado arredondado a imagem da textura, se houver URL."""
    if not _HAS_PIL:
        return None
    url = obter_url_imagem_material(material)
    if not url:
        return None

    pasta = cache_dir or DEFAULT_SWATCH_CACHE_DIR
    pasta.mkdir(parents=True, exist_ok=True)
    chave = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    arquivo_cache = pasta / f"{chave}.img"

    raw: Optional[bytes] = None
    if arquivo_cache.exists() and arquivo_cache.stat().st_size > 0:
        try:
            raw = arquivo_cache.read_bytes()
        except Exception:
            raw = None

    if raw is None:
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 CorteCloudCloner/2.6"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            if raw:
                arquivo_cache.write_bytes(raw)
        except Exception:
            return None

    try:
        img = Image.open(BytesIO(raw)).convert("RGBA")
        img = img.resize((tamanho, tamanho))
        mask = Image.new("L", (tamanho, tamanho), 0)
        draw = ImageDraw.Draw(mask)
        draw.rounded_rectangle((0, 0, tamanho - 1, tamanho - 1), radius=8, fill=255)
        img.putalpha(mask)
        return img
    except Exception:
        return None
