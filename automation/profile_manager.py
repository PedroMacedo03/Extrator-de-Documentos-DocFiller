"""
DocFiller v2.0 — Gerenciador de Perfis de Sites (Motor Duplo + Gratuito/Pago)
=============================================================================
Armazena e gerencia perfis YAML em `config/sites/` indicando:
  - engine: "embedded" (Navegador Embutido) ou "chrome" (Chrome Dedicado com login/certificado)
  - billing: "gratuito" ou "pago"
  - scope: "imovel" ou "pessoa" (ou "geral")
  - url: endereço inicial do portal
  - mappings: lista de {selector, label, field_key, type} salvos pelo Inspetor Inteligente
  - requires_auth: indica se o portal exige login ou certificado digital
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from core.paths import DATA_DIR


# Perfis legados removidos quando substituídos pela lista oficial do usuário
_LEGACY_REPLACED_IDS = {"e_notariado", "registradores_onr", "prefeitura_consulta_modelo"}

DEFAULT_PROFILES: List[Dict[str, Any]] = [
    # ── CERTIDÕES PAGAS — DE IMÓVEIS ─────────────────────────────────
    {
        "id": "onr_registradores",
        "name": "ONR Registradores (RI Digital)",
        "url": "https://ridigital.org.br/Acesso.aspx",
        "engine": "chrome",
        "billing": "pago",
        "scope": "imovel",
        "category": "cartorio",
        "requires_auth": True,
        "notes": "Precisa de login com autenticação no celular.",
        "mappings": [],
    },
    # ── CERTIDÕES PAGAS — DE PESSOAS FÍSICAS ─────────────────────────
    {
        "id": "primeiro_oficio",
        "name": "1º Ofício (Registro Civil)",
        "url": "https://www.registrocivil.net/88708",
        "engine": "chrome",
        "billing": "pago",
        "scope": "pessoa",
        "category": "cartorio",
        "requires_auth": True,
        "notes": "Precisa de login.",
        "mappings": [],
    },
    {
        "id": "segundo_oficio",
        "name": "2º Ofício (Interdições e Tutelas)",
        "url": "https://2oficiointerdicoesetutelas.com.br/",
        "engine": "embedded",
        "billing": "pago",
        "scope": "pessoa",
        "category": "cartorio",
        "requires_auth": False,
        "notes": "Sem login; precisa de identificação do requerente (suas informações).",
        "mappings": [],
    },
    {
        "id": "censec",
        "name": "CENSEC",
        "url": "https://www.censec.org.br/",
        "engine": "chrome",
        "billing": "pago",
        "scope": "pessoa",
        "category": "cartorio",
        "requires_auth": True,
        "notes": "Precisa de login.",
        "mappings": [],
    },
    {
        "id": "e_cartorio_rj",
        "name": "e-Cartório RJ",
        "url": "https://admin.e-cartoriorj.com.br/",
        "engine": "chrome",
        "billing": "pago",
        "scope": "pessoa",
        "category": "cartorio",
        "requires_auth": True,
        "notes": "Precisa de login.",
        "mappings": [],
    },
    # ── CERTIDÕES GRATUITAS — DE IMÓVEIS ─────────────────────────────
    {
        "id": "portal_extrajudicial_tjrj",
        "name": "Portal Extrajudicial (TJRJ)",
        "url": "https://www3.tjrj.jus.br/CJE/certidao/judicial/selecionarComarcas",
        "engine": "embedded",
        "billing": "gratuito",
        "scope": "imovel",
        "category": "tribunal",
        "requires_auth": False,
        "notes": "Sem login; precisa de identificação do requerente. Permite múltiplas certidões.",
        "mappings": [],
    },
    {
        "id": "quitacao_fiscal_rj",
        "name": "Quitação Fiscal RJ (IPTU)",
        "url": "https://www2.rio.rj.gov.br/smf/iptucertfiscal/",
        "engine": "embedded",
        "billing": "gratuito",
        "scope": "imovel",
        "category": "prefeitura",
        "requires_auth": False,
        "notes": "Certidão gratuita de quitação fiscal do imóvel (Prefeitura do Rio).",
        "mappings": [],
    },
    {
        "id": "funesbom_rj",
        "name": "FUNESBOM RJ",
        "url": "https://www.funesbom.rj.gov.br/emissao-de-2-via-da-taxa/",
        "engine": "embedded",
        "billing": "gratuito",
        "scope": "imovel",
        "category": "governo",
        "requires_auth": False,
        "notes": "Emissão gratuita de 2ª via e consulta da taxa FUNESBOM.",
        "mappings": [],
    },
    # ── CERTIDÕES GRATUITAS — DE PESSOAS FÍSICAS ─────────────────────
    {
        "id": "pge_rj",
        "name": "PGE RJ (Solicitação CND)",
        "url": "https://portal-contribuinte.rj.gov.br/solicitacao-cnd",
        "engine": "embedded",
        "billing": "gratuito",
        "scope": "pessoa",
        "category": "governo",
        "requires_auth": False,
        "notes": "Fluxo automático: Pessoa Física → CPF → Por e-mail (usa seu e-mail de requerente).",
        "mappings": [],
        "preset_steps": [
            {"action": "select_dropdown", "label_contains": "tipo de contribuinte", "option_text": "Pessoa Física", "delay_ms": 260},
            {"action": "pick_option", "option_text": "Pessoa Física", "delay_ms": 320},
            {"action": "fill_by_label", "label_contains": "cpf", "field_key": "pessoa_cpf", "delay_ms": 220},
            {"action": "select_dropdown", "label_contains": "tipo de emissao", "option_text": "Por e-mail", "delay_ms": 260},
            {"action": "pick_option", "option_text": "Por e-mail", "delay_ms": 320},
            {"action": "fill_by_label", "label_contains": "e-mail", "field_key": "requerente_email", "fallback_key": "pessoa_email", "delay_ms": 150},
        ],
    },
    {
        "id": "tributos_federais",
        "name": "Tributos Federais (Receita Federal)",
        "url": "https://servicos.receitafederal.gov.br/servico/certidoes/#/home/cpf",
        "engine": "embedded",
        "billing": "gratuito",
        "scope": "pessoa",
        "category": "governo",
        "requires_auth": False,
        "notes": "Certidão gratuita de tributos federais (CPF).",
        "mappings": [],
    },
    {
        "id": "trabalhista_cndt",
        "name": "Trabalhista (CNDT — TST)",
        "url": "https://cndt-certidao.tst.jus.br/inicio.faces",
        "engine": "embedded",
        "billing": "gratuito",
        "scope": "pessoa",
        "category": "tribunal",
        "requires_auth": False,
        "notes": "Certidão Negativa de Débitos Trabalhistas (TST).",
        "mappings": [],
    },
    {
        "id": "justica_federal_trf2",
        "name": "Justiça Federal (TRF2)",
        "url": "https://certidoes.trf2.jus.br/certidoes/#/principal/solicitar",
        "engine": "embedded",
        "billing": "gratuito",
        "scope": "pessoa",
        "category": "tribunal",
        "requires_auth": False,
        "notes": "Seleciona automaticamente Certidão Judicial Cível + CPF e Data de Nascimento.",
        "mappings": [],
        "preset_steps": [
            {"action": "select_dropdown", "label_contains": "tipo de certidao", "option_text": "Certidão Judicial Cível", "delay_ms": 260},
            {"action": "pick_option", "option_text": "Certidão Judicial Cível", "delay_ms": 240},
        ],
    },
]


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "").strip().lower()).strip("_")
    return s or "perfil_site"


class SiteProfileManager:
    def __init__(self, sites_dir: Optional[Path] = None):
        if sites_dir is None:
            if getattr(sys, "frozen", False):
                sites_dir = DATA_DIR / "sites"
            else:
                sites_dir = Path(__file__).resolve().parent.parent / "config" / "sites"
        self.sites_dir = Path(sites_dir)
        self.sites_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_default_profiles()

    def _ensure_default_profiles(self) -> None:
        """Garante que os 12 portais oficiais existam e atualiza metadados sem apagar mappings salvos."""
        # Remove templates antigos vazios que foram substituídos pela lista oficial
        for old_id in _LEGACY_REPLACED_IDS:
            old_path = self.sites_dir / f"{old_id}.yaml"
            if old_path.exists():
                try:
                    with open(old_path, "r", encoding="utf-8") as f:
                        d = yaml.safe_load(f) or {}
                    if not d.get("mappings"):
                        old_path.unlink()
                except Exception:
                    pass

        for prof in DEFAULT_PROFILES:
            path = self.sites_dir / f"{prof['id']}.yaml"
            if not path.exists():
                self.save_profile(prof)
            else:
                # Migra campos novos (billing/scope) preservando mappings do usuário
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        existing = yaml.safe_load(f) or {}
                    changed = False
                    for key in ("billing", "scope", "url", "notes", "requires_auth", "preset_steps"):
                        if key in prof and (key not in existing or (key in ("billing", "scope", "preset_steps") and not existing.get(key))):
                            existing[key] = prof[key]
                            changed = True
                    if changed:
                        self.save_profile(existing)
                except Exception:
                    pass

    def list_profiles(self) -> List[Dict[str, Any]]:
        profiles: List[Dict[str, Any]] = []
        for path in sorted(self.sites_dir.glob("*.yaml")):
            if path.stem == "exemplo_governo":
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                if not isinstance(data, dict):
                    continue
                profile = self._normalize_profile(data, fallback_id=path.stem)
                profiles.append(profile)
            except Exception:
                continue
        profiles.sort(key=lambda p: (
            0 if p["billing"] == "gratuito" else 1,
            0 if p["scope"] == "imovel" else 1,
            p["name"].lower(),
        ))
        return profiles

    def get_profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        path = self.sites_dir / f"{_slugify(profile_id)}.yaml"
        if not path.exists():
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            return self._normalize_profile(data, fallback_id=path.stem)
        except Exception:
            return None

    def find_profile_by_url(self, url: str) -> Optional[Dict[str, Any]]:
        """Encontra um perfil cujo domínio/URL base corresponda à página aberta."""
        target = (url or "").strip().lower()
        if not target or target == "about:blank":
            return None
        for prof in self.list_profiles():
            purl = (prof.get("url") or "").strip().lower().rstrip("/")
            if purl and purl != "about:blank":
                host = purl.split("//")[-1].split("/")[0]
                if target.startswith(purl) or (host and host in target):
                    return prof
        return None

    def save_profile(self, profile: Dict[str, Any]) -> Dict[str, Any]:
        pid = _slugify(profile.get("id") or profile.get("name") or "perfil_site")
        norm = self._normalize_profile(profile, fallback_id=pid)
        norm["id"] = pid
        path = self.sites_dir / f"{pid}.yaml"
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(norm, f, allow_unicode=True, sort_keys=False)
        return norm

    def delete_profile(self, profile_id: str) -> bool:
        path = self.sites_dir / f"{_slugify(profile_id)}.yaml"
        if path.exists():
            path.unlink()
            return True
        return False

    @staticmethod
    def _normalize_profile(data: Dict[str, Any], fallback_id: str) -> Dict[str, Any]:
        name = str(data.get("name") or data.get("site_name") or fallback_id).strip()
        url = str(data.get("url") or data.get("url_inicial") or "").strip()
        engine = str(data.get("engine") or "embedded").strip().lower()
        if engine not in ("embedded", "chrome"):
            engine = "embedded"

        billing = str(data.get("billing") or ("pago" if engine == "chrome" else "gratuito")).strip().lower()
        if billing not in ("gratuito", "pago"):
            billing = "gratuito"

        scope = str(data.get("scope") or "pessoa").strip().lower()
        if scope not in ("imovel", "pessoa", "geral"):
            scope = "pessoa"

        mappings = data.get("mappings")
        if not isinstance(mappings, list):
            mappings = []
            for st in (data.get("steps") or []):
                if isinstance(st, dict) and st.get("action") == "fill" and st.get("selector") and st.get("field"):
                    mappings.append({
                        "selector": str(st["selector"]),
                        "label": str(st.get("label") or st["field"]),
                        "field_key": str(st["field"]),
                        "type": str(st.get("type") or "text"),
                    })

        preset_steps = data.get("preset_steps")
        if not isinstance(preset_steps, list):
            preset_steps = []

        return {
            "id": str(data.get("id") or fallback_id),
            "name": name,
            "url": url,
            "engine": engine,
            "billing": billing,
            "scope": scope,
            "category": str(data.get("category") or "outro"),
            "requires_auth": bool(data.get("requires_auth", engine == "chrome")),
            "notes": str(data.get("notes") or ""),
            "mappings": mappings,
            "preset_steps": preset_steps,
        }
