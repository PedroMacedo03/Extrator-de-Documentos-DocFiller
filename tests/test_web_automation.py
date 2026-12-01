"""
Testes automatizados e de integração real para o Módulo de Automação Web v2.0.
Utiliza exclusivamente dados sintéticos (nenhum dado pessoal real).
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineWidgets import QWebEngineView

from core.database_gemini import DatabaseManager
from core.entity_resolver_gemini import EntityResolver
from automation.payload_builder import build_session_payload, split_parents
from automation.profile_manager import SiteProfileManager
from automation.drivers.embedded_driver import EmbeddedBrowserDriver
from ui.web.bridge import DocFillerWebBridge


SAMPLE_PREFEITURA_HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head><meta charset="UTF-8"><title>Prefeitura Modelo — Requerimento</title></head>
<body>
  <form id="req-form">
    <label for="f_nome">Nome Completo do Requerente</label>
    <input id="f_nome" name="requerente_nome" type="text" />

    <label for="f_cpf">CPF (somente números)</label>
    <input id="f_cpf" name="cpf" type="text" maxlength="11" />

    <label for="f_nasc">Data de Nascimento</label>
    <input id="f_nasc" name="dt_nascimento" type="date" />

    <label for="f_mae">Nome da Mãe</label>
    <input id="f_mae" name="genitora" type="text" />

    <label for="f_pai">Nome do Pai</label>
    <input id="f_pai" name="genitor" type="text" />

    <label for="f_uf">Estado (UF)</label>
    <select id="f_uf" name="uf">
      <option value="">Selecione</option>
      <option value="MG">MG - Minas Gerais</option>
      <option value="SP">SP - São Paulo</option>
    </select>

    <label for="f_mat">Número da Matrícula do Imóvel</label>
    <input id="f_mat" name="matricula" type="text" />

    <div class="g-recaptcha" style="width:100px;height:40px;">CAPTCHA</div>
  </form>
</body>
</html>
"""


def test_split_parents_and_payload():
    mae, pai = split_parents("CARLOS EXEMPLO; MARIA EXEMPLO")
    assert pai == "CARLOS EXEMPLO", f"Pai inesperado: {pai}"
    assert mae == "MARIA EXEMPLO", f"Mãe inesperada: {mae}"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = DatabaseManager(Path(tmp))
        resolver = EntityResolver(db)
        sid = db.create_session("Sessão Teste Automação")

        rg_payload = {
            "dados": {
                "tipo": "RG",
                "pessoa": {
                    "nome_completo": "JOÃO TESTE SINTÉTICO",
                    "cpf": "123.456.789-01",
                    "rg": "MG-12.345.678",
                    "data_nascimento": "15/08/1990",
                    "nome_pais": ["CARLOS TESTE", "MARIA TESTE"],
                    "endereco_completo": "Rua das Flores, 250, Centro, Belo Horizonte - MG, 30110-000",
                    "cep": "30110-000",
                    "uf": "MG",
                },
            },
            "token_map": {},
        }
        db.log_extraction(Path("rg_sintetico.pdf"), "rg_sintetico.pdf", "RG", rg_payload, session_id=sid)

        prop_payload = {
            "dados": {
                "tipo": "CERTIDAO_IMOVEL",
                "imovel": {
                    "matricula": "98765",
                    "cartorio": "2º Ofício de Registro de Imóveis",
                    "endereco_completo": "Avenida Central, 100",
                    "inscricao_municipal": "0123456-7",
                },
            },
            "token_map": {},
        }
        db.log_extraction(
            Path("matricula_sintetica.pdf"),
            "matricula_sintetica.pdf",
            "CERTIDAO_IMOVEL",
            prop_payload,
            session_id=sid,
        )

        resolver.ensure_session_resolved(sid)
        persons = db.get_session_persons(sid)
        props = db.get_session_properties(sid)
        assert len(persons) >= 1, "Esperava ao menos 1 pessoa"
        assert len(props) >= 1, "Esperava ao menos 1 imóvel"

        payload = build_session_payload(db, resolver, sid, person_id=persons[0]["id"], property_id=props[0]["id"])
        vals = payload["values"]
        assert vals["pessoa_nome_completo"] == "JOÃO TESTE SINTÉTICO"
        assert vals["pessoa_cpf"] == "123.456.789-01"
        assert vals["pessoa_cpf_digitos"] == "12345678901"
        assert vals["pessoa_data_nascimento"] == "15/08/1990"
        assert vals["pessoa_data_nascimento_iso"] == "1990-08-15"
        assert vals["pessoa_nome_mae"] == "MARIA TESTE"
        assert vals["pessoa_nome_pai"] == "CARLOS TESTE"
        assert vals["pessoa_cep"] == "30110-000"
        assert vals["imovel_matricula"] == "98765"
        print("[OK] Payload Builder validado com Pessoa (Mãe/Pai separados) + Imóvel.")


