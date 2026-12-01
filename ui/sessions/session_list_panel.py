"""
DocFiller v2.0 — Painel Lateral Retrátil de Sessões (Estilo Linear / Raycast)
=============================================================================
- Ordem de criação fixa (seq_number ASC), que nunca muda após alterações.
- Zero emojis: apenas ícones vetoriais SVG e tipografia limpa.
- Zero abreviações e zero reticências.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMenu, QPushButton, QVBoxLayout, QWidget
)

from ui.theme_minimal import tokens, svg_icon, minimal_scrollbar_qss


def format_datetime_br(val: Any) -> str:
    """Formata timestamps do banco no padrão brasileiro HH:MM - DD/MM/AAAA."""
    if not val:
        return "Não informado"
    if isinstance(val, datetime):
        return val.strftime("%H:%M - %d/%m/%Y")
    val_str = str(val).strip()
    try:
        clean = val_str.split(".")[0].replace("T", " ")
        if len(clean) >= 19:
            dt = datetime.strptime(clean[:19], "%Y-%m-%d %H:%M:%S")
            return dt.strftime("%H:%M - %d/%m/%Y")
        elif len(clean) == 10:
            dt = datetime.strptime(clean, "%Y-%m-%d")
            return dt.strftime("%d/%m/%Y")
    except Exception:
        pass
    return val_str


class _SessionItemCard(QFrame):
    """Cartão limpo de uma sessão dentro da lista lateral."""

    def __init__(self, seq: int, name: str, doc_count: int, created_str: str, updated_str: str, parent=None):
        super().__init__(parent)
        self.setObjectName("SessionItemCard")
        t = tokens()
        self.setStyleSheet("QFrame#SessionItemCard { background: transparent; border: none; }")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(6)
        title_prefix = f"#{seq} — {name}" if not name.lower().startswith(f"sessão {seq}") else name
        lbl_title = QLabel(title_prefix, self)
        lbl_title.setStyleSheet(f"font-weight: 600; font-size: 12px; color: {t['fg']}; background: transparent;")
        lbl_title.setWordWrap(False)
        top.addWidget(lbl_title, 1)

        badge = QLabel(str(doc_count), self)
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedHeight(18)
        badge.setMinimumWidth(22)
        badge.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {t['fg_muted']}; "
            f"background: {t['surface_alt']}; border: 1px solid {t['border']}; border-radius: 9px; padding: 0 5px;"
        )
        top.addWidget(badge)
        lay.addLayout(top)

        lbl_created = QLabel(f"Criação: {created_str}", self)
        lbl_created.setStyleSheet(f"font-size: 11px; color: {t['fg_muted']}; background: transparent;")
        lay.addWidget(lbl_created)

        lbl_updated = QLabel(f"Alteração: {updated_str}", self)
        lbl_updated.setStyleSheet(f"font-size: 11px; color: {t['fg_subtle']}; background: transparent;")
        lay.addWidget(lbl_updated)


class SessionListPanel(QFrame):
    """
    Painel retrátil de Sessões:
    Ordem fixa por criação, busca instantânea e ações limpas com ícones SVG.
    """

    session_selected = Signal(int)
    create_requested = Signal()
    rename_requested = Signal(int)
    delete_requested = Signal(int)
    resume_requested = Signal(int)
    search_changed = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("SessionListPanel")
        self.setMinimumWidth(235)
        self.setMaximumWidth(320)
        self._sessions_cache: List[Dict[str, Any]] = []
        self._init_ui()

    def _init_ui(self):
        t = tokens()
        self.setStyleSheet(
            f"QFrame#SessionListPanel {{ background-color: {t['sidebar']}; border-right: 1px solid {t['border']}; }}"
            + minimal_scrollbar_qss()
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # Cabeçalho
        header_row = QHBoxLayout()
        header_lbl = QLabel("SESSÕES", self)
        header_lbl.setStyleSheet(
            f"font-weight: 700; font-size: 11px; letter-spacing: 1px; color: {t['fg_muted']}; background: transparent;"
        )
        header_row.addWidget(header_lbl)
        header_row.addStretch(1)

        self.btn_new = QPushButton("Nova Sessão", self)
        self.btn_new.setIcon(svg_icon("plus", t["primary_fg"], 14))
        self.btn_new.setIconSize(QSize(14, 14))
        self.btn_new.setFixedHeight(28)
        self.btn_new.setCursor(Qt.PointingHandCursor)
        self.btn_new.setToolTip("Criar Nova Sessão")
        self.btn_new.setStyleSheet(
            f"QPushButton {{ background-color: {t['primary']}; color: {t['primary_fg']}; "
            f"border: none; border-radius: 6px; padding: 0 10px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {t['primary_hover']}; }}"
        )
        self.btn_new.clicked.connect(self.create_requested.emit)
        header_row.addWidget(self.btn_new)
        layout.addLayout(header_row)

        # Busca (mantida como self.search_box para compatibilidade com Ctrl+F)
        self.search_box = QLineEdit(self)
        self.search_box.setPlaceholderText("Filtrar sessões")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setFixedHeight(32)
        self.search_box.setStyleSheet(
            f"QLineEdit {{ background-color: {t['bg']}; color: {t['fg']}; "
            f"border: 1px solid {t['border']}; border-radius: 6px; padding: 0 10px; font-size: 12px; }}"
            f"QLineEdit:focus {{ border-color: {t['primary']}; }}"
        )
        self.search_box.textChanged.connect(self.search_changed.emit)
        layout.addWidget(self.search_box)

        # Lista limpa de sessões
        self.session_list = QListWidget(self)
        self.session_list.setSpacing(4)
        self.session_list.setFrameShape(QFrame.NoFrame)
        self.session_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.session_list.customContextMenuRequested.connect(self._show_context_menu)
        self.session_list.currentItemChanged.connect(self._on_item_changed)
        self.session_list.setStyleSheet(
            f"QListWidget {{ background: transparent; border: none; outline: none; }}"
            f"QListWidget::item {{ background: transparent; border: 1px solid transparent; border-radius: 8px; }}"
            f"QListWidget::item:hover {{ background: {t['card_hover']}; border-color: {t['border']}; }}"
            f"QListWidget::item:selected {{ background: {t['card']}; border: 1px solid {t['primary']}; }}"
        )
        layout.addWidget(self.session_list, 1)

        # Rodapé discreto de ações
        actions_row = QHBoxLayout()
        actions_row.setSpacing(6)

        btn_base_qss = (
            f"QPushButton {{ background: {t['card']}; color: {t['fg']}; border: 1px solid {t['border']}; "
            f"border-radius: 6px; font-size: 12px; font-weight: 500; padding: 0 8px; }}"
            f"QPushButton:hover {{ border-color: {t['border_strong']}; background: {t['card_hover']}; }}"
        )

        self.btn_resume = QPushButton("Enviar Documentos", self)
        self.btn_resume.setIcon(svg_icon("upload", t["fg_muted"], 14))
        self.btn_resume.setIconSize(QSize(14, 14))
        self.btn_resume.setFixedHeight(30)
        self.btn_resume.setCursor(Qt.PointingHandCursor)
        self.btn_resume.setStyleSheet(btn_base_qss)
        self.btn_resume.setToolTip("Abrir esta sessão na aba de Upload de Documentos")
        self.btn_resume.clicked.connect(self._emit_resume_current)
        actions_row.addWidget(self.btn_resume, 1)

        self.btn_rename = QPushButton("", self)
        self.btn_rename.setIcon(svg_icon("edit", t["fg_muted"], 14))
        self.btn_rename.setIconSize(QSize(14, 14))
        self.btn_rename.setFixedSize(30, 30)
        self.btn_rename.setCursor(Qt.PointingHandCursor)
        self.btn_rename.setStyleSheet(btn_base_qss)
        self.btn_rename.setToolTip("Renomear sessão selecionada")
        self.btn_rename.clicked.connect(self._emit_rename_current)
        actions_row.addWidget(self.btn_rename)

        self.btn_delete = QPushButton("", self)
        self.btn_delete.setIcon(svg_icon("trash", t["error"], 14))
        self.btn_delete.setIconSize(QSize(14, 14))
        self.btn_delete.setFixedSize(30, 30)
        self.btn_delete.setCursor(Qt.PointingHandCursor)
        self.btn_delete.setStyleSheet(btn_base_qss)
        self.btn_delete.setToolTip("Excluir sessão selecionada")
        self.btn_delete.clicked.connect(self._emit_delete_current)
        actions_row.addWidget(self.btn_delete)

        layout.addLayout(actions_row)

    def populate_sessions(
        self,
        sessions: List[Dict[str, Any]],
        selected_session_id: Optional[int] = None,
    ) -> Optional[int]:
        self._sessions_cache = sessions
        self.session_list.blockSignals(True)
        self.session_list.clear()

        target_row = 0
        for idx, s in enumerate(sessions):
            sid = s["id"]
            seq = s.get("seq_number") or sid
            name = s.get("name") or f"Sessão {seq}"
            doc_count = int(s.get("doc_count", 0) or 0)
            doc_word = "documento" if doc_count == 1 else "documentos"
            created_str = format_datetime_br(s.get("created_at"))
            updated_str = format_datetime_br(s.get("updated_at"))

            item = QListWidgetItem()
            item.setData(Qt.UserRole, sid)
            item.setToolTip(
                f"<b>Ordem Fixa #{seq} — {name}</b><br>"
                f"Quantidade: {doc_count} {doc_word}<br>"
                f"Data de criação: {created_str}<br>"
                f"Última alteração: {updated_str}"
            )
            card = _SessionItemCard(seq, name, doc_count, created_str, updated_str, self.session_list)
            item.setSizeHint(QSize(210, 68))
            self.session_list.addItem(item)
            self.session_list.setItemWidget(item, card)

            if selected_session_id is not None and sid == selected_session_id:
                target_row = idx

        self.session_list.blockSignals(False)

        if sessions:
            self.session_list.setCurrentRow(target_row)
            return sessions[target_row]["id"]
        return None

    def current_session_id(self) -> Optional[int]:
        item = self.session_list.currentItem()
        if item is not None:
            return item.data(Qt.UserRole)
        return None

    def _on_item_changed(self, current: Optional[QListWidgetItem], _previous: Optional[QListWidgetItem]):
        if current is not None:
            sid = current.data(Qt.UserRole)
            if sid is not None:
                self.session_selected.emit(int(sid))

    def _emit_resume_current(self):
        sid = self.current_session_id()
        if sid is not None:
            self.resume_requested.emit(sid)

    def _emit_rename_current(self):
        sid = self.current_session_id()
        if sid is not None:
            self.rename_requested.emit(sid)

    def _emit_delete_current(self):
        sid = self.current_session_id()
        if sid is not None:
            self.delete_requested.emit(sid)

    def _show_context_menu(self, pos):
        item = self.session_list.itemAt(pos)
        if not item:
            return
        sid = item.data(Qt.UserRole)
        if sid is None:
            return

        t = tokens()
        menu = QMenu(self)
        act_resume = QAction(svg_icon("upload", t["fg_muted"], 14), "Retomar Sessão na Aba de Upload", self)
        act_resume.triggered.connect(lambda: self.resume_requested.emit(sid))
        menu.addAction(act_resume)

        act_rename = QAction(svg_icon("edit", t["fg_muted"], 14), "Renomear Sessão Manualmente", self)
        act_rename.triggered.connect(lambda: self.rename_requested.emit(sid))
        menu.addAction(act_rename)

        menu.addSeparator()
        act_del = QAction(svg_icon("trash", t["error"], 14), "Excluir Sessão", self)
        act_del.triggered.connect(lambda: self.delete_requested.emit(sid))
        menu.addAction(act_del)

        menu.exec(self.session_list.mapToGlobal(pos))
