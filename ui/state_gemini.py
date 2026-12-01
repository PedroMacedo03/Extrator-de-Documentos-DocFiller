"""
DocFiller v2.0 — Estado da Aplicação (100% Local e Offline)
===========================================================
Armazena variáveis globais de configuração e preferências persistidas
em data/settings.json (URL do Ollama, modelo 7B/14B, modo de roteamento
dos agentes locais e caminho de fallback do Tesseract).
"""

import json
from pathlib import Path

from core.paths import SETTINGS_FILE, get_default_tesseract_path


class AppState:
    # Configurações do Backend Único Local (Ollama)
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "qwen2.5:7b-instruct"
    OLLAMA_VISION_MODEL: str = "qwen2.5vl:7b"

    # Modo de Roteamento do Gatekeeper:
    # - "hybrid": Atalho determinístico nos 7 tipos fechados completos + Ollama nos 13 tipos de prosa/incompletos
    # - "always_llm": Todos os documentos passam pelo Agente 3 (âncoras) + Agente 4 (Ollama)
    # - "deterministic_only": Apenas Agentes 1, 2 e 3 (sem acionar o Ollama)
    ROUTING_MODE: str = "hybrid"

    # Caminho de fallback secundário do Tesseract (RapidOCR Latino é o motor primário)
    TESSERACT_PATH: str = get_default_tesseract_path()

    # Configuração de Automação (reservada para versões futuras)
    HEADLESS_MODE: bool = False

    # Explorador de Arquivos Integrado (aba Upload)
    LAST_EXPLORER_DIR: str = ""
    PINNED_FOLDERS: list = []

    # Dados do Requerente (usados nos portais que pedem suas informações / e-mail de envio)
    REQUESTER_NAME: str = ""
    REQUESTER_CPF: str = ""
    REQUESTER_EMAIL: str = ""
    REQUESTER_PHONE: str = ""

    @classmethod
    def load_settings(cls):
        """Carrega preferências salvas no disco (data/settings.json)."""
        try:
            if SETTINGS_FILE.exists():
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)

                    if data.get("ollama_base_url"):
                        cls.OLLAMA_BASE_URL = str(data["ollama_base_url"]).strip()
                    if data.get("ollama_model"):
                        cls.OLLAMA_MODEL = str(data["ollama_model"]).strip()
                    if data.get("routing_mode") in ("hybrid", "always_llm", "deterministic_only"):
                        cls.ROUTING_MODE = str(data["routing_mode"]).strip()

                    if data.get("tesseract_path"):
                        saved_path = str(data["tesseract_path"]).strip()
                        if Path(saved_path).is_file():
                            cls.TESSERACT_PATH = saved_path
                        else:
                            cls.TESSERACT_PATH = get_default_tesseract_path()
                    else:
                        cls.TESSERACT_PATH = get_default_tesseract_path()

                    if "headless_mode" in data:
                        cls.HEADLESS_MODE = bool(data["headless_mode"])
                    if data.get("last_explorer_dir"):
                        cls.LAST_EXPLORER_DIR = str(data["last_explorer_dir"]).strip()
                    if isinstance(data.get("pinned_folders"), list):
                        cls.PINNED_FOLDERS = [str(p).strip() for p in data["pinned_folders"] if str(p).strip()]
                    if data.get("requester_name"):
                        cls.REQUESTER_NAME = str(data["requester_name"]).strip()
                    if data.get("requester_cpf"):
                        cls.REQUESTER_CPF = str(data["requester_cpf"]).strip()
                    if data.get("requester_email"):
                        cls.REQUESTER_EMAIL = str(data["requester_email"]).strip()
                    if data.get("requester_phone"):
                        cls.REQUESTER_PHONE = str(data["requester_phone"]).strip()
        except Exception as e:
            print(f"[AVISO] Falha ao carregar settings.json: {e}")

    @classmethod
    def save_settings(cls):
        """Salva preferências persistentes no disco (data/settings.json)."""
        try:
            SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "ollama_base_url": cls.OLLAMA_BASE_URL,
                "ollama_model": cls.OLLAMA_MODEL,
                "routing_mode": cls.ROUTING_MODE,
                "tesseract_path": cls.TESSERACT_PATH,
                "headless_mode": cls.HEADLESS_MODE,
                "last_explorer_dir": cls.LAST_EXPLORER_DIR,
                "pinned_folders": cls.PINNED_FOLDERS,
                "requester_name": cls.REQUESTER_NAME,
                "requester_cpf": cls.REQUESTER_CPF,
                "requester_email": cls.REQUESTER_EMAIL,
                "requester_phone": cls.REQUESTER_PHONE,
            }
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[ERRO] Falha ao salvar settings.json: {e}")

    @classmethod
    def set_ollama_base_url(cls, url: str):
        cls.OLLAMA_BASE_URL = (url or "http://127.0.0.1:11434").strip().rstrip("/")
        cls.save_settings()

    @classmethod
    def set_ollama_model(cls, model: str):
        cls.OLLAMA_MODEL = (model or "qwen2.5:7b-instruct").strip()
        cls.save_settings()

    @classmethod
    def set_routing_mode(cls, mode: str):
        if mode in ("hybrid", "always_llm", "deterministic_only"):
            cls.ROUTING_MODE = mode
            cls.save_settings()

    @classmethod
    def set_tesseract_path(cls, path: str):
        cls.TESSERACT_PATH = path.strip()
        cls.save_settings()

    @classmethod
    def restore_bundled_tesseract(cls) -> str:
        cls.TESSERACT_PATH = get_default_tesseract_path()
        cls.save_settings()
        return cls.TESSERACT_PATH

    @classmethod
    def set_last_explorer_dir(cls, folder: str):
        cls.LAST_EXPLORER_DIR = (folder or "").strip()
        cls.save_settings()

    @classmethod
    def toggle_pinned_folder(cls, folder: str) -> bool:
        norm = str(Path(folder).resolve())
        existing = [str(Path(p).resolve()) for p in cls.PINNED_FOLDERS]
        if norm in existing:
            cls.PINNED_FOLDERS = [p for p in cls.PINNED_FOLDERS if str(Path(p).resolve()) != norm]
            cls.save_settings()
            return False
        cls.PINNED_FOLDERS.append(norm)
        cls.save_settings()
        return True

    @classmethod
    def set_requester_info(cls, name: str, cpf: str, email: str, phone: str):
        cls.REQUESTER_NAME = (name or "").strip()
        cls.REQUESTER_CPF = (cpf or "").strip()
        cls.REQUESTER_EMAIL = (email or "").strip()
        cls.REQUESTER_PHONE = (phone or "").strip()
        cls.save_settings()


AppState.load_settings()
