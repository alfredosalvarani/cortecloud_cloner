"""Interface gráfica desktop (CustomTkinter) com swatches visuais, revisão em lote e histórico."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Tuple

import customtkinter as ctk

from . import __version__

from .cloner import CloneCanceladoError, ItemRevisaoMaterial, ProjetoCloner
from .cortecloud_client import CorteCloudClient
from .credentials import carregar_credenciais, remover_credenciais, salvar_credenciais
from .material_matcher import buscar_no_catalogo, enriquecer_atributos
from .models import Central, Material, Projeto, RelatorioClone, SugestaoMaterial, TipoProjeto
from .storage import ServicosCapturadosStorage, carregar_projeto_json
from .swatches import (
    carregar_imagem_swatch_pil,
    eh_cor_clara,
    obter_url_imagem_material,
    resolver_cor_hex,
)

OPCOES_TIPO_PROJETO = [
    ("Todos", "todos"),
    (TipoProjeto.MODULOS.label, TipoProjeto.MODULOS.value),
    (TipoProjeto.COMPLETO.label, TipoProjeto.COMPLETO.value),
    (TipoProjeto.TIRAS.label, TipoProjeto.TIRAS.value),
]

_STATUS_BADGE = {
    "exato": ("Exato", "#1F6F43"),
    "historico_salvo": ("Salvo", "#2563EB"),
    "substituido_usuario": ("Substituído", "#0F766E"),
    "ignorado": ("Ignorado", "#9A3412"),
}


def _abrir_pasta_local(caminho_arquivo: Optional[str]) -> None:
    if not caminho_arquivo:
        return
    pasta = Path(caminho_arquivo).parent
    if not pasta.exists():
        return
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(pasta))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(pasta)])
        else:
            subprocess.Popen(["xdg-open", str(pasta)])
    except Exception:
        pass


def _criar_swatch_widget(
    parent: Any,
    cor_hex: str,
    tamanho: int = 42,
    material: Optional[Material] = None,
) -> ctk.CTkFrame:
    """Cria um quadrado arredondado de cor/textura estilo CorteCloud."""
    borda = "#6B7280" if eh_cor_clara(cor_hex) else "#374151"
    box = ctk.CTkFrame(
        parent,
        width=tamanho,
        height=tamanho,
        corner_radius=8,
        fg_color=cor_hex,
        border_width=1,
        border_color=borda,
    )
    box.pack_propagate(False)

    if material is not None and obter_url_imagem_material(material):
        lbl = ctk.CTkLabel(box, text="", fg_color="transparent")
        lbl.pack(fill="both", expand=True)

        def carregar_async() -> None:
            pil_img = carregar_imagem_swatch_pil(material, tamanho=tamanho)
            if pil_img is None:
                return

            def aplicar() -> None:
                try:
                    if not lbl.winfo_exists():
                        return
                    ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(tamanho, tamanho))
                    lbl.configure(image=ctk_img)
                    lbl._swatch_img_ref = ctk_img  # type: ignore[attr-defined]
                except Exception:
                    pass

            try:
                lbl.after(0, aplicar)
            except Exception:
                pass

        threading.Thread(target=carregar_async, daemon=True).start()

    return box


def _subtitulo_material(mat: Material) -> str:
    partes: List[str] = []
    if mat.espessura_mm is not None:
        partes.append(f"{mat.espessura_mm:g} mm")
    if mat.acabamento:
        partes.append(mat.acabamento)
    if mat.fabricante:
        partes.append(mat.fabricante)
    if mat.codigo:
        partes.append(f"Cód. {mat.codigo}")
    return " · ".join(partes) if partes else f"ID {mat.id}"


class _LinhaRevisaoMaterial(ctk.CTkFrame):
    """Linha compacta lado a lado: Material original (esquerda) -> Dropdown pesquisável ao digitar (direita)."""

    _IGNORAR_LABEL = "— Manter sem substituir (ignorar) —"
    _TECLAS_IGNORAR = {
        "Up", "Down", "Left", "Right", "Return", "Escape", "Tab",
        "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
        "Caps_Lock", "Home", "End", "Prior", "Next",
    }

    def __init__(
        self,
        master: Any,
        item: ItemRevisaoMaterial,
        catalogo_destino: List[Material],
        ao_mudar_selecao: Callable[["_LinhaRevisaoMaterial", bool], None],
    ):
        super().__init__(master, corner_radius=8, fg_color="#1E242D", border_width=1, border_color="#303846")
        self.item = item
        self.catalogo_destino = [m for m in catalogo_destino if m.ativo and m.tipo == item.origem.tipo]
        self._ao_mudar_selecao = ao_mudar_selecao

        self._opcoes_por_label: Dict[str, Optional[Material]] = {}
        self._material_selecionado: Optional[Material] = None
        self._var_lembrar = tk.BooleanVar(value=True)
        self._busca_visivel = False
        self._editado_manualmente = False
        self._debounce_id: Optional[str] = None
        self._dica_sync_fita: str = ""

        # Linha principal compacta
        principal = ctk.CTkFrame(self, fg_color="transparent")
        principal.pack(fill="x", padx=10, pady=8)
        principal.columnconfigure(0, weight=5, uniform="col")
        principal.columnconfigure(1, weight=0)
        principal.columnconfigure(2, weight=6, uniform="col")

        # --- ESQUERDA: Swatch + Material Original ---
        esq = ctk.CTkFrame(principal, fg_color="transparent")
        esq.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        cor_orig = resolver_cor_hex(item.origem)
        _criar_swatch_widget(esq, cor_orig, tamanho=38, material=item.origem).pack(side="left", padx=(0, 8))

        txt_orig = ctk.CTkFrame(esq, fg_color="transparent")
        txt_orig.pack(side="left", fill="x", expand=True)

        tipo_cor = "#2563EB" if item.origem.tipo.value == "chapa" else "#0D9488"
        linha_topo = ctk.CTkFrame(txt_orig, fg_color="transparent")
        linha_topo.pack(anchor="w", fill="x")
        ctk.CTkLabel(
            linha_topo,
            text=f" {item.origem.tipo.value.upper()} ",
            fg_color=tipo_cor,
            corner_radius=4,
            font=ctk.CTkFont(size=9, weight="bold"),
            text_color="white",
        ).pack(side="left", padx=(0, 6))
        slots = (item.origem.metadata or {}).get("slots") or []
        if slots:
            slots_txt = ", ".join(str(s) for s in slots[:3])
            if len(slots) > 3:
                slots_txt += f" (+{len(slots) - 3})"
            ctk.CTkLabel(
                linha_topo,
                text=slots_txt,
                font=ctk.CTkFont(size=10),
                text_color="#9CA3AF",
            ).pack(side="left")

        ctk.CTkLabel(
            txt_orig,
            text=item.origem.nome,
            font=ctk.CTkFont(size=12, weight="bold"),
            wraplength=310,
            justify="left",
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))
        ctk.CTkLabel(
            txt_orig,
            text=_subtitulo_material(item.origem),
            font=ctk.CTkFont(size=10),
            text_color="#9CA3AF",
            anchor="w",
        ).pack(anchor="w")

        # --- SETA ---
        ctk.CTkLabel(
            principal,
            text="→",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color="#60A5FA",
        ).grid(row=0, column=1, padx=4)

        # --- DIREITA: Swatch dinâmico + Dropdown pesquisável + Botão Filtrar ---
        dir_frame = ctk.CTkFrame(principal, fg_color="transparent")
        dir_frame.grid(row=0, column=2, sticky="ew", padx=(6, 0))

        self._swatch_dest_holder = ctk.CTkFrame(dir_frame, fg_color="transparent", width=38, height=38)
        self._swatch_dest_holder.pack(side="left", padx=(0, 8))
        self._swatch_dest_holder.pack_propagate(False)

        ctrl_dir = ctk.CTkFrame(dir_frame, fg_color="transparent")
        ctrl_dir.pack(side="left", fill="x", expand=True)

        combo_row = ctk.CTkFrame(ctrl_dir, fg_color="transparent")
        combo_row.pack(fill="x")

        self._combo_opcao = ctk.CTkComboBox(
            combo_row,
            values=[self._IGNORAR_LABEL],
            height=30,
            font=ctk.CTkFont(size=11),
            dropdown_font=ctk.CTkFont(size=11),
            command=self._ao_selecionar_combo,
        )
        self._combo_opcao.pack(side="left", fill="x", expand=True, padx=(0, 6))
        # Busca em tempo real ao digitar diretamente no dropdown
        try:
            self._combo_opcao._entry.bind("<KeyRelease>", self._ao_digitar_no_combo)
        except Exception:
            pass

        self._btn_toggle_busca = ctk.CTkButton(
            combo_row,
            text="Filtrar",
            width=58,
            height=30,
            fg_color="#374151",
            hover_color="#4B5563",
            command=self._toggle_busca,
        )
        self._btn_toggle_busca.pack(side="left")

        sub_row = ctk.CTkFrame(ctrl_dir, fg_color="transparent")
        sub_row.pack(fill="x", pady=(3, 0))
        self._lbl_detalhe_dest = ctk.CTkLabel(
            sub_row,
            text="",
            font=ctk.CTkFont(size=10),
            text_color="#9CA3AF",
            anchor="w",
        )
        self._lbl_detalhe_dest.pack(side="left", fill="x", expand=True)

        ctk.CTkCheckBox(
            sub_row,
            text="Lembrar",
            variable=self._var_lembrar,
            font=ctk.CTkFont(size=10),
            checkbox_width=14,
            checkbox_height=14,
            width=72,
        ).pack(side="right")

        # --- PAINEL DE FILTRO POR ESPESSURA RECOLHÍVEL ---
        self._painel_busca = ctk.CTkFrame(self, fg_color="#151921", corner_radius=6)
        espessuras = sorted({m.espessura_mm for m in self.catalogo_destino if m.espessura_mm is not None})
        valores_esp = ["Esp.: Todas"] + [f"{e:g} mm" for e in espessuras]
        self._combo_esp = ctk.CTkComboBox(
            self._painel_busca,
            values=valores_esp,
            width=116,
            height=28,
            command=lambda _v: self._filtrar_busca(preservar_texto=True),
        )
        self._combo_esp.set("Esp.: Todas")
        self._combo_esp.pack(side="left", padx=(8, 6), pady=6)

        self._entry_busca = ctk.CTkEntry(
            self._painel_busca,
            placeholder_text="Buscar cor, textura ou fabricante...",
            height=28,
        )
        self._entry_busca.pack(side="left", fill="x", expand=True, padx=(0, 6), pady=6)
        self._entry_busca.bind("<KeyRelease>", self._ao_digitar_no_entry_busca)
        self._entry_busca.bind("<Return>", lambda _e: self._filtrar_busca(preservar_texto=False))

        ctk.CTkButton(
            self._painel_busca,
            text="Sugestões",
            width=82,
            height=28,
            fg_color="#374151",
            hover_color="#4B5563",
            command=lambda: self._mostrar_sugestoes(resetar_manual=True),
        ).pack(side="left", padx=(0, 8), pady=6)

        self._mostrar_sugestoes(notificar_usuario=False)

    def _toggle_busca(self) -> None:
        self._busca_visivel = not self._busca_visivel
        if self._busca_visivel:
            self._painel_busca.pack(fill="x", padx=10, pady=(0, 8))
            self._btn_toggle_busca.configure(text="Fechar")
            self._entry_busca.focus_set()
        else:
            self._painel_busca.pack_forget()
            self._btn_toggle_busca.configure(text="Filtrar")

    def _atualizar_swatch_destino(self, mat: Optional[Material]) -> None:
        for w in self._swatch_dest_holder.winfo_children():
            w.destroy()
        if mat is None:
            _criar_swatch_widget(self._swatch_dest_holder, "#374151", tamanho=38).pack()
            self._lbl_detalhe_dest.configure(text="Material será mantido sem substituição", text_color="#9CA3AF")
        else:
            _criar_swatch_widget(self._swatch_dest_holder, resolver_cor_hex(mat), tamanho=38, material=mat).pack()
            detalhe = _subtitulo_material(mat)
            if self._dica_sync_fita:
                detalhe = f"{self._dica_sync_fita} · {detalhe}"
                self._lbl_detalhe_dest.configure(text=detalhe, text_color="#60A5FA")
            else:
                self._lbl_detalhe_dest.configure(text=detalhe, text_color="#9CA3AF")

    def _formatar_label(self, mat: Material, tag: str = "") -> str:
        prefixo = f"[{tag}] " if tag else ""
        return f"{prefixo}{mat.nome}"

    def _popular_combo(
        self,
        opcoes: List[Tuple[Optional[Material], str]],
        preservar_texto_entry: bool = False,
        selecionar_primeiro: bool = True,
    ) -> None:
        texto_atual = self._combo_opcao.get() if preservar_texto_entry else ""
        self._opcoes_por_label.clear()
        labels: List[str] = []
        for mat, tag in opcoes:
            if mat is None:
                lbl = self._IGNORAR_LABEL
            else:
                lbl = self._formatar_label(mat, tag)
                if lbl in self._opcoes_por_label:
                    lbl = f"{lbl} ({mat.id})"
            self._opcoes_por_label[lbl] = mat
            labels.append(lbl)

        self._combo_opcao.configure(values=labels)
        if preservar_texto_entry:
            # Mantém o texto que o usuário está digitando, mas atualiza a lista do dropdown!
            try:
                cursor_pos = self._combo_opcao._entry.index("insert")
                self._combo_opcao._entry.delete(0, "end")
                self._combo_opcao._entry.insert(0, texto_atual)
                self._combo_opcao._entry.icursor(cursor_pos)
            except Exception:
                pass
            if texto_atual in self._opcoes_por_label:
                self._material_selecionado = self._opcoes_por_label[texto_atual]
                self._atualizar_swatch_destino(self._material_selecionado)
            elif labels and self._opcoes_por_label.get(labels[0]) is not None:
                # Pré-visualiza o melhor resultado encontrado no swatch sem sobrescrever o que foi digitado
                self._material_selecionado = self._opcoes_por_label[labels[0]]
                self._atualizar_swatch_destino(self._material_selecionado)
        elif selecionar_primeiro and labels:
            self._combo_opcao.set(labels[0])
            self._material_selecionado = self._opcoes_por_label.get(labels[0])
            self._atualizar_swatch_destino(self._material_selecionado)

    def _ao_digitar_no_combo(self, event: Any) -> None:
        if getattr(event, "keysym", "") in self._TECLAS_IGNORAR:
            return
        if self._debounce_id is not None:
            try:
                self.after_cancel(self._debounce_id)
            except Exception:
                pass
        self._debounce_id = self.after(180, self._executar_busca_ao_digitar)

    def _ao_digitar_no_entry_busca(self, event: Any) -> None:
        if getattr(event, "keysym", "") in self._TECLAS_IGNORAR:
            return
        if self._debounce_id is not None:
            try:
                self.after_cancel(self._debounce_id)
            except Exception:
                pass
        self._debounce_id = self.after(180, lambda: self._filtrar_busca(preservar_texto=False))

    def _executar_busca_ao_digitar(self) -> None:
        self._debounce_id = None
        termo = self._combo_opcao.get().strip()
        # Ignora se o texto atual já for exatamente um item selecionado da lista
        if termo in self._opcoes_por_label:
            return
        self._editado_manualmente = True
        self._dica_sync_fita = ""
        if not termo:
            self._mostrar_sugestoes(preservar_texto=True, notificar_usuario=False)
            self._ao_mudar_selecao(self, True)
            return
        esp = self._espessura_filtro()
        base = self.catalogo_destino
        if esp is not None:
            base = [m for m in base if m.espessura_mm is not None and abs(m.espessura_mm - esp) < 0.08]
        encontrados = buscar_no_catalogo(termo, base, tipo=self.item.origem.tipo, limite=20)
        opcoes: List[Tuple[Optional[Material], str]] = [(m, "") for m in encontrados]
        opcoes.append((None, ""))
        self._popular_combo(opcoes, preservar_texto_entry=True, selecionar_primeiro=False)
        self._ao_mudar_selecao(self, True)

    def _ao_selecionar_combo(self, label: str) -> None:
        self._editado_manualmente = True
        self._dica_sync_fita = ""
        self._material_selecionado = self._opcoes_por_label.get(label)
        self._atualizar_swatch_destino(self._material_selecionado)
        self._ao_mudar_selecao(self, True)

    def _mostrar_sugestoes(
        self,
        preservar_texto: bool = False,
        resetar_manual: bool = False,
        notificar_usuario: bool = True,
    ) -> None:
        if resetar_manual:
            self._editado_manualmente = False
            self._dica_sync_fita = ""
        opcoes: List[Tuple[Optional[Material], str]] = []
        ids_adicionados = set()

        if self.item.sugestao_salva is not None:
            opcoes.append((self.item.sugestao_salva, "Salvo"))
            ids_adicionados.add(self.item.sugestao_salva.id)

        for sug in self.item.sugestoes:
            if sug.material.id in ids_adicionados:
                continue
            opcoes.append((sug.material, f"{sug.score:.0f}%"))
            ids_adicionados.add(sug.material.id)
            if len(opcoes) >= 8:
                break

        opcoes.append((None, ""))
        self._popular_combo(opcoes, preservar_texto_entry=preservar_texto, selecionar_primeiro=not preservar_texto)
        if notificar_usuario:
            self._ao_mudar_selecao(self, False)

    def sugerir_por_chapa(self, chapa_nova: Material, motivo_curto: str) -> None:
        """Quando o usuário troca uma chapa (ex.: Verde Mar -> Verde Jade), prioriza fitas equivalentes."""
        if self._editado_manualmente:
            return
        attr_chapa = enriquecer_atributos(chapa_nova)
        termo_cor = str(attr_chapa.get("nome_core") or chapa_nova.nome)
        # Mantém filtro pela espessura/largura próxima da fita original quando houver
        base = self.catalogo_destino
        if self.item.origem.espessura_mm is not None:
            mesma_esp = [
                m for m in base
                if m.espessura_mm is not None and abs(m.espessura_mm - self.item.origem.espessura_mm) <= 0.6
            ]
            if mesma_esp:
                base = mesma_esp
        encontrados = buscar_no_catalogo(termo_cor, base, tipo=self.item.origem.tipo, limite=10)
        if not encontrados:
            return
        self._dica_sync_fita = motivo_curto
        opcoes: List[Tuple[Optional[Material], str]] = [(encontrados[0], "Sug.")]
        ids_adicionados = {encontrados[0].id}
        for m in encontrados[1:6]:
            if m.id not in ids_adicionados:
                opcoes.append((m, "Sug."))
                ids_adicionados.add(m.id)
        for sug in self.item.sugestoes:
            if sug.material.id not in ids_adicionados:
                opcoes.append((sug.material, f"{sug.score:.0f}%"))
                ids_adicionados.add(sug.material.id)
        opcoes.append((None, ""))
        self._popular_combo(opcoes, preservar_texto_entry=False, selecionar_primeiro=True)

    def _espessura_filtro(self) -> Optional[float]:
        val = self._combo_esp.get()
        if not val or "Todas" in val:
            return None
        try:
            return float(val.replace("mm", "").strip().replace(",", "."))
        except Exception:
            return None

    def _filtrar_busca(self, preservar_texto: bool = False) -> None:
        termo = self._entry_busca.get().strip() or (self._combo_opcao.get().strip() if preservar_texto else "")
        if termo in self._opcoes_por_label:
            termo = ""
        esp = self._espessura_filtro()
        base = self.catalogo_destino
        if esp is not None:
            base = [m for m in base if m.espessura_mm is not None and abs(m.espessura_mm - esp) < 0.08]
        encontrados = buscar_no_catalogo(termo, base, tipo=self.item.origem.tipo, limite=25)
        self._editado_manualmente = True
        self._dica_sync_fita = ""
        opcoes: List[Tuple[Optional[Material], str]] = [(m, "") for m in encontrados]
        opcoes.append((None, ""))
        self._popular_combo(opcoes, preservar_texto_entry=False, selecionar_primeiro=True)
        self._ao_mudar_selecao(self, True)

    def obter_escolha(self) -> Tuple[Optional[Material], bool]:
        return self._material_selecionado, bool(self._var_lembrar.get())


class DialogoRevisaoMateriais(ctk.CTkToplevel):
    """Tela única compacta: chapas (MDF) primeiro, fitas depois com sugestão vinculada à chapa escolhida."""

    _ORDEM_TIPO = {"chapa": 0, "fita": 1, "componente": 2, "outro": 3}

    def __init__(
        self,
        master: ctk.CTk,
        itens: List[ItemRevisaoMaterial],
        catalogo_destino: List[Material],
        central_destino: Central,
    ):
        super().__init__(master)
        self.title(f"Revisão de Materiais — {central_destino.nome}")
        self.geometry("1020x590")
        self.minsize(920, 480)
        self.grab_set()

        # Ordena: MDF/chapas sempre primeiro, fitas logo abaixo
        self.itens = sorted(
            itens,
            key=lambda it: (self._ORDEM_TIPO.get(it.origem.tipo.value, 9), it.origem.nome.lower()),
        )
        self.resultado: Optional[Dict[str, Tuple[Optional[Material], bool]]] = None
        self._linhas: List[_LinhaRevisaoMaterial] = []

        header = ctk.CTkFrame(self, corner_radius=0, fg_color="#111827")
        header.pack(fill="x")
        ctk.CTkLabel(
            header,
            text=f"Substituição de Materiais → {central_destino.nome}",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).pack(anchor="w", padx=20, pady=(12, 2))
        ctk.CTkLabel(
            header,
            text=(
                f"{len(self.itens)} material(is) sem correspondência exata. "
                "Chapas vêm primeiro: ao trocar a cor de um MDF, a fita correspondente é sugerida automaticamente."
            ),
            font=ctk.CTkFont(size=12),
            text_color="#9CA3AF",
        ).pack(anchor="w", padx=20, pady=(0, 10))

        self._scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self._scroll.pack(fill="both", expand=True, padx=16, pady=8)

        rodape = ctk.CTkFrame(self, corner_radius=0, fg_color="#111827")
        rodape.pack(fill="x")
        self._lbl_status = ctk.CTkLabel(
            rodape,
            text="",
            font=ctk.CTkFont(size=12),
            text_color="#D1D5DB",
        )
        self._lbl_status.pack(side="left", padx=20, pady=12)

        ctk.CTkButton(
            rodape,
            text="Prosseguir",
            width=180,
            height=36,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._prosseguir,
        ).pack(side="right", padx=(8, 20), pady=10)

        ctk.CTkButton(
            rodape,
            text="Cancelar",
            width=110,
            height=36,
            fg_color="#374151",
            hover_color="#4B5563",
            command=self._cancelar,
        ).pack(side="right", pady=10)

        ultimo_tipo: Optional[str] = None
        for item in self.itens:
            tipo_atual = item.origem.tipo.value
            if tipo_atual != ultimo_tipo:
                titulo_secao = (
                    "Chapas (MDF / MDP)"
                    if tipo_atual == "chapa"
                    else ("Fitas de Borda (sugeridas conforme as chapas acima)" if tipo_atual == "fita" else "Outros Materiais")
                )
                ctk.CTkLabel(
                    self._scroll,
                    text=titulo_secao,
                    font=ctk.CTkFont(size=11, weight="bold"),
                    text_color="#60A5FA",
                ).pack(anchor="w", padx=8, pady=(8 if ultimo_tipo else 2, 2))
                ultimo_tipo = tipo_atual

            linha = _LinhaRevisaoMaterial(
                self._scroll,
                item=item,
                catalogo_destino=catalogo_destino,
                ao_mudar_selecao=self._ao_alterar_linha,
            )
            linha.pack(fill="x", padx=4, pady=4)
            self._linhas.append(linha)

        # Primeira sincronização inicial chapa -> fita (ex.: se o MDF Verde Mar já veio como Verde Jade)
        for ln in self._linhas:
            if ln.item.origem.tipo.value == "chapa":
                self._sincronizar_fitas_da_chapa(ln)

        self._atualizar_contador()
        self.protocol("WM_DELETE_WINDOW", self._cancelar)

    def _ao_alterar_linha(self, linha: _LinhaRevisaoMaterial, veio_do_usuario: bool) -> None:
        if veio_do_usuario and linha.item.origem.tipo.value == "chapa":
            self._sincronizar_fitas_da_chapa(linha)
        self._atualizar_contador()

    def _sincronizar_fitas_da_chapa(self, linha_chapa: _LinhaRevisaoMaterial) -> None:
        chapa_nova, _ = linha_chapa.obter_escolha()
        if chapa_nova is None:
            return
        fam_orig_chapa = set(enriquecer_atributos(linha_chapa.item.origem).get("familias") or set())
        fam_nova_chapa = set(enriquecer_atributos(chapa_nova).get("familias") or set())
        if not fam_orig_chapa:
            return
        # Só dispara ressugestão automática quando a cor/família da chapa foi trocada ou já não bate exatamente
        # com a cor original (ex.: Verde Mar -> Verde Jade)
        nome_orig_core = str(enriquecer_atributos(linha_chapa.item.origem).get("nome_core") or "")
        nome_novo_core = str(enriquecer_atributos(chapa_nova).get("nome_core") or "")
        if nome_orig_core == nome_novo_core and fam_orig_chapa == fam_nova_chapa:
            return

        for ln in self._linhas:
            if ln.item.origem.tipo.value != "fita":
                continue
            fam_fita = set(enriquecer_atributos(ln.item.origem).get("familias") or set())
            if fam_fita & fam_orig_chapa:
                ln.sugerir_por_chapa(chapa_nova, "Sugerida pela chapa")

    def _atualizar_contador(self) -> None:
        if not self._linhas:
            return
        escolhidos = sum(1 for ln in self._linhas if ln.obter_escolha()[0] is not None)
        pulados = len(self._linhas) - escolhidos
        self._lbl_status.configure(
            text=f"{escolhidos} de {len(self._linhas)} material(is) com substituto selecionado  |  {pulados} pulado(s)"
        )

    def _prosseguir(self) -> None:
        escolhas: Dict[str, Tuple[Optional[Material], bool]] = {}
        for ln in self._linhas:
            escolhas[ln.item.mat_id] = ln.obter_escolha()
        self.resultado = escolhas
        self.destroy()

    def _cancelar(self) -> None:
        self.resultado = None
        self.destroy()


class DialogoResumoClone(ctk.CTkToplevel):
    """Resumo visual pós-importação com decisão de criar novo serviço na central ou decidir depois."""

    def __init__(
        self,
        master: ctk.CTk,
        titulo: str,
        central_origem: str,
        central_destino: str,
        modalidade: str,
        total_modulos: int,
        campos_remapeados: int,
        total_pecas_linhas: int,
        total_pecas_reais: int,
        materiais_exatos: int,
        materiais_substituidos: int,
        materiais_ignorados: int,
        mapeamentos: Dict[str, Dict[str, Any]],
        arquivo_exportado: Optional[str] = None,
        arquivo_modulos_replay: Optional[str] = None,
        modo_pergunta: bool = True,
    ):
        super().__init__(master)
        self.title("Resumo da Importação")
        self.geometry("860x660")
        self.minsize(720, 520)
        self.grab_set()
        self.acao: str = "depois"  # "criar" | "depois" | "fechar"

        header = ctk.CTkFrame(self, corner_radius=0, fg_color="#111827")
        header.pack(fill="x")
        ctk.CTkLabel(
            header,
            text=titulo,
            font=ctk.CTkFont(size=17, weight="bold"),
        ).pack(anchor="w", padx=20, pady=(14, 2))
        ctk.CTkLabel(
            header,
            text=f"{central_origem}  →  {central_destino}  |  Modalidade: {modalidade}",
            font=ctk.CTkFont(size=12),
            text_color="#9CA3AF",
        ).pack(anchor="w", padx=20, pady=(0, 12))

        # KPIs
        kpi_frame = ctk.CTkFrame(self, fg_color="transparent")
        kpi_frame.pack(fill="x", padx=18, pady=(12, 6))
        kpis = [
            ("Módulos", f"{total_modulos}"),
            ("Campos remapeados", f"{campos_remapeados}"),
            ("Peças", f"{total_pecas_linhas} linhas ({total_pecas_reais} pçs)"),
            ("Exatos / Subst. / Ignor.", f"{materiais_exatos} / {materiais_substituidos} / {materiais_ignorados}"),
        ]
        for i, (lbl, val) in enumerate(kpis):
            kpi_frame.columnconfigure(i, weight=1, uniform="kpi")
            card = ctk.CTkFrame(kpi_frame, corner_radius=8, fg_color="#1E242D")
            card.grid(row=0, column=i, sticky="ew", padx=4)
            ctk.CTkLabel(card, text=lbl, font=ctk.CTkFont(size=11), text_color="#9CA3AF").pack(pady=(8, 0))
            ctk.CTkLabel(card, text=val, font=ctk.CTkFont(size=14, weight="bold")).pack(pady=(2, 8))

        # Conversão de materiais com swatches
        lista_mats = ctk.CTkScrollableFrame(self, label_text="Resumo dos materiais convertidos")
        lista_mats.pack(fill="both", expand=True, padx=20, pady=6)

        for info in mapeamentos.values():
            card = ctk.CTkFrame(lista_mats, corner_radius=8, fg_color="#1E242D")
            card.pack(fill="x", padx=4, pady=4)

            cor_orig = info.get("origem_cor_hex") or "#9AA2AB"
            _criar_swatch_widget(card, cor_orig, tamanho=30).pack(side="left", padx=(10, 8), pady=8)

            orig_nome = str(info.get("origem") or "-")
            tipo_lbl = str(info.get("tipo") or "").upper()
            ctk.CTkLabel(
                card,
                text=f"[{tipo_lbl}] {orig_nome}" if tipo_lbl else orig_nome,
                font=ctk.CTkFont(size=12),
                wraplength=280,
                justify="left",
            ).pack(side="left", padx=(0, 6))

            ctk.CTkLabel(card, text="→", font=ctk.CTkFont(size=15, weight="bold"), text_color="#60A5FA").pack(
                side="left", padx=4
            )

            dest_nome = info.get("destino") or "Sem substituto (mantido)"
            cor_dest = info.get("destino_cor_hex") or "#4B5563"
            _criar_swatch_widget(card, cor_dest, tamanho=30).pack(side="left", padx=(6, 8), pady=8)
            ctk.CTkLabel(
                card,
                text=str(dest_nome),
                font=ctk.CTkFont(size=12, weight="bold" if info.get("destino") else "normal"),
                text_color="#F3F4F6" if info.get("destino") else "#9CA3AF",
                wraplength=280,
                justify="left",
            ).pack(side="left", fill="x", expand=True)

            status_key = str(info.get("status") or "ignorado")
            badge_txt, badge_bg = _STATUS_BADGE.get(status_key, (status_key, "#374151"))
            ctk.CTkLabel(
                card,
                text=f" {badge_txt} ",
                fg_color=badge_bg,
                corner_radius=5,
                font=ctk.CTkFont(size=10, weight="bold"),
                text_color="white",
            ).pack(side="right", padx=10)

        # Caminho do snapshot
        if arquivo_exportado:
            arq_frame = ctk.CTkFrame(self, fg_color="transparent")
            arq_frame.pack(fill="x", padx=20, pady=(2, 4))
            ctk.CTkLabel(
                arq_frame,
                text=f"Snapshot salvo: {arquivo_exportado}",
                font=ctk.CTkFont(size=11),
                text_color="#9CA3AF",
                wraplength=680,
                justify="left",
            ).pack(side="left", anchor="w")
            ctk.CTkButton(
                arq_frame,
                text="Abrir pasta",
                width=92,
                height=26,
                fg_color="#374151",
                command=lambda: _abrir_pasta_local(arquivo_exportado),
            ).pack(side="right")

        # Pergunta final
        rodape = ctk.CTkFrame(self, corner_radius=0, fg_color="#111827")
        rodape.pack(fill="x", pady=(6, 0))
        if modo_pergunta:
            ctk.CTkLabel(
                rodape,
                text=f"Deseja criar um serviço novo com estes dados na central '{central_destino}'?",
                font=ctk.CTkFont(size=13, weight="bold"),
            ).pack(anchor="w", padx=20, pady=(12, 8))

            btns = ctk.CTkFrame(rodape, fg_color="transparent")
            btns.pack(fill="x", padx=20, pady=(0, 14))
            ctk.CTkButton(
                btns,
                text=f"Criar serviço em {central_destino}",
                height=36,
                font=ctk.CTkFont(size=13, weight="bold"),
                command=self._escolher_criar,
            ).pack(side="right", padx=(8, 0))
            ctk.CTkButton(
                btns,
                text="Decidir depois",
                width=140,
                height=36,
                fg_color="#374151",
                hover_color="#4B5563",
                command=self._escolher_depois,
            ).pack(side="right")
        else:
            ctk.CTkButton(
                rodape,
                text="Fechar",
                width=120,
                height=34,
                command=self._escolher_fechar,
            ).pack(side="right", padx=20, pady=12)

        self.protocol("WM_DELETE_WINDOW", self._escolher_depois if modo_pergunta else self._escolher_fechar)

    def _escolher_criar(self) -> None:
        self.acao = "criar"
        self.destroy()

    def _escolher_depois(self) -> None:
        self.acao = "depois"
        self.destroy()

    def _escolher_fechar(self) -> None:
        self.acao = "fechar"
        self.destroy()



class DialogoComparacaoPecas(ctk.CTkToplevel):
    """Tabela visual lado a lado comparando todas as peças da origem e do destino com ✓ verde / ✗ vermelho."""

    def __init__(
        self,
        parent: Any,
        titulo_origem: str,
        titulo_destino: str,
        resultado: Dict[str, Any],
    ):
        super().__init__(parent)
        self.title("Comparação de Peças — Origem vs. Nova Central")
        self.geometry("1120x660")
        self.minsize(880, 460)
        self.transient(parent)
        self.grab_set()
        self.resultado = resultado
        self._somente_div = ctk.BooleanVar(value=False)

        header = ctk.CTkFrame(self, fg_color="#111827", corner_radius=8)
        header.pack(fill="x", padx=14, pady=(12, 8))

        status_cor = "#22C55E" if resultado.get("ok") else "#EF4444"
        status_txt = "✓ Listas 100% idênticas" if resultado.get("ok") else f"✗ {resultado.get('grupos_divergentes', 0)} divergência(s)"
        top_row = ctk.CTkFrame(header, fg_color="transparent")
        top_row.pack(fill="x", padx=14, pady=(10, 4))
        ctk.CTkLabel(
            top_row,
            text=status_txt,
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=status_cor,
        ).pack(side="left")
        ctk.CTkCheckBox(
            top_row,
            text="Mostrar somente divergências",
            variable=self._somente_div,
            command=self._popular_tabela,
            font=ctk.CTkFont(size=12),
        ).pack(side="right")

        sub = (
            f"Origem: {titulo_origem} ({resultado.get('linhas_origem', 0)} linhas / {resultado.get('pecas_origem', 0)} pçs)   |   "
            f"Destino: {titulo_destino} ({resultado.get('linhas_clone', 0)} linhas / {resultado.get('pecas_clone', 0)} pçs)   |   "
            f"✓ {resultado.get('grupos_ok', 0)} batem  ·  ✗ {resultado.get('grupos_divergentes', 0)} divergem"
        )
        ctk.CTkLabel(
            header,
            text=sub,
            font=ctk.CTkFont(size=12),
            text_color="#D1D5DB",
            anchor="w",
        ).pack(anchor="w", padx=14, pady=(0, 10))

        # Tabela styled com ttk.Treeview (rápida mesmo para centenas de peças)
        table_frame = ctk.CTkFrame(self, fg_color="#1F2937", corner_radius=8)
        table_frame.pack(fill="both", expand=True, padx=14, pady=(0, 8))

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Cmp.Treeview",
            background="#111827",
            foreground="#E5E7EB",
            fieldbackground="#111827",
            rowheight=26,
            font=("Segoe UI", 10),
        )
        style.configure(
            "Cmp.Treeview.Heading",
            background="#1F2937",
            foreground="#F9FAFB",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
        )
        style.map("Cmp.Treeview", background=[("selected", "#2563EB")])

        cols = ("status", "funcao", "modulo", "dim", "qo", "qc", "fitas", "usin", "ch_orig", "ch_dest")
        self._tree = ttk.Treeview(table_frame, columns=cols, show="headings", style="Cmp.Treeview")
        titulos = [
            ("status", "OK", 46, "center"),
            ("funcao", "Função", 160, "w"),
            ("modulo", "Módulo", 165, "w"),
            ("dim", "C × L (mm)", 100, "center"),
            ("qo", "Qtd Orig.", 70, "center"),
            ("qc", "Qtd Dest.", 70, "center"),
            ("fitas", "Fitas", 95, "center"),
            ("usin", "Usin.", 52, "center"),
            ("ch_orig", "Chapa Origem", 170, "w"),
            ("ch_dest", "Chapa Destino", 170, "w"),
        ]
        for cid, txt, larg, anchor in titulos:
            self._tree.heading(cid, text=txt)
            self._tree.column(cid, width=larg, minwidth=40, anchor=anchor)

        self._tree.tag_configure("ok_row", background="#0B2216", foreground="#86EFAC")
        self._tree.tag_configure("bad_row", background="#2B1114", foreground="#FCA5A5")

        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self._tree.yview)
        hsb = ttk.Scrollbar(table_frame, orient="horizontal", command=self._tree.xview)
        self._tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self._tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=(6, 0))
        vsb.grid(row=0, column=1, sticky="ns", pady=(6, 0))
        hsb.grid(row=1, column=0, sticky="ew", padx=(6, 0), pady=(0, 6))
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(fill="x", padx=14, pady=(0, 12))
        ctk.CTkLabel(
            footer,
            text="Obs.: a comparação lê diretamente o lista[] salvo dentro do .json.zip dos serviços — não precisa clicar em 'Gerar peças'.",
            font=ctk.CTkFont(size=11),
            text_color="#9CA3AF",
        ).pack(side="left")
        ctk.CTkButton(footer, text="Fechar", width=110, command=self.destroy).pack(side="right")

        self._popular_tabela()

    def _popular_tabela(self) -> None:
        for row_id in self._tree.get_children():
            self._tree.delete(row_id)
        apenas_div = bool(self._somente_div.get())
        for ln in self.resultado.get("linhas", []):
            if apenas_div and ln.get("ok"):
                continue
            ok = bool(ln.get("ok"))
            simbolo = "✓" if ok else "✗"
            tag = "ok_row" if ok else "bad_row"
            self._tree.insert(
                "",
                "end",
                values=(
                    simbolo,
                    ln.get("funcao", ""),
                    ln.get("modulo", ""),
                    ln.get("dimensoes", ""),
                    ln.get("qtd_origem", 0),
                    ln.get("qtd_clone", 0),
                    ln.get("fitas", "—"),
                    ln.get("usinagens", 0),
                    ln.get("chapa_origem", "—"),
                    ln.get("chapa_destino", "—"),
                ),
                tags=(tag,),
            )


class CorteCloudClonerApp(ctk.CTk):
    def __init__(self, demo: bool = False, debug: bool = False):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title(f"CorteCloud Cloner v{__version__}")
        self._aplicar_icone_janela()
        self.geometry("920x740")
        self.minsize(820, 620)

        self.demo = demo
        self.debug = debug
        self.client: Optional[CorteCloudClient] = None
        self._pw_queue: "queue.Queue[Optional[Callable[[], None]]]" = queue.Queue()
        self._pw_thread: Optional[threading.Thread] = None

        self.historico_storage = ServicosCapturadosStorage()
        self.todas_centrais: List[Central] = []
        self.centrais_visiveis: List[Central] = []
        self._arquivo_hellomob_local: Optional[str] = None
        self._projeto_reclone_snapshot: Optional[Projeto] = None
        self.projetos_meta: List[dict] = []
        self.projetos_visiveis_meta: List[dict] = []
        self.projetos_demo: List[Projeto] = []
        self._var_mostrar_pendentes = tk.BooleanVar(value=False)
        self._var_salvar_cred = tk.BooleanVar(value=False)

        self._montar_ui()
        self._restaurar_credenciais_salvas()
        self._atualizar_lista_capturados()
        if self.demo:
            self._carregar_dados_demo()
        self.protocol("WM_DELETE_WINDOW", self._ao_fechar)

    def _garantir_worker_playwright(self) -> None:
        if self._pw_thread and self._pw_thread.is_alive():
            return

        def loop() -> None:
            while True:
                tarefa = self._pw_queue.get()
                if tarefa is None:
                    break
                try:
                    tarefa()
                except Exception as exc:
                    self._log(f"Erro no navegador: {exc}")

        self._pw_thread = threading.Thread(target=loop, daemon=True)
        self._pw_thread.start()

    def _enviar_para_playwright(self, fn: Callable[[], None]) -> None:
        self._garantir_worker_playwright()
        self._pw_queue.put(fn)


    def _aplicar_icone_janela(self) -> None:
        """Aplica o ícone do CorteCloud Cloner na janela e na barra de tarefas do Windows."""
        assets_dir = Path(__file__).resolve().parent.parent / "assets"
        ico_path = assets_dir / "cloner.ico"
        png_path = assets_dir / "cloner.png"
        try:
            if sys.platform == "win32" and ico_path.exists():
                self.iconbitmap(default=str(ico_path))
                # CustomTkinter sobrescreve iconbitmap internamente após ~200ms no Windows
                self.after(250, lambda p=str(ico_path): self._reaplicar_ico_windows(p))
            if png_path.exists():
                from PIL import Image, ImageTk

                self._icon_photo = ImageTk.PhotoImage(Image.open(png_path))
                self.iconphoto(True, self._icon_photo)
        except Exception:
            pass

    def _reaplicar_ico_windows(self, ico_path: str) -> None:
        """Reaplica o .ico após a inicialização do CustomTkinter no Windows."""
        try:
            self.iconbitmap(default=ico_path)
        except Exception:
            pass

    def _trazer_foco_janela(self) -> None:
        """Traz a janela do CorteCloud Cloner de volta para o foco após concluir o login."""
        try:
            self.deiconify()
            self.lift()
            self.attributes("-topmost", True)
            self.focus_force()
            self.after(200, lambda: self.attributes("-topmost", False))
        except Exception:
            pass

    def _montar_ui(self) -> None:
        topo = ctk.CTkFrame(self)
        topo.pack(fill="x", padx=16, pady=(14, 6))
        titulo = "CorteCloud Cloner" + ("  [MODO DEMO]" if self.demo else "")
        ctk.CTkLabel(topo, text=titulo, font=ctk.CTkFont(size=20, weight="bold")).pack(
            anchor="w", padx=14, pady=(10, 2)
        )
        ctk.CTkLabel(
            topo,
            text="Revisão visual de materiais lado a lado, swatches estilo CorteCloud e histórico de serviços capturados.",
            text_color="gray70",
        ).pack(anchor="w", padx=14, pady=(0, 10))

        self._tabs = ctk.CTkTabview(self)
        self._tabs.pack(fill="both", expand=True, padx=16, pady=(2, 14))
        self._tab_clonar = self._tabs.add("Clonar Serviço")
        self._tab_historico = self._tabs.add("Serviços Capturados")

        self._montar_aba_clonar(self._tab_clonar)
        self._montar_aba_historico(self._tab_historico)

    def _montar_aba_clonar(self, parent: ctk.CTkFrame) -> None:
        # 1. Login
        login_frame = ctk.CTkFrame(parent)
        login_frame.pack(fill="x", padx=6, pady=6)
        ctk.CTkLabel(login_frame, text="1. Acesso ao CorteCloud", font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(8, 4)
        )
        self._entry_email = ctk.CTkEntry(login_frame, placeholder_text="E-mail (opcional para login manual)")
        self._entry_email.grid(row=1, column=0, sticky="ew", padx=(12, 6), pady=(0, 4))
        self._entry_senha = ctk.CTkEntry(login_frame, placeholder_text="Senha", show="*")
        self._entry_senha.grid(row=1, column=1, sticky="ew", padx=6, pady=(0, 4))
        self._btn_login = ctk.CTkButton(login_frame, text="Conectar / Login", command=self._iniciar_login)
        self._btn_login.grid(row=1, column=2, padx=(6, 12), pady=(0, 4))

        self._chk_salvar_cred = ctk.CTkCheckBox(
            login_frame,
            text="Salvar usuário/senha (criptografado na pasta do usuário)",
            variable=self._var_salvar_cred,
            command=self._ao_alterar_checkbox_credenciais,
        )
        self._chk_salvar_cred.grid(row=2, column=0, columnspan=3, sticky="w", padx=12, pady=(2, 10))
        login_frame.columnconfigure(0, weight=2)
        login_frame.columnconfigure(1, weight=1)

        # 2. Filtros + Seleção
        sel_frame = ctk.CTkFrame(parent)
        sel_frame.pack(fill="x", padx=6, pady=6)
        ctk.CTkLabel(sel_frame, text="2. Projeto de Origem e Central de Destino", font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=12, pady=(8, 6)
        )
        ctk.CTkLabel(sel_frame, text="Tipo de projeto:").grid(row=1, column=0, sticky="w", padx=12, pady=4)
        self._combo_tipo = ctk.CTkComboBox(
            sel_frame,
            values=[label for label, _ in OPCOES_TIPO_PROJETO],
            command=lambda _v: self._atualizar_lista_projetos(),
            width=260,
        )
        self._combo_tipo.set("Serviço com Módulos")
        self._combo_tipo.grid(row=1, column=1, sticky="w", padx=(0, 12), pady=4)

        ctk.CTkLabel(sel_frame, text="Projeto:").grid(row=2, column=0, sticky="w", padx=12, pady=4)
        self._combo_projeto = ctk.CTkComboBox(sel_frame, values=["Conecte-se primeiro..."], width=560)
        self._combo_projeto.grid(row=2, column=1, sticky="ew", padx=(0, 12), pady=4)

        ctk.CTkLabel(sel_frame, text="Central Destino:").grid(row=3, column=0, sticky="w", padx=12, pady=4)
        self._combo_destino = ctk.CTkComboBox(sel_frame, values=["Conecte-se primeiro..."], width=560)
        self._combo_destino.grid(row=3, column=1, sticky="ew", padx=(0, 12), pady=4)

        self._chk_pendentes = ctk.CTkCheckBox(
            sel_frame,
            text="Mostrar centrais com vínculo pendente",
            variable=self._var_mostrar_pendentes,
            command=self._atualizar_lista_centrais,
        )
        self._chk_pendentes.grid(row=4, column=1, sticky="w", padx=(0, 12), pady=(4, 12))
        sel_frame.columnconfigure(1, weight=1)

        acoes_frame = ctk.CTkFrame(parent, fg_color="transparent")
        acoes_frame.pack(fill="x", padx=6, pady=(4, 2))
        self._btn_recarregar = ctk.CTkButton(
            acoes_frame,
            text="Recarregar projetos e centrais",
            fg_color="gray35",
            command=self._recarregar_listas_async,
            state="disabled",
        )
        self._btn_recarregar.pack(side="left")

        self._btn_json_local = ctk.CTkButton(
            acoes_frame,
            text="Usar .json/.zip local",
            fg_color="gray35",
            command=self._selecionar_json_local,
        )
        self._btn_json_local.pack(side="left", padx=(8, 0))

        self._btn_salvar_debug: Optional[ctk.CTkButton] = None
        if self.debug:
            self._btn_salvar_debug = ctk.CTkButton(
                acoes_frame,
                text="Salvar Debug Rede",
                fg_color="#374151",
                hover_color="#4B5563",
                command=self._salvar_debug_rede,
                state="disabled",
            )
            self._btn_salvar_debug.pack(side="left", padx=(8, 0))

        self._lbl_reclone = ctk.CTkLabel(acoes_frame, text="", font=ctk.CTkFont(size=11), text_color="#60A5FA")
        self._lbl_reclone.pack(side="left", padx=(10, 0))

        self._btn_clonar = ctk.CTkButton(
            parent,
            text="Extrair e Revisar Materiais para Nova Central",
            height=42,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._iniciar_clone,
        )
        self._btn_clonar.pack(fill="x", padx=6, pady=10)

        self._barra = ctk.CTkProgressBar(parent)
        self._barra.pack(fill="x", padx=6, pady=(0, 6))
        self._barra.set(0)

        self._log_box = ctk.CTkTextbox(parent, height=190)
        self._log_box.pack(fill="both", expand=True, padx=6, pady=(4, 6))
        self._log("Pronto. " + ("Dados de demonstração carregados." if self.demo else "Faça login para listar seus projetos e centrais."))

    def _montar_aba_historico(self, parent: ctk.CTkFrame) -> None:
        topo = ctk.CTkFrame(parent, fg_color="transparent")
        topo.pack(fill="x", padx=6, pady=(6, 4))
        self._lbl_hist_info = ctk.CTkLabel(
            topo,
            text="Serviços já capturados pelo cloner:",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self._lbl_hist_info.pack(side="left")
        ctk.CTkButton(
            topo,
            text="Atualizar lista",
            width=120,
            height=28,
            fg_color="gray35",
            command=self._atualizar_lista_capturados,
        ).pack(side="right")

        self._lista_capturados = ctk.CTkScrollableFrame(parent)
        self._lista_capturados.pack(fill="both", expand=True, padx=6, pady=6)

    def _atualizar_lista_capturados(self) -> None:
        for w in self._lista_capturados.winfo_children():
            w.destroy()

        itens = self.historico_storage.listar()
        criados = sum(1 for i in itens if i.get("status") == "criado")
        pendentes = len(itens) - criados
        self._lbl_hist_info.configure(
            text=f"{len(itens)} serviço(s) capturado(s)  |  {criados} criado(s)  ·  {pendentes} pendente(s)  ·  envio direto pela API integrado"
        )

        if not itens:
            ctk.CTkLabel(
                self._lista_capturados,
                text="Nenhum serviço capturado ainda.\nAo clonar um projeto, ele ficará salvo aqui para você revisar, criar o serviço ou trocar a central depois.",
                text_color="#9CA3AF",
                justify="center",
            ).pack(pady=40)
            return

        for item in itens:
            card = ctk.CTkFrame(self._lista_capturados, corner_radius=10, fg_color="#1E242D", border_width=1, border_color="#303846")
            card.pack(fill="x", padx=6, pady=6)

            status = item.get("status", "pendente")
            eh_criado = status == "criado"
            badge_txt = " ✓ Criado " if eh_criado else " ○ Pendente "
            badge_cor = "#1F6F43" if eh_criado else "#B45309"

            linha1 = ctk.CTkFrame(card, fg_color="transparent")
            linha1.pack(fill="x", padx=12, pady=(10, 2))
            ctk.CTkLabel(
                linha1,
                text=badge_txt,
                fg_color=badge_cor,
                corner_radius=5,
                font=ctk.CTkFont(size=10, weight="bold"),
                text_color="white",
            ).pack(side="left", padx=(0, 8))
            ctk.CTkLabel(
                linha1,
                text=str(item.get("titulo") or f"Serviço #{item.get('projeto_origem_id', '')}"),
                font=ctk.CTkFont(size=13, weight="bold"),
            ).pack(side="left")
            ctk.CTkLabel(
                linha1,
                text=str(item.get("capturado_em", ""))[:16].replace("T", " "),
                font=ctk.CTkFont(size=11),
                text_color="#9CA3AF",
            ).pack(side="right")

            sid_txt = f"  ·  Serviço #{item.get('servico_criado_id')}" if item.get("servico_criado_id") else ""
            detalhe = (
                f"{item.get('central_origem_nome', '-')}  →  {item.get('central_destino_nome', '-')}{sid_txt}  |  "
                f"{item.get('total_modulos', 0)} módulo(s)  ·  {item.get('total_pecas_linhas', 0)} linhas "
                f"({item.get('total_pecas_reais', 0)} pçs)  ·  "
                f"{item.get('materiais_substituidos', 0)} subst. / {item.get('materiais_exatos', 0)} exatos"
            )
            ctk.CTkLabel(
                card,
                text=detalhe,
                font=ctk.CTkFont(size=11),
                text_color="#9CA3AF",
                anchor="w",
                justify="left",
            ).pack(anchor="w", padx=12, pady=(2, 8))

            btns = ctk.CTkFrame(card, fg_color="transparent")
            btns.pack(fill="x", padx=12, pady=(0, 10))
            rid = str(item["id"])
            ctk.CTkButton(
                btns,
                text="Ver resumo",
                width=96,
                height=28,
                fg_color="#374151",
                command=lambda r=item: self._abrir_resumo_historico(r),
            ).pack(side="left", padx=(0, 6))
            ctk.CTkButton(
                btns,
                text="Comparar peças",
                width=116,
                height=28,
                fg_color="#2563EB",
                command=lambda r=item: self._comparar_pecas_historico(r),
            ).pack(side="left", padx=(0, 6))
            ctk.CTkButton(
                btns,
                text="Trocar central",
                width=110,
                height=28,
                command=lambda r=item: self._preparar_reclone_outra_central(r),
            ).pack(side="left", padx=(0, 6))
            if not eh_criado:
                ctk.CTkButton(
                    btns,
                    text="Criar na central",
                    width=120,
                    height=28,
                    fg_color="#1F6F43",
                    command=lambda r=item: self._tratar_solicitacao_criar_servico(
                        str(r["id"]), str(r.get("central_destino_nome") or "")
                    ),
                ).pack(side="left", padx=(0, 6))
            ctk.CTkButton(
                btns,
                text="Marcar pendente" if eh_criado else "Marcar criado",
                width=120,
                height=28,
                fg_color="#4B5563",
                command=lambda i=rid, c=eh_criado: self._alternar_status_capturado(i, c),
            ).pack(side="left", padx=(0, 6))
            ctk.CTkButton(
                btns,
                text="Remover",
                width=80,
                height=28,
                fg_color="#7F1D1D",
                hover_color="#991B1B",
                command=lambda i=rid: self._remover_capturado(i),
            ).pack(side="right")

    def _abrir_resumo_historico(self, item: Dict[str, Any]) -> None:
        dlg = DialogoResumoClone(
            self,
            titulo=str(item.get("titulo") or "Serviço Capturado"),
            central_origem=str(item.get("central_origem_nome") or "-"),
            central_destino=str(item.get("central_destino_nome") or "-"),
            modalidade=str(item.get("modalidade") or "servico_com_modulos"),
            total_modulos=int(item.get("total_modulos") or 0),
            campos_remapeados=int(item.get("campos_modulo_substituidos") or 0),
            total_pecas_linhas=int(item.get("total_pecas_linhas") or 0),
            total_pecas_reais=int(item.get("total_pecas_reais") or 0),
            materiais_exatos=int(item.get("materiais_exatos") or 0),
            materiais_substituidos=int(item.get("materiais_substituidos") or 0),
            materiais_ignorados=int(item.get("materiais_ignorados") or 0),
            mapeamentos=dict(item.get("mapeamentos_aplicados") or {}),
            arquivo_exportado=item.get("arquivo_exportado"),
            arquivo_modulos_replay=item.get("arquivo_modulos_replay"),
            modo_pergunta=(item.get("status") != "criado"),
        )
        self.wait_window(dlg)
        if dlg.acao == "criar":
            self._tratar_solicitacao_criar_servico(str(item["id"]), str(item.get("central_destino_nome") or ""))

    def _tratar_solicitacao_criar_servico(self, registro_id: str, central_nome: str) -> None:
        item = self.historico_storage.obter(registro_id)
        if not item:
            messagebox.showwarning("Registro não encontrado", "Este serviço não foi encontrado na lista local.")
            return

        arq = item.get("arquivo_exportado")
        if not arq or not Path(arq).exists():
            messagebox.showwarning(
                "Snapshot não encontrado",
                "O arquivo JSON deste serviço não foi encontrado no disco.\n"
                "Refaça a clonagem na aba 'Clonar Serviço'.",
            )
            return

        if self.demo:
            messagebox.showinfo(
                "Modo demonstração",
                f"No modo real, o projeto seria criado diretamente em '{central_nome}' pela API.",
            )
            return

        if not self.client:
            messagebox.showwarning(
                "Conecte ao CorteCloud",
                "Clique em 'Conectar' na aba 'Clonar Serviço' antes de criar o projeto na central.",
            )
            return

        if not messagebox.askyesno(
            "Criar serviço na central",
            f"Criar e enviar agora o serviço '{item.get('titulo', '')}' diretamente para '{central_nome}'?",
        ):
            return

        central_id = str(item.get("central_destino_id") or "").strip()
        central_destino = next(
            (c for c in self.todas_centrais if c.id == central_id or c.nome == central_nome),
            Central(id=central_id, nome=central_nome),
        )
        self._tabs.set("Clonar Serviço")
        self._set_ui_ocupado(True)
        self._set_progresso(f"Criando serviço em '{central_destino.nome}'...", 10)
        self._log(f"Iniciando criação direta na central '{central_destino.nome}'...")

        def worker_criar() -> None:
            try:
                projeto = carregar_projeto_json(Path(arq))
                res = self.client.criar_servico_hellomob_via_api(
                    projeto=projeto,
                    central_destino=central_destino,
                    ao_logar=self._log,
                )
                service_id = str(res.get("service_id") or "")
                url = str(res.get("url") or "")
                self.historico_storage.marcar_status(registro_id, "criado", servico_criado_id=service_id)

                def on_ok() -> None:
                    self._barra.set(1.0)
                    self._atualizar_lista_capturados()
                    messagebox.showinfo(
                        "Serviço criado com sucesso!",
                        f"Serviço #{service_id} criado e salvo em '{central_destino.nome}'.\n\n"
                        f"Módulos enviados: {res.get('modulos_enviados', 0)}\n"
                        f"URL: {url}",
                    )

                self.after(0, on_ok)
            except Exception as exc:
                msg = str(exc)
                self._log(f"Erro ao criar serviço na central: {msg}")
                self.after(0, lambda m=msg: messagebox.showerror("Erro ao criar serviço", m))
            finally:
                self._set_ui_ocupado(False)

        self._enviar_para_playwright(worker_criar)

    def _comparar_pecas_historico(self, item: Dict[str, Any]) -> None:
        from .hellomob_parser import comparar_listas_pecas, descompactar_hellomob_zip, parsear_projeto_hellomob

        arq_clone = item.get("arquivo_exportado")
        if not arq_clone or not Path(arq_clone).exists():
            messagebox.showwarning("Snapshot não encontrado", "O JSON deste serviço clonado não está no disco.")
            return

        projeto_clone_local = carregar_projeto_json(Path(arq_clone))
        orig_id = str(item.get("projeto_origem_id") or "").strip()
        dest_id = str(item.get("servico_criado_id") or "").strip()
        orig_nome = str(item.get("central_origem_nome") or "Origem")
        dest_nome = str(item.get("central_destino_nome") or "Destino")

        def exibir_resultado(proj_orig: Projeto, proj_dest: Projeto, label_dest: str) -> None:
            res = comparar_listas_pecas(proj_orig, proj_dest)
            DialogoComparacaoPecas(
                self,
                titulo_origem=f"#{orig_id or 'local'} ({orig_nome})",
                titulo_destino=label_dest,
                resultado=res,
            )

        if self.client and orig_id and not self.demo:
            self._tabs.set("Clonar Serviço")
            self._set_ui_ocupado(True)
            self._log(f"Comparando peças da origem #{orig_id} com {'serviço criado #' + dest_id if dest_id else 'snapshot local'}...")

            def worker_cmp() -> None:
                try:
                    c_orig = Central(id="0", nome=orig_nome)
                    proj_orig = self.client.extrair_projeto(orig_id, c_orig, ao_logar=self._log)
                    if dest_id:
                        try:
                            c_dest = Central(id=str(item.get("central_destino_id") or "0"), nome=dest_nome)
                            proj_dest = self.client.extrair_projeto(dest_id, c_dest, ao_logar=self._log)
                            label_dest = f"#{dest_id} ({dest_nome})"
                        except Exception as exc_d:
                            self._log(f"Aviso: não foi possível baixar destino #{dest_id} ({exc_d}); usando snapshot local.")
                            proj_dest = projeto_clone_local
                            label_dest = f"Snapshot local ({dest_nome})"
                    else:
                        proj_dest = projeto_clone_local
                        label_dest = f"Snapshot local ({dest_nome})"

                    self.after(0, lambda: exibir_resultado(proj_orig, proj_dest, label_dest))
                except Exception as exc:
                    msg = str(exc)
                    self._log(f"Erro ao comparar peças: {msg}")
                    self.after(0, lambda m=msg: messagebox.showerror("Erro ao comparar peças", m))
                finally:
                    self._set_ui_ocupado(False)

            self._enviar_para_playwright(worker_cmp)
            return

        caminho = filedialog.askopenfilename(
            title="Selecione o .json / .json.zip do projeto de origem para comparar",
            filetypes=[("HelloMob JSON / ZIP", "*.json *.zip"), ("Todos os arquivos", "*.*")],
        )
        if not caminho:
            return
        try:
            bruto = Path(caminho).read_bytes()
            data = descompactar_hellomob_zip(bruto)
            c_orig = Central(id="0", nome=orig_nome)
            proj_orig = parsear_projeto_hellomob(data, orig_id or "origem", c_orig)
            exibir_resultado(proj_orig, projeto_clone_local, f"Snapshot local ({dest_nome})")
        except Exception as exc:
            messagebox.showerror("Erro ao ler arquivo de origem", str(exc))

    def _alternar_status_capturado(self, registro_id: str, era_criado: bool) -> None:
        novo = "pendente" if era_criado else "criado"
        self.historico_storage.marcar_status(registro_id, novo)
        self._atualizar_lista_capturados()

    def _remover_capturado(self, registro_id: str) -> None:
        if messagebox.askyesno("Remover registro", "Remover este serviço da lista de capturados?"):
            self.historico_storage.remover(registro_id)
            self._atualizar_lista_capturados()

    def _preparar_reclone_outra_central(self, item: Dict[str, Any]) -> None:
        arq = item.get("arquivo_exportado")
        if not arq or not Path(arq).exists():
            messagebox.showwarning(
                "Snapshot não encontrado",
                "O arquivo JSON deste serviço não foi encontrado no disco.\n"
                "Selecione o projeto novamente na aba 'Clonar Serviço'.",
            )
            return
        try:
            self._projeto_reclone_snapshot = carregar_projeto_json(Path(arq))
        except Exception as exc:
            messagebox.showerror("Erro ao abrir snapshot", str(exc))
            return
        self._lbl_reclone.configure(
            text=f"Reclonando snapshot: {self._projeto_reclone_snapshot.titulo[:30]}"
        )
        self._tabs.set("Clonar Serviço")
        self._log(
            f"Snapshot carregado para trocar central: '{self._projeto_reclone_snapshot.titulo}'. "
            "Escolha a nova Central Destino e clique em 'Extrair e Revisar Materiais'."
        )

    def _restaurar_credenciais_salvas(self) -> None:
        salvas = carregar_credenciais()
        if salvas:
            email, senha = salvas
            self._entry_email.delete(0, "end")
            self._entry_email.insert(0, email)
            self._entry_senha.delete(0, "end")
            self._entry_senha.insert(0, senha)
            self._var_salvar_cred.set(True)

    def _ao_alterar_checkbox_credenciais(self) -> None:
        if not self._var_salvar_cred.get():
            remover_credenciais()
            self._log("Credenciais salvas foram removidas.")

    def _log(self, msg: str) -> None:
        self.after(0, lambda: (self._log_box.insert("end", msg + "\n"), self._log_box.see("end")))

    def _set_progresso(self, msg: str, pct: float) -> None:
        self.after(0, lambda: (self._barra.set(pct / 100.0), self._log_box.insert("end", f"[{pct:3.0f}%] {msg}\n"), self._log_box.see("end")))

    def _tipo_selecionado_codigo(self) -> str:
        label_atual = self._combo_tipo.get()
        for label, codigo in OPCOES_TIPO_PROJETO:
            if label == label_atual:
                return codigo
        return "todos"

    def _atualizar_lista_centrais(self) -> None:
        incluir_pendentes = self._var_mostrar_pendentes.get()
        if incluir_pendentes:
            self.centrais_visiveis = list(self.todas_centrais)
        else:
            self.centrais_visiveis = [c for c in self.todas_centrais if not c.vinculo_pendente]

        if not self.centrais_visiveis:
            self._combo_destino.configure(values=["Nenhuma central encontrada"])
            self._combo_destino.set("Nenhuma central encontrada")
            return

        labels = []
        for c in self.centrais_visiveis:
            tag = " [Vínculo pendente]" if c.vinculo_pendente else ""
            cidade = f" — {c.cidade}" if c.cidade else ""
            labels.append(f"{c.nome}{cidade}{tag}")
        self._combo_destino.configure(values=labels)
        self._combo_destino.set(labels[0])

    def _atualizar_lista_projetos(self) -> None:
        filtro = self._tipo_selecionado_codigo()
        if filtro == "todos":
            self.projetos_visiveis_meta = list(self.projetos_meta)
        else:
            self.projetos_visiveis_meta = [p for p in self.projetos_meta if p.get("tipo") == filtro]

        if not self.projetos_visiveis_meta:
            msg = f"Nenhum projeto encontrado ({self._combo_tipo.get()})"
            self._combo_projeto.configure(values=[msg])
            self._combo_projeto.set(msg)
            return

        nomes_tipo = {
            TipoProjeto.MODULOS.value: "Módulos",
            TipoProjeto.COMPLETO.value: "Completo",
            TipoProjeto.TIRAS.value: "Tiras Full",
            TipoProjeto.OUTRO.value: "Outro",
        }
        labels = []
        for p in self.projetos_visiveis_meta:
            central_txt = f" — {p['central_nome']}" if p.get("central_nome") else ""
            labels.append(f"[{nomes_tipo.get(p.get('tipo', 'outro'), 'Outro')}] {p['titulo']} (#{p['id']}){central_txt}")
        self._combo_projeto.configure(values=labels)
        self._combo_projeto.set(labels[0])

    def _carregar_dados_demo(self) -> None:
        from demo_data import obter_centrais_demo, obter_projetos_demo

        self.todas_centrais = obter_centrais_demo()
        self.projetos_demo = obter_projetos_demo()
        self.projetos_meta = [
            {
                "id": p.id,
                "titulo": p.titulo,
                "tipo": p.modalidade,
                "central_id": p.central_origem.id,
                "central_nome": p.central_origem.nome,
            }
            for p in self.projetos_demo
        ]
        self._atualizar_lista_projetos()
        self._atualizar_lista_centrais()
        self._btn_login.configure(state="disabled", text="Modo Demo")

    def _recarregar_listas_worker(self) -> None:
        if not self.client:
            return
        centrais = self.client.listar_centrais(incluir_pendentes=True)
        projetos = self.client.listar_projetos()
        total_json = self.client.total_respostas_capturadas()
        if self.debug:
            self.client.salvar_debug()

        def aplicar_na_ui() -> None:
            self.todas_centrais = centrais
            self.projetos_meta = projetos
            self._atualizar_lista_centrais()
            self._atualizar_lista_projetos()
            aceitas = sum(1 for c in centrais if not c.vinculo_pendente)
            pendentes = sum(1 for c in centrais if c.vinculo_pendente)
            self._log(
                f"Listas atualizadas: {len(projetos)} projeto(s) | "
                f"{aceitas} central(is) ativa(s) e {pendentes} com vínculo pendente. "
                f"(JSONs capturados: {total_json})"
            )

        self.after(0, aplicar_na_ui)

    def _recarregar_listas_async(self) -> None:
        self._log("Recarregando projetos e centrais do navegador...")
        self._enviar_para_playwright(self._recarregar_listas_worker)

    def _iniciar_login(self) -> None:
        self._btn_login.configure(state="disabled")
        email = self._entry_email.get().strip()
        senha = self._entry_senha.get()

        if self._var_salvar_cred.get() and (email or senha):
            caminho = salvar_credenciais(email, senha)
            self._log(f"Credenciais salvas de forma criptografada em: {caminho}")
        elif not self._var_salvar_cred.get():
            remover_credenciais()

        def worker() -> None:
            try:
                # O navegador só fica visível quando o app é executado com --debug
                mostrar_nav = bool(self.debug)
                self.client = CorteCloudClient(headless=not mostrar_nav, debug=self.debug)
                self._log(
                    "Abrindo navegador visível para login (--debug ativo)..."
                    if mostrar_nav
                    else "Conectando ao CorteCloud em segundo plano..."
                )
                self.client.iniciar()
                ok = self.client.login(email=email, senha=senha)
                if not ok:
                    self._log("Login não detectado dentro do tempo limite.")
                    self.after(0, lambda: self._btn_login.configure(state="normal"))
                    return
                self._log("Login realizado! Aguardando serviços carregarem...")
                self.after(
                    0,
                    lambda: (
                        self._btn_login.configure(text="Conectado", state="disabled"),
                        self._btn_recarregar.configure(state="normal"),
                        (self._btn_salvar_debug.configure(state="normal") if self._btn_salvar_debug is not None else None),
                        self._trazer_foco_janela(),
                    ),
                )
                self._recarregar_listas_worker()
            except Exception as exc:
                self._log(f"Erro ao conectar: {exc}")
                self.after(0, lambda: self._btn_login.configure(state="normal"))

        self._enviar_para_playwright(worker)

    def _resolver_em_lote_threadsafe(
        self,
        itens: List[ItemRevisaoMaterial],
        catalogo_destino: List[Material],
        central_destino: Central,
    ) -> Optional[Dict[str, Tuple[Optional[Material], bool]]]:
        evento = threading.Event()
        holder: List[Optional[Dict[str, Tuple[Optional[Material], bool]]]] = [None]

        def abrir_revisao() -> None:
            dlg = DialogoRevisaoMateriais(self, itens, catalogo_destino, central_destino)
            self.wait_window(dlg)
            holder[0] = dlg.resultado
            evento.set()

        self.after(0, abrir_revisao)
        evento.wait()
        return holder[0]

    def _selecionar_json_local(self) -> None:
        caminho = filedialog.askopenfilename(
            title="Selecionar snapshot HelloMob (.json ou .json.zip)",
            filetypes=[("HelloMob JSON/ZIP", "*.json *.zip"), ("Todos os arquivos", "*.*")],
        )
        if not caminho:
            if self._arquivo_hellomob_local:
                self._arquivo_hellomob_local = None
                self._btn_json_local.configure(text="Usar .json/.zip local")
                self._log("Snapshot local removido; voltando ao download automático.")
            return
        self._arquivo_hellomob_local = caminho
        self._projeto_reclone_snapshot = None
        self._lbl_reclone.configure(text="")
        nome = Path(caminho).name
        self._btn_json_local.configure(text=f"Local: {nome[:24]}")
        self._log(f"Snapshot HelloMob local selecionado: {caminho}")

    def _salvar_debug_rede(self) -> None:
        if not self.client:
            messagebox.showinfo("Aviso", "Conecte-se primeiro para capturar o tráfego de rede.")
            return

        def worker() -> None:
            try:
                assert self.client is not None
                self.client.salvar_debug()
                total_r = self.client.total_respostas_capturadas()
                total_m = len(self.client._captured_module_requests)
                self._log(
                    f"Debug de rede salvo em data/network_debug.json ({total_r} respostas) "
                    f"e data/modules_trace.json ({total_m} requisições POST/PUT/PATCH)."
                )
            except Exception as exc:
                self._log(f"Erro ao salvar debug de rede: {exc}")

        self._enviar_para_playwright(worker)

    def _set_ui_ocupado(self, ocupado: bool, texto_status: str = "Extraindo serviço... aguarde") -> None:
        estado = "disabled" if ocupado else "normal"
        def aplicar() -> None:
            self._btn_clonar.configure(
                state=estado,
                text=texto_status if ocupado else "Extrair e Revisar Materiais para Nova Central",
            )
            self._btn_json_local.configure(state=estado)
            self._combo_tipo.configure(state=estado)
            self._combo_projeto.configure(state=estado)
            self._combo_destino.configure(state=estado)
            self._chk_pendentes.configure(state=estado)
            if not self.demo and self.client is not None:
                self._btn_recarregar.configure(state=estado)
            # Desabilita troca de abas durante a extração
            try:
                self._tabs._segmented_button.configure(state=estado)
            except Exception:
                pass
        self.after(0, aplicar)

    def _iniciar_clone(self) -> None:
        if not self.centrais_visiveis:
            messagebox.showwarning("Seleção incompleta", "Selecione uma central de destino válida.")
            return
        if not self._projeto_reclone_snapshot and not self.projetos_visiveis_meta:
            messagebox.showwarning("Seleção incompleta", "Selecione um projeto e uma central de destino válidos.")
            return

        self._set_ui_ocupado(True, "Extraindo serviço... aguarde")
        proj_label = self._combo_projeto.get()
        dest_label = self._combo_destino.get()
        idx_proj = max(0, self._combo_projeto._values.index(proj_label)) if proj_label in self._combo_projeto._values else 0
        idx_dest = max(0, self._combo_destino._values.index(dest_label)) if dest_label in self._combo_destino._values else 0
        proj_meta = self.projetos_visiveis_meta[idx_proj] if self.projetos_visiveis_meta else {}
        central_destino = self.centrais_visiveis[idx_dest]
        snapshot_reclone = self._projeto_reclone_snapshot

        def worker() -> None:
            try:
                if snapshot_reclone is not None:
                    projeto_origem = snapshot_reclone
                    self._log(f"Usando snapshot salvo '{projeto_origem.titulo}' para '{central_destino.nome}'...")
                    if self.demo:
                        from demo_data import obter_catalogo_destino_demo

                        catalogo_destino = obter_catalogo_destino_demo(central_destino.id)
                    else:
                        if not self.client:
                            self.after(0, lambda: messagebox.showinfo("Aviso", "Conecte-se primeiro para carregar o catálogo da nova central."))
                            return
                        catalogo_destino = self.client.listar_materiais_central(central_destino)
                elif self.demo:
                    from demo_data import obter_catalogo_destino_demo

                    projeto_origem = next((p for p in self.projetos_demo if p.id == proj_meta["id"]), self.projetos_demo[0])
                    catalogo_destino = obter_catalogo_destino_demo(central_destino.id)
                else:
                    if not self.client:
                        self.after(0, lambda: messagebox.showinfo("Aviso", "Conecte-se primeiro ou use --demo."))
                        return
                    central_origem = next(
                        (c for c in self.todas_centrais if c.id == proj_meta.get("central_id") or c.nome == proj_meta.get("central_nome")),
                        self.todas_centrais[0],
                    )
                    self._log(f"Abrindo serviço #{proj_meta['id']} para extrair snapshot HelloMob JSON...")
                    projeto_origem = self.client.extrair_projeto(
                        proj_meta["id"],
                        central_origem,
                        ao_logar=self._log,
                        arquivo_hellomob_local=self._arquivo_hellomob_local,
                    )
                    qtd_total_pecas = sum(p.quantidade for p in projeto_origem.pecas)
                    self._log(
                        f"Extraído: {len(projeto_origem.pecas)} linha(s) ({qtd_total_pecas} peças), "
                        f"{len(projeto_origem.materiais)} material(is), "
                        f"{len(projeto_origem.modulos)} módulo(s)."
                    )
                    catalogo_destino = self.client.listar_materiais_central(central_destino)

                qtd_chapas = sum(1 for m in catalogo_destino if m.tipo.value == "chapa")
                qtd_fitas = sum(1 for m in catalogo_destino if m.tipo.value == "fita")
                qtd_comp = sum(1 for m in catalogo_destino if m.tipo.value == "componente")
                self._log(
                    f"Catálogo carregado para '{central_destino.nome}': "
                    f"{qtd_chapas} chapa(s), {qtd_fitas} fita(s), {qtd_comp} componente(s)."
                )

                cloner = ProjetoCloner()
                novo_projeto, relatorio = cloner.clonar(
                    projeto_origem=projeto_origem,
                    central_destino=central_destino,
                    catalogo_destino=catalogo_destino,
                    resolver_em_lote=self._resolver_em_lote_threadsafe,
                    ao_progredir=self._set_progresso,
                )

                total_pecas_reais = sum(p.quantidade for p in novo_projeto.pecas)
                registro = self.historico_storage.registrar(
                    {
                        "projeto_origem_id": relatorio.projeto_origem_id,
                        "titulo": novo_projeto.titulo,
                        "central_origem_nome": relatorio.central_origem,
                        "central_destino_id": central_destino.id,
                        "central_destino_nome": central_destino.nome,
                        "modalidade": relatorio.modalidade,
                        "total_modulos": relatorio.total_modulos,
                        "campos_modulo_substituidos": relatorio.campos_modulo_substituidos,
                        "total_pecas_linhas": relatorio.total_pecas,
                        "total_pecas_reais": total_pecas_reais,
                        "materiais_exatos": relatorio.materiais_exatos,
                        "materiais_substituidos": relatorio.materiais_substituidos,
                        "materiais_ignorados": relatorio.materiais_ignorados,
                        "mapeamentos_aplicados": relatorio.mapeamentos_aplicados,
                        "arquivo_exportado": relatorio.arquivo_exportado,
                        "arquivo_modulos_replay": relatorio.arquivo_modulos_replay,
                        "status": "pendente",
                    }
                )

                self._log(
                    f"Projeto '{novo_projeto.titulo}' pronto! "
                    f"({relatorio.total_modulos} módulos, {relatorio.campos_modulo_substituidos} campos, "
                    f"{relatorio.materiais_substituidos} substituído(s))."
                )

                def mostrar_resumo() -> None:
                    self._projeto_reclone_snapshot = None
                    self._lbl_reclone.configure(text="")
                    self._atualizar_lista_capturados()
                    dlg = DialogoResumoClone(
                        self,
                        titulo=novo_projeto.titulo,
                        central_origem=relatorio.central_origem,
                        central_destino=relatorio.central_destino,
                        modalidade=relatorio.modalidade,
                        total_modulos=relatorio.total_modulos,
                        campos_remapeados=relatorio.campos_modulo_substituidos,
                        total_pecas_linhas=relatorio.total_pecas,
                        total_pecas_reais=total_pecas_reais,
                        materiais_exatos=relatorio.materiais_exatos,
                        materiais_substituidos=relatorio.materiais_substituidos,
                        materiais_ignorados=relatorio.materiais_ignorados,
                        mapeamentos=relatorio.mapeamentos_aplicados,
                        arquivo_exportado=relatorio.arquivo_exportado,
                        arquivo_modulos_replay=relatorio.arquivo_modulos_replay,
                        modo_pergunta=True,
                    )
                    self.wait_window(dlg)
                    if dlg.acao == "criar":
                        self._tratar_solicitacao_criar_servico(registro["id"], relatorio.central_destino)
                    else:
                        self._log("Salvo na aba 'Serviços Capturados' como Pendente para você decidir depois.")

                self.after(0, mostrar_resumo)
            except CloneCanceladoError as exc:
                self._log(str(exc))
                self.after(0, lambda: self._barra.set(0))
            except Exception as exc:
                self._log(f"Erro na clonagem: {exc}")
            finally:
                self._set_ui_ocupado(False)

        if self.demo:
            threading.Thread(target=worker, daemon=True).start()
        else:
            self._enviar_para_playwright(worker)

    def _ao_fechar(self) -> None:
        if self.client:
            self._pw_queue.put(lambda: self.client.fechar() if self.client else None)
            self._pw_queue.put(None)
        self.destroy()


def executar_gui(demo: bool = False, debug: bool = False) -> None:
    app = CorteCloudClonerApp(demo=demo, debug=debug)
    app.mainloop()
