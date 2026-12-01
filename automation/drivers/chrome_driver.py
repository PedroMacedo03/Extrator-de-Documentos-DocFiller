"""
DocFiller v2.0 — Driver do Chrome Dedicado (Selenium 4)
=======================================================
Ideal para portais que exigem conta certificada, Certificado Digital A1/A3
(Token USB) ou extensões do Chrome (ex.: CENSEC, e-Notariado, Registradores ONR,
Gov.br certificado). Mantém perfil persistente em `data/browser_profile`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from automation.drivers.base_driver import BaseBrowserDriver
from automation.drivers.dom_scripts import (
    DOM_CAPTCHA_CHECK_JS,
    DOM_FILLER_JS,
    DOM_SCANNER_JS,
)
from core.paths import DATA_DIR

try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    SELENIUM_AVAILABLE = True
except ImportError:
    SELENIUM_AVAILABLE = False


class ChromeBrowserDriver(BaseBrowserDriver):
    """Driver que controla uma janela dedicada do Google Chrome real com perfil persistente."""

    engine_name = "chrome"

    def __init__(self, profile_dir: Optional[Path] = None):
        self.profile_dir = Path(profile_dir) if profile_dir else (DATA_DIR / "browser_profile")
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._driver: Any = None

    def ensure_started(self) -> bool:
        """Inicia o Chrome se ainda não estiver aberto ou se o usuário tiver fechado a janela."""
        if self.is_alive():
            return True
        if not SELENIUM_AVAILABLE:
            raise RuntimeError("Biblioteca Selenium não está instalada neste ambiente Python.")

        options = Options()
        options.add_argument(f"--user-data-dir={self.profile_dir.resolve()}")
        options.add_argument("--start-maximized")
        options.add_argument("--no-first-run")
        options.add_argument("--no-default-browser-check")
        options.add_experimental_option("excludeSwitches", ["enable-automation"])
        options.add_experimental_option("useAutomationExtension", False)

        self._driver = webdriver.Chrome(options=options)
        return True

    def is_alive(self) -> bool:
        if self._driver is None:
            return False
        try:
            _ = self._driver.current_url
            return True
        except Exception:
            self._driver = None
            return False

    def navigate(self, url: str) -> bool:
        self.ensure_started()
        target = (url or "").strip()
        if not target:
            return False
        if not target.startswith(("http://", "https://", "file://")):
            target = "https://" + target
        self._driver.get(target)
        return True

    def get_current_url(self) -> str:
        if not self.is_alive():
            return ""
        try:
            return str(self._driver.current_url or "")
        except Exception:
            return ""

    def get_page_title(self) -> str:
        if not self.is_alive():
            return ""
        try:
            return str(self._driver.title or "")
        except Exception:
            return ""

    def scan_dom_fields(self) -> List[Dict[str, Any]]:
        if not self.is_alive():
            return []
        try:
            res = self._driver.execute_script(f"return {DOM_SCANNER_JS}")
            return res if isinstance(res, list) else []
        except Exception:
            return []

    def fill_mapped_fields(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not self.is_alive():
            return {"filled": [], "failed": [{"selector": "", "label": "Chrome", "error": "Chrome dedicado não está aberto"}]}
        try:
            res = self._driver.execute_script(f"return ({DOM_FILLER_JS})(arguments[0]);", items)
            if isinstance(res, dict):
                return res
            return {"filled": [], "failed": []}
        except Exception as e:
            return {"filled": [], "failed": [{"selector": "", "label": "Chrome", "error": str(e)}]}

    def detect_captcha_or_gate(self) -> Dict[str, Any]:
        if not self.is_alive():
            return {"detected": False, "reason": ""}
        try:
            res = self._driver.execute_script(f"return {DOM_CAPTCHA_CHECK_JS}")
            return res if isinstance(res, dict) else {"detected": False, "reason": ""}
        except Exception:
            return {"detected": False, "reason": ""}

    def close(self) -> None:
        if self._driver is not None:
            try:
                self._driver.quit()
            except Exception:
                pass
            self._driver = None
