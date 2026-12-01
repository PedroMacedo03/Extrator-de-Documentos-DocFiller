"""
DocFiller v2.0 — Painel de Todos os Documentos Anexados (Estilo Linear / Raycast)
=================================================================================
Exibe todos os documentos anexados na sessão atual sem sobrepor dados pessoais.
Zero emojis, zero abreviações, zero reticências.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu,
    QPushButton, QVBoxLayout, QWidget
)

from ui.theme_minimal import tokens, svg_icon, minimal_scrollbar_qss
from .entity_panel import format_doc_type_label


class _AttachedDocItemWidget(QFrame):
    """Linha limpa de documento anexado com tipo por extenso, arquivo e botão Excluir."""

    delete_clicked = Signal(int)

    def __init__(self, doc_id: int, doc_type: str, original_name: str, parent=None):
        super().__init__(parent)
        self.doc_id = doc_id
        t = tokens()
        self.setStyleSheet("QFrame { background: transparent; border: none; }")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 10, 8)
        lay.setSpacing(10)

        icon_lbl = QLabel(self)
        icon_lbl.setPixmap(svg_icon("file", t["fg_muted"], 16).pixmap(QSize(16, 16)))
        icon_lbl.setFixedSize(20, 20)
        icon_lbl.setStyleSheet("background: transparent;")
        lay.addWidget(icon_lbl)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        lbl_type = QLabel(format_doc_type_label(doc_type), self)
        lbl_type.setStyleSheet(f"font-weight: 600; font-size: 12px; color: {t['fg']}; background: transparent;")
        text_col.addWidget(lbl_type)

        lbl_name = QLabel(original_name, self)
        lbl_name.setStyleSheet(f"font-size: 11px; color: {t['fg_muted']}; background: transparent;")
        text_col.addWidget(lbl_name)

        lay.addLayout(text_col, 1)

        btn_del = QPushButton("Excluir", self)
        btn_del.setIcon(svg_icon("trash", t["error"], 12))
        btn_del.setIconSize(QSize(12, 12))
        btn_del.setFixedHeight(26)
        btn_del.setCursor(Qt.PointingHandCursor)
        btn_del.setToolTip("Excluir documento permanentemente desta sessão")
        btn_del.setStyleSheet(
            f"QPushButton {{ border: 1px solid {t['border']}; background: {t['card']}; "
            f"color: {t['error']}; border-radius: 5px; font-size: 11px; font-weight: 500; padding: 0 8px; }}"
            f"QPushButton:hover {{ border-color: {t['error']}; background: {t['error_soft']}; }}"
        )
        btn_del.clicked.connect(lambda: self.delete_clicked.emit(self.doc_id))
        lay.addWidget(btn_del)


class AttachedDocsPanel(QFrame):
    """Lista de todos os documentos anexados na sessão (sem exibir dados pessoais)."""

    document_selected = Signal(dict)
    document_delete_requested = Signal(int)
    document_open_external_requested = Signal(str)
    document_reassign_requested = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("AttachedDocsPanel")
        self._docs_cache: List[Dict[str, Any]] = []
        self._init_ui()

    def _init_ui(self):
        t = tokens()
        self.setStyleSheet("QFrame#AttachedDocsPanel { background: transparent; border: none; }" + minimal_scrollbar_qss())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        header_row = QHBoxLayout()
        lbl_info = QLabel("Todos os documentos anexados na sessão. Clique em um item para abrir na prévia.", self)
        lbl_info.setWordWrap(True)
        lbl_info.setStyleSheet(f"font-size: 12px; color: {t['fg_muted']}; background: transparent;")
        header_row.addWidget(lbl_info, 1)

        self.lbl_count = QLabel("0 documentos", self)
        self.lbl_count.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {t['fg_muted']}; "
            f"background: {t['surface_alt']}; border: 1px solid {t['border']}; border-radius: 10px; padding: 2px 8px;"
        )
        header_row.addWidget(self.lbl_count)
        layout.addLayout(header_row)

        card = QFrame(self)
        card.setObjectName("AttachedDocsCard")
        card.setStyleSheet(
            f"QFrame#AttachedDocsCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(4, 4, 4, 4)

        self.docs_list = QListWidget(card)
        self.docs_list.setSpacing(2)
        self.docs_list.setFrameShape(QFrame.NoFrame)
        self.docs_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.docs_list.customContextMenuRequested.connect(self._show_context_menu)
        self.docs_list.itemClicked.connect(self._on_item_clicked)
        self.docs_list.setStyleSheet(
            f"QListWidget {{ background: transparent; border: none; outline: none; }}"
            f"QListWidget::item {{ background: transparent; border-radius: 7px; }}"
            f"QListWidget::item:hover {{ background: {t['card_hover']}; }}"
            f"QListWidget::item:selected {{ background: {t['primary_soft']}; }}"
        )
        card_lay.addWidget(self.docs_list)
        layout.addWidget(card, 1)

    def populate_documents(self, docs: List[Dict[str, Any]]):
        self._docs_cache = docs
        self.docs_list.clear()
        total = len(docs)
        doc_word = "documento" if total == 1 else "documentos"
        self.lbl_count.setText(f"{total} {doc_word}")

        for d in docs:
            doc_id = d["id"]
            doc_type = d.get("document_type") or "OUTROS"
            orig_name = d.get("original_filename") or "Documento"

            item = QListWidgetItem()
            item.setData(Qt.UserRole, d)
            item.setSizeHint(QSize(260, 52))
            widget = _AttachedDocItemWidget(doc_id, doc_type, orig_name, self.docs_list)
            widget.delete_clicked.connect(self.document_delete_requested.emit)
            self.docs_list.addItem(item)
            self.docs_list.setItemWidget(item, widget)

    def _on_item_clicked(self, item: QListWidgetItem):
        doc_dict = item.data(Qt.UserRole)
        if isinstance(doc_dict, dict):
            self.document_selected.emit(doc_dict)

    def _show_context_menu(self, pos):
        item = self.docs_list.itemAt(pos)
        if not item:
            return
        doc_dict = item.data(Qt.UserRole)
        if not isinstance(doc_dict, dict):
            return

        t = tokens()
        doc_id = doc_dict["id"]
        saved_path = doc_dict.get("saved_file_path") or ""

        menu = QMenu(self)
        act_preview = QAction(svg_icon("file", t["fg_muted"], 14), "Abrir na Prévia", self)
        act_preview.triggered.connect(lambda: self.document_selected.emit(doc_dict))
        menu.addAction(act_preview)

        if saved_path:
            act_ext = QAction(svg_icon("external", t["fg_muted"], 14), "Abrir Arquivo no Windows", self)
            act_ext.triggered.connect(lambda: self.document_open_external_requested.emit(saved_path))
            menu.addAction(act_ext)

        act_reassign = QAction(svg_icon("user", t["fg_muted"], 14), "Reatribuir para Outra Pessoa", self)
        act_reassign.triggered.connect(lambda: self.document_reassign_requested.emit(doc_id))
        menu.addAction(act_reassign)

        menu.addSeparator()
        act_del = QAction(svg_icon("trash", t["error"], 14), "Excluir Documento", self)
        act_del.triggered.connect(lambda: self.document_delete_requested.emit(doc_id))
        menu.addAction(act_del)

        menu.exec(self.docs_list.mapToGlobal(pos))
