"""Cliente de automação web para o CorteCloud usando Playwright.

Regras importantes:
- Todas as chamadas deste cliente devem ser executadas na mesma thread em que `iniciar()` foi chamado.
- Usa os endpoints reais `api-servicos-carpenter/users/companies` e `api-servicos-carpenter/services/list`
  com fallback para leitura da tabela DOM.
- Sanitiza logs de debug para nunca gravar senhas, tokens ou e-mails em arquivos locais.
"""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import urlparse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import (
    Central,
    FitaBordaAplicada,
    Material,
    Modulo,
    Peca,
    Projeto,
    TipoMaterial,
    TipoProjeto,
)
from .hellomob_parser import descompactar_hellomob_zip, parsear_projeto_hellomob
from .storage import DEFAULT_DATA_DIR, gerar_planilha_tsv_cortecloud

logger = logging.getLogger(__name__)

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "selectors.json"

_CHAVES_SENSIVEIS = {
    "password",
    "passwd",
    "senha",
    "auth_token",
    "authentication_token",
    "access_token",
    "refresh_token",
    "token",
    "id_token",
    "firebase_token",
    "authorization",
    "cookie",
    "set-cookie",
    "email",
    "cpf",
    "cnpj",
}


def sanitizar_dados_debug(obj: Any) -> Any:
    """Remove/mascara campos sensíveis antes de salvar logs de debug em disco."""
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            k_low = str(k).lower()
            if k_low in _CHAVES_SENSIVEIS or any(t in k_low for t in ("password", "auth_token", "access_token", "refresh_token", "secret")):
                out[k] = "***REDACTED***"
            else:
                out[k] = sanitizar_dados_debug(v)
        return out
    if isinstance(obj, list):
        return [sanitizar_dados_debug(item) for item in obj]
    return obj


def _eh_vinculo_pendente(item: Dict[str, Any]) -> bool:
    for campo in ("pending", "vinculo_pendente", "is_pending", "awaiting_approval"):
        val = item.get(campo)
        if val is True or val == 1:
            return True
        if val is False or val == 0:
            return False
    for campo in ("approved", "accepted", "vinculo_aceito", "authorized"):
        if item.get(campo) is False:
            return True
    status = str(
        item.get("link_status")
        or item.get("status_vinculo")
        or item.get("relationship_status")
        or item.get("bond_status")
        or item.get("status")
        or ""
    ).lower()
    return any(p in status for p in ("pend", "aguard", "wait", "solicit", "requested", "pendente"))


def _classificar_tipo_projeto(item: Dict[str, Any]) -> str:
    # Campos explícitos reais da API api-servicos-carpenter/services/list
    if item.get("moduli_generation") is True or item.get("created_on_hellomob_web") is True:
        return TipoProjeto.MODULOS.value
    if item.get("is_strip") is True:
        return TipoProjeto.TIRAS.value

    texto = " ".join(
        str(item.get(k) or "")
        for k in ("modality", "modalidade", "service_type", "type", "tipo", "category", "categoria", "name", "title", "description")
    ).lower()
    if item.get("modules") or item.get("modulos") or item.get("has_modules") or "modul" in texto or "módul" in texto or "3d" in texto:
        return TipoProjeto.MODULOS.value
    if "tira" in texto or "strip" in texto or "full" in texto:
        return TipoProjeto.TIRAS.value
    if "complet" in texto or "rapid" in texto or "quick" in texto or item.get("parts") or item.get("pecas"):
        return TipoProjeto.COMPLETO.value
    return TipoProjeto.OUTRO.value


def _rotulo_status_servico(status_raw: Any) -> str:
    mapa = {
        4: "Aguardando autorização",
        12: "Arquivado",
        20: "Projetando",
    }
    try:
        codigo = int(status_raw)
        if codigo in mapa:
            return mapa[codigo]
    except Exception:
        pass
    return str(status_raw or "")


def _parse_float_seguro(valor: str) -> float:
    txt = str(valor or "").strip().replace(" ", "")
    if not txt:
        return 0.0
    # Trata separadores BR ("1.234,5") e EN ("197.0")
    if "," in txt and "." in txt:
        if txt.rfind(",") > txt.rfind("."):
            txt = txt.replace(".", "").replace(",", ".")
        else:
            txt = txt.replace(",", "")
    elif "," in txt:
        txt = txt.replace(",", ".")
    m = re.search(r"-?\d+(?:\.\d+)?", txt)
    return float(m.group(0)) if m else 0.0


def parsear_centrais_api(payload: Any, source_url: str = "") -> List[Central]:
    """Extrai centrais a partir do payload real de api-servicos-carpenter/users/companies."""
    itens = payload if isinstance(payload, list) else (
        payload.get("data") or payload.get("companies") or payload.get("items") or []
        if isinstance(payload, dict)
        else []
    )
    if not isinstance(itens, list):
        return []

    centrais: List[Central] = []
    for item in itens:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or item.get("company_id") or "")
        nome = str(item.get("name") or item.get("nome") or item.get("trade_name") or "").strip()
        if not cid or not nome:
            continue
        pendente = _eh_vinculo_pendente(item)
        uf = str(item.get("uf") or "").strip()
        cidade = str(item.get("city") or item.get("cidade") or "").strip()
        cidade_completa = f"{cidade} - {uf}" if cidade and uf else (cidade or uf)
        centrais.append(
            Central(
                id=cid,
                nome=nome,
                cidade=cidade_completa,
                vinculo_pendente=pendente,
                status_vinculo="pendente" if pendente else "aceito",
                metadata={
                    "source_url": source_url,
                    "active": item.get("active", True),
                    "allowed_3d": item.get("allowed_3d"),
                    "allowed_to_order": item.get("allowed_to_order"),
                    "allowed_hellomob_web": item.get("allowed_hellomob_web"),
                    "phone": item.get("phone"),
                },
            )
        )
    return centrais


def parsear_servicos_api(payload: Any, incluir_arquivados: bool = False) -> List[Dict[str, Any]]:
    """Extrai serviços a partir do payload real de api-servicos-carpenter/services/list."""
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        itens = payload["data"]
    elif isinstance(payload, list):
        itens = payload
    else:
        return []

    servicos: List[Dict[str, Any]] = []
    for item in itens:
        if not isinstance(item, dict):
            continue
        sid = item.get("service") or item.get("id") or item.get("service_id") or item.get("plan_id")
        if sid is None or str(sid).strip() == "":
            continue
        arquivado = bool(item.get("archived_by_carpenter")) or str(item.get("status")) == "12"
        if arquivado and not incluir_arquivados:
            continue

        cliente = str(item.get("client") or item.get("client_name") or item.get("cliente") or "").strip()
        tipo = _classificar_tipo_projeto(item)
        servicos.append(
            {
                "id": str(sid),
                "titulo": cliente or f"Serviço {sid}",
                "cliente": cliente,
                "tipo": tipo,
                "central_id": str(item.get("company_id") or ""),
                "central_nome": str(item.get("company") or "").strip(),
                "status": _rotulo_status_servico(item.get("status")),
                "status_codigo": item.get("status"),
                "arquivado": arquivado,
                "moduli_generation": bool(item.get("moduli_generation")),
                "created_on_hellomob_web": bool(item.get("created_on_hellomob_web")),
                "is_strip": bool(item.get("is_strip")),
                "default_unit": str(item.get("default_unit") or "mm"),
                "observation": item.get("observation") or "",
                "read_only": bool(item.get("read_only")),
                "raw": item,
            }
        )
    return servicos


