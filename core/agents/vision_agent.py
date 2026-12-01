"""
DocFiller v2.0 — Agente de Visão Local para Manuscritos e Documentos Sem Formatação
===================================================================================
Usa modelos multimodais locais no Ollama (padrão: qwen2.5vl:7b) para ler
diretamente a imagem da página — ideal para fichas manuscritas, anotações
com setas, rascunhos de inventário e digitalizações difíceis onde o OCR
impresso tradicional perde precisão.

Suporta extração multi-entidade em uma única folha (várias Pessoas com papéis
distintos + vários Imóveis + anotações/pendências).
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import pymupdf
import requests


def ensure_ollama_running(base_url: str = "http://127.0.0.1:11434") -> bool:
    """Verifica se o servidor Ollama local está ativo; se não estiver, tenta iniciá-lo em segundo plano."""
    url = f"{base_url.rstrip('/')}/api/tags"
    try:
        r = requests.get(url, timeout=2)
        if r.status_code == 200:
            return True
    except Exception:
        pass

    # Tenta iniciar o binário local do Ollama no Windows silenciosamente
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
        Path("ollama"),
    ]
    for exe in candidates:
        if exe.name == "ollama" or exe.is_file():
            try:
                creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(
                    [str(exe), "serve"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creation_flags,
                )
                for _ in range(10):
                    time.sleep(0.5)
                    try:
                        r = requests.get(url, timeout=1.5)
                        if r.status_code == 200:
                            return True
                    except Exception:
                        continue
            except Exception:
                continue
    return False


def is_vision_model_installed(
    vision_model: str = "qwen2.5vl:7b",
    base_url: str = "http://127.0.0.1:11434",
) -> bool:
    """Verifica se o modelo de visão configurado está instalado no Ollama local."""
    try:
        r = requests.get(f"{base_url.rstrip('/')}/api/tags", timeout=3)
        if r.status_code != 200:
            return False
        models = [m.get("name", "") for m in r.json().get("models", [])]
        target = (vision_model or "").strip().lower()
        return any(m.lower() == target or m.lower().startswith(target.split(":")[0]) for m in models)
    except Exception:
        return False


def render_file_pages_as_jpeg_b64(file_path: str | Path, max_side: int = 1600, max_pages: int = 6) -> List[str]:
    """
    Renderiza páginas de PDF ou imagem em JPEG base64 nítido para o modelo de visão,
    aplicando pré-processamento visual em CPU (deskew fino, remoção de sombra e realce
    seletivo de caneta fraca) para maximizar a legibilidade de letra cursiva.
    """
    import numpy as np
    try:
        import cv2
        from core.image_preprocessor import preprocess_document_image
    except Exception:
        cv2 = None
        preprocess_document_image = None

    p = Path(file_path)
    images_b64: List[str] = []

    with pymupdf.open(str(p)) as doc:
        total = min(len(doc), max_pages)
        for i in range(total):
            page = doc[i]
            rect = page.rect
            longest = max(rect.width, rect.height, 1.0)
            scale = min(max_side / longest, 2.5)
            scale = max(scale, 1.0)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)

            if cv2 is not None and preprocess_document_image is not None:
                img_rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
                img_bgr = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR)
                pre = preprocess_document_image(img_bgr)
                ok, buf = cv2.imencode(".jpg", pre.image_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
                jpg_bytes = buf.tobytes() if ok else pix.tobytes("jpeg", jpg_quality=90)
            else:
                jpg_bytes = pix.tobytes("jpeg", jpg_quality=90)

            images_b64.append(base64.b64encode(jpg_bytes).decode("ascii"))

    return images_b64


def _build_vision_multi_entity_schema() -> Dict[str, Any]:
    """JSON Schema estrito (100% inline, sem $defs/anyOf) para extração multi-entidade de manuscritos."""
    person_obj = {
        "type": "object",
        "properties": {
            "papel": {"type": "string"},
            "nome_completo": {"type": "string"},
            "cpf": {"type": "string"},
            "rg": {"type": "string"},
            "data_nascimento": {"type": "string"},
            "data_obito": {"type": "string"},
            "data_casamento": {"type": "string"},
            "estado_civil": {"type": "string"},
            "profissao": {"type": "string"},
            "nome_pai": {"type": "string"},
            "nome_mae": {"type": "string"},
            "endereco": {"type": "string"},
            "cep": {"type": "string"},
        },
        "required": [
            "papel", "nome_completo", "cpf", "rg", "data_nascimento",
            "data_obito", "data_casamento", "estado_civil", "profissao",
            "nome_pai", "nome_mae", "endereco", "cep",
        ],
        "additionalProperties": False,
    }

    property_obj = {
        "type": "object",
        "properties": {
            "endereco_completo": {"type": "string"},
            "inscricao_municipal": {"type": "string"},
            "codigo_logradouro": {"type": "string"},
            "matricula_imovel": {"type": "string"},
            "cep": {"type": "string"},
            "valor": {"type": "string"},
            "observacoes": {"type": "string"},
        },
        "required": [
            "endereco_completo", "inscricao_municipal", "codigo_logradouro", "matricula_imovel",
            "cep", "valor", "observacoes",
        ],
        "additionalProperties": False,
    }

    return {
        "type": "object",
        "properties": {
            "tipo_documento": {"type": "string"},
            "pessoas": {"type": "array", "items": person_obj},
            "imoveis": {"type": "array", "items": property_obj},
            "observacoes_gerais": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["tipo_documento", "pessoas", "imoveis", "observacoes_gerais"],
        "additionalProperties": False,
    }


_VISION_PROMPT = """Você é um especialista brasileiro em leitura de documentos cartorários, jurídicos e anotações manuscritas (escritas à mão).
Analise cuidadosamente toda a imagem enviada, incluindo anotações laterais, setas (->), parênteses, abreviações (como "NAS", "FAL", "CL", "CEP", "R$") e blocos separados.

