"""DocFiller v2.0 — Módulo de Automação Web (Motor Duplo)."""

from .payload_builder import build_session_payload, FIELD_KEY_LABELS
from .profile_manager import SiteProfileManager
from .smart_mapper import map_dom_fields

__all__ = [
    "build_session_payload",
    "FIELD_KEY_LABELS",
    "SiteProfileManager",
    "map_dom_fields",
]
