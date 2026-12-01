"""
DocFiller v2.0 — Agente 2: Classificador e Segmentador Multi-Documento Local
============================================================================

100% local e determinístico (sem chamadas de LLM para segmentação).
Opera sobre texto normalizado via NFKD (`normalize_for_match`), sendo imune
a variações ou ausências de acentos/cedilhas.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .date_parser_br import normalize_for_match

try:
    import pymupdf as fitz
except ImportError:
    fitz = None


# Tipos de documento que costumam ter Frente + Verso em 2 páginas consecutivas
_FRONT_BACK_DOC_TYPES = {
    "RG", "CNH", "CIN", "CPF", "TITULO_ELEITOR",
    "IDENTIDADE_FUNCIONAL", "CARTEIRA_CONSELHO",
    "CERTIFICADO_RESERVISTA", "CARTAO_SUS", "CARTEIRA_ESTUDANTE_DNE",
}

# Tipos de documento que frequentemente se estendem por múltiplas páginas seguidas
_MULTIPAGE_PROSE_TYPES = {
    "ESCRITURA", "CERTIDAO_IMOVEL", "CASAMENTO",
    "NASCIMENTO", "OBITO", "CERTIFICADO_DIPLOMA", "CTPS",
}


def classify_page_text(raw_text: str) -> Tuple[str, int]:
    """
    Classifica uma página entre os 20 tipos de documentos brasileiros usando
    regras lexicais ponderadas sobre o texto normalizado (NFKD sem acentos).
    Retorna (tipo_detectado, score_de_evidencia).
    """
    norm = normalize_for_match(raw_text)
    if len(norm.strip()) < 15:
        return "OUTROS", 0

    scores: Dict[str, int] = {}

    def add(doc_type: str, pts: int):
        scores[doc_type] = scores.get(doc_type, 0) + pts

    # 1. CNH
    if "CARTEIRA NACIONAL DE HABILITACAO" in norm or "PERMISO DE CONDUCCION" in norm or "DRIVER LICENSE" in norm:
        add("CNH", 100)
    if "SENATRAN" in norm or "DENATRAN" in norm or "SECRETARIA NACIONAL DE TRANSITO" in norm:
        add("CNH", 60)
    if "CAT. HAB" in norm or "1A HABILITACAO" in norm or "HABILITACAO" in norm and "DETRAN" in norm:
        add("CNH", 45)

    # 2. Certidões do Registro Civil (Casamento, Nascimento, Óbito)
    if "CERTIDAO DE CASAMENTO" in norm:
        add("CASAMENTO", 120)
    if "NUBENTES" in norm or "REGIME DE BENS" in norm or "CONTRAIRAM MATRIMONIO" in norm or "COMUNHAO PARCIAL" in norm or "COMUNHAO UNIVERSAL" in norm:
        add("CASAMENTO", 70)

    if "CERTIDAO DE NASCIMENTO" in norm:
        add("NASCIMENTO", 120)
    if "REGISTRO CIVIL DAS PESSOAS NATURAIS" in norm:
        if "CASAMENTO" in norm and "CERTIDAO DE NASCIMENTO" not in norm:
            add("CASAMENTO", 40)
        elif "OBITO" in norm and "NAO CONSTA" not in norm and "CERTIDAO DE NASCIMENTO" not in norm:
            add("OBITO", 40)
        else:
            add("NASCIMENTO", 35)
    if "AVOS PATERNOS" in norm or "AVOS MATERNOS" in norm or "DNV" in norm or "DECLARACAO DE NASCIDO VIVO" in norm:
        add("NASCIMENTO", 60)

    if "CERTIDAO DE OBITO" in norm:
        add("OBITO", 120)
    if ("DATA DO OBITO" in norm or "CAUSA DA MORTE" in norm or "LOCAL DO SEPULTAMENTO" in norm or "ATESTADO DE OBITO" in norm) and "OBITO: NAO CONSTA" not in norm:
        add("OBITO", 80)

    # 3. Escritura, Certidão de Imóvel e IPTU
    if "ESCRITURA PUBLICA" in norm or "ESCRITURA DE COMPRA E VENDA" in norm or "TABELIONATO DE NOTAS" in norm:
        add("ESCRITURA", 110)
    if ("OUTORGANTE" in norm and "OUTORGADO" in norm) or ("VENDEDOR" in norm and "COMPRADOR" in norm and "IMOVEL" in norm):
        add("ESCRITURA", 85)

    if "REGISTRO DE IMOVEIS" in norm or "REGISTRO GERAL DE IMOVEIS" in norm or "CERTIDAO DE ONUS" in norm or "CERTIDAO DE INTEIRO TEOR" in norm:
        add("CERTIDAO_IMOVEL", 105)
    if re.search(r"\b(?:R|AV)\s*[-./]\s*\d+\s*[-:/]?\s*MATRICULA", norm) or ("CADEIA DOMINIAL" in norm or "ONUS REAIS" in norm):
        add("CERTIDAO_IMOVEL", 75)

    if "IPTU" in norm or "IMPOSTO SOBRE A PROPRIEDADE PREDIAL" in norm or "IMPOSTO PREDIAL E TERRITORIAL URBANO" in norm:
        add("IPTU", 110)
    if "VALOR VENAL" in norm or ("INSCRICAO MUNICIPAL" in norm and "CONTRIBUINTE" in norm and "ESCRITURA" not in norm):
        add("IPTU", 75)

    # 4. Título de Eleitor
    if "TITULO ELEITORAL" in norm or "TITULO DE ELEITOR" in norm or "JUSTICA ELEITORAL" in norm:
        add("TITULO_ELEITOR", 110)
    if "ZONA" in norm and "SECAO" in norm and ("ELEITOR" in norm or "INSCRICAO" in norm):
        add("TITULO_ELEITOR", 65)

    # 5. Passaporte
    if "PASSAPORTE" in norm or "PASSPORT" in norm:
        add("PASSAPORTE", 100)
    if re.search(r"P<BRA[A-Z<]{10,}", norm):
        add("PASSAPORTE", 120)

    # 6. CIN (Carteira de Identidade Nacional) vs RG Estadual
    if "CARTEIRA DE IDENTIDADE NACIONAL" in norm or re.search(r"I<BRA[A-Z0-9<]{10,}", norm):
        add("CIN", 115)
    if "CARTEIRA DE IDENTIDADE" in norm or "CEDULA DE IDENTIDADE" in norm or "IDENTIFICACAO CIVIL" in norm:
        add("RG", 90)
    if "REGISTRO GERAL" in norm and "IMOVEIS" not in norm:
        add("RG", 85)
    if ("SECRETARIA DE ESTADO DE SEGURANCA" in norm or "INSTITUTO DE IDENTIFICACAO" in norm or "SSP" in norm) and "FILIACAO" in norm:
        add("RG", 70)

    # 7. CPF (Comprovante de Situação Cadastral / Cartão CPF)
    if "COMPROVANTE DE INSCRICAO E DE SITUACAO CADASTRAL NO CPF" in norm or "CADASTRO DE PESSOAS FISICAS" in norm:
        add("CPF", 115)
    if "RECEITA FEDERAL" in norm and "CPF" in norm and "SITUACAO CADASTRAL" in norm:
        add("CPF", 85)

    # 8. CTPS
    if "CARTEIRA DE TRABALHO" in norm or "PREVIDENCIA SOCIAL" in norm or "CTPS" in norm:
        add("CTPS", 110)

    # 9. Cartão Nacional de Saúde (SUS)
    if "CARTAO NACIONAL DE SAUDE" in norm or "SISTEMA UNICO DE SAUDE" in norm or ("SUS" in norm and "CNS" in norm):
        add("CARTAO_SUS", 110)

    # 10. Certificado de Reservista / Militar
    if "CERTIFICADO DE DISPENSA DE INCORPORACAO" in norm or "CERTIFICADO DE RESERVISTA" in norm or "CERTIFICADO DE ALISTAMENTO MILITAR" in norm:
        add("CERTIFICADO_RESERVISTA", 115)
    if "REGISTRO DE ALISTAMENTO" in norm or "JUNTA DE SERVICO MILITAR" in norm or "CIRCUNSCRICAO DE SERVICO MILITAR" in norm:
        add("CERTIFICADO_RESERVISTA", 85)

    # 11. Carteiras de Ordens e Conselhos Profissionais (OAB, CRM, CREA, CRC, CRO...)
    if re.search(r"\b(?:ORDEM DOS ADVOGADOS DO BRASIL|CONSELHO REGIONAL DE (?:MEDICINA|ENGENHARIA|CONTABILIDADE|ODONTOLOGIA|PSICOLOGIA|ENFERMAGEM|ARQUITETURA))\b", norm):
        add("CARTEIRA_CONSELHO", 115)
    if re.search(r"\b(?:CARTEIRA DE IDENTIDADE PROFISSIONAL|CEDULA DE IDENTIDADE PROFISSIONAL)\b", norm):
        add("CARTEIRA_CONSELHO", 95)

    # 12. Identidade Militar / Funcional
    if re.search(r"\b(?:IDENTIDADE MILITAR|IDENTIDADE FUNCIONAL|MINISTERIO DA DEFESA|EXERCITO BRASILEIRO|MARINHA DO BRASIL|FORCA AEREA BRASILEIRA|POLICIA MILITAR|POLICIA FEDERAL)\b", norm):
        if scores.get("CERTIFICADO_RESERVISTA", 0) < 80 and scores.get("PASSAPORTE", 0) < 80:
            add("IDENTIDADE_FUNCIONAL", 90)

    # 13. Certificado Escolar / Diploma
    if re.search(r"\b(?:DIPLOMA|CERTIFICADO DE CONCLUSAO|HISTORICO ESCOLAR|ENSINO MEDIO|BACHAREL|LICENCIATURA)\b", norm):
        add("CERTIFICADO_DIPLOMA", 100)

    # 14. Carteira de Estudante (DNE / CIE)
    if "DOCUMENTO NACIONAL DO ESTUDANTE" in norm or "CARTEIRA DE IDENTIFICACAO ESTUDANTIL" in norm or ("UNE" in norm and "UBES" in norm):
        add("CARTEIRA_ESTUDANTE_DNE", 110)

    if not scores:
        return "OUTROS", 0

    best_type, best_score = max(scores.items(), key=lambda kv: kv[1])
    if best_score < 35:
        return "OUTROS", best_score
    return best_type, best_score


def _extract_quick_cpfs(norm_text: str) -> List[str]:
    """Extrai CPFs formatados (apenas dígitos) presentes na página para checagem de continuidade."""
    matches = re.findall(r"\b\d{3}[.\s]\d{3}[.\s]\d{3}[-/\s]\d{2}\b", norm_text)
    return list({re.sub(r"\D", "", m) for m in matches})


def _is_back_page_of_identity(norm_text: str) -> bool:
    """Detecta se uma página sem cabeçalho principal forte é o verso de um RG/CNH/CIN."""
    back_markers = (
        "FILIACAO", "DOC ORIGEM", "POLEGAR", "ASSINATURA DO TITULAR",
        "ASSINATURA DO DIRETOR", "LEI N", "VALIDA EM TODO O TERRITORIO",
        "I<BRA", "OBSERVACOES", "LOCAL E DATA", "QR CODE",
    )
    hits = sum(1 for m in back_markers if m in norm_text)
    return hits >= 2


class LocalSegmenterAgent:
    """
    Agente 2: Divide um documento multipágina em segmentos [(pagina_inicio, pagina_fim, tipo_provavel), ...]
    de forma 100% local e instantânea.
    """

    def segment(self, pages: List[str]) -> List[Tuple[int, int, str]]:
        n = len(pages)
        if n == 0:
            return [(1, 1, "OUTROS")]
        if n == 1:
            doc_type, _ = classify_page_text(pages[0])
            return [(1, 1, doc_type)]

        page_classifications: List[Tuple[str, int, str, List[str]]] = []
        for text in pages:
            norm = normalize_for_match(text)
            dtype, score = classify_page_text(text)
            cpfs = _extract_quick_cpfs(norm)
            page_classifications.append((dtype, score, norm, cpfs))

        segments: List[List] = []  # [[start_1based, end_1based, dtype, set_of_cpfs], ...]

        for idx, (dtype, score, norm, cpfs) in enumerate(page_classifications):
            page_num = idx + 1
            if not segments:
                segments.append([page_num, page_num, dtype, set(cpfs)])
                continue

            prev = segments[-1]
            prev_start, prev_end, prev_type, prev_cpfs = prev
            prev_span = prev_end - prev_start + 1

            # 1. Página em branco ou quase vazia -> anexa ao segmento anterior
            if len(norm.strip()) < 25:
                prev[1] = page_num
                continue

            # 2. Verso de documento de identidade (RG/CNH/CIN) logo após a frente (span == 1)
            if prev_type in _FRONT_BACK_DOC_TYPES and prev_span == 1:
                no_cpf_conflict = not (prev_cpfs and cpfs and prev_cpfs.isdisjoint(cpfs))
                if (dtype == prev_type or dtype == "OUTROS" or _is_back_page_of_identity(norm)) and no_cpf_conflict:
                    prev[1] = page_num
                    prev[3].update(cpfs)
                    continue

            # 3. Continuação de documento multipágina em prosa (Escritura, Certidão de Imóvel, Casamento, etc.)
            if prev_type in _MULTIPAGE_PROSE_TYPES:
                has_continuity_marker = bool(re.search(
                    r"\b(?:FOLHA|FL|FLS|PAGINA|CONTINUACAO|R\s*-\s*\d+|AV\s*-\s*\d+)\b",
                    norm,
                ))
                if dtype == prev_type or (dtype == "OUTROS" and (score < 50 or has_continuity_marker)):
                    # Só quebra se encontrar um novo cabeçalho explícito de página 1 (ex: "LIVRO ... FOLHA 001" ou nova "CERTIDAO DE")
                    is_new_cert_header = (
                        prev_type in ("CASAMENTO", "NASCIMENTO", "OBITO")
                        and f"CERTIDAO DE {prev_type}" in norm
                        and score >= 110
                    )
                    if not is_new_cert_header:
                        prev[1] = page_num
                        prev[3].update(cpfs)
                        continue

            # 4. Se o segmento anterior era OUTROS (ex: capa) e a página atual tem tipo forte,
            # absorve se o anterior era apenas 1 folha de rosto curta
            if prev_type == "OUTROS" and dtype != "OUTROS" and prev_span == 1 and len(page_classifications[idx - 1][2]) < 200:
                prev[1] = page_num
                prev[2] = dtype
                prev[3].update(cpfs)
                continue

            # Caso contrário, inicia novo documento
            segments.append([page_num, page_num, dtype, set(cpfs)])

        return [(int(s[0]), int(s[1]), str(s[2])) for s in segments]


def split_pdf(src: Path, ranges: list[tuple[int, int, str]], dest_dir: Path, stem: str) -> list[Path]:
    """Corta o PDF em um sub-arquivo por intervalo. Retorna os caminhos na mesma ordem dos intervalos."""
    if fitz is None:
        raise ImportError("PyMuPDF (fitz) não está instalado. Execute: pip install PyMuPDF")
    dest_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    src_doc = fitz.open(src)
    try:
        for a, b, tipo in ranges:
            label = re.sub(r"[^A-Za-z0-9_-]+", "", tipo.replace(" ", "_"))[:30]
            pages_label = f"p{a}" if a == b else f"p{a}-{b}"
            name = f"{stem}_{pages_label}" + (f"_{label}" if label else "") + ".pdf"
            out_path = dest_dir / name
            part = fitz.open()
            try:
                part.insert_pdf(src_doc, from_page=a - 1, to_page=b - 1)
                part.save(out_path)
            finally:
                part.close()
            outputs.append(out_path)
    finally:
        src_doc.close()
    return outputs


def convert_image_to_pdf(src: Path, dest_dir: Path) -> Path:
    """Converte imagem/TIFF multipágina em PDF."""
    if fitz is None:
        raise ImportError("PyMuPDF (fitz) não está instalado. Execute: pip install PyMuPDF")
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / f"{src.stem}.pdf"
    img_doc = fitz.open(src)
    try:
        pdf_bytes = img_doc.convert_to_pdf()
    finally:
        img_doc.close()
    pdf = fitz.open("pdf", pdf_bytes)
    try:
        pdf.save(out_path)
    finally:
        pdf.close()
    return out_path
