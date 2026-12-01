"""
DocFiller v2.0 — Página de Upload de Documentos (Estilo Linear / Raycast)
=========================================================================
Dropzone minimalista com ícones vetoriais SVG (zero emojis) e fila de
processamento em cartões horizontais exibindo a etapa exata de cada agente
local e o tempo de processamento em tempo real.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QThread, Signal, QSize
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel,
    QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget
)

from qfluentwidgets import ComboBox, InfoBar

sys.path.append(str(Path(__file__).parent.parent))
from core.database_gemini import DatabaseManager
from core.agents.orchestrator import LocalAgentOrchestrator
from ui.state_gemini import AppState
from ui.theme_minimal import tokens, svg_icon, svg_pixmap, minimal_scrollbar_qss


class ExtractWorker(QThread):
    progress = Signal(int, str)
    finished = Signal(int, dict)  # (last_row_id, stats_dict)
    error = Signal(str)

    def __init__(self, file_path: str, session_id: Optional[int] = None):
        super().__init__()
        self.file_path = file_path
        self.session_id = session_id
        self.row_ids: List[int] = []
        self.failed_segments: List[str] = []

    def run(self):
        t0 = time.time()
        try:
            orchestrator = LocalAgentOrchestrator(
                ollama_base_url=AppState.OLLAMA_BASE_URL,
                ollama_model=AppState.OLLAMA_MODEL,
                routing_mode=AppState.ROUTING_MODE,
                tesseract_cmd=AppState.TESSERACT_PATH,
            )

            pipeline_res = orchestrator.process_file(
                file_path=self.file_path,
                session_id=self.session_id,
                progress_cb=lambda pct, msg: self.progress.emit(pct, msg),
            )

            self.row_ids = list(pipeline_res.row_ids)
            self.failed_segments = list(pipeline_res.failed_segments)
            elapsed = round(time.time() - t0, 1)

            stats = {
                "elapsed": elapsed,
                "used_llm": pipeline_res.used_llm_count,
                "used_det": pipeline_res.used_deterministic_count,
                "n_docs": len(self.row_ids),
            }
            self.progress.emit(100, "Processamento local concluído")
            self.finished.emit(self.row_ids[-1], stats)
        except Exception as e:
            self.error.emit(str(e))


class _QueueItemCard(QFrame):
    """Cartão horizontal minimalista para cada arquivo na fila de processamento."""

    def __init__(self, filename: str, size_str: str, parent=None):
        super().__init__(parent)
        self.setObjectName("QueueItemCard")
        self.filename = filename
        self.size_str = size_str
        self._init_ui()
        self.set_queued()

    def _init_ui(self):
        t = tokens()
        self._root_lay = QVBoxLayout(self)
        self._root_lay.setContentsMargins(14, 12, 14, 12)
        self._root_lay.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(12)

        self.icon_box = QLabel(self)
        self.icon_box.setFixedSize(36, 36)
        self.icon_box.setAlignment(Qt.AlignCenter)
        top.addWidget(self.icon_box)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(2)

        self.lbl_name = QLabel(self.filename, self)
        self.lbl_name.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {t['fg']}; background: transparent;")
        info_col.addWidget(self.lbl_name)

        self.lbl_detail = QLabel(f"{self.size_str} — Aguardando na fila", self)
        self.lbl_detail.setWordWrap(True)
        self.lbl_detail.setStyleSheet(f"font-size: 12px; color: {t['fg_muted']}; background: transparent;")
        info_col.addWidget(self.lbl_detail)

        top.addLayout(info_col, 1)

        self.lbl_badge = QLabel("Na fila", self)
        self.lbl_badge.setAlignment(Qt.AlignCenter)
        self.lbl_badge.setFixedHeight(24)
        top.addWidget(self.lbl_badge)

        self._root_lay.addLayout(top)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background: {t['surface_alt']}; border: none; border-radius: 2px; }}"
            f"QProgressBar::chunk {{ background: {t['primary']}; border-radius: 2px; }}"
        )
        self.progress_bar.hide()
        self._root_lay.addWidget(self.progress_bar)

    def set_queued(self):
        t = tokens()
        self.setStyleSheet(
            f"QFrame#QueueItemCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        self.icon_box.setPixmap(svg_pixmap("file", t["fg_muted"], 18))
        self.icon_box.setStyleSheet(
            f"background: {t['sidebar']}; border: 1px solid {t['border']}; border-radius: 8px;"
        )
        self.lbl_badge.setText("Na fila")
        self.lbl_badge.setStyleSheet(
            f"font-size: 11px; font-weight: 500; color: {t['fg_muted']}; "
            f"background: {t['surface_alt']}; border: 1px solid {t['border']}; border-radius: 12px; padding: 0 10px;"
        )
        self.progress_bar.hide()

    def set_processing(self, percent: int, status_msg: str):
        t = tokens()
        self.setStyleSheet(
            f"QFrame#QueueItemCard {{ background: {t['card']}; border: 1px solid {t['primary']}; border-radius: 10px; }}"
        )
        self.icon_box.setPixmap(svg_pixmap("cpu", t["primary"], 18))
        self.icon_box.setStyleSheet(
            f"background: {t['primary_soft']}; border: 1px solid {t['primary']}; border-radius: 8px;"
        )
        self.lbl_detail.setText(f"{self.size_str} — {status_msg}")
        self.lbl_badge.setText(f"{percent}%")
        self.lbl_badge.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {t['primary']}; "
            f"background: {t['primary_soft']}; border: 1px solid {t['primary']}; border-radius: 12px; padding: 0 10px;"
        )
        self.progress_bar.show()
        self.progress_bar.setValue(percent)

    def set_done(self, summary_text: str):
        t = tokens()
        self.setStyleSheet(
            f"QFrame#QueueItemCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        self.icon_box.setPixmap(svg_pixmap("check", t["success"], 18))
        self.icon_box.setStyleSheet(
            f"background: {t['success_soft']}; border: 1px solid {t['border']}; border-radius: 8px;"
        )
        self.lbl_detail.setText(f"{self.size_str} — {summary_text}")
        self.lbl_badge.setText("Concluído")
        self.lbl_badge.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {t['success']}; "
            f"background: {t['success_soft']}; border: 1px solid {t['border']}; border-radius: 12px; padding: 0 10px;"
        )
        self.progress_bar.hide()

    def set_error(self, err_msg: str):
        t = tokens()
        self.setStyleSheet(
            f"QFrame#QueueItemCard {{ background: {t['card']}; border: 1px solid {t['error']}; border-radius: 10px; }}"
        )
        self.icon_box.setPixmap(svg_pixmap("alert", t["error"], 18))
        self.icon_box.setStyleSheet(
            f"background: {t['error_soft']}; border: 1px solid {t['error']}; border-radius: 8px;"
        )
        self.lbl_detail.setText(f"{self.size_str} — {err_msg}")
        self.lbl_badge.setText("Falha")
        self.lbl_badge.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {t['error']}; "
            f"background: {t['error_soft']}; border: 1px solid {t['error']}; border-radius: 12px; padding: 0 10px;"
        )
        self.progress_bar.hide()


class UploadPage(QWidget):
    document_processed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setObjectName("UploadPage")
        self.db = DatabaseManager()
        self.setAcceptDrops(True)

        self.worker: Optional[ExtractWorker] = None
        self.file_queue: List[str] = []
        self._cards_by_path: Dict[str, _QueueItemCard] = {}
        self._active_card: Optional[_QueueItemCard] = None

        self._init_ui()
        self.reload_sessions()

    def _init_ui(self):
        t = tokens()
        self.setStyleSheet(f"QWidget#UploadPage {{ background: {t['bg']}; }}" + minimal_scrollbar_qss())

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        container.setMaximumWidth(940)

        center_wrapper = QHBoxLayout()
        center_wrapper.setContentsMargins(36, 28, 36, 28)
        center_wrapper.addStretch(1)
        center_wrapper.addWidget(container, 10)
        center_wrapper.addStretch(1)

        wrapper_widget = QWidget()
        wrapper_widget.setStyleSheet("background: transparent;")
        wrapper_widget.setLayout(center_wrapper)

        main_lay = QVBoxLayout(container)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(20)

        # Cabeçalho + Seletor de Sessão
        header = QHBoxLayout()
        header.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        lbl_title = QLabel("Upload de Documentos", container)
        lbl_title.setStyleSheet(f"font-size: 20px; font-weight: 700; color: {t['fg']};")
        title_col.addWidget(lbl_title)

        lbl_sub = QLabel("Processamento 100% local via RapidOCR Latino, Regras Determinísticas e Ollama", container)
        lbl_sub.setStyleSheet(f"font-size: 12px; color: {t['fg_muted']};")
        title_col.addWidget(lbl_sub)
        header.addLayout(title_col, 1)

        self.sessionCombo = ComboBox(container)
        self.sessionCombo.setMinimumWidth(290)
        self.sessionCombo.setFixedHeight(34)
        header.addWidget(self.sessionCombo)

        self.btnNewSession = QPushButton("Nova Sessão", container)
        self.btnNewSession.setIcon(svg_icon("plus", t["fg"], 14))
        self.btnNewSession.setIconSize(QSize(14, 14))
        self.btnNewSession.setFixedHeight(34)
        self.btnNewSession.setCursor(Qt.PointingHandCursor)
        self.btnNewSession.setStyleSheet(
            f"QPushButton {{ background: {t['card']}; color: {t['fg']}; border: 1px solid {t['border']}; "
            f"border-radius: 7px; padding: 0 12px; font-size: 12px; font-weight: 500; }}"
            f"QPushButton:hover {{ border-color: {t['primary']}; }}"
        )
        self.btnNewSession.clicked.connect(self.create_new_session_dialog)
        header.addWidget(self.btnNewSession)
        main_lay.addLayout(header)

        # Dropzone Minimalista
        self.dropFrame = QFrame(container)
        self.dropFrame.setObjectName("DropZone")
        self.dropFrame.setCursor(Qt.PointingHandCursor)
        self._apply_dropzone_style(active=False)

        drop_lay = QVBoxLayout(self.dropFrame)
        drop_lay.setContentsMargins(32, 36, 32, 36)
        drop_lay.setSpacing(10)
        drop_lay.setAlignment(Qt.AlignCenter)

        icon_badge = QLabel(self.dropFrame)
        icon_badge.setFixedSize(48, 48)
        icon_badge.setAlignment(Qt.AlignCenter)
        icon_badge.setPixmap(svg_pixmap("upload", t["primary"], 24))
        icon_badge.setStyleSheet(
            f"background: {t['sidebar']}; border: 1px solid {t['border']}; border-radius: 12px;"
        )
        drop_lay.addWidget(icon_badge, 0, Qt.AlignCenter)

        lbl_drop_title = QLabel("Arraste arquivos para esta área ou clique para selecionar", self.dropFrame)
        lbl_drop_title.setAlignment(Qt.AlignCenter)
        lbl_drop_title.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {t['fg']}; background: transparent;")
        drop_lay.addWidget(lbl_drop_title)

        lbl_drop_sub = QLabel(
            "Arquivos com vários documentos no mesmo PDF são separados automaticamente pelo Agente Segmentador",
            self.dropFrame,
        )
        lbl_drop_sub.setAlignment(Qt.AlignCenter)
        lbl_drop_sub.setWordWrap(True)
        lbl_drop_sub.setStyleSheet(f"font-size: 12px; color: {t['fg_muted']}; background: transparent;")
        drop_lay.addWidget(lbl_drop_sub)

        # Pílulas de formatos suportados
        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(6)
        fmt_row.setAlignment(Qt.AlignCenter)
        for fmt in ("PDF", "PNG", "JPG", "JPEG", "TIFF"):
            pill = QLabel(fmt, self.dropFrame)
            pill.setStyleSheet(
                f"font-size: 11px; font-weight: 600; color: {t['fg_muted']}; "
                f"background: {t['sidebar']}; border: 1px solid {t['border']}; border-radius: 5px; padding: 2px 8px;"
            )
            fmt_row.addWidget(pill)
        drop_lay.addLayout(fmt_row)

        drop_lay.addSpacing(6)

        self.btnSelectFiles = QPushButton("Selecionar Arquivos do Computador", self.dropFrame)
        self.btnSelectFiles.setFixedHeight(36)
        self.btnSelectFiles.setCursor(Qt.PointingHandCursor)
        self.btnSelectFiles.setStyleSheet(
            f"QPushButton {{ background: {t['primary']}; color: {t['primary_fg']}; border: none; "
            f"border-radius: 7px; padding: 0 18px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {t['primary_hover']}; }}"
        )
        self.btnSelectFiles.clicked.connect(self.select_files_manually)
        drop_lay.addWidget(self.btnSelectFiles, 0, Qt.AlignCenter)

        main_lay.addWidget(self.dropFrame)

        # Cabeçalho da Fila de Processamento
        queue_header = QHBoxLayout()
        lbl_queue = QLabel("FILA DE PROCESSAMENTO", container)
        lbl_queue.setStyleSheet(
            f"font-size: 11px; font-weight: 700; letter-spacing: 0.8px; color: {t['fg_muted']};"
        )
        queue_header.addWidget(lbl_queue)
        queue_header.addStretch(1)

        self.btnClearQueue = QPushButton("Limpar fila", container)
        self.btnClearQueue.setCursor(Qt.PointingHandCursor)
        self.btnClearQueue.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {t['fg_muted']}; font-size: 12px; }}"
            f"QPushButton:hover {{ color: {t['fg']}; }}"
        )
        self.btnClearQueue.clicked.connect(self.clear_queue)
        queue_header.addWidget(self.btnClearQueue)
        main_lay.addLayout(queue_header)

        # Lista de Cartões da Fila
        self.queue_layout = QVBoxLayout()
        self.queue_layout.setSpacing(8)
        self.lbl_empty_queue = QLabel("Nenhum arquivo na fila no momento", container)
        self.lbl_empty_queue.setAlignment(Qt.AlignCenter)
        self.lbl_empty_queue.setStyleSheet(
            f"font-size: 12px; color: {t['fg_subtle']}; padding: 24px; "
            f"border: 1px solid {t['border']}; border-radius: 10px; background: {t['sidebar']};"
        )
        self.queue_layout.addWidget(self.lbl_empty_queue)
        main_lay.addLayout(self.queue_layout)
        main_lay.addStretch(1)

        scroll.setWidget(wrapper_widget)
        outer.addWidget(scroll)

    def _apply_dropzone_style(self, active: bool):
        t = tokens()
        border_col = t["primary"] if active else t["border_strong"]
        bg_col = t["primary_soft"] if active else t["card"]
        self.dropFrame.setStyleSheet(
            f"QFrame#DropZone {{ background: {bg_col}; border: 2px dashed {border_col}; border-radius: 14px; }}"
        )

    def reload_sessions(self, select_id: Optional[int] = None):
        self.sessionCombo.clear()
        sessions = self.db.get_all_sessions()
        if not sessions:
            self.db.get_or_create_default_session()
            sessions = self.db.get_all_sessions()

        target_index = 0
        for idx, s in enumerate(sessions):
            seq = s.get("seq_number") or s["id"]
            doc_count = int(s.get("doc_count", 0) or 0)
            doc_word = "documento" if doc_count == 1 else "documentos"
            display_text = f"#{seq} — {s['name']} ({doc_count} {doc_word})"
            self.sessionCombo.addItem(display_text, userData=s["id"])
            if select_id is not None and s["id"] == select_id:
                target_index = idx
        self.sessionCombo.setCurrentIndex(target_index)

    def get_active_session_id(self) -> int:
        idx = self.sessionCombo.currentIndex()
        if idx >= 0:
            sid = self.sessionCombo.itemData(idx)
            if sid is not None:
                return int(sid)
        return self.db.get_or_create_default_session()

    def set_active_session(self, session_id: int):
        self.reload_sessions(select_id=session_id)
        InfoBar.info("Sessão Ativada", "Novos uploads serão salvos nesta sessão.", duration=2500, parent=self)

    def create_new_session_dialog(self):
        next_seq = self.db.get_next_session_seq_number()
        name, ok = QInputDialog.getText(self, "Nova Sessão", "Nome da Sessão:", text=f"Sessão {next_seq}")
        if ok and name.strip():
            new_id = self.db.create_session(name=name.strip())
            self.reload_sessions(select_id=new_id)
            InfoBar.success("Sessão Criada", f"'{name.strip()}' definida como ativa.", duration=3000, parent=self)

    def select_files_manually(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Selecionar Documentos para Extração",
            "",
            "Documentos Suportados (*.pdf *.png *.jpg *.jpeg *.tif *.tiff);;PDFs (*.pdf);;Imagens (*.png *.jpg *.jpeg *.tif *.tiff);;Todos os Arquivos (*.*)",
        )
        if files:
            self._enqueue_files(files)

    def clear_queue(self):
        self.file_queue.clear()
        for card in list(self._cards_by_path.values()):
            card.setParent(None)
            card.deleteLater()
        self._cards_by_path.clear()
        self._active_card = None
        self.lbl_empty_queue.show()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._apply_dropzone_style(active=True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._apply_dropzone_style(active=False)

    def dropEvent(self, event):
        self._apply_dropzone_style(active=False)
        if event.mimeData().hasUrls():
            raw_paths = [url.toLocalFile() for url in event.mimeData().urls()]
            self._enqueue_files(raw_paths)

    @staticmethod
    def _format_file_size(size_bytes: int) -> str:
        if size_bytes < 1024 * 1024:
            return f"{size_bytes / 1024:.1f} KB"
        return f"{size_bytes / (1024 * 1024):.2f} MB"

    def _enqueue_files(self, paths: List[str]):
        valid_files = [
            fp for fp in paths
            if Path(fp).suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")
        ]
        if not valid_files:
            InfoBar.error("Formato Inválido", "Selecione apenas arquivos PDF ou Imagens.", parent=self)
            return

        self.lbl_empty_queue.hide()
        for fp in valid_files:
            p = Path(fp)
            try:
                size_str = self._format_file_size(p.stat().st_size)
            except Exception:
                size_str = "Tamanho desconhecido"
            card = _QueueItemCard(p.name, size_str, self)
            self.queue_layout.insertWidget(0, card)
            self._cards_by_path[fp] = card

        self.file_queue.extend(valid_files)
        if self.worker is None or not self.worker.isRunning():
            self._process_next_in_queue()

    def _process_next_in_queue(self):
        if not self.file_queue:
            return
        next_file = self.file_queue.pop(0)
        self.start_extraction(next_file)

    def start_extraction(self, file_path: str):
        if self.worker is not None and self.worker.isRunning():
            return

        active_session_id = self.get_active_session_id()
        self._active_card = self._cards_by_path.get(file_path)
        if self._active_card is not None:
            self._active_card.set_processing(5, "Iniciando pipeline de agentes locais")

        self.worker = ExtractWorker(file_path, session_id=active_session_id)
        self.worker.progress.connect(self.update_progress)
        self.worker.finished.connect(self.extraction_finished)
        self.worker.error.connect(self.extraction_error)
        self.worker.start()

    def update_progress(self, percent: int, msg: str):
        if self._active_card is not None:
            self._active_card.set_processing(percent, msg)

    def extraction_finished(self, row_id: int, stats: dict):
        filename = Path(self.worker.file_path).name
        row_ids = list(getattr(self.worker, "row_ids", None) or [row_id])
        n_docs = len(row_ids)
        elapsed = stats.get("elapsed", 0.0)
        used_llm = stats.get("used_llm", 0)
        used_det = stats.get("used_det", 0)

        if used_llm > 0 and used_det == 0:
            engine_label = f"Ollama ({AppState.OLLAMA_MODEL})"
        elif used_det > 0 and used_llm == 0:
            engine_label = "Agente Determinístico"
        else:
            engine_label = "Híbrido (Determinístico + Ollama)"

        doc_word = "documento" if n_docs == 1 else "documentos"
        summary = f"{n_docs} {doc_word} extraídos via {engine_label} em {elapsed} segundos"
        if self._active_card is not None:
            self._active_card.set_done(summary)

        self.reload_sessions(select_id=self.worker.session_id)
        for rid in row_ids:
            self.document_processed.emit(rid)

        InfoBar.success("Concluído", f"{filename}: {summary}.", duration=3500, parent=self)

        failed = getattr(self.worker, "failed_segments", None)
        if failed:
            InfoBar.warning("Atenção", f"{len(failed)} trecho(s) falharam: " + "; ".join(failed), duration=9000, parent=self)

        if self.file_queue:
            self._process_next_in_queue()

    def extraction_error(self, error_msg: str):
        filename = Path(self.worker.file_path).name if self.worker else "Arquivo"
        if self._active_card is not None:
            self._active_card.set_error(error_msg)

        InfoBar.error("Erro na Extração", f"{filename}: {error_msg}", duration=10000, parent=self)
        if self.file_queue:
            self._process_next_in_queue()
