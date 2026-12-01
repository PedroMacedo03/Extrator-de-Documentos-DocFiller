"""
DocFiller v2.0 — Bateria de Testes do Pipeline 100% Local
=========================================================

Valida sem depender de API externa:
1. RapidOCR Latino (acentuação PT-BR + rotação automática 90°/180°/270°).
2. Normalização NFKD e conversor de datas brasileiras por extenso.
3. Segmentador multi-documento (frente/verso + separação de documentos distintos).
4. Gatekeeper dos 20 tipos (7 fechados vs. 13 sempre-LLM + fail-safe para desconhecidos).
5. Chunker semântico (ESCRITURA), cronológico (CERTIDAO_IMOVEL com R-/Av-) e fallback sliding window.
6. Schemas planos do Ollama (zero anyOf) + payload `think: False` para Qwen 3 + mock de resposta estruturada.
7. Integração com `SettingsPage` e `SessionsPage` (GUI 4 colunas).
"""

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw, ImageFont
from PySide6.QtWidgets import QApplication

from core.ocr_local_gemini import HybridOCR, get_rapidocr_engine
from core.agents.date_parser_br import extract_all_dates_with_context, normalize_for_match
from core.agents.segmenter_agent import LocalSegmenterAgent, classify_page_text
from core.agents.deterministic_agent import (
    DeterministicExtractorAgent,
    CLOSED_STRUCTURE_TYPES,
    ALWAYS_LLM_TYPES,
)
from core.agents.chunker import chunk_document
from core.agents.ollama_agent import (
    OllamaLLMAgent,
    SinglePersonDocSchema,
    MarriageDocSchema,
    DeedPartiesSchema,
    DeedPropertySchema,
    PropertyCertOpeningSchema,
    PropertyCertActsSchema,
    IPTUDocSchema,
    check_ollama_status,
)
from core.agents.orchestrator import LocalAgentOrchestrator
from core.database_gemini import DatabaseManager


def test_rapidocr_latin_and_rotation():
    engine, is_latin = get_rapidocr_engine()
    assert engine is not None, "RapidOCR deve estar carregado"
    assert is_latin is True, "Modelo Latino PP-OCRv5 deve estar ativo"

    ocr = HybridOCR()
    img = Image.new("RGB", (980, 220), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 26)
    except Exception:
        font = ImageFont.load_default()
    draw.text((25, 30), "CERTIDÃO DE CASAMENTO — FILIAÇÃO: JOÃO GONÇALVES", fill=(0, 0, 0), font=font)
    draw.text((25, 110), "ÓBITO: NÃO CONSTA | MATRÍCULA: 998877", fill=(0, 0, 0), font=font)

    for angle in (0, 90, 180, 270):
        rot = img.rotate(angle, expand=True) if angle else img
        txt, conf = ocr._ocr_pil_image(rot)
        assert conf >= 0.90, f"Confiança baixa em {angle}°: {conf}"
        norm = normalize_for_match(txt)
        assert "CERTIDAO DE CASAMENTO" in norm
        assert "FILIACAO" in norm
        assert "MATRICULA" in norm
        # Confirma que a ordem vertical foi preservada (CERTIDÃO antes de ÓBITO)
        assert norm.index("CERTIDAO") < norm.index("OBITO"), f"Ordem invertida no ângulo {angle}°"

    print("[OK] RapidOCR Latino + auto-rotação 0°/90°/180°/270° validados!")


def test_dates_extenso_and_segmenter():
    text = (
        "Certifico que aos quinze dias do mês de março do ano de mil novecentos e oitenta e cinco "
        "nasceu uma criança. Registrado em vinte e dois de julho de dois mil e vinte e quatro. "
        "Contraíram matrimônio em 1º de dezembro de 2010."
    )
    dates = extract_all_dates_with_context(text)
    date_map = {d.role: d.date_str for d in dates}
    assert date_map.get("NASCIMENTO") == "15/03/1985"
    assert date_map.get("EMISSAO") == "22/07/2024"
    assert date_map.get("CASAMENTO") == "01/12/2010"

    seg = LocalSegmenterAgent()
    pages = [
        "REPÚBLICA FEDERATIVA DO BRASIL\nCARTEIRA DE IDENTIDADE\nREGISTRO GERAL 12.345.678-9\nNOME: MARIA SILVA",
        "FILIAÇÃO\nJOSE SILVA\nANA SILVA\nDOC ORIGEM\nPOLEGAR DIREITO\nASSINATURA DO TITULAR",
        "REPÚBLICA FEDERATIVA DO BRASIL\nCERTIDÃO DE CASAMENTO\nREGIME DE BENS: COMUNHÃO PARCIAL\nNUBENTES: CARLOS E MARIA",
    ]
    ranges = seg.segment(pages)
    assert ranges == [(1, 2, "RG"), (3, 3, "CASAMENTO")], f"Segmentação inesperada: {ranges}"
    print("[OK] Datas por extenso + Segmentador Multi-Documento validados!")


