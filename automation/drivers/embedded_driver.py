"""
DocFiller v2.0 — Driver do Navegador Embutido (QWebEngineView Nativo)
=====================================================================
Ideal para sites sem certificado digital A3/extensões (prefeituras, consultas
públicas e formulários abertos). Roda dentro da própria janela do DocFiller,
em segundo plano, sem depender de chromedriver e sem bloqueio de X-Frame-Options.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtWebEngineWidgets import QWebEngineView

from automation.drivers.base_driver import BaseBrowserDriver
from automation.drivers.dom_scripts import (
    DOM_CAPTCHA_CHECK_JS,
    DOM_FILLER_JS,
    DOM_PRESET_STEP_JS,
    DOM_SCANNER_JS,
)


class EmbeddedBrowserDriver(BaseBrowserDriver):
    """Driver que opera diretamente sobre um QWebEngineView dedicado ao site alvo."""

    engine_name = "embedded"

    def __init__(self, webview: QWebEngineView):
        self._webview = webview

    def is_alive(self) -> bool:
        return self._webview is not None

    def navigate(self, url: str) -> bool:
        if not self._webview:
            return False
        target = (url or "").strip()
        if not target:
            return False
        if not target.startswith(("http://", "https://", "file://")):
            target = "https://" + target
        self._webview.setUrl(QUrl(target))
        return True

    def get_current_url(self) -> str:
        if not self._webview:
            return ""
        return self._webview.url().toString()

    def get_page_title(self) -> str:
        if not self._webview:
            return ""
        return self._webview.title() or ""

    def _run_js_sync(self, script: str, timeout_ms: int = 8000) -> Any:
        """Executa JavaScript na página do QWebEngineView e aguarda o resultado sem travar a UI."""
        if not self._webview or not self._webview.page():
            return None

        result_box: Dict[str, Any] = {"done": False, "value": None}
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)

        def _on_result(val: Any):
            result_box["value"] = val
            result_box["done"] = True
            if timer.isActive():
                timer.stop()
            if loop.isRunning():
                loop.quit()

        def _on_timeout():
            if loop.isRunning():
                loop.quit()

        timer.timeout.connect(_on_timeout)
        timer.start(timeout_ms)
        self._webview.page().runJavaScript(script, 0, _on_result)
        if not result_box["done"]:
            loop.exec()
        return result_box["value"]

    def _run_js_json_async(self, expr: str, callback: Callable[[Any], None]) -> None:
        """Executa expressão JS de forma 100% assíncrona (sem QEventLoop aninhado, evitando crashes no QtWebEngine)."""
        if not self._webview or not self._webview.page():
            callback(None)
            return
        clean = expr.strip().rstrip(";")

        def _on_raw(raw: Any):
            if isinstance(raw, str) and raw:
                try:
                    callback(json.loads(raw))
                    return
                except Exception:
                    pass
            callback(raw)

        self._webview.page().runJavaScript(f"JSON.stringify({clean})", 0, _on_raw)

    def scan_and_check_async(self, callback: Callable[[List[Dict[str, Any]], Dict[str, Any]], None]) -> None:
        """Varre campos e verifica CAPTCHA em uma única chamada JS assíncrona (zero travamento/crash)."""
        combined = (
            "(function(){ "
            f"var fields = {DOM_SCANNER_JS.strip().rstrip(';')}; "
            f"var captcha = {DOM_CAPTCHA_CHECK_JS.strip().rstrip(';')}; "
            "return { fields: fields, captcha: captcha }; "
            "})()"
        )

        def _done(res: Any):
            if isinstance(res, dict):
                fields = res.get("fields") if isinstance(res.get("fields"), list) else []
                captcha = res.get("captcha") if isinstance(res.get("captcha"), dict) else {"detected": False, "reason": ""}
                callback(fields, captcha)
            else:
                callback([], {"detected": False, "reason": ""})

        self._run_js_json_async(combined, _done)

    def run_preset_steps_async(
        self,
        steps: List[Dict[str, Any]],
        callback: Callable[[List[Dict[str, Any]]], None],
    ) -> None:
        """
        Executa uma lista de passos sequenciais (abrir mat-select, clicar opção, preencher campo dinâmico)
        usando QTimer.singleShot (100% assíncrono na Main Thread, sem QEventLoop aninhado).
        """
        if not steps:
            callback([])
            return

        logs: List[Dict[str, Any]] = []
        state = {"idx": 0, "skip_next_pick": False}

        def _run_next():
            idx = state["idx"]
            if idx >= len(steps):
                callback(logs)
                return

            step = dict(steps[idx])
            state["idx"] += 1

            # Se o select_dropdown anterior já resolveu via <select> nativo, pula o pick_option seguinte
            if state["skip_next_pick"] and step.get("action") == "pick_option":
                state["skip_next_pick"] = False
                _run_next()
                return
            state["skip_next_pick"] = False

            step_json = json.dumps(step, ensure_ascii=False)
            expr = f"({DOM_PRESET_STEP_JS.strip().rstrip(';')})({step_json})"

            def _on_step_res(res: Any):
                if isinstance(res, dict):
                    logs.append({"step": step.get("action"), "result": res})
                    if step.get("action") == "select_dropdown" and res.get("mode") == "native_select":
                        state["skip_next_pick"] = True
                delay = int(step.get("delay_ms") or 220)
                QTimer.singleShot(delay, _run_next)

            self._run_js_json_async(expr, _on_step_res)

        _run_next()

    def fill_mapped_fields_async(
        self,
        items: List[Dict[str, Any]],
        ignore_captcha: bool,
        callback: Callable[[Dict[str, Any]], None],
    ) -> None:
        """
        Preenche todos os campos normais imediatamente e depois verifica passivamente
        se há CAPTCHA na página para avisar o usuário concluir manualmente.
        """
        payload_json = json.dumps(items, ensure_ascii=False)
        check_cap = "false" if ignore_captcha else "true"
        combined = (
            "(function(){ "
            f"var res = ({DOM_FILLER_JS.strip().rstrip(';')})({payload_json}); "
            "var cap = { detected: false, reason: '' }; "
            f"if ({check_cap}) {{ cap = {DOM_CAPTCHA_CHECK_JS.strip().rstrip(';')}; }} "
            "return { paused: false, captcha: cap, result: res }; "
            "})()"
        )

        def _done(res: Any):
            if isinstance(res, dict):
                callback(res)
            else:
                callback({
                    "paused": False,
                    "captcha": {"detected": False, "reason": ""},
                    "result": {"filled": [], "failed": [{"selector": "", "label": "Página", "error": "Sem resposta do navegador embutido"}]},
                })

        self._run_js_json_async(combined, _done)

    def _run_js_json(self, expr: str, timeout_ms: int = 8000) -> Any:
        """Executa expressão JS retornando JSON string (100% confiável no PySide6 QWebEngineView)."""
        clean = expr.strip().rstrip(";")
        raw = self._run_js_sync(f"JSON.stringify({clean})", timeout_ms=timeout_ms)
        if isinstance(raw, str) and raw:
            try:
                return json.loads(raw)
            except Exception:
                return None
        return raw

    def scan_dom_fields(self) -> List[Dict[str, Any]]:
        res = self._run_js_json(DOM_SCANNER_JS)
        if isinstance(res, list):
            return res
        return []

    def fill_mapped_fields(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        payload_json = json.dumps(items, ensure_ascii=False)
        script = f"({DOM_FILLER_JS})({payload_json})"
        res = self._run_js_json(script)
        if isinstance(res, dict):
            return res
        return {"filled": [], "failed": [{"selector": "", "label": "Página", "error": "Sem resposta do navegador embutido"}]}

    def detect_captcha_or_gate(self) -> Dict[str, Any]:
        res = self._run_js_json(DOM_CAPTCHA_CHECK_JS)
        if isinstance(res, dict):
            return res
        return {"detected": False, "reason": ""}

    def close(self) -> None:
        if self._webview:
            self._webview.setUrl(QUrl("about:blank"))
