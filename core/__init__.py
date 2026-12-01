"""
DocFiller v2.0 — Módulo Core (100% Local)
=========================================
[GEMINI - CORREÇÃO C4]: Pacote Python explícito para importações seguras.
"""

from .database_gemini import DatabaseManager
from .entity_resolver_gemini import EntityResolver  # [Opus - v1.1 Sessions Redesign]
from .masker_gemini import DataMasker
from .models_gemini import ExtractedDocument
from .ocr_local_gemini import HybridOCR
from .organizer_gemini import DocumentOrganizer
from .agents.orchestrator import LocalAgentOrchestrator
from .agents.ollama_agent import OllamaLLMAgent
from .agents.deterministic_agent import DeterministicExtractorAgent

from . import paths

__all__ = [
    "DatabaseManager",
    "EntityResolver",
    "DataMasker",
    "ExtractedDocument",
    "HybridOCR",
    "DocumentOrganizer",
    "LocalAgentOrchestrator",
    "OllamaLLMAgent",
    "DeterministicExtractorAgent",
    "paths",
]
