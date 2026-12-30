"""Modelos de dados tipados para projetos, módulos paramétricos, centrais e materiais."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, List, Optional


class TipoMaterial(str, Enum):
    CHAPA = "chapa"
    FITA = "fita"
    COMPONENTE = "componente"
    OUTRO = "outro"


class TipoProjeto(str, Enum):
    MODULOS = "servico_com_modulos"
    COMPLETO = "servico_completo"
    TIRAS = "tiras_full"
    OUTRO = "outro"

    @property
    def label(self) -> str:
        return {
            TipoProjeto.MODULOS: "Serviço com Módulos",
            TipoProjeto.COMPLETO: "Serviço completo",
            TipoProjeto.TIRAS: "Tiras Full",
            TipoProjeto.OUTRO: "Outro",
        }[self]


@dataclass
class Central:
    id: str
    nome: str
    cidade: str = ""
    linha_producao_padrao: str = ""
    vinculo_pendente: bool = False
    status_vinculo: str = "aceito"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Central":
        return cls(
            id=str(data.get("id", "")),
            nome=str(data.get("nome", "")),
            cidade=str(data.get("cidade", "")),
            linha_producao_padrao=str(data.get("linha_producao_padrao", "")),
            vinculo_pendente=bool(data.get("vinculo_pendente", False)),
            status_vinculo=str(data.get("status_vinculo", "aceito")),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass
class Material:
    id: str
    codigo: str
    nome: str
    tipo: TipoMaterial = TipoMaterial.CHAPA
    fabricante: str = ""
    espessura_mm: Optional[float] = None
    largura_mm: Optional[float] = None
    comprimento_mm: Optional[float] = None
    acabamento: str = ""
    tem_veio: bool = False
    preco_unitario: Optional[float] = None
    ativo: bool = True
    estoque: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def chave_canonica(self) -> str:
        esp = f"{self.espessura_mm:.2f}" if self.espessura_mm is not None else "na"
        return f"{self.tipo.value}|{self.nome.strip().lower()}|{esp}"

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["tipo"] = self.tipo.value
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Material":
        tipo_raw = str(data.get("tipo", "chapa")).lower()
        try:
            tipo = TipoMaterial(tipo_raw)
        except ValueError:
            tipo = TipoMaterial.OUTRO
        return cls(
            id=str(data.get("id", "")),
            codigo=str(data.get("codigo", "")),
            nome=str(data.get("nome", "")),
            tipo=tipo,
            fabricante=str(data.get("fabricante", "")),
            espessura_mm=float(data["espessura_mm"]) if data.get("espessura_mm") is not None else None,
            largura_mm=float(data["largura_mm"]) if data.get("largura_mm") is not None else None,
            comprimento_mm=float(data["comprimento_mm"]) if data.get("comprimento_mm") is not None else None,
            acabamento=str(data.get("acabamento", "")),
            tem_veio=bool(data.get("tem_veio", False)),
            preco_unitario=float(data["preco_unitario"]) if data.get("preco_unitario") is not None else None,
            ativo=bool(data.get("ativo", True)),
            estoque=float(data["estoque"]) if data.get("estoque") is not None else None,
            metadata=dict(data.get("metadata", {})),
        )


@dataclass
class FitaBordaAplicada:
    c1_material_id: Optional[str] = None
    c2_material_id: Optional[str] = None
    l1_material_id: Optional[str] = None
    l2_material_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FitaBordaAplicada":
        return cls(**{k: data.get(k) for k in ("c1_material_id", "c2_material_id", "l1_material_id", "l2_material_id")})


@dataclass
class Usinagem:
    tipo: str
    descricao: str = ""
    parametros: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Usinagem":
        return cls(
            tipo=str(data.get("tipo", "")),
            descricao=str(data.get("descricao", "")),
            parametros=dict(data.get("parametros", {})),
        )


@dataclass
class Peca:
    id: str
    quantidade: int
    comprimento_mm: float
    largura_mm: float
    material_id: str
    funcao: str = ""
    observacao: str = ""
    ignorar_veio: bool = False
    fitas: FitaBordaAplicada = field(default_factory=FitaBordaAplicada)
    usinagens: List[Usinagem] = field(default_factory=list)
    modulo_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Peca":
        return cls(
            id=str(data.get("id", "")),
            quantidade=int(data.get("quantidade", 1)),
            comprimento_mm=float(data.get("comprimento_mm", 0)),
            largura_mm=float(data.get("largura_mm", 0)),
            material_id=str(data.get("material_id", "")),
            funcao=str(data.get("funcao", "")),
            observacao=str(data.get("observacao", "")),
            ignorar_veio=bool(data.get("ignorar_veio", False)),
            fitas=FitaBordaAplicada.from_dict(data.get("fitas", {})),
            usinagens=[Usinagem.from_dict(u) for u in data.get("usinagens", [])],
            modulo_id=data.get("modulo_id"),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass
class Modulo:
    id: str
    nome: str
    categoria: str = ""
    largura_mm: Optional[float] = None
    altura_mm: Optional[float] = None
    profundidade_mm: Optional[float] = None
    parametros: Dict[str, Any] = field(default_factory=dict)
    payload_bruto: Dict[str, Any] = field(default_factory=dict)
    endpoint_criacao: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Modulo":
        return cls(
            id=str(data.get("id", "")),
            nome=str(data.get("nome", "")),
            categoria=str(data.get("categoria", "")),
            largura_mm=float(data["largura_mm"]) if data.get("largura_mm") is not None else None,
            altura_mm=float(data["altura_mm"]) if data.get("altura_mm") is not None else None,
            profundidade_mm=float(data["profundidade_mm"]) if data.get("profundidade_mm") is not None else None,
            parametros=dict(data.get("parametros", {})),
            payload_bruto=dict(data.get("payload_bruto", {})),
            endpoint_criacao=data.get("endpoint_criacao"),
        )


@dataclass
class Projeto:
    id: str
    titulo: str
    central_origem: Central
    cliente_nome: str = ""
    grupo_preco: str = ""
    linha_producao: str = ""
    observacoes: str = ""
    modalidade: str = "servico_com_modulos"
    materiais: Dict[str, Material] = field(default_factory=dict)
    modulos: List[Modulo] = field(default_factory=list)
    pecas: List[Peca] = field(default_factory=list)
    componentes_extras: List[Dict[str, Any]] = field(default_factory=list)
    parametros_gerais: Dict[str, Any] = field(default_factory=dict)

    def materiais_utilizados_ids(self) -> List[str]:
        from .module_replay import extrair_ids_materiais_recursivo

        ids = set()
        for peca in self.pecas:
            if peca.material_id:
                ids.add(peca.material_id)
            for fita_id in (
                peca.fitas.c1_material_id,
                peca.fitas.c2_material_id,
                peca.fitas.l1_material_id,
                peca.fitas.l2_material_id,
            ):
                if fita_id:
                    ids.add(fita_id)
        for comp in self.componentes_extras:
            mat_id = comp.get("material_id")
            if mat_id:
                ids.add(str(mat_id))
        for mod in self.modulos:
            if mod.payload_bruto:
                ids.update(extrair_ids_materiais_recursivo(mod.payload_bruto))
            if mod.parametros:
                ids.update(extrair_ids_materiais_recursivo(mod.parametros))
        return sorted(ids)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "titulo": self.titulo,
            "central_origem": self.central_origem.to_dict(),
            "cliente_nome": self.cliente_nome,
            "grupo_preco": self.grupo_preco,
            "linha_producao": self.linha_producao,
            "observacoes": self.observacoes,
            "modalidade": self.modalidade,
            "materiais": {k: v.to_dict() for k, v in self.materiais.items()},
            "modulos": [m.to_dict() for m in self.modulos],
            "pecas": [p.to_dict() for p in self.pecas],
            "componentes_extras": self.componentes_extras,
            "parametros_gerais": self.parametros_gerais,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Projeto":
        return cls(
            id=str(data.get("id", "")),
            titulo=str(data.get("titulo", "")),
            central_origem=Central.from_dict(data.get("central_origem", {})),
            cliente_nome=str(data.get("cliente_nome", "")),
            grupo_preco=str(data.get("grupo_preco", "")),
            linha_producao=str(data.get("linha_producao", "")),
            observacoes=str(data.get("observacoes", "")),
            modalidade=str(data.get("modalidade", "servico_com_modulos")),
            materiais={k: Material.from_dict(v) for k, v in data.get("materiais", {}).items()},
            modulos=[Modulo.from_dict(m) for m in data.get("modulos", [])],
            pecas=[Peca.from_dict(p) for p in data.get("pecas", [])],
            componentes_extras=list(data.get("componentes_extras", [])),
            parametros_gerais=dict(data.get("parametros_gerais", {})),
        )


@dataclass
class SugestaoMaterial:
    material: Material
    score: float
    exato: bool
    motivos: List[str] = field(default_factory=list)


@dataclass
class RelatorioClone:
    projeto_origem_id: str
    projeto_destino_id: Optional[str]
    central_origem: str
    central_destino: str
    modalidade: str = "servico_com_modulos"
    materiais_exatos: int = 0
    materiais_substituidos: int = 0
    materiais_ignorados: int = 0
    total_pecas: int = 0
    total_modulos: int = 0
    campos_modulo_substituidos: int = 0
    mapeamentos_aplicados: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    avisos: List[str] = field(default_factory=list)
    arquivo_exportado: Optional[str] = None
    arquivo_modulos_replay: Optional[str] = None
