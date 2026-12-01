"""
DocFiller v2.0 — Construtor de Payload da Sessão para Automação Web
====================================================================
Converte os dados consolidados de Pessoa (incluindo Mãe e Pai separados e
overrides manuais) e Imóvel da Sessão Ativa em um dicionário plano padronizado
com variantes de formatação (ex.: CPF com máscara e apenas dígitos, data BR e ISO).
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from core.database_gemini import DatabaseManager
from core.entity_resolver_gemini import EntityResolver


# Catálogo amigável de rótulos para exibição na interface de mapeamento
FIELD_KEY_LABELS: Dict[str, str] = {
    "pessoa_nome_completo": "Pessoa — Nome Completo",
    "pessoa_cpf": "Pessoa — CPF (com pontuação)",
    "pessoa_cpf_digitos": "Pessoa — CPF (apenas dígitos)",
    "pessoa_rg": "Pessoa — RG / Identidade",
    "pessoa_orgao_emissor": "Pessoa — Órgão Emissor do RG",
    "pessoa_data_nascimento": "Pessoa — Data de Nascimento (DD/MM/AAAA)",
    "pessoa_data_nascimento_iso": "Pessoa — Data de Nascimento (AAAA-MM-DD)",
    "pessoa_naturalidade": "Pessoa — Naturalidade",
    "pessoa_nacionalidade": "Pessoa — Nacionalidade",
    "pessoa_estado_civil": "Pessoa — Estado Civil",
    "pessoa_profissao": "Pessoa — Profissão",
    "pessoa_nome_mae": "Pessoa — Nome da Mãe",
    "pessoa_nome_pai": "Pessoa — Nome do Pai",
    "pessoa_nome_pais": "Pessoa — Filiação (Mãe e Pai)",
    "pessoa_email": "Pessoa — E-mail",
    "pessoa_telefone": "Pessoa — Telefone / Celular",
    "pessoa_telefone_digitos": "Pessoa — Telefone (apenas dígitos)",
    "pessoa_cep": "Pessoa — CEP (com hífen)",
    "pessoa_cep_digitos": "Pessoa — CEP (apenas dígitos)",
    "pessoa_endereco": "Pessoa — Endereço Completo",
    "pessoa_logradouro": "Pessoa — Logradouro / Rua",
    "pessoa_numero": "Pessoa — Número do Endereço",
    "pessoa_bairro": "Pessoa — Bairro",
    "pessoa_cidade": "Pessoa — Cidade / Município",
    "pessoa_uf": "Pessoa — Estado / UF",
    "imovel_matricula": "Imóvel — Matrícula",
    "imovel_cartorio": "Imóvel — Cartório / Ofício",
    "imovel_endereco": "Imóvel — Endereço do Imóvel",
    "imovel_area_total": "Imóvel — Área Total",
    "imovel_area_construida": "Imóvel — Área Construída",
    "imovel_inscricao_municipal": "Imóvel — Inscrição Municipal / IPTU",
    "imovel_valor": "Imóvel — Valor do Imóvel",
    "imovel_cidade": "Imóvel — Cidade do Imóvel",
    "imovel_uf": "Imóvel — Estado / UF do Imóvel",
    "requerente_nome": "Requerente (Você) — Nome Completo",
    "requerente_cpf": "Requerente (Você) — CPF (com pontuação)",
    "requerente_cpf_digitos": "Requerente (Você) — CPF (apenas dígitos)",
    "requerente_email": "Requerente (Você) — E-mail para Certidões",
    "requerente_telefone": "Requerente (Você) — Telefone",
}


def only_digits(value: str) -> str:
    return re.sub(r"\D+", "", value or "")


def format_cpf(value: str) -> str:
    d = only_digits(value)
    if len(d) == 11:
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    return (value or "").strip()


def format_cep(value: str) -> str:
    d = only_digits(value)
    if len(d) == 8:
        return f"{d[:5]}-{d[5:]}"
    return (value or "").strip()


def br_date_to_iso(value: str) -> str:
    """Converte DD/MM/AAAA -> AAAA-MM-DD para <input type='date'>."""
    val = (value or "").strip()
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", val)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", val)
    if m_iso:
        return val
    return ""


def iso_date_to_br(value: str) -> str:
    """Converte AAAA-MM-DD -> DD/MM/AAAA."""
    val = (value or "").strip()
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", val)
    if m_iso:
        return f"{m_iso.group(3)}/{m_iso.group(2)}/{m_iso.group(1)}"
    return val


def split_parents(raw_parents: str) -> Tuple[str, str]:
    """
    Separa `nome_pais` consolidado em `(mae, pai)`.
    Convenção brasileira de filiação: Pai em 1º lugar, Mãe em 2º lugar.
    Quando houver apenas 1 nome, assume-se Mãe.
    """
    txt = (raw_parents or "").strip()
    if not txt:
        return ("", "")

    mae_m = re.search(r"(?:M[ÃA]E)\s*[:\-]\s*([^;\n|/]+)", txt, flags=re.IGNORECASE)
    pai_m = re.search(r"(?:PAI)\s*[:\-]\s*([^;\n|/]+)", txt, flags=re.IGNORECASE)
    if mae_m or pai_m:
        mae = mae_m.group(1).strip().upper() if mae_m else ""
        pai = pai_m.group(1).strip().upper() if pai_m else ""
        return (mae, pai)

    parts = [p.strip() for p in re.split(r"\s*(?:\n|;|/|\||(?:\s+E\s+))\s*", txt) if p.strip()]
    if len(parts) >= 2:
        return (parts[1].upper(), parts[0].upper())
    return (parts[0].upper(), "")


def parse_address_parts(address: str) -> Dict[str, str]:
    """Extrai heurísticas leves de logradouro, número, bairro, cidade, UF e CEP de um endereço completo."""
    out: Dict[str, str] = {}
    addr = (address or "").strip()
    if not addr:
        return out

    # CEP
    cep_m = re.search(r"\b(\d{5})[-.\s]?(\d{3})\b", addr)
    if cep_m:
        out["cep"] = f"{cep_m.group(1)}-{cep_m.group(2)}"

    # UF no final (ex.: "- SP", "/MG", ", RJ")
    uf_m = re.search(r"[\-/,]\s*([A-Z]{2})\b", addr.upper())
    if uf_m:
        out["uf"] = uf_m.group(1)

    # Número (ex.: "Rua X, 123" ou "Av. Y nº 450")
    num_m = re.search(r"(?:,\s*|n[º°o.]*\s*)(\d+[A-Za-z]?)\b", addr, flags=re.IGNORECASE)
    if num_m:
        out["numero"] = num_m.group(1)

    # Logradouro (antes da primeira vírgula)
    first_chunk = addr.split(",")[0].strip()
    if first_chunk and not first_chunk.isdigit():
        out["logradouro"] = first_chunk

    return out


def apply_transform(value: str, fmt: Optional[str]) -> str:
    """Aplica formatação opcional definida no perfil de site."""
    val = str(value or "")
    if not fmt:
        return val
    f = fmt.strip().lower()
    if f in ("digits", "apenas_digitos", "only_digits"):
        return only_digits(val)
    if f in ("upper", "maiusculas"):
        return val.upper()
    if f in ("lower", "minusculas"):
        return val.lower()
    if f in ("date_iso", "yyyy-mm-dd"):
        return br_date_to_iso(val) or val
    if f in ("date_br", "dd/mm/yyyy"):
        return iso_date_to_br(val)
    if f == "cpf":
        return format_cpf(val)
    if f == "cep":
        return format_cep(val)
    return val


def build_session_payload(
    db: DatabaseManager,
    resolver: EntityResolver,
    session_id: int,
    person_id: Optional[int] = None,
    property_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Constrói o payload completo de preenchimento web para a Sessão, Pessoa e Imóvel selecionados.
    Retorna:
      {
        "values": {chave_padrao: valor_str, ...},
        "meta": {"session_name": ..., "person_name": ..., "property_label": ...}
      }
    """
    resolver.ensure_session_resolved(session_id)
    session = db.get_session(session_id) or {}
    values: Dict[str, str] = {}
    meta: Dict[str, Any] = {
        "session_id": session_id,
        "session_name": session.get("name") or f"Sessão {session_id}",
        "person_id": person_id,
        "person_name": "",
        "property_id": property_id,
        "property_label": "",
    }

    # ── Dados da Pessoa ───────────────────────────────────────────────
    if person_id:
        persons = db.get_session_persons(session_id)
        person_row = next((p for p in persons if int(p["id"]) == int(person_id)), None)
        if person_row:
            meta["person_name"] = person_row.get("display_name") or ""
            try:
                overrides = json.loads(person_row.get("overrides_json") or "{}")
            except Exception:
                overrides = {}

            fields = resolver.consolidate_person_data(int(person_id))
            raw_map: Dict[str, str] = {}
            # 1. Complemento com campos extras presentes nas extrações vinculadas à pessoa
            for ext in db.get_entity_extractions("PERSON", int(person_id)):
                try:
                    ed = json.loads(ext.get("extracted_data_json") or "{}")
                except Exception:
                    continue
                dados = ed.get("dados") if isinstance(ed, dict) else {}
                p_obj = dados.get("pessoa") if isinstance(dados, dict) else None
                if isinstance(p_obj, dict):
                    for k, v in p_obj.items():
                        if v and isinstance(v, str) and v.strip() and k not in raw_map:
                            raw_map[k] = v.strip()
            # 2. Campos consolidados pelo EntityResolver (têm prioridade máxima + overrides)
            for f in fields:
                if f.display_value and str(f.display_value).strip():
                    raw_map[f.key] = str(f.display_value).strip()

            # Mapeamento direto dos campos consolidados de Pessoa
            direct_person_keys = {
                "nome_completo": "pessoa_nome_completo",
                "cpf": "pessoa_cpf",
                "rg": "pessoa_rg",
                "orgao_emissor": "pessoa_orgao_emissor",
                "data_nascimento": "pessoa_data_nascimento",
                "naturalidade": "pessoa_naturalidade",
                "nacionalidade": "pessoa_nacionalidade",
                "estado_civil": "pessoa_estado_civil",
                "profissao": "pessoa_profissao",
                "email": "pessoa_email",
                "telefone": "pessoa_telefone",
                "cep": "pessoa_cep",
                "endereco": "pessoa_endereco",
                "endereco_completo": "pessoa_endereco",
                "bairro": "pessoa_bairro",
                "cidade": "pessoa_cidade",
                "uf": "pessoa_uf",
            }
            for src_key, dst_key in direct_person_keys.items():
                if raw_map.get(src_key):
                    values[dst_key] = raw_map[src_key]

            # Fallback nome completo via display_name
            if not values.get("pessoa_nome_completo") and meta["person_name"]:
                values["pessoa_nome_completo"] = meta["person_name"]

            # Filiação (Mãe e Pai separados, respeitando overrides individuais)
            raw_pais = raw_map.get("nome_pais", "")
            mae_val, pai_val = split_parents(raw_pais)
            if overrides.get("nome_mae") and str(overrides["nome_mae"]).strip():
                mae_val = str(overrides["nome_mae"]).strip().upper()
            if overrides.get("nome_pai") and str(overrides["nome_pai"]).strip():
                pai_val = str(overrides["nome_pai"]).strip().upper()

            if mae_val:
                values["pessoa_nome_mae"] = mae_val
            if pai_val:
                values["pessoa_nome_pai"] = pai_val
            if mae_val and pai_val:
                values["pessoa_nome_pais"] = f"{pai_val} e {mae_val}"
            elif raw_pais:
                values["pessoa_nome_pais"] = raw_pais

            # Variantes derivadas de CPF, Data, Telefone, CEP e Endereço
            if values.get("pessoa_cpf"):
                values["pessoa_cpf"] = format_cpf(values["pessoa_cpf"])
                values["pessoa_cpf_digitos"] = only_digits(values["pessoa_cpf"])

            if values.get("pessoa_data_nascimento"):
                iso = br_date_to_iso(values["pessoa_data_nascimento"])
                if iso:
                    values["pessoa_data_nascimento_iso"] = iso
                values["pessoa_data_nascimento"] = iso_date_to_br(values["pessoa_data_nascimento"])

            if values.get("pessoa_telefone"):
                values["pessoa_telefone_digitos"] = only_digits(values["pessoa_telefone"])

            if values.get("pessoa_endereco"):
                parts = parse_address_parts(values["pessoa_endereco"])
                if parts.get("logradouro") and not values.get("pessoa_logradouro"):
                    values["pessoa_logradouro"] = parts["logradouro"]
                if parts.get("numero") and not values.get("pessoa_numero"):
                    values["pessoa_numero"] = parts["numero"]
                if parts.get("cep") and not values.get("pessoa_cep"):
                    values["pessoa_cep"] = parts["cep"]
                if parts.get("uf") and not values.get("pessoa_uf"):
                    values["pessoa_uf"] = parts["uf"]

            if values.get("pessoa_cep"):
                values["pessoa_cep"] = format_cep(values["pessoa_cep"])
                values["pessoa_cep_digitos"] = only_digits(values["pessoa_cep"])

    # ── Dados do Imóvel ───────────────────────────────────────────────
    if property_id:
        props = db.get_session_properties(session_id)
        prop_row = next((pr for pr in props if int(pr["id"]) == int(property_id)), None)
        if prop_row:
            meta["property_label"] = prop_row.get("label") or ""
            pfields = resolver.consolidate_property_data(int(property_id))
            pmap: Dict[str, str] = {}
            for ext in db.get_entity_extractions("PROPERTY", int(property_id)):
                try:
                    ed = json.loads(ext.get("extracted_data_json") or "{}")
                except Exception:
                    continue
                dados = ed.get("dados") if isinstance(ed, dict) else {}
                im_obj = dados.get("imovel") if isinstance(dados, dict) else None
                if isinstance(im_obj, dict):
                    for k, v in im_obj.items():
                        if v and isinstance(v, str) and v.strip() and k not in pmap:
                            pmap[k] = v.strip()
            for f in pfields:
                if f.display_value and str(f.display_value).strip():
                    pmap[f.key] = str(f.display_value).strip()

            direct_prop_keys = {
                "matricula": "imovel_matricula",
                "matricula_imovel": "imovel_matricula",
                "numero_matricula": "imovel_matricula",
                "cartorio": "imovel_cartorio",
                "oficio": "imovel_cartorio",
                "endereco": "imovel_endereco",
                "endereco_completo": "imovel_endereco",
                "endereco_imovel": "imovel_endereco",
                "area_total": "imovel_area_total",
                "area_construida": "imovel_area_construida",
                "inscricao_municipal": "imovel_inscricao_municipal",
                "iptu": "imovel_inscricao_municipal",
                "valor": "imovel_valor",
                "valor_transacao": "imovel_valor",
                "cidade": "imovel_cidade",
                "uf": "imovel_uf",
            }
            for src_key, dst_key in direct_prop_keys.items():
                if pmap.get(src_key) and not values.get(dst_key):
                    values[dst_key] = pmap[src_key]

    # ── Dados do Requerente (configurados em Configurações -> Dados do Requerente) ──
    try:
        from ui.state_gemini import AppState
        if AppState.REQUESTER_NAME:
            values["requerente_nome"] = AppState.REQUESTER_NAME
        if AppState.REQUESTER_CPF:
            values["requerente_cpf"] = format_cpf(AppState.REQUESTER_CPF)
            values["requerente_cpf_digitos"] = only_digits(AppState.REQUESTER_CPF)
        if AppState.REQUESTER_EMAIL:
            values["requerente_email"] = AppState.REQUESTER_EMAIL
            # Se a pessoa da sessão não tiver e-mail, usa o e-mail do requerente como fallback útil (ex.: PGE RJ)
            if not values.get("pessoa_email"):
                values["pessoa_email"] = AppState.REQUESTER_EMAIL
        if AppState.REQUESTER_PHONE:
            values["requerente_telefone"] = AppState.REQUESTER_PHONE
    except Exception:
        pass

    return {
        "values": values,
        "meta": meta,
        "labels": FIELD_KEY_LABELS,
    }