def parsear_linha_tabela_servicos(texto_colunas: List[str]) -> Optional[Dict[str, str]]:
    """
    Fallback DOM para a tabela 'Meus serviços' (marceneiro.cortecloud.com.br/#/plans):
    Colunas esperadas: [# Serviço, Cliente, Modalidade, Central, Status]
    """
    cols = [re.sub(r"\s+", " ", c).strip() for c in texto_colunas]
    if len(cols) < 4:
        return None
    m_id = re.search(r"\b(\d{4,})\b", cols[0])
    if not m_id:
        return None
    pid = m_id.group(1)
    cliente = cols[1]
    modalidade_txt = cols[2]
    central_nome = cols[3]
    status = cols[4] if len(cols) >= 5 else ""

    tipo = _classificar_tipo_projeto({"modalidade": modalidade_txt})
    return {
        "id": pid,
        "titulo": cliente or f"Serviço {pid}",
        "cliente": cliente,
        "modalidade_texto": modalidade_txt,
        "tipo": tipo,
        "central_nome": central_nome,
        "status": status,
        "central_id": "",
    }


def _slug_material(nome: str, prefixo: str) -> str:
    limpo = re.sub(r"[^a-zA-Z0-9]+", "_", nome.strip().lower()).strip("_")
    return f"{prefixo}_{limpo[:48]}" if limpo else prefixo


def parsear_tabela_pecas_dom(linhas: List[Dict[str, Any]]) -> Tuple[List[Peca], Dict[str, Material]]:
    """
    Converte linhas extraídas da tabela 'Lista de peças' em #/plans/{id}/view:
    Colunas esperadas:
      0: índice, 1: Função da peça, 2: Qtde., 3: Cliente, 4: Chapa,
      5: C, 6: L, 7: Girar, 8: Fita, 9: C1, 10: C2, 11: L1, 12: L2, 13: Usinar
    (Também aceita variação sem coluna de índice no começo.)
    """
    pecas: List[Peca] = []
    materiais: Dict[str, Material] = {}

    for idx, linha in enumerate(linhas, start=1):
        cols = [re.sub(r"\s+", " ", str(c or "")).strip() for c in (linha.get("cols") or [])]
        checks = list(linha.get("checks") or [])
        if len(cols) < 7:
            continue

        # Detecta se a primeira coluna é apenas um número sequencial ("1", "2", ...)
        offset = 1 if (len(cols) >= 10 and re.fullmatch(r"\d+", cols[0])) else 0
        if len(cols) < offset + 7:
            continue

        funcao = cols[offset]
        qtde_str = cols[offset + 1]
        # pula coluna cliente (offset + 2) quando há 9+ colunas
        chapa_nome = cols[offset + 3] if len(cols) > offset + 3 else ""
        comp_str = cols[offset + 4] if len(cols) > offset + 4 else "0"
        larg_str = cols[offset + 5] if len(cols) > offset + 5 else "0"
        fita_nome = cols[offset + 7] if len(cols) > offset + 7 else ""

        comp = _parse_float_seguro(comp_str)
        larg = _parse_float_seguro(larg_str)
        if comp <= 0 and larg <= 0:
            continue

        qtde = max(1, int(_parse_float_seguro(qtde_str) or 1))

        chapa_id = ""
        if chapa_nome:
            chapa_id = _slug_material(chapa_nome, "CHAPA")
            if chapa_id not in materiais:
                m_esp = re.search(r"(\d+(?:[.,]\d+)?)\s*mm", chapa_nome, flags=re.IGNORECASE)
                esp = float(m_esp.group(1).replace(",", ".")) if m_esp else None
                materiais[chapa_id] = Material(
                    id=chapa_id,
                    codigo="",
                    nome=chapa_nome,
                    tipo=TipoMaterial.CHAPA,
                    espessura_mm=esp,
                )

        fita_id: Optional[str] = None
        if fita_nome and fita_nome not in ("-", "—"):
            fita_id = _slug_material(fita_nome, "FITA")
            if fita_id not in materiais:
                m_fita_esp = re.search(r"(\d+(?:[.,]\d+)?)\s*[xX×]\s*\d+(?:[.,]\d+)?\s*mm", fita_nome, flags=re.IGNORECASE)
                if not m_fita_esp:
                    m_fita_esp = re.search(r"(\d+(?:[.,]\d+)?)\s*mm", fita_nome, flags=re.IGNORECASE)
                esp_fita = float(m_fita_esp.group(1).replace(",", ".")) if m_fita_esp else None
                materiais[fita_id] = Material(
                    id=fita_id,
                    codigo="",
                    nome=fita_nome,
                    tipo=TipoMaterial.FITA,
                    espessura_mm=esp_fita,
                )

        # Flags de checkboxes/ícones de borda (Girar, C1, C2, L1, L2, Usinar)
        c1_ativo = checks[offset + 8] if len(checks) > offset + 8 else False
        c2_ativo = checks[offset + 9] if len(checks) > offset + 9 else False
        l1_ativo = checks[offset + 10] if len(checks) > offset + 10 else False
        l2_ativo = checks[offset + 11] if len(checks) > offset + 11 else False
        girar_ativo = checks[offset + 6] if len(checks) > offset + 6 else True

        fitas = FitaBordaAplicada(
            c1_material_id=fita_id if (fita_id and c1_ativo) else None,
            c2_material_id=fita_id if (fita_id and c2_ativo) else None,
            l1_material_id=fita_id if (fita_id and l1_ativo) else None,
            l2_material_id=fita_id if (fita_id and l2_ativo) else None,
        )

        pecas.append(
            Peca(
                id=f"P{idx}",
                quantidade=qtde,
                comprimento_mm=comp,
                largura_mm=larg,
                material_id=chapa_id,
                funcao=funcao,
                fitas=fitas,
            )
        )

    return pecas, materiais


def _formatar_numero_curto(valor: Any) -> str:
    try:
        num = float(str(valor).replace(",", "."))
        if num.is_integer():
            return str(int(num))
        return f"{num:g}"
    except Exception:
        return str(valor or "").strip()


def _montar_nome_fita_api(item: Dict[str, Any]) -> str:
    custom = str(item.get("customName") or item.get("custom_name") or "").strip()
    if custom:
        return custom
    partes = ["Fita"]
    esp = item.get("thickness") or item.get("espessura")
    larg = item.get("width") or item.get("largura")
    if esp is not None and larg is not None:
        partes.append(f"{_formatar_numero_curto(esp)} x {_formatar_numero_curto(larg)} mm")
    elif esp is not None:
        partes.append(f"{_formatar_numero_curto(esp)} mm")
    elif larg is not None:
        partes.append(f"{_formatar_numero_curto(larg)} mm")
    for chave in ("color", "cor", "finishing", "acabamento", "brand", "manufacturer", "fabricante"):
        val = str(item.get(chave) or "").strip()
        if val:
            partes.append(val)
    return " ".join(partes).strip()


def _montar_nome_chapa_api(item: Dict[str, Any]) -> str:
    nome = str(
        item.get("name")
        or item.get("description")
        or item.get("shortDescription")
        or item.get("nome")
        or item.get("descricao")
        or item.get("title")
        or ""
    ).strip()
    if nome:
        return nome
    partes = []
    for chave in ("kind", "color", "finishing", "brand"):
        val = str(item.get(chave) or "").strip()
        if val:
            partes.append(val)
    esp = item.get("thickness") or item.get("espessura")
    if esp is not None:
        partes.append(f"{_formatar_numero_curto(esp)} mm")
    return " ".join(partes).strip()