def test_gatekeeper_20_types():
    assert len(CLOSED_STRUCTURE_TYPES) == 7
    assert len(ALWAYS_LLM_TYPES) == 13
    assert len(CLOSED_STRUCTURE_TYPES | ALWAYS_LLM_TYPES) == 20

    det = DeterministicExtractorAgent()
    # Documento de prosa (CASAMENTO) deve SEMPRE ir para o LLM
    ev_cas = det.extract_evidence("CERTIDÃO DE CASAMENTO\nCPF 123.456.789-09", hint_doc_type="CASAMENTO", ocr_confidence=0.99)
    needs_llm, _, _ = det.evaluate_gatekeeper("CERTIDÃO DE CASAMENTO", ev_cas)
    assert needs_llm is True

    # Tipo desconhecido deve cair por fail-safe no LLM
    ev_unk = det.extract_evidence("TEXTO QUALQUER", hint_doc_type="TIPO_INEXISTENTE", ocr_confidence=0.99)
    needs_llm_unk, _, _ = det.evaluate_gatekeeper("TEXTO QUALQUER", ev_unk)
    assert needs_llm_unk is True

    # CPF fechado com OCR >= 0.88 e dados válidos pula o LLM
    cpf_txt = "COMPROVANTE DE INSCRIÇÃO E DE SITUAÇÃO CADASTRAL NO CPF\nNOME: CARLOS EDUARDO SILVA\nCPF: 123.456.789-09"
    ev_cpf = det.extract_evidence(cpf_txt, hint_doc_type="CPF", ocr_confidence=0.95)
    needs_llm_cpf, doc_cpf, _ = det.evaluate_gatekeeper(cpf_txt, ev_cpf)
    assert needs_llm_cpf is False and doc_cpf is not None
    assert doc_cpf.documento.pessoa.cpf == "123.456.789-09"

    # Mesmo documento com OCR < 0.88 DEVE ir para o LLM
    ev_cpf_low = det.extract_evidence(cpf_txt, hint_doc_type="CPF", ocr_confidence=0.80)
    needs_llm_low, _, _ = det.evaluate_gatekeeper(cpf_txt, ev_cpf_low)
    assert needs_llm_low is True
    print("[OK] Gatekeeper dos 20 tipos (com fail-safe) validado!")


def test_chunker_chronological_and_fallback():
    # 1. Matrícula longa (CERTIDAO_IMOVEL) -> deve separar abertura dos últimos R-/Av-
    opening = "CARTÓRIO DO 9º OFÍCIO DE REGISTRO DE IMÓVEIS\nMATRÍCULA 55.432\nIMÓVEL: RUA DAS FLORES, 100 - CEP 22040-001\nPROPRIETÁRIO ORIGINÁRIO DE 1980: ANTÔNIO ANTIGO\n" + ("Descrição de confrontações do terreno. " * 60)
    old_acts = "\nR-1 - COMPRA E VENDA DE 1995: VENDIDO PARA JOÃO INTERMEDIÁRIO.\n" + ("Texto registral histórico. " * 80)
    latest_acts = "\nR-5 - COMPRA E VENDA DE 2024: ADQUIRIDO POR MARIANA ATUAL, CPF 123.456.789-09.\nAV-6 - CANCELAMENTO DE HIPOTECA. ÔNUS: NADA CONSTA."
    long_cert = opening + old_acts + latest_acts

    chunks_cert = chunk_document(long_cert, "CERTIDAO_IMOVEL")
    assert len(chunks_cert) == 2
    assert chunks_cert[0].role == "PROPERTY_OPENING"
    assert chunks_cert[1].role == "PROPERTY_CURRENT_ACTS"
    assert "MARIANA ATUAL" in chunks_cert[1].text

    # 2. Fallback por janela deslizante quando não há âncoras
    no_anchor_long = ("Texto corrido sem marcadores jurídicos específicos.\n" * 120)
    chunks_win = chunk_document(no_anchor_long, "OUTROS")
    assert len(chunks_win) >= 2
    assert all(c.role == "WINDOW" for c in chunks_win)
    print("[OK] Chunker cronológico (CERTIDAO_IMOVEL) e fallback Sliding Window validados!")


