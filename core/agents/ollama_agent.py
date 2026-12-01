"""
DocFiller v2.0 — Agente 4: Cliente Ollama Local com JSON Schema Estrito
=======================================================================

Conecta-se exclusivamente ao backend local do Ollama (`http://127.0.0.1:11434`),
permitindo transição transparente entre GPU (RTX 2060 12 GB — CUDA) e CPU
(Ryzen 5 7600X — AVX-512 + 32 GB RAM) sem alterar código.

Características técnicas:
1. Structured Outputs via parâmetro nativo `format` do Ollama usando schemas
   Pydantic PLANOS (sem `anyOf` / `Union` polimórficos) para evitar engasgos
   no compilador de gramática GBNF.
2. `"think": False` enviado automaticamente para modelos da família Qwen 3 (`qwen3:*`).
3. `timeout=(10, 180)` para absorver carregamento frio (cold-start) e prefill na CPU.
4. Diagnóstico real de hardware CPU vs. GPU consultando `size_vram > 0` em `GET /api/ps`.
5. Suporte nativo ao merge de chunks semânticos/cronológicos (`chunker.py`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Type

import requests
from pydantic import BaseModel, Field

from core.models_gemini import (
    ExtractedDocument,
    Person,
    PropertyInfo,
    IdentityDocument,
    CNHDocument,
    CTPSDocument,
    CPFDocument,
    MarriageCertificate,
    BirthCertificate,
    DeathCertificate,
    PurchaseDeed,
    IPTUDocument,
    PropertyCertificate,
    TituloEleitorDocument,
    IdentidadeMilitarFuncionalDocument,
    CertificadoEscolarDocument,
    CINDocument,
    PassportDocument,
    ProfessionalOrderDocument,
    MilitaryReservistDocument,
    SUSDocument,
    StudentCardDocument,
    GenericDocument,
)
from .chunker import TextChunk, chunk_document
from .deterministic_agent import DeterministicEvidence


# ──────────────────────────────────────────────────────────────────
# Schemas Pydantic PLANOS para o compilador GBNF do Ollama (`format`)
# Evitam `Optional` (anyOf: [string, null]) para máxima estabilidade.
# Campos vazios retornam "" e são convertidos para None em Python.
# ──────────────────────────────────────────────────────────────────

class FlatPerson(BaseModel):
    nome_completo: str = Field(default="", description="Nome completo em MAIÚSCULAS ou vazio se ausente")
    cpf: str = Field(default="", description="CPF no formato XXX.XXX.XXX-XX ou vazio")
    rg: str = Field(default="", description="Número do RG (7 a 10 dígitos, nunca matrícula de 32 dígitos) ou vazio")
    data_nascimento: str = Field(default="", description="Data de nascimento DD/MM/AAAA ou vazio")
    nome_pais: List[str] = Field(default_factory=list, description="Lista com nome do pai e da mãe")
    data_obito: str = Field(default="", description="Data de óbito DD/MM/AAAA apenas se falecido, senão vazio")


class FlatProperty(BaseModel):
    endereco_completo: str = Field(default="", description="Endereço completo do imóvel com número e complementos")
    inscricao_municipal: str = Field(default="", description="Inscrição municipal / IPTU ou vazio")
    codigo_logradouro: str = Field(default="", description="CL / Código do Logradouro na prefeitura (não confundir com matrícula RGI) ou vazio")
    matricula_imovel: str = Field(default="", description="Número da matrícula do imóvel no RGI ou vazio")
    cep: str = Field(default="", description="CEP no formato XXXXX-XXX ou vazio")


class SinglePersonDocSchema(BaseModel):
    pessoa: FlatPerson = Field(default_factory=FlatPerson)
    cartorio: str = Field(default="", description="Nome do cartório se houver")
    matricula: str = Field(default="", description="Matrícula da certidão se houver")
    orgao_emissor: str = Field(default="", description="Órgão emissor ou conselho se houver")
    numero_documento: str = Field(default="", description="Número específico do documento (título, CNS, passaporte, registro, RA)")
    data_emissao: str = Field(default="", description="Data de emissão DD/MM/AAAA se houver")


class MarriageDocSchema(BaseModel):
    conjuges: List[FlatPerson] = Field(default_factory=list, description="Lista com os dois cônjuges (nubentes) e seus respectivos dados e pais")
    data_casamento: str = Field(default="", description="Data da celebração do casamento DD/MM/AAAA")
    regime_bens: str = Field(default="", description="Regime de bens (ex: COMUNHÃO PARCIAL DE BENS)")
    cartorio: str = Field(default="", description="Nome do cartório")
    matricula: str = Field(default="", description="Matrícula da certidão de casamento")


class DeedPartiesSchema(BaseModel):
    compradores: List[FlatPerson] = Field(default_factory=list, description="Outorgados compradores (quem está comprando o imóvel)")
    vendedores: List[FlatPerson] = Field(default_factory=list, description="Outorgantes vendedores (quem está vendendo o imóvel)")


class DeedPropertySchema(BaseModel):
    imovel: FlatProperty = Field(default_factory=FlatProperty)
    cartorio: str = Field(default="", description="Tabelionato de Notas onde a escritura foi lavrada")


class DeedFullSchema(BaseModel):
    compradores: List[FlatPerson] = Field(default_factory=list, description="Outorgados compradores")
    vendedores: List[FlatPerson] = Field(default_factory=list, description="Outorgantes vendedores")
    imovel: FlatProperty = Field(default_factory=FlatProperty)
    cartorio: str = Field(default="", description="Tabelionato de Notas")


class PropertyCertOpeningSchema(BaseModel):
    imovel: FlatProperty = Field(default_factory=FlatProperty)
    cartorio: str = Field(default="", description="Cartório de Registro de Imóveis")
    matricula: str = Field(default="", description="Número da matrícula do imóvel")


class PropertyCertActsSchema(BaseModel):
    proprietarios_atuais: List[FlatPerson] = Field(default_factory=list, description="Proprietários ATUAIS conforme os últimos registros (R-X) da matrícula")
    onus_gravacoes: str = Field(default="", description="Resumo dos ônus, hipotecas ou gravames ainda ativos (ou NADA CONSTA)")


class PropertyCertFullSchema(BaseModel):
    imovel: FlatProperty = Field(default_factory=FlatProperty)
    proprietarios_atuais: List[FlatPerson] = Field(default_factory=list, description="Proprietários ATUAIS conforme o final da cadeia cronológica")
    onus_gravacoes: str = Field(default="", description="Resumo dos ônus ativos")
    cartorio: str = Field(default="", description="Cartório de Registro de Imóveis")
    matricula: str = Field(default="", description="Número da matrícula do imóvel")


class IPTUDocSchema(BaseModel):
    imovel: FlatProperty = Field(default_factory=FlatProperty)
    contribuinte: FlatPerson = Field(default_factory=FlatPerson)


# ──────────────────────────────────────────────────────────────────
# Diagnóstico de Conexão e Hardware (CPU vs. GPU via /api/ps)
# ──────────────────────────────────────────────────────────────────

@dataclass
class OllamaStatusInfo:
    online: bool
    installed_models: List[str]
    running_model: Optional[str] = None
    using_gpu: bool = False
    vram_gb: float = 0.0
    total_size_gb: float = 0.0
    vram_percent: float = 0.0
    error_message: str = ""


def check_ollama_status(
    base_url: str = "http://127.0.0.1:11434",
    target_model: str = "",
    warm_up: bool = False,
) -> OllamaStatusInfo:
    """
    Verifica se o servidor Ollama está ativo, lista os modelos instalados (`/api/tags`)
    e inspeciona `/api/ps` (com `size_vram > 0`) para identificar se a inferência está
    rodando em GPU (CUDA — RTX 2060) ou CPU (RAM — Ryzen AVX-512).
    """
    base = base_url.rstrip("/")
    try:
        tags_resp = requests.get(f"{base}/api/tags", timeout=(4, 10))
        tags_resp.raise_for_status()
        tags_data = tags_resp.json()
        installed = [m.get("name", "") for m in tags_data.get("models", []) if m.get("name")]
    except Exception as e:
        return OllamaStatusInfo(
            online=False,
            installed_models=[],
            error_message=f"Não foi possível conectar ao Ollama em {base}: {e}",
        )

    def _read_ps() -> List[dict]:
        try:
            ps_resp = requests.get(f"{base}/api/ps", timeout=(4, 10))
            if ps_resp.status_code == 200:
                return ps_resp.json().get("models", [])
        except Exception:
            pass
        return []

    running_models = _read_ps()

    # Se solicitado aquecimento e o modelo desejado ainda não está carregado em memória,
    # envia um prompt mínimo de 1 token para que o Ollama aloque VRAM/RAM e reporte em /api/ps
    if warm_up and target_model and not running_models:
        model_to_warm = target_model
        if model_to_warm not in installed and installed:
            model_to_warm = installed[0]
        if model_to_warm:
            try:
                warm_payload: Dict[str, Any] = {
                    "model": model_to_warm,
                    "messages": [{"role": "user", "content": "OK"}],
                    "stream": False,
                    "keep_alive": "10m",
                    "options": {"num_predict": 1},
                }
                if "qwen3" in model_to_warm.lower():
                    warm_payload["think"] = False
                requests.post(f"{base}/api/chat", json=warm_payload, timeout=(10, 90))
                running_models = _read_ps()
            except Exception:
                pass

    if running_models:
        active = running_models[0]
        if target_model:
            for rm in running_models:
                if rm.get("name") == target_model:
                    active = rm
                    break
        size_bytes = float(active.get("size", 0) or 0)
        vram_bytes = float(active.get("size_vram", 0) or 0)
        size_gb = round(size_bytes / (1024 ** 3), 2)
        vram_gb = round(vram_bytes / (1024 ** 3), 2)
        vram_pct = round((vram_bytes / size_bytes) * 100.0, 1) if size_bytes > 0 else 0.0
        return OllamaStatusInfo(
            online=True,
            installed_models=installed,
            running_model=active.get("name"),
            using_gpu=vram_bytes > 0,
            vram_gb=vram_gb,
            total_size_gb=size_gb,
            vram_percent=vram_pct,
        )

    return OllamaStatusInfo(
        online=True,
        installed_models=installed,
        running_model=None,
        using_gpu=False,
    )


# ──────────────────────────────────────────────────────────────────
# Agente 4: Extrator Cognitivo Local via Ollama
# ──────────────────────────────────────────────────────────────────

def _clean_opt(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = " ".join(str(val).upper().split()).strip()
    if not s or s in ("NULL", "NONE", "N/A", "NÃO INFORMADO", "NAO INFORMADO", "-"):
        return None
    return s


def _flat_to_person(fp: FlatPerson) -> Optional[Person]:
    nome = _clean_opt(fp.nome_completo)
    cpf = _clean_opt(fp.cpf)
    rg = _clean_opt(fp.rg)
    dn = _clean_opt(fp.data_nascimento)
    ob = _clean_opt(fp.data_obito)
    pais = [_clean_opt(p) for p in (fp.nome_pais or [])]
    pais_clean = [p for p in pais if p]
    if not any((nome, cpf, rg, dn, ob, pais_clean)):
        return None
    return Person(
        nome_completo=nome,
        cpf=cpf,
        rg=rg,
        data_nascimento=dn,
        nome_pais=pais_clean or None,
        data_obito=ob,
    )


def _flat_to_property(fp: FlatProperty) -> PropertyInfo:
    return PropertyInfo(
        endereco_completo=_clean_opt(fp.endereco_completo),
        inscricao_municipal=_clean_opt(fp.inscricao_municipal),
        codigo_logradouro=_clean_opt(fp.codigo_logradouro),
        matricula_imovel=_clean_opt(fp.matricula_imovel),
        cep=_clean_opt(fp.cep),
    )


def _merge_person_lists(existing: List[Person], incoming: List[Person]) -> List[Person]:
    """Mescla listas de pessoas evitando duplicatas pelo CPF ou Nome Completo."""
    result = list(existing)
    for p in incoming:
        p_cpf = re.sub(r"\D", "", p.cpf or "")
        p_name = (p.nome_completo or "").strip().upper()
        matched = None
        for cur in result:
            cur_cpf = re.sub(r"\D", "", cur.cpf or "")
            cur_name = (cur.nome_completo or "").strip().upper()
            if (p_cpf and cur_cpf and p_cpf == cur_cpf) or (p_name and cur_name and p_name == cur_name):
                matched = cur
                break
        if matched:
            if not matched.cpf and p.cpf:
                matched.cpf = p.cpf
            if not matched.rg and p.rg:
                matched.rg = p.rg
            if not matched.data_nascimento and p.data_nascimento:
                matched.data_nascimento = p.data_nascimento
            if not matched.data_obito and p.data_obito:
                matched.data_obito = p.data_obito
            if not matched.nome_pais and p.nome_pais:
                matched.nome_pais = p.nome_pais
        else:
            result.append(p)
    return result


def build_ollama_strict_schema(schema_cls: Type[BaseModel]) -> Dict[str, Any]:
    """
    Converte um modelo Pydantic plano em um JSON Schema 100% inline e estrito
    para o compilador GBNF do Ollama:
    - Remove `$defs` e resolve todos os `$ref` inline
    - Define `required` com todas as propriedades de cada objeto (impedindo o modelo de omitir chaves)
    - Define `additionalProperties: False` e remove metadados redundantes (`title`, `default`)
    """
    raw = schema_cls.model_json_schema()
    defs = raw.pop("$defs", {})

    def _inline(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            ref_name = node["$ref"].split("/")[-1]
            return _inline(dict(defs[ref_name]))

        cleaned: Dict[str, Any] = {}
        for k, v in node.items():
            if k in ("title", "default"):
                continue
            if k == "properties" and isinstance(v, dict):
                cleaned["properties"] = {pk: _inline(pv) for pk, pv in v.items()}
            elif k == "items":
                cleaned["items"] = _inline(v)
            else:
                cleaned[k] = v

        if cleaned.get("type") == "object" and "properties" in cleaned:
            cleaned["required"] = list(cleaned["properties"].keys())
            cleaned["additionalProperties"] = False
        return cleaned

    return _inline(raw)


class OllamaLLMAgent:
    """
    Agente 4: Executa extração jurídica estruturada usando Ollama local
    com JSON Schema nativo (`format`) e suporte a chunking semântico/cronológico.
    """

    SYSTEM_PROMPT = (
        "Você é um especialista em extração de dados de documentos jurídicos e civis brasileiros.\n"
        "REGRAS OBRIGATÓRIAS:\n"
        "1. Retorne TODOS os valores de texto em LETRAS MAIÚSCULAS.\n"
        "2. Se um campo não constar no texto fornecido, retorne string vazia \"\" (ou lista vazia []). NUNCA invente dados.\n"
        "3. Use rigorosamente as [EVIDÊNCIAS PRÉ-VALIDADAS] (CPFs validados por Módulo 11, datas já convertidas para DD/MM/AAAA, CEPs) "
        "quando corresponderem à pessoa ou imóvel descrito no trecho.\n"
        "4. Nunca confunda matrícula de certidão (32 dígitos) com número de RG (7 a 10 dígitos).\n"
        "5. Em Certidão de Óbito, extraia em 'pessoa' os dados do FALECIDO (nunca do declarante ou médico).\n"
        "6. Em Escritura de Compra e Venda, separe com atenção OUTORGANTES VENDEDORES ('vendedores') de OUTORGADOS COMPRADORES ('compradores').\n"
        "7. Em Certidão de Casamento, preencha os dois cônjuges (nubentes) em 'conjuges', associando corretamente a filiação e CPF de cada um.\n"
        "8. Em Matrícula de Imóvel (Certidão de Ônus/Inteiro Teor), os proprietários atuais são os adquirentes dos ÚLTIMOS registros (R-X), não o proprietário histórico da abertura."
    )

    def __init__(
        self,
        model_name: str = "qwen2.5:7b-instruct",
        base_url: str = "http://127.0.0.1:11434",
        timeout_read: int = 180,
        num_ctx: int = 4096,
    ):
        self.model_name = model_name
        self.base_url = base_url.rstrip("/")
        self.timeout_read = timeout_read
        self.num_ctx = num_ctx

    def _call_ollama_structured(
        self,
        user_prompt: str,
        schema_cls: Type[BaseModel],
    ) -> BaseModel:
        """Executa uma chamada ao `/api/chat` do Ollama travada pelo JSON Schema estrito (inline + required)."""
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": self.SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "format": build_ollama_strict_schema(schema_cls),
            "stream": False,
            "options": {
                "temperature": 0.0,
                "num_ctx": self.num_ctx,
                "num_predict": 1024,
            },
        }

        # Desativa modo thinking em modelos da família Qwen 3 para evitar latência extra
        # e conflitos com num_ctx ou com o compilador de gramática JSON
        if "qwen3" in self.model_name.lower():
            payload["think"] = False

        resp = requests.post(
            f"{self.base_url}/api/chat",
            json=payload,
            timeout=(10, self.timeout_read),
        )
        if resp.status_code != 200:
            raise RuntimeError(
                f"Ollama retornou HTTP {resp.status_code} para o modelo '{self.model_name}': {resp.text[:300]}"
            )

        data = resp.json()
        content = data.get("message", {}).get("content", "")
        if not content or not content.strip():
            raise ValueError("Ollama retornou uma resposta JSON vazia.")

        parsed_json = json.loads(content)
        return schema_cls(**parsed_json)

    def extract_document(
        self,
        raw_text: str,
        evidence: DeterministicEvidence,
        progress_cb=None,
    ) -> ExtractedDocument:
        """
        Extrai os dados completos do documento, fatiando em chunks quando longo
        e fundindo os resultados em um `ExtractedDocument` tipado.
        """
        dtype = evidence.doc_type
        anchors_block = evidence.to_anchors_prompt_block()
        chunks = chunk_document(raw_text, dtype)

        # 1. Caso especial: ESCRITURA
        if dtype == "ESCRITURA":
            return self._extract_deed(chunks, anchors_block, evidence, progress_cb)

        # 2. Caso especial: CERTIDAO_IMOVEL (Matrícula / Ônus Reais — cronológica)
        if dtype == "CERTIDAO_IMOVEL":
            return self._extract_property_cert(chunks, anchors_block, evidence, progress_cb)

        # 3. Caso especial: CASAMENTO
        if dtype == "CASAMENTO":
            return self._extract_marriage(chunks, anchors_block, evidence, progress_cb)

        # 4. Caso especial: IPTU
        if dtype == "IPTU":
            return self._extract_iptu(chunks, anchors_block, evidence, progress_cb)

        # 5. Demais documentos de titular único (RG, CNH, CIN, NASCIMENTO, OBITO, TITULO, PASSAPORTE, etc.)
        return self._extract_single_person_doc(dtype, chunks, anchors_block, evidence, progress_cb)

    def _extract_deed(
        self,
        chunks: List[TextChunk],
        anchors_block: str,
        evidence: DeterministicEvidence,
        progress_cb=None,
    ) -> ExtractedDocument:
        compradores: List[Person] = []
        vendedores: List[Person] = []
        imovel = PropertyInfo()
        cartorio: Optional[str] = evidence.cartorio

        for ch in chunks:
            if progress_cb:
                progress_cb(f"Agente Ollama ({self.model_name}): analisando escritura (bloco {ch.index} de {ch.total})")

            if ch.role == "DEED_PARTIES":
                prompt = (
                    f"{anchors_block}\n\n"
                    "TAREFA: Extraia APENAS os OUTORGADOS COMPRADORES e os OUTORGANTES VENDEDORES do trecho abaixo.\n\n"
                    f"TRECHO DA ESCRITURA:\n{ch.text}"
                )
                res: DeedPartiesSchema = self._call_ollama_structured(prompt, DeedPartiesSchema)
                compradores = _merge_person_lists(compradores, [p for fp in res.compradores if (p := _flat_to_person(fp))])
                vendedores = _merge_person_lists(vendedores, [p for fp in res.vendedores if (p := _flat_to_person(fp))])

            elif ch.role == "DEED_PROPERTY":
                prompt = (
                    f"{anchors_block}\n\n"
                    "TAREFA: Extraia os dados do IMÓVEL (endereço completo, inscrição municipal, matrícula, CEP) e o cartório.\n\n"
                    f"TRECHO DA ESCRITURA:\n{ch.text}"
                )
                res_p: DeedPropertySchema = self._call_ollama_structured(prompt, DeedPropertySchema)
                imovel = self._merge_property(imovel, _flat_to_property(res_p.imovel))
                cartorio = _clean_opt(res_p.cartorio) or cartorio

            else:
                prompt = (
                    f"{anchors_block}\n\n"
                    "TAREFA: Extraia compradores, vendedores, dados do imóvel e cartório desta escritura.\n\n"
                    f"TEXTO DA ESCRITURA:\n{ch.text}"
                )
                res_f: DeedFullSchema = self._call_ollama_structured(prompt, DeedFullSchema)
                compradores = _merge_person_lists(compradores, [p for fp in res_f.compradores if (p := _flat_to_person(fp))])
                vendedores = _merge_person_lists(vendedores, [p for fp in res_f.vendedores if (p := _flat_to_person(fp))])
                imovel = self._merge_property(imovel, _flat_to_property(res_f.imovel))
                cartorio = _clean_opt(res_f.cartorio) or cartorio

        imovel = self._fill_property_from_evidence(imovel, evidence)
        doc = PurchaseDeed(
            tipo="ESCRITURA",
            compradores=compradores,
            vendedores=vendedores,
            imovel=imovel,
            cartorio=cartorio,
        )
        return ExtractedDocument(documento=doc, confianca=92, observacoes=f"EXTRAÍDO VIA OLLAMA ({self.model_name.upper()})")

    def _extract_property_cert(
        self,
        chunks: List[TextChunk],
        anchors_block: str,
        evidence: DeterministicEvidence,
        progress_cb=None,
    ) -> ExtractedDocument:
        imovel = PropertyInfo()
        proprietarios: List[Person] = []
        onus: Optional[str] = None
        cartorio: Optional[str] = evidence.cartorio
        matricula: Optional[str] = evidence.matricula_imovel

        for ch in chunks:
            if progress_cb:
                progress_cb(f"Agente Ollama ({self.model_name}): analisando matrícula (bloco {ch.index} de {ch.total})")

            if ch.role == "PROPERTY_OPENING":
                prompt = (
                    f"{anchors_block}\n\n"
                    "TAREFA: Esta é a ABERTURA da matrícula do imóvel. Extraia EXCLUSIVAMENTE os dados físicos do IMÓVEL "
                    "(endereço completo, inscrição municipal, número da matrícula, CEP) e o cartório.\n\n"
                    f"ABERTURA DA MATRÍCULA:\n{ch.text}"
                )
                res_o: PropertyCertOpeningSchema = self._call_ollama_structured(prompt, PropertyCertOpeningSchema)
                imovel = self._merge_property(imovel, _flat_to_property(res_o.imovel))
                cartorio = _clean_opt(res_o.cartorio) or cartorio
                matricula = _clean_opt(res_o.matricula) or matricula

            elif ch.role == "PROPERTY_CURRENT_ACTS":
                prompt = (
                    f"{anchors_block}\n\n"
                    "TAREFA: Estes são os ÚLTIMOS REGISTROS (R-X) e AVERBAÇÕES (Av-X) cronológicos da matrícula. "
                    "Extraia os PROPRIETÁRIOS ATUAIS (adquirentes mais recentes) e um resumo dos ÔNUS/GRAVAMES ainda vigentes.\n\n"
                    f"ATOS RECENTES DA MATRÍCULA:\n{ch.text}"
                )
                res_a: PropertyCertActsSchema = self._call_ollama_structured(prompt, PropertyCertActsSchema)
                proprietarios = _merge_person_lists(
                    proprietarios,
                    [p for fp in res_a.proprietarios_atuais if (p := _flat_to_person(fp))],
                )
                onus = _clean_opt(res_a.onus_gravacoes) or onus

            else:
                prompt = (
                    f"{anchors_block}\n\n"
                    "TAREFA: Extraia os dados do imóvel, os proprietários ATUAIS (do último registro cronológico), "
                    "ônus ativos, cartório e matrícula desta certidão de imóvel.\n\n"
                    f"TEXTO DA CERTIDÃO:\n{ch.text}"
                )
                res_f: PropertyCertFullSchema = self._call_ollama_structured(prompt, PropertyCertFullSchema)
                imovel = self._merge_property(imovel, _flat_to_property(res_f.imovel))
                proprietarios = _merge_person_lists(
                    proprietarios,
                    [p for fp in res_f.proprietarios_atuais if (p := _flat_to_person(fp))],
                )
                onus = _clean_opt(res_f.onus_gravacoes) or onus
                cartorio = _clean_opt(res_f.cartorio) or cartorio
                matricula = _clean_opt(res_f.matricula) or matricula

        imovel = self._fill_property_from_evidence(imovel, evidence)
        if matricula and not imovel.matricula_imovel:
            imovel.matricula_imovel = matricula

        doc = PropertyCertificate(
            tipo="CERTIDAO_IMOVEL",
            imovel=imovel,
            proprietarios=proprietarios,
            onus_gravacoes=onus,
            cartorio=cartorio,
            matricula=matricula or imovel.matricula_imovel,
        )
        return ExtractedDocument(documento=doc, confianca=92, observacoes=f"EXTRAÍDO VIA OLLAMA ({self.model_name.upper()})")

    def _extract_marriage(
        self,
        chunks: List[TextChunk],
        anchors_block: str,
        evidence: DeterministicEvidence,
        progress_cb=None,
    ) -> ExtractedDocument:
        conjuges: List[Person] = []
        data_casamento = evidence.data_casamento
        regime_bens: Optional[str] = None
        cartorio = evidence.cartorio
        matricula = evidence.matricula_certidao_32

        for ch in chunks:
            if progress_cb:
                progress_cb(f"Agente Ollama ({self.model_name}): analisando certidão de casamento (bloco {ch.index} de {ch.total})")
            prompt = (
                f"{anchors_block}\n\n"
                "TAREFA: Extraia AMBOS OS CÔNJUGES (nubentes) com seus nomes completos, CPFs, datas de nascimento "
                "e filiações (pais) individuais, além da data de casamento, regime de bens, cartório e matrícula.\n\n"
                f"TEXTO DA CERTIDÃO DE CASAMENTO:\n{ch.text}"
            )
            res: MarriageDocSchema = self._call_ollama_structured(prompt, MarriageDocSchema)
            conjuges = _merge_person_lists(conjuges, [p for fp in res.conjuges if (p := _flat_to_person(fp))])
            data_casamento = _clean_opt(res.data_casamento) or data_casamento
            regime_bens = _clean_opt(res.regime_bens) or regime_bens
            cartorio = _clean_opt(res.cartorio) or cartorio
            matricula = _clean_opt(res.matricula) or matricula

        doc = MarriageCertificate(
            tipo="CASAMENTO",
            conjuges=conjuges,
            data_casamento=data_casamento,
            regime_bens=regime_bens,
            cartorio=cartorio,
            matricula=matricula,
        )
        return ExtractedDocument(documento=doc, confianca=92, observacoes=f"EXTRAÍDO VIA OLLAMA ({self.model_name.upper()})")

    def _extract_iptu(
        self,
        chunks: List[TextChunk],
        anchors_block: str,
        evidence: DeterministicEvidence,
        progress_cb=None,
    ) -> ExtractedDocument:
        imovel = PropertyInfo()
        contribuinte: Optional[Person] = None

        for ch in chunks:
            if progress_cb:
                progress_cb(f"Agente Ollama ({self.model_name}): analisando IPTU (bloco {ch.index} de {ch.total})")
            prompt = (
                f"{anchors_block}\n\n"
                "TAREFA: Extraia os dados do imóvel (endereço completo, inscrição municipal, matrícula se houver, CEP) "
                "e os dados do contribuinte deste carnê/guia de IPTU.\n\n"
                f"TEXTO DO IPTU:\n{ch.text}"
            )
            res: IPTUDocSchema = self._call_ollama_structured(prompt, IPTUDocSchema)
            imovel = self._merge_property(imovel, _flat_to_property(res.imovel))
            contribuinte = _flat_to_person(res.contribuinte) or contribuinte

        imovel = self._fill_property_from_evidence(imovel, evidence)
        doc = IPTUDocument(tipo="IPTU", contribuinte=contribuinte, imovel=imovel)
        return ExtractedDocument(documento=doc, confianca=93, observacoes=f"EXTRAÍDO VIA OLLAMA ({self.model_name.upper()})")

    def _extract_single_person_doc(
        self,
        dtype: str,
        chunks: List[TextChunk],
        anchors_block: str,
        evidence: DeterministicEvidence,
        progress_cb=None,
    ) -> ExtractedDocument:
        best_person = Person()
        cartorio = evidence.cartorio
        matricula = evidence.matricula_certidao_32
        orgao_emissor = evidence.orgao_emissor
        num_doc: Optional[str] = None
        data_emissao = evidence.data_emissao

        for ch in chunks:
            if progress_cb:
                progress_cb(f"Agente Ollama ({self.model_name}): analisando {dtype} (bloco {ch.index} de {ch.total})")
            prompt = (
                f"{anchors_block}\n\n"
                f"TAREFA: Este documento é do tipo '{dtype}'. Extraia os dados pessoais do titular "
                "(nome completo, CPF, RG, data de nascimento, filiação/pais e data de óbito se for certidão de óbito) "
                "e metadados do documento.\n\n"
                f"TEXTO DO DOCUMENTO:\n{ch.text}"
            )
            res: SinglePersonDocSchema = self._call_ollama_structured(prompt, SinglePersonDocSchema)
            p = _flat_to_person(res.pessoa)
            if p:
                merged = _merge_person_lists([best_person] if any(best_person.model_dump().values()) else [], [p])
                best_person = merged[0]
            cartorio = _clean_opt(res.cartorio) or cartorio
            matricula = _clean_opt(res.matricula) or matricula
            orgao_emissor = _clean_opt(res.orgao_emissor) or orgao_emissor
            num_doc = _clean_opt(res.numero_documento) or num_doc
            data_emissao = _clean_opt(res.data_emissao) or data_emissao

        # Garantia determinística: se o Agente 3 validou exatamente 1 CPF (Módulo 11) e o LLM omitiu, restaura
        if not best_person.cpf and len(evidence.cpfs) == 1:
            best_person.cpf = evidence.cpfs[0]
        if not best_person.rg and len(evidence.rgs) == 1 and dtype in ("RG", "CNH", "CIN"):
            best_person.rg = evidence.rgs[0]
        if not best_person.data_nascimento and evidence.data_nascimento:
            best_person.data_nascimento = evidence.data_nascimento
        if not best_person.data_obito and evidence.data_obito and dtype == "OBITO":
            best_person.data_obito = evidence.data_obito

        doc_obj = self._build_typed_single_doc(
            dtype=dtype,
            person=best_person,
            evidence=evidence,
            cartorio=cartorio,
            matricula=matricula,
            orgao_emissor=orgao_emissor,
            num_doc=num_doc,
            data_emissao=data_emissao,
        )
        return ExtractedDocument(documento=doc_obj, confianca=93, observacoes=f"EXTRAÍDO VIA OLLAMA ({self.model_name.upper()})")

    @staticmethod
    def _build_typed_single_doc(
        dtype: str,
        person: Person,
        evidence: DeterministicEvidence,
        cartorio: Optional[str],
        matricula: Optional[str],
        orgao_emissor: Optional[str],
        num_doc: Optional[str],
        data_emissao: Optional[str],
    ):
        if dtype == "RG":
            return IdentityDocument(tipo="RG", pessoa=person, orgao_emissor=orgao_emissor, data_emissao=data_emissao)
        if dtype == "CNH":
            return CNHDocument(tipo="CNH", pessoa=person)
        if dtype == "CTPS":
            return CTPSDocument(tipo="CTPS", pessoa=person)
        if dtype == "CPF":
            return CPFDocument(tipo="CPF", pessoa=person)
        if dtype == "NASCIMENTO":
            return BirthCertificate(tipo="NASCIMENTO", pessoa=person, cartorio=cartorio, matricula=matricula)
        if dtype == "OBITO":
            return DeathCertificate(tipo="OBITO", pessoa=person, cartorio=cartorio, matricula=matricula, matricula_certidao=matricula)
        if dtype == "TITULO_ELEITOR":
            return TituloEleitorDocument(
                tipo="TITULO_ELEITOR",
                pessoa=person,
                numero_titulo=num_doc or evidence.numero_titulo_eleitor,
                zona=evidence.zona_eleitoral,
                secao=evidence.secao_eleitoral,
                data_emissao=data_emissao,
            )
        if dtype == "IDENTIDADE_FUNCIONAL":
            return IdentidadeMilitarFuncionalDocument(
                tipo="IDENTIDADE_FUNCIONAL",
                pessoa=person,
                orgao_emissor=orgao_emissor,
                numero_registro=num_doc,
                data_expedicao=data_emissao,
            )
        if dtype == "CERTIFICADO_DIPLOMA":
            return CertificadoEscolarDocument(
                tipo="CERTIFICADO_DIPLOMA",
                pessoa=person,
                instituicao_ensino=orgao_emissor,
                registro_diploma=num_doc,
                data_emissao=data_emissao,
            )
        if dtype == "CIN":
            return CINDocument(
                tipo="CIN",
                pessoa=person,
                orgao_emissor=orgao_emissor,
                data_emissao=data_emissao,
                codigo_mrz=evidence.codigo_mrz,
            )
        if dtype == "PASSAPORTE":
            return PassportDocument(
                tipo="PASSAPORTE",
                pessoa=person,
                numero_passaporte=num_doc or evidence.numero_passaporte,
                autoridade_emissora=orgao_emissor,
                data_emissao=data_emissao,
                codigo_mrz=evidence.codigo_mrz,
            )
        if dtype == "CARTEIRA_CONSELHO":
            return ProfessionalOrderDocument(
                tipo="CARTEIRA_CONSELHO",
                pessoa=person,
                orgao_conselho=orgao_emissor,
                numero_registro=num_doc,
                data_expedicao=data_emissao,
            )
        if dtype == "CERTIFICADO_RESERVISTA":
            return MilitaryReservistDocument(
                tipo="CERTIFICADO_RESERVISTA",
                pessoa=person,
                numero_ra=num_doc or evidence.numero_ra_militar,
                data_expedicao=data_emissao,
            )
        if dtype == "CARTAO_SUS":
            return SUSDocument(
                tipo="CARTAO_SUS",
                pessoa=person,
                numero_cns=num_doc or evidence.numero_cns,
            )
        if dtype == "CARTEIRA_ESTUDANTE_DNE":
            return StudentCardDocument(
                tipo="CARTEIRA_ESTUDANTE_DNE",
                pessoa=person,
                codigo_uso_dne=num_doc,
                instituicao_ensino=orgao_emissor,
            )
        return GenericDocument(tipo=dtype, titulo=f"DOCUMENTO {dtype}", pessoa=person)

    @staticmethod
    def _merge_property(base: PropertyInfo, incoming: PropertyInfo) -> PropertyInfo:
        return PropertyInfo(
            endereco_completo=base.endereco_completo or incoming.endereco_completo,
            inscricao_municipal=base.inscricao_municipal or incoming.inscricao_municipal,
            codigo_logradouro=base.codigo_logradouro or incoming.codigo_logradouro,
            matricula_imovel=base.matricula_imovel or incoming.matricula_imovel,
            cep=base.cep or incoming.cep,
        )

    @staticmethod
    def _fill_property_from_evidence(prop: PropertyInfo, ev: DeterministicEvidence) -> PropertyInfo:
        return PropertyInfo(
            endereco_completo=prop.endereco_completo or ev.endereco_imovel,
            inscricao_municipal=prop.inscricao_municipal or ev.inscricao_municipal,
            codigo_logradouro=prop.codigo_logradouro or ev.codigo_logradouro,
            matricula_imovel=prop.matricula_imovel or ev.matricula_imovel,
            cep=prop.cep or ev.cep_imovel,
        )
