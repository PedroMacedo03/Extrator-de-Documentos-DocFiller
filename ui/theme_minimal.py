"""
DocFiller v2.0 — Sistema de Design Minimalista (Estilo Linear / Raycast)
========================================================================
Centraliza paleta de superfícies, bordas sutis, tipografia limpa e fábrica
de ícones vetoriais SVG (zero emojis em toda a aplicação).
Suporta detecção automática do tema do sistema (Escuro / Claro via qfluentwidgets).
"""

from __future__ import annotations

from typing import Dict
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

try:
    from qfluentwidgets import isDarkTheme
except ImportError:
    def isDarkTheme() -> bool:
        return True


# Paleta semântica estilo Linear / Raycast
DARK_TOKENS: Dict[str, str] = {
    "bg": "#0F1115",
    "sidebar": "#14171D",
    "card": "#181C23",
    "card_hover": "#1E232C",
    "surface_alt": "#12151B",
    "border": "#262B36",
    "border_strong": "#353C4B",
    "fg": "#F1F3F5",
    "fg_muted": "#8B94A5",
    "fg_subtle": "#5F6878",
    "primary": "#0EA5A8",
    "primary_hover": "#12BCC0",
    "primary_soft": "rgba(14, 165, 168, 0.14)",
    "primary_fg": "#FFFFFF",
    "warning": "#E5A00D",
    "warning_soft": "rgba(229, 160, 13, 0.14)",
    "success": "#22C55E",
    "success_soft": "rgba(34, 197, 94, 0.14)",
    "error": "#EF4444",
    "error_soft": "rgba(239, 68, 68, 0.14)",
}

LIGHT_TOKENS: Dict[str, str] = {
    "bg": "#F7F8FA",
    "sidebar": "#F0F2F5",
    "card": "#FFFFFF",
    "card_hover": "#F3F5F8",
    "surface_alt": "#ECEFF4",
    "border": "#DDE2EA",
    "border_strong": "#C5CDD9",
    "fg": "#111827",
    "fg_muted": "#5A6577",
    "fg_subtle": "#8C96A6",
    "primary": "#0B8C90",
    "primary_hover": "#0EA5A8",
    "primary_soft": "rgba(11, 140, 144, 0.10)",
    "primary_fg": "#FFFFFF",
    "warning": "#C27D08",
    "warning_soft": "rgba(194, 125, 8, 0.12)",
    "success": "#16A34A",
    "success_soft": "rgba(22, 163, 74, 0.12)",
    "error": "#DC2626",
    "error_soft": "rgba(220, 38, 38, 0.10)",
}


def tokens() -> Dict[str, str]:
    """Retorna o dicionário de cores semânticas para o tema ativo."""
    return DARK_TOKENS if isDarkTheme() else LIGHT_TOKENS


# Catálogo de SVGs minimalistas (stroke 1.75, estilo Lucide / Linear)
_SVG_PATHS: Dict[str, str] = {
    "plus": '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
    "sidebar": '<rect x="3" y="3" width="18" height="18" rx="2"/><line x1="9" y1="3" x2="9" y2="21"/>',
    "upload": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/>',
    "user": '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    "home": '<path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
    "file": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/>',
    "trash": '<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>',
    "edit": '<path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>',
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "x": '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    "alert": '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
    "external": '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>',
    "chevron-left": '<polyline points="15 18 9 12 15 6"/>',
    "chevron-right": '<polyline points="9 18 15 12 9 6"/>',
    "zoom-in": '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/>',
    "zoom-out": '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="8" y1="11" x2="14" y2="11"/>',
    "refresh": '<polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>',
    "cpu": '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><line x1="9" y1="1" x2="9" y2="4"/><line x1="15" y1="1" x2="15" y2="4"/><line x1="9" y1="20" x2="9" y2="23"/><line x1="15" y1="20" x2="15" y2="23"/><line x1="20" y1="9" x2="23" y2="9"/><line x1="20" y1="14" x2="23" y2="14"/><line x1="1" y1="9" x2="4" y2="9"/><line x1="1" y1="14" x2="4" y2="14"/>',
    "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
    "copy": '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
}


def svg_icon(name: str, color: str | None = None, size: int = 16) -> QIcon:
    """Renderiza um ícone vetorial SVG nítido em QIcon sem depender de arquivos externos."""
    t = tokens()
    stroke_color = color or t["fg_muted"]
    body = _SVG_PATHS.get(name, _SVG_PATHS["file"])
    svg_str = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{stroke_color}" '
        f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg_str.encode("utf-8")))
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2.0)
    return QIcon(pixmap)


def svg_pixmap(name: str, color: str | None = None, size: int = 24) -> QPixmap:
    """Renderiza um ícone vetorial SVG em QPixmap de alta definição (HiDPI)."""
    t = tokens()
    stroke_color = color or t["primary"]
    body = _SVG_PATHS.get(name, _SVG_PATHS["file"])
    svg_str = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{stroke_color}" '
        f'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg_str.encode("utf-8")))
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2.0)
    return pixmap


def minimal_scrollbar_qss() -> str:
    t = tokens()
    return f"""
        QScrollBar:vertical {{
            background: transparent;
            width: 6px;
            margin: 2px 0;
        }}
        QScrollBar::handle:vertical {{
            background: {t["border_strong"]};
            border-radius: 3px;
            min-height: 24px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0px;
        }}
        QScrollBar:horizontal {{
            background: transparent;
            height: 6px;
            margin: 0 2px;
        }}
        QScrollBar::handle:horizontal {{
            background: {t["border_strong"]};
            border-radius: 3px;
            min-width: 24px;
        }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
            width: 0px;
        }}
    """
