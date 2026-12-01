"""
DocFiller v2.0 — Chunker Semântico e Cronológico para Documentos Longos
=======================================================================

Evita prefills lentos na CPU e perda de atenção ('lost-in-the-middle') em
modelos locais de 7B/14B ao dividir documentos extensos (> 3.500 caracteres)
em blocos curtos (~750 a 900 tokens) com foco cirúrgico:

1. ESCRITURA:
   - Chunk 'DEED_PARTIES': abertura e qualificação de outorgantes/outorgados.
   - Chunk 'DEED_PROPERTY': descrição do objeto/imóvel, matrícula, inscrição e cartório.
2. CERTIDAO_IMOVEL (Matrículas de Inteiro Teor / Ônus Reais):
   - Chunk 'PROPERTY_OPENING': cabeçalho e abertura da matrícula (antes do R-1/Av-1)
     para extrair os dados físicos do imóvel.
   - Chunk 'PROPERTY_CURRENT_ACTS': últimos registros (R-X) e averbações (Av-X) no
     final da cadeia cronológica para extrair os proprietários ATUAIS e ônus vigentes.
3. Fallback universal por janela deslizante (Sliding Window):
   - Blocos de ~3.000 caracteres com overlap de 400 caracteres nas quebras de linha,
     caso o OCR não encontre as âncoras de seção.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List

from .date_parser_br import normalize_for_match


@dataclass
class TextChunk:
    role: str        # FULL | DEED_PARTIES | DEED_PROPERTY | PROPERTY_OPENING | PROPERTY_CURRENT_ACTS | WINDOW
    text: str
    index: int
    total: int


# Limiar a partir do qual o documento passa a ser fatiado (~900 tokens)
MAX_SINGLE_CHUNK_CHARS = 3500
WINDOW_SIZE_CHARS = 3000
WINDOW_OVERLAP_CHARS = 400

# Marcos cronológicos de Matrículas / Certidões de Imóveis (sobre texto normalizado NFKD)
_REGISTRY_ACT_RE = re.compile(
    r"(?:^|\n)[ \t]*(?:R|AV|AVERBACAO|REGISTRO)\s*[-./º°]?\s*(\d{1,3})\b"
)

# Marcos de transição da qualificação das partes para a descrição do imóvel em Escrituras
_DEED_PROPERTY_START_RE = re.compile(
    r"\b(?:DO\s+OBJETO|DO\s+IMOVEL|DESCRICAO\s+DO\s+IMOVEL|PEL[OA]S?\s+OUTORGANTES?\s+.*?\s+IMOVEL|"
    r"IMOVEL\s+CONSISTENTE|IMOVEL\s+MATRICULADO|UM\s+(?:APARTAMENTO|TERRENO|LOTE|PREDIO|IMOVEL)\s+SITUAD[OA])\b"
)


def _sliding_window_chunks(raw_text: str, role: str = "WINDOW") -> List[TextChunk]:
    """
    Fallback universal: divide o texto em janelas de WINDOW_SIZE_CHARS com
    sobreposição de WINDOW_OVERLAP_CHARS, respeitando quebras de linha.
    """
    text = raw_text.strip()
    if len(text) <= MAX_SINGLE_CHUNK_CHARS:
        return [TextChunk(role="FULL", text=text, index=1, total=1)]

    raw_chunks: List[str] = []
    start = 0
    n = len(text)

    while start < n:
        end = min(n, start + WINDOW_SIZE_CHARS)
        if end < n:
            # Procura a quebra de linha mais próxima antes de 'end' para não cortar palavras/CPFs ao meio
            nl_pos = text.rfind("\n", start + WINDOW_SIZE_CHARS // 2, end)
            if nl_pos > start:
                end = nl_pos
        chunk_str = text[start:end].strip()
        if chunk_str:
            raw_chunks.append(chunk_str)
        if end >= n:
            break
        start = max(end - WINDOW_OVERLAP_CHARS, start + 500)

    total = len(raw_chunks)
    return [
        TextChunk(role=role, text=c, index=i + 1, total=total)
        for i, c in enumerate(raw_chunks)
    ]


def chunk_document(raw_text: str, doc_type: str) -> List[TextChunk]:
    """
    Fatia o documento de acordo com o tipo documental e tamanho do texto.
    """
    text = (raw_text or "").strip()
    if not text:
        return [TextChunk(role="FULL", text="", index=1, total=1)]

    # Documentos curtos (<= 3.500 caracteres) vão em uma única chamada limpa
    if len(text) <= MAX_SINGLE_CHUNK_CHARS:
        return [TextChunk(role="FULL", text=text, index=1, total=1)]

    dtype = (doc_type or "OUTROS").upper()
    norm = normalize_for_match(text)

    # 1. Estratégia Cronológica para Matrículas / Certidões de Imóveis (CERTIDAO_IMOVEL)
    if dtype == "CERTIDAO_IMOVEL":
        act_matches = list(_REGISTRY_ACT_RE.finditer(norm))
        if act_matches:
            first_act_pos = act_matches[0].start()
            # Abertura: do topo até o primeiro registro (R-1 / Av-1)
            opening_end = min(max(first_act_pos, 1200), WINDOW_SIZE_CHARS)
            opening_text = text[:opening_end].strip()

            # Cadeia cronológica recente: pega os últimos atos R-X / Av-X até ~WINDOW_SIZE_CHARS
            tail_start = max(first_act_pos, len(text) - WINDOW_SIZE_CHARS)
            # Ajusta tail_start para o início do marco registral mais próximo antes de tail_start
            for m in act_matches:
                if m.start() >= tail_start - 300:
                    tail_start = m.start()
                    break
            current_acts_text = text[tail_start:].strip()

            chunks: List[TextChunk] = []
            if opening_text:
                chunks.append(TextChunk(role="PROPERTY_OPENING", text=opening_text, index=1, total=2))
            if current_acts_text:
                chunks.append(TextChunk(role="PROPERTY_CURRENT_ACTS", text=current_acts_text, index=len(chunks) + 1, total=2))
            if chunks:
                for i, c in enumerate(chunks):
                    c.index = i + 1
                    c.total = len(chunks)
                return chunks

        # Fallback por janela deslizante se o OCR não identificou marcos R-/Av-
        return _sliding_window_chunks(text, role="WINDOW")

    # 2. Estratégia Semântica para Escrituras (ESCRITURA)
    if dtype == "ESCRITURA":
        m_prop = _DEED_PROPERTY_START_RE.search(norm)
        if m_prop and m_prop.start() > 400:
            split_pos = m_prop.start()
            parties_text = text[:min(split_pos + 300, WINDOW_SIZE_CHARS + 200)].strip()
            prop_text = text[max(0, split_pos - 250):min(len(text), split_pos + WINDOW_SIZE_CHARS)].strip()
            return [
                TextChunk(role="DEED_PARTIES", text=parties_text, index=1, total=2),
                TextChunk(role="DEED_PROPERTY", text=prop_text, index=2, total=2),
            ]

        return _sliding_window_chunks(text, role="WINDOW")

    # 3. Demais documentos extensos (Certidões longas, contratos, etc.)
    return _sliding_window_chunks(text, role="WINDOW")
