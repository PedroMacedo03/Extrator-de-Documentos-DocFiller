"""
DocFiller v2.0 — Agente 3: Extrator Determinístico Brasileiro & Gatekeeper
==========================================================================

Responsável por:
1. Extrair com 100% de precisão matemática/estrutural as evidências do texto:
   - CPFs validados pelo algoritmo Módulo 11 (formato canônico XXX.XXX.XXX-XX)
   - RGs (7 a 10 dígitos, filtrando matrículas de 32 dígitos e CPFs/CNHs)
   - Datas numéricas e por extenso (convertidas para DD/MM/AAAA e classificadas por papel)
   - Matrículas civis (32 dígitos), Título de Eleitor (12 dígitos), CNS (15 dígitos),
     RA Militar (12 dígitos), Passaporte, MRZ, CEP, Inscrição Municipal e Matrícula de Imóvel
   - Nome do titular e Filiação (multilinhas em RG/CNH/CIN e inline em certidões)
2. Gatekeeper dos 20 tipos de documentos:
   - Autoriza o atalho determinístico (pular o LLM) SOMENTE nos 7 tipos de estrutura fechada
     quando `ocr_confidence >= 0.88` e 100% do checklist obrigatório daquele tipo for cumprido.
   - Encaminha obrigatoriamente os outros 13 tipos (e qualquer documento incompleto) para o
     Agente 4 (Ollama), fornecendo as evidências já validadas como âncoras imutáveis.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from core.models_gemini import (
    ExtractedDocument,
    Person,
    PropertyInfo,
    IdentityDocument,
    CNHDocument,
    CPFDocument,
    CINDocument,
    TituloEleitorDocument,
    SUSDocument,
    IPTUDocument,
    GenericDocument,
)
from .date_parser_br import (
    ExtractedDateInfo,
    extract_all_dates_with_context,
    normalize_for_match,
    strip_accents,
)
from .segmenter_agent import classify_page_text


# ──────────────────────────────────────────────────────────────────
# Mapeamento Explícito dos 20 Tipos de Documentos no Gatekeeper
# ──────────────────────────────────────────────────────────────────

# Grupo A (7 tipos): Estrutura fechada. Elegíveis ao atalho determinístico
# SOMENTE se ocr_confidence >= 0.88 e 100% do checklist obrigatório passar.
CLOSED_STRUCTURE_TYPES: Set[str] = {
    "CPF",
    "CNH",
    "RG",
    "CIN",
    "TITULO_ELEITOR",
    "CARTAO_SUS",
    "IPTU",
}

# Grupo B (13 tipos): Prosa jurídica, múltiplas partes ou layouts variáveis.
# SEMPRE passam pelo Agente 4 (Ollama), usando as extrações do Agente 3 como âncoras.
ALWAYS_LLM_TYPES: Set[str] = {
    "CASAMENTO",
    "NASCIMENTO",
    "OBITO",
    "ESCRITURA",
    "CERTIDAO_IMOVEL",
    "CTPS",
    "PASSAPORTE",
    "IDENTIDADE_FUNCIONAL",
    "CARTEIRA_CONSELHO",
    "CERTIFICADO_RESERVISTA",
    "CERTIFICADO_DIPLOMA",
    "CARTEIRA_ESTUDANTE_DNE",
    "OUTROS",
}

# Stopwords institucionais que jamais podem ser confundidas com nome de pessoa
_HEADER_STOPWORDS = {
    "REPUBLICA FEDERATIVA", "CARTEIRA NACIONAL", "CARTEIRA DE IDENTIDADE",
    "SECRETARIA DE", "SECRETARIA NACIONAL", "MINISTERIO DA", "REGISTRO GERAL",
    "REGISTRO CIVIL", "VALIDO EM TODO", "TERRITORIO NACIONAL", "DEPARTAMENTO ESTADUAL",
    "DEPARTAMENTO NACIONAL", "POLICIA CIVIL", "POLICIA FEDERAL", "POLICIA MILITAR",
    "INSTITUTO DE", "DIRETORIA DE", "SERVICO PUBLICO", "JUSTICA ELEITORAL",
    "TRIBUNAL REGIONAL", "TRIBUNAL SUPERIOR", "PODER JUDICIARIO", "CORREGEDORIA GERAL",
    "SELO DE FISCALIZACAO", "CERTIDAO DE", "DOCUMENTO NACIONAL", "CONSELHO REGIONAL",
    "ORDEM DOS ADVOGADOS", "EXERCITO BRASILEIRO", "MARINHA DO BRASIL", "FORCA AEREA",
    "GOVERNO DO ESTADO", "ESTADO DO", "PREFEITURA MUNICIPAL", "RECEITA FEDERAL",
    "ENSINO MEDIO", "ENSINO SUPERIOR", "EDUCACAO BASICA", "NAO INFORMADO",
    "NAO CONSTA", "NADA CONSTA", "DATA DE NASCIMENTO", "DATA DE EMISSAO",
    "DATA DE EXPEDICAO", "LOCAL DE NASCIMENTO", "NATURALIDADE", "NACIONALIDADE",
    "ASSINATURA DO TITULAR", "ASSINATURA DO PORTADOR", "ASSINATURA DO DIRETOR",
    "ASSINATURA DO EMISSOR", "PRESIDENTE DO DETRAN", "POLEGAR DIREITO",
    "PERMISSAO", "OBSERVACOES", "OBSERVACAO", "HABILITACAO", "IDENTIFICACAO CIVIL",
    "IDENTIFICACAO BIOMETRICA", "IDENTIDADE PROFISSIONAL", "TITULO ELEITORAL",
    "T ELEITOR", "DRIVER LICENSE", "PERMISO DE CONDUCCION", "NOME E SOBRENOME",
    "NOME DO ELEITOR", "FILIACAO", "DOC IDENTIDADE", "ORG EMISSOR", "CAT HAB",
    "VALIDADE", "PRIMEIRA HABILITACAO", "NIS", "PIS", "PASEP", "CTPS", "SERIE",
    "CERT MILITAR", "DATA NASC", "FATOR RH", "PATERNOS", "MATERNOS",
}


def is_valid_cpf(val: str) -> bool:
    """Valida matematicamente os 2 dígitos verificadores (Módulo 11) do CPF."""
    digits = re.sub(r"\D", "", val or "")
    if len(digits) != 11 or len(set(digits)) == 1:
        return False
    for i in range(9, 11):
        total = sum(int(digits[num]) * ((i + 1) - num) for num in range(i))
        digit = ((total * 10) % 11) % 10
        if digit != int(digits[i]):
            return False
    return True


def format_cpf(val: str) -> Optional[str]:
    """Formata 11 dígitos válidos no padrão XXX.XXX.XXX-XX."""
    digits = re.sub(r"\D", "", val or "")
    if len(digits) == 11 and is_valid_cpf(digits):
        return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"
    return None


def is_valid_person_name(candidate: str) -> bool:
    """Verifica se uma string é um nome próprio humano plausível e não um cabeçalho oficial."""
    if not candidate:
        return False
    norm = normalize_for_match(candidate).strip()
    # Remove rótulos residuais ou colunas laterais
    norm = norm.split("|")[0].strip()
    if len(norm) < 6 or len(norm) > 85:
        return False
    if any(ch.isdigit() for ch in norm):
        return False
    for stop in _HEADER_STOPWORDS:
        if stop in norm:
            return False
    words = [w for w in re.findall(r"[A-Z]+", norm) if w not in ("DE", "DA", "DO", "DOS", "DAS", "E")]
    if len(words) < 2:
        return False
    if any(len(w) < 2 for w in words[:2]):
        return False
    return True


def clean_person_name(raw_name: str) -> str:
    """Limpa pontuação lateral, barras de coluna ('|') e espaços extras de um nome extraído."""
    part = raw_name.split("|")[0]
    part = re.sub(r"^[^A-Za-z\u00C0-\u00FF]+|[^A-Za-z\u00C0-\u00FF]+$", "", part)
    return " ".join(part.upper().split())


@dataclass
class DeterministicEvidence:
    """Conjunto de evidências pré-validadas pelo Agente 3 em um documento."""
    doc_type: str
    ocr_confidence: float
    cpfs: List[str] = field(default_factory=list)
    rgs: List[str] = field(default_factory=list)
    dates: List[ExtractedDateInfo] = field(default_factory=list)
    nome_titular: Optional[str] = None
    nome_pais: List[str] = field(default_factory=list)
    data_nascimento: Optional[str] = None
    data_obito: Optional[str] = None
    data_casamento: Optional[str] = None
    data_emissao: Optional[str] = None
    matricula_certidao_32: Optional[str] = None
    numero_titulo_eleitor: Optional[str] = None
    zona_eleitoral: Optional[str] = None
    secao_eleitoral: Optional[str] = None
    municipio_uf: Optional[str] = None
    numero_cns: Optional[str] = None
    numero_ra_militar: Optional[str] = None
    numero_passaporte: Optional[str] = None
    codigo_mrz: Optional[str] = None
    orgao_emissor: Optional[str] = None
    uf_emissor: Optional[str] = None
    # Dados de Imóvel
    inscricao_municipal: Optional[str] = None
    codigo_logradouro: Optional[str] = None
    matricula_imovel: Optional[str] = None
    endereco_imovel: Optional[str] = None
    cep_imovel: Optional[str] = None
    cartorio: Optional[str] = None

    def to_anchors_prompt_block(self) -> str:
        """
        Gera um bloco textual enxuto com todas as evidências matematicamente validadas
        para ancorar o Agente 4 (Ollama), evitando erros de dígito ou conversão de datas.
        """
        lines = ["[EVIDÊNCIAS PRÉ-VALIDADAS PELO MOTOR DETERMINÍSTICO LOCAL]"]
        lines.append(f"- Tipo documental pré-classificado: {self.doc_type}")
        if self.cpfs:
            lines.append(f"- CPFs válidos (Módulo 11) encontrados no texto: {', '.join(self.cpfs)}")
        if self.rgs:
            lines.append(f"- Números de RG encontrados: {', '.join(self.rgs)}")
        if self.nome_titular:
            lines.append(f"- Nome principal candidato: {self.nome_titular}")
        if self.nome_pais:
            lines.append(f"- Filiação (pais) candidata: {', '.join(self.nome_pais)}")
        if self.data_nascimento:
            lines.append(f"- Data de Nascimento identificada: {self.data_nascimento}")
        if self.data_casamento:
            lines.append(f"- Data de Casamento identificada: {self.data_casamento}")
        if self.data_obito:
            lines.append(f"- Data de Óbito identificada: {self.data_obito}")
        if self.data_emissao:
            lines.append(f"- Data de Emissão/Lavratura identificada: {self.data_emissao}")
        if self.dates:
            all_d = ", ".join(f"{d.date_str} ({d.role})" for d in self.dates)
            lines.append(f"- Todas as datas convertidas (incluindo por extenso): {all_d}")
        if self.matricula_certidao_32:
            lines.append(f"- Matrícula de Certidão Civil (32 dígitos): {self.matricula_certidao_32}")
        if self.numero_titulo_eleitor:
            lines.append(f"- Inscrição Título de Eleitor: {self.numero_titulo_eleitor} (Zona: {self.zona_eleitoral or '?'}, Seção: {self.secao_eleitoral or '?'})")
        if self.numero_cns:
            lines.append(f"- Cartão Nacional de Saúde (CNS): {self.numero_cns}")
        if self.numero_passaporte:
            lines.append(f"- Passaporte: {self.numero_passaporte}")
        if self.numero_ra_militar:
            lines.append(f"- RA Militar: {self.numero_ra_militar}")
        if self.inscricao_municipal:
            lines.append(f"- Inscrição Municipal do Imóvel: {self.inscricao_municipal}")
        if self.codigo_logradouro:
            lines.append(f"- CL / Código do Logradouro: {self.codigo_logradouro}")
        if self.matricula_imovel:
            lines.append(f"- Matrícula do Imóvel: {self.matricula_imovel}")
        if self.cep_imovel:
            lines.append(f"- CEP identificado: {self.cep_imovel}")
        if self.endereco_imovel:
            lines.append(f"- Endereço candidato: {self.endereco_imovel}")
        if self.cartorio:
            lines.append(f"- Cartório identificado: {self.cartorio}")
        return "\n".join(lines)


class DeterministicExtractorAgent:
    """
    Agente 3: Executa extração determinística de alta precisão e avalia o Gatekeeper
    para decidir se o documento já está 100% resolvido (Grupo A completo) ou deve
    seguir para o Agente 4 (Ollama LLM).
    """

    # 1. Matrícula de Certidão Civil (32 dígitos com espaços/hífens)
    _MATRICULA_32_RE = re.compile(
        r"(?<![\d\-])\b("
        r"\d{6}[\s.\-]\d{2}[\s.\-]\d{2}[\s.\-]\d{4}[\s.\-]\d[\s.\-]\d{5}[\s.\-]\d{3}[\s.\-]\d{7}[\s.\-]\d{2}"
        r"|\d{2}-\d{2}-\d{2}-\d{4}-\d-\d{5}-\d{3}-\d{7}-\d{2}"
        r"|\d{32}"
        r")\b(?![\d\-])"
    )

    # 2. CPF (formatado, semi-formatado ou 11 dígitos corridos)
    _CPF_CANDIDATE_RE = re.compile(
        r"(?<![\d.\-/])\b("
        r"\d{3}\s*[.,:\s]\s*\d{3}\s*[.,:\s]\s*\d{3}\s*[-./\s]\s*\d{2}"
        r"|\d{9}\s*[-/]\s*\d{2}"
        r"|\d{11}"
        r")\b(?![\d.\-/])"
    )

    # 3. RG (com rótulo explícito ou padrão XX.XXX.XXX-X)
    _RG_LABELED_RE = re.compile(
        r"\b(?:REGISTRO\s+GERAL|R\.?\s*G\.?|DOC\.?\s*IDENTIDADE)\s*[:.\-–—|]?\s*([0-9]{1,2}[.\s]?[0-9]{3}[.\s]?[0-9]{3}[-.\s]?[0-9Xx]|\d{7,10})\b"
    )
    _RG_FORMATTED_RE = re.compile(
        r"(?<![\d.\-/])\b(\d{1,2}\.\d{3}\.\d{3}-[\dXx])\b(?![\d.\-/])"
    )

    # 4. Outros identificadores oficiais
    _TITULO_RE = re.compile(
        r"(?:INSCRICAO|TITULO(?:\s*DE\s*ELEITOR)?)\s*[:.\-–—|]?\s*(\d{4}[.\s]?\d{4}[.\s]?\d{4})\b"
    )
    _CNS_RE = re.compile(r"\b([12789]\d{2}[.\s]?\d{4}[.\s]?\d{4}[.\s]?\d{4})\b")
    _RA_RE = re.compile(r"\b(?:RA|REGISTRO\s+DE\s+ALISTAMENTO)\s*[:.\-–—|]?\s*(\d{12}|\d{2}[.\s\-]\d{3}[.\s\-]\d{6}[.\s\-]\d)\b")
    _PASSPORT_RE = re.compile(r"\b(?:PASSAPORTE|PASSPORT)\s*[:.\-–—|/\s]*([A-Z]{2}\s?\d{6})\b")
    _MRZ_RE = re.compile(r"(?<![A-Z0-9<])([A-Z0-9<]{5,}<<[A-Z0-9<]{4,})(?![A-Z0-9<])")
    _CEP_RE = re.compile(r"(?<![\d\-])\b(\d{5}-\d{3}|\bCEP\s*[:.\-]?\s*\d{5}-?\d{3})\b(?![\d\-])")

    def extract_evidence(
        self,
        raw_text: str,
        hint_doc_type: Optional[str] = None,
        ocr_confidence: float = 1.0,
    ) -> DeterministicEvidence:
        norm = normalize_for_match(raw_text)
        detected_type, _ = classify_page_text(raw_text)
        doc_type = (hint_doc_type if hint_doc_type and hint_doc_type != "OUTROS" else detected_type) or "OUTROS"

        ev = DeterministicEvidence(doc_type=doc_type, ocr_confidence=ocr_confidence)

        # 1. Matrícula Civil de 32 dígitos (extraída primeiro para excluir seus trechos de RG/CPF)
        mat32_spans: List[Tuple[int, int]] = []
        for m in self._MATRICULA_32_RE.finditer(norm):
            if not ev.matricula_certidao_32:
                ev.matricula_certidao_32 = m.group(1).strip()
            mat32_spans.append(m.span())

        def _in_mat32(pos: int) -> bool:
            return any(a <= pos <= b for a, b in mat32_spans)

        # 2. CPFs validados matematicamente por Módulo 11
        seen_cpfs: Set[str] = set()
        for m in self._CPF_CANDIDATE_RE.finditer(norm):
            if _in_mat32(m.start()):
                continue
            cand = m.group(1)
            formatted = format_cpf(cand)
            if formatted and formatted not in seen_cpfs:
                # Evita capturar número de registro de CNH de 11 dígitos corridos sem pontuação
                # caso seja precedido imediatamente por "N REGISTRO" ou "HABILITACAO"
                prefix = norm[max(0, m.start() - 28):m.start()]
                is_bare_11 = bool(re.fullmatch(r"\d{11}", cand.strip()))
                if is_bare_11 and re.search(r"(?:REGISTRO|HABILITACAO|CNH|INSCRICAO)\s*[:.\-|]?\s*$", prefix):
                    continue
                seen_cpfs.add(formatted)
                ev.cpfs.append(formatted)

        cpf_digit_set = {re.sub(r"\D", "", c) for c in ev.cpfs}

        # 3. RGs (7 a 10 dígitos, nunca colidindo com matrícula de 32 dígitos nem com CPF)
        seen_rgs: Set[str] = set()
        for rx in (self._RG_LABELED_RE, self._RG_FORMATTED_RE):
            for m in rx.finditer(norm):
                if _in_mat32(m.start()):
                    continue
                rg_val = m.group(1).strip()
                rg_clean = re.sub(r"[^0-9X]", "", rg_val)
                if 7 <= len(rg_clean) <= 10 and rg_clean not in cpf_digit_set and rg_clean not in seen_rgs:
                    seen_rgs.add(rg_clean)
                    ev.rgs.append(rg_val)

        # Em CNH, o campo "4c DOC. IDENTIDADE / ÓRG. EMISSOR / UF" frequentemente traz o RG na linha de baixo
        # grudado ao órgão emissor (ex: "305803017DETRANRJ" ou "305803017 SSP RJ")
        if not ev.rgs and doc_type == "CNH":
            m_cnh_rg = re.search(
                r"DOC\.?\s*IDENTIDADE[^\n]*\n\s*(\d{7,10})(?=[A-Z\s/\-]|$)",
                norm,
            )
            if m_cnh_rg:
                rg_cnh = m_cnh_rg.group(1)
                if rg_cnh not in cpf_digit_set:
                    ev.rgs.append(rg_cnh)

        # 4. Datas (numéricas + por extenso) e atribuição por papel
        ev.dates = extract_all_dates_with_context(raw_text)
        for d in ev.dates:
            if d.role == "NASCIMENTO" and not ev.data_nascimento:
                ev.data_nascimento = d.date_str
            elif d.role == "OBITO" and not ev.data_obito:
                ev.data_obito = d.date_str
            elif d.role == "CASAMENTO" and not ev.data_casamento:
                ev.data_casamento = d.date_str
            elif d.role == "EMISSAO" and not ev.data_emissao:
                ev.data_emissao = d.date_str

        # Fallback para data de nascimento em documentos pessoais (RG/CNH/CIN/Título)
        # quando o rótulo "DATA DE NASCIMENTO" está na linha acima da data na tabela
        if not ev.data_nascimento and doc_type in ("RG", "CNH", "CIN", "TITULO_ELEITOR", "CARTAO_SUS", "NASCIMENTO"):
            dn_block = re.search(
                r"DATA\s*[,/\s]*(?:LOCAL\s+E\s+UF\s+)?DE\s+NASCIMENTO[^\n]*\n\s*(?:[^\n|]*\|\s*)?([0-3]\d/[01]\d/(?:19|20)\d{2})",
                norm,
            )
            if dn_block:
                ev.data_nascimento = dn_block.group(1)

        # 5. Nome do Titular e Filiação
        ev.nome_titular = self._extract_holder_name(raw_text, norm, doc_type)
        ev.nome_pais = self._extract_filiacao(raw_text, norm)

        # 6. Campos específicos (Título, CNS, RA, Passaporte, MRZ, Imóvel)
        m_tit = self._TITULO_RE.search(norm)
        if m_tit:
            ev.numero_titulo_eleitor = re.sub(r"\D", "", m_tit.group(1))
        m_zona = re.search(r"\bZONA\s*[:.\-|]?\s*(\d{1,4})\b", norm)
        if m_zona:
            ev.zona_eleitoral = m_zona.group(1)
        m_secao = re.search(r"\bSECAO\s*[:.\-|]?\s*(\d{1,4})\b", norm)
        if m_secao:
            ev.secao_eleitoral = m_secao.group(1)

        m_cns = self._CNS_RE.search(norm)
        if m_cns and not _in_mat32(m_cns.start()):
            cns_digits = re.sub(r"\D", "", m_cns.group(1))
            if len(cns_digits) == 15:
                ev.numero_cns = cns_digits

        m_ra = self._RA_RE.search(norm)
        if m_ra:
            ev.numero_ra_militar = re.sub(r"\D", "", m_ra.group(1))

        m_pass = self._PASSPORT_RE.search(norm)
        if m_pass:
            ev.numero_passaporte = re.sub(r"\s+", "", m_pass.group(1))

        mrz_matches = [m.group(1) for m in self._MRZ_RE.finditer(norm)]
        if mrz_matches:
            ev.codigo_mrz = "\n".join(mrz_matches)

        # Dados de Imóvel (IPTU / Escritura / Certidão de Imóvel)
        m_cep = self._CEP_RE.search(norm)
        if m_cep:
            cep_d = re.sub(r"\D", "", m_cep.group(1))
            if len(cep_d) == 8:
                ev.cep_imovel = f"{cep_d[:5]}-{cep_d[5:]}"

        m_insc = re.search(
            r"\b(?:INSCRICAO\s+MUNICIPAL|INSCRICAO\s+IMOBILIARIA|CADASTRO\s+IMOBILIARIO|SQL)\s*[:.\-º°|]?\s*([0-9.\-/]{5,22})\b",
            norm,
        )
        if m_insc:
            ev.inscricao_municipal = m_insc.group(1).strip(" .-")

        m_cl = re.search(
            r"\b(?:C\.?\s*L\.?|COD(?:IGO)?\s*(?:DO\s+)?LOGRADOURO)\s*[:.\-|]?\s*(\d{2,8}(?:[\-./]\d{1,3})?)\b",
            norm,
        )
        if m_cl:
            ev.codigo_logradouro = m_cl.group(1).strip()

        m_mat_imovel = re.search(
            r"\bMATRICULA\s*(?:N[º°O.]?|NUMERO)?\s*[:.\-|]?\s*(\d{1,3}(?:\.\d{3})*|\d{2,9})\b",
            norm,
        )
        if m_mat_imovel and not _in_mat32(m_mat_imovel.start()):
            ev.matricula_imovel = m_mat_imovel.group(1).strip()

        m_end = re.search(
            r"\b(?:ENDERECO(?:\s+DO\s+IMOVEL)?|LOGRADOURO|SITUADO\s+N[AO]|LOCALIZADO\s+N[AO])\s*[:.\-|]?\s*([^\n|]{10,120})",
            raw_text,
            re.IGNORECASE,
        )
        if m_end:
            ev.endereco_imovel = " ".join(m_end.group(1).upper().split())

        m_cart = re.search(
            r"\b(\d+[º°O]?\s*(?:OFICIO|TABELIONATO|CARTORIO|REGISTRO\s+CIVIL|REGISTRO\s+DE\s+IMOVEIS)[^\n|]{0,70})",
            raw_text,
            re.IGNORECASE,
        )
        if m_cart:
            ev.cartorio = " ".join(m_cart.group(1).upper().split())

        return ev

    def _extract_holder_name(self, raw_text: str, norm_text: str, doc_type: str) -> Optional[str]:
        """
        Extrai o nome completo do titular preservando acentuação do texto original.
        Suporta tanto rótulo na mesma linha ('NOME: JOÃO...') quanto rótulo na linha superior
        de tabelas de RG, CNH, Certidão e Título de Eleitor ('NOME E SOBRENOME\nJOÃO...').
        """
        raw_lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
        norm_lines = [normalize_for_match(ln) for ln in raw_lines]

        label_regex = re.compile(
            r"(?:^|\|\s*)(?:[\dA-Z\s]{1,8})?\b(?:NOME\s+E\s+SOBRENOME|NOME\s+COMPLETO|NOME\s+DO\s+ELEITOR|NOME\s+CIVIL|NOME)\b[\s\-:.\–—]*(.*)$"
        )

        for idx, n_line in enumerate(norm_lines):
            m = label_regex.search(n_line)
            if not m:
                continue

            # 1. Tenta na mesma linha logo após o rótulo (ex: "NOME: PEDRO HENRIQUE...")
            raw_line = raw_lines[idx]
            # Localiza a posição equivalente na linha original
            same_line_after = re.split(
                r"\b(?:NOME\s+E\s+SOBRENOME|NOME\s+COMPLETO|NOME\s+DO\s+ELEITOR|NOME\s+CIVIL|NOME)\b\s*[:.\-–—]?\s*",
                raw_line,
                maxsplit=1,
                flags=re.IGNORECASE,
            )
            if len(same_line_after) > 1:
                cand_same = clean_person_name(same_line_after[1])
                if is_valid_person_name(cand_same):
                    return cand_same

            # 2. Tenta na linha imediatamente abaixo (padrão de RG do DETRAN, CNH, Certidão TJERJ e Título)
            for next_idx in range(idx + 1, min(len(raw_lines), idx + 3)):
                for col_part in raw_lines[next_idx].split("|"):
                    cand_next = clean_person_name(col_part)
                    if is_valid_person_name(cand_next):
                        return cand_next

        return None

    def _extract_filiacao(self, raw_text: str, norm_text: str) -> List[str]:
        """
        Extrai os nomes dos pais (filiação) em documentos tabulares (linhas abaixo de FILIAÇÃO)
        ou narrativos ('filho de X e de Y').
        """
        parents: List[str] = []
        raw_lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
        norm_lines = [normalize_for_match(ln) for ln in raw_lines]

        # 1. Padrão narrativo inline ("filho(a) de JOÃO ... e de MARIA ...")
        inline_re = re.compile(
            r"\b(?:FILH[OA]\s+DE|SENDO\s+PAI|SENDO\s+MAE)\s*[:.\-]?\s*([A-Z\u00C0-\u00FF][A-Z\u00C0-\u00FF'\-\s]{5,80})",
            re.IGNORECASE,
        )
        for m in inline_re.finditer(raw_text):
            chunk = m.group(1).split(",")[0].split(";")[0].split("\n")[0]
            # Divide caso tenha " E DE " ou " E " ligando dois nomes completos
            sub_parts = re.split(r"\s+E\s+DE\s+|\s+E\s+(?=[A-Z\u00C0-\u00FF]{3,}\s+[A-Z\u00C0-\u00FF]{3,})", chunk, flags=re.IGNORECASE)
            for sp in sub_parts:
                cleaned = clean_person_name(sp)
                if is_valid_person_name(cleaned) and cleaned not in parents:
                    parents.append(cleaned)

        if parents:
            return parents[:2]

        # 2. Padrão tabular multilinhas (abaixo ou ao lado do cabeçalho FILIAÇÃO)
        for idx, n_line in enumerate(norm_lines):
            if re.search(r"\b(?:FILIACAO|NOME\s+DOS\s+PAIS)\b", n_line):
                # Em CNHs novas, a linha pode vir como: "9678887797 | BRASILEIRO HELCIO PEREIRA MACEDO FILIAÇÃO"
                cleaned_same_line = re.sub(
                    r"\b(?:FILIACAO|NOME\s+DOS\s+PAIS|BRASILEIR[OA]|NACIONALIDADE)\b",
                    "|",
                    raw_lines[idx],
                    flags=re.IGNORECASE,
                )
                for part in cleaned_same_line.split("|"):
                    cand = clean_person_name(part)
                    if is_valid_person_name(cand) and cand not in parents:
                        parents.append(cand)

                # Inspeciona até 4 linhas abaixo do cabeçalho FILIAÇÃO
                for next_idx in range(idx + 1, min(len(raw_lines), idx + 5)):
                    if re.search(r"\b(?:DATA\s+NASC|DATA\s+DE\s+NASC|ASSINATURA\s+DO\s+PORTADOR|ASSINATURA\s+DO\s+TITULAR|OBSERVAC)\b", norm_lines[next_idx]):
                        break
                    for col in raw_lines[next_idx].split("|"):
                        cand = clean_person_name(col)
                        if is_valid_person_name(cand) and cand not in parents:
                            parents.append(cand)
                            if len(parents) >= 2:
                                return parents[:2]
                break

        return parents[:2]

    # ──────────────────────────────────────────────────────────────────
    # Gatekeeper: Validação Estrita por Tipo de Documento
    # ──────────────────────────────────────────────────────────────────

    def evaluate_gatekeeper(
        self,
        raw_text: str,
        evidence: DeterministicEvidence,
    ) -> Tuple[bool, Optional[ExtractedDocument], str]:
        """
        Decide se o documento pode usar o atalho determinístico (`needs_llm=False`)
        ou se deve obrigatoriamente passar pelo Agente 4 (`needs_llm=True`).

        Retorna `(needs_llm, extracted_document_if_resolved, reason)`.
        """
        dtype = evidence.doc_type
        norm = normalize_for_match(raw_text)

        # Regra Fail-Safe 1: Qualquer tipo fora dos 7 tipos fechados VAI SEMPRE para o LLM
        if dtype not in CLOSED_STRUCTURE_TYPES:
            return True, None, f"Tipo '{dtype}' pertence ao Grupo B (prosa/múltiplas partes/layout variável -> exige LLM)."

        # Regra Fail-Safe 2: Confiança média do OCR abaixo do limiar de segurança (0.88)
        if evidence.ocr_confidence < 0.88:
            return True, None, f"Confiança do OCR ({evidence.ocr_confidence:.2f}) abaixo do limiar estrito de 0.88."

        # Regra Fail-Safe 3: Mais de 1 CPF diferente no mesmo documento fechado indica ambiguidade
        if len(evidence.cpfs) > 1:
            return True, None, f"Múltiplos CPFs detectados ({len(evidence.cpfs)}) em documento individual."

        cpf_single = evidence.cpfs[0] if len(evidence.cpfs) == 1 else None

        # Checklist específico para cada um dos 7 tipos fechados:
        if dtype == "CPF":
            if cpf_single and evidence.nome_titular:
                doc = CPFDocument(
                    tipo="CPF",
                    pessoa=Person(
                        nome_completo=evidence.nome_titular,
                        cpf=cpf_single,
                        data_nascimento=evidence.data_nascimento,
                    ),
                )
                return False, ExtractedDocument(documento=doc, confianca=98, observacoes="EXTRAÇÃO DETERMINÍSTICA VALIDADA (MÓDULO 11)"), "CPF completo."
            return True, None, "Checklist de CPF incompleto (faltou CPF válido ou Nome)."

        if dtype == "CNH":
            if cpf_single and evidence.nome_titular and evidence.data_nascimento:
                doc = CNHDocument(
                    tipo="CNH",
                    pessoa=Person(
                        nome_completo=evidence.nome_titular,
                        cpf=cpf_single,
                        rg=evidence.rgs[0] if evidence.rgs else None,
                        data_nascimento=evidence.data_nascimento,
                        nome_pais=evidence.nome_pais or None,
                    ),
                )
                return False, ExtractedDocument(documento=doc, confianca=97, observacoes="EXTRAÇÃO DETERMINÍSTICA VALIDADA"), "CNH completa."
            return True, None, "Checklist de CNH incompleto (exige Nome, CPF Módulo 11 e Data de Nascimento)."

        if dtype == "RG":
            has_filiacao_label = "FILIACAO" in norm
            has_cpf_label = any(lbl in norm for lbl in ("CPF", "C.P.F"))
            rg_single = evidence.rgs[0] if len(evidence.rgs) == 1 else None

            if not (rg_single and evidence.nome_titular and evidence.data_nascimento):
                return True, None, "Checklist de RG incompleto (exige RG único, Nome e Data de Nascimento)."
            if has_cpf_label and not cpf_single:
                return True, None, "Rótulo CPF presente no RG mas número não pôde ser validado deterministicamente."
            if has_filiacao_label and not evidence.nome_pais:
                return True, None, "Rótulo FILIAÇÃO presente no RG mas nomes dos pais não foram capturados."

            doc = IdentityDocument(
                tipo="RG",
                pessoa=Person(
                    nome_completo=evidence.nome_titular,
                    cpf=cpf_single,
                    rg=rg_single,
                    data_nascimento=evidence.data_nascimento,
                    nome_pais=evidence.nome_pais or None,
                ),
                data_emissao=evidence.data_emissao,
            )
            return False, ExtractedDocument(documento=doc, confianca=96, observacoes="EXTRAÇÃO DETERMINÍSTICA VALIDADA"), "RG completo."

        if dtype == "CIN":
            if cpf_single and evidence.nome_titular and evidence.data_nascimento:
                doc = CINDocument(
                    tipo="CIN",
                    pessoa=Person(
                        nome_completo=evidence.nome_titular,
                        cpf=cpf_single,
                        rg=evidence.rgs[0] if evidence.rgs else None,
                        data_nascimento=evidence.data_nascimento,
                        nome_pais=evidence.nome_pais or None,
                    ),
                    data_emissao=evidence.data_emissao,
                    codigo_mrz=evidence.codigo_mrz,
                )
                return False, ExtractedDocument(documento=doc, confianca=97, observacoes="EXTRAÇÃO DETERMINÍSTICA VALIDADA"), "CIN completa."
            return True, None, "Checklist de CIN incompleto."

        if dtype == "TITULO_ELEITOR":
            if evidence.numero_titulo_eleitor and evidence.nome_titular and evidence.data_nascimento and evidence.zona_eleitoral and evidence.secao_eleitoral:
                doc = TituloEleitorDocument(
                    tipo="TITULO_ELEITOR",
                    pessoa=Person(
                        nome_completo=evidence.nome_titular,
                        cpf=cpf_single,
                        data_nascimento=evidence.data_nascimento,
                        nome_pais=evidence.nome_pais or None,
                    ),
                    numero_titulo=evidence.numero_titulo_eleitor,
                    zona=evidence.zona_eleitoral,
                    secao=evidence.secao_eleitoral,
                    data_emissao=evidence.data_emissao,
                )
                return False, ExtractedDocument(documento=doc, confianca=96, observacoes="EXTRAÇÃO DETERMINÍSTICA VALIDADA"), "Título Eleitoral completo."
            return True, None, "Checklist de Título de Eleitor incompleto."

        if dtype == "CARTAO_SUS":
            if evidence.numero_cns and evidence.nome_titular and evidence.data_nascimento:
                doc = SUSDocument(
                    tipo="CARTAO_SUS",
                    pessoa=Person(
                        nome_completo=evidence.nome_titular,
                        cpf=cpf_single,
                        data_nascimento=evidence.data_nascimento,
                    ),
                    numero_cns=evidence.numero_cns,
                )
                return False, ExtractedDocument(documento=doc, confianca=96, observacoes="EXTRAÇÃO DETERMINÍSTICA VALIDADA"), "Cartão SUS completo."
            return True, None, "Checklist de Cartão do SUS incompleto."

        if dtype == "IPTU":
            if evidence.inscricao_municipal and evidence.endereco_imovel and evidence.cep_imovel:
                imovel = PropertyInfo(
                    inscricao_municipal=evidence.inscricao_municipal,
                    codigo_logradouro=evidence.codigo_logradouro,
                    matricula_imovel=evidence.matricula_imovel,
                    endereco_completo=evidence.endereco_imovel,
                    cep=evidence.cep_imovel,
                )
                doc = IPTUDocument(
                    tipo="IPTU",
                    imovel=imovel,
                )
                return False, ExtractedDocument(documento=doc, confianca=96, observacoes="EXTRAÇÃO DETERMINÍSTICA VALIDADA"), "IPTU completo."
            return True, None, "Checklist de IPTU incompleto (exige Inscrição Municipal, Endereço e CEP)."

        # Qualquer caso residual vai para o LLM
        return True, None, "Roteamento padrão para o Agente 4 (Ollama)."

    def build_fallback_document_from_evidence(
        self, evidence: DeterministicEvidence
    ) -> ExtractedDocument:
        """
        Constrói um ExtractedDocument resiliente a partir das evidências determinísticas
        caso o servidor Ollama esteja offline e o usuário esteja operando em modo somente-regras.
        """
        person = Person(
            nome_completo=evidence.nome_titular,
            cpf=evidence.cpfs[0] if evidence.cpfs else None,
            rg=evidence.rgs[0] if evidence.rgs else None,
            data_nascimento=evidence.data_nascimento,
            nome_pais=evidence.nome_pais or None,
            data_obito=evidence.data_obito,
        )
        imovel = None
        if any((evidence.inscricao_municipal, evidence.codigo_logradouro, evidence.matricula_imovel, evidence.endereco_imovel, evidence.cep_imovel)):
            imovel = PropertyInfo(
                inscricao_municipal=evidence.inscricao_municipal,
                codigo_logradouro=evidence.codigo_logradouro,
                matricula_imovel=evidence.matricula_imovel,
                endereco_completo=evidence.endereco_imovel,
                cep=evidence.cep_imovel,
            )

        extra_dict: Dict[str, Any] = {}
        if imovel:
            extra_dict["imovel"] = imovel.model_dump(exclude_none=True)
        if evidence.cartorio:
            extra_dict["cartorio"] = evidence.cartorio
        if evidence.matricula_certidao_32:
            extra_dict["matricula"] = evidence.matricula_certidao_32

        generic = GenericDocument(
            tipo=evidence.doc_type,
            titulo=f"DOCUMENTO {evidence.doc_type}",
            pessoa=person,
            imoveis_citados=[imovel] if imovel else [],
            **extra_dict,
        )
        return ExtractedDocument(
            documento=generic,
            confianca=int(evidence.ocr_confidence * 85),
            observacoes="EXTRAÍDO PELO AGENTE DETERMINÍSTICO LOCAL",
        )
