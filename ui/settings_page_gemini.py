"""
DocFiller v2.0 — Página de Configurações (Estilo Minimalista Linear / Raycast)
==============================================================================
Gerencia o backend local do Ollama (CPU <-> GPU RTX 2060), seleção de modelos
gratuitos (7B / 8B / 14B), estratégia de roteamento e diagnóstico do RapidOCR.
Zero emojis, zero abreviações, zero reticências.
"""

from PySide6.QtCore import Qt, QThread, Signal, QSize
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget
)

from qfluentwidgets import ComboBox, InfoBar, InfoBarPosition

from .state_gemini import AppState
from core.agents.ollama_agent import check_ollama_status, OllamaStatusInfo
from core.ocr_local_gemini import get_rapidocr_engine
from ui.theme_minimal import tokens, svg_icon, svg_pixmap, minimal_scrollbar_qss


class OllamaCheckWorker(QThread):
    result_ready = Signal(object)

    def __init__(self, base_url: str, target_model: str, warm_up: bool = True):
        super().__init__()
        self.base_url = base_url
        self.target_model = target_model
        self.warm_up = warm_up

    def run(self):
        info = check_ollama_status(
            base_url=self.base_url,
            target_model=self.target_model,
            warm_up=self.warm_up,
        )
        self.result_ready.emit(info)