Extraia TODAS as informações reais visíveis no documento seguindo rigorosamente estas regras:
1. PESSOAS: Liste CADA pessoa principal mencionada (ex.: Falecida/Falecido, Cônjuge, Herdeiros, Outorgantes, Compradores, Vendedores, Titular).
   - Em "papel", use rótulo claro em maiúsculas: "FALECIDA", "FALECIDO", "CONJUGE", "HERDEIRO", "TITULAR", "COMPRADOR", "VENDEDOR", etc.
   - Em "nome_pai" e "nome_mae", coloque a filiação dessa pessoa se estiver escrita (ex.: "filha de João Alves e Jovita Alves" -> nome_pai="JOÃO ALVES", nome_mae="JOVITA ALVES"). NÃO crie uma entrada separada em "pessoas" apenas para os pais se eles só aparecem como filiação.
   - Padronize datas no formato DD/MM/AAAA (ex.: "18.03.1935" -> "18/03/1935").
   - Mantenha CPF, RG e CEP exatamente com os dígitos legíveis na folha.
2. IMÓVEIS: Liste CADA imóvel mencionado com seu endereço completo, inscrição municipal (IPTU), codigo_logradouro (CL / Código do Logradouro — ex.: "CL 03955-2" -> "03955-2", NÃO confundir com matrícula!), matrícula do imóvel no RGI (apenas se houver número de matrícula RGI), CEP e valor (se houver).
3. OBSERVAÇÕES GERAIS: Liste notas soltas, pendências ou valores de custas/certidões/escritura.
4. NUNCA invente dados que não estejam escritos na imagem. Se um campo não existir para aquela pessoa/imóvel, retorne string vazia "".
5. Em "tipo_documento", retorne "FICHA_MANUSCRITA" para rascunhos/anotações livres, ou o tipo específico se for um documento oficial (RG, CNH, NASCIMENTO, CASAMENTO, OBITO, CERTIDAO_IMOVEL, IPTU, ESCRITURA, OUTROS)."""


class OllamaVisionAgent:
    """Agente multimodal local baseado em Ollama Vision (qwen2.5vl:7b)."""

    def __init__(
        self,
        model_name: str = "qwen2.5vl:7b",
        base_url: str = "http://127.0.0.1:11434",
    ):
        self.model_name = model_name
        self.base_url = base_url.rstrip("/")

    def extract_from_file(
        self,
        file_path: str | Path,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """
        Lê as páginas da imagem/PDF diretamente com o modelo de visão local e
        retorna um dicionário pronto para persistência e EntityResolver.
        """
        if status_cb:
            status_cb(f"Agente Visão ({self.model_name}): verificando servidor Ollama local")
        if not ensure_ollama_running(self.base_url):
            raise RuntimeError(
                "Servidor Ollama não está em execução. Inicie o Ollama ou verifique as Configurações."
            )

        if not is_vision_model_installed(self.model_name, self.base_url):
            raise RuntimeError(
                f"Modelo de visão '{self.model_name}' não encontrado no Ollama. "
                f"Execute: ollama pull {self.model_name}"
            )

        if status_cb:
            status_cb(f"Agente Visão ({self.model_name}): renderizando páginas em alta nitidez")
        images_b64 = render_file_pages_as_jpeg_b64(file_path)
        if not images_b64:
            raise ValueError("Nenhuma página encontrada para leitura visual.")

        schema = _build_vision_multi_entity_schema()
        all_pessoas: List[Dict[str, Any]] = []
        all_imoveis: List[Dict[str, Any]] = []
        all_obs: List[str] = []
        detected_type = "FICHA_MANUSCRITA"

        for idx, img_b64 in enumerate(images_b64, start=1):
            if status_cb:
                status_cb(
                    f"Agente Visão ({self.model_name}): lendo manuscrito na página {idx} de {len(images_b64)}"
                )

            body: Dict[str, Any] = {
                "model": self.model_name,
                "messages": [
                    {
                        "role": "user",
                        "content": _VISION_PROMPT,
                        "images": [img_b64],
                    }
                ],
                "stream": False,
                "format": schema,
                "options": {
                    "temperature": 0.0,
                    "num_predict": 2048,
                },
            }
            if "qwen3" in self.model_name.lower():
                body["think"] = False

            resp = requests.post(
                f"{self.base_url}/api/chat",
                json=body,
                timeout=(15, 300),
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Ollama Vision retornou erro HTTP {resp.status_code}: {resp.text[:200]}")

            raw_content = resp.json().get("message", {}).get("content", "")
            parsed = json.loads(raw_content)

            if idx == 1 and parsed.get("tipo_documento"):
                detected_type = str(parsed["tipo_documento"]).strip().upper() or "FICHA_MANUSCRITA"

            for p in parsed.get("pessoas", []):
                if not str(p.get("nome_completo") or "").strip():
                    continue
                person_clean: Dict[str, Any] = {}
                for k, v in p.items():
                    if isinstance(v, str) and v.strip():
                        person_clean[k] = v.strip()
                # Monta nome_pais compatível com o EntityResolver (Pai; Mãe)
                pai = person_clean.get("nome_pai", "")
                mae = person_clean.get("nome_mae", "")
                if pai and mae:
                    person_clean["nome_pais"] = [pai, mae]
                elif mae:
                    person_clean["nome_pais"] = [mae]
                elif pai:
                    person_clean["nome_pais"] = [pai]
                all_pessoas.append(person_clean)

            for im in parsed.get("imoveis", []):
                im_clean = {k: v.strip() for k, v in im.items() if isinstance(v, str) and v.strip()}
                if im_clean:
                    all_imoveis.append(im_clean)

            for ob in parsed.get("observacoes_gerais", []):
                if isinstance(ob, str) and ob.strip():
                    all_obs.append(ob.strip())

        dados: Dict[str, Any] = {
            "tipo": detected_type,
            "pessoas": all_pessoas,
            "imoveis": all_imoveis,
            "observacoes_gerais": all_obs,
        }
        # Compatibilidade retroativa: se só houver 1 pessoa ou 1 imóvel, espelha também nos campos singulares
        if len(all_pessoas) == 1:
            dados["pessoa"] = all_pessoas[0]
        if len(all_imoveis) == 1:
            dados["imovel"] = all_imoveis[0]

        return {
            "doc_type": detected_type,
            "extracted_data": {
                "dados": dados,
                "token_map": {},
                "engine": f"Ollama Vision ({self.model_name})",
            },
        }
