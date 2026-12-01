"""
DocFiller v2.0 — Ponte Python <-> Interface Web (QWebChannel)
=============================================================
Expõe toda a lógica 100% local do DocFiller (SQLite, EntityResolver,
LocalAgentOrchestrator, RapidOCR Latino, Ollama /api/ps e prévia PyMuPDF)
para a interface HTML/CSS/JS de alta fidelidade (estilo Linear / Raycast)
sem precisar de servidor HTTP externo.
"""

from __future__ import annotations

import base64
from datetime import datetime
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pymupdf
from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QFileDialog, QWidget

from core.database_gemini import DatabaseManager
from core.entity_resolver_gemini import EntityResolver
from core.ocr_local_gemini import get_rapidocr_engine
from core.paths import APP_DIR, DATA_DIR, DOCUMENTS_DIR
from core.agents.orchestrator import LocalAgentOrchestrator
from core.agents.ollama_agent import check_ollama_status
from ui.state_gemini import AppState
from automation.drivers.chrome_driver import ChromeBrowserDriver
from automation.drivers.embedded_driver import EmbeddedBrowserDriver
from automation.payload_builder import FIELD_KEY_LABELS, build_session_payload, split_address_br
from automation.profile_manager import SiteProfileManager
from automation.smart_mapper import map_dom_fields


DOC_TYPE_FRIENDLY_LABELS: Dict[str, str] = {
    "RG": "CARTEIRA DE IDENTIDADE",
    "CIN": "CARTEIRA DE IDENTIDADE NACIONAL",
    "CNH": "CARTEIRA NACIONAL DE HABILITAÇÃO",
    "CPF": "COMPROVANTE DE CADASTRO DE PESSOA FÍSICA",
    "NASCIMENTO": "CERTIDÃO DE NASCIMENTO",
    "CASAMENTO": "CERTIDÃO DE CASAMENTO",
    "OBITO": "CERTIDÃO DE ÓBITO",
    "ESCRITURA": "ESCRITURA PÚBLICA",
    "ESCRITURA_COMPRA_VENDA": "ESCRITURA DE COMPRA E VENDA",
    "IPTU": "IMPOSTO PREDIAL E TERRITORIAL URBANO",
    "CERTIDAO_IMOVEL": "CERTIDÃO DE MATRÍCULA DE IMÓVEL",
    "FICHA_MANUSCRITA": "FICHA MANUSCRITA",
    "TITULO_ELEITOR": "TÍTULO DE ELEITOR",
    "PASSAPORTE": "PASSAPORTE",
    "CERTIFICADO_RESERVISTA": "CERTIFICADO DE RESERVISTA",
    "CARTAO_SUS": "CARTÃO NACIONAL DE SAÚDE",
    "CARTEIRA_ESTUDANTE_DNE": "CARTEIRA DE IDENTIFICAÇÃO ESTUDANTIL",
    "CARTEIRA_CONSELHO": "CARTEIRA DE CONSELHO PROFISSIONAL",
    "IDENTIDADE_FUNCIONAL": "IDENTIDADE FUNCIONAL",
    "CERTIFICADO_DIPLOMA": "CERTIFICADO OU DIPLOMA",
    "CTPS": "CARTEIRA DE TRABALHO E PREVIDÊNCIA SOCIAL",
    "OUTROS": "DOCUMENTO",
}


def format_doc_type_label(doc_type: str) -> str:
    t = str(doc_type or "OUTROS").strip().upper()
    return DOC_TYPE_FRIENDLY_LABELS.get(t, t)


def format_datetime_br(val: Any) -> str:
    """Formata timestamps do banco no padrão brasileiro HH:MM - DD/MM/AAAA."""
    if not val:
        return "Não informado"
    if isinstance(val, datetime):
        return val.strftime("%H:%M - %d/%m/%Y")
    val_str = str(val).strip()
    try:
        clean = val_str.split(".")[0].replace("T", " ")
        if len(clean) >= 19:
            dt = datetime.strptime(clean[:19], "%Y-%m-%d %H:%M:%S")
            return dt.strftime("%H:%M - %d/%m/%Y")
        elif len(clean) == 10:
            dt = datetime.strptime(clean, "%Y-%m-%d")
            return dt.strftime("%d/%m/%Y")
    except Exception:
        pass
    return val_str


def resolve_doc_path(file_path: str) -> Optional[Path]:
    if not file_path:
        return None
    p = Path(file_path)
    if p.is_file():
        return p
    for base in (APP_DIR, DATA_DIR, DATA_DIR.parent, Path.cwd()):
        cand = base / file_path
        if cand.is_file():
            return cand
    # Fallback: busca pelo nome do arquivo dentro de DATA_DIR/documents
    fname = p.name
    if fname and DOCUMENTS_DIR.exists():
        for match in DOCUMENTS_DIR.rglob(fname):
            if match.is_file():
                return match
    return None


class _WebExtractWorker(QThread):
    progress = Signal(str, int, str)       # (job_id, percent, status_msg)
    completed = Signal(str, dict)          # (job_id, result_dict)
    failed = Signal(str, str)              # (job_id, error_msg)

    def __init__(self, job_id: str, file_path: str, session_id: int, reading_mode: str = "auto"):
        super().__init__()
        self.job_id = job_id
        self.file_path = file_path
        self.session_id = session_id
        self.reading_mode = reading_mode

    def run(self):
        t0 = time.time()
        try:
            self.progress.emit(self.job_id, 8, "Preparando motores locais")
            orch = LocalAgentOrchestrator(
                ollama_base_url=AppState.OLLAMA_BASE_URL,
                ollama_model=AppState.OLLAMA_MODEL,
                routing_mode=AppState.ROUTING_MODE,
                tesseract_cmd=AppState.TESSERACT_PATH,
                vision_model=AppState.OLLAMA_VISION_MODEL,
            )
            res = orch.process_file(
                file_path=self.file_path,
                session_id=self.session_id,
                progress_cb=lambda pct, msg: self.progress.emit(self.job_id, pct, msg),
                reading_mode=self.reading_mode,
            )
            elapsed = round(time.time() - t0, 1)
            n_docs = len(res.row_ids)
            if res.used_vision_count > 0:
                engine = f"Agente Visão ({AppState.OLLAMA_VISION_MODEL})"
            elif res.used_llm_count > 0 and res.used_deterministic_count == 0:
                engine = f"Ollama ({AppState.OLLAMA_MODEL})"
            elif res.used_deterministic_count > 0 and res.used_llm_count == 0:
                engine = "Agente Determinístico"
            else:
                engine = "Híbrido (Determinístico + Ollama)"

            doc_word = "documento" if n_docs == 1 else "documentos"
            summary = f"{n_docs} {doc_word} extraídos via {engine} em {elapsed} segundos"
            self.completed.emit(
                self.job_id,
                {
                    "summary": summary,
                    "session_id": self.session_id,
                    "row_ids": res.row_ids,
                    "elapsed": elapsed,
                },
            )
        except Exception as e:
            self.failed.emit(self.job_id, str(e))


class _WebOllamaCheckWorker(QThread):
    status_ready = Signal(str)  # JSON string

    def __init__(self, base_url: str, target_model: str):
        super().__init__()
        self.base_url = base_url
        self.target_model = target_model

    def run(self):
        info = check_ollama_status(
            base_url=self.base_url,
            target_model=self.target_model,
            warm_up=True,
        )
        payload = {
            "online": info.online,
            "installed_models": info.installed_models,
            "running_model": info.running_model,
            "using_gpu": info.using_gpu,
            "vram_gb": info.vram_gb,
            "total_size_gb": info.total_size_gb,
            "vram_percent": info.vram_percent,
            "error_message": info.error_message,
        }
        self.status_ready.emit(json.dumps(payload, ensure_ascii=False))