class SettingsPage(QWidget):
    _MODEL_PRESETS = [
        ("qwen2.5:7b-instruct", "qwen2.5:7b-instruct (Padrão Geral — CPU Ryzen ou GPU RTX 2060)"),
        ("qwen2.5:14b-instruct", "qwen2.5:14b-instruct (Alta Densidade Jurídica — Recomendado com GPU 12 GB)"),
        ("qwen3:8b", "qwen3:8b (Alternativo — Modo Raciocínio Desativado Automaticamente)"),
    ]

    _ROUTING_MODES = [
        ("hybrid", "Híbrido Inteligente (Atalho Determinístico nos 7 Tipos Fechados e Ollama nos 13 Tipos de Prosa)"),
        ("always_llm", "Sempre Usar Agente Ollama (Todos os Documentos Passam pelo Modelo Local)"),
        ("deterministic_only", "Somente Agentes Determinísticos (Sem Chamar o Ollama — Instantâneo)"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setObjectName("SettingsPage")
        self._check_worker = None
        self._init_ui()

    def _init_ui(self):
        t = tokens()
        self.setStyleSheet(f"QWidget#SettingsPage {{ background: {t['bg']}; }}" + minimal_scrollbar_qss())

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        container.setMaximumWidth(860)

        center_lay = QHBoxLayout()
        center_lay.setContentsMargins(36, 28, 36, 28)
        center_lay.addStretch(1)
        center_lay.addWidget(container, 10)
        center_lay.addStretch(1)

        wrapper = QWidget()
        wrapper.setStyleSheet("background: transparent;")
        wrapper.setLayout(center_lay)

        lay = QVBoxLayout(container)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(18)

        # Cabeçalho
        lbl_title = QLabel("Configurações Locais", container)
        lbl_title.setStyleSheet(f"font-size: 20px; font-weight: 700; color: {t['fg']};")
        lay.addWidget(lbl_title)

        lbl_sub = QLabel("Processamento 100% offline sem chaves de API ou envio de dados para a nuvem", container)
        lbl_sub.setStyleSheet(f"font-size: 12px; color: {t['fg_muted']};")
        lay.addWidget(lbl_sub)

        # Cartão 1: Ollama Local
        ollama_card = self._make_card(container)
        oc = QVBoxLayout(ollama_card)
        oc.setContentsMargins(18, 16, 18, 16)
        oc.setSpacing(12)

        oc_head = QHBoxLayout()
        ico_cpu = QLabel(ollama_card)
        ico_cpu.setPixmap(svg_pixmap("cpu", t["primary"], 18))
        oc_head.addWidget(ico_cpu)
        lbl_oc = QLabel("Agente Cognitivo Local (Ollama)", ollama_card)
        lbl_oc.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {t['fg']};")
        oc_head.addWidget(lbl_oc)
        oc_head.addStretch(1)
        oc.addLayout(oc_head)

        lbl_url = QLabel("Endereço do Servidor Local", ollama_card)
        lbl_url.setStyleSheet(f"font-size: 12px; color: {t['fg_muted']};")
        oc.addWidget(lbl_url)

        self.ollamaUrlInput = QLineEdit(ollama_card)
        self.ollamaUrlInput.setText(AppState.OLLAMA_BASE_URL)
        self.ollamaUrlInput.setPlaceholderText("http://127.0.0.1:11434")
        self.ollamaUrlInput.setFixedHeight(34)
        self.ollamaUrlInput.setStyleSheet(
            f"QLineEdit {{ background: {t['bg']}; color: {t['fg']}; border: 1px solid {t['border']}; "
            f"border-radius: 6px; padding: 0 10px; font-size: 12px; }}"
            f"QLineEdit:focus {{ border-color: {t['primary']}; }}"
        )
        self.ollamaUrlInput.textChanged.connect(self.update_ollama_url)
        oc.addWidget(self.ollamaUrlInput)

        lbl_mod = QLabel("Modelo Gratuito Selecionado", ollama_card)
        lbl_mod.setStyleSheet(f"font-size: 12px; color: {t['fg_muted']};")
        oc.addWidget(lbl_mod)

        mod_row = QHBoxLayout()
        mod_row.setSpacing(10)
        self.modelCombo = ComboBox(ollama_card)
        self.modelCombo.setFixedHeight(34)
        for model_id, display in self._MODEL_PRESETS:
            self.modelCombo.addItem(display, userData=model_id)
        cur_idx = -1
        for idx, (model_id, _) in enumerate(self._MODEL_PRESETS):
            if model_id == AppState.OLLAMA_MODEL:
                cur_idx = idx
                break
        if cur_idx == -1 and AppState.OLLAMA_MODEL:
            self.modelCombo.addItem(AppState.OLLAMA_MODEL, userData=AppState.OLLAMA_MODEL)
            cur_idx = self.modelCombo.count() - 1
        self.modelCombo.setCurrentIndex(max(0, cur_idx))
        self.modelCombo.currentIndexChanged.connect(self.update_ollama_model)
        mod_row.addWidget(self.modelCombo, 1)

        self.btnTestOllama = QPushButton("Verificar Conexão e Hardware", ollama_card)
        self.btnTestOllama.setIcon(svg_icon("refresh", t["primary_fg"], 14))
        self.btnTestOllama.setIconSize(QSize(14, 14))
        self.btnTestOllama.setFixedHeight(34)
        self.btnTestOllama.setCursor(Qt.PointingHandCursor)
        self.btnTestOllama.setStyleSheet(
            f"QPushButton {{ background: {t['primary']}; color: {t['primary_fg']}; border: none; "
            f"border-radius: 6px; padding: 0 14px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {t['primary_hover']}; }}"
        )
        self.btnTestOllama.clicked.connect(self.test_ollama_connection)
        mod_row.addWidget(self.btnTestOllama)
        oc.addLayout(mod_row)

        # Caixa interna de diagnóstico de hardware
        status_box = QFrame(ollama_card)
        status_box.setStyleSheet(
            f"QFrame {{ background: {t['sidebar']}; border: 1px solid {t['border']}; border-radius: 8px; }}"
        )
        sb_lay = QVBoxLayout(status_box)
        sb_lay.setContentsMargins(12, 10, 12, 10)
        sb_lay.setSpacing(4)
        self.ollamaStatusTitle = QLabel("Status do Servidor Ollama: Não Verificado", status_box)
        self.ollamaStatusTitle.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {t['fg']}; border: none; background: transparent;")
        self.ollamaStatusBody = QLabel(
            "Clique em Verificar Conexão e Hardware para listar modelos instalados e detectar GPU ou CPU.",
            status_box,
        )
        self.ollamaStatusBody.setWordWrap(True)
        self.ollamaStatusBody.setStyleSheet(f"font-size: 11px; color: {t['fg_muted']}; border: none; background: transparent;")
        sb_lay.addWidget(self.ollamaStatusTitle)
        sb_lay.addWidget(self.ollamaStatusBody)
        oc.addWidget(status_box)

        lbl_route = QLabel("Estratégia de Roteamento dos Agentes", ollama_card)
        lbl_route.setStyleSheet(f"font-size: 12px; color: {t['fg_muted']};")
        oc.addWidget(lbl_route)

        self.routingCombo = ComboBox(ollama_card)
        self.routingCombo.setFixedHeight(34)
        r_idx = 0
        for idx, (mode_key, mode_label) in enumerate(self._ROUTING_MODES):
            self.routingCombo.addItem(mode_label, userData=mode_key)
            if mode_key == AppState.ROUTING_MODE:
                r_idx = idx
        self.routingCombo.setCurrentIndex(r_idx)
        self.routingCombo.currentIndexChanged.connect(self.update_routing_mode)
        oc.addWidget(self.routingCombo)

        lay.addWidget(ollama_card)

        # Cartão 2: RapidOCR Latino
        ocr_card = self._make_card(container)
        ocr_lay = QVBoxLayout(ocr_card)
        ocr_lay.setContentsMargins(18, 16, 18, 16)
        ocr_lay.setSpacing(6)

        engine, is_latin = get_rapidocr_engine()
        ocr_title = (
            "RapidOCR ONNX (Modelo Latino PP-OCRv5) Ativo"
            if (engine is not None and is_latin)
            else "RapidOCR ONNX Ativo" if engine is not None else "RapidOCR Indisponível"
        )
        lbl_ocr_t = QLabel(ocr_title, ocr_card)
        lbl_ocr_t.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {t['fg']};")
        ocr_lay.addWidget(lbl_ocr_t)

        lbl_ocr_b = QLabel(
            "Reconhecimento óptico acelerado localmente preservando acentuação em português e corrigindo "
            "automaticamente páginas digitalizadas em 90 graus, 180 graus ou 270 graus. PDFs digitais usam PyMuPDF direto.",
            ocr_card,
        )
        lbl_ocr_b.setWordWrap(True)
        lbl_ocr_b.setStyleSheet(f"font-size: 12px; color: {t['fg_muted']};")
        ocr_lay.addWidget(lbl_ocr_b)
        lay.addWidget(ocr_card)

        # Cartão 3: Privacidade 100% Offline
        priv_card = self._make_card(container)
        p_lay = QHBoxLayout(priv_card)
        p_lay.setContentsMargins(18, 14, 18, 14)
        p_lay.setSpacing(12)

        ico_sh = QLabel(priv_card)
        ico_sh.setPixmap(svg_pixmap("shield", t["success"], 20))
        p_lay.addWidget(ico_sh, 0, Qt.AlignTop)

        p_txt_col = QVBoxLayout()
        p_txt_col.setSpacing(4)
        lbl_pt = QLabel("Privacidade Absoluta (Arquitetura 100% Offline)", priv_card)
        lbl_pt.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {t['fg']};")
        p_txt_col.addWidget(lbl_pt)

        lbl_pb = QLabel(
            "Nenhum arquivo, texto ou dado pessoal sai do seu computador. Todo o processamento ocorre na memória local.",
            priv_card,
        )
        lbl_pb.setWordWrap(True)
        lbl_pb.setStyleSheet(f"font-size: 12px; color: {t['fg_muted']};")
        p_txt_col.addWidget(lbl_pb)
        p_lay.addLayout(p_txt_col, 1)
        lay.addWidget(priv_card)

        lay.addStretch(1)
        scroll.setWidget(wrapper)
        outer.addWidget(scroll)

    @staticmethod
    def _make_card(parent: QWidget) -> QFrame:
        t = tokens()
        card = QFrame(parent)
        card.setObjectName("SettingsMinimalCard")
        card.setStyleSheet(
            f"QFrame#SettingsMinimalCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        return card

    def update_ollama_url(self, text: str):
        AppState.set_ollama_base_url(text)

    def update_ollama_model(self, index: int):
        if index >= 0:
            model_id = self.modelCombo.itemData(index)
            if model_id:
                AppState.set_ollama_model(str(model_id))

    def update_routing_mode(self, index: int):
        if index >= 0:
            mode_key = self.routingCombo.itemData(index)
            if mode_key:
                AppState.set_routing_mode(str(mode_key))

    def test_ollama_connection(self):
        self.btnTestOllama.setEnabled(False)
        self.ollamaStatusTitle.setText("Consultando Servidor Ollama e Hardware")
        self.ollamaStatusBody.setText("Verificando modelos instalados e alocação de VRAM")

        self._check_worker = OllamaCheckWorker(
            base_url=AppState.OLLAMA_BASE_URL,
            target_model=AppState.OLLAMA_MODEL,
            warm_up=True,
        )
        self._check_worker.result_ready.connect(self._on_ollama_status_ready)
        self._check_worker.start()

    def _on_ollama_status_ready(self, info: OllamaStatusInfo):
        self.btnTestOllama.setEnabled(True)
        if not info.online:
            self.ollamaStatusTitle.setText("Servidor Ollama Desconectado")
            self.ollamaStatusBody.setText(info.error_message)
            InfoBar.error(
                title="Ollama Offline",
                content="Não foi possível conectar ao servidor local do Ollama.",
                orient=Qt.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=5000,
                parent=self,
            )
            return

        existing_ids = {self.modelCombo.itemData(i) for i in range(self.modelCombo.count())}
        for m_name in info.installed_models:
            if m_name not in existing_ids:
                self.modelCombo.addItem(f"{m_name} (Instalado Localmente)", userData=m_name)

        models_str = ", ".join(info.installed_models) if info.installed_models else "Nenhum modelo baixado"
        if info.running_model:
            if info.using_gpu:
                hw = f"Ollama Online — GPU Ativa ({info.vram_gb:.2f} GB VRAM / {info.vram_percent:.0f}%)"
            else:
                hw = f"Ollama Online — Processador Ativo (RAM: {info.total_size_gb:.2f} GB)"
        else:
            hw = "Ollama Online (Nenhum Modelo Carregado no Momento)"

        self.ollamaStatusTitle.setText(hw)
        self.ollamaStatusBody.setText(f"Modelos no disco: {models_str}")
        InfoBar.success(
            title="Conexão Confirmada",
            content=hw,
            orient=Qt.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=4000,
            parent=self,
        )
