"""
DocFiller v2.0 — Interface Abstrata de Driver de Navegador
==========================================================
Garante que o Inspetor Inteligente, o Preenchedor de Formulários e o Detector
Passivo de CAPTCHA funcionem de forma idêntica no Navegador Embutido
(QWebEngineView) e no Chrome Dedicado (Selenium 4).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List


class BaseBrowserDriver(ABC):
    """Contrato comum para motores de navegação do DocFiller."""

    engine_name: str = "base"

    @abstractmethod
    def is_alive(self) -> bool:
        """Retorna True se o navegador/aba está ativo e pronto para comandos."""

    @abstractmethod
    def navigate(self, url: str) -> bool:
        """Abre a URL informada."""

    @abstractmethod
    def get_current_url(self) -> str:
        """Retorna a URL atualmente carregada."""

    @abstractmethod
    def get_page_title(self) -> str:
        """Retorna o título da página atual."""

    @abstractmethod
    def scan_dom_fields(self) -> List[Dict[str, Any]]:
        """Varre o DOM visível e retorna metadados dos campos preenchíveis."""

    @abstractmethod
    def fill_mapped_fields(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Preenche os campos mapeados e retorna {filled: [...], failed: [...]}."""

    @abstractmethod
    def detect_captcha_or_gate(self) -> Dict[str, Any]:
        """Verifica passivamente presença de CAPTCHA ou barreira de autenticação."""

    @abstractmethod
    def close(self) -> None:
        """Encerra ou oculta a sessão do navegador de forma limpa."""