def parsear_materiais_api(payload: Any, url_low: str = "") -> List[Material]:
    """Converte payloads de /api/core/boards e /api/core/edges em lista de Material."""
    itens = payload if isinstance(payload, list) else (
        payload.get("data")
        or payload.get("items")
        or payload.get("boards")
        or payload.get("edges")
        or payload.get("materials")
        or []
        if isinstance(payload, dict) else []
    )
    if not isinstance(itens, list):
        return []

    resultado: List[Material] = []
    for item in itens:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or item.get("material_id") or item.get("code") or "").strip()
        if not mid:
            continue

        tipo_str = str(item.get("type") or item.get("kind") or item.get("category") or "").lower()
        eh_fita = (
            any(k in tipo_str for k in ("fita", "tape", "edge"))
            or any(k in url_low for k in ("/edges/", "/edge", "edges", "fita", "tape"))
        )
        eh_comp = (
            any(k in tipo_str for k in ("comp", "hardware", "dobrad", "ferrag"))
            or any(k in url_low for k in ("component", "hardware"))
        )
        if eh_fita:
            tipo = TipoMaterial.FITA
            nome = str(
                item.get("name") or item.get("description") or item.get("nome") or item.get("descricao") or item.get("title") or ""
            ).strip() or _montar_nome_fita_api(item)
        elif eh_comp:
            tipo = TipoMaterial.COMPONENTE
            nome = _montar_nome_chapa_api(item)
        else:
            tipo = TipoMaterial.CHAPA
            nome = _montar_nome_chapa_api(item)
            if nome.lower().startswith("fita "):
                tipo = TipoMaterial.FITA

        if not nome:
            continue

        esp = item.get("thickness") or item.get("espessura")
        esp_val = None
        if esp is not None:
            try:
                esp_val = float(str(esp).replace(",", "."))
            except Exception:
                esp_val = None
        elif tipo == TipoMaterial.FITA:
            m_e = re.search(r"(\d+(?:[.,]\d+)?)\s*[xX×]\s*\d+(?:[.,]\d+)?\s*mm", nome, flags=re.IGNORECASE)
            if m_e:
                esp_val = float(m_e.group(1).replace(",", "."))
        else:
            m_e = re.search(r"(\d+(?:[.,]\d+)?)\s*mm", nome, flags=re.IGNORECASE)
            if m_e:
                esp_val = float(m_e.group(1).replace(",", "."))

        codigo = str(
            item.get("code")
            or item.get("internal_code")
            or item.get("internalCode")
            or item.get("internalCodes")
            or ""
        ).strip()
        acabamento = str(item.get("finishing") or item.get("acabamento") or "").strip()
        ativo = (
            bool(item.get("active", True))
            and not bool(item.get("disabled", False))
            and not bool(item.get("obsolete", False))
        )

        estoque_raw = item.get("stock")
        preco_raw = item.get("price")
        try:
            estoque = float(estoque_raw) if estoque_raw is not None else None
        except Exception:
            estoque = None
        try:
            preco = float(preco_raw) if preco_raw is not None else None
        except Exception:
            preco = None

        meta_visual: Dict[str, Any] = {}
        for k in ("image", "image_url", "imageUrl", "thumbnail", "thumb", "photo", "preview", "texture_url", "textureUrl"):
            val = item.get(k)
            if isinstance(val, str) and val.strip():
                meta_visual["imagem_url"] = val.strip()
                break
        for k in ("hex", "hex_color", "hexColor", "color_hex", "colorHex", "cor_hex"):
            val = item.get(k)
            if isinstance(val, str) and val.strip():
                meta_visual["cor_hex"] = val.strip()
                break
        for k in ("textureFileName", "texture_file_name", "texture", "textura", "pattern"):
            val = item.get(k)
            if isinstance(val, str) and val.strip():
                meta_visual.setdefault("textura", val.strip())
                break
        for k in ("color", "cor"):
            val = item.get(k)
            if isinstance(val, str) and val.strip():
                meta_visual.setdefault("cor", val.strip())
                break

        resultado.append(
            Material(
                id=mid,
                codigo=codigo,
                nome=nome,
                tipo=tipo,
                fabricante=str(item.get("brand") or item.get("manufacturer") or item.get("fabricante") or "").strip(),
                espessura_mm=esp_val,
                acabamento=acabamento,
                ativo=ativo,
                estoque=estoque,
                preco_unitario=preco,
                metadata=meta_visual,
            )
        )
    return resultado


