# DocFiller — Extrator Local de Documentos e Automação Web (v2.0.0)

O **DocFiller** é um aplicativo desktop Windows **100% local e offline** construído com **PySide6 (`QWebEngineView` + `QWebChannel`)**, projetado para ler, estruturar e consolidar dados de documentos brasileiros (impressos e manuscritos) e automatizar o preenchimento de formulários e solicitações de certidões em portais públicos e cartórios — **sem dependência de nuvem, sem chave de API e com privacidade absoluta**.

---

## Principais Funcionalidades

### 1. Pipeline Multi-Agente 100% Local (Zero Nuvem / Zero API Key)
- **20+ Tipos de Documentos Brasileiros + Manuscritos:**
  - *Identificação e Civis:* RG, CIN, CNH, CPF, Certidões (Nascimento, Casamento, Óbito), Passaporte, CTPS.
  - *Eleitorais, Militares, Saúde e Educação:* Título de Eleitor, Identidade Funcional, Certificado de Reservista, Cartão SUS, DNE, Carteiras de Conselhos (OAB, CRM, CREA, etc.), Diplomas.
  - *Imobiliários e Cartorários:* Escrituras Públicas, Certidões de Matrícula de Imóvel (com chunker cronológico `R-X` / `Av-X`), Espelho de IPTU e **Fichas/Rascunhos Manuscritos** com múltiplas pessoas e imóveis.
- **OCR Híbrido Local (`RapidOCR PP-OCRv5 Latino` + `PyMuPDF`):**
  - Extração instantânea em PDFs digitais nativos via PyMuPDF.
  - Reconhecimento óptico acelerado via ONNX preservando acentuação em português (`Ç, Ã, Õ, Á, É, Í, Ó, Ú`) e correção automática de orientação (`0°`, `90°`, `180°`, `270°`).
- **Roteamento Inteligente (Determinístico + Ollama Local):**
  - **Agente Determinístico:** Validação de CPF (Módulo 11), RG, datas por extenso em português, filiação e imóveis com resposta instantânea para documentos padronizados.
  - **Ollama Local (`qwen2.5:7b-instruct`):** Estruturador cognitivo com JSON Schema estrito inline, detecção automática de GPU NVIDIA CUDA vs. CPU RAM e inicialização automática do servidor local.
  - **Agente Visão Local (`qwen2.5vl:7b`):** Lê documentos escritos à mão e rascunhos sem formatação diretamente pela imagem, extraindo múltiplas pessoas e múltiplos imóveis de uma única folha.

### 2. Interface Minimalista Estilo Linear / Raycast
- **100% Offline** com **Tema Escuro e Tema Claro**, barra de título nativa Windows 11 e atalhos de teclado (`Ctrl+B`, `Ctrl+F`, `Ctrl+O`, `Ctrl+Z`).
- **Aba Sessões (Pessoas, Imóveis e Documentos):**
  - Consolidação automática de múltiplos documentos em Pessoas e Imóveis por sessão, com detecção e resolução de conflitos.
  - **Filiação separada** (`Nome dos Pais` → `Mãe:` e `Pai:`) com edição independente.
  - **Desfazer (`Undo` / `Ctrl+Z`)** transacional exclusivo para alterações feitas na aba Sessões (até 30 passos).
  - Prévia em alta definição via PyMuPDF com zoom e paginação.
- **Aba Upload — Explorador de Arquivos Integrado + Prévia Rápida:**
  - Explorador nativo do Windows embutido na tela com atalhos rápidos (`Downloads`, `Documentos`, `Área de Trabalho`, `Imagens`, discos locais e **Pastas Fixadas/Favoritas**), filtro automático para PDFs/imagens e ordenação por mais recentes.
  - **Prévia Rápida** com 1 clique + envio imediato (*Click & Push*) com duplo clique, seleção em lote ou arrastar-e-soltar.