class DocFillerWebBridge(QObject):
    """Objeto registrado no QWebChannel como `window.backend`."""

    # Sinais em tempo real enviados do Python para o JavaScript
    upload_queue_updated = Signal(str)     # JSON list of queue items
    session_data_changed = Signal(int)     # session_id atualizado
    ollama_status_changed = Signal(str)    # JSON status do Ollama
    toast_requested = Signal(str, str)     # (level: success|info|error, message)
    automation_status_changed = Signal(str) # JSON estado do motor de automação
    automation_log_added = Signal(str)      # JSON log da automação
    automation_scan_ready = Signal(str)     # JSON resultado assíncrono do scan
    automation_fill_ready = Signal(str)     # JSON resultado assíncrono do preenchimento
    embedded_url_changed = Signal(str)      # URL atual do navegador embutido
    undo_state_changed = Signal(bool, str)  # (can_undo, last_action_label)

    def __init__(self, parent_window: Optional[QWidget] = None, db: Optional[DatabaseManager] = None):
        super().__init__(parent_window)
        self._parent_window = parent_window
        self.db = db or DatabaseManager()
        self.resolver = EntityResolver(self.db)

        self._queue: List[Dict[str, Any]] = []
        self._pending_jobs: List[Dict[str, Any]] = []
        self._worker: Optional[_WebExtractWorker] = None
        self._ollama_worker: Optional[_WebOllamaCheckWorker] = None
        self._job_counter: int = 0
        self._undo_stack: List[Dict[str, Any]] = []

        # Módulo de Automação Web (Motor Duplo)
        self.profile_manager = SiteProfileManager()
        self._embedded_driver: Optional[EmbeddedBrowserDriver] = None
        self._chrome_driver: Optional[ChromeBrowserDriver] = None
        self._active_engine: str = "embedded"
        self._paused_fill_items: List[Dict[str, Any]] = []
        self._is_automation_paused: bool = False
        self._last_payload_values: Dict[str, str] = {}
        self._active_tjrj_config: Dict[str, str] = {}

    # ──────────────────────────────────────────────────────────────────
    # Sessões (CRUD e Listagem)
    # ──────────────────────────────────────────────────────────────────

    @Slot(str, result=str)
    def list_sessions(self, query: str = "") -> str:
        sessions = self.db.get_all_sessions()
        if not sessions:
            self.db.get_or_create_default_session()
            sessions = self.db.get_all_sessions()

        q = (query or "").strip().lower()
        out = []
        for s in sessions:
            name = s.get("name") or f"Sessão {s.get('seq_number') or s['id']}"
            if q and q not in name.lower():
                continue
            seq = s.get("seq_number") or s["id"]
            doc_count = int(s.get("doc_count", 0) or 0)
            out.append({
                "id": s["id"],
                "seq_number": seq,
                "name": name,
                "doc_count": doc_count,
                "created_at": format_datetime_br(s.get("created_at")),
                "updated_at": format_datetime_br(s.get("updated_at")),
            })
        return json.dumps(out, ensure_ascii=False)

    @Slot(str, result=str)
    def create_session(self, name: str = "") -> str:
        next_seq = self.db.get_next_session_seq_number()
        final_name = (name or "").strip() or f"Sessão {next_seq}"
        sid = self.db.create_session(name=final_name)
        return json.dumps({"id": sid, "name": final_name}, ensure_ascii=False)

    def _emit_undo_state(self) -> None:
        if self._undo_stack:
            self.undo_state_changed.emit(True, self._undo_stack[-1]["label"])
        else:
            self.undo_state_changed.emit(False, "")

    def _push_session_undo(self, session_id: int, label: str) -> None:
        if not session_id or session_id <= 0:
            return
        snap = self.db.capture_session_snapshot(session_id)
        if snap:
            self._undo_stack.append({"label": label, "snapshot": snap})
            if len(self._undo_stack) > 30:
                self._undo_stack.pop(0)
            self._emit_undo_state()

    @Slot(result=str)
    def get_undo_state(self) -> str:
        can_undo = len(self._undo_stack) > 0
        label = self._undo_stack[-1]["label"] if can_undo else ""
        return json.dumps({"can_undo": can_undo, "label": label, "count": len(self._undo_stack)}, ensure_ascii=False)

    @Slot(result=int)
    def undo_session_action(self) -> int:
        """Reverte a última alteração feita na aba Sessões."""
        if not self._undo_stack:
            return 0
        entry = self._undo_stack.pop()
        snap = entry["snapshot"]
        label = entry["label"]
        ok = self.db.restore_session_snapshot(snap)
        self._emit_undo_state()
        if ok:
            sid = int(snap["session_id"])
            self.toast_requested.emit("info", f"Alteração desfeita: {label}")
            return sid
        self.toast_requested.emit("error", "Não foi possível desfazer a alteração")
        return 0

    @Slot(int, str, result=bool)
    def rename_session(self, session_id: int, new_name: str) -> bool:
        if not (new_name or "").strip():
            return False
        self._push_session_undo(session_id, "Renomear sessão")
        return bool(self.db.rename_session(session_id, new_name.strip()))

    @Slot(int, result=bool)
    def delete_session(self, session_id: int) -> bool:
        return bool(self.db.delete_session(session_id))

    # ──────────────────────────────────────────────────────────────────
    # Detalhes Completos de uma Sessão (Pessoas, Imóveis, Documentos)
    # ──────────────────────────────────────────────────────────────────

    @Slot(int, result=str)
    def get_session_detail(self, session_id: int) -> str:
        self.resolver.ensure_session_resolved(session_id)
        session = self.db.get_session(session_id)
        if not session:
            return json.dumps({"error": "Sessão não encontrada"}, ensure_ascii=False)

        docs_raw = self.db.get_session_extractions(session_id)
        links = self.db.get_session_links(session_id)
        persons_raw = self.db.get_session_persons(session_id)
        properties_raw = self.db.get_session_properties(session_id)

        person_name_map = {p["id"]: (p.get("display_name") or "PESSOA SEM NOME") for p in persons_raw}
        prop_label_map = {pr["id"]: (pr.get("label") or "IMÓVEL") for pr in properties_raw}

        # Mapeia cada extraction_id para os nomes vinculados
        doc_linked_labels: Dict[int, List[str]] = {}
        person_roles: Dict[int, str] = {}
        for lk in links:
            eid = lk["extraction_id"]
            if lk["entity_type"] == "PERSON":
                pname = person_name_map.get(lk["entity_id"])
                if pname:
                    doc_linked_labels.setdefault(eid, [])
                    if pname not in doc_linked_labels[eid]:
                        doc_linked_labels[eid].append(pname)
                if lk.get("role") and lk["entity_id"] not in person_roles:
                    person_roles[lk["entity_id"]] = lk["role"]
            elif lk["entity_type"] == "PROPERTY":
                prname = prop_label_map.get(lk["entity_id"])
                if prname:
                    doc_linked_labels.setdefault(eid, [])
                    if prname not in doc_linked_labels[eid]:
                        doc_linked_labels[eid].append(prname)

        all_docs = []
        for d in docs_raw:
            did = d["id"]
            all_docs.append({
                "id": did,
                "document_type": d.get("document_type") or "OUTROS",
                "type_label": format_doc_type_label(d.get("document_type") or "OUTROS"),
                "original_filename": d.get("original_name") or d.get("original_filename") or "Documento",
                "saved_file_path": d.get("file_path") or d.get("saved_file_path") or "",
                "linked_to": ", ".join(doc_linked_labels.get(did, [])) or "Sem vínculo",
            })

        persons_out = []
        for p in persons_raw:
            pid = p["id"]
            try:
                p_overrides = json.loads(p.get("overrides_json") or "{}")
            except Exception:
                p_overrides = {}
            fields = self.resolver.consolidate_person_data(pid)
            p_docs = self.db.get_entity_extractions("PERSON", pid)
            serialized_fields = []
            for f in fields:
                sf = self._serialize_field(f)
                if f.key == "nome_pais":
                    mae_val, pai_val = self._split_parents(f.display_value or "")
                    mae_ov = "nome_mae" in p_overrides and bool(str(p_overrides["nome_mae"]).strip())
                    pai_ov = "nome_pai" in p_overrides and bool(str(p_overrides["nome_pai"]).strip())
                    sf["mae"] = str(p_overrides["nome_mae"]).strip().upper() if mae_ov else mae_val
                    sf["pai"] = str(p_overrides["nome_pai"]).strip().upper() if pai_ov else pai_val
                    sf["mae_overridden"] = mae_ov
                    sf["pai_overridden"] = pai_ov
                serialized_fields.append(sf)

            persons_out.append({
                "id": pid,
                "display_name": p.get("display_name") or "PESSOA SEM NOME",
                "role": person_roles.get(pid, "TITULAR"),
                "doc_count": int(p.get("doc_count", 0) or 0),
                "fields": serialized_fields,
                "documents": [
                    {
                        "id": pd["id"],
                        "document_type": pd.get("document_type") or "OUTROS",
                        "type_label": format_doc_type_label(pd.get("document_type") or "OUTROS"),
                        "original_filename": pd.get("original_name") or pd.get("original_filename") or "Documento",
                        "saved_file_path": pd.get("file_path") or pd.get("saved_file_path") or "",
                    }
                    for pd in p_docs
                ],
            })

        properties_out = []
        for pr in properties_raw:
            prid = pr["id"]
            try:
                pr_overrides = json.loads(pr.get("overrides_json") or "{}")
            except Exception:
                pr_overrides = {}
            fields = self.resolver.consolidate_property_data(prid)
            pr_docs = self.db.get_entity_extractions("PROPERTY", prid)
            serialized_prop_fields = []
            for f in fields:
                sf = self._serialize_field(f)
                if f.key == "endereco_completo":
                    logr_val, comp_val, bair_val = split_address_br(f.display_value or "")
                    logr_ov = "endereco_logradouro" in pr_overrides and bool(str(pr_overrides["endereco_logradouro"]).strip())
                    comp_ov = "endereco_complemento" in pr_overrides and bool(str(pr_overrides["endereco_complemento"]).strip())
                    bair_ov = "endereco_bairro" in pr_overrides and bool(str(pr_overrides["endereco_bairro"]).strip())
                    sf["logradouro"] = str(pr_overrides["endereco_logradouro"]).strip().upper() if logr_ov else logr_val
                    sf["complemento"] = str(pr_overrides["endereco_complemento"]).strip().upper() if comp_ov else comp_val
                    sf["bairro"] = str(pr_overrides["endereco_bairro"]).strip().upper() if bair_ov else bair_val
                    sf["logradouro_overridden"] = logr_ov
                    sf["complemento_overridden"] = comp_ov
                    sf["bairro_overridden"] = bair_ov
                serialized_prop_fields.append(sf)

            properties_out.append({
                "id": prid,
                "label": pr.get("label") or "IMÓVEL SEM IDENTIFICAÇÃO",
                "doc_count": int(pr.get("doc_count", 0) or 0),
                "fields": serialized_prop_fields,
                "documents": [
                    {
                        "id": pd["id"],
                        "document_type": pd.get("document_type") or "OUTROS",
                        "type_label": format_doc_type_label(pd.get("document_type") or "OUTROS"),
                        "original_filename": pd.get("original_name") or pd.get("original_filename") or "Documento",
                        "saved_file_path": pd.get("file_path") or pd.get("saved_file_path") or "",
                    }
                    for pd in pr_docs
                ],
            })

        payload = {
            "session": {
                "id": session["id"],
                "seq_number": session.get("seq_number") or session["id"],
                "name": session.get("name") or f"Sessão {session['id']}",
                "created_at": format_datetime_br(session.get("created_at")),
                "updated_at": format_datetime_br(session.get("updated_at")),
                "doc_count": len(all_docs),
            },
            "persons": persons_out,
            "properties": properties_out,
            "documents": all_docs,
        }
        return json.dumps(payload, ensure_ascii=False)

    @staticmethod
    def _split_parents(raw_parents: str) -> tuple[str, str]:
        """
        Separa `nome_pais` consolidado em `(mae, pai)`.
        Em documentos brasileiros (RG, CNH, Certidões), a convenção de FILIAÇÃO traz
        o nome do Pai em 1º lugar e o nome da Mãe em 2º lugar. Quando há apenas 1 nome,
        atribui-o à Mãe.
        """
        text = (raw_parents or "").strip()
        if not text:
            return "", ""
        parts = [p.strip() for p in text.split(" / ") if p.strip()]
        if len(parts) >= 2:
            # 1º item = Pai, 2º item = Mãe (padrão RG/CNH/Certidões BR)
            return parts[1], parts[0]
        return parts[0], ""

    @staticmethod
    def _serialize_field(f) -> Dict[str, Any]:
        return {
            "key": f.key,
            "label": f.label,
            "display_value": f.display_value or "",
            "extracted_value": f.extracted_value or "",
            "is_overridden": bool(f.is_overridden),
            "has_conflict": bool(f.has_conflict),
            "alternatives": [
                {
                    "value": a.value,
                    "doc_type": format_doc_type_label(a.doc_type),
                    "doc_name": a.doc_name,
                }
                for a in (f.alternatives or [])
            ],
        }

    # ──────────────────────────────────────────────────────────────────
    # Ações em Entidades, Overrides e Documentos
    # ──────────────────────────────────────────────────────────────────

    @Slot(str, int, str, str, int, result=bool)
    def save_entity_override(
        self, entity_type: str, entity_id: int, field_key: str, new_value: str, session_id: int
    ) -> bool:
        if session_id > 0:
            self._push_session_undo(session_id, "Edição de campo")
        val_or_none = None if new_value == "__RESTORE__" else new_value.strip().upper()
        self.db.set_entity_override(entity_type, entity_id, field_key, val_or_none)
        if session_id > 0:
            self.db.touch_session(session_id)
        return True

    @Slot(int, str, result=int)
    def create_person(self, session_id: int, display_name: str) -> int:
        self._push_session_undo(session_id, "Adicionar pessoa")
        pid = self.db.create_person(session_id, display_name=display_name.strip().upper())
        self.db.touch_session(session_id)
        return pid

    @Slot(int, str, int, result=bool)
    def rename_person(self, person_id: int, new_name: str, session_id: int) -> bool:
        if session_id > 0:
            self._push_session_undo(session_id, "Renomear pessoa")
        ok = self.db.rename_person(person_id, new_name.strip().upper())
        if ok and session_id > 0:
            self.db.touch_session(session_id)
        return ok

    @Slot(int, int, int, result=bool)
    def merge_persons(self, target_person_id: int, source_person_id: int, session_id: int) -> bool:
        if session_id > 0:
            self._push_session_undo(session_id, "Mesclar pessoas")
        ok = self.db.merge_persons(target_person_id, source_person_id)
        if ok and session_id > 0:
            self.db.touch_session(session_id)
        return ok

    @Slot(int, int, result=bool)
    def delete_person(self, person_id: int, session_id: int) -> bool:
        if session_id > 0:
            self._push_session_undo(session_id, "Excluir pessoa")
        ok = self.db.delete_person(person_id)
        if ok and session_id > 0:
            self.db.touch_session(session_id)
        return ok

    @Slot(int, str, result=int)
    def create_property(self, session_id: int, label: str) -> int:
        self._push_session_undo(session_id, "Adicionar imóvel")
        prid = self.db.create_property(session_id, label=label.strip().upper())
        self.db.touch_session(session_id)
        return prid

    @Slot(int, str, int, result=bool)
    def rename_property(self, property_id: int, new_label: str, session_id: int) -> bool:
        if session_id > 0:
            self._push_session_undo(session_id, "Renomear imóvel")
        ok = self.db.rename_property(property_id, new_label.strip().upper())
        if ok and session_id > 0:
            self.db.touch_session(session_id)
        return ok

    @Slot(int, int, result=bool)
    def delete_property(self, property_id: int, session_id: int) -> bool:
        if session_id > 0:
            self._push_session_undo(session_id, "Excluir imóvel")
        ok = self.db.delete_property(property_id)
        if ok and session_id > 0:
            self.db.touch_session(session_id)
        return ok

    @Slot(int, int, int, result=bool)
    def reassign_document(self, extraction_id: int, target_person_id: int, session_id: int) -> bool:
        if session_id > 0:
            self._push_session_undo(session_id, "Reatribuir documento")
        links = self.db.get_session_links(session_id)
        person_links = [
            lk for lk in links
            if lk.get("extraction_id") == extraction_id and lk.get("entity_type") == "PERSON"
        ]
        if person_links:
            self.db.reassign_extraction_link(person_links[0]["id"], target_person_id)
        else:
            self.db.add_extraction_link(
                extraction_id=extraction_id,
                entity_type="PERSON",
                entity_id=target_person_id,
                role="TITULAR",
                json_path="pessoa",
            )
        self.db.touch_session(session_id)
        return True

    @Slot(int, int, result=bool)
    def delete_document(self, extraction_id: int, session_id: int) -> bool:
        if session_id > 0:
            self._push_session_undo(session_id, "Excluir documento")
        ok = self.db.delete_extraction(extraction_id)
        if ok and session_id > 0:
            self.db.touch_session(session_id)
        return ok

    @Slot(str)
    def copy_to_clipboard(self, text: str):
        QApplication.clipboard().setText(text)

    @Slot(str, result=bool)
    def open_external_file(self, saved_path: str) -> bool:
        resolved = resolve_doc_path(saved_path)
        if resolved and resolved.is_file():
            os.startfile(str(resolved))
            return True
        return False

    # ──────────────────────────────────────────────────────────────────
    # Prévia em Alta Definição (PyMuPDF -> Base64 PNG)
    # ──────────────────────────────────────────────────────────────────

    @Slot(str, int, float, result=str)
    def render_preview_page(self, saved_path: str, page_index: int = 0, zoom: float = 1.0) -> str:
        resolved = resolve_doc_path(saved_path)
        if not resolved or not resolved.is_file():
            return json.dumps({"ok": False, "error": "Arquivo não encontrado no disco."}, ensure_ascii=False)

        try:
            doc = pymupdf.open(str(resolved))
            try:
                total_pages = len(doc)
                if total_pages <= 0:
                    return json.dumps({"ok": False, "error": "Documento sem páginas."}, ensure_ascii=False)
                idx = max(0, min(total_pages - 1, page_index))
                page = doc.load_page(idx)
                scale = max(0.5, min(3.0, zoom)) * 1.65
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                png_bytes = pix.tobytes("png")
                b64 = base64.b64encode(png_bytes).decode("ascii")
                return json.dumps(
                    {
                        "ok": True,
                        "page_index": idx,
                        "total_pages": total_pages,
                        "width": pix.width,
                        "height": pix.height,
                        "data_url": f"data:image/png;base64,{b64}",
                    },
                    ensure_ascii=False,
                )
            finally:
                doc.close()
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    # ──────────────────────────────────────────────────────────────────
    # Upload de Arquivos + Fila Local de Agentes
    # ──────────────────────────────────────────────────────────────────

    @Slot(int, str, result=str)
    def pick_and_enqueue_files(self, session_id: int, reading_mode: str = "auto") -> str:
        files, _ = QFileDialog.getOpenFileNames(
            self._parent_window,
            "Selecionar Documentos para Extração",
            "",
            "Documentos Suportados (*.pdf *.png *.jpg *.jpeg *.webp *.tif *.tiff);;PDFs (*.pdf);;Imagens (*.png *.jpg *.jpeg *.webp *.tif *.tiff);;Todos os Arquivos (*.*)",
        )
        if files:
            self.enqueue_local_paths(files, session_id, reading_mode=reading_mode)
        return json.dumps(self._queue, ensure_ascii=False)

    def enqueue_local_paths(self, paths: List[str], session_id: Optional[int] = None, reading_mode: str = "auto"):
        valid = [
            fp for fp in paths
            if Path(fp).suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp")
        ]
        if not valid:
            self.toast_requested.emit("error", "Selecione apenas arquivos PDF ou Imagens (PNG, JPG, TIFF).")
            return

        mode = (reading_mode or "auto").strip().lower()
        if mode not in ("auto", "vision", "ocr"):
            mode = "auto"
        mode_labels = {
            "auto": "Aguardando na fila (Leitura Automática)",
            "vision": "Aguardando na fila (Forçar Visão)",
            "ocr": "Aguardando na fila (Forçar OCR)",
        }

        sid = session_id if session_id and session_id > 0 else self.db.get_or_create_default_session()
        for fp in valid:
            p = Path(fp)
            self._job_counter += 1
            job_id = f"job-{self._job_counter}"
            try:
                sz = p.stat().st_size
                size_str = f"{sz / 1024:.1f} KB" if sz < 1024 * 1024 else f"{sz / (1024 * 1024):.2f} MB"
            except Exception:
                size_str = "Tamanho desconhecido"

            job = {
                "id": job_id,
                "filename": p.name,
                "file_path": str(p),
                "size_str": size_str,
                "session_id": sid,
                "reading_mode": mode,
                "status": "queued",
                "percent": 0,
                "detail": mode_labels[mode],
            }
            self._queue.insert(0, job)
            self._pending_jobs.append(job)

        self._emit_queue()
        if self._worker is None or not self._worker.isRunning():
            self._start_next_job()

    @Slot(result=str)
    def get_upload_queue(self) -> str:
        return json.dumps(self._queue, ensure_ascii=False)

    @Slot()
    def clear_upload_queue(self):
        self._pending_jobs.clear()
        self._queue = [j for j in self._queue if j["status"] == "processing"]
        self._emit_queue()

    def _emit_queue(self):
        self.upload_queue_updated.emit(json.dumps(self._queue, ensure_ascii=False))

    def _start_next_job(self):
        if not self._pending_jobs:
            return
        job = self._pending_jobs.pop(0)
        job["status"] = "processing"
        job["percent"] = 5
        job["detail"] = "Iniciando pipeline de agentes locais"
        self._emit_queue()

        self._worker = _WebExtractWorker(
            job["id"],
            job["file_path"],
            job["session_id"],
            reading_mode=str(job.get("reading_mode", "auto")),
        )
        self._worker.progress.connect(self._on_job_progress, Qt.ConnectionType.QueuedConnection)
        self._worker.completed.connect(self._on_job_completed, Qt.ConnectionType.QueuedConnection)
        self._worker.failed.connect(self._on_job_failed, Qt.ConnectionType.QueuedConnection)
        self._worker.start()

    def _find_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        for j in self._queue:
            if j["id"] == job_id:
                return j
        return None

    @Slot(str, int, str)
    def _on_job_progress(self, job_id: str, percent: int, msg: str):
        j = self._find_job(job_id)
        if j:
            j["percent"] = percent
            j["detail"] = msg
            self._emit_queue()

    @Slot(str, dict)
    def _on_job_completed(self, job_id: str, res: dict):
        j = self._find_job(job_id)
        if j:
            j["status"] = "done"
            j["percent"] = 100
            j["detail"] = res.get("summary", "Concluído")
            self._emit_queue()
        self.session_data_changed.emit(int(res.get("session_id", 0)))
        self.toast_requested.emit("success", f"{j['filename'] if j else 'Documento'}: {res.get('summary', 'Concluído')}")
        self._start_next_job()

    @Slot(str, str)
    def _on_job_failed(self, job_id: str, err: str):
        j = self._find_job(job_id)
        if j:
            j["status"] = "error"
            j["detail"] = err
            self._emit_queue()
        self.toast_requested.emit("error", f"Erro ao processar {j['filename'] if j else 'arquivo'}: {err}")
        self._start_next_job()

    # ──────────────────────────────────────────────────────────────────
    # Configurações Locais (Ollama + RapidOCR)
    # ──────────────────────────────────────────────────────────────────

    @Slot(result=str)
    def get_settings(self) -> str:
        engine, is_latin = get_rapidocr_engine()
        return json.dumps(
            {
                "ollama_base_url": AppState.OLLAMA_BASE_URL,
                "ollama_model": AppState.OLLAMA_MODEL,
                "routing_mode": AppState.ROUTING_MODE,
                "rapidocr_available": engine is not None,
                "rapidocr_latin": bool(is_latin),
                "requester_name": AppState.REQUESTER_NAME,
                "requester_cpf": AppState.REQUESTER_CPF,
                "requester_email": AppState.REQUESTER_EMAIL,
                "requester_phone": AppState.REQUESTER_PHONE,
            },
            ensure_ascii=False,
        )

    @Slot(str, str, str, result=bool)
    def save_settings(self, ollama_url: str, ollama_model: str, routing_mode: str) -> bool:
        AppState.set_ollama_base_url(ollama_url)
        AppState.set_ollama_model(ollama_model)
        AppState.set_routing_mode(routing_mode)
        self.toast_requested.emit("success", "Configurações locais salvas")
        return True

    @Slot(str, str, str, str, result=bool)
    def save_requester_settings(self, name: str, cpf: str, email: str, phone: str) -> bool:
        AppState.set_requester_info(name, cpf, email, phone)
        self.toast_requested.emit("success", "Dados do requerente salvos localmente")
        return True

    @Slot()
    def check_ollama_hardware(self):
        self._ollama_worker = _WebOllamaCheckWorker(AppState.OLLAMA_BASE_URL, AppState.OLLAMA_MODEL)
        self._ollama_worker.status_ready.connect(self.ollama_status_changed.emit, Qt.ConnectionType.QueuedConnection)
        self._ollama_worker.start()

    @Slot(result=str)
    def get_local_requirements_status(self) -> str:
        """Verifica disponibilidade de Ollama, modelos de texto/visão e Google Chrome no Windows."""
        import shutil
        import requests as _req

        ollama_exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        ollama_installed = ollama_exe.is_file() or bool(shutil.which("ollama"))

        installed_models: List[str] = []
        ollama_running = False
        try:
            r = _req.get(f"{AppState.OLLAMA_BASE_URL.rstrip('/')}/api/tags", timeout=2)
            if r.status_code == 200:
                ollama_running = True
                installed_models = [str(m.get("name", "")) for m in r.json().get("models", [])]
        except Exception:
            pass

        def _has_model(target: str) -> bool:
            t = target.lower()
            prefix = t.split(":")[0]
            return any(m.lower() == t or m.lower().startswith(prefix + ":") for m in installed_models)

        chrome_candidates = [
            Path(os.environ.get("PROGRAMFILES", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
        chrome_installed = any(p.is_file() for p in chrome_candidates) or bool(shutil.which("chrome"))

        return json.dumps(
            {
                "ollama_installed": ollama_installed,
                "ollama_running": ollama_running,
                "text_model": AppState.OLLAMA_MODEL,
                "text_model_installed": _has_model(AppState.OLLAMA_MODEL),
                "vision_model": AppState.OLLAMA_VISION_MODEL,
                "vision_model_installed": _has_model(AppState.OLLAMA_VISION_MODEL),
                "chrome_installed": chrome_installed,
            },
            ensure_ascii=False,
        )

    @Slot(str)
    def open_external_url(self, url: str) -> None:
        import webbrowser
        if url and url.startswith(("http://", "https://")):
            webbrowser.open(url)

    @Slot(result=bool)
    def run_ollama_pull_terminal(self) -> bool:
        """Abre um terminal PowerShell visível para baixar os modelos gratuitos do Ollama com barra de progresso."""
        import shutil
        import subprocess

        ollama_exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        exe = str(ollama_exe) if ollama_exe.is_file() else (shutil.which("ollama") or "")
        if not exe:
            self.toast_requested.emit("error", "Ollama não encontrado. Instale primeiro pelo botão Baixar Ollama.")
            return False

        cmd = (
            f'& "{exe}" pull {AppState.OLLAMA_MODEL}; '
            f'& "{exe}" pull {AppState.OLLAMA_VISION_MODEL}; '
            'Write-Host "`nModelos baixados com sucesso! Pode fechar esta janela." -ForegroundColor Green; '
            'Pause'
        )
        try:
            subprocess.Popen(["powershell", "-NoExit", "-Command", cmd])
            self.toast_requested.emit("info", "Terminal aberto para baixar os modelos do Ollama")
            return True
        except Exception as e:
            self.toast_requested.emit("error", f"Não foi possível abrir o terminal: {e}")
            return False

    # ──────────────────────────────────────────────────────────────────
    # Automação Web (Motor Duplo: Navegador Embutido + Chrome Dedicado)
    # ──────────────────────────────────────────────────────────────────

    def attach_embedded_webview(self, webview) -> None:
        """Conecta o QWebEngineView dedicado ao driver do Navegador Embutido."""
        self._embedded_driver = EmbeddedBrowserDriver(webview)
        try:
            webview.urlChanged.connect(lambda qurl: self.embedded_url_changed.emit(qurl.toString()))
        except Exception:
            pass

    def shutdown_automation(self) -> None:
        if self._chrome_driver is not None:
            self._chrome_driver.close()

    def _emit_auto_log(self, level: str, message: str) -> None:
        entry = {
            "time": time.strftime("%H:%M:%S"),
            "level": level,
            "message": message,
        }
        self.automation_log_added.emit(json.dumps(entry, ensure_ascii=False))

    def _emit_auto_status(self, state: str, paused_reason: str = "") -> None:
        drv = self._get_active_driver()
        url = drv.get_current_url() if drv and drv.is_alive() else ""
        title = drv.get_page_title() if drv and drv.is_alive() else ""
        payload = {
            "state": state,
            "engine": self._active_engine,
            "url": url,
            "title": title,
            "paused_reason": paused_reason,
            "chrome_alive": bool(self._chrome_driver and self._chrome_driver.is_alive()),
        }
        self.automation_status_changed.emit(json.dumps(payload, ensure_ascii=False))

    def _get_active_driver(self):
        if self._active_engine == "chrome":
            if self._chrome_driver is None:
                self._chrome_driver = ChromeBrowserDriver()
            return self._chrome_driver
        return self._embedded_driver

    @Slot(result=str)
    def list_site_profiles(self) -> str:
        return json.dumps(self.profile_manager.list_profiles(), ensure_ascii=False)

    @Slot(str, result=str)
    def save_site_profile(self, profile_json: str) -> str:
        try:
            data = json.loads(profile_json)
            saved = self.profile_manager.save_profile(data)
            self._emit_auto_log("success", f"Perfil salvo: {saved['name']} ({len(saved.get('mappings', []))} campos)")
            self.toast_requested.emit("success", f"Perfil {saved['name']} salvo com sucesso")
            return json.dumps({"ok": True, "profile": saved}, ensure_ascii=False)
        except Exception as e:
            self.toast_requested.emit("error", f"Erro ao salvar perfil: {e}")
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, result=bool)
    def delete_site_profile(self, profile_id: str) -> bool:
        ok = self.profile_manager.delete_profile(profile_id)
        if ok:
            self._emit_auto_log("info", f"Perfil removido: {profile_id}")
        return ok

    @Slot(int, int, int, result=str)
    def get_automation_payload(self, session_id: int, person_id: int, property_id: int) -> str:
        pid = person_id if person_id > 0 else None
        prid = property_id if property_id > 0 else None
        data = build_session_payload(self.db, self.resolver, session_id, person_id=pid, property_id=prid)
        return json.dumps(data, ensure_ascii=False)

    @Slot(str, str, result=str)
    def open_automation_target(self, url: str, engine: str) -> str:
        eng = "chrome" if (engine or "").strip().lower() == "chrome" else "embedded"
        self._active_engine = eng
        self._is_automation_paused = False
        self._paused_fill_items = []
        target = (url or "").strip()

        try:
            if eng == "embedded":
                if self._parent_window and hasattr(self._parent_window, "show_embedded_browser"):
                    self._parent_window.show_embedded_browser(target)
                elif self._embedded_driver and target:
                    self._embedded_driver.navigate(target)
                self._emit_auto_log("info", f"Navegador Embutido aberto em {target or 'página em branco'}")
                self._emit_auto_status("ready")
                return json.dumps({"ok": True, "engine": "embedded"}, ensure_ascii=False)
            else:
                if self._parent_window and hasattr(self._parent_window, "hide_embedded_browser"):
                    self._parent_window.hide_embedded_browser()
                if self._chrome_driver is None:
                    self._chrome_driver = ChromeBrowserDriver()
                self._chrome_driver.ensure_started()
                if target and target != "about:blank":
                    self._chrome_driver.navigate(target)
                self._emit_auto_log("info", f"Chrome Dedicado aberto em {target or 'nova aba'}")
                self._emit_auto_status("ready")
                return json.dumps({"ok": True, "engine": "chrome"}, ensure_ascii=False)
        except Exception as e:
            self._emit_auto_log("error", f"Falha ao abrir navegador ({eng}): {e}")
            self.toast_requested.emit("error", f"Erro ao abrir navegador: {e}")
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot()
    def hide_embedded_browser(self) -> None:
        if self._parent_window and hasattr(self._parent_window, "hide_embedded_browser"):
            self._parent_window.hide_embedded_browser()

    @Slot(int, int, int, bool)
    def scan_current_page_async(self, session_id: int, person_id: int, property_id: int, use_ollama: bool) -> None:
        """Versão 100% assíncrona (sem QEventLoop aninhado) para o Navegador Embutido e Chrome."""
        drv = self._get_active_driver()
        if not drv or not drv.is_alive():
            self.automation_scan_ready.emit(
                json.dumps({"ok": False, "error": "Nenhum navegador ativo. Clique em Abrir em algum portal primeiro."}, ensure_ascii=False)
            )
            return

        if isinstance(drv, EmbeddedBrowserDriver):
            url = drv.get_current_url()
            title = drv.get_page_title()

            def _on_scanned(dom_fields, captcha_info):
                self._finalize_scan_result(
                    url=url,
                    title=title,
                    dom_fields=dom_fields,
                    captcha_info=captcha_info,
                    session_id=session_id,
                    person_id=person_id,
                    property_id=property_id,
                    use_ollama=use_ollama,
                )

            drv.scan_and_check_async(_on_scanned)
        else:
            res_str = self.scan_current_page(session_id, person_id, property_id, use_ollama)
            self.automation_scan_ready.emit(res_str)

    def _finalize_scan_result(
        self,
        url: str,
        title: str,
        dom_fields: List[Dict[str, Any]],
        captcha_info: Dict[str, Any],
        session_id: int,
        person_id: int,
        property_id: int,
        use_ollama: bool,
    ) -> None:
        pid = person_id if person_id > 0 else None
        prid = property_id if property_id > 0 else None
        payload_data = build_session_payload(self.db, self.resolver, session_id, person_id=pid, property_id=prid)
        payload_values = payload_data.get("values", {})
        self._last_payload_values = dict(payload_values)

        matched_profile = self.profile_manager.find_profile_by_url(url)
        saved_mappings = matched_profile.get("mappings", []) if matched_profile else []
        is_requester_screen = "cadastrarequerente" in (url or "").lower()

        mapped = map_dom_fields(
            dom_fields=dom_fields,
            payload_values=payload_values,
            saved_profile_mappings=saved_mappings,
            use_ollama=bool(use_ollama),
            ollama_base_url=AppState.OLLAMA_BASE_URL,
            ollama_model=AppState.OLLAMA_MODEL,
            prefer_requester=is_requester_screen,
        )

        matched_count = sum(1 for m in mapped if m.get("field_key"))
        self._emit_auto_log(
            "info",
            f"Página analisada ({len(dom_fields)} campos visíveis, {matched_count} mapeados automaticamente)",
        )
        if captcha_info.get("detected"):
            self._emit_auto_log("warn", f"Atenção: {captcha_info.get('reason')}")

        self.automation_scan_ready.emit(
            json.dumps(
                {
                    "ok": True,
                    "url": url,
                    "title": title,
                    "engine": self._active_engine,
                    "matched_profile": matched_profile,
                    "captcha": captcha_info,
                    "fields": mapped,
                    "available_keys": FIELD_KEY_LABELS,
                    "payload_values": payload_values,
                },
                ensure_ascii=False,
            )
        )

    @Slot(str)
    def set_tjrj_selection(self, config_json: str) -> None:
        """Armazena a sub-certidão e comarca ativas escolhidas para o Portal Extrajudicial (TJRJ)."""
        try:
            self._active_tjrj_config = json.loads(config_json) or {}
        except Exception:
            self._active_tjrj_config = {}

    def _resolve_preset_steps_for_url(self, url: str) -> List[Dict[str, Any]]:
        """Resolve os preset_steps do perfil atual (TRF2, PGE RJ ou TJRJ) preenchendo valores do payload."""
        prof = self.profile_manager.find_profile_by_url(url)
        raw_steps = list(prof.get("preset_steps", [])) if prof else []

        # Portal Extrajudicial TJRJ — etapas sensíveis à URL atual:
        # 1) selecionarComarcas -> clica no card RJ/Capital, Niterói, Campos ou Outras Comarcas
        # 2) solicitarCapital / solicitar -> clica no modelo (Ações Cíveis ou Fazendárias)
        # 3) CadastraRequerente -> preenchido automaticamente com Dados do Requerente via prefer_requester
        if prof and prof.get("id") == "portal_extrajudicial_tjrj" and self._active_tjrj_config:
            url_l = (url or "").lower()
            comarca = str(self._active_tjrj_config.get("comarca") or "Capital").strip()
            cert_label = str(self._active_tjrj_config.get("cert_label") or "").strip()

            if "selecionarcomarcas" in url_l:
                comarca_l = comarca.lower()
                if "capital" in comarca_l or "rio de janeiro" in comarca_l:
                    card_txt = "RJ/Capital"
                elif "niter" in comarca_l:
                    card_txt = "Niterói"
                elif "campos" in comarca_l:
                    card_txt = "Campos"
                else:
                    card_txt = "Outras Comarcas"
                raw_steps.append({"action": "click_text", "text": card_txt, "delay_ms": 300})
            elif "solicitar" in url_l and "cadastrarequerente" not in url_l:
                cert_l = cert_label.lower()
                if "civel" in cert_l or "cível" in cert_l:
                    model_txt = "Ações Cíveis"
                elif "fazend" in cert_l:
                    model_txt = "Fazendárias"
                else:
                    model_txt = cert_label
                if model_txt:
                    raw_steps.append({"action": "click_text", "text": model_txt, "delay_ms": 300})

        resolved: List[Dict[str, Any]] = []
        for st in raw_steps:
            item = dict(st)
            fk = item.get("field_key")
            if fk:
                val = self._last_payload_values.get(fk, "")
                if not val and item.get("fallback_key"):
                    val = self._last_payload_values.get(item["fallback_key"], "")
                item["value"] = val
            resolved.append(item)
        return resolved

    @Slot(str, bool)
    def execute_automation_fill_async(self, items_json: str, ignore_captcha: bool = False) -> None:
        """Versão 100% assíncrona (sem QEventLoop aninhado) com suporte a preset_steps (TRF2, PGE RJ, TJRJ)."""
        drv = self._get_active_driver()
        if not drv or not drv.is_alive():
            self.automation_fill_ready.emit(json.dumps({"ok": False, "error": "Navegador não está ativo."}, ensure_ascii=False))
            return

        try:
            items = json.loads(items_json)
        except Exception as e:
            self.automation_fill_ready.emit(json.dumps({"ok": False, "error": f"Lista de campos inválida: {e}"}, ensure_ascii=False))
            return

        active_items = [it for it in items if it.get("enabled", True) and str(it.get("value", "")).strip() != ""]
        url = drv.get_current_url()
        preset_steps = self._resolve_preset_steps_for_url(url)

        if not active_items and not preset_steps:
            self.automation_fill_ready.emit(
                json.dumps({"ok": False, "error": "Nenhum campo habilitado com valor para preencher."}, ensure_ascii=False)
            )
            return

        if isinstance(drv, EmbeddedBrowserDriver):
            def _do_fill_fields(preset_logs=None):
                if preset_logs:
                    ok_steps = sum(1 for lg in preset_logs if lg.get("result", {}).get("ok"))
                    if ok_steps > 0:
                        self._emit_auto_log("info", f"Etapas automáticas do portal executadas ({ok_steps} ações aplicadas)")

                def _on_filled(resp: Dict[str, Any]):
                    self._is_automation_paused = False
                    self._paused_fill_items = []
                    res = resp.get("result") or {"filled": [], "failed": []}
                    cap = resp.get("captcha") or {"detected": False, "reason": ""}
                    filled_n = len(res.get("filled", []))
                    failed_n = len(res.get("failed", []))

                    self._emit_auto_log("success", f"Preenchimento concluído: {filled_n} campos preenchidos, {failed_n} com falha")

                    if cap.get("detected"):
                        reason = cap.get("reason") or "Verificação CAPTCHA na página"
                        self._emit_auto_log("warn", f"Ação manual pendente: {reason}. Resolva o CAPTCHA no navegador para finalizar.")
                        self._emit_auto_status("done")
                        if self._parent_window and hasattr(self._parent_window, "notify_user_attention"):
                            self._parent_window.notify_user_attention(
                                "DocFiller — Campos Preenchidos",
                                f"{filled_n} campo(s) preenchido(s). Resolva o CAPTCHA no navegador e conclua a emissão.",
                            )
                        self.toast_requested.emit("info", f"{filled_n} campo(s) preenchido(s). Falta apenas resolver o CAPTCHA.")
                    else:
                        self._emit_auto_status("done")
                        if filled_n > 0 or preset_logs:
                            self.toast_requested.emit("success", f"Preenchimento aplicado na página ({filled_n} campos)")
                        elif failed_n > 0:
                            self.toast_requested.emit("error", f"Não foi possível preencher {failed_n} campos")

                    self.automation_fill_ready.emit(json.dumps({"ok": True, "paused": False, "result": res, "captcha": cap}, ensure_ascii=False))

                drv.fill_mapped_fields_async(active_items, bool(ignore_captcha), _on_filled)

            if preset_steps:
                drv.run_preset_steps_async(preset_steps, _do_fill_fields)
            else:
                _do_fill_fields([])
        else:
            # No Chrome Dedicado também preenche primeiro os campos normais e depois avisa se houver CAPTCHA
            res = drv.fill_mapped_fields(active_items)
            cap = {"detected": False, "reason": ""} if ignore_captcha else drv.detect_captcha_or_gate()
            filled_n = len(res.get("filled", []))
            failed_n = len(res.get("failed", []))
            self._emit_auto_log("success", f"Preenchimento concluído: {filled_n} campos preenchidos, {failed_n} com falha")
            if cap.get("detected"):
                reason = cap.get("reason") or "Verificação CAPTCHA na página"
                self._emit_auto_log("warn", f"Ação manual pendente: {reason}")
                if self._parent_window and hasattr(self._parent_window, "notify_user_attention"):
                    self._parent_window.notify_user_attention(
                        "DocFiller — Campos Preenchidos",
                        f"{filled_n} campo(s) preenchido(s) no Chrome. Resolva o CAPTCHA para finalizar.",
                    )
                self.toast_requested.emit("info", f"{filled_n} campo(s) preenchido(s). Falta apenas resolver o CAPTCHA.")
            elif filled_n > 0:
                self.toast_requested.emit("success", f"{filled_n} campos preenchidos no Chrome")
            self._emit_auto_status("done")
            self.automation_fill_ready.emit(json.dumps({"ok": True, "paused": False, "result": res, "captcha": cap}, ensure_ascii=False))

    @Slot(int, int, int, bool, result=str)
    def scan_current_page(self, session_id: int, person_id: int, property_id: int, use_ollama: bool) -> str:
        drv = self._get_active_driver()
        if not drv or not drv.is_alive():
            return json.dumps({"ok": False, "error": "Nenhum navegador ativo. Clique em Abrir Site primeiro."}, ensure_ascii=False)

        url = drv.get_current_url()
        title = drv.get_page_title()
        dom_fields = drv.scan_dom_fields()
        captcha_info = drv.detect_captcha_or_gate()

        pid = person_id if person_id > 0 else None
        prid = property_id if property_id > 0 else None
        payload_data = build_session_payload(self.db, self.resolver, session_id, person_id=pid, property_id=prid)
        payload_values = payload_data.get("values", {})
        self._last_payload_values = dict(payload_values)

        matched_profile = self.profile_manager.find_profile_by_url(url)
        saved_mappings = matched_profile.get("mappings", []) if matched_profile else []
        is_requester_screen = "cadastrarequerente" in (url or "").lower()

        mapped = map_dom_fields(
            dom_fields=dom_fields,
            payload_values=payload_values,
            saved_profile_mappings=saved_mappings,
            use_ollama=bool(use_ollama),
            ollama_base_url=AppState.OLLAMA_BASE_URL,
            ollama_model=AppState.OLLAMA_MODEL,
            prefer_requester=is_requester_screen,
        )

        matched_count = sum(1 for m in mapped if m.get("field_key"))
        self._emit_auto_log(
            "info",
            f"Página analisada ({len(dom_fields)} campos visíveis, {matched_count} mapeados automaticamente)",
        )
        if captcha_info.get("detected"):
            self._emit_auto_log("warn", f"Atenção: {captcha_info.get('reason')}")

        return json.dumps(
            {
                "ok": True,
                "url": url,
                "title": title,
                "engine": self._active_engine,
                "matched_profile": matched_profile,
                "captcha": captcha_info,
                "fields": mapped,
                "available_keys": FIELD_KEY_LABELS,
                "payload_values": payload_values,
            },
            ensure_ascii=False,
        )

    @Slot(str, bool, result=str)
    def execute_automation_fill(self, items_json: str, ignore_captcha: bool = False) -> str:
        drv = self._get_active_driver()
        if not drv or not drv.is_alive():
            return json.dumps({"ok": False, "error": "Navegador não está ativo."}, ensure_ascii=False)

        try:
            items = json.loads(items_json)
        except Exception as e:
            return json.dumps({"ok": False, "error": f"Lista de campos inválida: {e}"}, ensure_ascii=False)

        active_items = [it for it in items if it.get("enabled", True) and str(it.get("value", "")).strip() != ""]
        if not active_items:
            return json.dumps({"ok": False, "error": "Nenhum campo habilitado com valor para preencher."}, ensure_ascii=False)

        # Verificação passiva de CAPTCHA / barreira de segurança (sem contorno)
        if not ignore_captcha:
            captcha_info = drv.detect_captcha_or_gate()
            if captcha_info.get("detected"):
                reason = captcha_info.get("reason") or "Verificação manual necessária"
                self._is_automation_paused = True
                self._paused_fill_items = active_items
                self._emit_auto_log("warn", f"Pausado para intervenção manual: {reason}")
                self._emit_auto_status("paused", paused_reason=reason)
                if self._parent_window and hasattr(self._parent_window, "notify_user_attention"):
                    self._parent_window.notify_user_attention(
                        "DocFiller — Ação Manual Necessária",
                        f"{reason}. Resolva no navegador e clique em Retomar Preenchimento.",
                    )
                return json.dumps({"ok": True, "paused": True, "reason": reason}, ensure_ascii=False)

        self._is_automation_paused = False
        self._paused_fill_items = []
        res = drv.fill_mapped_fields(active_items)
        filled_n = len(res.get("filled", []))
        failed_n = len(res.get("failed", []))
        self._emit_auto_log("success", f"Preenchimento concluído: {filled_n} campos preenchidos, {failed_n} com falha")
        self._emit_auto_status("done")
        if filled_n > 0:
            self.toast_requested.emit("success", f"{filled_n} campos preenchidos na página")
        elif failed_n > 0:
            self.toast_requested.emit("error", f"Não foi possível preencher {failed_n} campos")
        return json.dumps({"ok": True, "paused": False, "result": res}, ensure_ascii=False)

    @Slot(result=str)
    def resume_automation_fill(self) -> str:
        if not self._paused_fill_items:
            self._is_automation_paused = False
            self._emit_auto_status("ready")
            return json.dumps({"ok": False, "error": "Nenhum preenchimento pendente para retomar."}, ensure_ascii=False)
        items = list(self._paused_fill_items)
        return self.execute_automation_fill(json.dumps(items, ensure_ascii=False), ignore_captcha=True)

    @Slot()
    def cancel_automation_pause(self) -> None:
        self._is_automation_paused = False
        self._paused_fill_items = []
        self._emit_auto_log("info", "Pausa cancelada pelo usuário")
        self._emit_auto_status("ready")

    # ──────────────────────────────────────────────────────────────────
    # Explorador de Arquivos Integrado + Prévia Rápida (aba Upload)
    # ──────────────────────────────────────────────────────────────────

    _SUPPORTED_UPLOAD_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}

    @staticmethod
    def _format_file_size(num_bytes: int) -> str:
        if num_bytes < 1024:
            return f"{num_bytes} B"
        if num_bytes < 1024 * 1024:
            return f"{num_bytes / 1024:.0f} KB"
        return f"{num_bytes / (1024 * 1024):.1f} MB".replace(".", ",")

    @Slot(result=str)
    def get_explorer_shortcuts(self) -> str:
        home = Path.home()
        candidates = [
            ("Downloads", home / "Downloads"),
            ("Documentos", home / "Documents"),
            ("Área de Trabalho", home / "Desktop"),
            ("Imagens", home / "Pictures"),
        ]
        shortcuts = [
            {"label": lbl, "path": str(p), "kind": "system"}
            for lbl, p in candidates
            if p.exists() and p.is_dir()
        ]

        # Unidades locais no Windows (C:\, D:\, F:\...)
        drives = []
        if os.name == "nt":
            import string
            for letter in string.ascii_uppercase:
                drv = Path(f"{letter}:\\")
                if drv.exists():
                    drives.append({"label": f"Disco {letter}:", "path": str(drv), "kind": "drive"})

        pinned = []
        for raw_p in AppState.PINNED_FOLDERS:
            pp = Path(raw_p)
            if pp.exists() and pp.is_dir():
                pinned.append({"label": pp.name or str(pp), "path": str(pp), "kind": "pinned"})

        initial_dir = AppState.LAST_EXPLORER_DIR
        if not initial_dir or not Path(initial_dir).is_dir():
            dl = home / "Downloads"
            initial_dir = str(dl if dl.is_dir() else home)

        return json.dumps(
            {
                "shortcuts": shortcuts,
                "drives": drives,
                "pinned": pinned,
                "initial_dir": initial_dir,
            },
            ensure_ascii=False,
        )

    @Slot(str, str, str, result=str)
    def list_directory(self, dir_path: str, query: str = "", sort_by: str = "recent") -> str:
        try:
            target = Path(dir_path).expanduser()
            if not target.exists() or not target.is_dir():
                fallback = Path.home() / "Downloads"
                target = fallback if fallback.is_dir() else Path.home()
            target = target.resolve()
        except Exception as e:
            return json.dumps({"ok": False, "error": f"Pasta inválida: {e}"}, ensure_ascii=False)

        AppState.set_last_explorer_dir(str(target))
        q = (query or "").strip().lower()

        folders = []
        files = []
        try:
            with os.scandir(target) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith(".") or name.startswith("$"):
                        continue
                    if q and q not in name.lower():
                        continue
                    try:
                        st = entry.stat()
                    except OSError:
                        continue

                    mtime = st.st_mtime
                    mtime_str = time.strftime("%d/%m/%Y %H:%M", time.localtime(mtime))

                    if entry.is_dir(follow_symlinks=False):
                        folders.append({
                            "name": name,
                            "path": entry.path,
                            "mtime": mtime,
                            "modified": mtime_str,
                        })
                    elif entry.is_file(follow_symlinks=False):
                        ext = Path(name).suffix.lower()
                        if ext not in self._SUPPORTED_UPLOAD_EXTS:
                            continue
                        files.append({
                            "name": name,
                            "path": entry.path,
                            "ext": ext.lstrip(".").upper(),
                            "is_pdf": ext == ".pdf",
                            "size": st.st_size,
                            "size_label": self._format_file_size(st.st_size),
                            "mtime": mtime,
                            "modified": mtime_str,
                        })
        except PermissionError:
            return json.dumps({"ok": False, "error": "Sem permissão para ler esta pasta."}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

        if sort_by == "name":
            folders.sort(key=lambda x: x["name"].lower())
            files.sort(key=lambda x: x["name"].lower())
        else:
            folders.sort(key=lambda x: x["mtime"], reverse=True)
            files.sort(key=lambda x: x["mtime"], reverse=True)

        # Breadcrumbs clicáveis
        breadcrumbs = []
        parts = target.parts
        acc = Path(parts[0]) if parts else target
        for idx, part in enumerate(parts):
            if idx == 0:
                acc = Path(part)
                lbl = part.rstrip("\\/") or part
            else:
                acc = acc / part
                lbl = part
            breadcrumbs.append({"label": lbl, "path": str(acc)})

        parent_path = str(target.parent) if target.parent != target else ""
        pinned_set = {str(Path(p).resolve()) for p in AppState.PINNED_FOLDERS if Path(p).exists()}

        return json.dumps(
            {
                "ok": True,
                "current_path": str(target),
                "parent_path": parent_path,
                "breadcrumbs": breadcrumbs,
                "is_pinned": str(target) in pinned_set,
                "folders": folders[:200],
                "files": files[:300],
            },
            ensure_ascii=False,
        )

    @Slot(str, result=bool)
    def toggle_pin_folder(self, dir_path: str) -> bool:
        if not dir_path or not Path(dir_path).is_dir():
            return False
        pinned = AppState.toggle_pinned_folder(dir_path)
        self.toast_requested.emit(
            "info",
            "Pasta fixada nos favoritos" if pinned else "Pasta removida dos favoritos",
        )
        return pinned

    @Slot(str)
    def open_in_windows_explorer(self, dir_path: str) -> None:
        try:
            p = Path(dir_path)
            if p.exists():
                os.startfile(str(p))
        except Exception as e:
            self.toast_requested.emit("error", f"Não foi possível abrir no Windows: {e}")

    @Slot(str, result=str)
    def get_quick_preview(self, file_path: str) -> str:
        """Gera miniatura rápida (1ª página em base64) e metadados para o painel de Prévia Rápida."""
        p = Path(file_path or "")
        if not p.is_file():
            return json.dumps({"ok": False, "error": "Arquivo não encontrado."}, ensure_ascii=False)

        try:
            st = p.stat()
            size_label = self._format_file_size(st.st_size)
            modified = time.strftime("%d/%m/%Y %H:%M", time.localtime(st.st_mtime))
            ext = p.suffix.lower()

            if ext == ".pdf":
                with pymupdf.open(str(p)) as doc:
                    pages = len(doc)
                    if pages == 0:
                        return json.dumps({"ok": False, "error": "PDF sem páginas."}, ensure_ascii=False)
                    page = doc[0]
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(1.35, 1.35), alpha=False)
                    png_bytes = pix.tobytes("png")
            else:
                with pymupdf.open(str(p)) as doc:
                    pages = len(doc)
                    page = doc[0]
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(1.1, 1.1), alpha=False)
                    png_bytes = pix.tobytes("png")

            b64 = base64.b64encode(png_bytes).decode("ascii")
            return json.dumps(
                {
                    "ok": True,
                    "path": str(p),
                    "filename": p.name,
                    "ext": ext.lstrip(".").upper(),
                    "pages": pages,
                    "size_label": size_label,
                    "modified": modified,
                    "data_url": f"data:image/png;base64,{b64}",
                },
                ensure_ascii=False,
            )
        except Exception as e:
            return json.dumps({"ok": False, "error": f"Falha ao gerar prévia rápida: {e}"}, ensure_ascii=False)

    @Slot(str, int, str, result=bool)
    def enqueue_explorer_files(self, paths_json: str, session_id: int, reading_mode: str = "auto") -> bool:
        try:
            paths = json.loads(paths_json)
            if not isinstance(paths, list):
                return False
            valid = [str(p) for p in paths if Path(str(p)).is_file()]
            if not valid:
                return False
            sid = session_id if session_id > 0 else None
            self.enqueue_local_paths(valid, session_id=sid, reading_mode=reading_mode)
            return True
        except Exception:
            return False
