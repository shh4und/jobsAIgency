# `job-agent`

Pipeline local em Python + app desktop nativo (**Tauri v2 + React 19 + Typst Rust**) para automatizar a ingestão de vagas (Gmail OAuth2 ou adição manual), extração e limpeza de descrições (Playwright/CDP), triagem em múltiplos estágios (regras determinísticas + TypeSafe Jev + LLM), **motor nativo de currículos bilíngues PT-BR/EN + Cover Letter + Interview Prep** (`src/resume/engine/`, persistido em `data/jobs.db` com renderização instantânea de PDF `swiss-single` via **Typst 0.15.1 em Rust** e fallback Playwright), preenchimento assistido de candidaturas (`browser-use` com **14 playbooks ATS**, visão computacional e Human-in-the-Loop obrigatório) e **Modo Coding Agent (`LLM_PROVIDER=agent`)** operando sem chave OpenRouter via **26 ferramentas determinísticas** (`job-agent-mcp` / `job-agent-tool`).

> Para detalhes técnicos completos, diagramas de arquitetura, API REST/WebSocket (56 rotas), catálogo de 26 tools MCP/CLI e inventário de módulos, veja [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Para validações práticas, dívidas técnicas e backlog, veja [docs/CHECKLIST.md](docs/CHECKLIST.md).

---

## 1. Dependências

### Dependências internas (repositório e ambiente Python)
- **Python `>= 3.12`** e gerenciador **`uv`** (`.venv` + `uv.lock`).
- Pacotes declarados em [`pyproject.toml`](pyproject.toml):
  - `beautifulsoup4`, `lxml` (parse HTML e limpeza de links/JDs)
  - `playwright`, `browser-use` (extração com perfil persistente e agente autônomo em `mode="ultrafast"` com visão; `ANONYMIZED_TELEMETRY=false` por padrão)
  - `httpx`, `openai`, `pydantic`, `pydantic-settings`, `python-dotenv`
  - `google-api-python-client`, `google-auth-oauthlib` (Gmail API OAuth2)
  - `mcp` (servidor `MCPServer` em transporte `stdio` + cliente in-memory do CLI `job-agent-tool`)
  - `pypdf`, `python-docx` (ingestão de currículos e documentos `.pdf`/`.docx`/`.txt`/`.md` nos 2 slots de Currículos Master e no onboarding IA de perfil)
  - `starlette`, `uvicorn`, `websockets` (servidor local REST/WebSocket na porta `8788` e checagem de sessão ATS via CDP)
  - `Pillow` (normalização de imagens do Jev; presente via ambiente `uv`)

### Dependências do App Desktop (`desktop/`)
- **Node.js / npm** (React 19, TypeScript, Vite, Tailwind CSS v4, `@tanstack/react-virtual`, `pdfjs-dist`, `lucide-react` e fontes offline `@fontsource`).
- **Rust / Cargo + Tauri v2** (shell nativo `desktop/src-tauri` com sidecar automático do backend Python em `127.0.0.1:8788`, **motor PDF embutido `typst 0.15.1` + binário `job-agent-typst-pdf --serve`**, notificações nativas e `tauri-plugin-opener`).

### Dependências externas (serviços e binários)
- **Conta OpenRouter (`OPENROUTER_API_KEY`) — opcional se usar o Modo Coding Agent (`LLM_PROVIDER=agent`):**
  - Chat Completions para triagem (`TRIAGE_MODEL`), adaptação/extração/tradução de CV, Cover Letter, Interview Prep e extração de perfil (`TAILORING_MODEL`), além do agente de navegador multimodal (`BROWSER_AGENT_MODEL`);
  - Decisions API (`/api/alpha/decisions`) para **TypeSafe Jev** (`~typesafe/jev-latest`).
- **Google Cloud / Gmail API (opcional se adicionar vagas manualmente):** credencial OAuth2 Desktop App (`credentials.json`) e caixa com marcador configurado em `GMAIL_QUERY` (padrão `label:vagas is:unread`).
- **Chromium instalado localmente:** executável (`/usr/bin/chromium` ou Chromium do Playwright via `uv run playwright install chromium`) com perfil persistente autenticado nos portais (LinkedIn, Glassdoor, Indeed, Gupy, Sólides, Jobbol, InfoJobs, Ashby, etc.). Suporta reuso automático via CDP (`BROWSER_CDP_PORT=9222` / `DevToolsActivePort`) e atua como fallback de renderização PDF quando `PDF_ENGINE=playwright` ou sem binário Typst compilado.

---

## 2. Instalação e Configuração do Ambiente

### 2.1. Clonar e instalar dependências Python e Desktop

```bash
git clone <url-do-repositorio> job-agent
cd job-agent
uv sync
```

Se ainda não possuir Chromium gerenciado pelo Playwright (ou caso não use `/usr/bin/chromium`):

```bash
uv run playwright install chromium
```

Para utilizar o **App Desktop Tauri** (e compilar o motor PDF instantâneo Typst em Rust):

```bash
npm --prefix desktop install
```

### 2.2. Credenciais Gmail (OAuth2), Currículos Master e Perfil do Candidato

1. *(Opcional — para `ingest` automático via Gmail)* Coloque o arquivo OAuth Desktop App baixado do Google Cloud Console em `credentials.json` na raiz do projeto (escopo usado: `gmail.modify`). Na primeira execução de `ingest`, o navegador abrirá para autorizar e gerará `token.json`. Você também pode adicionar vagas manualmente pela interface (`+ Adicionar vaga`) sem configurar o Gmail.
2. Cadastre seus 2 **Currículos Master (`PT-BR` e `EN`)** na área **Currículos Master** do App Desktop (upload `.pdf`/`.docx`/`.txt`/`.md`, colagem de texto/Markdown ou tradução cruzada `PT-BR ↔ EN` → extração estruturada via LLM ou Coding Agent → revisão no editor visual drag-and-drop com preview PDF `swiss-single`). Eles ficam persistidos diretamente em `data/jobs.db` (`master_resumes`) para roteamento bilíngue automático no `build-cv`.
3. Crie `data/perfil.json` copiando [`data/perfil.example.json`](data/perfil.example.json) ou usando o **Gerador de Perfil com IA** na página **Perfil** (deriva o rascunho a partir de **1 Master CV** + até **2 documentos complementares** + **texto livre de contexto**, com checklist obrigatório de revisão dos campos essenciais e backup automático ao salvar).
4. Abra o perfil persistente do Chromium configurado em `CHROMIUM_USER_DATA_DIR` (ou pelo botão **Abrir Chromium** da interface desktop, que já habilita a porta CDP `9222`) e faça login manualmente nos portais desejados antes da primeira execução.

### 2.3. Variáveis de Ambiente (`.env`)

Copie o template versionado [`.env.example`](.env.example) para `.env` na raiz (ignorado pelo Git) e preencha os campos necessários. Principais variáveis definidas em `Settings` ([`src/config.py`](src/config.py)):

```dotenv
# Privacidade / Telemetria (desativada por padrão antes de importar browser_use)
ANONYMIZED_TELEMETRY=false

# Provedor LLM: "openrouter" (automático via API) ou "agent" (Modo Coding Agent sem API key)
LLM_PROVIDER=openrouter

# Obrigatórias (OPENROUTER_API_KEY é dispensável quando LLM_PROVIDER=agent)
OPENROUTER_API_KEY=sk-or-...
CHROMIUM_USER_DATA_DIR=/home/seu-usuario/.config/chromium-job-agent

# Modelos e Concorrência (defaults calibrados por benchmarks)
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
TRIAGE_MODEL=deepseek/deepseek-v4.1-flash-1214
TRIAGE_CONCURRENCY=4
TRIAGE_MIN_SCORE=65.0
TRIAGE_MAX_REQUIRED_YEARS=4
TRIAGE_MAX_TOKENS=1600
TRIAGE_REASONING_MODE=effort_none               # effort_none | enabled_false | off
TRIAGE_MIN_JD_CHARS_HITL=1000
TRIAGE_CROSS_CITY_DEDUP_SIMILARITY=0.85

# Agente de Navegador (apply)
BROWSER_AGENT_MODEL=mistralai/mistral-5-flash
BROWSER_AGENT_MODE=ultrafast
BROWSER_AGENT_USE_VISION=true
BROWSER_AGENT_MAX_STEPS=50
BROWSER_AGENT_REASONING_MODE=effort_none        # effort_none | enabled_false | default
MAX_DAILY_APPLICATIONS=10

# TypeSafe Jev (System 1)
JEV_ENABLED=true
JEV_MODEL=~typesafe/jev-latest
JEV_TRIAGE_MODE=pre_filter                      # pre_filter | only
JEV_PREFILTER_MIN_SCORE=0.35
JEV_CONCURRENCY=8
JEV_BROWSER_GUARD_ENABLED=true

# Motor Nativo de Currículos, Career Kit e PDF Instantâneo (Typst Rust / Playwright)
TAILORING_MODEL=anthropic/claude-haiku-5.5
TAILORING_PROMPT_ID=nudge                       # nudge | keywords | full | heavy
TAILORING_REASONING_MODE=effort_none            # effort_none | enabled_false | off
PDF_ENGINE=auto                                 # auto | typst | playwright
BUILD_CV_PRECHECK_EXPIRED=true

# Chromium / CDP / Scraper (HEADLESS=false evita bloqueios Cloudflare no Glassdoor)
CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium
BROWSER_CDP_PORT=9222
HEADLESS=false
SCRAPER_MIN_DELAY_SECONDS=3.0
SCRAPER_MAX_DELAY_SECONDS=8.0
SCRAPER_NAV_TIMEOUT_MS=45000

# Gmail, Câmbio (USD/EUR + IOF) e Logs de Sessão
GMAIL_QUERY=label:vagas is:unread
USD_BRL_FALLBACK_RATE=5.5
EUR_BRL_FALLBACK_RATE=6.2
FX_IOF_PCT=3.5
SESSION_LOGS_ENABLED=true
```

---

## 3. Como Rodar o Pipeline, o App Desktop e o Modo Coding Agent

### 3.1. App Desktop Nativo (Tauri v2 + Editorial UI v2)

```bash
# Inicia a janela desktop nativa, compila/usa o motor Typst Rust e sobe o sidecar Python (127.0.0.1:8788)
npm --prefix desktop run tauri dev
```

O app desktop organiza **9 áreas** em **3 grupos semânticos** na barra lateral recolhível (`Ctrl+B`), com **Central de Notificações** na `TopBar`, `ToastStack` empilhável, guarda global de alterações não salvas (`unsaved changes`), padronização de datas `BR`/`USA` (`dateFormat.ts`) e `LiveLogDrawer` alternável (`Ctrl+\``):

- **Operação**
  - **Dashboard:** funil em 2 camadas, cota diária, médias Match/ATS, disparo de pipeline completo ou **sequências multi-etapa** com `Parâmetros avançados` recolhíveis, seletor de `job_id` com navegação por teclado e **Relatório Estruturado** (`SessionReportView`) da última execução.
  - **Vagas:** lista virtualizada recolhível (`[`), **adição manual de vaga** (por link ou link + descrição), ordenação (`NULLS LAST`), popover `Filtros (N)` (plataformas dinâmicas, PDF, duplicatas), selo de duplicata dispensável no hover, seleção múltipla e troca de status em massa, além do inspector em **4 sub-abas** (`Visão Geral & JD`, `Currículo PDF`, `Cover Letter` e `Interview Prep`).
  - **Revisão HITL:** fila lateral recolhível (`[`) com micro-navegador `◀ i/N ▶`, alerta consolidado de bloqueadores, sub-abas `Job Description` | `Triagem & Gaps`, preview PDF com toolbar unificada, mini-popovers de decisão (`Confirmar envio` / `Aprovada` para HITL de triagem / `Descartar`), retry direcionado e atalhos (`j`/`k`, `1`/`2`/`3`, `o`).
  - **Perguntas / Q&A:** base `form_questions` com busca FTS5, filtros por categoria/idioma, edição rápida (`Ctrl+Enter`), exclusão protegida por confirmação e reuso automático com priorização por empresa no `apply`.
- **Candidato**
  - **Currículos Master:** gestão dos 2 slots (`PT-BR` e `EN`), upload/colagem/tradução cruzada, extração estruturada via LLM com anti-alucinação, editor visual drag-and-drop (Pointer Events), presets `swiss-single` (preset unificado **`Padrão`**, *Clássico Suíço*, *Moderno Sans*), live preview PDF instantâneo via Typst Rust (double-buffered) e exportação direta para `~/Downloads`.
  - **Perfil:** editor organizado em **6 sub-abas** (*Identidade & Links*, *Carreira & Experiência*, *Salário & Disponibilidade* com toggles PJ/USD/EUR, *Diversidade*, *Regras & Q&A* e *JSON*), modal **Gerar Perfil com IA** e checklist clicável de campos essenciais.
- **Sistema**
  - **Custos & Créditos:** consolidação de gastos USD e tokens por etapa (`STAGE_META`), modelo e período (`llm_usage_events`), **conversor USD → BRL embutido** (cache SQLite com limite rígido de 1 requisição externa/dia e **IOF configurável**, ex.: `~ R$ 19,10`), cross-filtering por `share%`, saldo OpenRouter e backfill de sessões antigas.
  - **Sessões & Logs:** histórico de sessões com **aba prioritária `Relatório`** (`report.json` via `SessionReportView`), logs `session.jsonl` com filtros server-side e paginação unificada, e inspeção de artefatos JSON em `pages/`.
  - **Configurações:** 4 abas — **Contas & Serviços** (com alternador 1-clique **`OpenRouter API` ↔ `Coding Agent`**, guia de snippet MCP/CLI e CTAs diretos de diagnóstico), **Aparência** (6 temas, 4 escalas `rem` e fontes offline), **Notificações** (preferências in-app, desktop nativo e som sutil) e **Variáveis `.env`** (accordions pesquisáveis com rótulos em português humano).

### 3.2. Modo Coding Agent (`LLM_PROVIDER=agent` — sem API Key OpenRouter)

Quando `LLM_PROVIDER=agent` (ativável em **Configurações → Contas & Serviços** ou no `.env`), você delega todo o raciocínio de IA para seu agente de código favorito (**Claude Code, Codex, Antigravity, Cursor**, etc.), enquanto o `job-agent` executa todas as operações determinísticas (validação Pydantic, preservação anti-alucinação, pontuação ATS, auditoria de escrita, persistência em `data/jobs.db` / `data/perfil.json` e renderização instantânea de PDF):

- **Instruções e Skill versionadas:** [`AGENTS.md`](AGENTS.md) e [`.claude/skills/job-agent/SKILL.md`](.claude/skills/job-agent/SKILL.md).
- **26 ferramentas determinísticas via duas interfaces idênticas:**
  ```bash
  # CLI determinístico (JSON puro em stdout; suporta @arquivo e chave:=json)
  ./scripts/job-agent-tool --help
  ./scripts/job-agent-tool get_agent_status
  # ou
  uv run main.py tool list_jobs status=JD_FETCHED

  # Servidor MCP em transporte stdio (para registrar no seu cliente MCP)
  ./scripts/job-agent-mcp
  # ou
  uv run main.py mcp
  ```
- **Integração na UI Desktop:** ao clicar em qualquer ação de IA (Triagem, Build CV, Extrair/Traduzir Master CV, Gerar Perfil, Cover Letter, Interview Prep, Responder Perguntas ou Revisão HITL), a interface abre o **`AgentPromptDialog`** com um prompt contextualizado pronto para copiar e colar no seu coding agent, mantendo etapas determinísticas (`ingest`, `fetch-jd`, re-exportação de PDF) operando normalmente.

### 3.3. Execução via CLI (etapa por etapa)

```bash
# 1. Fase 1: Ler e-mails não lidos (label:vagas), resolver links e salvar vagas NEW no SQLite
uv run main.py ingest [--max-emails 10] [--no-mark-read]

# 2. Fase 2.1: Abrir vagas NEW no Chromium, extrair JD/datas e filtrar títulos incompatíveis
uv run main.py fetch-jd [--max-jobs 50] [--job-id <id>] [--headless | --no-headless]

# 3. Fase 2.2: Triagem Stage 0 -> Jev -> TRIAGE_MODEL (TRIAGED_IN / TRIAGED_OUT)
uv run main.py triage [--max-jobs 30] [--job-id <id>] [--concurrency 4]

# 4. Fase 2.3: Motor nativo de CV (OpenRouter direto + PDF Typst Rust / Playwright -> CV_READY)
uv run main.py build-cv [--max-jobs 5] [--job-id <id>]

# 5. Fase 3: Candidatura assistida via browser-use (para no HITL antes do envio por padrão)
uv run main.py apply [--max-jobs 1] [--job-id <id>] [--dry-run] [--retry-hitl] [--retry-errors] [--auto-submit] [--no-interactive]
```

### 3.4. Comandos auxiliares e scripts

```bash
# Executa etapas 1 -> 4 em sequência
uv run main.py pipeline [--max-emails 10] [--max-jobs 20] [--concurrency 4] [--no-mark-read] [--headless | --no-headless]

# Auditoria resumida do banco data/jobs.db
uv run main.py status [--limit 10]

# Servidor local Starlette REST + WebSocket (usado pelo App Desktop Tauri)
uv run main.py serve [--host 127.0.0.1] [--port 8788]

# Servidor MCP stdio e CLI determinístico (26 tools)
uv run main.py mcp
uv run main.py tool <ferramenta> [chave=valor | chave:=json | @arquivo.json]

# Migração humanizada de nomes de PDFs em data/resumes/
uv run main.py migrate-pdf-names [--dry-run | --apply]
```

Flags globais disponíveis antes do subcomando: `--log-level {DEBUG,INFO,WARNING,ERROR}`, `--log-format {text,json}`, `--no-session-log`.
Por padrão, cada execução cria uma sessão completa em `data/logs/sessions/<timestamp>_<cmd>_<pid>/` (`session.jsonl`, `report.json` quando executada via servidor/UI e `pages/*.json`).

Scripts auxiliares e de benchmark em `scripts/`:
- [`scripts/job-agent-tool`](scripts/job-agent-tool) e [`scripts/job-agent-mcp`](scripts/job-agent-mcp) — wrappers executáveis do Modo Coding Agent;
- [`scripts/migrate_resume_matcher_db.py`](scripts/migrate_resume_matcher_db.py) — utilitário de migração única de bancos legados `resume_matcher.db` para `data/jobs.db` (com `--dry-run` e backup automático);
- [`scripts/benchmark_triage_models.py`](scripts/benchmark_triage_models.py) — calibração de modelos na Triagem Stage 2;
- [`scripts/benchmark_tailoring_models.py`](scripts/benchmark_tailoring_models.py) — benchmark de modelos e estratégias (`prompt_id`) de tailoring;
- [`scripts/apply_ats_mock_server.py`](scripts/apply_ats_mock_server.py), [`scripts/discover_apply_vision_models.py`](scripts/discover_apply_vision_models.py) e [`scripts/benchmark_apply_models.py`](scripts/benchmark_apply_models.py) — suíte sintética dual-port (cenários S1–S13) e descoberta/avaliação de VLMs para a etapa `apply`.

---

## 4. Testes Automatizados

O repositório conta com **557 testes automatizados** distribuídos entre backend Python, frontend React e shell Rust/Typst:

```bash
# Backend, motor nativo de CV, API e pipeline Python (400 testes em 46 arquivos)
.venv/bin/python -m unittest discover -s tests -v

# Frontend React / TypeScript (148 testes em 33 arquivos + typecheck + build)
npm --prefix desktop run typecheck
npm --prefix desktop test
npm --prefix desktop run build

# Shell nativo Rust / Tauri + motor PDF Typst (9 testes unitários)
cargo test --offline --manifest-path desktop/src-tauri/Cargo.toml
```

> **Nota de ambiente:** 3 testes de navegador real em `tests/test_phase2.py` abrem o Chromium em modo `--headless`. Em ambientes com sandbox restrito (onde o Chromium pode falhar com `SIGTRAP`), execute a suíte Python no ambiente local padrão com suporte ao binário do Chromium.

---

## 5. Versionamento

- O projeto adota **Semantic Versioning (`MAJOR.MINOR.PATCH`)**, com a versão canônica definida em [`pyproject.toml`](pyproject.toml) e sincronizada em [`desktop/package.json`](desktop/package.json), [`desktop/src-tauri/Cargo.toml`](desktop/src-tauri/Cargo.toml) e [`desktop/src-tauri/tauri.conf.json`](desktop/src-tauri/tauri.conf.json) (atual: **`0.3.0`**).
  - **`PATCH` (`0.3.x`):** correções de bugs, ajustes de seletores/prompts e melhorias sem quebra de fluxo ou schema.
  - **`MINOR` (`0.x.0`):** novas funcionalidades compatíveis (motor nativo de CV/Typst, Modo Coding Agent, novos provedores ATS, páginas da UI, flags CLI, tools MCP).
  - **`MAJOR` (`x.0.0`):** mudanças incompatíveis em schema de banco (`jobs.db`), formato de `CandidateProfile` ou contratos públicos da CLI/API/MCP.
- Releases estáveis devem ser marcadas com tag anotada na `main` (ex.: `git tag -a v0.3.0 -m "Release 0.3.0"`).

---

## 6. Fluxo de Git, Branches e Regras de Pull Request

### Criação e nomeação de branches
- A branch **`main`** deve permanecer sempre estável e deployável; **nunca commite diretamente na `main`**.
- Crie sempre uma branch dedicada a partir da `main` atualizada seguindo os prefixos:
  - `feat/<descricao-curta>` — nova funcionalidade (ex.: `feat/fut5-coding-agent-mode`)
  - `fix/<descricao-curta>` — correção de bug (ex.: `fix/inhire-phone-ddi`)
  - `docs/<descricao-curta>` — documentação
  - `refactor/<descricao-curta>` — refatoração sem mudança de comportamento
  - `chore/<descricao-curta>` — manutenção, dependências ou tooling

```bash
git checkout main && git pull --ff-only
git checkout -b feat/nome-da-feature
```

### Padrão de commits
- Utilize **Conventional Commits** em inglês e no imperativo, com escopo opcional:
  - `feat(resume-engine): add Typst Rust PDF engine and Career Kit`
  - `fix(scraper): strip LinkedIn sidebar noise from raw_jd`
  - `docs: update README and architecture for v0.3.0`
  - `test(apply): cover post-hitl submission confirmation`

### Regras de Pull Request (PR)
Antes de abrir ou aprovar um PR para a `main`:
1. **Escopo focado:** um objetivo claro por PR; descreva o problema, a solução adotada e eventuais mudanças em variáveis `.env` ou schema SQLite.
2. **Qualidade e testes obrigatórios:**
   - Toda a suíte aplicável (`.venv/bin/python -m unittest discover -s tests -v`, `npm --prefix desktop test`, `npm --prefix desktop run typecheck`, `npm --prefix desktop run build` e `cargo test --offline --manifest-path desktop/src-tauri/Cargo.toml`) deve passar **100%** após o último commit (incluindo testes novos para novas regras/correções).
   - Se a mudança alterar scraping ao vivo, triagem, `apply` ou a UI desktop, documente no PR o resultado do teste manual/log de sessão correspondente.
3. **Segurança e higiene de arquivos (verificação obrigatória):**
   - **Nunca** inclua `.env`, `credentials.json`, `token.json`, `data/jobs.db`, `data/perfil.json`, `data/resumes/`, `data/logs/` nem `data/.work/` no commit.
   - Confira `git diff` garantindo ausência de chaves de API, dados pessoais (`PII`) ou paths sensíveis hardcoded.
4. **Revisão e merge:** todo PR exige revisão completa das alterações e atualização limpa com `main` (preferencialmente **Squash and merge** ou merge commit sem conflitos) antes da remoção da branch de trabalho.

---

## 7. Licença e Avisos de Terceiros

- **Licença do projeto:** **A definir.** Os termos de licenciamento deste repositório serão escolhidos e adicionados em um arquivo `LICENSE` futuramente.
- **Componentes de terceiros:** módulos derivados do motor de currículos em `src/resume/engine/` seguem a licença Apache 2.0 conforme documentado em [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) e [`LICENSES/Apache-2.0-Resume-Matcher.txt`](LICENSES/Apache-2.0-Resume-Matcher.txt).
