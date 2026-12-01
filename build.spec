# -*- mode: python ; coding: utf-8 -*-
"""
DocFiller v2.0.0 — PyInstaller Build Specification (100% Local e Limpo)
=======================================================================
Empacota a versão standalone Windows (.exe) no modo --onedir, incluindo:
  - Interface Linear/Raycast (PySide6 + QWebEngineView + QWebChannel + ui/web)
  - RapidOCR ONNX + modelo latino PP-OCRv5 (sem nenhum dado pessoal ou banco)
  - PyMuPDF, Pydantic, Requests, PyYAML e Selenium 4 (Chrome Dedicado)
  - Exclui estritamente data/, settings.json, docfiller.db e perfis de navegador.
"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, collect_dynamic_libs

block_cipher = None
BASE_DIR = Path.cwd()

datas = []
binaries = []
hiddenimports = []

# 1. Interface Web Local (HTML/CSS/JS — 100% offline)
web_dir = BASE_DIR / "ui" / "web"
if web_dir.exists():
    for fname in ("index.html", "styles.css", "app.js"):
        fpath = web_dir / fname
        if fpath.is_file():
            datas += [(str(fpath), "ui/web")]

# 2. PySide6 WebEngine / WebChannel + QFluentWidgets (módulos auxiliares importados)
datas += collect_data_files("qfluentwidgets")
hiddenimports += [
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebChannel",
    "PySide6.QtPrintSupport",
]

# 3. PyMuPDF (fitz)
datas += collect_data_files("pymupdf")
binaries += collect_dynamic_libs("pymupdf")
hiddenimports += ["fitz", "pymupdf", "fitz._fitz"]

# 4. RapidOCR ONNX + ONNXRuntime + Modelo Latino PP-OCRv5
datas += collect_data_files("rapidocr_onnxruntime")
hiddenimports += collect_submodules("rapidocr_onnxruntime")
datas += collect_data_files("onnxruntime")
binaries += collect_dynamic_libs("onnxruntime")
hiddenimports += collect_submodules("onnxruntime")

rapidocr_models_dir = BASE_DIR / "bin" / "rapidocr_models"
if rapidocr_models_dir.exists():
    datas += [(str(rapidocr_models_dir), "rapidocr_models")]

# 5. Selenium 4 (para Chrome Dedicado — CENSEC, ONR, 1º Ofício, e-Cartório)
datas += collect_data_files("selenium")
hiddenimports += collect_submodules("selenium")

# 6. Certifi, Requests, Pydantic, YAML, PIL
try:
    import certifi
    datas += [(certifi.where(), "certifi")]
except ImportError:
    pass

hiddenimports += collect_submodules("pydantic")
hiddenimports += collect_submodules("pydantic_core")
hiddenimports += [
    "PIL", "PIL.Image", "yaml", "sqlite3", "requests", "urllib3", "cv2", "numpy", "pyclipper", "shapely",
    "core.paths",
    "core.database_gemini",
    "core.entity_resolver_gemini",
    "core.ocr_local_gemini",
    "core.models_gemini",
    "core.agents",
    "core.agents.orchestrator",
    "core.agents.segmenter_agent",
    "core.agents.deterministic_agent",
    "core.agents.ollama_agent",
    "core.agents.vision_agent",
    "core.agents.chunker",
    "core.agents.date_parser_br",
    "automation.payload_builder",
    "automation.profile_manager",
    "automation.smart_mapper",
    "automation.drivers.base_driver",
    "automation.drivers.dom_scripts",
    "automation.drivers.embedded_driver",
    "automation.drivers.chrome_driver",
    "ui.state_gemini",
    "ui.web.bridge",
    "ui.sessions.entity_panel",
    "ui.sessions.session_list_panel",
    "ui.sessions_page_gemini",
]

# 7. Tesseract portátil (se presente como fallback secundário)
tesseract_bin_dir = BASE_DIR / "bin" / "tesseract"
if tesseract_bin_dir.exists():
    datas += [(str(tesseract_bin_dir), "tesseract")]

a = Analysis(
    ["main.py"],
    pathex=[str(BASE_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "scipy",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "pygame",
        "pytest",
        "google.genai",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DocFiller",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="DocFiller",
)
