"""
DocFiller v2.0 — Aba de Sessões e Documentos (Layout Minimalista Adaptativo)
============================================================================
Implementa o layout aprovado no protótipo estilo Linear / Raycast:
- Gaveta lateral retrátil de Sessões (recolhe com 1 clique ou Ctrl+B para dar
  máxima largura aos Dados e à Prévia).
- Barra de cabeçalho limpa da sessão ativa + botão Adicionar Documentos.
- Split horizontal generoso (46% Dados com abas Pessoas / Imóveis / Todos os
  Documentos | 54% Prévia limpa do documento sem dados pessoais sobrepostos).
Zero emojis, zero abreviações, zero reticências.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import pymupdf
from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QInputDialog, QLabel, QMessageBox,
    QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget
)

from qfluentwidgets import InfoBar

sys.path.append(str(Path(__file__).parent.parent))
from core.database_gemini import DatabaseManager
from core.entity_resolver_gemini import EntityResolver
from ui.theme_minimal import tokens, svg_icon, minimal_scrollbar_qss
from ui.sessions import (
    SessionEntityPanel,
    SessionListPanel,
)


def resolve_doc_path(file_path: str) -> Optional[Path]:
    if not file_path:
        return None
    p = Path(file_path)
    if p.is_file():
        return p
    proj_root = Path(__file__).resolve().parent.parent
    candidate = proj_root / file_path
    if candidate.is_file():
        return candidate
    cwd_candidate = Path.cwd() / file_path
    if cwd_candidate.is_file():
        return cwd_candidate
    return None


class DocumentPreviewWidget(QFrame):
    """
    Prévia limpa do documento selecionado (alta definição PyMuPDF, zoom, páginas,
    abrir no Windows — totalmente livre de dados pessoais sobrepostos).
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent=parent)
        self.setObjectName("DocumentPreviewWidget")
        self.doc = None
        self.current_page: int = 0
        self.total_pages: int = 0
        self.zoom_factor: float = 1.0
        self.min_zoom: float = 0.4
        self.max_zoom: float = 3.0
        self.zoom_step: float = 0.2
        self.file_path: Optional[str] = None
        self.resolved_path: Optional[Path] = None
        self.original_name: str = ""
        self.doc_type: str = ""
        self._init_ui()

    def _init_ui(self):
        t = tokens()
        self.setStyleSheet(
            f"QFrame#DocumentPreviewWidget {{ background: {t['surface_alt']}; border: none; }}"
            + minimal_scrollbar_qss()
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Barra superior limpa de controles da prévia
        toolbar = QFrame(self)
        toolbar.setFixedHeight(44)
        toolbar.setStyleSheet(
            f"QFrame {{ background: {t['sidebar']}; border-bottom: 1px solid {t['border']}; }}"
        )
        tb_lay = QHBoxLayout(toolbar)
        tb_lay.setContentsMargins(14, 0, 14, 0)
        tb_lay.setSpacing(8)

        file_ico = QLabel(toolbar)
        file_ico.setPixmap(svg_icon("file", t["fg_muted"], 15).pixmap(QSize(15, 15)))
        file_ico.setStyleSheet("background: transparent; border: none;")
        tb_lay.addWidget(file_ico)

        self.lbl_filename = QLabel("Nenhum documento selecionado", toolbar)
        self.lbl_filename.setStyleSheet(
            f"font-size: 12px; font-weight: 600; color: {t['fg']}; background: transparent; border: none;"
        )
        tb_lay.addWidget(self.lbl_filename, 1)

        ctrl_btn_qss = (
            f"QPushButton {{ background: {t['card']}; color: {t['fg']}; border: 1px solid {t['border']}; "
            f"border-radius: 5px; font-size: 12px; font-weight: 500; padding: 0 7px; }}"
            f"QPushButton:hover {{ border-color: {t['primary']}; }}"
            f"QPushButton:disabled {{ opacity: 0.4; }}"
        )

        # Zoom
        self.btn_zoom_out = QPushButton("", toolbar)
        self.btn_zoom_out.setIcon(svg_icon("zoom-out", t["fg_muted"], 14))
        self.btn_zoom_out.setFixedSize(28, 28)
        self.btn_zoom_out.setCursor(Qt.PointingHandCursor)
        self.btn_zoom_out.setToolTip("Diminuir zoom")
        self.btn_zoom_out.setStyleSheet(ctrl_btn_qss)
        self.btn_zoom_out.clicked.connect(self.zoom_out)
        tb_lay.addWidget(self.btn_zoom_out)

        self.lbl_zoom = QLabel("100%", toolbar)
        self.lbl_zoom.setFixedWidth(42)
        self.lbl_zoom.setAlignment(Qt.AlignCenter)
        self.lbl_zoom.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {t['fg_muted']}; background: transparent; border: none;"
        )
        tb_lay.addWidget(self.lbl_zoom)

        self.btn_zoom_in = QPushButton("", toolbar)
        self.btn_zoom_in.setIcon(svg_icon("zoom-in", t["fg_muted"], 14))
        self.btn_zoom_in.setFixedSize(28, 28)
        self.btn_zoom_in.setCursor(Qt.PointingHandCursor)
        self.btn_zoom_in.setToolTip("Aumentar zoom")
        self.btn_zoom_in.setStyleSheet(ctrl_btn_qss)
        self.btn_zoom_in.clicked.connect(self.zoom_in)
        tb_lay.addWidget(self.btn_zoom_in)

        # Paginação
        self.btn_prev = QPushButton("", toolbar)
        self.btn_prev.setIcon(svg_icon("chevron-left", t["fg_muted"], 14))
        self.btn_prev.setFixedSize(28, 28)
        self.btn_prev.setCursor(Qt.PointingHandCursor)
        self.btn_prev.setToolTip("Página anterior")
        self.btn_prev.setStyleSheet(ctrl_btn_qss)
        self.btn_prev.clicked.connect(self.prev_page)
        tb_lay.addWidget(self.btn_prev)

        self.lbl_page = QLabel("Página 0 de 0", toolbar)
        self.lbl_page.setStyleSheet(
            f"font-size: 11px; color: {t['fg_muted']}; background: transparent; border: none; padding: 0 4px;"
        )
        tb_lay.addWidget(self.lbl_page)

        self.btn_next = QPushButton("", toolbar)
        self.btn_next.setIcon(svg_icon("chevron-right", t["fg_muted"], 14))
        self.btn_next.setFixedSize(28, 28)
        self.btn_next.setCursor(Qt.PointingHandCursor)
        self.btn_next.setToolTip("Próxima página")
        self.btn_next.setStyleSheet(ctrl_btn_qss)
        self.btn_next.clicked.connect(self.next_page)
        tb_lay.addWidget(self.btn_next)

        # Abrir no Windows
        self.btn_open_ext = QPushButton("Abrir no Windows", toolbar)
        self.btn_open_ext.setIcon(svg_icon("external", t["fg_muted"], 13))
        self.btn_open_ext.setIconSize(QSize(13, 13))
        self.btn_open_ext.setFixedHeight(28)
        self.btn_open_ext.setCursor(Qt.PointingHandCursor)
        self.btn_open_ext.setStyleSheet(ctrl_btn_qss)
        self.btn_open_ext.clicked.connect(self.open_external)
        tb_lay.addWidget(self.btn_open_ext)

        root.addWidget(toolbar)

        # Canvas da prévia
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setAlignment(Qt.AlignCenter)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        self.image_label = QLabel("Selecione um documento à esquerda para visualizar a prévia", self.scroll_area)
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setStyleSheet(f"color: {t['fg_muted']}; font-size: 13px; padding: 32px;")
        self.scroll_area.setWidget(self.image_label)
        root.addWidget(self.scroll_area, 1)

        self._update_controls_state()

    def load_document(self, file_path: str, original_name: str = "", doc_type: str = ""):
        self.close_document()
        self.file_path = file_path
        self.original_name = original_name or (Path(file_path).name if file_path else "")
        self.doc_type = doc_type
        self.resolved_path = resolve_doc_path(file_path)

        if not self.resolved_path:
            self.lbl_filename.setText(self.original_name or "Arquivo não localizado")
            self.image_label.setText(f"Arquivo não encontrado no disco:\n{file_path}")
            self._update_controls_state()
            return

        self.lbl_filename.setText(self.original_name)
        try:
            ext = self.resolved_path.suffix.lower()
            if ext == ".pdf":
                self.doc = pymupdf.open(str(self.resolved_path))
                self.total_pages = len(self.doc)
            else:
                self.doc = pymupdf.open(str(self.resolved_path))
                self.total_pages = len(self.doc)
            self.current_page = 0
            self.zoom_factor = 1.0
            self._render_current_page()
        except Exception as e:
            self.image_label.setText(f"Não foi possível renderizar a prévia:\n{e}")
        self._update_controls_state()

    def close_document(self):
        if self.doc is not None:
            try:
                self.doc.close()
            except Exception:
                pass
            self.doc = None
        self.total_pages = 0
        self.current_page = 0

    def clear_preview(self):
        self.close_document()
        self.file_path = None
        self.resolved_path = None
        self.lbl_filename.setText("Nenhum documento selecionado")
        self.image_label.setPixmap(QPixmap())
        self.image_label.setText("Selecione um documento à esquerda para visualizar a prévia")
        self._update_controls_state()

    def _render_current_page(self):
        if not self.doc or self.total_pages <= 0:
            return
        page = self.doc.load_page(self.current_page)
        mat = pymupdf.Matrix(1.6 * self.zoom_factor, 1.6 * self.zoom_factor)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888)
        self.image_label.setPixmap(QPixmap.fromImage(img.copy()))
        self.lbl_zoom.setText(f"{int(round(self.zoom_factor * 100))}%")
        self.lbl_page.setText(f"Página {self.current_page + 1} de {self.total_pages}")

    def _update_controls_state(self):
        has_doc = self.doc is not None and self.total_pages > 0
        self.btn_zoom_in.setEnabled(has_doc and self.zoom_factor < self.max_zoom)
        self.btn_zoom_out.setEnabled(has_doc and self.zoom_factor > self.min_zoom)
        self.btn_prev.setEnabled(has_doc and self.current_page > 0)
        self.btn_next.setEnabled(has_doc and self.current_page < self.total_pages - 1)
        self.btn_open_ext.setEnabled(self.resolved_path is not None)
        if not has_doc:
            self.lbl_page.setText("Página 0 de 0")
            self.lbl_zoom.setText("100%")

    def zoom_in(self):
        if self.zoom_factor < self.max_zoom:
            self.zoom_factor = round(min(self.max_zoom, self.zoom_factor + self.zoom_step), 2)
            self._render_current_page()
            self._update_controls_state()

    def zoom_out(self):
        if self.zoom_factor > self.min_zoom:
            self.zoom_factor = round(max(self.min_zoom, self.zoom_factor - self.zoom_step), 2)
            self._render_current_page()
            self._update_controls_state()

    def prev_page(self):
        if self.current_page > 0:
            self.current_page -= 1
            self._render_current_page()
            self._update_controls_state()

    def next_page(self):
        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self._render_current_page()
            self._update_controls_state()

    def open_external(self):
        if self.resolved_path and self.resolved_path.is_file():
            os.startfile(str(self.resolved_path))


