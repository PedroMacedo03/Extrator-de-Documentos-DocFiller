"""
DocFiller v2.0 — Normalização Unicode e Conversor de Datas por Extenso (PT-BR)
==============================================================================

Fornece:
1. `strip_accents(text)` / `normalize_for_match(text)`: normalização canônica NFKD
   para tornar regex, segmentação e chunking imunes a variações de acentuação.
2. `parse_extenso_dates(text)` e `extract_all_dates_with_context(text)`:
   conversão determinística de datas brasileiras escritas por extenso em certidões e
   escrituras (ex: "aos quinze dias do mês de março do ano de mil novecentos e oitenta e cinco"
   -> "15/03/1985") e classificação pelo contexto (NASCIMENTO, CASAMENTO, OBITO, EMISSAO).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Tuple


def strip_accents(text: str) -> str:
    """Remove acentos e cedilhas via decomposição Unicode NFKD."""
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def normalize_for_match(text: str) -> str:
    """Retorna texto em MAIÚSCULAS, sem acentos e com espaços horizontais colapsados."""
    if not text:
        return ""
    no_acc = strip_accents(text).upper()
    return re.sub(r"[ \t]+", " ", no_acc)


# ──────────────────────────────────────────────────────────────────
# Tabelas Léxicas para Números e Meses por Extenso (Sem Acentos)
# ──────────────────────────────────────────────────────────────────

_MONTHS_MAP = {
    "JANEIRO": 1, "JAN": 1,
    "FEVEREIRO": 2, "FEV": 2,
    "MARCO": 3, "MAR": 3,
    "ABRIL": 4, "ABR": 4,
    "MAIO": 5, "MAI": 5,
    "JUNHO": 6, "JUN": 6,
    "JULHO": 7, "JUL": 7,
    "AGOSTO": 8, "AGO": 8,
    "SETEMBRO": 9, "SET": 9,
    "OUTUBRO": 10, "OUT": 10,
    "NOVEMBRO": 11, "NOV": 11,
    "DEZEMBRO": 12, "DEZ": 12,
}

_NUMBER_WORDS = {
    "ZERO": 0,
    "UM": 1, "UMA": 1, "PRIMEIRO": 1, "1O": 1, "1º": 1, "1°": 1,
    "DOIS": 2, "DUAS": 2,
    "TRES": 3,
    "QUATRO": 4,
    "CINCO": 5,
    "SEIS": 6,
    "SETE": 7,
    "OITO": 8,
    "NOVE": 9,
    "DEZ": 10,
    "ONZE": 11,
    "DOZE": 12,
    "TREZE": 13,
    "QUATORZE": 14, "CATORZE": 14,
    "QUINZE": 15,
    "DEZESSEIS": 16,
    "DEZESSETE": 17,
    "DEZOITO": 18,
    "DEZENOVE": 19,
    "VINTE": 20,
    "TRINTA": 30,
    "QUARENTA": 40,
    "CINQUENTA": 50, "CINCOENTA": 50,
    "SESSENTA": 60,
    "SETENTA": 70,
    "OITENTA": 80,
    "NOVENTA": 90,
    "CEM": 100, "CENTO": 100,
    "DUZENTOS": 200,
    "TREZENTOS": 300,
    "QUATROCENTOS": 400,
    "QUINHENTOS": 500,
    "SEISCENTOS": 600,
    "SETECENTOS": 700,
    "OITOCENTOS": 800,
    "NOVECENTOS": 900,
    "MIL": 1000,
}


def parse_pt_number_phrase(phrase: str) -> Optional[int]:
    """
    Converte uma expressão numérica em português (numérica ou por extenso) em int.
    Ex:
      "quinze" -> 15
      "vinte e dois" -> 22
      "mil novecentos e oitenta e cinco" -> 1985
      "dois mil e vinte e quatro" -> 2024
      "1998" -> 1998
    """
    if not phrase:
        return None
    norm = normalize_for_match(phrase).strip()
    # Caso já seja numérico puro (ou ex: "05", "1998", "1º")
    digits_only = re.sub(r"[º°ªO]$", "", norm).strip()
    if re.fullmatch(r"\d{1,4}", digits_only):
        return int(digits_only)

    tokens = re.findall(r"[A-Z0-9]+", norm)
    if not tokens:
        return None

    total = 0
    current = 0
    matched_any = False

    for tok in tokens:
        if tok in ("E", "DE", "DO", "DA", "DOS", "DAS", "DIA", "DIAS", "ANO", "ANOS"):
            continue
        if re.fullmatch(r"\d{1,4}", tok):
            current += int(tok)
            matched_any = True
            continue
        if tok not in _NUMBER_WORDS:
            return None

        val = _NUMBER_WORDS[tok]
        matched_any = True
        if val == 1000:
            current = (current if current > 0 else 1) * 1000
            total += current
            current = 0
        else:
            current += val

    if not matched_any:
        return None
    return total + current


def is_valid_date_ddmmyyyy(day: int, month: int, year: int) -> Optional[str]:
    """Valida se (day, month, year) forma uma data calendário real entre 1870 e 2100."""
    if not (1870 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31):
        return None
    try:
        dt = datetime(year, month, day)
        return dt.strftime("%d/%m/%Y")
    except ValueError:
        return None


@dataclass
class ExtractedDateInfo:
    date_str: str            # Formato canônico DD/MM/AAAA
    role: str                # NASCIMENTO | CASAMENTO | OBITO | EMISSAO | DESCONHECIDA
    raw_match: str           # Trecho original onde a data foi encontrada
    position: int            # Índice de caractere no texto
    is_extenso: bool = False


_NUMERIC_DATE_RE = re.compile(
    r"(?<![\d/.-])\b([0-3]?\d)\s*[/.\-]\s*([01]?\d)\s*[/.\-]\s*((?:19|20)\d{2})\b(?![\d/.-])"
)

# Padrão semi-extenso: "15 de março de 1985" ou "1º de janeiro de 2020"
_SEMI_EXTENSO_RE = re.compile(
    r"\b([0-3]?\d(?:[º°oO])?)\s+DE\s+(JANEIRO|FEVEREIRO|MARCO|ABRIL|MAIO|JUNHO|JULHO|AGOSTO|SETEMBRO|OUTUBRO|NOVEMBRO|DEZEMBRO)\s+DE\s+((?:19|20)\d{2})\b"
)

# Padrão 100% ou parcialmente por extenso:
# Ex: "aos quinze dias do mes de marco do ano de mil novecentos e oitenta e cinco"
# Ex: "em vinte e dois de julho de dois mil e um"
_NUM_TOKEN_PAT = (
    r"(?:ZERO|UMA?|PRIMEIRO|DOIS|DUAS|TRES|QUATRO|CINCO|SEIS|SETE|OITO|NOVE|DEZ|ONZE|DOZE|TREZE|"
    r"QUATORZE|CATORZE|QUINZE|DEZESSEIS|DEZESSETE|DEZOITO|DEZENOVE|VINTE|TRINTA|QUARENTA|"
    r"CINQUENTA|CINCOENTA|SESSENTA|SETENTA|OITENTA|NOVENTA|CEM|CENTO|DUZENTOS|TREZENTOS|"
    r"QUATROCENTOS|QUINHENTOS|SEISCENTOS|SETECENTOS|OITOCENTOS|NOVECENTOS|MIL|\d{1,4})"
)

_FULL_EXTENSO_RE = re.compile(
    rf"\b(?P<day>{_NUM_TOKEN_PAT}(?:\s+E\s+{_NUM_TOKEN_PAT})?)"
    rf"(?:\s*\(\d{{1,2}}\))?"
    rf"(?:\s+DIAS?)?"
    rf"\s+(?:DO\s+MES\s+DE|DE)\s+"
    rf"(?P<month>JANEIRO|FEVEREIRO|MARCO|ABRIL|MAIO|JUNHO|JULHO|AGOSTO|SETEMBRO|OUTUBRO|NOVEMBRO|DEZEMBRO)"
    rf"\s+(?:DO\s+ANO\s+DE|DE)\s+"
    rf"(?P<year>{_NUM_TOKEN_PAT}(?:\s+(?:E\s+)?{_NUM_TOKEN_PAT}){{0,6}})\b"
)


def _classify_date_context(norm_text: str, start_pos: int, end_pos: int) -> str:
    """
    Analisa a janela de texto ao redor da data para classificar o papel semântico.
    Rótulos tabulares (como 'DATA DE NASCIMENTO', 'DATA NASC.', '1ª HABILITAÇÃO', 'VALIDADE')
    são avaliados EXCLUSIVAMENTE no texto que antecede a data (`before`), evitando que o
    rótulo da linha de baixo contamine a data da linha de cima.
    """
    immediate_before = norm_text[max(0, start_pos - 75):start_pos]
    broad_before = norm_text[max(0, start_pos - 140):start_pos]
    after = norm_text[end_pos:min(len(norm_text), end_pos + 45)]

    # Se o rótulo mais próximo antes da data for 1ª HABILITAÇÃO, EXPEDIÇÃO, EMISSÃO ou VALIDADE,
    # encontra a última ocorrência de cada tipo de rótulo em `immediate_before` para saber qual está mais perto da data
    pos_nasc = -1
    for m in re.finditer(r"(?:DATA\s*[,/\s]*(?:LOCAL\s+E\s+UF\s+)?D?[EO]?\s*NASC(?:IMENTO|\.)?|NASCID[OA]\s+EM|NASCID[OA]\s+AOS|NASCEU\s+EM|NASCEU\s+AOS|\bDN\b)", immediate_before):
        pos_nasc = m.end()

    pos_emissao = -1
    for m in re.finditer(r"(?:EXPEDICAO|EMISSAO|LAVRATURA|REGISTRAD[OA]\s+EM|VALIDADE|ASSINAD[OA]\s+EM|SELO|1[\*ªA]?\s*HABILITACAO|HABILITACAO)", immediate_before):
        pos_emissao = m.end()

    pos_obito = -1
    for m in re.finditer(r"(?:DATA\s+DO\s+OBITO|FALECID[OA]\s+EM|FALECEU\s+EM|OBITO\s+OCORRIDO|DATA\s+DE\s+FALECIMENTO)", immediate_before):
        pos_obito = m.end()

    pos_casamento = -1
    for m in re.finditer(r"(?:DATA\s+D[EO]\s+CASAMENTO|CONTRAIRAM\s+MATRIMONIO|CELEBRAD[OA]\s+EM|CASARAM[\s\-]SE\s+EM)", immediate_before):
        pos_casamento = m.end()

    best_pos = max(pos_nasc, pos_emissao, pos_obito, pos_casamento)
    if best_pos > -1:
        if best_pos == pos_obito:
            return "OBITO"
        if best_pos == pos_nasc:
            return "NASCIMENTO"
        if best_pos == pos_casamento:
            return "CASAMENTO"
        if best_pos == pos_emissao:
            return "EMISSAO"

    # Janela narrativa para certidões em prosa ("... aos X dias ... nasceu uma criança ...")
    narrative_window = broad_before + " " + after
    if re.search(r"(?:FALECEU|FALECIMENTO|OBITO\s+OCORRIDO)", narrative_window):
        return "OBITO"
    if re.search(r"(?:NASCEU\s+UMA\s+CRIANCA|NASCEU|NASCID[OA])", narrative_window):
        return "NASCIMENTO"
    if re.search(r"(?:MATRIMONIO|CASAMENTO|NUBENTES)", narrative_window):
        return "CASAMENTO"
    if re.search(r"(?:EXPEDICAO|EMISSAO|LAVRAD[OA]|REGISTRO)", broad_before):
        return "EMISSAO"

    return "DESCONHECIDA"


def extract_all_dates_with_context(text: str) -> List[ExtractedDateInfo]:
    """
    Extrai todas as datas (numéricas DD/MM/AAAA, semi-extenso e 100% por extenso)
    do texto, convertendo-as para DD/MM/AAAA e classificando seu contexto.
    """
    if not text:
        return []

    norm = normalize_for_match(text)
    found: List[ExtractedDateInfo] = []
    seen_spans: List[Tuple[int, int]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= a or s >= b) for a, b in seen_spans)

    # 1. Datas por extenso completas ("quinze dias do mês de março do ano de mil novecentos e oitenta e cinco")
    for m in _FULL_EXTENSO_RE.finditer(norm):
        s, e = m.span()
        day_val = parse_pt_number_phrase(m.group("day"))
        month_val = _MONTHS_MAP.get(m.group("month"))
        year_val = parse_pt_number_phrase(m.group("year"))
        if day_val and month_val and year_val:
            formatted = is_valid_date_ddmmyyyy(day_val, month_val, year_val)
            if formatted:
                role = _classify_date_context(norm, s, e)
                found.append(ExtractedDateInfo(
                    date_str=formatted,
                    role=role,
                    raw_match=m.group(0),
                    position=s,
                    is_extenso=True,
                ))
                seen_spans.append((s, e))

    # 2. Datas semi-extenso ("15 de março de 1985")
    for m in _SEMI_EXTENSO_RE.finditer(norm):
        s, e = m.span()
        if _overlaps(s, e):
            continue
        day_val = parse_pt_number_phrase(m.group(1))
        month_val = _MONTHS_MAP.get(m.group(2))
        year_val = int(m.group(3))
        if day_val and month_val:
            formatted = is_valid_date_ddmmyyyy(day_val, month_val, year_val)
            if formatted:
                role = _classify_date_context(norm, s, e)
                found.append(ExtractedDateInfo(
                    date_str=formatted,
                    role=role,
                    raw_match=m.group(0),
                    position=s,
                    is_extenso=True,
                ))
                seen_spans.append((s, e))

    # 3. Datas numéricas padrão ("15/03/1985", "15.03.1985", "15-03-1985")
    for m in _NUMERIC_DATE_RE.finditer(norm):
        s, e = m.span()
        if _overlaps(s, e):
            continue
        day_val, month_val, year_val = int(m.group(1)), int(m.group(2)), int(m.group(3))
        formatted = is_valid_date_ddmmyyyy(day_val, month_val, year_val)
        if formatted:
            role = _classify_date_context(norm, s, e)
            found.append(ExtractedDateInfo(
                date_str=formatted,
                role=role,
                raw_match=m.group(0),
                position=s,
                is_extenso=False,
            ))
            seen_spans.append((s, e))

    found.sort(key=lambda d: d.position)
    return found