### 3. Módulo de Automação Web (Motor Duplo)
- **Navegador Embutido (`QWebEngineView`):** Integrado em split-screen para portais abertos, com **downloads automáticos** salvando certidões direto na pasta `Downloads` e barra inferior de acesso rápido.
- **Chrome Dedicado (Selenium 4):** Abre o Google Chrome real com perfil persistente para portais com login, autenticação no celular ou certificado digital.
- **12 Portais Pré-Configurados** separados em **Certidões Gratuitas** (Portal Extrajudicial TJRJ, Quitação Fiscal RJ, FUNESBOM RJ, PGE RJ, Tributos Federais, Trabalhista CNDT, Justiça Federal TRF2) e **Certidões Pagas** (ONR Registradores, 1º Ofício, 2º Ofício, CENSEC, e-Cartório RJ).
- **Fila de Requisição de Certidões:** Seleção múltipla de portais (incluindo seletor especial de **Comarca e Múltiplas Certidões do TJRJ**), preenchimento automático dos **Dados do Requerente** (salvos apenas localmente) e notificações nativas na barra de tarefas quando houver CAPTCHA para conclusão manual.

---

## Instalação (Windows 10 / 11)

### Opção 1 — Instalador Pronto (Recomendado)
1. Baixe o **`DocFiller_Setup_v2.0.0.exe`** na página de [Releases](https://github.com/PedroMacedo03/Extrator-de-Documentos-DocFiller/releases/latest).
2. Execute o instalador (não requer privilégios de administrador).

> O instalador já inclui Python, PySide6, Chromium embutido, RapidOCR Latino, PyMuPDF e Selenium 4.

### Requisitos Externos Opcionais
- **Ollama + Modelos de IA Local** *(necessário apenas para escrituras longas, matrículas complexas e documentos escritos à mão)*:
  1. Instale o [Ollama](https://ollama.com/download).
  2. Baixe os modelos gratuitos pela aba **Configurações → Baixar Modelos no Ollama** ou pelo terminal:
     ```bash
     ollama pull qwen2.5:7b-instruct
     ollama pull qwen2.5vl:7b
     ```
- **Google Chrome** *(necessário apenas para os portais pagos marcados como Chrome Dedicado)*.

---

### Opção 2 — Execução via Código-Fonte
```bash
git clone https://github.com/PedroMacedo03/Extrator-de-Documentos-DocFiller.git
cd Extrator-de-Documentos-DocFiller
pip install -r requirements.txt
python main.py
```

---

## Estrutura do Projeto

```text
docfiller/
├── main.py                       # Ponto de entrada principal
├── app_gemini.py                 # Janela PySide6 (WebView + Navegador Embutido + Downloads)
├── build.spec / setup.iss        # Empacotamento PyInstaller + Instalador Inno Setup
├── core/
│   ├── paths.py                  # Resolução de caminhos (dev e executável frozen)
│   ├── database_gemini.py        # Persistência SQLite (Sessões, Pessoas, Imóveis, Undo)
│   ├── entity_resolver_gemini.py # Consolidação de Pessoas e Imóveis multi-documento
│   ├── ocr_local_gemini.py       # OCR Híbrido (PyMuPDF + RapidOCR PP-OCRv5 Latino)
│   └── agents/                   # Pipeline local (Segmenter, Deterministic, Chunker, Ollama, Vision)
├── automation/
│   ├── drivers/                  # Motor Duplo (EmbeddedBrowserDriver + ChromeBrowserDriver + DOM JS)
│   ├── payload_builder.py        # Ponte Sessão + Dados do Requerente -> Formulários Web
│   ├── smart_mapper.py           # Inspetor Inteligente de DOM (Regras + Fallback Ollama)
│   └── profile_manager.py        # Gerenciador de Perfis YAML (Gratuitas / Pagas / Presets)
├── ui/
│   ├── state_gemini.py           # Preferências locais persistidas em data/settings.json
│   └── web/                      # Interface Linear/Raycast (index.html, styles.css, app.js, bridge.py)
├── config/sites/                 # Perfis YAML dos 12 portais oficiais
└── tests/                        # Suítes automatizadas (pipeline local, entidades e automação web)
```

---

## Privacidade
Todos os documentos, bancos de dados (`data/docfiller.db`), configurações (`data/settings.json`) e perfis de navegador permanecem **exclusivamente na máquina local do usuário**. Nenhum dado pessoal é enviado para servidores externos ou versionado neste repositório.