class CorteCloudClient:
    def __init__(
        self,
        headless: bool = False,
        debug: bool = False,
        selectors_path: Optional[Path] = None,
    ):
        self.headless = headless
        self.debug = debug
        self.selectors_path = selectors_path or CONFIG_PATH
        self.config = self._carregar_config()

        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._captured_responses: List[Dict[str, Any]] = []
        self._captured_module_requests: List[Dict[str, Any]] = []
        self._auth_token: str = ""
        self._auth_headers: Dict[str, str] = {}
        self._auth_headers_by_host: Dict[str, Dict[str, str]] = {}

    def _carregar_config(self) -> Dict[str, Any]:
        with self.selectors_path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def _url_ignorada(self, url: str) -> bool:
        url_low = url.lower()
        ignoradas = self.config.get("api_patterns", {}).get("ignore_debug", [])
        return any(p.lower() in url_low for p in ignoradas)

    def iniciar(self) -> None:
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=self.headless)
        self._context = self._browser.new_context(viewport={"width": 1366, "height": 840})
        self._page = self._context.new_page()
        # Ouve TODAS as abas, popups e iframes abertos pelo navegador (ex.: editor HelloMob em nova aba)
        self._context.on("response", self._interceptar_resposta)
        self._context.on("request", self._interceptar_requisicao_modulo)

    def fechar(self) -> None:
        if self.debug:
            self.salvar_debug()
        if self._browser:
            self._browser.close()
        if self._playwright:
            self._playwright.stop()

    def salvar_debug(self) -> None:
        DEFAULT_DATA_DIR.mkdir(parents=True, exist_ok=True)
        if self._captured_responses:
            debug_file = DEFAULT_DATA_DIR / "network_debug.json"
            filtradas = [r for r in self._captured_responses if not self._url_ignorada(r.get("url", ""))]
            sanitizadas = sanitizar_dados_debug(filtradas[-200:])
            with debug_file.open("w", encoding="utf-8") as f:
                json.dump(sanitizadas, f, ensure_ascii=False, indent=2)
        if self._captured_module_requests:
            trace_file = DEFAULT_DATA_DIR / "modules_trace.json"
            sanitizadas_req = sanitizar_dados_debug(self._captured_module_requests[-120:])
            with trace_file.open("w", encoding="utf-8") as f:
                json.dump(sanitizadas_req, f, ensure_ascii=False, indent=2)

    def total_respostas_capturadas(self) -> int:
        return len(self._captured_responses)

    def url_atual(self) -> str:
        return self._page.url if self._page else ""

    def _interceptar_resposta(self, response: Any) -> None:
        try:
            url = response.url
            if self._url_ignorada(url):
                return
            ctype = response.headers.get("content-type", "")
            if "application/json" not in ctype.lower():
                return
            if response.status not in (200, 201):
                return
            payload = response.json()
            if isinstance(payload, dict) and payload.get("auth_token"):
                self._auth_token = str(payload["auth_token"]).strip()
            self._captured_responses.append({"method": response.request.method, "status": response.status, "url": url, "data": payload})
        except Exception:
            pass

    def _interceptar_requisicao_modulo(self, request: Any) -> None:
        try:
            hdrs = request.headers or {}
            url_hdr = str(request.url or "").lower()
            if "cortecloud.com.br" in url_hdr:
                host = (urlparse(str(request.url or "")).hostname or "").lower()
                bucket = self._auth_headers_by_host.setdefault(host, {}) if host else self._auth_headers
                for hk in ("authorization", "x-dreamfactory-session-token", "x-dreamfactory-api-key", "x-api-key", "x-auth-token", "x-access-token"):
                    val = hdrs.get(hk)
                    if val and len(str(val)) > 10:
                        bucket[hk] = str(val)
                        self._auth_headers.setdefault(hk, str(val))
            if request.method not in ("POST", "PUT", "PATCH"):
                return
            url = request.url
            url_low = url.lower()
            # Nunca registra chamadas de autenticação/login/analytics no trace de módulos
            if self._url_ignorada(url) or any(p in url_low for p in ("/session", "/login", "/auth", "posthog", "youtube", "analytics.google.com")):
                return
            ruido = (
                "posthog", "google-analytics", "analytics.google.com", "googletagmanager",
                "doubleclick", "facebook", "youtube", "hotjar", "intercom", "sentry", "clarity",
                "fonts.googleapis", "gstatic",
            )
            if any(r in url_low for r in ruido):
                return
            post_data_ok = True
            post_data = None
            try:
                post_data = request.post_data
            except Exception:
                post_data = None
            if not post_data:
                buf = None
                try:
                    buf = request.post_data_buffer
                except Exception:
                    buf = None
                body: Any = f"<binary/empty {len(buf)} bytes>" if buf else "<empty>"
            else:
                try:
                    body = json.loads(post_data)
                except Exception:
                    body = post_data[:2000] if isinstance(post_data, str) and len(post_data) > 2000 else post_data
            self._captured_module_requests.append({"method": request.method, "url": url, "body": body})
        except Exception:
            pass

    def _preencher_primeiro_disponivel(self, seletores: List[str], valor: str, timeout: int = 4000) -> bool:
        assert self._page is not None
        for sel in seletores:
            try:
                loc = self._page.locator(sel).first
                if loc.is_visible(timeout=timeout):
                    loc.fill(valor)
                    return True
            except Exception:
                continue
        return False

    def _clicar_primeiro_disponivel(self, seletores: List[str], timeout: int = 2500) -> bool:
        assert self._page is not None
        for sel in seletores:
            try:
                loc = self._page.locator(sel).first
                if loc.is_visible(timeout=timeout):
                    loc.click()
                    return True
            except Exception:
                continue
        return False

    def _fechar_modais_conhecidos(self, max_tentativas: int = 6) -> int:
        """Fecha popups como 'Modifique seu Plano de Corte como desejar' e 'Quase produzindo...'."""
        if not self._page:
            return 0
        seletores = self.config.get("modals", {}).get("dismiss_buttons", [])
        fechados = 0
        for _ in range(max_tentativas):
            clicou = False
            # 1) Busca direta via JS partindo do texto do modal (funciona mesmo sem role="dialog"/.modal)
            try:
                clicou = bool(
                    self._page.evaluate(
                        """() => {
                            const textosAlvo = [
                                'modifique seu plano de corte',
                                'nosso otimizador ficou mais personalizado',
                                'quase produzindo',
                                'não mostrar novamente',
                                'nao mostrar novamente',
                            ];

                            const visivel = (el) => {
                                if (!el || !el.getBoundingClientRect) return false;
                                const st = window.getComputedStyle(el);
                                if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                                const r = el.getBoundingClientRect();
                                return r.width > 0 && r.height > 0;
                            };

                            // Coleta containers candidatos (modais conhecidos + ancestrais do texto-alvo)
                            const candidatos = new Set(Array.from(document.querySelectorAll(
                                '[role="dialog"], .modal, .modal-dialog, .v-dialog, .ant-modal, div[class*="modal" i], div[class*="dialog" i], div[class*="popup" i], div[class*="overlay" i], div[class*="tutorial" i], div[class*="onboarding" i]'
                            )));

                            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT);
                            let node = walker.nextNode();
                            while (node) {
                                const t = (node.textContent || '').toLowerCase();
                                if (t.length < 1500 && textosAlvo.some(x => t.includes(x))) {
                                    let p = node;
                                    for (let i = 0; i < 6 && p && p !== document.body; i++) {
                                        const r = p.getBoundingClientRect();
                                        if (r.width >= 260 && r.height >= 160 && r.width < window.innerWidth * 0.98) {
                                            candidatos.add(p);
                                        }
                                        p = p.parentElement;
                                    }
                                }
                                node = walker.nextNode();
                            }

                            const marcarNaoMostrar = (container) => {
                                const inputs = Array.from(container.querySelectorAll('input[type="checkbox"]'));
                                for (const inp of inputs) {
                                    const labelTxt = (
                                        (inp.parentElement && inp.parentElement.innerText) ||
                                        (inp.closest('label') && inp.closest('label').innerText) ||
                                        ''
                                    ).toLowerCase();
                                    if (labelTxt.includes('mostrar novamente') && !inp.checked) {
                                        inp.click();
                                    }
                                }
                            };

                            const tentarFechar = (container) => {
                                const cRect = container.getBoundingClientRect();
                                const botoes = Array.from(container.querySelectorAll('button, [role="button"], span, i, a, svg, div'));
                                // a) Primeiro tenta ícone/botão explícito de fechar/×
                                for (const b of botoes) {
                                    if (!visivel(b)) continue;
                                    const t = (b.innerText || b.textContent || '').trim().toLowerCase();
                                    const cls = String((b.className && b.className.baseVal) ? b.className.baseVal : (b.className || '')).toLowerCase();
                                    const aria = String(b.getAttribute('aria-label') || '').toLowerCase();
                                    const title = String(b.getAttribute('title') || '').toLowerCase();
                                    const r = b.getBoundingClientRect();
                                    const ehPequeno = r.width <= 64 && r.height <= 64;
                                    if (
                                        ehPequeno && (
                                            t === '×' || t === '✕' || t === '✖' || t === 'x' || t === '&times;' ||
                                            cls.includes('close') || cls.includes('fechar') ||
                                            cls.includes('fa-times') || cls.includes('mdi-close') || cls.includes('dismiss') ||
                                            aria.includes('close') || aria.includes('fechar') ||
                                            title.includes('close') || title.includes('fechar')
                                        )
                                    ) {
                                        b.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true}));
                                        return true;
                                    }
                                }
                                // b) Fallback geométrico: elemento clicável no canto superior direito do modal
                                for (const b of Array.from(container.querySelectorAll('button, [role="button"], a, span, i, svg'))) {
                                    if (!visivel(b)) continue;
                                    const r = b.getBoundingClientRect();
                                    if (
                                        r.width >= 10 && r.width <= 48 &&
                                        r.height >= 10 && r.height <= 48 &&
                                        r.right >= cRect.right - 56 &&
                                        r.top <= cRect.top + 56
                                    ) {
                                        b.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true}));
                                        return true;
                                    }
                                }
                                // c) Fallback por texto de botão
                                for (const b of Array.from(container.querySelectorAll('button, [role="button"], a'))) {
                                    if (!visivel(b)) continue;
                                    const t = (b.innerText || '').trim().toLowerCase();
                                    if (t === 'detalhes do pedido' || t === 'fechar' || t === 'entendi' || t === 'pular') {
                                        b.click();
                                        return true;
                                    }
                                }
                                return false;
                            };

                            for (const modal of candidatos) {
                                if (!visivel(modal)) continue;
                                const txt = (modal.innerText || '').toLowerCase();
                                if (!textosAlvo.some(t => txt.includes(t)) && !modal.getAttribute('role')) continue;
                                marcarNaoMostrar(modal);
                                if (tentarFechar(modal)) {
                                    return true;
                                }
                            }
                            return false;
                        }"""
                    )
                )
            except Exception:
                clicou = False

            if not clicou:
                clicou = self._clicar_primeiro_disponivel(seletores, timeout=800)

            if not clicou:
                try:
                    self._page.keyboard.press("Escape")
                except Exception:
                    pass
                break

            fechados += 1
            self._page.wait_for_timeout(500)
        return fechados

    def aguardar_tabela_servicos(self, timeout_ms: int = 12000) -> bool:
        """Aguarda a SPA do CorteCloud renderizar a lista de 'Meus serviços'."""
        if not self._page:
            return False
        try:
            self._page.wait_for_selector("table tbody tr, tr td", timeout=timeout_ms)
            self._page.wait_for_timeout(700)
            return True
        except Exception:
            return False

    def login(self, email: str = "", senha: str = "", timeout_manual_seg: int = 180) -> bool:
        assert self._page is not None
        self._page.goto(self.config["urls"]["login"], wait_until="domcontentloaded")

        if email and senha:
            self._preencher_primeiro_disponivel(self.config["login"]["email_input"], email)
            self._preencher_primeiro_disponivel(self.config["login"]["password_input"], senha)
            self._clicar_primeiro_disponivel(self.config["login"]["submit_button"])

        indicadores = self.config["login"]["logged_in_indicators"]
        passo_ms = 1200
        tentativas = max(1, (timeout_manual_seg * 1000) // passo_ms)
        logado = False
        for _ in range(tentativas):
            if "marceneiro.cortecloud.com.br" in (self._page.url or ""):
                logado = True
                break
            for sel in indicadores:
                try:
                    if self._page.locator(sel).first.is_visible(timeout=250):
                        logado = True
                        break
                except Exception:
                    continue
            if logado:
                break
            self._page.wait_for_timeout(passo_ms)

        if logado:
            try:
                self._page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
            self.aguardar_tabela_servicos(timeout_ms=10000)
            # Pequena espera extra para capturar /users/companies e /services/list
            self._page.wait_for_timeout(600)
        return logado

    def _buscar_no_cache_rede(self, palavras_chave: List[str]) -> List[Dict[str, Any]]:
        resultados = []
        for entry in reversed(self._captured_responses):
            url_low = entry["url"].lower()
            if any(pk.lower() in url_low for pk in palavras_chave):
                resultados.append(entry)
        return resultados

    def listar_centrais(self, incluir_pendentes: bool = False) -> List[Central]:
        encontradas: Dict[str, Central] = {}

        # 1) Prioriza endpoint oficial api-servicos-carpenter/users/companies
        exact_patterns = self.config.get("api_patterns", {}).get("centrals_exact", ["api-servicos-carpenter/users/companies"])
        for entry in self._buscar_no_cache_rede(exact_patterns):
            for c in parsear_centrais_api(entry["data"], source_url=entry["url"]):
                encontradas[c.id] = c

        # 2) Fallback caso o endpoint mude no futuro (ignorando vw_companies_with_skills)
        if not encontradas:
            for entry in self._buscar_no_cache_rede(self.config.get("api_patterns", {}).get("centrals", [])):
                if self._url_ignorada(entry["url"]):
                    continue
                for c in parsear_centrais_api(entry["data"], source_url=entry["url"]):
                    encontradas.setdefault(c.id, c)

        lista = list(encontradas.values())
        if not incluir_pendentes:
            return [c for c in lista if not c.vinculo_pendente]
        return lista

    def _extrair_projetos_do_dom(self) -> List[Dict[str, Any]]:
        if not self._page:
            return []
        try:
            linhas = self._page.evaluate(
                """() => {
                    const out = [];
                    const trs = document.querySelectorAll('table tbody tr, tr');
                    for (const tr of trs) {
                        const tds = tr.querySelectorAll('td');
                        if (tds.length >= 4) {
                            out.push(Array.from(tds).map(td => (td.innerText || td.textContent || '').trim()));
                        }
                    }
                    return out;
                }"""
            )
        except Exception as exc:
            logger.warning("Falha ao ler tabela DOM: %s", exc)
            return []

        projetos = []
        for cols in linhas or []:
            parsed = parsear_linha_tabela_servicos(cols)
            if parsed:
                projetos.append(parsed)
        return projetos

    def listar_projetos(self, incluir_arquivados: bool = False) -> List[Dict[str, Any]]:
        projetos: Dict[str, Dict[str, Any]] = {}

        # 1) Prioriza endpoint oficial api-servicos-carpenter/services/list
        exact_patterns = self.config.get("api_patterns", {}).get("services_exact", ["api-servicos-carpenter/services/list"])
        for entry in self._buscar_no_cache_rede(exact_patterns):
            for srv in parsear_servicos_api(entry["data"], incluir_arquivados=incluir_arquivados):
                projetos[srv["id"]] = srv

        # 2) Fallback / complemento via DOM da tabela "Meus serviços"
        if not projetos and self._page and "plans" in (self._page.url or ""):
            self.aguardar_tabela_servicos(timeout_ms=6000)

        for p in self._extrair_projetos_do_dom():
            if p["id"] not in projetos:
                projetos[p["id"]] = p

        return list(projetos.values())

    def _montar_headers_para_url(self, url: str) -> List[Dict[str, str]]:
        """Monta combinações seguras de headers por host (evita enviar token errado/não-JWT)."""
        host = (urlparse(url).hostname or "").lower()
        host_hdrs = dict(self._auth_headers_by_host.get(host) or {})
        combinacoes: List[Dict[str, str]] = []

        if host_hdrs:
            h1 = dict(host_hdrs)
            h1.setdefault("Accept", "application/json")
            combinacoes.append(h1)

        api_key = host_hdrs.get("x-dreamfactory-api-key") or self._auth_headers.get("x-dreamfactory-api-key")
        # Fallback: DreamFactory session token + api key (sem Authorization)
        df_tok = host_hdrs.get("x-dreamfactory-session-token") or self._auth_headers.get("x-dreamfactory-session-token")
        if df_tok or api_key:
            df_h: Dict[str, str] = {"Accept": "application/json"}
            if df_tok:
                df_h["X-DreamFactory-Session-Token"] = df_tok
            if api_key:
                df_h["X-DreamFactory-API-Key"] = api_key
            combinacoes.append(df_h)

        # Fallback: Authorization somente se parecer um JWT válido (3 segmentos)
        auth_tok = host_hdrs.get("authorization") or self._auth_headers.get("authorization") or ""
        if not auth_tok and self._auth_token:
            cand = self._auth_token.strip()
            raw_tok = cand[7:].strip() if cand.lower().startswith("bearer ") else cand
            if raw_tok.count(".") == 2:
                auth_tok = f"Bearer {raw_tok}"
        if auth_tok:
            h_auth: Dict[str, str] = {"Accept": "application/json", "Authorization": auth_tok}
            if api_key:
                h_auth["X-DreamFactory-API-Key"] = api_key
            combinacoes.append(h_auth)

        # Fallback final: headers globais sem Authorization se houver outro token
        if not combinacoes:
            h_glob = {k: v for k, v in self._auth_headers.items() if k.lower() != "authorization"}
            h_glob.setdefault("Accept", "application/json")
            combinacoes.append(h_glob)

        # Remove duplicatas preservando ordem
        unicos: List[Dict[str, str]] = []
        vistos = set()
        for h in combinacoes:
            chave = tuple(sorted((k.lower(), v) for k, v in h.items()))
            if chave not in vistos:
                vistos.add(chave)
                unicos.append(h)
        return unicos

    def _buscar_catalogo_remoto(self, url: str) -> Optional[Any]:
        """Busca diretamente endpoints da API CorteCloud usando os headers do host correto."""
        if not self._context:
            return None
        combinacoes = self._montar_headers_para_url(url)
        headers = combinacoes[0]
        for idx, hdrs in enumerate(combinacoes):
            try:
                resp = self._context.request.get(url, headers=hdrs, timeout=20000)
                if resp.ok:
                    data = resp.json()
                    self._captured_responses.append({"url": url, "data": data})
                    return data
                detalhe = ""
                try:
                    detalhe = (resp.text() or "")[:300].strip().replace("\n", " ")
                except Exception:
                    pass
                logger.warning("HTTP %s ao buscar %s (tentativa %s/%s) %s", resp.status, url, idx + 1, len(combinacoes), detalhe)
                # Continua para próxima combinação de headers em 400/401/403
                if resp.status not in (400, 401, 403):
                    break
            except Exception as exc:
                logger.warning("Falha ao buscar %s via request.get: %s", url, exc)

        # Fallback via fetch dentro da página (com headers mínimos para evitar HTTP 400 por header extra)
        if self._page:
            headers_min: Dict[str, str] = {"Accept": "application/json"}
            for k, v in headers.items():
                if k.lower() in ("authorization", "x-access-token", "x-auth-token", "x-dreamfactory-session-token", "x-dreamfactory-api-key", "x-api-key"):
                    headers_min[k] = v
            try:
                res = self._page.evaluate(
                    """async ({url, headers}) => {
                        try {
                            const resp = await fetch(url, {method: 'GET', credentials: 'include', headers});
                            if (!resp.ok) {
                                const txt = (await resp.text()).slice(0, 300);
                                return {ok: false, status: resp.status, body: txt};
                            }
                            const data = await resp.json();
                            return {ok: true, data};
                        } catch (err) {
                            return {ok: false, error: String(err)};
                        }
                    }""",
                    {"url": url, "headers": headers_min},
                )
                if isinstance(res, dict) and res.get("ok") and res.get("data") is not None:
                    self._captured_responses.append({"url": url, "data": res["data"]})
                    return res["data"]
                if isinstance(res, dict) and res.get("status"):
                    logger.warning("Fetch HTTP %s ao buscar %s %s", res.get("status"), url, res.get("body", ""))
            except Exception as exc:
                logger.warning("Falha ao buscar catálogo %s via fetch: %s", url, exc)
        return None

    def _url_corresponde_central(self, url_low: str, central_id: str) -> bool:
        cid = str(central_id or "").strip()
        if not cid:
            return False
        return bool(re.search(rf"/companies/{re.escape(cid)}(?:[/?#]|$)", url_low))

    def listar_materiais_central(self, central: Central) -> List[Material]:
        cid = str(central.id or "").strip()
        materiais: Dict[str, Material] = {}

        # 1) Busca diretamente os catálogos oficiais da central de destino (chapas + fitas)
        urls_cfg = self.config.get("urls", {})
        url_boards = urls_cfg.get(
            "company_boards",
            "https://next.cortecloud.com.br/api/core/boards/companies/{company_id}",
        ).format(company_id=cid)
        url_edges = urls_cfg.get(
            "company_edges",
            "https://next.cortecloud.com.br/api/core/edges/companies/{company_id}",
        ).format(company_id=cid)

        ja_tem_boards = any(
            "/boards/companies/" in str(e.get("url") or "").lower()
            and self._url_corresponde_central(str(e.get("url") or "").lower(), cid)
            for e in self._captured_responses
        )
        ja_tem_edges = any(
            "/edges/companies/" in str(e.get("url") or "").lower()
            and self._url_corresponde_central(str(e.get("url") or "").lower(), cid)
            for e in self._captured_responses
        )

        if cid and not ja_tem_boards:
            self._buscar_catalogo_remoto(url_boards)
        if cid and not ja_tem_edges:
            self._buscar_catalogo_remoto(url_edges)

        # 2) Lê SOMENTE respostas pertencentes à central de destino (nunca mistura outra central!)
        payloads = self._buscar_no_cache_rede(self.config["api_patterns"]["materials"])
        for entry in payloads:
            url_low = str(entry.get("url") or "").lower()
            # Ignora respostas de otimização/serviço específico ou de outra central
            if "/optimizations/" in url_low or "/services/" in url_low:
                continue
            if "/companies/" in url_low and not self._url_corresponde_central(url_low, cid):
                continue
            if not self._url_corresponde_central(url_low, cid):
                continue

            for mat in parsear_materiais_api(entry["data"], url_low=url_low):
                chave = f"{mat.tipo.value}:{mat.id}"
                materiais[chave] = mat

        return list(materiais.values())

    def _extrair_pecas_da_pagina_view(self) -> Tuple[List[Peca], Dict[str, Material]]:
        if not self._page:
            return [], {}
        try:
            linhas = self._page.evaluate(
                """() => {
                    const out = [];
                    const tables = document.querySelectorAll('table');
                    for (const table of tables) {
                        const headerText = (table.querySelector('thead')?.innerText || '').toLowerCase();
                        if (!headerText.includes('chapa') && !headerText.includes('função') && !headerText.includes('funcao')) {
                            continue;
                        }
                        const trs = table.querySelectorAll('tbody tr');
                        for (const tr of trs) {
                            const tds = Array.from(tr.querySelectorAll('td'));
                            const cols = tds.map(td => (td.innerText || td.textContent || '').trim());
                            const checks = tds.map(td => {
                                const inp = td.querySelector('input[type="checkbox"]');
                                if (inp) return !!inp.checked;
                                const cls = (td.innerHTML || '').toLowerCase();
                                return cls.includes('fa-check') || cls.includes('checked') || cls.includes('active') || cls.includes('bg-primary');
                            });
                            out.push({ cols, checks });
                        }
                    }
                    return out;
                }"""
            )
            return parsear_tabela_pecas_dom(linhas or [])
        except Exception as exc:
            logger.warning("Falha ao extrair tabela 'Lista de peças': %s", exc)
            return [], {}

    def _buscar_metadados_servico(self, projeto_id: str) -> Dict[str, Any]:
        for srv in self.listar_projetos(incluir_arquivados=True):
            if str(srv.get("id")) == str(projeto_id):
                return srv
        return {}

    def _buscar_detalhe_servico(self, projeto_id: str) -> Dict[str, Any]:
        """Consulta GET /api-servicos-carpenter/services/{id} (cache ou remoto) para obter `hellomob_project`."""
        alvo = f"/services/{projeto_id}"
        for entry in reversed(self._captured_responses):
            url_low = str(entry.get("url") or "").lower()
            if url_low.endswith(alvo) or f"{alvo}?" in url_low:
                payload = entry.get("data")
                if isinstance(payload, dict) and payload.get("hellomob_project"):
                    return payload
        url = self.config.get("urls", {}).get(
            "service_detail",
            "https://api.cortecloud.com.br/api-servicos-carpenter/services/{id}",
        ).format(id=projeto_id)
        data = self._buscar_catalogo_remoto(url)
        if isinstance(data, dict):
            if isinstance(data.get("data"), dict):
                return data["data"]
            return data
        return {}

    @staticmethod
    def _variantes_url_s3(url: str) -> List[str]:
        """Retorna a URL original e, se for path-style S3, a variante virtual-hosted."""
        urls = [url]
        m = re.match(r"^https://s3\.amazonaws\.com/([^/]+)/(.+)$", url)
        if m:
            bucket, key = m.group(1), m.group(2)
            alt = f"https://{bucket}.s3.amazonaws.com/{key}"
            if alt not in urls:
                urls.append(alt)
        return urls

    def _baixar_hellomob_json(self, url: str) -> Tuple[Optional[Dict[str, Any]], str]:
        """Baixa e descompacta em memória o `.json.zip` hospedado em `hellomob_project`."""
        if not url:
            return None, "URL hellomob_project vazia"
        import base64
        import urllib.error
        import urllib.request

        erros: List[str] = []
        headers_limpos = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "application/zip, application/json, */*",
            "Referer": "https://marceneiro.cortecloud.com.br/",
        }
        urls_tentar = self._variantes_url_s3(url)

        # 1) Download HTTP limpo (sem cookies/Authorization da API CorteCloud, que o S3 pode rejeitar com 400)
        for u in urls_tentar:
            try:
                req = urllib.request.Request(u, headers=headers_limpos)
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return descompactar_hellomob_zip(resp.read()), ""
            except urllib.error.HTTPError as exc:
                detalhe = ""
                try:
                    detalhe = exc.read(300).decode("utf-8", errors="ignore").strip().replace("\n", " ")
                except Exception:
                    pass
                msg = f"urllib HTTP {exc.code} ({u})" + (f": {detalhe}" if detalhe else "")
                erros.append(msg)
                logger.warning("Falha ao baixar hellomob_project: %s", msg)
            except Exception as exc:
                erros.append(f"urllib ({u}): {exc}")
                logger.warning("Falha ao baixar hellomob_project via urllib (%s): %s", u, exc)

        # 2) Fallback via Playwright request context (sem Authorization)
        if self._context:
            for u in urls_tentar:
                try:
                    resp = self._context.request.get(u, headers=headers_limpos, timeout=30000)
                    if resp.ok:
                        return descompactar_hellomob_zip(resp.body()), ""
                    detalhe = ""
                    try:
                        detalhe = (resp.text() or "")[:300].strip().replace("\n", " ")
                    except Exception:
                        pass
                    msg = f"playwright HTTP {resp.status} ({u})" + (f": {detalhe}" if detalhe else "")
                    erros.append(msg)
                    logger.warning("HTTP %s ao baixar hellomob_project %s %s", resp.status, u, detalhe)
                except Exception as exc:
                    erros.append(f"playwright ({u}): {exc}")
                    logger.warning("Falha ao baixar hellomob_project via Playwright (%s): %s", u, exc)

        # 3) Fallback via fetch dentro da página logada no Chromium
        if self._page:
            for cred in ("omit", "include"):
                try:
                    res = self._page.evaluate(
                        """async ({url, cred}) => {
                            try {
                                const resp = await fetch(url, {method: 'GET', credentials: cred});
                                if (!resp.ok) {
                                    const txt = (await resp.text()).slice(0, 300);
                                    return {ok: false, status: resp.status, body: txt};
                                }
                                const buf = await resp.arrayBuffer();
                                const bytes = new Uint8Array(buf);
                                let bin = '';
                                for (let i = 0; i < bytes.length; i += 0x8000) {
                                    bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
                                }
                                return {ok: true, b64: btoa(bin)};
                            } catch (err) {
                                return {ok: false, error: String(err)};
                            }
                        }""",
                        {"url": url, "cred": cred},
                    )
                    if isinstance(res, dict) and res.get("ok") and res.get("b64"):
                        return descompactar_hellomob_zip(base64.b64decode(res["b64"])), ""
                    erros.append(f"fetch({cred}): {res}")
                except Exception as exc:
                    erros.append(f"fetch({cred}): {exc}")

        return None, " | ".join(erros)

    def extrair_projeto(
        self,
        projeto_id: str,
        central_origem: Central,
        ao_logar: Optional[Any] = None,
        arquivo_hellomob_local: Optional[str] = None,
    ) -> Projeto:
        def _log(msg: str) -> None:
            if ao_logar:
                ao_logar(msg)

        meta = self._buscar_metadados_servico(projeto_id)
        raw: Dict[str, Any] = dict(meta.get("raw") or {})

        # Caminho rápido e completo: se houver `hellomob_project` (.json.zip), baixa direto sem abrir o navegador na tela view
        _log(f"Consultando detalhes da API do serviço #{projeto_id}...")
        detalhe = self._buscar_detalhe_servico(projeto_id)
        if detalhe:
            raw = {**raw, **detalhe}
        hellomob_data: Optional[Dict[str, Any]] = None
        erro_dl = ""
        if arquivo_hellomob_local:
            try:
                _log(f"Lendo snapshot HelloMob local: {arquivo_hellomob_local}")
                conteudo_local = Path(arquivo_hellomob_local).read_bytes()
                hellomob_data = descompactar_hellomob_zip(conteudo_local)
            except Exception as exc:
                erro_dl = f"arquivo local: {exc}"
                _log(f"Falha ao ler arquivo local HelloMob ({exc}).")
        hellomob_url = str(raw.get("hellomob_project") or "").strip()
        if not hellomob_url and str(projeto_id).isdigit():
            hellomob_url = f"https://s3.amazonaws.com/full.project.hellomob.com.br/{projeto_id}.json.zip"
            _log(f"API sem hellomob_project; tentando URL padrão AWS S3: {hellomob_url}")
        if hellomob_data is None and hellomob_url:
            _log(f"Baixando snapshot HelloMob direto: {hellomob_url}")
            hellomob_data, erro_dl = self._baixar_hellomob_json(hellomob_url)
        if hellomob_data and isinstance(hellomob_data.get("modules"), list):
            catalogo_origem: List[Material] = []
            try:
                _log(f"Carregando catálogo de chapas/fitas da central de origem ({central_origem.nome})...")
                catalogo_origem = self.listar_materiais_central(central_origem)
            except Exception as exc:
                _log(f"Aviso: não foi possível carregar catálogo da origem ({exc}); usando IDs.")
                logger.warning("Não foi possível carregar catálogo da central de origem: %s", exc)
            if self.debug:
                self.salvar_debug()
            projeto = parsear_projeto_hellomob(
                data=hellomob_data,
                projeto_id=str(projeto_id),
                central_origem=central_origem,
                titulo=str(meta.get("titulo") or raw.get("client") or f"Projeto {projeto_id}"),
                cliente_nome=str(meta.get("cliente") or raw.get("client") or ""),
                observacoes=str(raw.get("observation") or raw.get("notes") or ""),
                catalogo_origem=catalogo_origem,
            )
            qtd_total_pecas = sum(p.quantidade for p in projeto.pecas)
            _log(
                f"HelloMob JSON carregado: {len(projeto.modulos)} módulo(s), "
                f"{len(projeto.pecas)} linha(s) ({qtd_total_pecas} peças), "
                f"{len(projeto.materiais)} material(is) ativo(s) (slots ocultar:true ignorados)."
            )
            return projeto

        if self.debug:
            self.salvar_debug()
        if erro_dl:
            raise RuntimeError(
                f"Não foi possível baixar/ler o JSON HelloMob do serviço #{projeto_id}: {erro_dl}\n"
                "Fallback DOM foi desativado para não abrir a tela de edição. "
                "Use o botão 'Usar .json/.zip local' para carregar o arquivo manualmente."
            )
        raise RuntimeError(
            f"O serviço #{projeto_id} não retornou a URL 'hellomob_project' na API.\n"
            "Fallback DOM foi desativado para não abrir a tela de edição. "
            "Use o botão 'Usar .json/.zip local' para carregar o arquivo .json/.json.zip."
        )

    def _headers_api_post(self, url: str, extra: Optional[Dict[str, str]] = None, drop_content_type: bool = False) -> Dict[str, str]:
        combinacoes = self._montar_headers_para_url(url)
        hdrs: Dict[str, str] = {}
        for k, v in (combinacoes[0] if combinacoes else {}).items():
            if drop_content_type and k.lower() == "content-type":
                continue
            hdrs[k] = v
        hdrs.setdefault("Accept", "application/json, text/plain, */*")
        hdrs.setdefault("Origin", "https://marceneiro.cortecloud.com.br")
        hdrs.setdefault("Referer", "https://marceneiro.cortecloud.com.br/")
        if not drop_content_type:
            hdrs.setdefault("Content-Type", "application/json;charset=UTF-8")
        if extra:
            hdrs.update(extra)
        return hdrs

    def criar_servico_hellomob_via_api(
        self,
        projeto: Projeto,
        central_destino: Central,
        ao_logar: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """
        Fluxo completo verificado via HAR (criar.servico.har + salvar.har):
        1) POST /api-servicos-carpenter/moduli/project
        2) Inicializa pastas S3 (?check_exist=1)
        3) Valida materiais gravados contra o catálogo da central de destino
        4) POST /hellomob-full/{id}.json.zip (multipart 'files')
        5) POST /hellomob/service/{id}/clients
        6) POST /db-servicos/_table/services/{id} com X-HTTP-Method: PATCH
        """
        from .hellomob_parser import (
            compactar_hellomob_zip,
            eh_payload_modulo_hellomob,
            montar_json_hellomob_projeto,
            validar_materiais_hellomob_destino,
        )

        def _log(msg: str) -> None:
            if ao_logar:
                ao_logar(msg)

        if not self._context:
            raise RuntimeError("Navegador/sessão não inicializado. Clique em 'Conectar' primeiro.")

        try:
            company_id_int = int(str(central_destino.id).strip())
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"ID de central inválido: {central_destino.id}") from exc

        if not projeto.modulos:
            raise RuntimeError("Este snapshot não possui módulos paramétricos para enviar ao HelloMob.")

        # Valida materiais antes de criar o serviço (evita criar serviço com material inexistente)
        invalidos_total = 0
        try:
            catalogo_dest = self.listar_materiais_central(central_destino)
        except Exception:
            catalogo_dest = []
        if catalogo_dest:
            for mod in projeto.modulos:
                if mod.payload_bruto and eh_payload_modulo_hellomob(mod.payload_bruto):
                    aud = validar_materiais_hellomob_destino(
                        mod.payload_bruto,
                        catalogo_destino=catalogo_dest,
                        central_destino_id=str(company_id_int),
                    )
                    if aud["invalidos"]:
                        invalidos_total += len(aud["invalidos"])
                        ex = ", ".join(f"{it['campo']}={it['id']}" for it in aud["invalidos"][:4])
                        _log(f"Aviso na validação de '{mod.nome}': {len(aud['invalidos'])} ID(s) ausente(s) ({ex}).")
            if invalidos_total == 0:
                _log(f"Validação OK: todos os materiais dos {len(projeto.modulos)} módulo(s) existem em '{central_destino.nome}'.")

        # 1) Cria o serviço vazio na central de destino
        url_create = "https://api.cortecloud.com.br/api-servicos-carpenter/moduli/project"
        _log(f"Criando novo serviço em '{central_destino.nome}' (company_id={company_id_int})...")
        resp_create = self._context.request.post(
            url_create,
            headers=self._headers_api_post(url_create),
            data=json.dumps({"company_id": company_id_int, "created_on_white_label": False}),
            timeout=30000,
        )
        if not resp_create.ok:
            txt = ""
            try:
                txt = resp_create.text()[:300]
            except Exception:
                pass
            raise RuntimeError(f"Falha ao criar serviço (HTTP {resp_create.status}): {txt}")

        created_data = resp_create.json()
        new_id = str(created_data.get("id") or "").strip()
        if not new_id:
            raise RuntimeError(f"API não retornou o ID do novo serviço: {created_data}")
        _log(f"Serviço #{new_id} criado! Preparando upload do projeto...")

        # 2) Inicializa diretórios auxiliares no S3 (check_exist=1)
        for prefix in ("hellomob-hash", "hellomob-snapshot", "hellomob-render", "hellomob-manual"):
            u_chk = f"https://api.cortecloud.com.br/{prefix}/{new_id}/?check_exist=1"
            try:
                self._context.request.post(u_chk, headers=self._headers_api_post(u_chk), timeout=15000)
            except Exception:
                pass

        # 3) Monta e envia {new_id}.json.zip via multipart/form-data
        payload_root = montar_json_hellomob_projeto(projeto, central_destino=central_destino)
        zip_bytes = compactar_hellomob_zip(payload_root, new_id)
        url_upload = f"https://api.cortecloud.com.br/hellomob-full/{new_id}.json.zip"
        _log(f"Enviando {new_id}.json.zip ({len(zip_bytes)} bytes) com {len(payload_root['modules'])} módulo(s)...")
        resp_up = self._context.request.post(
            url_upload,
            headers=self._headers_api_post(url_upload, drop_content_type=True),
            multipart={
                "files": {
                    "name": f"{new_id}.json.zip",
                    "mimeType": "application/zip",
                    "buffer": zip_bytes,
                }
            },
            timeout=60000,
        )
        if not resp_up.ok:
            txt = ""
            try:
                txt = resp_up.text()[:300]
            except Exception:
                pass
            raise RuntimeError(f"Serviço #{new_id} criado, mas falhou o upload do .json.zip (HTTP {resp_up.status}): {txt}")

        # 4) Registra cliente/ambiente (opcional, não bloqueante)
        cliente_nome = str(payload_root.get("client") or "").strip()
        ambientes = payload_root.get("furniture") or []
        if cliente_nome or ambientes:
            url_cli = f"https://api.cortecloud.com.br/hellomob/service/{new_id}/clients"
            cli_list = [
                {"name": cliente_nome or "Cliente", "furniture": str(amb)}
                for amb in (ambientes if ambientes else [""])
            ]
            try:
                self._context.request.post(
                    url_cli,
                    headers=self._headers_api_post(url_cli),
                    data=json.dumps({"clients": cli_list}),
                    timeout=15000,
                )
            except Exception:
                pass

        # 5) Vincula a URL do .json.zip ao registro do serviço (X-HTTP-Method: PATCH)
        s3_url = f"https://s3.amazonaws.com/full.project.hellomob.com.br/{new_id}.json.zip"
        url_patch = f"https://api.cortecloud.com.br/db-servicos/_table/services/{new_id}"
        _log(f"Vinculando snapshot ao serviço #{new_id}...")
        resp_patch = self._context.request.post(
            url_patch,
            headers=self._headers_api_post(url_patch, extra={"X-HTTP-Method": "PATCH"}),
            data=json.dumps({"hellomob_project": s3_url, "updated_at": {"expression": "NOW()"}}),
            timeout=30000,
        )
        if not resp_patch.ok:
            txt = ""
            try:
                txt = resp_patch.text()[:300]
            except Exception:
                pass
            raise RuntimeError(f"Upload concluído, mas falhou o vínculo PATCH do serviço #{new_id} (HTTP {resp_patch.status}): {txt}")

        url_projeto = f"https://marceneiro.cortecloud.com.br/#/hellomobweb/{new_id}"
        _log(f"Serviço #{new_id} criado e salvo com sucesso! {url_projeto}")
        return {
            "ok": True,
            "service_id": new_id,
            "url": url_projeto,
            "s3_url": s3_url,
            "modulos_total": len(payload_root["modules"]),
            "modulos_enviados": len(payload_root["modules"]),
            "materiais_invalidos": invalidos_total,
            "falhas": [],
        }

    def criar_projeto_com_modulos(self, projeto: Projeto, central_destino: Central) -> Dict[str, Any]:
        return self.criar_servico_hellomob_via_api(projeto, central_destino)

    def criar_projeto_na_central(self, projeto: Projeto, central_destino: Central) -> str:
        if projeto.modalidade == "servico_com_modulos" and projeto.modulos:
            res = self.criar_projeto_com_modulos(projeto, central_destino)
            return str(res.get("url", ""))
        assert self._page is not None
        tsv = gerar_planilha_tsv_cortecloud(projeto)
        self._page.goto(self.config["urls"]["services"], wait_until="domcontentloaded")
        self._clicar_primeiro_disponivel(self.config["navigation"]["new_service_button"])
        self._page.wait_for_timeout(1200)
        self._clicar_primeiro_disponivel(self.config["navigation"]["quick_service_option"])
        self._page.wait_for_timeout(1500)
        self._clicar_primeiro_disponivel(self.config["navigation"]["import_pieces_button"])
        self._page.wait_for_timeout(1000)
        self._clicar_primeiro_disponivel(self.config["navigation"]["paste_excel_option"])
        self._page.wait_for_timeout(800)
        self._page.evaluate("(text) => navigator.clipboard.writeText(text)", tsv)
        return self._page.url