class SessionsPage(QWidget):
    """
    Aba 'Sessões e Documentos' redesenhada no estilo Minimalista (Linear / Raycast):
    - Gaveta retrátil de Sessões (col1_sessions)
    - Workspace amplo com cabeçalho da sessão ativa e Split 2 metades (col2_entities | col4_preview)
    """

    resume_session_requested = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent=parent)
        self.setObjectName("SessionsPage")
        self.db = DatabaseManager()
        self.resolver = EntityResolver(self.db)

        self.current_session_id: Optional[int] = None
        self.current_person_id: Optional[int] = None
        self.current_property_id: Optional[int] = None
        self._sessions_cache = []

        self._init_ui()
        self._connect_signals()
        self.load_sessions()

    def _init_ui(self):
        t = tokens()
        self.setStyleSheet(f"QWidget#SessionsPage {{ background-color: {t['bg']}; }}")

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Splitter principal (Gaveta Sessões | Workspace)
        self.splitter = QSplitter(Qt.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setStyleSheet(
            f"QSplitter::handle:horizontal {{ background: transparent; width: 1px; }}"
        )

        # 1. Gaveta Retrátil de Sessões
        self.col1_sessions = SessionListPanel(self.splitter)
        self.search_box = self.col1_sessions.search_box  # Compatibilidade com Ctrl+F
        self.splitter.addWidget(self.col1_sessions)

        # 2. Container do Workspace (Cabeçalho da Sessão + Split Dados | Prévia)
        workspace = QWidget(self.splitter)
        ws_lay = QVBoxLayout(workspace)
        ws_lay.setContentsMargins(0, 0, 0, 0)
        ws_lay.setSpacing(0)

        # Sub-cabeçalho da Sessão Ativa
        sub_header = QFrame(workspace)
        sub_header.setFixedHeight(48)
        sub_header.setStyleSheet(
            f"QFrame {{ background: {t['bg']}; border-bottom: 1px solid {t['border']}; }}"
        )
        sh_lay = QHBoxLayout(sub_header)
        sh_lay.setContentsMargins(14, 0, 16, 0)
        sh_lay.setSpacing(10)

        self.btn_toggle_drawer = QPushButton("", sub_header)
        self.btn_toggle_drawer.setIcon(svg_icon("sidebar", t["fg_muted"], 15))
        self.btn_toggle_drawer.setIconSize(QSize(15, 15))
        self.btn_toggle_drawer.setFixedSize(30, 30)
        self.btn_toggle_drawer.setCursor(Qt.PointingHandCursor)
        self.btn_toggle_drawer.setToolTip("Recolher ou expandir lista de sessões (Ctrl+B)")
        self.btn_toggle_drawer.setStyleSheet(
            f"QPushButton {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 6px; }}"
            f"QPushButton:hover {{ border-color: {t['primary']}; }}"
        )
        self.btn_toggle_drawer.clicked.connect(self.toggle_sessions_drawer)
        sh_lay.addWidget(self.btn_toggle_drawer)

        self.lbl_active_session = QLabel("Nenhuma sessão selecionada", sub_header)
        self.lbl_active_session.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {t['fg']}; background: transparent; border: none;"
        )
        sh_lay.addWidget(self.lbl_active_session)

        self.lbl_session_docs_pill = QLabel("0 documentos", sub_header)
        self.lbl_session_docs_pill.setStyleSheet(
            f"font-size: 11px; font-weight: 500; color: {t['fg_muted']}; "
            f"background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; padding: 2px 9px;"
        )
        sh_lay.addWidget(self.lbl_session_docs_pill)

        sh_lay.addStretch(1)

        self.btn_add_docs_header = QPushButton("Adicionar Documentos", sub_header)
        self.btn_add_docs_header.setIcon(svg_icon("upload", t["fg_muted"], 14))
        self.btn_add_docs_header.setIconSize(QSize(14, 14))
        self.btn_add_docs_header.setFixedHeight(30)
        self.btn_add_docs_header.setCursor(Qt.PointingHandCursor)
        self.btn_add_docs_header.setStyleSheet(
            f"QPushButton {{ background: {t['card']}; color: {t['fg']}; border: 1px solid {t['border']}; "
            f"border-radius: 6px; padding: 0 12px; font-size: 12px; font-weight: 500; }}"
            f"QPushButton:hover {{ border-color: {t['primary']}; }}"
        )
        self.btn_add_docs_header.clicked.connect(self._on_add_docs_header_clicked)
        sh_lay.addWidget(self.btn_add_docs_header)

        ws_lay.addWidget(sub_header)

        # Split Interno Generoso: Entidades/Dados (46%) | Prévia do Documento (54%)
        self.workspace_splitter = QSplitter(Qt.Horizontal, workspace)
        self.workspace_splitter.setChildrenCollapsible(False)
        self.workspace_splitter.setStyleSheet(
            f"QSplitter::handle:horizontal {{ background: transparent; width: 4px; }}"
            f"QSplitter::handle:horizontal:hover {{ background: {t['primary_soft']}; }}"
        )

        self.col2_entities = SessionEntityPanel(self.workspace_splitter)
        # Alias para compatibilidade com código/testes existentes
        self.col3_attached = self.col2_entities.attached_docs_panel
        self.col4_preview = DocumentPreviewWidget(self.workspace_splitter)

        self.workspace_splitter.addWidget(self.col2_entities)
        self.workspace_splitter.addWidget(self.col4_preview)
        self.workspace_splitter.setSizes([470, 560])

        ws_lay.addWidget(self.workspace_splitter, 1)
        self.splitter.addWidget(workspace)
        self.splitter.setSizes([255, 1020])

        root.addWidget(self.splitter, 1)

        # Atalho Ctrl+B para recolher/expandir a gaveta de sessões
        self._shortcut_drawer = QShortcut(QKeySequence("Ctrl+B"), self)
        self._shortcut_drawer.activated.connect(self.toggle_sessions_drawer)

    def toggle_sessions_drawer(self):
        self.col1_sessions.setVisible(self.col1_sessions.isHidden())

    def _connect_signals(self):
        self.col1_sessions.session_selected.connect(self._on_session_selected)
        self.col1_sessions.create_requested.connect(self._on_create_session)
        self.col1_sessions.rename_requested.connect(self._on_rename_session)
        self.col1_sessions.delete_requested.connect(self._on_delete_session)
        self.col1_sessions.resume_requested.connect(self.resume_session_requested.emit)
        self.col1_sessions.search_changed.connect(self._on_search_sessions)

        self.col2_entities.person_selected.connect(self._on_person_selected)
        self.col2_entities.property_selected.connect(self._on_property_selected)
        self.col2_entities.document_selected.connect(self._on_document_selected)
        self.col2_entities.person_override_saved.connect(self._on_person_override_saved)
        self.col2_entities.property_override_saved.connect(self._on_property_override_saved)
        self.col2_entities.value_copied.connect(self._on_value_copied)
        self.col2_entities.person_add_requested.connect(self._on_add_person)
        self.col2_entities.person_rename_requested.connect(self._on_rename_person)
        self.col2_entities.person_merge_requested.connect(self._on_merge_person)
        self.col2_entities.person_delete_requested.connect(self._on_delete_person)
        self.col2_entities.property_rename_requested.connect(self._on_rename_property)
        self.col2_entities.property_delete_requested.connect(self._on_delete_property)
        self.col2_entities.document_reassign_requested.connect(self._on_reassign_document)
        self.col2_entities.document_delete_requested.connect(self._on_delete_document)
        self.col2_entities.document_open_external_requested.connect(self._on_open_external)

    def _on_add_docs_header_clicked(self):
        if self.current_session_id is not None:
            self.resume_session_requested.emit(self.current_session_id)

    def reload_all(self):
        self.load_sessions(target_session_id=self.current_session_id)

    def load_sessions(self, target_session_id: Optional[int] = None, query: str = ""):
        sessions = self.db.get_all_sessions()
        if query:
            q_low = query.strip().lower()
            sessions = [s for s in sessions if q_low in (s.get("name") or "").lower()]

        self._sessions_cache = sessions
        chosen_id = self.col1_sessions.populate_sessions(sessions, selected_session_id=target_session_id)
        if chosen_id is not None:
            self._on_session_selected(chosen_id)
        else:
            self.current_session_id = None
            self.lbl_active_session.setText("Nenhuma sessão encontrada")
            self.lbl_session_docs_pill.setText("0 documentos")
            self.col2_entities.populate_persons([])
            self.col2_entities.populate_properties([])
            self.col2_entities.set_all_documents([])
            self.col4_preview.clear_preview()

    def _on_search_sessions(self, text: str):
        self.load_sessions(target_session_id=self.current_session_id, query=text)

    def _on_session_selected(self, session_id: int):
        self.current_session_id = session_id
        self.resolver.ensure_session_resolved(session_id)

        session_info = self.db.get_session(session_id) or {}
        seq = session_info.get("seq_number") or session_id
        name = session_info.get("name") or f"Sessão {seq}"
        title_str = f"#{seq} — {name}" if not name.lower().startswith(f"sessão {seq}") else name
        self.lbl_active_session.setText(title_str)
        self.col2_entities.set_session_dates(session_info.get("created_at"), session_info.get("updated_at"))

        docs = self.db.get_session_extractions(session_id)
        doc_word = "documento" if len(docs) == 1 else "documentos"
        self.lbl_session_docs_pill.setText(f"{len(docs)} {doc_word}")
        self.col2_entities.set_all_documents(docs)

        persons = self.db.get_session_persons(session_id)
        chosen_pid = self.col2_entities.populate_persons(persons, selected_person_id=self.current_person_id)
        if chosen_pid is not None:
            self._on_person_selected(chosen_pid)

        properties = self.db.get_session_properties(session_id)
        chosen_prid = self.col2_entities.populate_properties(properties, selected_property_id=self.current_property_id)
        if chosen_prid is not None:
            self._on_property_selected(chosen_prid)

        if docs:
            self._on_document_selected(docs[0])
        else:
            self.col4_preview.clear_preview()

    def _on_person_selected(self, person_id: int):
        self.current_person_id = person_id
        fields = self.resolver.consolidate_person_data(person_id)
        self.col2_entities.display_person_fields(fields)
        p_docs = self.db.get_entity_extractions("PERSON", person_id)
        self.col2_entities.populate_person_documents(p_docs)

    def _on_property_selected(self, property_id: int):
        self.current_property_id = property_id
        fields = self.resolver.consolidate_property_data(property_id)
        self.col2_entities.display_property_fields(fields)

    def _on_document_selected(self, doc_dict: Dict[str, Any]):
        self.col4_preview.load_document(
            file_path=doc_dict.get("saved_file_path") or "",
            original_name=doc_dict.get("original_filename") or "",
            doc_type=doc_dict.get("document_type") or "",
        )

    def _on_person_override_saved(self, person_id: int, field_key: str, new_value: object):
        self.db.set_entity_override("PERSON", person_id, field_key, new_value)
        if self.current_session_id is not None:
            self.db.touch_session(self.current_session_id)
            s = self.db.get_session(self.current_session_id) or {}
            self.col2_entities.set_session_dates(s.get("created_at"), s.get("updated_at"))
        self._on_person_selected(person_id)

    def _on_property_override_saved(self, property_id: int, field_key: str, new_value: object):
        self.db.set_entity_override("PROPERTY", property_id, field_key, new_value)
        if self.current_session_id is not None:
            self.db.touch_session(self.current_session_id)
            s = self.db.get_session(self.current_session_id) or {}
            self.col2_entities.set_session_dates(s.get("created_at"), s.get("updated_at"))
        self._on_property_selected(property_id)

    def _on_value_copied(self, label: str, value: str):
        InfoBar.success(
            title=f"{label} copiado",
            content=value,
            duration=2000,
            parent=self,
        )

    def _on_create_session(self):
        next_seq = self.db.get_next_session_seq_number()
        name, ok = QInputDialog.getText(self, "Nova Sessão", "Nome da Sessão:", text=f"Sessão {next_seq}")
        if ok and name.strip():
            sid = self.db.create_session(name.strip())
            self.load_sessions(target_session_id=sid)

    def _on_rename_session(self, session_id: int):
        s = self.db.get_session(session_id) or {}
        cur_name = s.get("name") or ""
        new_name, ok = QInputDialog.getText(self, "Renomear Sessão", "Novo nome da sessão:", text=cur_name)
        if ok and new_name.strip():
            self.db.rename_session(session_id, new_name.strip())
            self.load_sessions(target_session_id=session_id)

    def _on_delete_session(self, session_id: int):
        resp = QMessageBox.question(
            self,
            "Excluir Sessão",
            "Deseja excluir permanentemente esta sessão e todos os documentos vinculados?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if resp == QMessageBox.Yes:
            self.db.delete_session(session_id)
            self.current_session_id = None
            self.load_sessions()

    def _on_add_person(self):
        if self.current_session_id is None:
            return
        name, ok = QInputDialog.getText(self, "Nova Pessoa", "Nome completo da pessoa:")
        if ok and name.strip():
            pid = self.db.create_person(self.current_session_id, display_name=name.strip().upper())
            self.db.touch_session(self.current_session_id)
            self.current_person_id = pid
            self._on_session_selected(self.current_session_id)

    def _on_rename_person(self, person_id: int):
        new_name, ok = QInputDialog.getText(self, "Renomear Pessoa", "Novo nome de exibição:")
        if ok and new_name.strip():
            self.db.rename_person(person_id, new_name.strip().upper())
            if self.current_session_id is not None:
                self.db.touch_session(self.current_session_id)
                self._on_session_selected(self.current_session_id)

    def _on_merge_person(self, source_person_id: int):
        if self.current_session_id is None:
            return
        persons = [p for p in self.db.get_session_persons(self.current_session_id) if p["id"] != source_person_id]
        if not persons:
            return
        labels = [f"{p['display_name']} (ID {p['id']})" for p in persons]
        chosen, ok = QInputDialog.getItem(self, "Mesclar Pessoa", "Mesclar documentos com:", labels, 0, False)
        if ok and chosen:
            target = persons[labels.index(chosen)]
            self.db.merge_persons(target["id"], source_person_id)
            self.db.touch_session(self.current_session_id)
            self.current_person_id = target["id"]
            self._on_session_selected(self.current_session_id)

    def _on_delete_person(self, person_id: int):
        resp = QMessageBox.question(
            self,
            "Excluir Pessoa",
            "Deseja remover esta pessoa da sessão? Os documentos anexados permanecem na sessão.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if resp == QMessageBox.Yes:
            self.db.delete_person(person_id)
            if self.current_session_id is not None:
                self.db.touch_session(self.current_session_id)
                self.current_person_id = None
                self._on_session_selected(self.current_session_id)

    def _on_rename_property(self, property_id: int):
        new_label, ok = QInputDialog.getText(self, "Renomear Imóvel", "Novo rótulo do imóvel:")
        if ok and new_label.strip():
            self.db.rename_property(property_id, new_label.strip().upper())
            if self.current_session_id is not None:
                self.db.touch_session(self.current_session_id)
                self._on_session_selected(self.current_session_id)

    def _on_delete_property(self, property_id: int):
        resp = QMessageBox.question(
            self,
            "Excluir Imóvel",
            "Deseja remover este imóvel da sessão?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if resp == QMessageBox.Yes:
            self.db.delete_property(property_id)
            if self.current_session_id is not None:
                self.db.touch_session(self.current_session_id)
                self.current_property_id = None
                self._on_session_selected(self.current_session_id)

    def _on_reassign_document(self, extraction_id: int):
        if self.current_session_id is None:
            return
        persons = self.db.get_session_persons(self.current_session_id)
        if not persons:
            return
        labels = [f"{p['display_name']} (ID {p['id']})" for p in persons]
        chosen, ok = QInputDialog.getItem(self, "Reatribuir Documento", "Vincular documento à pessoa:", labels, 0, False)
        if ok and chosen:
            target = persons[labels.index(chosen)]
            links = self.db.get_session_links(self.current_session_id)
            person_links = [
                lk for lk in links
                if lk.get("extraction_id") == extraction_id and lk.get("entity_type") == "PERSON"
            ]
            if person_links:
                self.db.reassign_extraction_link(person_links[0]["id"], target["id"])
            else:
                self.db.add_extraction_link(
                    extraction_id=extraction_id,
                    entity_type="PERSON",
                    entity_id=target["id"],
                    role="TITULAR",
                    json_path="pessoa",
                )
            self.db.touch_session(self.current_session_id)
            self._on_session_selected(self.current_session_id)

    def _on_delete_document(self, extraction_id: int):
        resp = QMessageBox.question(
            self,
            "Excluir Documento",
            "Deseja excluir permanentemente este documento da sessão?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if resp == QMessageBox.Yes:
            self.db.delete_extraction(extraction_id)
            if self.current_session_id is not None:
                self.db.touch_session(self.current_session_id)
                self._on_session_selected(self.current_session_id)

    def _on_open_external(self, saved_path: str):
        resolved = resolve_doc_path(saved_path)
        if resolved and resolved.is_file():
            os.startfile(str(resolved))