def test_profile_manager():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        pm = SiteProfileManager(sites_dir=Path(tmp))
        profiles = pm.list_profiles()
        ids = {p["id"] for p in profiles}
        expected = {
            "onr_registradores", "primeiro_oficio", "segundo_oficio", "censec", "e_cartorio_rj",
            "portal_extrajudicial_tjrj", "quitacao_fiscal_rj", "funesbom_rj",
            "pge_rj", "tributos_federais", "trabalhista_cndt", "justica_federal_trf2",
        }
        assert expected.issubset(ids), f"Perfis faltando: {expected - ids}"
        assert sum(1 for p in profiles if p["billing"] == "gratuito") == 7
        assert sum(1 for p in profiles if p["billing"] == "pago") == 5

        censec = pm.get_profile("censec")
        assert censec["engine"] == "chrome"
        assert censec["billing"] == "pago"
        assert censec["requires_auth"] is True

        saved = pm.save_profile({
            "name": "Prefeitura Exemplo",
            "url": "https://prefeitura.exemplo.gov.br/form",
            "engine": "embedded",
            "billing": "gratuito",
            "scope": "imovel",
            "mappings": [{"selector": "#f_cpf", "label": "CPF", "field_key": "pessoa_cpf_digitos"}],
        })
        assert pm.find_profile_by_url("https://prefeitura.exemplo.gov.br/form/novo")["id"] == saved["id"]
        assert pm.delete_profile(saved["id"]) is True
        print("[OK] SiteProfileManager validado (12 portais oficiais: 7 gratuitos + 5 pagos + CRUD).")


