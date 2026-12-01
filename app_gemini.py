"""
DocFiller v2.0 — Interface Gráfica Principal (Core WebView Estilo Linear / Raycast)
===================================================================================
Renderiza a interface HTML5/CSS3/JS moderna (100% offline, sem CDN) dentro de uma
janela desktop nativa PySide6 (QWebEngineView + QWebChannel), conectada diretamente
ao backend local (SQLite, RapidOCR Latino, Regras Determinísticas, Ollama e
Automação Web com Motor Duplo: Navegador Embutido + Chrome Dedicado).
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent))

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSplitter,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineDownloadRequest, QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView

from core.paths import BUNDLE_DIR, DATA_DIR
from ui.web.bridge import DocFillerWebBridge


class DocFillerWebView(QWebEngineView):
    """WebView com suporte a arrastar-e-soltar arquivos reais do Windows Explorer."""

    def __init__(self, bridge: DocFillerWebBridge, parent=None):
        super().__init__(parent)
        self._bridge = bridge
        self.setAcceptDrops(True)
        self.page().setBackgroundColor(QColor("#0B0D12"))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.page().runJavaScript(
                "var dz = document.getElementById('dropzone'); if (dz) dz.classList.add('dragover');"
            )
        else:
            super().dragEnterEvent(event)

    def dragLeaveEvent(self, event):
        self.page().runJavaScript(
            "var dz = document.getElementById('dropzone'); if (dz) dz.classList.remove('dragover');"
        )
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.page().runJavaScript(
            "var dz = document.getElementById('dropzone'); if (dz) dz.classList.remove('dragover');"
        )
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.toLocalFile()]
            if paths:
                event.acceptProposedAction()
                self.page().runJavaScript(
                    "JSON.stringify({sid: (typeof getUploadSessionId === 'function' ? getUploadSessionId() : 0), fv: (typeof getUploadForceVision === 'function' ? getUploadForceVision() : false)})",
                    0,
                    lambda raw: self._on_drop_session_resolved(paths, raw),
                )
                return
        super().dropEvent(event)

    def _on_drop_session_resolved(self, paths, raw):
        import json as _json
        self.page().runJavaScript("if (typeof switchPage === 'function') switchPage('upload');")
        session_id = None
        force_vision = False
        try:
            info = _json.loads(raw) if isinstance(raw, str) else {}
            sid = info.get("sid", 0)
            if isinstance(sid, (int, float)) and sid > 0:
                session_id = int(sid)
            force_vision = bool(info.get("fv", False))
        except Exception:
            pass
        self._bridge.enqueue_local_paths(paths, session_id=session_id, force_vision=force_vision)


def _enable_windows_dark_titlebar(hwnd: int):
    """Ativa a barra de título escura nativa no Windows 10/11 para harmonizar com o tema Linear."""
    if sys.platform != "win32":
        return
    try:
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        val = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(val), ctypes.sizeof(val)
        )
    except Exception:
        pass


def _build_app_icon() -> QIcon:
    """Gera um ícone vetorial minimalista em memória para a janela e barra de tarefas."""
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#3B82F6"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)
    painter.setPen(QColor("#FFFFFF"))
    font = QFont("Segoe UI", 22, QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "DF")
    painter.end()
    return QIcon(pix)


class _SafeEmbeddedPage(QWebEnginePage):
    """QWebEnginePage segura que redireciona popups (target=_blank) para a mesma aba sem crash."""

    def createWindow(self, _window_type):
        return self


class EmbeddedBrowserPanel(QWidget):
    """Painel nativo do Navegador Embutido (Chromium isolado, sem restrição de X-Frame-Options)."""

    def __init__(self, on_close_cb, on_download_cb=None, parent=None):
        super().__init__(parent)
        self._on_close_cb = on_close_cb
        self._on_download_cb = on_download_cb
        self._last_downloaded_path: str = ""
        self._active_downloads = []
        self.setMinimumWidth(460)
        self.setStyleSheet("""
            QWidget { background-color: #0B0D12; color: #F1F5F9; font-family: 'Segoe UI', sans-serif; }
            QPushButton {
                background-color: #161A23; color: #CBD5E1; border: 1px solid #262C3A;
                border-radius: 6px; padding: 5px 10px; font-size: 12px;
            }
            QPushButton:hover { background-color: #1F2533; color: #FFFFFF; }
            QLineEdit {
                background-color: #12151E; color: #F1F5F9; border: 1px solid #262C3A;
                border-radius: 6px; padding: 5px 10px; font-size: 12px;
            }
            QLineEdit:focus { border-color: #3B82F6; }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Barra superior do navegador embutido
        bar = QWidget(self)
        bar.setFixedHeight(46)
        bar.setStyleSheet("background-color: #0F1219; border-bottom: 1px solid #1E2430;")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(10, 6, 10, 6)
        bar_layout.setSpacing(6)

        self.btn_back = QPushButton("Voltar", bar)
        self.btn_fwd = QPushButton("Avançar", bar)
        self.btn_reload = QPushButton("Recarregar", bar)
        self.url_input = QLineEdit(bar)
        self.url_input.setPlaceholderText("Digite o endereço do site e pressione Enter")
        self.btn_close = QPushButton("Ocultar Navegador", bar)

        bar_layout.addWidget(self.btn_back)
        bar_layout.addWidget(self.btn_fwd)
        bar_layout.addWidget(self.btn_reload)
        bar_layout.addWidget(self.url_input, 1)
        bar_layout.addWidget(self.btn_close)

        # Perfil persistente dedicado ao navegador embutido
        profile_dir = DATA_DIR / "embedded_browser_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        self.profile = QWebEngineProfile("DocFillerEmbeddedWeb", self)
        self.profile.setPersistentStoragePath(str(profile_dir))
        self.profile.setCachePath(str(profile_dir / "cache"))
        self.profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
        )
        self.profile.downloadRequested.connect(self._on_download_requested)

        self.webview = QWebEngineView(self)
        self.web_page = _SafeEmbeddedPage(self.profile, self.webview)
        self.webview.setPage(self.web_page)

        # Barra inferior discreta de Downloads (aparece ao baixar certidões)
        self.download_bar = QWidget(self)
        self.download_bar.setFixedHeight(42)
        self.download_bar.setStyleSheet("background-color: #0F1219; border-top: 1px solid #1E2430;")
        dl_layout = QHBoxLayout(self.download_bar)
        dl_layout.setContentsMargins(12, 4, 12, 4)
        dl_layout.setSpacing(8)

        self.dl_label = QLabel("", self.download_bar)
        self.dl_label.setStyleSheet("font-size: 12px; color: #E2E8F0; border: none;")
        self.btn_dl_open = QPushButton("Abrir Arquivo", self.download_bar)
        self.btn_dl_folder = QPushButton("Abrir Pasta Downloads", self.download_bar)
        self.btn_dl_hide = QPushButton("Fechar", self.download_bar)

        self.btn_dl_open.clicked.connect(self._open_last_download)
        self.btn_dl_folder.clicked.connect(self._open_downloads_folder)
        self.btn_dl_hide.clicked.connect(self.download_bar.hide)

        dl_layout.addWidget(self.dl_label, 1)
        dl_layout.addWidget(self.btn_dl_open)
        dl_layout.addWidget(self.btn_dl_folder)
        dl_layout.addWidget(self.btn_dl_hide)
        self.download_bar.hide()

        self.btn_back.clicked.connect(self.webview.back)
        self.btn_fwd.clicked.connect(self.webview.forward)
        self.btn_reload.clicked.connect(self.webview.reload)
        self.url_input.returnPressed.connect(self._navigate_from_bar)
        self.btn_close.clicked.connect(self._on_close_cb)
        self.webview.urlChanged.connect(self._on_url_changed)

        layout.addWidget(bar)
        layout.addWidget(self.webview, 1)
        layout.addWidget(self.download_bar)

    def _on_download_requested(self, download: QWebEngineDownloadRequest):
        """Aceita automaticamente downloads de certidões e salva na pasta Downloads do Windows."""
        dl_dir = Path.home() / "Downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)

        suggested = download.downloadFileName() or "certidao.pdf"
        dest = dl_dir / suggested
        if dest.exists():
            stem, suffix = dest.stem, dest.suffix
            counter = 1
            while (dl_dir / f"{stem} ({counter}){suffix}").exists():
                counter += 1
            dest = dl_dir / f"{stem} ({counter}){suffix}"

        download.setDownloadDirectory(str(dl_dir))
        download.setDownloadFileName(dest.name)
        download.accept()

        self._active_downloads.append(download)
        self._last_downloaded_path = str(dest)
        self.dl_label.setText(f"Baixando certidão: {dest.name}")
        self.btn_dl_open.setEnabled(False)
        self.download_bar.show()

        def _on_state_changed(state):
            if state == QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
                self.dl_label.setText(f"Certidão salva em Downloads: {dest.name}")
                self.btn_dl_open.setEnabled(True)
                if self._on_download_cb:
                    self._on_download_cb(str(dest), dest.name)
            elif state == QWebEngineDownloadRequest.DownloadState.DownloadInterrupted:
                self.dl_label.setText(f"Falha no download de {dest.name}")

        download.stateChanged.connect(_on_state_changed)

    def _open_last_download(self):
        if self._last_downloaded_path and Path(self._last_downloaded_path).is_file():
            try:
                os.startfile(self._last_downloaded_path)
            except Exception:
                pass

    def _open_downloads_folder(self):
        dl_dir = Path.home() / "Downloads"
        if dl_dir.exists():
            try:
                os.startfile(str(dl_dir))
            except Exception:
                pass

    def _navigate_from_bar(self):
        target = self.url_input.text().strip()
        if not target:
            return
        if not target.startswith(("http://", "https://", "file://")):
            target = "https://" + target
        self.webview.setUrl(QUrl(target))

    def _on_url_changed(self, qurl: QUrl):
        url_str = qurl.toString()
        if url_str and url_str != "about:blank":
            self.url_input.setText(url_str)


class DocFillerApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("DocFiller — Processamento Local")
        self.resize(1380, 860)
        self.setMinimumSize(980, 640)
        self.setStyleSheet("""
            QMainWindow { background-color: #0B0D12; }
            QSplitter::handle { background-color: #1E2430; width: 3px; }
            QSplitter::handle:hover { background-color: #3B82F6; }
        """)

        self._app_icon = _build_app_icon()
        self.setWindowIcon(self._app_icon)

        # Ícone da bandeja para notificações nativas do Windows em caso de CAPTCHA/pausa
        self.tray_icon = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon = QSystemTrayIcon(self._app_icon, self)
            self.tray_icon.setToolTip("DocFiller — Processamento Local")
            self.tray_icon.show()

        self.bridge = DocFillerWebBridge(parent_window=self)
        self.webview = DocFillerWebView(self.bridge, self)

        self.channel = QWebChannel(self.webview.page())
        self.channel.registerObject("backend", self.bridge)
        self.webview.page().setWebChannel(self.channel)

        # Painel do Navegador Embutido (oculto por padrão; aparece só na Automação Web Embutida)
        self.embedded_panel = EmbeddedBrowserPanel(
            on_close_cb=self.hide_embedded_browser,
            on_download_cb=self._on_embedded_download_completed,
            parent=self,
        )
        self.embedded_panel.hide()
        self.bridge.attach_embedded_webview(self.embedded_panel.webview)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setHandleWidth(3)
        self.splitter.addWidget(self.webview)
        self.splitter.addWidget(self.embedded_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)

        web_dir = BUNDLE_DIR / "ui" / "web"
        if not (web_dir / "index.html").is_file():
            web_dir = Path(__file__).resolve().parent / "ui" / "web"
        index_html = web_dir / "index.html"
        self.webview.setUrl(QUrl.fromLocalFile(str(index_html)))

        self.setCentralWidget(self.splitter)
        _enable_windows_dark_titlebar(int(self.winId()))

    def show_embedded_browser(self, url: str = "") -> None:
        """Exibe o painel do Navegador Embutido ao lado do painel de Automação Web."""
        if not self.embedded_panel.isVisible():
            self.embedded_panel.show()
            total_w = max(self.width(), 1200)
            self.splitter.setSizes([int(total_w * 0.46), int(total_w * 0.54)])
        if url:
            target = url.strip()
            if target and target != "about:blank" and not target.startswith(("http://", "https://", "file://")):
                target = "https://" + target
            self.embedded_panel.webview.setUrl(QUrl(target))

    def hide_embedded_browser(self) -> None:
        """Oculta o Navegador Embutido devolvendo 100% da janela à interface principal."""
        if self.embedded_panel.isVisible():
            self.embedded_panel.hide()

    def _on_embedded_download_completed(self, full_path: str, filename: str) -> None:
        """Notifica a interface quando uma certidão é baixada pelo Navegador Embutido."""
        try:
            self.bridge._emit_auto_log("success", f"Certidão baixada em Downloads: {filename}")
            self.bridge.toast_requested.emit("success", f"Certidão salva em Downloads: {filename}")
        except Exception:
            pass

    def notify_user_attention(self, title: str, message: str) -> None:
        """Pisca a barra de tarefas do Windows e exibe notificação nativa quando precisa de CAPTCHA/login."""
        try:
            QApplication.alert(self, 0)
        except Exception:
            pass
        if self.tray_icon is not None:
            try:
                self.tray_icon.showMessage(
                    title,
                    message,
                    QSystemTrayIcon.MessageIcon.Information,
                    8000,
                )
            except Exception:
                pass

    def closeEvent(self, event):
        try:
            self.bridge.shutdown_automation()
        except Exception:
            pass
        if self.tray_icon is not None:
            self.tray_icon.hide()
        super().closeEvent(event)


if __name__ == "__main__":
    try:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        app = QApplication(sys.argv)
        app.setApplicationName("DocFiller")
        w = DocFillerApp()
        w.show()
        w.raise_()
        w.activateWindow()
        sys.exit(app.exec())
    except Exception:
        import traceback
        traceback.print_exc()
        input("\nPressione ENTER para fechar...")
