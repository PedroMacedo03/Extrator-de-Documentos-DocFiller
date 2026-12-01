"""
DocFiller v2.0 — Orquestrador do Pipeline Multi-Agente 100% Local
=================================================================

Coordena a execução sequencial e offline dos 5 agentes:
  1. HybridOCR (PyMuPDF Nativo + RapidOCR PP-OCRv5 Latino + Correção 90°/270°/180°)
  2. LocalSegmenterAgent (Segmentação e Classificação NFKD local)
  3. DeterministicExtractorAgent + Gatekeeper (20 tipos mapeados)
  4. Chunker Semântico/Cronológico + OllamaLLMAgent (7B/14B + JSON Schema plano)
  5. Persistência SQLite + EntityResolver (Pessoas e Imóveis)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from core.database_gemini import DatabaseManager
from core.entity_resolver_gemini import EntityResolver
from core.models_gemini import ExtractedDocument
from core.ocr_local_gemini import HybridOCR

from .deterministic_agent import DeterministicExtractorAgent
from .ollama_agent import OllamaLLMAgent
from .segmenter_agent import LocalSegmenterAgent, convert_image_to_pdf, split_pdf
from .vision_agent import (
    OllamaVisionAgent,
    ensure_ollama_running,
    is_vision_model_installed,
)


@dataclass
class PipelineResult:
    row_ids: List[int] = field(default_factory=list)
    failed_segments: List[str] = field(default_factory=list)
    used_llm_count: int = 0
    used_deterministic_count: int = 0
    used_vision_count: int = 0


class LocalAgentOrchestrator:
    """
    Orquestra a extração 100% local de um arquivo (PDF, PNG, JPG, TIFF)
    sem nenhuma dependência de nuvem ou chave de API.
    """

    def __init__(
        self,
        ollama_base_url: str = "http://127.0.0.1:11434",
        ollama_model: str = "qwen2.5:7b-instruct",
        routing_mode: str = "hybrid",  # "hybrid" | "always_llm" | "deterministic_only"
        tesseract_cmd: Optional[str] = None,
        db: Optional[DatabaseManager] = None,
        vision_model: str = "qwen2.5vl:7b",
    ):
        self.ollama_base_url = ollama_base_url
        self.ollama_model = ollama_model
        self.vision_model = vision_model
        self.routing_mode = routing_mode
        self.db = db or DatabaseManager()
        self.resolver = EntityResolver(self.db)
        self.ocr = HybridOCR(tesseract_cmd=tesseract_cmd)
        self.segmenter = LocalSegmenterAgent()
        self.deterministic = DeterministicExtractorAgent()
        self.llm_agent = OllamaLLMAgent(
            model_name=ollama_model,
            base_url=ollama_base_url,
        )
        self.vision_agent = OllamaVisionAgent(
            model_name=vision_model,
            base_url=ollama_base_url,
        )

    def _run_vision_pipeline(
        self,
        saved_path: Path,
        original_name: str,
        session_id: Optional[int],
        result: PipelineResult,
        emit_cb: Callable[[int, str], None],
    ) -> PipelineResult:
        emit_cb(35, f"Agente Visão ({self.vision_model}): lendo manuscrito diretamente da imagem")
        v_res = self.vision_agent.extract_from_file(
            saved_path,
            status_cb=lambda msg: emit_cb(65, msg),
        )
        doc_type = v_res["doc_type"]
        extracted_data = v_res["extracted_data"]

        emit_cb(88, "Agente 5 (Entidades): consolidando pessoas e imóveis extraídos")
        row_id = self.db.log_extraction(
            saved_file_path=saved_path,
            original_name=original_name,
            doc_type=doc_type,
            extracted_data=extracted_data,
            session_id=session_id,
        )
        result.row_ids.append(row_id)
        result.used_vision_count += 1

        if session_id is not None:
            self.resolver.link_extraction(
                session_id=session_id,
                extraction_id=row_id,
                doc_type=doc_type,
                extracted_data=extracted_data,
            )

        emit_cb(100, "Leitura visual local concluída com sucesso")
        return result

    def process_file(
        self,
        file_path: str | Path,
        session_id: Optional[int] = None,
        progress_cb: Optional[Callable[[int, str], None]] = None,
        force_vision: bool = False,
        reading_mode: str = "auto",  # "auto" | "vision" | "ocr"
    ) -> PipelineResult:
        """
        Executa todo o pipeline local para um arquivo e persiste os resultados no banco.
        - reading_mode="auto" (padrão): usa o classificador binário leve em CPU (~25 ms)
          para enviar manuscritos direto ao Agente Visão e documentos impressos ao RapidOCR
          (com pré-processamento visual em ambos).
        - reading_mode="vision" (ou force_vision=True): vai direto ao Agente Visão.
        - reading_mode="ocr": força o pipeline de OCR impresso.
        """
        def _emit(pct: int, msg: str):
            if progress_cb:
                progress_cb(pct, msg)

        mode = "vision" if force_vision else (reading_mode or "auto").strip().lower()
        if mode not in ("auto", "vision", "ocr"):
            mode = "auto"

        result = PipelineResult()
        src_path = Path(file_path)

        # 1. Cópia local segura
        _emit(10, "Salvando cópia local do documento")
        saved_path = self.db.save_file_locally(src_path)

        if saved_path.suffix.lower() in (".tif", ".tiff"):
            saved_path = convert_image_to_pdf(saved_path, saved_path.parent)

        # Modo Visão explícito: pula OCR impresso e vai direto para o VLM local
        if mode == "vision":
            _emit(20, "Endireitando, clareando e preparando página para o Agente Visão")
            return self._run_vision_pipeline(
                saved_path=saved_path,
                original_name=src_path.name,
                session_id=session_id,
                result=result,
                emit_cb=_emit,
            )

        # Modo Automático: classificador binário leve em CPU (zero VRAM, ~25 ms)
        if mode == "auto" and self.routing_mode != "deterministic_only":
            try:
                from core.image_preprocessor import inspect_file_for_auto_routing
                _emit(16, "Analisando tipo de leitura (Modo Automático em CPU)")
                is_native_pdf, decision = inspect_file_for_auto_routing(saved_path)
                if not is_native_pdf and decision is not None:
                    blur_note = " (aviso: imagem com foco baixo)" if decision.is_blurry else ""
                    if decision.route == "VISION":
                        if ensure_ollama_running(self.ollama_base_url) and is_vision_model_installed(self.vision_model, self.ollama_base_url):
                            reason_txt = ", ".join(decision.reasons[:2]) or "escrita livre/manuscrita"
                            _emit(24, f"Classificador Automático -> Visão ({reason_txt}){blur_note}")
                            return self._run_vision_pipeline(
                                saved_path=saved_path,
                                original_name=src_path.name,
                                session_id=session_id,
                                result=result,
                                emit_cb=_emit,
                            )
                    elif decision.is_blurry:
                        _emit(20, "Endireitando e clareando imagem (aviso: foto levemente desfocada)")
            except Exception:
                pass

        # 2. Agente 1: OCR Híbrido Local (PyMuPDF + Pré-processamento + RapidOCR Latino)
        _emit(25, "Agente 1 (RapidOCR Latino): endireitando, clareando e lendo páginas")
        pages, page_confs, avg_conf = self.ocr.extract_pages_with_meta(saved_path)
        total_chars = sum(len(p.strip()) for p in pages)

        # Fallback automático para Visão Local em manuscritos ou scans de baixíssima legibilidade
        looks_handwritten_or_unreadable = (total_chars < 120) or (avg_conf > 0 and avg_conf < 0.72)
        if looks_handwritten_or_unreadable and mode != "ocr" and self.routing_mode != "deterministic_only":
            if ensure_ollama_running(self.ollama_base_url) and is_vision_model_installed(self.vision_model, self.ollama_base_url):
                _emit(30, f"Documento manuscrito ou baixa confiança ({avg_conf:.0%}): acionando Agente Visão ({self.vision_model})")
                return self._run_vision_pipeline(
                    saved_path=saved_path,
                    original_name=src_path.name,
                    session_id=session_id,
                    result=result,
                    emit_cb=_emit,
                )

        if not any(p.strip() for p in pages):
            raise ValueError(
                "Nenhum texto impresso legível encontrado. Ative o Modo Manuscrito (Visão) "
                f"ou instale o modelo {self.vision_model} no Ollama."
            )

        # 3. Agente 2: Segmentação Multi-Documento Local
        num_pages = len(pages)
        if num_pages > 1:
            _emit(45, f"Agente 2 (Segmentador): analisando {num_pages} páginas localmente")
            segments = self.segmenter.segment(pages)
        else:
            segments = self.segmenter.segment(pages)

        multi = len(segments) > 1
        # Se for documento digitalizado/foto que não bateu com nenhum dos 19 tipos oficiais (OUTROS),
        # aciona automaticamente o Agente Visão Multi-Entidade (ex.: fichas manuscritas, rascunhos de inventário).
        if (
            not multi
            and len(segments) == 1
            and segments[0][2] == "OUTROS"
            and avg_conf < 0.995
            and mode != "ocr"
            and self.routing_mode != "deterministic_only"
        ):
            if ensure_ollama_running(self.ollama_base_url) and is_vision_model_installed(self.vision_model, self.ollama_base_url):
                _emit(48, f"Documento livre/digitalizado (OUTROS): acionando Agente Visão Multi-Entidade ({self.vision_model})")
                return self._run_vision_pipeline(
                    saved_path=saved_path,
                    original_name=src_path.name,
                    session_id=session_id,
                    result=result,
                    emit_cb=_emit,
                )

        if multi:
            sub_paths = split_pdf(saved_path, segments, saved_path.parent, saved_path.stem)
        else:
            sub_paths = [saved_path]

        original_stem = src_path.stem

        # 4. Processamento por segmento (Agente 3 + Gatekeeper + Agente 4 Ollama)
        for idx, ((a, b, seg_type), sub_path) in enumerate(zip(segments, sub_paths), start=1):
            base_pct = 55 + int(40 * (idx - 1) / len(segments))
            seg_pages = pages[a - 1:b]
            seg_confs = page_confs[a - 1:b]
            seg_text = "\n\n".join(seg_pages)
            seg_avg_conf = (sum(seg_confs) / len(seg_confs)) if seg_confs else 0.0
            pages_label = f"página {a}" if a == b else f"páginas {a} a {b}"

            _emit(base_pct, f"Agente 3 (Regras e Regex): analisando documento {idx} de {len(segments)}")

            try:
                extracted_doc = self._extract_single_segment(
                    seg_text=seg_text,
                    hint_type=seg_type,
                    ocr_conf=seg_avg_conf,
                    result=result,
                    status_cb=lambda msg, p=base_pct: _emit(min(p + 10, 95), msg),
                )

                doc_dict = extracted_doc.documento.model_dump(exclude_none=True)
                doc_type = extracted_doc.documento.tipo

                row_id = self.db.log_extraction(
                    saved_file_path=sub_path,
                    original_name=(f"{original_stem} ({pages_label}).pdf" if multi else src_path.name),
                    doc_type=doc_type,
                    extracted_data={"dados": doc_dict, "token_map": {}},
                    session_id=session_id,
                )
                result.row_ids.append(row_id)

                # Agente 5: Resolução de Entidades (Pessoas e Imóveis)
                if session_id is not None:
                    self.resolver.link_extraction(
                        session_id=session_id,
                        extraction_id=row_id,
                        doc_type=doc_type,
                        extracted_data={"dados": doc_dict, "token_map": {}},
                    )

            except Exception as seg_err:
                if not multi:
                    raise
                result.failed_segments.append(f"{pages_label}: {seg_err}")

        if not result.row_ids:
            raise ValueError("Nenhum documento pôde ser extraído: " + "; ".join(result.failed_segments))

        _emit(100, "Processamento local concluído com sucesso")
        return result

    def _extract_single_segment(
        self,
        seg_text: str,
        hint_type: str,
        ocr_conf: float,
        result: PipelineResult,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> ExtractedDocument:
        """Executa o fluxo Agente 3 -> Gatekeeper -> (opcional) Agente 4 Ollama para um segmento."""
        evidence = self.deterministic.extract_evidence(
            raw_text=seg_text,
            hint_doc_type=hint_type,
            ocr_confidence=ocr_conf,
        )

        # Modo somente-determinístico (não aciona o Ollama)
        if self.routing_mode == "deterministic_only":
            _, det_doc, _ = self.deterministic.evaluate_gatekeeper(seg_text, evidence)
            result.used_deterministic_count += 1
            return det_doc or self.deterministic.build_fallback_document_from_evidence(evidence)

        # Modo híbrido (padrão): consulta o Gatekeeper estrito
        if self.routing_mode == "hybrid":
            needs_llm, det_doc, _reason = self.deterministic.evaluate_gatekeeper(seg_text, evidence)
            if not needs_llm and det_doc is not None:
                result.used_deterministic_count += 1
                return det_doc

        # Aciona o Agente 4 (Ollama Local com JSON Schema e Chunker)
        if status_cb:
            status_cb(f"Agente 4 (Ollama {self.ollama_model}): verificando servidor local")
        if not ensure_ollama_running(self.ollama_base_url):
            raise RuntimeError("Servidor Ollama local não está ativo e não pôde ser iniciado automaticamente.")
        if status_cb:
            status_cb(f"Agente 4 (Ollama {self.ollama_model}): estruturando {evidence.doc_type}")
        extracted_doc = self.llm_agent.extract_document(
            raw_text=seg_text,
            evidence=evidence,
            progress_cb=status_cb,
        )
        result.used_llm_count += 1
        return extracted_doc