def test_embedded_browser_end_to_end():
    app = QApplication.instance() or QApplication(sys.argv)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        html_path = Path(tmp) / "prefeitura_teste.html"
        html_path.write_text(SAMPLE_PREFEITURA_HTML, encoding="utf-8")

        db = DatabaseManager(Path(tmp) / "db")
        resolver = EntityResolver(db)
        sid = db.create_session("Sessão E2E")
        ext_data = {
            "dados": {
                "tipo": "RG",
                "pessoa": {
                    "nome_completo": "ANA MODELO TESTE",
                    "cpf": "987.654.321-00",
                    "data_nascimento": "20/05/1985",
                    "nome_pais": ["JOSÉ MODELO", "CLARA MODELO"],
                    "uf": "MG",
                },
            },
            "token_map": {},
        }
        db.log_extraction(Path("rg.pdf"), "rg.pdf", "RG", ext_data, session_id=sid)

        prop_data = {
            "dados": {
                "tipo": "CERTIDAO_IMOVEL",
                "imovel": {
                    "matricula": "54321",
                    "cartorio": "1º Ofício",
                    "endereco_completo": "Rua Modelo, 50",
                },
            },
            "token_map": {},
        }
        db.log_extraction(Path("mat.pdf"), "mat.pdf", "CERTIDAO_IMOVEL", prop_data, session_id=sid)

        resolver.ensure_session_resolved(sid)
        persons = db.get_session_persons(sid)
        props = db.get_session_properties(sid)

        webview = QWebEngineView()
        webview.resize(900, 700)
        webview.show()
        bridge = DocFillerWebBridge(db=db)
        bridge.profile_manager = SiteProfileManager(sites_dir=Path(tmp) / "sites")
        bridge.attach_embedded_webview(webview)

        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)

        def _on_loaded(ok):
            if ok and webview.url().isLocalFile():
                QTimer.singleShot(150, loop.quit)

        webview.loadFinished.connect(_on_loaded)
        webview.setUrl(QUrl.fromLocalFile(str(html_path)))
        timer.start(8000)
        loop.exec()

        # 1. Analisa página atual (Inspetor Inteligente)
        scan_json = bridge.scan_current_page(sid, persons[0]["id"], props[0]["id"], False)
        scan_res = json.loads(scan_json)
        assert scan_res["ok"] is True
        assert scan_res["captcha"]["detected"] is True, "Deveria detectar o bloco .g-recaptcha"

        by_sel = {f["selector"]: f for f in scan_res["fields"]}
        assert by_sel["#f_nome"]["field_key"] == "pessoa_nome_completo"
        assert by_sel["#f_cpf"]["field_key"] == "pessoa_cpf_digitos"
        assert by_sel["#f_nasc"]["field_key"] == "pessoa_data_nascimento_iso"
        assert by_sel["#f_mae"]["field_key"] == "pessoa_nome_mae"
        assert by_sel["#f_pai"]["field_key"] == "pessoa_nome_pai"
        assert by_sel["#f_uf"]["field_key"] == "pessoa_uf"
        assert by_sel["#f_mat"]["field_key"] == "imovel_matricula"

        # 2. Executa preenchimento -> deve PAUSAR por causa do CAPTCHA
        exec_res = json.loads(bridge.execute_automation_fill(json.dumps(scan_res["fields"]), False))
        assert exec_res["ok"] is True
        assert exec_res["paused"] is True

        # 3. Retoma preenchimento após "usuário resolver CAPTCHA"
        resume_res = json.loads(bridge.resume_automation_fill())
        assert resume_res["ok"] is True
        assert resume_res["paused"] is False
        assert len(resume_res["result"]["filled"]) == 7
        assert len(resume_res["result"]["failed"]) == 0

        # 4. Verifica valores reais gravados no DOM do QWebEngineView
        drv = EmbeddedBrowserDriver(webview)
        dom_vals = drv._run_js_json("""
            (function(){
                return {
                    nome: document.querySelector('#f_nome').value,
                    cpf: document.querySelector('#f_cpf').value,
                    nasc: document.querySelector('#f_nasc').value,
                    mae: document.querySelector('#f_mae').value,
                    pai: document.querySelector('#f_pai').value,
                    uf: document.querySelector('#f_uf').value,
                    mat: document.querySelector('#f_mat').value
                };
            })()
        """)
        assert dom_vals["nome"] == "ANA MODELO TESTE"
        assert dom_vals["cpf"] == "98765432100"
        assert dom_vals["nasc"] == "1985-05-20"
        assert dom_vals["mae"] == "CLARA MODELO"
        assert dom_vals["pai"] == "JOSÉ MODELO"
        assert dom_vals["uf"] == "MG"
        assert dom_vals["mat"] == "54321"
        print("[OK] Integração E2E no Navegador Embutido (Scan + Pausa CAPTCHA + Retomada + Fill DOM) 100% validada!")


if __name__ == "__main__":
    test_split_parents_and_payload()
    test_profile_manager()
    test_embedded_browser_end_to_end()
    print("\nTODOS OS TESTES DE AUTOMAÇÃO WEB PASSARAM COM SUCESSO.")
