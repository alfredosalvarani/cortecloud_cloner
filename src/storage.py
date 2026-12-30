"""Persistência local de projetos exportados, memória de substituições e serviços capturados."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

from .models import Material, Projeto

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class MapeamentoStorage:
    """Salva escolhas de substituição do usuário por par (central_destino, material_origem)."""

    def __init__(self, filepath: Optional[Path] = None):
        self.filepath = filepath or (DEFAULT_DATA_DIR / "material_mappings.json")
        self.filepath.parent.mkdir(parents=True, exist_ok=True)
        self._data: Dict[str, Dict[str, Dict[str, str]]] = self._carregar()

    def _carregar(self) -> Dict[str, Dict[str, Dict[str, str]]]:
        if not self.filepath.exists():
            return {}
        try:
            with self.filepath.open("r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _salvar(self) -> None:
        with self.filepath.open("w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)

    def obter_mapeamento_registro(
        self,
        central_destino_id: str,
        material_origem: Material,
    ) -> Optional[Dict[str, str]]:
        bucket = self._data.get(central_destino_id, {})
        registro = bucket.get(material_origem.chave_canonica())
        if not registro:
            return None
        # Proteção contra colisão de ID entre chapa e fita
        tipo_salvo = str(registro.get("material_destino_tipo") or registro.get("material_origem_tipo") or "").lower()
        if tipo_salvo and tipo_salvo != material_origem.tipo.value:
            return None
        return registro

    def obter_mapeamento_salvo(self, central_destino_id: str, material_origem: Material) -> Optional[str]:
        registro = self.obter_mapeamento_registro(central_destino_id, material_origem)
        if registro:
            return registro.get("material_destino_id")
        return None

    def salvar_mapeamento(
        self,
        central_destino_id: str,
        material_origem: Material,
        material_destino: Material,
    ) -> None:
        if material_origem.tipo != material_destino.tipo:
            # Nunca salva substituição entre tipos incompatíveis (ex.: fita -> chapa)
            return
        self._data.setdefault(central_destino_id, {})
        self._data[central_destino_id][material_origem.chave_canonica()] = {
            "material_origem_tipo": material_origem.tipo.value,
            "material_origem_nome": material_origem.nome,
            "material_destino_tipo": material_destino.tipo.value,
            "material_destino_id": material_destino.id,
            "material_destino_nome": material_destino.nome,
            "salvo_em": datetime.now().isoformat(timespec="seconds"),
        }
        self._salvar()


class ServicosCapturadosStorage:
    """Mantém histórico local dos serviços capturados/clonados e status de criação na central destino."""

    def __init__(self, filepath: Optional[Path] = None):
        self.filepath = filepath or (DEFAULT_DATA_DIR / "captured_services.json")
        self.filepath.parent.mkdir(parents=True, exist_ok=True)
        self._items: List[Dict[str, Any]] = self._carregar()

    def _carregar(self) -> List[Dict[str, Any]]:
        if not self.filepath.exists():
            return []
        try:
            with self.filepath.open("r", encoding="utf-8") as f:
                dados = json.load(f)
                return dados if isinstance(dados, list) else []
        except Exception:
            return []

    def _salvar(self) -> None:
        with self.filepath.open("w", encoding="utf-8") as f:
            json.dump(self._items, f, ensure_ascii=False, indent=2)

    def listar(self) -> List[Dict[str, Any]]:
        return list(self._items)

    def obter(self, registro_id: str) -> Optional[Dict[str, Any]]:
        for item in self._items:
            if item.get("id") == registro_id:
                return item
        return None

    def registrar(self, registro: Dict[str, Any]) -> Dict[str, Any]:
        novo = dict(registro)
        novo.setdefault("id", str(uuid4())[:8])
        novo.setdefault("status", "pendente")
        novo.setdefault("capturado_em", datetime.now().isoformat(timespec="seconds"))
        self._items.insert(0, novo)
        self._salvar()
        return novo

    def marcar_status(
        self,
        registro_id: str,
        status: str,
        servico_criado_id: Optional[str] = None,
    ) -> bool:
        for item in self._items:
            if item.get("id") == registro_id:
                item["status"] = status
                if status == "criado":
                    item["criado_em"] = datetime.now().isoformat(timespec="seconds")
                    if servico_criado_id:
                        item["servico_criado_id"] = servico_criado_id
                else:
                    item.pop("criado_em", None)
                self._salvar()
                return True
        return False

    def remover(self, registro_id: str) -> bool:
        antes = len(self._items)
        self._items = [item for item in self._items if item.get("id") != registro_id]
        if len(self._items) != antes:
            self._salvar()
            return True
        return False


def _slug(texto: str) -> str:
    limpo = re.sub(r"[^a-zA-Z0-9_-]+", "_", texto.strip())
    return limpo.strip("_")[:48] or "projeto"


def exportar_projeto_json(projeto: Projeto, pasta_saida: Optional[Path] = None) -> Path:
    destino_dir = pasta_saida or (DEFAULT_DATA_DIR / "exports")
    destino_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    arquivo = destino_dir / f"{_slug(projeto.titulo)}_{ts}.json"
    with arquivo.open("w", encoding="utf-8") as f:
        json.dump(projeto.to_dict(), f, ensure_ascii=False, indent=2)
    return arquivo


def carregar_projeto_json(caminho: Path) -> Projeto:
    with caminho.open("r", encoding="utf-8") as f:
        return Projeto.from_dict(json.load(f))


def gerar_planilha_tsv_cortecloud(projeto: Projeto) -> str:
    """
    Gera texto TSV (compatível com Ctrl+C / Ctrl+V na função 'Colar do Excel' do CorteCloud)
    com as colunas padrão: Quantidade, Comprimento, Largura, Função, Material, Fitas (C1/C2/L1/L2).
    """
    linhas = []
    for p in projeto.pecas:
        mat = projeto.materiais.get(p.material_id)
        mat_nome = mat.nome if mat else p.material_id

        def _nome_fita(fid: Optional[str]) -> str:
            if not fid:
                return ""
            fm = projeto.materiais.get(fid)
            return fm.nome if fm else fid

        colunas = [
            str(p.quantidade),
            f"{p.comprimento_mm:g}",
            f"{p.largura_mm:g}",
            p.funcao or "",
            mat_nome,
            _nome_fita(p.fitas.c1_material_id),
            _nome_fita(p.fitas.c2_material_id),
            _nome_fita(p.fitas.l1_material_id),
            _nome_fita(p.fitas.l2_material_id),
            p.observacao or "",
        ]
        linhas.append("\t".join(colunas))
    return "\n".join(linhas)
