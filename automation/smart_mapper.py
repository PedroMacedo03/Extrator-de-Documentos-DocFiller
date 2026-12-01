"""
DocFiller v2.0 — Inspetor Inteligente de Formulários Web (Híbrido)
==================================================================
Cruza os campos HTML extraídos pelo DOM Scanner com o payload consolidado da
Sessão Ativa em duas camadas:
  1. Heurística determinística instantânea (< 5 ms) para formulários brasileiros.
  2. Fallback opcional com Ollama local (enviando apenas rótulos HTML e nomes
     técnicos das chaves — nunca dados pessoais dos clientes).
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import requests

from automation.payload_builder import FIELD_KEY_LABELS


def _norm(text: str) -> str:
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", str(text))
    ascii_str = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", ascii_str.lower()).strip()


# Regras ordenadas da mais específica para a mais genérica:
# (lista_de_palavras_ou_regex, chave_payload)
_HEURISTIC_RULES: List[Tuple[List[str], str]] = [
    # Filiação (sempre ANTES de "nome" genérico)
    ([r"\bmae\b", r"\bgenitora\b", r"nome.*mae", r"filiacao.*mae"], "pessoa_nome_mae"),
    ([r"\bpai\b", r"\bgenitor\b", r"nome.*pai", r"filiacao.*pai"], "pessoa_nome_pai"),
    ([r"\bfiliacao\b", r"nome.*pais"], "pessoa_nome_pais"),

    # Documentos pessoais
    ([r"\bcpf\b", r"cadastro.*pessoa.*fisica"], "pessoa_cpf"),
    ([r"\borgao.*emissor\b", r"\borgao.*expedidor\b", r"\bexpedidor\b"], "pessoa_orgao_emissor"),
    ([r"\brg\b", r"\bidentidade\b", r"registro.*geral", r"numero.*rg"], "pessoa_rg"),

    # Datas
    ([r"nascimento", r"dt.*nasc", r"data.*nasc", r"birth"], "pessoa_data_nascimento"),

    # Dados civis
    ([r"estado.*civil", r"est.*civil"], "pessoa_estado_civil"),
    ([r"profissao", r"ocupacao"], "pessoa_profissao"),
    ([r"naturalidade", r"cidade.*nasc"], "pessoa_naturalidade"),
    ([r"nacionalidade"], "pessoa_nacionalidade"),

    # Contato
    ([r"\be ?mail\b", r"correio.*eletronico"], "pessoa_email"),
    ([r"\btelefone\b", r"\bcelular\b", r"\bwhatsapp\b", r"\bfone\b", r"\bddd\b"], "pessoa_telefone"),

    # Imóvel (antes de endereço/cidade genéricos quando houver menção a imóvel)
    ([r"\bmatricula\b", r"num.*matric"], "imovel_matricula"),
    ([r"\bcartorio\b", r"\boficio\b", r"\bserventia\b", r"registro.*imoveis"], "imovel_cartorio"),
    ([r"\biptu\b", r"inscricao.*municipal", r"cadastro.*imobiliario", r"\bsql\b"], "imovel_inscricao_municipal"),
    ([r"\bcod(?:igo)?.*logradouro\b", r"\bc\.?\s*l\.?\b", r"\bcod_?logradouro\b"], "imovel_codigo_logradouro"),
    ([r"area.*construida"], "imovel_area_construida"),
    ([r"area.*total", r"area.*terreno", r"metragem"], "imovel_area_total"),
    ([r"valor.*imovel", r"valor.*venal", r"valor.*transacao"], "imovel_valor"),
    ([r"endereco.*imovel", r"logradouro.*imovel"], "imovel_endereco"),

    # Endereço pessoal
    ([r"\bcep\b", r"codigo.*postal"], "pessoa_cep"),
    ([r"\blogradouro\b", r"\brua\b", r"\bavenida\b"], "pessoa_logradouro"),
    ([r"\bendereco\b"], "pessoa_endereco"),
    ([r"\bbairro\b"], "pessoa_bairro"),
    ([r"\bcidade\b", r"\bmunicipio\b"], "pessoa_cidade"),
    ([r"\buf\b", r"^estado$", r"sigla.*estado", r"\bestado\b"], "pessoa_uf"),
    ([r"^numero$", r"numero.*endereco", r"num.*imovel", r"\bnro\b"], "pessoa_numero"),

    # Nome completo (por último para não capturar mãe/pai/cartório)
    ([r"nome.*completo", r"\brequerente\b", r"\binteressado\b", r"\bsolicitante\b", r"\boutorgante\b", r"\bcomprador\b", r"\bvendedor\b", r"\bproprietario\b", r"\bnome\b"], "pessoa_nome_completo"),
]


def _match_field_heuristic(field: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """Retorna (field_key, source) pela heurística determinística."""
    field_type = str(field.get("type") or "text").lower()
    # Nunca mapear checkboxes, radios ou senhas para dados de texto (ex.: "Copiar Nome e CPF/CNPJ...")
    if field_type in ("password", "checkbox", "radio"):
        return (None, "none")

    placeholder_raw = str(field.get("placeholder") or "")
    # Detecta máscara explícita de CPF no placeholder (ex.: "Ex.: ___.___.___-__" ou "000.000.000-00")
    if re.search(r"(?:_{3}|\d{3})[.\-](?:_{3}|\d{3})[.\-](?:_{3}|\d{3})[\-](?:_{2}|\d{2})", placeholder_raw):
        maxlength = field.get("maxlength")
        return ("pessoa_cpf_digitos" if maxlength == 11 else "pessoa_cpf", "heuristica")

    combined = " ".join([
        str(field.get("label") or ""),
        placeholder_raw,
        str(field.get("aria_label") or ""),
        str(field.get("name") or ""),
        str(field.get("id") or ""),
    ])
    haystack = _norm(combined)
    if not haystack:
        return (None, "none")

    # Ignora campos de busca, senha ou captcha
    if any(skip in haystack for skip in ("captcha", "senha", "password", "pesquisar", "buscar")):
        return (None, "none")

    maxlength = field.get("maxlength")

    for patterns, key in _HEURISTIC_RULES:
        for pat in patterns:
            if re.search(pat, haystack):
                # Evita confundir "estado civil" com "uf"
                if key == "pessoa_uf" and "civil" in haystack:
                    continue
                # Ajusta variantes conforme tipo/maxlength do input
                if key == "pessoa_cpf" and maxlength == 11:
                    return ("pessoa_cpf_digitos", "heuristica")
                if key == "pessoa_cep" and maxlength == 8:
                    return ("pessoa_cep_digitos", "heuristica")
                if key == "pessoa_data_nascimento" and field_type == "date":
                    return ("pessoa_data_nascimento_iso", "heuristica")
                return (key, "heuristica")

    return (None, "none")


def _ask_ollama_for_ambiguous(
    unmatched_fields: List[Dict[str, Any]],
    available_keys: List[str],
    ollama_base_url: str,
    ollama_model: str,
) -> Dict[str, str]:
    """
    Usa o Ollama local apenas para campos HTML que não casaram na heurística.
    PRIVACIDADE: envia apenas metadados técnicos (selector, label, name, type)
    e a lista de chaves válidas — NENHUM dado pessoal do cliente.
    """
    if not unmatched_fields or not available_keys:
        return {}

    compact_fields = [
        {
            "selector": f.get("selector", ""),
            "label": f.get("label", ""),
            "name": f.get("name", ""),
            "placeholder": f.get("placeholder", ""),
            "type": f.get("type", "text"),
        }
        for f in unmatched_fields[:20]
    ]

    schema = {
        "type": "object",
        "properties": {
            "mappings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "selector": {"type": "string"},
                        "field_key": {"type": "string"},
                    },
                    "required": ["selector", "field_key"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["mappings"],
        "additionalProperties": False,
    }

    prompt = (
        "Você é um mapeador técnico de formulários web brasileiros.\n"
        "Associe cada campo HTML abaixo a uma chave técnica da lista permitida, "
        "ou retorne string vazia \"\" se não houver correspondência clara.\n"
        f"CHAVES PERMITIDAS: {json.dumps(available_keys, ensure_ascii=False)}\n"
        f"CAMPOS HTML: {json.dumps(compact_fields, ensure_ascii=False)}\n"
        "Retorne apenas o JSON conforme o schema."
    )

    body: Dict[str, Any] = {
        "model": ollama_model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "format": schema,
        "options": {"temperature": 0.0, "num_predict": 512},
    }
    if "qwen3" in (ollama_model or "").lower():
        body["think"] = False

    try:
        resp = requests.post(
            f"{ollama_base_url.rstrip('/')}/api/chat",
            json=body,
            timeout=(5, 45),
        )
        if resp.status_code != 200:
            return {}
        content = resp.json().get("message", {}).get("content", "")
        parsed = json.loads(content)
        out: Dict[str, str] = {}
        valid_set = set(available_keys)
        for item in parsed.get("mappings", []):
            sel = str(item.get("selector") or "")
            fk = str(item.get("field_key") or "")
            if sel and fk in valid_set:
                out[sel] = fk
        return out
    except Exception:
        return {}


def map_dom_fields(
    dom_fields: List[Dict[str, Any]],
    payload_values: Dict[str, str],
    saved_profile_mappings: Optional[List[Dict[str, Any]]] = None,
    use_ollama: bool = False,
    ollama_base_url: str = "http://127.0.0.1:11434",
    ollama_model: str = "qwen2.5:7b-instruct",
    prefer_requester: bool = False,
) -> List[Dict[str, Any]]:
    """
    Combina perfil salvo (se existir) + heurística determinística + fallback opcional Ollama.
    Retorna lista pronta para a tabela de confirmação da UI.
    """
    profile_by_sel: Dict[str, Dict[str, Any]] = {}
    for pm in (saved_profile_mappings or []):
        sel = str(pm.get("selector") or "").strip()
        if sel:
            profile_by_sel[sel] = pm

    results: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []

    for f in dom_fields:
        sel = str(f.get("selector") or "")
        label = str(f.get("label") or f.get("placeholder") or f.get("name") or f.get("id") or sel)

        field_key: Optional[str] = None
        source = "none"

        if sel in profile_by_sel and profile_by_sel[sel].get("field_key"):
            field_key = str(profile_by_sel[sel]["field_key"])
            source = "perfil"
        else:
            field_key, source = _match_field_heuristic(f)

        # Em telas de "Dados do Requerente" (ex.: TJRJ CadastraRequerente / 2º Ofício),
        # direciona Nome, CPF, E-mail e Telefone para os Dados do Requerente salvos em Configurações.
        if prefer_requester and field_key:
            req_swap = {
                "pessoa_nome_completo": "requerente_nome",
                "pessoa_cpf": "requerente_cpf",
                "pessoa_cpf_digitos": "requerente_cpf_digitos",
                "pessoa_email": "requerente_email",
                "pessoa_telefone": "requerente_telefone",
            }
            if field_key in req_swap:
                field_key = req_swap[field_key]
                source = "requerente"

        val = payload_values.get(field_key, "") if field_key else ""
        # Se a heurística escolheu variante de dígitos mas só existe a normal, faz fallback limpo
        if field_key == "pessoa_cpf_digitos" and not val and payload_values.get("pessoa_cpf"):
            val = re.sub(r"\D+", "", payload_values["pessoa_cpf"])
        elif field_key == "pessoa_cep_digitos" and not val and payload_values.get("pessoa_cep"):
            val = re.sub(r"\D+", "", payload_values["pessoa_cep"])

        entry = {
            "selector": sel,
            "label": label,
            "tag": f.get("tag", "input"),
            "type": f.get("type", "text"),
            "field_key": field_key or "",
            "field_key_label": FIELD_KEY_LABELS.get(field_key or "", ""),
            "value": val,
            "source": source,
            "enabled": bool(field_key and val),
            "options": f.get("options", []),
        }
        results.append(entry)
        if not field_key:
            unmatched.append(f)

    # Camada 2: Fallback opcional no Ollama local para campos ambíguos
    if use_ollama and unmatched:
        available_keys = [k for k, v in payload_values.items() if str(v or "").strip()]
        ai_map = _ask_ollama_for_ambiguous(
            unmatched_fields=unmatched,
            available_keys=available_keys,
            ollama_base_url=ollama_base_url,
            ollama_model=ollama_model,
        )
        for entry in results:
            if not entry["field_key"] and entry["selector"] in ai_map:
                fk = ai_map[entry["selector"]]
                val = payload_values.get(fk, "")
                entry["field_key"] = fk
                entry["field_key_label"] = FIELD_KEY_LABELS.get(fk, "")
                entry["value"] = val
                entry["source"] = "ollama"
                entry["enabled"] = bool(val)

    return results
