"""Orquestrador de clonagem de projetos (incluindo Serviço com Módulos) entre centrais."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .material_matcher import encontrar_melhores_substitutos
from .models import (
    Central,
    Material,
    Projeto,
    RelatorioClone,
    SugestaoMaterial,
    TipoMaterial,
)
from .hellomob_parser import eh_payload_modulo_hellomob, validar_materiais_hellomob_destino
from .module_replay import aplicar_mapeamento_no_payload, salvar_pacote_replay_modulos
from .storage import DEFAULT_DATA_DIR, MapeamentoStorage, exportar_projeto_json
from .swatches import resolver_cor_hex

CallbackResolverMaterial = Callable[
    [Material, List[SugestaoMaterial], List[Material], str],
    Tuple[Optional[Material], bool],
]


@dataclass
class ItemRevisaoMaterial:
    mat_id: str
    origem: Material
    sugestoes: List[SugestaoMaterial]
    motivo: str
    sugestao_salva: Optional[Material] = None


CallbackResolverEmLote = Callable[
    [List[ItemRevisaoMaterial], List[Material], Central],
    Optional[Dict[str, Tuple[Optional[Material], bool]]],
]

CallbackProgresso = Callable[[str, float], None]


class CloneCanceladoError(Exception):
    """Sinaliza cancelamento voluntário pelo usuário na tela de revisão de materiais."""


class ProjetoCloner:
    def __init__(
        self,
        storage: Optional[MapeamentoStorage] = None,
        pasta_exports: Optional[Path] = None,
    ):
        self.storage = storage or MapeamentoStorage()
        self.pasta_exports = pasta_exports or (DEFAULT_DATA_DIR / "exports")

    @staticmethod
    def _extrair_slots_material(mat: Material) -> List[str]:
        meta = mat.metadata or {}
        slots = meta.get("slots") or []
        if isinstance(slots, (list, tuple, set)):
            return [str(s) for s in slots if s]
        return []

    def clonar(
        self,
        projeto_origem: Projeto,
        central_destino: Central,
        catalogo_destino: List[Material],
        resolver_material: Optional[CallbackResolverMaterial] = None,
        resolver_em_lote: Optional[CallbackResolverEmLote] = None,
        ao_progredir: Optional[CallbackProgresso] = None,
        usar_historico_salvo: bool = True,
        titulo_destino: Optional[str] = None,
    ) -> Tuple[Projeto, RelatorioClone]:
        """
        Clona todos os parâmetros do projeto_origem para a central_destino.
        Em projetos na modalidade 'servico_com_modulos', também remapeia recursivamente
        todos os materiais dentro de `modulo.payload_bruto`, preservando a árvore paramétrica 3D.
        """
        def _log(msg: str, pct: float) -> None:
            if ao_progredir:
                ao_progredir(msg, pct)

        _log(f"Preparando clonagem ({projeto_origem.modalidade})...", 5)

        relatorio = RelatorioClone(
            projeto_origem_id=projeto_origem.id,
            projeto_destino_id=None,
            central_origem=projeto_origem.central_origem.nome,
            central_destino=central_destino.nome,
            modalidade=projeto_origem.modalidade,
            total_pecas=len(projeto_origem.pecas),
            total_modulos=len(projeto_origem.modulos),
        )

        mapa_ids: Dict[str, Optional[Material]] = {}
        mapa_por_tipo: Dict[Tuple[TipoMaterial, str], Optional[Material]] = {}
        materiais_ids = projeto_origem.materiais_utilizados_ids()
        total_mats = max(len(materiais_ids), 1)
        # Indexação composta (tipo, id) evita colisão entre chapas e fitas com o mesmo ID numérico (ex.: 344)
        catalogo_por_tipo_e_id: Dict[Tuple[TipoMaterial, str], Material] = {
            (m.tipo, m.id): m for m in catalogo_destino
        }

        itens_pendentes: List[ItemRevisaoMaterial] = []

        for idx, mat_id in enumerate(materiais_ids, start=1):
            mat_origem = projeto_origem.materiais.get(mat_id)
            pct = 10 + (idx / total_mats) * 45
            if not mat_origem:
                relatorio.avisos.append(
                    f"Material ID '{mat_id}' referenciado em peça/módulo mas ausente no catálogo do projeto."
                )
                mapa_ids[mat_id] = None
                continue

            _log(f"Verificando material {idx}/{len(materiais_ids)}: {mat_origem.nome}", pct)

            match_exato, sugestoes = encontrar_melhores_substitutos(
                origem=mat_origem,
                catalogo_destino=catalogo_destino,
                limite=6,
            )

            if match_exato is not None:
                mapa_ids[mat_id] = match_exato
                mapa_por_tipo[(mat_origem.tipo, mat_id)] = match_exato
                relatorio.materiais_exatos += 1
                relatorio.mapeamentos_aplicados[mat_id] = {
                    "tipo": mat_origem.tipo.value,
                    "origem_id": mat_origem.id,
                    "origem": mat_origem.nome,
                    "origem_cor_hex": resolver_cor_hex(mat_origem),
                    "destino_id": match_exato.id,
                    "destino": match_exato.nome,
                    "destino_cor_hex": resolver_cor_hex(match_exato),
                    "slots": self._extrair_slots_material(mat_origem),
                    "status": "exato",
                    "score": 100.0,
                }
                continue

            mat_salvo: Optional[Material] = None
            if usar_historico_salvo:
                id_salvo = self.storage.obter_mapeamento_salvo(central_destino.id, mat_origem)
                if id_salvo:
                    candidato_salvo = catalogo_por_tipo_e_id.get((mat_origem.tipo, id_salvo))
                    if candidato_salvo and candidato_salvo.ativo and candidato_salvo.tipo == mat_origem.tipo:
                        mat_salvo = candidato_salvo

            # Se houver revisão em lote (GUI v2.6), colocamos todos os não-exatos na tela de revisão
            # com o histórico salvo já pré-selecionado para o usuário conferir visualmente antes de prosseguir.
            if resolver_em_lote is not None:
                motivo = (
                    f"O material '{mat_origem.nome}' ({mat_origem.tipo.value}) "
                    f"não possui correspondência exata na central '{central_destino.nome}'."
                )
                itens_pendentes.append(
                    ItemRevisaoMaterial(
                        mat_id=mat_id,
                        origem=mat_origem,
                        sugestoes=sugestoes,
                        motivo=motivo,
                        sugestao_salva=mat_salvo,
                    )
                )
                continue

            if mat_salvo is not None:
                mapa_ids[mat_id] = mat_salvo
                mapa_por_tipo[(mat_origem.tipo, mat_id)] = mat_salvo
                relatorio.materiais_substituidos += 1
                relatorio.mapeamentos_aplicados[mat_id] = {
                    "tipo": mat_origem.tipo.value,
                    "origem_id": mat_origem.id,
                    "origem": mat_origem.nome,
                    "origem_cor_hex": resolver_cor_hex(mat_origem),
                    "destino_id": mat_salvo.id,
                    "destino": mat_salvo.nome,
                    "destino_cor_hex": resolver_cor_hex(mat_salvo),
                    "slots": self._extrair_slots_material(mat_origem),
                    "status": "historico_salvo",
                    "score": None,
                }
                _log(f"Aplicada substituição salva: {mat_origem.nome} → {mat_salvo.nome}", pct)
                continue

            motivo = (
                f"O material '{mat_origem.nome}' ({mat_origem.tipo.value}) "
                f"não está disponível na central '{central_destino.nome}'."
            )
            if resolver_material is None:
                escolhido, lembrar = (None, False)
            else:
                escolhido, lembrar = resolver_material(mat_origem, sugestoes, catalogo_destino, motivo)

            if escolhido is not None and escolhido.tipo != mat_origem.tipo:
                relatorio.avisos.append(
                    f"Substituição ignorada para '{mat_origem.nome}': tipo incompatível "
                    f"({escolhido.tipo.value} ≠ {mat_origem.tipo.value})."
                )
                escolhido = None

            self._registrar_escolha(
                relatorio=relatorio,
                mapa_ids=mapa_ids,
                mapa_por_tipo=mapa_por_tipo,
                mat_id=mat_id,
                mat_origem=mat_origem,
                sugestoes=sugestoes,
                escolhido=escolhido,
                lembrar=lembrar,
                central_destino_id=central_destino.id,
                status_substituido="substituido_usuario",
            )

        # Se estiver no modo revisão em lote (GUI v2.6) e houver itens pendentes
        if resolver_em_lote is not None and itens_pendentes:
            _log(
                f"Aguardando revisão visual de {len(itens_pendentes)} material(is) para '{central_destino.nome}'...",
                58,
            )
            escolhas_lote = resolver_em_lote(itens_pendentes, catalogo_destino, central_destino)
            if escolhas_lote is None:
                raise CloneCanceladoError("Clonagem cancelada pelo usuário na tela de revisão de materiais.")

            for item in itens_pendentes:
                escolhido, lembrar = escolhas_lote.get(item.mat_id, (None, False))
                if escolhido is not None and escolhido.tipo != item.origem.tipo:
                    relatorio.avisos.append(
                        f"Substituição ignorada para '{item.origem.nome}': tipo incompatível "
                        f"({escolhido.tipo.value} ≠ {item.origem.tipo.value})."
                    )
                    escolhido = None
                status = (
                    "historico_salvo"
                    if (
                        escolhido is not None
                        and item.sugestao_salva is not None
                        and escolhido.id == item.sugestao_salva.id
                        and escolhido.tipo == item.sugestao_salva.tipo
                    )
                    else "substituido_usuario"
                )
                self._registrar_escolha(
                    relatorio=relatorio,
                    mapa_ids=mapa_ids,
                    mapa_por_tipo=mapa_por_tipo,
                    mat_id=item.mat_id,
                    mat_origem=item.origem,
                    sugestoes=item.sugestoes,
                    escolhido=escolhido,
                    lembrar=lembrar,
                    central_destino_id=central_destino.id,
                    status_substituido=status,
                )

        _log("Remontando projeto com todos os parâmetros...", 72)

        novo_projeto = copy.deepcopy(projeto_origem)
        novo_projeto.id = f"clone_{projeto_origem.id}"
        novo_projeto.titulo = titulo_destino or f"{projeto_origem.titulo} (Clone - {central_destino.nome})"
        novo_projeto.central_origem = central_destino
        novo_projeto.linha_producao = (
            central_destino.linha_producao_padrao or projeto_origem.linha_producao
        )

        # Atualiza dicionário de materiais
        novos_materiais: Dict[str, Material] = {}
        for old_id, mat_novo in mapa_ids.items():
            if mat_novo is not None:
                novos_materiais[mat_novo.id] = mat_novo
            elif old_id in projeto_origem.materiais:
                novos_materiais[old_id] = projeto_origem.materiais[old_id]
        novo_projeto.materiais = novos_materiais

        # Atualiza referências em todas as peças (chapa + 4 fitas) usando chave composta (tipo, id)
        for peca in novo_projeto.pecas:
            mat_sub = mapa_por_tipo.get((TipoMaterial.CHAPA, peca.material_id), mapa_ids.get(peca.material_id))
            if mat_sub is not None:
                peca.material_id = mat_sub.id
            for lado in ("c1_material_id", "c2_material_id", "l1_material_id", "l2_material_id"):
                fid_antigo = getattr(peca.fitas, lado)
                if fid_antigo:
                    fita_sub = mapa_por_tipo.get((TipoMaterial.FITA, fid_antigo), mapa_ids.get(fid_antigo))
                    if fita_sub is not None:
                        setattr(peca.fitas, lado, fita_sub.id)

        # Atualiza componentes extras
        for comp in novo_projeto.componentes_extras:
            old_cid = comp.get("material_id")
            if old_cid and str(old_cid) in mapa_ids and mapa_ids[str(old_cid)] is not None:
                comp["material_id"] = mapa_ids[str(old_cid)].id  # type: ignore

        # Atualiza recursivamente todos os Módulos paramétricos (payload_bruto + parametros)
        if novo_projeto.modulos:
            _log(f"Aplicando materiais em {len(novo_projeto.modulos)} módulo(s) paramétrico(s)...", 82)
            total_campos = 0
            total_verificados = 0
            total_invalidos = 0
            for mod in novo_projeto.modulos:
                if mod.payload_bruto:
                    novo_payload, qtd, _ = aplicar_mapeamento_no_payload(
                        mod.payload_bruto,
                        mapa_ids,
                        central_destino_id=central_destino.id,
                        mapa_por_tipo=mapa_por_tipo,
                        catalogo_destino=catalogo_destino,
                    )
                    mod.payload_bruto = novo_payload
                    total_campos += qtd

                    # Valida se todos os materiais gravados no módulo existem na central de destino
                    if eh_payload_modulo_hellomob(mod.payload_bruto):
                        aud = validar_materiais_hellomob_destino(
                            mod.payload_bruto,
                            catalogo_destino=catalogo_destino,
                            central_destino_id=central_destino.id,
                        )
                        total_verificados += aud["verificados"]
                        if aud["invalidos"]:
                            total_invalidos += len(aud["invalidos"])
                            exemplos = ", ".join(
                                f"{it['campo']}={it['id']} ({it['tipo']}{' oculto' if it['ocultar'] else ''})"
                                for it in aud["invalidos"][:5]
                            )
                            relatorio.avisos.append(
                                f"Validação '{mod.nome}': {len(aud['invalidos'])} referência(s) "
                                f"ausente(s) na central '{central_destino.nome}': {exemplos}"
                            )
                if mod.parametros:
                    novos_params, qtd_p, _ = aplicar_mapeamento_no_payload(
                        mod.parametros,
                        mapa_ids,
                        central_destino_id=central_destino.id,
                        mapa_por_tipo=mapa_por_tipo,
                        catalogo_destino=catalogo_destino,
                    )
                    mod.parametros = novos_params
                    total_campos += qtd_p
            relatorio.campos_modulo_substituidos = total_campos

            if total_verificados > 0:
                if total_invalidos == 0:
                    _log(
                        f"Validação OK: {total_verificados} referência(s) de materiais confirmadas "
                        f"na central '{central_destino.nome}'.",
                        88,
                    )
                else:
                    _log(
                        f"Atenção: {total_invalidos} de {total_verificados} referência(s) de materiais "
                        f"não foram encontradas na central '{central_destino.nome}'.",
                        88,
                    )

            pacote_replay = salvar_pacote_replay_modulos(
                projeto_titulo=novo_projeto.titulo,
                central_destino_id=central_destino.id,
                central_destino_nome=central_destino.nome,
                modulos=novo_projeto.modulos,
                pasta_saida=self.pasta_exports,
            )
            relatorio.arquivo_modulos_replay = str(pacote_replay)

        _log("Salvando snapshot JSON do projeto clonado...", 94)
        caminho_json = exportar_projeto_json(novo_projeto, self.pasta_exports)
        relatorio.arquivo_exportado = str(caminho_json)
        _log("Clonagem concluída com sucesso!", 100)

        return novo_projeto, relatorio

    def _registrar_escolha(
        self,
        relatorio: RelatorioClone,
        mapa_ids: Dict[str, Optional[Material]],
        mapa_por_tipo: Dict[Tuple[TipoMaterial, str], Optional[Material]],
        mat_id: str,
        mat_origem: Material,
        sugestoes: List[SugestaoMaterial],
        escolhido: Optional[Material],
        lembrar: bool,
        central_destino_id: str,
        status_substituido: str,
    ) -> None:
        slots = self._extrair_slots_material(mat_origem)
        if escolhido is not None:
            mapa_ids[mat_id] = escolhido
            mapa_por_tipo[(mat_origem.tipo, mat_id)] = escolhido
            relatorio.materiais_substituidos += 1
            score_escolhido = next(
                (s.score for s in sugestoes if s.material.id == escolhido.id and s.material.tipo == escolhido.tipo),
                None,
            )
            relatorio.mapeamentos_aplicados[mat_id] = {
                "tipo": mat_origem.tipo.value,
                "origem_id": mat_origem.id,
                "origem": mat_origem.nome,
                "origem_cor_hex": resolver_cor_hex(mat_origem),
                "destino_id": escolhido.id,
                "destino": escolhido.nome,
                "destino_cor_hex": resolver_cor_hex(escolhido),
                "slots": slots,
                "status": status_substituido,
                "score": score_escolhido,
            }
            if lembrar:
                self.storage.salvar_mapeamento(central_destino_id, mat_origem, escolhido)
        else:
            mapa_ids[mat_id] = None
            mapa_por_tipo[(mat_origem.tipo, mat_id)] = None
            relatorio.materiais_ignorados += 1
            relatorio.avisos.append(
                f"Material '{mat_origem.nome}' não foi substituído; referências mantidas com alerta."
            )
            relatorio.mapeamentos_aplicados[mat_id] = {
                "tipo": mat_origem.tipo.value,
                "origem_id": mat_origem.id,
                "origem": mat_origem.nome,
                "origem_cor_hex": resolver_cor_hex(mat_origem),
                "destino_id": None,
                "destino": None,
                "destino_cor_hex": None,
                "slots": slots,
                "status": "ignorado",
                "score": None,
            }