def test_ollama_flat_schemas_and_mock_extraction():
    for schema_cls in (
        SinglePersonDocSchema, MarriageDocSchema, DeedPartiesSchema, DeedPropertySchema,
        PropertyCertOpeningSchema, PropertyCertActsSchema, IPTUDocSchema
    ):
        schema_str = json.dumps(schema_cls.model_json_schema())
        assert "anyOf" not in schema_str, f"{schema_cls.__name__} não deve conter anyOf"

    # Testa payload com Qwen 3 (deve incluir think=False) e timeout=180
    agent_q3 = OllamaLLMAgent(model_name="qwen3:8b")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "message": {
            "content": json.dumps({
                "conjuges": [
                    {"nome_completo": "CARLOS SILVA", "cpf": "123.456.789-09", "rg": "", "data_nascimento": "01/01/1980", "nome_pais": [], "data_obito": ""},
                    {"nome_completo": "MARIA SOUZA", "cpf": "999.888.777-66", "rg": "", "data_nascimento": "02/02/1982", "nome_pais": [], "data_obito": ""},
                ],
                "data_casamento": "10/10/2010",
                "regime_bens": "COMUNHÃO PARCIAL DE BENS",
                "cartorio": "1º OFÍCIO",
                "matricula": "123456",
            })
        }
    }

    with patch("core.agents.ollama_agent.requests.post", return_value=mock_resp) as mock_post:
        det = DeterministicExtractorAgent()
        ev = det.extract_evidence("CERTIDÃO DE CASAMENTO\nCARLOS SILVA E MARIA SOUZA", hint_doc_type="CASAMENTO")
        doc = agent_q3.extract_document("CERTIDÃO DE CASAMENTO\nCARLOS SILVA E MARIA SOUZA", ev)
        assert doc.documento.tipo == "CASAMENTO"
        assert len(doc.documento.conjuges) == 2
        call_kwargs = mock_post.call_args.kwargs
        assert call_kwargs["json"]["think"] is False
        assert call_kwargs["timeout"] == (10, 180)
        assert "format" in call_kwargs["json"]

    # Testa detecção de GPU vs CPU via /api/ps
    mock_tags = MagicMock(status_code=200)
    mock_tags.json.return_value = {"models": [{"name": "qwen2.5:7b-instruct"}]}
    mock_ps_gpu = MagicMock(status_code=200)
    mock_ps_gpu.json.return_value = {"models": [{"name": "qwen2.5:7b-instruct", "size": 5_000_000_000, "size_vram": 5_000_000_000}]}

    with patch("core.agents.ollama_agent.requests.get", side_effect=[mock_tags, mock_ps_gpu]):
        info = check_ollama_status(warm_up=False)
        assert info.online is True
        assert info.using_gpu is True
        assert info.vram_percent == 100.0

    print("[OK] Schemas planos do Ollama, think=False, timeout=180s e /api/ps GPU validados!")


def test_settings_page_instantiation():
    import json
    from ui.web.bridge import DocFillerWebBridge
    app = QApplication.instance() or QApplication(sys.argv)
    bridge = DocFillerWebBridge()
    cfg = json.loads(bridge.get_settings())
    assert "ollama_base_url" in cfg
    assert "ollama_model" in cfg
    assert "routing_mode" in cfg
    assert "gemini_api_key" not in cfg, "API Key do Google AI Studio não deve existir na v2.0"
    print("[OK] Configurações v2.0 via DocFillerWebBridge (100% Local) validadas!")


if __name__ == "__main__":
    test_rapidocr_latin_and_rotation()
    test_dates_extenso_and_segmenter()
    test_gatekeeper_20_types()
    test_chunker_chronological_and_fallback()
    test_ollama_flat_schemas_and_mock_extraction()
    test_settings_page_instantiation()
    print("\n[SUCESSO] Todos os testes do pipeline 100% local v2.0 passaram!")
