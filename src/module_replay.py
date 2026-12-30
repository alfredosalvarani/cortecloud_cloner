"""Motor de captura, mapeamento recursivo e replay de payloads de Serviço com Módulos.

Preserva 100% da estrutura paramétrica (dimensões, prateleiras, divisões, portas,
recuos, dobradiças, corrediças, puxadores e usinagens 3D) substituindo apenas as
referências de materiais pelos IDs/nomes escolhidos na central de destino.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import Material, Modulo, TipoMaterial

# Chaves JSON comuns usadas em APIs de marcenaria / CorteCloud para referenciar materiais
CHAVES_ID_MATERIAL: Set[str] = {
    "material_id",
    "materialid",
    "panel_id",
    "panelid",
    "board_id",
    "boardid",
    "chapa_id",
    "chapaid",
    "tape_id",
    "tapeid",
    "edge_id",
    "edgeid",
    "fita_id",
    "fitaid",
    "component_id",
    "componentid",
    "hardware_id",
    "hardwareid",
    "ferragem_id",
    "c1_material_id",
    "c2_material_id",
    "l1_material_id",
    "l2_material_id",
    "fita_c1",
    "fita_c2",
    "fita_l1",
    "fita_l2",
    "front_material_id",
    "body_material_id",
    "back_material_id",
    "drawer_material_id",
    "shelf_material_id",
    "door_material_id",
    "internal_material_id",
    "external_material_id",
}

CHAVES_NOME_MATERIAL: Set[str] = {
    "material_name",
    "panel_name",
    "chapa_nome",
    "tape_name",
    "edge_name",
    "fita_nome",
    "component_name",
}


def _norm_chave(chave: str) -> str:
    return chave.strip().lower()


def extrair_ids_materiais_recursivo(obj: Any) -> Set[str]:
    """Percorre recursivamente um dict/list JSON coletando todos os IDs de materiais referenciados."""
    from .hellomob_parser import eh_payload_modulo_hellomob, extrair_ids_materiais_hellomob

    if eh_payload_modulo_hellomob(obj):
        return extrair_ids_materiais_hellomob(obj)
    encontrados: Set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            kn = _norm_chave(str(k))
            if kn in CHAVES_ID_MATERIAL and isinstance(v, (str, int)) and str(v).strip():
                encontrados.add(str(v).strip())
            elif isinstance(v, (dict, list)):
                encontrados.update(extrair_ids_materiais_recursivo(v))
    elif isinstance(obj, list):
        for item in obj:
            encontrados.update(extrair_ids_materiais_recursivo(item))
    return encontrados


def aplicar_mapeamento_no_payload(
    payload: Dict[str, Any],
    mapa_ids: Dict[str, Optional[Material]],
    central_destino_id: Optional[str] = None,
    mapa_por_tipo: Optional[Dict[Tuple[TipoMaterial, str], Optional[Material]]] = None,
    catalogo_destino: Optional[List[Material]] = None,
) -> Tuple[Dict[str, Any], int, List[str]]:
    """
    Aplica o mapeamento {material_id_origem: Material_destino} em todos os níveis de um
    payload JSON de módulo, sem alterar nenhum parâmetro geométrico ou estrutural.

    Retorna: (novo_payload, quantidade_de_campos_substituidos, caminhos_alterados)
    """
    from .hellomob_parser import aplicar_mapeamento_hellomob, eh_payload_modulo_hellomob

    if eh_payload_modulo_hellomob(payload):
        return aplicar_mapeamento_hellomob(
            payload,
            mapa_ids,
            central_destino_id=central_destino_id,
            mapa_por_tipo=mapa_por_tipo,
            catalogo_destino=catalogo_destino,
        )

    novo = copy.deepcopy(payload)
    substituicoes: List[str] = []

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            # Se houver campo de central de destino na raiz ou em sub-objeto
            if central_destino_id:
                for ck in ("company_id", "store_id", "central_id", "companyId", "storeId", "centralId"):
                    if ck in node and isinstance(node[ck], (str, int)):
                        node[ck] = central_destino_id

            # Atualiza IDs e nomes correspondentes no mesmo objeto
            for k in list(node.keys()):
                v = node[k]
                kn = _norm_chave(str(k))
                cur_path = f"{path}.{k}" if path else str(k)

                if kn in CHAVES_ID_MATERIAL and isinstance(v, (str, int)):
                    old_id = str(v).strip()
                    if old_id in mapa_ids and mapa_ids[old_id] is not None:
                        mat_novo = mapa_ids[old_id]
                        assert mat_novo is not None
                        node[k] = mat_novo.id
                        substituicoes.append(f"{cur_path}: {old_id} -> {mat_novo.id} ({mat_novo.nome})")
                        # Atualiza o nome espelhado, se existir no mesmo dict
                        prefixo = kn.replace("_id", "").replace("id", "")
                        for nk in list(node.keys()):
                            nkn = _norm_chave(str(nk))
                            if nkn in CHAVES_NOME_MATERIAL and (
                                not prefixo or nkn.startswith(prefixo) or nkn == "material_name"
                            ):
                                node[nk] = mat_novo.nome
                elif isinstance(v, (dict, list)):
                    _walk(v, cur_path)
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")

    _walk(novo, "")
    return novo, len(substituicoes), substituicoes


def _slug(texto: str) -> str:
    limpo = re.sub(r"[^a-zA-Z0-9_-]+", "_", texto.strip())
    return limpo.strip("_")[:48] or "modulos"


def salvar_pacote_replay_modulos(
    projeto_titulo: str,
    central_destino_id: str,
    central_destino_nome: str,
    modulos: List[Modulo],
    pasta_saida: Path,
) -> Path:
    """
    Salva um arquivo JSON pronto para replay dos módulos na central de destino via
    sessão autenticada do navegador (Playwright `fetch`).
    """
    pasta_saida.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    arquivo = pasta_saida / f"{_slug(projeto_titulo)}_modulos_replay_{ts}.json"
    pacote = {
        "projeto_titulo": projeto_titulo,
        "modalidade": "servico_com_modulos",
        "central_destino_id": central_destino_id,
        "central_destino_nome": central_destino_nome,
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "total_modulos": len(modulos),
        "modulos": [
            {
                "id_origem": m.id,
                "nome": m.nome,
                "categoria": m.categoria,
                "dimensoes_mm": {
                    "largura": m.largura_mm,
                    "altura": m.altura_mm,
                    "profundidade": m.profundidade_mm,
                },
                "endpoint_criacao": m.endpoint_criacao,
                "payload_bruto": m.payload_bruto,
            }
            for m in modulos
        ],
    }
    with arquivo.open("w", encoding="utf-8") as f:
        json.dump(pacote, f, ensure_ascii=False, indent=2)
    return arquivo
