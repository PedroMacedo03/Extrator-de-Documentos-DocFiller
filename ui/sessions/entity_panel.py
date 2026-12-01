"""
DocFiller v2.0 — Estação Central de Entidades e Dados (Estilo Linear / Raycast)
===============================================================================
Substitui a antiga coluna estreita de 5 blocos empilhados por uma estação limpa
com abas segmentadas:
  - Pessoas (N): Seletor de Pessoas -> Dados Consolidados -> Documentos desta Pessoa
  - Imóveis (N): Seletor de Imóveis -> Dados do Imóvel -> Documentos deste Imóvel
  - Todos os Documentos (N): Lista completa de anexos da sessão (sem sobrepor dados)
Zero emojis, zero abreviações, zero reticências.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu,
    QPushButton, QScrollArea, QSplitter, QStackedWidget, QVBoxLayout, QWidget
)

from core.entity_resolver_gemini import (
    ConsolidatedField, PERSON_DISPLAY_FIELDS, PROPERTY_DISPLAY_FIELDS
)
from ui.theme_minimal import tokens, svg_icon, minimal_scrollbar_qss
from .field_row import AttributeFieldRow
from .session_list_panel import format_datetime_br


DOC_TYPE_FRIENDLY_LABELS: Dict[str, str] = {
    "RG": "CARTEIRA DE IDENTIDADE",
    "CIN": "CARTEIRA DE IDENTIDADE NACIONAL",
    "CNH": "CARTEIRA NACIONAL DE HABILITAÇÃO",
    "CPF": "COMPROVANTE DE CADASTRO DE PESSOA FÍSICA",
    "NASCIMENTO": "CERTIDÃO DE NASCIMENTO",
    "CASAMENTO": "CERTIDÃO DE CASAMENTO",
    "OBITO": "CERTIDÃO DE ÓBITO",
    "ESCRITURA": "ESCRITURA PÚBLICA",
    "ESCRITURA_COMPRA_VENDA": "ESCRITURA DE COMPRA E VENDA",
    "IPTU": "IMPOSTO PREDIAL E TERRITORIAL URBANO",
    "CERTIDAO_IMOVEL": "CERTIDÃO DE MATRÍCULA DE IMÓVEL",
    "TITULO_ELEITOR": "TÍTULO DE ELEITOR",
    "PASSAPORTE": "PASSAPORTE",
    "CERTIFICADO_RESERVISTA": "CERTIFICADO DE RESERVISTA",
    "CARTAO_SUS": "CARTÃO NACIONAL DE SAÚDE",
    "CARTEIRA_ESTUDANTE_DNE": "CARTEIRA DE IDENTIFICAÇÃO ESTUDANTIL",
    "CARTEIRA_CONSELHO": "CARTEIRA DE CONSELHO PROFISSIONAL",
    "IDENTIDADE_FUNCIONAL": "IDENTIDADE FUNCIONAL",
    "CERTIFICADO_DIPLOMA": "CERTIFICADO OU DIPLOMA",
    "CTPS": "CARTEIRA DE TRABALHO E PREVIDÊNCIA SOCIAL",
    "OUTROS": "DOCUMENTO",
}


def format_doc_type_label(doc_type: str) -> str:
    t = str(doc_type or "OUTROS").strip().upper()
    return DOC_TYPE_FRIENDLY_LABELS.get(t, t)


def _create_card_header(
    title: str,
    subtitle: str = "",
    right_widget: Optional[QWidget] = None,
    parent: Optional[QWidget] = None,
) -> QFrame:
    """Cabeçalho limpo de cartão interno (estilo Linear)."""
    t = tokens()
    frame = QFrame(parent)
    frame.setStyleSheet(
        f"QFrame {{ background: transparent; border: none; border-bottom: 1px solid {t['border']}; }}"
    )
    lay = QHBoxLayout(frame)
    lay.setContentsMargins(14, 9, 12, 9)
    lay.setSpacing(8)

    lbl = QLabel(title.upper(), frame)
    lbl.setStyleSheet(
        f"font-weight: 700; font-size: 11px; letter-spacing: 0.7px; color: {t['fg_muted']}; border: none; background: transparent;"
    )
    lay.addWidget(lbl)
    lay.addStretch(1)

    if subtitle:
        sub = QLabel(subtitle, frame)
        sub.setStyleSheet(f"font-size: 11px; color: {t['fg_subtle']}; border: none; background: transparent;")
        lay.addWidget(sub)

    if right_widget is not None:
        lay.addWidget(right_widget)

    return frame


class SessionEntityPanel(QFrame):
    """
    Painel Central de Entidades e Dados com Abas Segmentadas:
      0: Pessoas (Pessoas -> Dados Consolidados -> Documentos desta Pessoa)
      1: Imóveis (Imóveis -> Dados do Imóvel -> Documentos deste Imóvel)
      2: Todos os Documentos (AttachedDocsPanel integrado)
    """

    person_selected = Signal(int)
    property_selected = Signal(int)
    document_selected = Signal(dict)

    person_override_saved = Signal(int, str, object)
    property_override_saved = Signal(int, str, object)
    value_copied = Signal(str, str)

    person_add_requested = Signal()
    person_rename_requested = Signal(int)
    person_merge_requested = Signal(int)
    person_delete_requested = Signal(int)

    property_rename_requested = Signal(int)
    property_delete_requested = Signal(int)

    document_reassign_requested = Signal(int)
    document_delete_requested = Signal(int)
    document_open_external_requested = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("SessionEntityPanel")
        self.setMinimumWidth(380)

        self._current_person_id: Optional[int] = None
        self._current_property_id: Optional[int] = None
        self._persons_cache: List[Dict[str, Any]] = []
        self._properties_cache: List[Dict[str, Any]] = []
        self._active_tab_index: int = 0

        self.person_field_rows: Dict[str, AttributeFieldRow] = {}
        self.property_field_rows: Dict[str, AttributeFieldRow] = {}
        self._all_field_rows: List[AttributeFieldRow] = []

        self._init_ui()

    def _init_ui(self):
        from .attached_docs_panel import AttachedDocsPanel

        t = tokens()
        self.setStyleSheet(
            f"QFrame#SessionEntityPanel {{ background-color: {t['bg']}; border-right: 1px solid {t['border']}; }}"
            + minimal_scrollbar_qss()
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Barra de Abas Segmentadas (Pessoas | Imóveis | Todos os Documentos) ──
        tab_bar_frame = QFrame(self)
        tab_bar_frame.setStyleSheet(
            f"QFrame {{ background: {t['bg']}; border-bottom: 1px solid {t['border']}; }}"
        )
        tab_bar_lay = QHBoxLayout(tab_bar_frame)
        tab_bar_lay.setContentsMargins(16, 10, 16, 10)
        tab_bar_lay.setSpacing(8)

        seg_box = QFrame(tab_bar_frame)
        seg_box.setObjectName("SegmentedControl")
        seg_box.setStyleSheet(
            f"QFrame#SegmentedControl {{ background: {t['sidebar']}; border: 1px solid {t['border']}; border-radius: 8px; }}"
        )
        seg_lay = QHBoxLayout(seg_box)
        seg_lay.setContentsMargins(3, 3, 3, 3)
        seg_lay.setSpacing(2)

        self.btn_tab_persons = QPushButton("Pessoas (0)", seg_box)
        self.btn_tab_persons.setIcon(svg_icon("user", t["primary"], 14))
        self.btn_tab_persons.setIconSize(QSize(14, 14))
        self.btn_tab_persons.setFixedHeight(28)
        self.btn_tab_persons.setCursor(Qt.PointingHandCursor)
        self.btn_tab_persons.clicked.connect(lambda: self.set_active_tab(0))
        seg_lay.addWidget(self.btn_tab_persons)

        self.btn_tab_properties = QPushButton("Imóveis (0)", seg_box)
        self.btn_tab_properties.setIcon(svg_icon("home", t["warning"], 14))
        self.btn_tab_properties.setIconSize(QSize(14, 14))
        self.btn_tab_properties.setFixedHeight(28)
        self.btn_tab_properties.setCursor(Qt.PointingHandCursor)
        self.btn_tab_properties.clicked.connect(lambda: self.set_active_tab(1))
        seg_lay.addWidget(self.btn_tab_properties)

        self.btn_tab_all_docs = QPushButton("Todos os Documentos (0)", seg_box)
        self.btn_tab_all_docs.setIcon(svg_icon("file", t["fg_muted"], 14))
        self.btn_tab_all_docs.setIconSize(QSize(14, 14))
        self.btn_tab_all_docs.setFixedHeight(28)
        self.btn_tab_all_docs.setCursor(Qt.PointingHandCursor)
        self.btn_tab_all_docs.clicked.connect(lambda: self.set_active_tab(2))
        seg_lay.addWidget(self.btn_tab_all_docs)

        tab_bar_lay.addWidget(seg_box)
        tab_bar_lay.addStretch(1)
        root.addWidget(tab_bar_frame)

        # ── Pilha de Conteúdo (QStackedWidget) ──
        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)

        splitter_qss = (
            f"QSplitter::handle:vertical {{ background: transparent; height: 8px; }}"
            f"QSplitter::handle:vertical:hover {{ background: {t['primary_soft']}; border-radius: 3px; }}"
        )

        # =================================================================
        # ABA 0: PESSOAS (Pessoas -> Dados Consolidados -> Documentos)
        # =================================================================
        persons_page = QWidget(self.stack)
        persons_page_lay = QVBoxLayout(persons_page)
        persons_page_lay.setContentsMargins(16, 14, 16, 14)
        persons_page_lay.setSpacing(0)

        self.persons_splitter = QSplitter(Qt.Vertical, persons_page)
        self.persons_splitter.setChildrenCollapsible(False)
        self.persons_splitter.setStyleSheet(splitter_qss)

        # 1. Cartão PESSOAS
        sec_persons = QFrame(self.persons_splitter)
        sec_persons.setObjectName("MinimalCard")
        sec_persons.setStyleSheet(
            f"QFrame#MinimalCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        lay_persons = QVBoxLayout(sec_persons)
        lay_persons.setContentsMargins(0, 0, 0, 6)
        lay_persons.setSpacing(4)

        self.btn_add_person = QPushButton("Nova Pessoa", sec_persons)
        self.btn_add_person.setIcon(svg_icon("plus", t["primary"], 13))
        self.btn_add_person.setIconSize(QSize(13, 13))
        self.btn_add_person.setFixedHeight(24)
        self.btn_add_person.setCursor(Qt.PointingHandCursor)
        self.btn_add_person.setToolTip("Adicionar nova pessoa manualmente nesta sessão")
        self.btn_add_person.setStyleSheet(
            f"QPushButton {{ border: 1px solid {t['border']}; background: {t['surface_alt']}; "
            f"color: {t['fg']}; border-radius: 5px; font-size: 11px; font-weight: 500; padding: 0 8px; }}"
            f"QPushButton:hover {{ border-color: {t['primary']}; color: {t['primary']}; }}"
        )
        self.btn_add_person.clicked.connect(self.person_add_requested.emit)
        lay_persons.addWidget(_create_card_header("Pessoas", right_widget=self.btn_add_person, parent=sec_persons))

        self.persons_list = QListWidget(sec_persons)
        self.persons_list.setSpacing(3)
        self.persons_list.setMinimumHeight(56)
        self.persons_list.setFrameShape(QFrame.NoFrame)
        self.persons_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.persons_list.customContextMenuRequested.connect(self._show_person_context_menu)
        self.persons_list.currentItemChanged.connect(self._on_person_item_changed)
        self.persons_list.setStyleSheet(self._list_qss(accent=t["primary"]))
        lay_persons.addWidget(self.persons_list, 1)
        self.persons_splitter.addWidget(sec_persons)

        # 2. Cartão DADOS CONSOLIDADOS
        sec_dados = QFrame(self.persons_splitter)
        sec_dados.setObjectName("MinimalCard")
        sec_dados.setStyleSheet(
            f"QFrame#MinimalCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        lay_dados = QVBoxLayout(sec_dados)
        lay_dados.setContentsMargins(0, 0, 0, 0)
        lay_dados.setSpacing(0)
        lay_dados.addWidget(_create_card_header("Dados Consolidados", "Duplo clique copia o valor", parent=sec_dados))

        self.person_dados_scroll = QScrollArea(sec_dados)
        self.person_dados_scroll.setWidgetResizable(True)
        self.person_dados_scroll.setFrameShape(QFrame.NoFrame)
        self.person_dados_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.person_dados_container = QWidget()
        self.person_dados_container.setStyleSheet("background: transparent;")
        self.person_dados_layout = QVBoxLayout(self.person_dados_container)
        self.person_dados_layout.setContentsMargins(0, 0, 0, 0)
        self.person_dados_layout.setSpacing(0)

        for key, label in PERSON_DISPLAY_FIELDS:
            row = AttributeFieldRow(key, label, self.person_dados_container)
            row.row_selected.connect(self._on_any_field_row_selected)
            row.value_copied.connect(self.value_copied.emit)
            row.override_saved.connect(self._on_person_override_saved)
            self.person_field_rows[key] = row
            self._all_field_rows.append(row)
            self.person_dados_layout.addWidget(row)

        self.person_dados_layout.addStretch(1)
        self.person_dados_scroll.setWidget(self.person_dados_container)
        lay_dados.addWidget(self.person_dados_scroll, 1)
        self.persons_splitter.addWidget(sec_dados)

        # 3. Cartão DOCUMENTOS DESTA PESSOA
        sec_person_docs = QFrame(self.persons_splitter)
        sec_person_docs.setObjectName("MinimalCard")
        sec_person_docs.setStyleSheet(
            f"QFrame#MinimalCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        lay_pdocs = QVBoxLayout(sec_person_docs)
        lay_pdocs.setContentsMargins(0, 0, 0, 6)
        lay_pdocs.setSpacing(4)
        self.lbl_person_docs_count = QLabel("0 documentos", sec_person_docs)
        self.lbl_person_docs_count.setStyleSheet(f"font-size: 11px; color: {t['fg_subtle']}; border: none; background: transparent;")
        lay_pdocs.addWidget(_create_card_header("Documentos desta Pessoa", right_widget=self.lbl_person_docs_count, parent=sec_person_docs))

        self.person_docs_list = QListWidget(sec_person_docs)
        self.person_docs_list.setSpacing(2)
        self.person_docs_list.setMinimumHeight(60)
        self.person_docs_list.setFrameShape(QFrame.NoFrame)
        self.person_docs_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.person_docs_list.customContextMenuRequested.connect(self._show_person_doc_context_menu)
        self.person_docs_list.itemClicked.connect(self._on_person_doc_clicked)
        self.person_docs_list.setStyleSheet(self._list_qss(accent=t["primary"]))
        lay_pdocs.addWidget(self.person_docs_list, 1)
        self.persons_splitter.addWidget(sec_person_docs)

        self.persons_splitter.setSizes([120, 290, 150])
        persons_page_lay.addWidget(self.persons_splitter, 1)
        self.stack.addWidget(persons_page)

        # =================================================================
        # ABA 1: IMÓVEIS (Imóveis -> Dados do Imóvel -> Documentos)
        # =================================================================
        props_page = QWidget(self.stack)
        props_page_lay = QVBoxLayout(props_page)
        props_page_lay.setContentsMargins(16, 14, 16, 14)
        props_page_lay.setSpacing(0)

        self.properties_splitter = QSplitter(Qt.Vertical, props_page)
        self.properties_splitter.setChildrenCollapsible(False)
        self.properties_splitter.setStyleSheet(splitter_qss)

        # 1. Cartão IMÓVEIS
        sec_props = QFrame(self.properties_splitter)
        sec_props.setObjectName("MinimalCard")
        sec_props.setStyleSheet(
            f"QFrame#MinimalCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        lay_props = QVBoxLayout(sec_props)
        lay_props.setContentsMargins(0, 0, 0, 6)
        lay_props.setSpacing(4)
        lay_props.addWidget(_create_card_header("Imóveis da Sessão", parent=sec_props))

        self.properties_list = QListWidget(sec_props)
        self.properties_list.setSpacing(3)
        self.properties_list.setMinimumHeight(56)
        self.properties_list.setFrameShape(QFrame.NoFrame)
        self.properties_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.properties_list.customContextMenuRequested.connect(self._show_property_context_menu)
        self.properties_list.currentItemChanged.connect(self._on_property_item_changed)
        self.properties_list.setStyleSheet(self._list_qss(accent=t["warning"]))
        lay_props.addWidget(self.properties_list, 1)
        self.properties_splitter.addWidget(sec_props)

        # 2. Cartão DADOS DO IMÓVEL
        sec_prop_dados = QFrame(self.properties_splitter)
        sec_prop_dados.setObjectName("MinimalCard")
        sec_prop_dados.setStyleSheet(
            f"QFrame#MinimalCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        lay_pdados = QVBoxLayout(sec_prop_dados)
        lay_pdados.setContentsMargins(0, 0, 0, 0)
        lay_pdados.setSpacing(0)
        lay_pdados.addWidget(_create_card_header("Dados do Imóvel", "Duplo clique copia o valor", parent=sec_prop_dados))

        self.prop_dados_scroll = QScrollArea(sec_prop_dados)
        self.prop_dados_scroll.setWidgetResizable(True)
        self.prop_dados_scroll.setFrameShape(QFrame.NoFrame)
        self.prop_dados_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.prop_dados_container = QWidget()
        self.prop_dados_container.setStyleSheet("background: transparent;")
        self.prop_dados_layout = QVBoxLayout(self.prop_dados_container)
        self.prop_dados_layout.setContentsMargins(0, 0, 0, 0)
        self.prop_dados_layout.setSpacing(0)

        for key, label in PROPERTY_DISPLAY_FIELDS:
            row = AttributeFieldRow(key, label, self.prop_dados_container)
            row.row_selected.connect(self._on_any_field_row_selected)
            row.value_copied.connect(self.value_copied.emit)
            row.override_saved.connect(self._on_property_override_saved)
            self.property_field_rows[key] = row
            self._all_field_rows.append(row)
            self.prop_dados_layout.addWidget(row)

        self.prop_dados_layout.addStretch(1)
        self.prop_dados_scroll.setWidget(self.prop_dados_container)
        lay_pdados.addWidget(self.prop_dados_scroll, 1)
        self.properties_splitter.addWidget(sec_prop_dados)

        self.properties_splitter.setSizes([140, 320])
        props_page_lay.addWidget(self.properties_splitter, 1)
        self.stack.addWidget(props_page)

        # =================================================================
        # ABA 2: TODOS OS DOCUMENTOS (AttachedDocsPanel integrado)
        # =================================================================
        docs_page = QWidget(self.stack)
        docs_page_lay = QVBoxLayout(docs_page)
        docs_page_lay.setContentsMargins(16, 14, 16, 14)
        self.attached_docs_panel = AttachedDocsPanel(docs_page)
        self.attached_docs_panel.document_selected.connect(self.document_selected.emit)
        self.attached_docs_panel.document_delete_requested.connect(self.document_delete_requested.emit)
        self.attached_docs_panel.document_open_external_requested.connect(self.document_open_external_requested.emit)
        self.attached_docs_panel.document_reassign_requested.connect(self.document_reassign_requested.emit)
        docs_page_lay.addWidget(self.attached_docs_panel, 1)
        self.stack.addWidget(docs_page)

        # ── Rodapé Discreto de Datas da Sessão ──
        footer = QFrame(self)
        footer.setStyleSheet(
            f"QFrame {{ background: {t['sidebar']}; border-top: 1px solid {t['border']}; }}"
        )
        footer_lay = QHBoxLayout(footer)
        footer_lay.setContentsMargins(16, 8, 16, 8)
        footer_lay.setSpacing(12)

        self.lbl_created_at = QLabel("Criação: Não informado", footer)
        self.lbl_created_at.setStyleSheet(f"font-size: 11px; color: {t['fg_muted']}; border: none; background: transparent;")
        footer_lay.addWidget(self.lbl_created_at)

        footer_lay.addStretch(1)

        self.lbl_updated_at = QLabel("Última alteração: Não informado", footer)
        self.lbl_updated_at.setStyleSheet(f"font-size: 11px; color: {t['fg_muted']}; border: none; background: transparent;")
        footer_lay.addWidget(self.lbl_updated_at)

        root.addWidget(footer)

        # Compatibilidade com atributo domain_splitter caso algum teste inspecione
        self.domain_splitter = self.persons_splitter
        self.set_active_tab(0)

    @staticmethod
    def _list_qss(accent: str) -> str:
        t = tokens()
        return (
            f"QListWidget {{ background: transparent; border: none; outline: none; padding: 4px 8px; }}"
            f"QListWidget::item {{ color: {t['fg']}; font-size: 12px; padding: 7px 10px; "
            f"border: 1px solid transparent; border-radius: 6px; }}"
            f"QListWidget::item:hover {{ background: {t['card_hover']}; }}"
            f"QListWidget::item:selected {{ background: {t['sidebar']}; border: 1px solid {accent}; font-weight: 600; }}"
        )

    def set_active_tab(self, index: int):
        self._active_tab_index = index
        self.stack.setCurrentIndex(index)
        t = tokens()
        tabs = [self.btn_tab_persons, self.btn_tab_properties, self.btn_tab_all_docs]
        for idx, btn in enumerate(tabs):
            if idx == index:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t['card']}; color: {t['fg']}; border: 1px solid {t['border']}; "
                    f"border-radius: 6px; padding: 0 12px; font-size: 12px; font-weight: 600; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {t['fg_muted']}; border: 1px solid transparent; "
                    f"border-radius: 6px; padding: 0 12px; font-size: 12px; font-weight: 500; }}"
                    f"QPushButton:hover {{ color: {t['fg']}; }}"
                )

    def set_session_dates(self, created_at: Any, updated_at: Any):
        self.lbl_created_at.setText(f"Criação: {format_datetime_br(created_at)}")
        self.lbl_updated_at.setText(f"Última alteração: {format_datetime_br(updated_at)}")

    def set_all_documents(self, docs: List[Dict[str, Any]]):
        self.attached_docs_panel.populate_documents(docs)
        self.btn_tab_all_docs.setText(f"Todos os Documentos ({len(docs)})")

    def populate_persons(
        self,
        persons: List[Dict[str, Any]],
        selected_person_id: Optional[int] = None,
    ) -> Optional[int]:
        self._persons_cache = persons
        self.btn_tab_persons.setText(f"Pessoas ({len(persons)})")
        self.persons_list.blockSignals(True)
        self.persons_list.clear()

        target_row = 0
        for idx, p in enumerate(persons):
            pid = p["id"]
            name = p.get("display_name") or "PESSOA SEM NOME"
            cpf_key = p.get("cpf_key") or ""
            doc_count = int(p.get("doc_count", 0) or 0)
            doc_word = "documento" if doc_count == 1 else "documentos"
            cpf_fmt = f"   ·   {cpf_key[:3]}.{cpf_key[3:6]}.{cpf_key[6:9]}-{cpf_key[9:]}" if len(cpf_key) == 11 else ""
            item = QListWidgetItem(f"{name}{cpf_fmt}   ({doc_count} {doc_word})")
            item.setData(Qt.UserRole, pid)
            self.persons_list.addItem(item)

            if selected_person_id is not None and pid == selected_person_id:
                target_row = idx

        self.persons_list.blockSignals(False)

        if persons:
            self.persons_list.setCurrentRow(target_row)
            self._current_person_id = persons[target_row]["id"]
            return self._current_person_id
        else:
            self._current_person_id = None
            self.display_person_fields([])
            self.populate_person_documents([])
            return None

    def display_person_fields(self, fields: List[ConsolidatedField]):
        field_map = {f.key: f for f in fields}
        for key, row in self.person_field_rows.items():
            row.set_field(field_map.get(key))

    def populate_person_documents(self, docs: List[Dict[str, Any]]):
        self.person_docs_list.clear()
        total = len(docs)
        doc_word = "documento" if total == 1 else "documentos"
        self.lbl_person_docs_count.setText(f"{total} {doc_word}")

        t = tokens()
        for d in docs:
            doc_type = format_doc_type_label(d.get("document_type") or "OUTROS")
            orig_name = d.get("original_filename") or "Documento"
            item = QListWidgetItem(svg_icon("file", t["fg_muted"], 14), f"{doc_type}   —   {orig_name}")
            item.setData(Qt.UserRole, d)
            self.person_docs_list.addItem(item)

    def populate_properties(
        self,
        properties: List[Dict[str, Any]],
        selected_property_id: Optional[int] = None,
    ) -> Optional[int]:
        self._properties_cache = properties
        self.btn_tab_properties.setText(f"Imóveis ({len(properties)})")
        self.properties_list.blockSignals(True)
        self.properties_list.clear()

        target_row = 0
        for idx, prop in enumerate(properties):
            prid = prop["id"]
            label = prop.get("label") or "IMÓVEL SEM IDENTIFICAÇÃO"
            doc_count = int(prop.get("doc_count", 0) or 0)
            doc_word = "documento" if doc_count == 1 else "documentos"
            item = QListWidgetItem(f"{label}   ({doc_count} {doc_word})")
            item.setData(Qt.UserRole, prid)
            self.properties_list.addItem(item)

            if selected_property_id is not None and prid == selected_property_id:
                target_row = idx

        self.properties_list.blockSignals(False)

        if properties:
            self.properties_list.setCurrentRow(target_row)
            self._current_property_id = properties[target_row]["id"]
            return self._current_property_id
        else:
            self._current_property_id = None
            self.display_property_fields([])
            return None

    def display_property_fields(self, fields: List[ConsolidatedField]):
        field_map = {f.key: f for f in fields}
        for key, row in self.property_field_rows.items():
            row.set_field(field_map.get(key))

    def _on_any_field_row_selected(self, clicked_row: AttributeFieldRow):
        for row in self._all_field_rows:
            row.set_selected(row is clicked_row)

    def _on_person_item_changed(self, current: Optional[QListWidgetItem], _prev: Optional[QListWidgetItem]):
        if current is not None:
            pid = current.data(Qt.UserRole)
            if pid is not None:
                self._current_person_id = int(pid)
                self.person_selected.emit(int(pid))

    def _on_property_item_changed(self, current: Optional[QListWidgetItem], _prev: Optional[QListWidgetItem]):
        if current is not None:
            prid = current.data(Qt.UserRole)
            if prid is not None:
                self._current_property_id = int(prid)
                self.property_selected.emit(int(prid))

    def _on_person_doc_clicked(self, item: QListWidgetItem):
        doc_dict = item.data(Qt.UserRole)
        if isinstance(doc_dict, dict):
            self.document_selected.emit(doc_dict)

    def _on_person_override_saved(self, field_key: str, new_value: object):
        if self._current_person_id is not None:
            self.person_override_saved.emit(self._current_person_id, field_key, new_value)

    def _on_property_override_saved(self, field_key: str, new_value: object):
        if self._current_property_id is not None:
            self.property_override_saved.emit(self._current_property_id, field_key, new_value)

    def _show_person_context_menu(self, pos):
        item = self.persons_list.itemAt(pos)
        if not item:
            return
        pid = item.data(Qt.UserRole)
        if pid is None:
            return
        t = tokens()
        menu = QMenu(self)
        act_rename = QAction(svg_icon("edit", t["fg_muted"], 14), "Renomear Pessoa", self)
        act_rename.triggered.connect(lambda: self.person_rename_requested.emit(int(pid)))
        menu.addAction(act_rename)

        if len(self._persons_cache) >= 2:
            act_merge = QAction(svg_icon("user", t["fg_muted"], 14), "Mesclar com Outra Pessoa", self)
            act_merge.triggered.connect(lambda: self.person_merge_requested.emit(int(pid)))
            menu.addAction(act_merge)

        menu.addSeparator()
        act_del = QAction(svg_icon("trash", t["error"], 14), "Excluir Pessoa", self)
        act_del.triggered.connect(lambda: self.person_delete_requested.emit(int(pid)))
        menu.addAction(act_del)
        menu.exec(self.persons_list.mapToGlobal(pos))

    def _show_property_context_menu(self, pos):
        item = self.properties_list.itemAt(pos)
        if not item:
            return
        prid = item.data(Qt.UserRole)
        if prid is None:
            return
        t = tokens()
        menu = QMenu(self)
        act_rename = QAction(svg_icon("edit", t["fg_muted"], 14), "Renomear Imóvel", self)
        act_rename.triggered.connect(lambda: self.property_rename_requested.emit(int(prid)))
        menu.addAction(act_rename)

        menu.addSeparator()
        act_del = QAction(svg_icon("trash", t["error"], 14), "Excluir Imóvel", self)
        act_del.triggered.connect(lambda: self.property_delete_requested.emit(int(prid)))
        menu.addAction(act_del)
        menu.exec(self.properties_list.mapToGlobal(pos))

    def _show_person_doc_context_menu(self, pos):
        item = self.person_docs_list.itemAt(pos)
        if not item:
            return
        doc_dict = item.data(Qt.UserRole)
        if not isinstance(doc_dict, dict):
            return
        t = tokens()
        doc_id = doc_dict["id"]
        saved_path = doc_dict.get("saved_file_path") or ""

        menu = QMenu(self)
        act_prev = QAction(svg_icon("file", t["fg_muted"], 14), "Abrir na Prévia", self)
        act_prev.triggered.connect(lambda: self.document_selected.emit(doc_dict))
        menu.addAction(act_prev)

        if saved_path:
            act_ext = QAction(svg_icon("external", t["fg_muted"], 14), "Abrir Arquivo no Windows", self)
            act_ext.triggered.connect(lambda: self.document_open_external_requested.emit(saved_path))
            menu.addAction(act_ext)

        act_reassign = QAction(svg_icon("user", t["fg_muted"], 14), "Reatribuir para Outra Pessoa", self)
        act_reassign.triggered.connect(lambda: self.document_reassign_requested.emit(int(doc_id)))
        menu.addAction(act_reassign)

        menu.addSeparator()
        act_del = QAction(svg_icon("trash", t["error"], 14), "Excluir Documento", self)
        act_del.triggered.connect(lambda: self.document_delete_requested.emit(int(doc_id)))
        menu.addAction(act_del)
        menu.exec(self.person_docs_list.mapToGlobal(pos))
