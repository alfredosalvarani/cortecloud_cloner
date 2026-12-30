"""Parser, extrator e remapeador de projetos HelloMob (.json / .json.zip).

Lê diretamente o snapshot completo retornado pelo campo `hellomob_project` de
`GET /api-servicos-carpenter/services/{id}`, extraindo:
- todos os módulos (incluindo ocultos / peças avulsas) com parâmetros e submódulos;
- todas as peças (`lista[]`) multiplicadas pela `quantidade` do módulo;
- usinagens (`machining_compiled`: furos verticais/horizontais, rasgos, rebaixos);
- apenas chapas e fitas efetivamente usadas (ignorando slots com `ocultar: true`).
"""
from __future__ import annotations

import copy
import io
import json
import zipfile
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import (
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

_CAMPOS_FITA_PECA: Tuple[Tuple[str, str], ...] = (
    ("c1_edge_id", "c1_material_id"),
    ("c2_edge_id", "c2_material_id"),
    ("l1_edge_id", "l1_material_id"),
    ("l2_edge_id", "l2_material_id"),
)


def descompactar_hellomob_zip(conteudo_bytes: bytes) -> Dict[str, Any]:
    """Descompacta em memória um arquivo `.json.zip` (ou JSON puro) do HelloMob."""
    if not conteudo_bytes:
        raise ValueError("Conteúdo vazio ao ler arquivo HelloMob.")

    bruto = conteudo_bytes.lstrip()
    if bruto.startswith(b"{"):
        data = json.loads(conteudo_bytes.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON HelloMob inesperado: raiz não é um objeto.")
        return data

    with zipfile.ZipFile(io.BytesIO(conteudo_bytes)) as zf:
        candidatos = [n for n in zf.namelist() if n.lower().endswith(".json") and not n.startswith("__MACOSX/")]
        if not candidatos:
            raise ValueError("Nenhum arquivo .json encontrado dentro do .zip HelloMob.")
        with zf.open(candidatos[0]) as fp:
            data = json.loads(fp.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JSON HelloMob inesperado dentro do .zip: raiz não é um objeto.")
    return data


def eh_payload_modulo_hellomob(obj: Any) -> bool:
    """Identifica se um dicionário corresponde a um módulo do snapshot HelloMob."""
    if not isinstance(obj, dict):
        return False
    prefs = obj.get("preferences")
    if isinstance(prefs, dict) and (isinstance(prefs.get("c"), dict) or isinstance(prefs.get("f"), dict)):
        return True
    if isinstance(obj.get("lista"), list) and ("module_uuid" in str(obj["lista"][:1]) or "board_id" in str(obj["lista"][:1])):
        return True
    return False


def _id_valido(val: Any) -> Optional[str]:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip()
    return s if s else None


def _converter_id_preservando_tipo(novo_id: str, valor_original: Any) -> Any:
    if isinstance(valor_original, int) and not isinstance(valor_original, bool):
        try:
            return int(novo_id)
        except ValueError:
            return novo_id
    return novo_id


def _slots_ocultos(modulo: Dict[str, Any]) -> Tuple[Set[str], Set[str]]:
    """Retorna os nomes dos slots marcados com `ocultar: true` em `preferences.c` e `preferences.f`."""
    prefs = modulo.get("preferences") or {}
    chapas_ocultas: Set[str] = set()
    fitas_ocultas: Set[str] = set()

    for slot, info in (prefs.get("c") or {}).items():
        if isinstance(info, dict) and info.get("ocultar") is True:
            chapas_ocultas.add(str(slot).strip().lower())
    for slot, info in (prefs.get("f") or {}).items():
        if isinstance(info, dict) and info.get("ocultar") is True:
            fitas_ocultas.add(str(slot).strip().lower())
    return chapas_ocultas, fitas_ocultas


def extrair_ids_materiais_hellomob(modulo: Dict[str, Any]) -> Set[str]:
    """
    Coleta IDs de chapas e fitas efetivamente utilizados em um módulo HelloMob,
    ignorando slots marcados com `ocultar: true` em `preferences.c`/`preferences.f`.
    """
    chapas_ids: Set[str] = set()
    fitas_ids: Set[str] = set()
    chapas_ocultas, fitas_ocultas = _slots_ocultos(modulo)

    prefs = modulo.get("preferences") or {}
    for slot, info in (prefs.get("c") or {}).items():
        if not isinstance(info, dict) or info.get("ocultar") is True:
            continue
        mid = _id_valido(info.get("id"))
        if mid:
            chapas_ids.add(mid)

    for slot, info in (prefs.get("f") or {}).items():
        if not isinstance(info, dict) or info.get("ocultar") is True:
            continue
        mid = _id_valido(info.get("id"))
        if mid:
            fitas_ids.add(mid)

    # Peças efetivamente geradas em `lista[]` são sempre fonte de verdade
    for peca in modulo.get("lista") or []:
        if not isinstance(peca, dict):
            continue
        bid = _id_valido(peca.get("board_id"))
        if bid:
            chapas_ids.add(bid)
        for edge_key, _ in _CAMPOS_FITA_PECA:
            eid = _id_valido(peca.get(edge_key))
            if eid:
                fitas_ids.add(eid)
        th_id = _id_valido(peca.get("thicken_edge_id"))
        if th_id:
            fitas_ids.add(th_id)

    # Se não houver preferences.c/f nem lista, fallback para hash.attributes não ocultos
    attrs = (modulo.get("hash") or {}).get("attributes") or {}
    if not chapas_ids and not fitas_ids and isinstance(attrs, dict):
        for k, v in attrs.items():
            kl = str(k).lower()
            mid = _id_valido(v)
            if not mid:
                continue
            if kl.startswith("chapa_"):
                slot = kl[len("chapa_"):]
                if slot not in chapas_ocultas:
                    chapas_ids.add(mid)
            elif kl.startswith("fita_"):
                slot = kl[len("fita_"):]
                if slot not in fitas_ocultas:
                    fitas_ids.add(mid)

    return chapas_ids | fitas_ids


def _extrair_usinagens(machining_compiled: Any) -> List[Usinagem]:
    if not isinstance(machining_compiled, dict):
        return []
    usinagens: List[Usinagem] = []

    v_drills = machining_compiled.get("verticalDrills") or []
    if v_drills:
        usinagens.append(
            Usinagem(
                tipo="furo_vertical",
                descricao=f"{len(v_drills)} furo(s) vertical(is)",
                parametros={"drills": v_drills, "startSide": machining_compiled.get("startSide")},
            )
        )
    h_drills = machining_compiled.get("horizontalDrills") or []
    if h_drills:
        usinagens.append(
            Usinagem(
                tipo="furo_horizontal",
                descricao=f"{len(h_drills)} furo(s) horizontal(is)",
                parametros={"drills": h_drills},
            )
        )
    if machining_compiled.get("furrowMachining"):
        usinagens.append(
            Usinagem(
                tipo="rasgo",
                descricao="Rasgo (furrowMachining)",
                parametros=dict(machining_compiled["furrowMachining"]),
            )
        )
    if machining_compiled.get("furrowMachiningPair"):
        usinagens.append(
            Usinagem(
                tipo="rasgo_par",
                descricao="Rasgo duplo (furrowMachiningPair)",
                parametros=dict(machining_compiled["furrowMachiningPair"]),
            )
        )
    millings = machining_compiled.get("millingCubes") or []
    if millings:
        usinagens.append(
            Usinagem(
                tipo="rebaixo",
                descricao=f"{len(millings)} rebaixo(s)/recorte(s)",
                parametros={"millingCubes": millings},
            )
        )
    return usinagens


def _coletar_metadados_materiais_hellomob(
    modules: List[Dict[str, Any]],
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Extrai espessura/textura/uso para chapas e fitas ativas dos módulos."""
    chapas_info: Dict[str, Dict[str, Any]] = {}
    fitas_info: Dict[str, Dict[str, Any]] = {}

    for mod in modules:
        prefs = mod.get("preferences") or {}
        for slot, info in (prefs.get("c") or {}).items():
            if not isinstance(info, dict) or info.get("ocultar") is True:
                continue
            mid = _id_valido(info.get("id"))
            if not mid:
                continue
            entry = chapas_info.setdefault(mid, {"espessura_mm": None, "textura": "", "slots": set()})
            if entry["espessura_mm"] is None and info.get("espessura") is not None:
                entry["espessura_mm"] = float(info["espessura"])
            if not entry["textura"] and info.get("textura"):
                entry["textura"] = str(info["textura"])
            entry["slots"].add(str(slot))

        for slot, info in (prefs.get("f") or {}).items():
            if not isinstance(info, dict) or info.get("ocultar") is True:
                continue
            mid = _id_valido(info.get("id"))
            if not mid:
                continue
            entry = fitas_info.setdefault(mid, {"espessura_mm": None, "textura": "", "slots": set()})
            if entry["espessura_mm"] is None and info.get("espessura") is not None:
                entry["espessura_mm"] = float(info["espessura"])
            if not entry["textura"] and info.get("textura"):
                entry["textura"] = str(info["textura"])
            entry["slots"].add(str(slot))

        for peca in mod.get("lista") or []:
            if not isinstance(peca, dict):
                continue
            bid = _id_valido(peca.get("board_id"))
            if bid:
                chapas_info.setdefault(bid, {"espessura_mm": None, "textura": "", "slots": set()})
            for edge_key, _ in _CAMPOS_FITA_PECA:
                eid = _id_valido(peca.get(edge_key))
                if eid:
                    fitas_info.setdefault(eid, {"espessura_mm": None, "textura": "", "slots": set()})
            th_id = _id_valido(peca.get("thicken_edge_id"))
            if th_id:
                fitas_info.setdefault(th_id, {"espessura_mm": None, "textura": "", "slots": set()})

    return chapas_info, fitas_info


def _construir_materiais_ativos(
    chapas_info: Dict[str, Dict[str, Any]],
    fitas_info: Dict[str, Dict[str, Any]],
    catalogo_origem: Optional[List[Material]] = None,
) -> Dict[str, Material]:
    cat_chapas: Dict[str, Material] = {}
    cat_fitas: Dict[str, Material] = {}
    for mat in catalogo_origem or []:
        if mat.tipo == TipoMaterial.FITA:
            cat_fitas[str(mat.id)] = mat
        elif mat.tipo == TipoMaterial.CHAPA:
            cat_chapas[str(mat.id)] = mat

    materiais: Dict[str, Material] = {}
    for cid, info in chapas_info.items():
        if cid in cat_chapas:
            mat = copy.deepcopy(cat_chapas[cid])
            if mat.espessura_mm is None and info["espessura_mm"] is not None:
                mat.espessura_mm = info["espessura_mm"]
            materiais[cid] = mat
        else:
            esp = info["espessura_mm"]
            esp_txt = f" ({esp:g} mm)" if esp is not None else ""
            materiais[cid] = Material(
                id=cid,
                codigo="",
                nome=f"Chapa #{cid}{esp_txt}",
                tipo=TipoMaterial.CHAPA,
                espessura_mm=esp,
                metadata={
                    "origem_hellomob": True,
                    "textura": info["textura"],
                    "slots": sorted(info["slots"]),
                },
            )

    for fid, info in fitas_info.items():
        if fid in cat_fitas:
            mat = copy.deepcopy(cat_fitas[fid])
            if mat.espessura_mm is None and info["espessura_mm"] is not None:
                mat.espessura_mm = info["espessura_mm"]
            materiais[fid] = mat
        else:
            esp = info["espessura_mm"]
            esp_txt = f" ({esp:g} mm)" if esp is not None else ""
            materiais[fid] = Material(
                id=fid,
                codigo="",
                nome=f"Fita #{fid}{esp_txt}",
                tipo=TipoMaterial.FITA,
                espessura_mm=esp,
                metadata={
                    "origem_hellomob": True,
                    "textura": info["textura"],
                    "slots": sorted(info["slots"]),
                },
            )
    return materiais


def parsear_projeto_hellomob(
    data: Dict[str, Any],
    projeto_id: str,
    central_origem: Central,
    titulo: str = "",
    cliente_nome: str = "",
    observacoes: str = "",
    catalogo_origem: Optional[List[Material]] = None,
) -> Projeto:
    """Converte um JSON completo do HelloMob em um objeto `Projeto` completo."""
    modules_raw = [m for m in (data.get("modules") or []) if isinstance(m, dict)]

    modulos: List[Modulo] = []
    pecas: List[Peca] = []
    seq_peca = 0

    for mod_idx, mod_raw in enumerate(modules_raw, start=1):
        mod_uuid = str(mod_raw.get("uuid") or mod_raw.get("id") or f"MOD-{mod_idx}")
        mod_nome = str(mod_raw.get("name") or mod_raw.get("id") or f"Módulo {mod_idx}")
        hash_attrs = (mod_raw.get("hash") or {}).get("attributes") or {}
        categoria = str(hash_attrs.get("categoria") or mod_raw.get("id") or "")
        mod_qty = max(1, int(mod_raw.get("quantidade") or 1))

        prefs_d = dict((mod_raw.get("preferences") or {}).get("d") or {})
        modulos.append(
            Modulo(
                id=mod_uuid,
                nome=mod_nome,
                categoria=categoria,
                largura_mm=float(mod_raw["largura"]) if mod_raw.get("largura") is not None else None,
                altura_mm=float(mod_raw["altura"]) if mod_raw.get("altura") is not None else None,
                profundidade_mm=float(mod_raw["profundidade"]) if mod_raw.get("profundidade") is not None else None,
                parametros=prefs_d,
                payload_bruto=copy.deepcopy(mod_raw),
                endpoint_criacao=None,
            )
        )

        for p_raw in mod_raw.get("lista") or []:
            if not isinstance(p_raw, dict):
                continue
            seq_peca += 1
            p_qty = max(1, int(p_raw.get("quantity") or 1))
            qtd_total = p_qty * mod_qty

            fitas = FitaBordaAplicada(
                c1_material_id=_id_valido(p_raw.get("c1_edge_id")),
                c2_material_id=_id_valido(p_raw.get("c2_edge_id")),
                l1_material_id=_id_valido(p_raw.get("l1_edge_id")),
                l2_material_id=_id_valido(p_raw.get("l2_edge_id")),
            )
            usinagens = _extrair_usinagens(p_raw.get("machining_compiled"))
            pecas.append(
                Peca(
                    id=f"P{seq_peca}",
                    quantidade=qtd_total,
                    comprimento_mm=float(p_raw.get("c") or 0),
                    largura_mm=float(p_raw.get("l") or 0),
                    material_id=_id_valido(p_raw.get("board_id")) or "",
                    funcao=str(p_raw.get("function") or ""),
                    observacao=str(p_raw.get("complement") or mod_nome),
                    ignorar_veio=bool(p_raw.get("rotate", False)),
                    fitas=fitas,
                    usinagens=usinagens,
                    modulo_id=mod_uuid,
                    metadata={
                        "module_function": p_raw.get("module_function"),
                        "module_uuid": p_raw.get("module_uuid") or mod_uuid,
                        "module_quantidade": mod_qty,
                        "piece_quantity_unit": p_qty,
                        "components_products": list(p_raw.get("components_products") or []),
                        "thicken_edge_id": _id_valido(p_raw.get("thicken_edge_id")),
                        "thicken_consumption": p_raw.get("thicken_consumption", 0),
                        "advanced_productions": list(p_raw.get("advanced_productions") or []),
                    },
                )
            )

    chapas_info, fitas_info = _coletar_metadados_materiais_hellomob(modules_raw)
    materiais = _construir_materiais_ativos(chapas_info, fitas_info, catalogo_origem=catalogo_origem)

    cliente_final = str(cliente_nome or data.get("client") or "").strip()
    titulo_final = str(titulo or cliente_final or f"Projeto {projeto_id}").strip()

    parametros_gerais = {
        "fonte": "hellomob_project_json",
        "snapshot": data.get("snapshot"),
        "unit": data.get("unit", "mm"),
        "furniture": list(data.get("furniture") or []),
        "dimension": dict(data.get("dimension") or {}),
        "decorations": list(data.get("decorations") or []),
        "company_id_origem": data.get("companyId"),
        "company_name_origem": data.get("companyName"),
    }

    return Projeto(
        id=str(projeto_id),
        titulo=titulo_final,
        central_origem=central_origem,
        cliente_nome=cliente_final,
        observacoes=observacoes,
        modalidade=TipoProjeto.MODULOS.value,
        materiais=materiais,
        modulos=modulos,
        pecas=pecas,
        parametros_gerais=parametros_gerais,
    )


def _lookup_mapa_por_tipo(
    old_id: str,
    tipo: TipoMaterial,
    mapa_ids: Dict[str, Optional[Material]],
    mapa_por_tipo: Optional[Dict[Tuple[TipoMaterial, str], Optional[Material]]] = None,
) -> Optional[Material]:
    if mapa_por_tipo is not None and (tipo, old_id) in mapa_por_tipo:
        return mapa_por_tipo[(tipo, old_id)]
    cand = mapa_ids.get(old_id)
    if cand is not None and cand.tipo != tipo and mapa_por_tipo is not None:
        return None
    return cand


def _espessura_segura(valor: Any) -> Optional[float]:
    if valor is None or isinstance(valor, bool):
        return None
    try:
        return float(str(valor).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _textura_simples(mat: Material) -> Optional[str]:
    """
    Extrai o nome de arquivo de textura esperado pelo HelloMob (ex.: 'branco.jpg' ou
    'RklUQS...==.jpg') a partir de `metadata['textura']` ou do basename de `metadata['imagem_url']`.
    Retorna None quando não houver textura válida da nova central.
    """
    from urllib.parse import urlparse

    meta = mat.metadata or {}
    for key in ("textura", "imagem_url"):
        raw = meta.get(key)
        if not isinstance(raw, str):
            continue
        val = raw.strip()
        if not val:
            continue
        if "://" in val or "/" in val or "\\" in val:
            path = urlparse(val).path.replace("\\", "/")
            base = path.rsplit("/", 1)[-1].strip()
            if base and "." in base and base.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                return base
            continue
        if "." in val and val.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            return val
    return None


def _escolher_fallback_oculto(
    tipo: TipoMaterial,
    espessura_alvo: Optional[float],
    catalogo_destino: List[Material],
    ativos_no_modulo: Dict[TipoMaterial, List[Material]],
) -> Optional[Material]:
    """
    Escolhe um material válido da central de destino para um slot com `ocultar: true`
    cujo ID da central de origem não existe na nova central (evitando o erro
    'Material de chapa não encontrado' / TypeError reading 'description' no HelloMob Web).
    """
    # 1) Prefere material já ativo neste mesmo módulo com a mesma espessura
    ativos = [m for m in ativos_no_modulo.get(tipo, []) if m.ativo]
    if espessura_alvo is not None:
        for m in ativos:
            if m.espessura_mm is not None and abs(m.espessura_mm - espessura_alvo) < 0.5:
                return m
    if ativos:
        return ativos[0]

    # 2) Senão, busca no catálogo de destino por espessura compatível
    candidatos = [m for m in catalogo_destino if m.tipo == tipo and m.ativo]
    if espessura_alvo is not None:
        for m in candidatos:
            if m.espessura_mm is not None and abs(m.espessura_mm - espessura_alvo) < 0.5:
                return m
    return candidatos[0] if candidatos else None


def aplicar_mapeamento_hellomob(
    payload: Dict[str, Any],
    mapa_ids: Dict[str, Optional[Material]],
    central_destino_id: Optional[str] = None,
    mapa_por_tipo: Optional[Dict[Tuple[TipoMaterial, str], Optional[Material]]] = None,
    catalogo_destino: Optional[List[Material]] = None,
) -> Tuple[Dict[str, Any], int, List[str]]:
    """
    Remapeia chapas e fitas dentro de um módulo HelloMob preservando todos os
    parâmetros geométricos, submódulos e usinagens.

    Além dos slots ativos (`ocultar: false`), também saneia slots ocultos (`ocultar: true`)
    que carregam IDs da central de origem inexistentes na nova central, evitando o travamento
    do editor HelloMob Web (`TypeError: Cannot read properties of undefined (reading 'description')`).
    """
    novo = copy.deepcopy(payload)
    substituicoes: List[str] = []

    if central_destino_id:
        for ck in ("companyId", "company_id"):
            if ck in novo and novo[ck] is not None:
                novo[ck] = _converter_id_preservando_tipo(str(central_destino_id), novo[ck])

    cat_por_tipo_e_id: Dict[Tuple[TipoMaterial, str], Material] = {
        (m.tipo, str(m.id).strip()): m for m in (catalogo_destino or [])
    }
    ativos_no_modulo: Dict[TipoMaterial, List[Material]] = {
        TipoMaterial.CHAPA: [],
        TipoMaterial.FITA: [],
    }
    slots_saneados: Dict[Tuple[TipoMaterial, str], Optional[Material]] = {}
    slots_limpos: Set[Tuple[TipoMaterial, str]] = set()

    # 1) preferences.c / preferences.f — primeiro os slots ativos, depois os ocultos
    prefs = novo.get("preferences")
    if isinstance(prefs, dict):
        for grupo, tipo in (("c", TipoMaterial.CHAPA), ("f", TipoMaterial.FITA)):
            grupo_dict = prefs.get(grupo)
            if not isinstance(grupo_dict, dict):
                continue

            # Passo 1A: slots ativos
            for slot, info in grupo_dict.items():
                if not isinstance(info, dict) or info.get("ocultar") is True:
                    continue
                old_id = _id_valido(info.get("id"))
                if not old_id:
                    continue
                mat_novo = _lookup_mapa_por_tipo(old_id, tipo, mapa_ids, mapa_por_tipo)
                if mat_novo is not None:
                    info["id"] = _converter_id_preservando_tipo(mat_novo.id, info.get("id"))
                    if mat_novo.espessura_mm is not None and "espessura" in info:
                        info["espessura"] = mat_novo.espessura_mm
                    tex = _textura_simples(mat_novo)
                    if "textura" in info:
                        info["textura"] = tex
                    ativos_no_modulo[tipo].append(mat_novo)
                    slots_saneados[(tipo, str(slot).strip().lower())] = mat_novo
                    substituicoes.append(
                        f"preferences.{grupo}.{slot}.id: {old_id} -> {mat_novo.id} ({mat_novo.nome})"
                    )
                elif catalogo_destino and (tipo, old_id) in cat_por_tipo_e_id:
                    ativos_no_modulo[tipo].append(cat_por_tipo_e_id[(tipo, old_id)])

            # Passo 1B: slots ocultos (`ocultar: true`) com IDs da central antiga
            for slot, info in grupo_dict.items():
                if not isinstance(info, dict) or info.get("ocultar") is not True:
                    continue
                old_id = _id_valido(info.get("id"))
                if not old_id:
                    continue
                slot_key = (tipo, str(slot).strip().lower())
                mat_novo = _lookup_mapa_por_tipo(old_id, tipo, mapa_ids, mapa_por_tipo)
                if mat_novo is None and catalogo_destino is not None:
                    if (tipo, old_id) not in cat_por_tipo_e_id:
                        esp = _espessura_segura(info.get("espessura"))
                        mat_novo = _escolher_fallback_oculto(tipo, esp, catalogo_destino, ativos_no_modulo)
                        if mat_novo is None:
                            info["id"] = None
                            if "textura" in info:
                                info["textura"] = None
                            slots_limpos.add(slot_key)
                            substituicoes.append(
                                f"preferences.{grupo}.{slot}.id (oculto): {old_id} -> null (sem equivalente)"
                            )
                            continue
                if mat_novo is not None:
                    info["id"] = _converter_id_preservando_tipo(mat_novo.id, info.get("id"))
                    if mat_novo.espessura_mm is not None and "espessura" in info:
                        info["espessura"] = mat_novo.espessura_mm
                    tex = _textura_simples(mat_novo)
                    if "textura" in info:
                        info["textura"] = tex
                    slots_saneados[slot_key] = mat_novo
                    substituicoes.append(
                        f"preferences.{grupo}.{slot}.id (oculto): {old_id} -> {mat_novo.id} ({mat_novo.nome})"
                    )

    # 2) hash.attributes (chapa_<slot> / fita_<slot>) — mantém em sincronia com preferences
    attrs = (novo.get("hash") or {}).get("attributes")
    if isinstance(attrs, dict):
        for k in list(attrs.keys()):
            kl = str(k).lower()
            if kl.startswith("chapa_"):
                tipo = TipoMaterial.CHAPA
                slot = kl[len("chapa_"):]
            elif kl.startswith("fita_"):
                tipo = TipoMaterial.FITA
                slot = kl[len("fita_"):]
            else:
                continue

            slot_key = (tipo, slot)
            old_id = _id_valido(attrs[k])
            if not old_id:
                continue

            if slot_key in slots_limpos:
                attrs[k] = ""
                tex_key = f"textura_{kl}"
                if tex_key in attrs:
                    attrs[tex_key] = ""
                substituicoes.append(f"hash.attributes.{k}: {old_id} -> '' (slot oculto limpo)")
                continue

            mat_novo = slots_saneados.get(slot_key) or _lookup_mapa_por_tipo(old_id, tipo, mapa_ids, mapa_por_tipo)
            if mat_novo is not None:
                attrs[k] = _converter_id_preservando_tipo(mat_novo.id, attrs[k])
                tex_key = f"textura_{kl}"
                if tex_key in attrs:
                    attrs[tex_key] = _textura_simples(mat_novo) or ""
                esp_key = f"espessura_{kl}"
                if esp_key in attrs and mat_novo.espessura_mm is not None:
                    attrs[esp_key] = mat_novo.espessura_mm
                substituicoes.append(
                    f"hash.attributes.{k}: {old_id} -> {mat_novo.id} ({mat_novo.nome})"
                )
            elif catalogo_destino is not None and (tipo, old_id) not in cat_por_tipo_e_id:
                esp = _espessura_segura(attrs.get(f"espessura_{kl}"))
                fb = _escolher_fallback_oculto(tipo, esp, catalogo_destino, ativos_no_modulo)
                if fb is not None:
                    attrs[k] = _converter_id_preservando_tipo(fb.id, attrs[k])
                    tex_key = f"textura_{kl}"
                    if tex_key in attrs:
                        attrs[tex_key] = _textura_simples(fb) or ""
                    substituicoes.append(
                        f"hash.attributes.{k}: {old_id} -> {fb.id} ({fb.nome})"
                    )
                else:
                    attrs[k] = ""
                    substituicoes.append(
                        f"hash.attributes.{k}: {old_id} -> '' (sem equivalente no destino)"
                    )

    # 3) lista[] (peças reais com chapas e fitas)
    lista = novo.get("lista")
    if isinstance(lista, list):
        for idx, peca in enumerate(lista):
            if not isinstance(peca, dict):
                continue
            for field in ("board_id", "c1_edge_id", "c2_edge_id", "l1_edge_id", "l2_edge_id", "thicken_edge_id"):
                old_id = _id_valido(peca.get(field))
                if not old_id:
                    continue
                tipo = TipoMaterial.CHAPA if field == "board_id" else TipoMaterial.FITA
                mat_novo = _lookup_mapa_por_tipo(old_id, tipo, mapa_ids, mapa_por_tipo)
                if mat_novo is not None:
                    peca[field] = _converter_id_preservando_tipo(mat_novo.id, peca.get(field))
                    substituicoes.append(
                        f"lista[{idx}].{field}: {old_id} -> {mat_novo.id} ({mat_novo.nome})"
                    )

    return novo, len(substituicoes), substituicoes


def validar_materiais_hellomob_destino(
    payload: Dict[str, Any],
    catalogo_destino: List[Material],
    central_destino_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Audita um payload de módulo HelloMob garantindo que todos os IDs de chapas e fitas
    gravados (ativos, ocultos em `preferences`/`hash.attributes` e em `lista[]`) existem
    no catálogo da central de destino.
    """
    cat_validos: Set[Tuple[TipoMaterial, str]] = {
        (m.tipo, str(m.id).strip()) for m in catalogo_destino
    }
    verificados = 0
    invalidos: List[Dict[str, Any]] = []

    company_divergente = False
    if central_destino_id:
        for ck in ("companyId", "company_id"):
            if ck in payload and payload[ck] is not None and str(payload[ck]).strip() != str(central_destino_id).strip():
                company_divergente = True

    prefs = payload.get("preferences") or {}
    if isinstance(prefs, dict):
        for grupo, tipo in (("c", TipoMaterial.CHAPA), ("f", TipoMaterial.FITA)):
            grupo_dict = prefs.get(grupo)
            if not isinstance(grupo_dict, dict):
                continue
            for slot, info in grupo_dict.items():
                if not isinstance(info, dict):
                    continue
                mid = _id_valido(info.get("id"))
                if not mid:
                    continue
                verificados += 1
                if (tipo, mid) not in cat_validos:
                    invalidos.append({
                        "campo": f"preferences.{grupo}.{slot}.id",
                        "tipo": tipo.value,
                        "id": mid,
                        "ocultar": bool(info.get("ocultar") is True),
                    })

    attrs = (payload.get("hash") or {}).get("attributes") or {}
    if isinstance(attrs, dict):
        for k, v in attrs.items():
            kl = str(k).lower()
            if kl.startswith("chapa_"):
                tipo = TipoMaterial.CHAPA
            elif kl.startswith("fita_"):
                tipo = TipoMaterial.FITA
            else:
                continue
            mid = _id_valido(v)
            if not mid:
                continue
            verificados += 1
            if (tipo, mid) not in cat_validos:
                invalidos.append({
                    "campo": f"hash.attributes.{k}",
                    "tipo": tipo.value,
                    "id": mid,
                    "ocultar": False,
                })

    for idx, peca in enumerate(payload.get("lista") or []):
        if not isinstance(peca, dict):
            continue
        for field in ("board_id", "c1_edge_id", "c2_edge_id", "l1_edge_id", "l2_edge_id", "thicken_edge_id"):
            mid = _id_valido(peca.get(field))
            if not mid:
                continue
            tipo = TipoMaterial.CHAPA if field == "board_id" else TipoMaterial.FITA
            verificados += 1
            if (tipo, mid) not in cat_validos:
                invalidos.append({
                    "campo": f"lista[{idx}].{field}",
                    "tipo": tipo.value,
                    "id": mid,
                    "ocultar": False,
                })

    return {
        "ok": len(invalidos) == 0 and not company_divergente,
        "verificados": verificados,
        "invalidos": invalidos,
        "company_id_divergente": company_divergente,
    }


def montar_json_hellomob_projeto(
    projeto: Projeto,
    central_destino: Optional[Central] = None,
) -> Dict[str, Any]:
    """
    Reconstrói o JSON raiz completo no formato esperado por
    `POST https://api.cortecloud.com.br/hellomob-full/{service_id}.json.zip`.
    """
    pg = projeto.parametros_gerais or {}
    central = central_destino or projeto.central_origem
    try:
        company_id_val: Any = int(str(central.id).strip())
    except (TypeError, ValueError):
        company_id_val = str(central.id).strip()

    modules_out: List[Dict[str, Any]] = []
    for mod in projeto.modulos:
        if mod.payload_bruto:
            m_copy = copy.deepcopy(mod.payload_bruto)
            if "loading" in m_copy:
                m_copy["loading"] = False
            for ck in ("companyId", "company_id"):
                if ck in m_copy and m_copy[ck] is not None:
                    m_copy[ck] = _converter_id_preservando_tipo(str(central.id), m_copy[ck])
            modules_out.append(m_copy)

    furniture = list(pg.get("furniture") or [])
    if not furniture:
        ambientes = {
            str(m.get("furniture")).strip()
            for m in modules_out
            if isinstance(m.get("furniture"), str) and str(m.get("furniture")).strip()
        }
        furniture = sorted(ambientes)

    return {
        "snapshot": pg.get("snapshot"),
        "client": str(projeto.cliente_nome or projeto.titulo or "").strip(),
        "companyId": company_id_val,
        "companyName": str(pg.get("company_name_origem") or "Interna"),
        "dimension": dict(pg.get("dimension") or {}),
        "textures": {},
        "furniture": furniture,
        "unit": str(pg.get("unit") or "mm"),
        "modules": modules_out,
        "decorations": list(pg.get("decorations") or []),
    }


def compactar_hellomob_zip(data: Dict[str, Any], service_id: str) -> bytes:
    """Compacta o JSON completo do projeto como `{service_id}.json` dentro de um `.zip`."""
    buf = io.BytesIO()
    json_bytes = json.dumps(data, ensure_ascii=False).encode("utf-8")
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{service_id}.json", json_bytes)
    return buf.getvalue()


def _nome_curto_material(materiais: Dict[str, Material], mat_id: str) -> str:
    if not mat_id:
        return "-"
    m = materiais.get(str(mat_id))
    if not m:
        return f"#{mat_id}"
    return m.nome


def comparar_listas_pecas(
    projeto_origem: Projeto,
    projeto_clone: Projeto,
) -> Dict[str, Any]:
    """
    Compara linha a linha as listas de peças do projeto de origem vs. o projeto clonado
    (quantidade, comprimento, largura, função, lados com fita, veio e quantidade de usinagens),
    devolvendo linhas estruturadas para exibição em tabela visual com ✓ / ✗.
    """
    from collections import Counter

    def _assinatura(p: Peca) -> Tuple[Any, ...]:
        fitas_mask = (
            bool(p.fitas.c1_material_id),
            bool(p.fitas.c2_material_id),
            bool(p.fitas.l1_material_id),
            bool(p.fitas.l2_material_id),
        )
        return (
            round(float(p.comprimento_mm), 2),
            round(float(p.largura_mm), 2),
            str(p.funcao or "").strip().lower(),
            bool(p.ignorar_veio),
            fitas_mask,
            len(p.usinagens or []),
        )

    def _agrupar(projeto: Projeto) -> Tuple[Counter, Dict[Tuple[Any, ...], Dict[str, str]]]:
        c: Counter = Counter()
        meta: Dict[Tuple[Any, ...], Dict[str, str]] = {}
        for p in projeto.pecas:
            sig = _assinatura(p)
            c[sig] += int(p.quantidade)
            if sig not in meta:
                meta[sig] = {
                    "funcao": str(p.funcao or "Sem função").strip(),
                    "modulo": str(p.observacao or "").strip(),
                    "chapa": _nome_curto_material(projeto.materiais, p.material_id),
                }
        return c, meta

    c_orig, meta_orig = _agrupar(projeto_origem)
    c_clon, meta_clon = _agrupar(projeto_clone)

    linhas: List[Dict[str, Any]] = []
    divergencias: List[str] = []
    todas_chaves = sorted(set(c_orig.keys()) | set(c_clon.keys()))
    qtd_ok = 0
    qtd_diff = 0
    for k in todas_chaves:
        qo = c_orig.get(k, 0)
        qc = c_clon.get(k, 0)
        bate = qo == qc
        if bate:
            qtd_ok += 1
        else:
            qtd_diff += 1
        comp, larg, func_low, ign_veio, fitas_m, n_usi = k
        fitas_txt = "/".join(
            lbl for lbl, on in zip(("C1", "C2", "L1", "L2"), fitas_m) if on
        ) or "—"
        mo = meta_orig.get(k) or {}
        mc = meta_clon.get(k) or {}
        func_display = mo.get("funcao") or mc.get("funcao") or (func_low or "Sem função")
        mod_display = mo.get("modulo") or mc.get("modulo") or ""
        chapa_o = mo.get("chapa") or "—"
        chapa_c = mc.get("chapa") or "—"

        if not bate:
            divergencias.append(
                f"{comp:g}x{larg:g}mm | {func_display} | {fitas_txt} | "
                f"{n_usi} usin. -> origem: {qo} pç, clone: {qc} pç"
            )

        linhas.append({
            "ok": bate,
            "funcao": func_display,
            "modulo": mod_display,
            "dimensoes": f"{comp:g} × {larg:g}",
            "qtd_origem": qo,
            "qtd_clone": qc,
            "fitas": fitas_txt,
            "usinagens": n_usi,
            "veio": "livre" if ign_veio else "fixo",
            "chapa_origem": chapa_o,
            "chapa_destino": chapa_c,
        })

    total_orig = sum(int(p.quantidade) for p in projeto_origem.pecas)
    total_clon = sum(int(p.quantidade) for p in projeto_clone.pecas)
    return {
        "ok": qtd_diff == 0 and total_orig == total_clon,
        "linhas_origem": len(projeto_origem.pecas),
        "linhas_clone": len(projeto_clone.pecas),
        "pecas_origem": total_orig,
        "pecas_clone": total_clon,
        "grupos_ok": qtd_ok,
        "grupos_divergentes": qtd_diff,
        "linhas": linhas,
        "divergencias": divergencias,
    }
