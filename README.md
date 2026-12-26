# `job-agent`

Pipeline local em Python + app desktop nativo (**Tauri v2 + React 19**) para automatizar a ingestão de alertas de vagas (Gmail), extração e limpeza de descrições (Playwright), triagem em múltiplos estágios (regras determinísticas + TypeSafe Jev + LLM via OpenRouter), geração de currículos PDF adaptados bilíngues PT-BR/EN ([Resume-Matcher](../Resume-Matcher)) e preenchimento assistido de candidaturas (`browser-use` com playbooks modulares por ATS, visão computacional e Human-in-the-Loop obrigatório).

> Para detalhes técnicos completos, arquitetura, API REST/WebSocket e inventário de módulos, veja [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Para validações práticas, dívidas técnicas e backlog, veja [docs/CHECKLIST.md](docs/CHECKLIST.md).

---

## 1. Dependências

### Dependências internas (repositório e ambiente Python)
- **Python `>= 3.12`** e gerenciador **`uv`** (`.venv` + `uv.lock`).
- Pacotes declarados em [`pyproject.toml`](pyproject.toml):
  - `beautifulsoup4`, `lxml` (parse HTML e limpeza de links/JDs)
  - `playwright`, `browser-use` (extração com perfil persistente e agente autônomo em `mode="ultrafast"` com visão)
  - `httpx`, `openai`, `pydantic`, `pydantic-settings`, `python-dotenv`
  - `google-api-python-client`, `google-auth-oauthlib` (Gmail API OAuth2)
  - `mcp` (servidor `MCPServer` em transporte `stdio`)
  - `starlette`, `uvicorn`, `websockets` (servidor local REST/WebSocket na porta `8788`, proxy local no-think e checagem de sessão ATS via CDP)
  - `Pillow` (normalização de imagens do Jev; presente via ambiente `uv`)
- **Proxy local OpenRouter no-think:** [`scripts/openrouter_nothink_proxy.py`](scripts/openrouter_nothink_proxy.py) (iniciado automaticamente na porta `8787` antes do Resume-Matcher e com registro de custos em `data/openrouter_proxy_usage.jsonl`).

### Dependências do App Desktop (`desktop/`)
- **Node.js / npm** (React 19, TypeScript, Vite, Tailwind CSS v4, `@tanstack/react-virtual`, `pdfjs-dist`, `lucide-react` e fontes offline `@fontsource`).
- **Rust / Cargo + Tauri v2** (shell nativo `desktop/src-tauri` com sidecar automático do backend Python em `127.0.0.1:8788`, notificações nativas e `tauri-plugin-opener`).

### Dependências externas (serviços, binários e repositório irmão)
- **Conta OpenRouter (`OPENROUTER_API_KEY`):**
  - Chat Completions para triagem (`TRIAGE_MODEL`), adaptação de CV (`RESUMEMATCHER_MODEL`) e agente de navegador multimodal (`BROWSER_AGENT_MODEL`);
  - Decisions API (`/api/alpha/decisions`) para **TypeSafe Jev** (`~typesafe/jev-latest`).
- **Google Cloud / Gmail API:** credencial OAuth2 Desktop App (`credentials.json`) e caixa com marcador configurado em `GMAIL_QUERY` (padrão `label:vagas is:unread`).
- **Chromium instalado localmente:** executável (`/usr/bin/chromium` ou Chromium do Playwright via `uv run playwright install chromium`) com perfil persistente autenticado nos portais (LinkedIn, Glassdoor, Indeed, Gupy, Sólides, Jobbol, InfoJobs). Suporta reuso automático via CDP (`BROWSER_CDP_PORT=9222` / `DevToolsActivePort`).
- **Resume-Matcher (repositório irmão) + Node.js/npm:**
  - Esperado por padrão em `../Resume-Matcher` (`apps/backend` via `uv run app` na porta `8000` e `apps/frontend` via `npm run start`/`dev` na porta `3000`).
  - Configure `api_base` no Resume-Matcher para `http://127.0.0.1:8787/api/v1` para que o proxy force reasoning desativado (`OPENROUTER_PROXY_REASONING_MODE`) e registre telemetria de custos.

---

## 2. Instalação e Configuração do Ambiente

### 2.1. Clonar e instalar dependências Python

```bash
git clone <url-do-repositorio> job-agent
cd job-agent
uv sync
```

Se ainda não possuir Chromium gerenciado pelo Playwright (ou caso não use `/usr/bin/chromium`):

```bash
uv run playwright install chromium
```

Para utilizar também o **App Desktop Tauri**:

```bash
npm --prefix desktop install
```

### 2.2. Credenciais Gmail (OAuth2) e Perfil do Candidato

1. Coloque o arquivo OAuth Desktop App baixado do Google Cloud Console em `credentials.json` na raiz do projeto (escopo usado: `gmail.modify`). Na primeira execução de `ingest`, o navegador abrirá para autorizar e gerará `token.json`.
2. Crie `data/perfil.json` seguindo o schema v2 de `CandidateProfile` em [`src/config.py`](src/config.py) (inclua `personal.zip_code`, `personal.phone` em formato E.164 ex.: `+5579999999999`, `tech_stack`, `salary`, `location`, `diversity`, `target_seniority` e `strict_constraints`). Você também pode editá-lo visualmente na página **Perfil** do App Desktop.
3. Opcionalmente, adicione seu currículo base em Markdown em `data/base_cv.md` ou configure `RESUMEMATCHER_MASTER_RESUME_ID_PT` e `RESUMEMATCHER_MASTER_RESUME_ID_EN` no `.env` para roteamento bilíngue automático no `build-cv`.
4. Abra o perfil persistente do Chromium configurado em `CHROMIUM_USER_DATA_DIR` (ou pelo botão **Abrir Chromium** da interface desktop, que já habilita a porta CDP `9222`) e faça login manualmente nos portais desejados antes da primeira execução.

### 2.3. Variáveis de Ambiente (`.env`)

Crie o arquivo `.env` na raiz (ignorado pelo Git). Variáveis principais definidas em `Settings` ([`src/config.py`](src/config.py)):

```dotenv
# Obrigatórias
OPENROUTER_API_KEY=sk-or-...
CHROMIUM_USER_DATA_DIR=/home/seu-usuario/.config/chromium-job-agent

# Modelos e Concorrência (opcionais — defaults calibrados mostrados)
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

# Chromium / CDP / Scraper (HEADLESS=false evita bloqueios no Glassdoor)
CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium
BROWSER_CDP_PORT=9222
# BROWSER_CDP_URL=http://127.0.0.1:9222
HEADLESS=false
SCRAPER_MIN_DELAY_SECONDS=3.0
SCRAPER_MAX_DELAY_SECONDS=8.0
SCRAPER_NAV_TIMEOUT_MS=45000

# Resume-Matcher & Proxy Local No-Think
RESUMEMATCHER_URL=http://127.0.0.1:8000
RESUMEMATCHER_BACKEND_DIR=../Resume-Matcher/apps/backend
RESUMEMATCHER_FRONTEND_URL=http://127.0.0.1:3000
RESUMEMATCHER_FRONTEND_DIR=../Resume-Matcher/apps/frontend
RESUMEMATCHER_AUTOSTART_FRONTEND=true
RESUMEMATCHER_MODEL=anthropic/claude-haiku-5.5
RESUMEMATCHER_PROMPT_ID=nudge                   # nudge | keywords | full | heavy
# RESUMEMATCHER_MASTER_RESUME_ID_PT=<uuid-pt>
# RESUMEMATCHER_MASTER_RESUME_ID_EN=<uuid-en>
BUILD_CV_PRECHECK_EXPIRED=true
OPENROUTER_PROXY_AUTOSTART=true
OPENROUTER_PROXY_URL=http://127.0.0.1:8787
OPENROUTER_PROXY_REASONING_MODE=effort_none     # effort_none | enabled_false

# Gmail, Câmbio e Logs
GMAIL_QUERY=label:vagas is:unread
USD_BRL_FALLBACK_RATE=5.5
SESSION_LOGS_ENABLED=true
```

---

## 3. Como Rodar o Pipeline e o App Desktop

### 3.1. App Desktop Nativo (Tauri v2 + UI Editorial)

```bash
# Inicia a janela desktop nativa e sobe automaticamente o sidecar Python (127.0.0.1:8788)
npm --prefix desktop run tauri dev
```

O app desktop oferece 8 áreas principais (barra lateral recolhível via `Ctrl+B` e drawer de logs em tempo real via `Ctrl+\``):
- **Dashboard:** métricas do funil, cota diária, médias Match/ATS, disparo de etapa única ou **sequências multi-etapa** e seletor de `job_id` alvo.
- **Vagas:** listagem virtualizada (`@tanstack/react-virtual`), busca/filtros, edição inline de título/empresa, indicador de possíveis duplicatas, datas de publicação/expiração, preview PDF (`pdfjs-dist`) e re-exportação rápida.
- **Revisão HITL:** fila `HITL_PENDING` com chips de bloqueadores, preview fit-width do PDF, abertura no Chromium persistente e retry direcionado.
- **Perguntas:** base de conhecimento (`form_questions` + FTS5) das perguntas abertas coletadas pelo agente para reuso automático em candidaturas futuras.
- **Sessões:** inspeção paginada de `session.jsonl` e artefatos JSON em `pages/`.
- **Custos:** consolidação de gastos USD e tokens por etapa, modelo e período (`llm_usage_events`), consulta de créditos OpenRouter e backfill a partir de logs antigos.
- **Perfil:** editor visual completo do `CandidateProfile` v2 (incluindo `diversity`, `familiar_concepts` e pretensão BRL/USD).
- **Configurações:** controle de contas e serviços locais (iniciar/parar/reiniciar proxy `:8787` e Resume-Matcher `:8000/:3000`), aba **Aparência** (6 temas — 5 escuros e 1 claro *Papel Jornal*, 4 escalas `rem` e fontes offline) e editor seguro de variáveis `.env`.

### 3.2. Execução via CLI (etapa por etapa)

```bash
# 1. Fase 1: Ler e-mails não lidos (label:vagas), resolver links e salvar vagas NEW no SQLite
uv run main.py ingest [--max-emails 10] [--no-mark-read]

# 2. Fase 2.1: Abrir vagas NEW no Chromium, extrair JD/datas e filtrar títulos incompatíveis
uv run main.py fetch-jd [--max-jobs 50] [--job-id <id>] [--headless | --no-headless]

# 3. Fase 2.2: Triagem Stage 0 -> Jev -> TRIAGE_MODEL (TRIAGED_IN / TRIAGED_OUT)
uv run main.py triage [--max-jobs 30] [--job-id <id>] [--concurrency 4]

# 4. Fase 2.3: Sobe proxy :8787 + Resume-Matcher (:8000/:3000) e gera PDFs (CV_READY)
uv run main.py build-cv [--max-jobs 5] [--job-id <id>]

# 5. Fase 3: Candidatura assistida via browser-use (para no HITL antes do envio por padrão)
uv run main.py apply [--max-jobs 1] [--job-id <id>] [--dry-run] [--retry-hitl] [--retry-errors] [--auto-submit] [--no-interactive]
```

### 3.3. Comandos auxiliares e scripts

```bash
# Executa etapas 1 -> 4 em sequência
uv run main.py pipeline [--max-emails 10] [--max-jobs 20] [--concurrency 4] [--no-mark-read] [--headless | --no-headless]

# Auditoria resumida do banco data/jobs.db
uv run main.py status [--limit 10]

# Servidor local Starlette REST + WebSocket (usado pelo App Desktop Tauri)
uv run main.py serve [--host 127.0.0.1] [--port 8788]

# Servidor MCP em transporte stdio (auditoria, HITL e triggers)
uv run main.py mcp

# Proxy no-think manual (opcional — build-cv e a UI sobem automaticamente)
uv run python scripts/openrouter_nothink_proxy.py --host 127.0.0.1 --port 8787
```

Flags globais disponíveis antes do subcomando: `--log-level {DEBUG,INFO,WARNING,ERROR}`, `--log-format {text,json}`, `--no-session-log`.
Por padrão, cada execução cria uma sessão completa em `data/logs/sessions/<timestamp>_<cmd>_<pid>/` (`session.jsonl` + `pages/*.json`).

Scripts de benchmark e avaliação de modelos (somente leitura / sintéticos, em `scripts/`):
- [`scripts/benchmark_triage_models.py`](scripts/benchmark_triage_models.py) — calibração de modelos na Triagem Stage 2;
- [`scripts/benchmark_tailoring_models.py`](scripts/benchmark_tailoring_models.py) — benchmark de modelos e estratégias (`prompt_id`) de tailoring;
- [`scripts/apply_ats_mock_server.py`](scripts/apply_ats_mock_server.py), [`scripts/discover_apply_vision_models.py`](scripts/discover_apply_vision_models.py) e [`scripts/benchmark_apply_models.py`](scripts/benchmark_apply_models.py) — suíte sintética dual-port (cenários S1–S13) e descoberta/avaliação de VLMs para a etapa `apply`.

---

## 4. Testes Automatizados

O repositório conta com **344 testes automatizados** distribuídos entre backend Python, frontend React e shell Rust:

```bash
# Backend e pipeline Python (285 testes em 26 arquivos)
.venv/bin/python -m unittest discover -s tests -v

# Frontend React / TypeScript (55 testes em 10 arquivos + typecheck + build)
npm --prefix desktop run typecheck
npm --prefix desktop test
npm --prefix desktop run build

# Shell nativo Rust / Tauri (4 testes unitários)
cargo test --offline --manifest-path desktop/src-tauri/Cargo.toml
```

> **Nota de ambiente:** 3 testes de navegador real em `tests/test_phase2.py` abrem o Chromium em modo `--headless`. Em ambientes com sandbox restrito (onde o Chromium pode falhar com `SIGTRAP`), execute a suíte Python no ambiente local padrão com suporte ao binário do Chromium.

---

## 5. Versionamento

- O projeto adota **Semantic Versioning (`MAJOR.MINOR.PATCH`)**, com a versão canônica definida em [`pyproject.toml`](pyproject.toml) e sincronizada em [`desktop/package.json`](desktop/package.json), [`desktop/src-tauri/Cargo.toml`](desktop/src-tauri/Cargo.toml) e [`desktop/src-tauri/tauri.conf.json`](desktop/src-tauri/tauri.conf.json) (atual: **`0.2.5`**).
  - **`PATCH` (`0.2.x`):** correções de bugs, ajustes de seletores/prompts e melhorias sem quebra de fluxo ou schema.
  - **`MINOR` (`0.x.0`):** novas funcionalidades compatíveis (novos provedores ATS, páginas da UI, flags CLI, estágios de triagem, tools MCP).
  - **`MAJOR` (`x.0.0`):** mudanças incompatíveis em schema de banco (`jobs.db`), formato de `CandidateProfile` ou contratos públicos da CLI/API/MCP.
- Releases estáveis devem ser marcadas com tag anotada na `main` (ex.: `git tag -a v0.2.5 -m "Release 0.2.5"`).

---

## 6. Fluxo de Git, Branches e Regras de Pull Request

### Criação e nomeação de branches
- A branch **`main`** deve permanecer sempre estável e deployável; **nunca commite diretamente na `main`**.
- Crie sempre uma branch dedicada a partir da `main` atualizada seguindo os prefixos:
  - `feat/<descricao-curta>` — nova funcionalidade (ex.: `feat/ui-pipeline-and-profile-ux`)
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
  - `feat(triage): add parallel concurrency option`
  - `fix(scraper): strip LinkedIn sidebar noise from raw_jd`
  - `docs: update architecture guide, checklist and README`
  - `test(apply): cover post-hitl submission confirmation`

### Regras de Pull Request (PR)
Antes de abrir ou aprovar um PR para a `main`:
1. **Escopo focado:** um objetivo claro por PR; descreva o problema, a solução adotada e eventuais mudanças em variáveis `.env` ou schema SQLite.
2. **Qualidade e testes obrigatórios:**
   - Toda a suíte aplicável (`.venv/bin/python -m unittest discover -s tests -v`, `npm --prefix desktop test`, `npm --prefix desktop run typecheck` e `cargo test --offline --manifest-path desktop/src-tauri/Cargo.toml`) deve passar **100%** após o último commit (incluindo testes novos para novas regras/correções).
   - Se a mudança alterar scraping ao vivo, triagem, `apply` ou a UI desktop, documente no PR o resultado do teste manual/log de sessão correspondente.
3. **Segurança e higiene de arquivos (verificação obrigatória):**
   - **Nunca** inclua `.env`, `credentials.json`, `token.json`, `data/jobs.db`, `data/perfil.json`, PDFs ou `data/logs/` no commit.
   - Confira `git diff` garantindo ausência de chaves de API, dados pessoais (`PII`) ou paths sensíveis hardcoded.
4. **Revisão e merge:** todo PR exige revisão completa das alterações e atualização limpa com `main` (preferencialmente **Squash and merge** ou merge commit sem conflitos) antes da remoção da branch de trabalho.

---

## 7. Licença

**A definir.** Os termos de licenciamento deste repositório serão escolhidos e adicionados em um arquivo `LICENSE` futuramente.
