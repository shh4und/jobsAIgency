# `job-agent`

Pipeline local em Python para automatizar a ingestão de alertas de vagas (Gmail), extração e limpeza de descrições (Playwright), triagem em múltiplos estágios (regras determinísticas + TypeSafe Jev + LLM via OpenRouter), geração de currículos PDF adaptados ([Resume-Matcher](../Resume-Matcher)) e preenchimento assistido de candidaturas (`browser-use` com Human-in-the-Loop obrigatório).

> Para detalhes técnicos completos, revisão de arquitetura e roadmap, veja [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) e [docs/CHECKLIST.md](docs/CHECKLIST.md).

---

## 1. Dependências

### Dependências internas (repositório e ambiente Python)
- **Python `>= 3.12`** e gerenciador **`uv`** (`.venv` + `uv.lock`).
- Pacotes declarados em [`pyproject.toml`](pyproject.toml):
  - `beautifulsoup4`, `lxml` (parse HTML e limpeza de links/JDs)
  - `playwright`, `browser-use` (extração com perfil persistente e agente autônomo em `mode="ultrafast"`)
  - `httpx`, `openai`, `pydantic`, `pydantic-settings`, `python-dotenv`
  - `google-api-python-client`, `google-auth-oauthlib` (Gmail API OAuth2)
  - `mcp` (servidor `MCPServer` em transporte `stdio`)
  - `starlette`, `uvicorn`, `Pillow` (usados pelo proxy local no-think e normalização de imagens do Jev; presentes via ambiente `uv`)
- **Proxy local OpenRouter no-think:** [`scripts/openrouter_nothink_proxy.py`](scripts/openrouter_nothink_proxy.py) (iniciado automaticamente na porta `8787` antes do Resume-Matcher).

### Dependências externas (serviços, binários e repositório irmão)
- **Conta OpenRouter (`OPENROUTER_API_KEY`):**
  - Chat Completions para triagem (`TRIAGE_MODEL`), adaptação de CV e agente de navegador (`BROWSER_AGENT_MODEL`);
  - Decisions API (`/api/alpha/decisions`) para **TypeSafe Jev** (`~typesafe/jev-latest`).
- **Google Cloud / Gmail API:** credencial OAuth2 Desktop App (`credentials.json`) e caixa com marcador configurado em `GMAIL_QUERY` (padrão `label:vagas is:unread`).
- **Chromium instalado localmente:** executável (`/usr/bin/chromium` ou Chromium do Playwright via `uv run playwright install chromium`) com perfil persistente autenticado nos portais (LinkedIn, Glassdoor, Indeed, Gupy).
- **Resume-Matcher (repositório irmão) + Node.js/npm:**
  - Esperado por padrão em `../Resume-Matcher` (`apps/backend` via `uv run app` na porta `8000` e `apps/frontend` via `npm run dev`/`start` na porta `3000`).
  - Se utilizar modelo com thinking ativo por padrão no OpenRouter (ex.: `deepseek/deepseek-v4.1-flash`), configure `api_base` no Resume-Matcher para `http://127.0.0.1:8787/api/v1` para que o proxy force `reasoning: {"enabled": false}`.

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

### 2.2. Credenciais Gmail (OAuth2) e Perfil do Candidato

1. Coloque o arquivo OAuth Desktop App baixado do Google Cloud Console em `credentials.json` na raiz do projeto (escopo usado: `gmail.modify`). Na primeira execução de `ingest`, o navegador abrirá para autorizar e gerará `token.json`.
2. Crie `data/perfil.json` seguindo o schema v2 de `CandidateProfile` em [`src/config.py`](src/config.py) (inclua obrigatoriamente `personal.zip_code`, `personal.phone` em formato E.164 ex.: `+5579999999999`, `tech_stack`, `salary`, `location`, `target_seniority` e `strict_constraints`).
3. Opcionalmente, adicione seu currículo base em Markdown em `data/base_cv.md` (se ausente ou template, o `build-cv` reutiliza o Master Resume já existente no Resume-Matcher).
4. Abra o perfil persistente do Chromium configurado em `CHROMIUM_USER_DATA_DIR` e faça login manualmente no LinkedIn, Glassdoor e Indeed antes da primeira execução.

### 2.3. Variáveis de Ambiente (`.env`)

Crie o arquivo `.env` na raiz (ignorado pelo Git). Variáveis principais definidas em `Settings` ([`src/config.py`](src/config.py)):

```dotenv
# Obrigatórias
OPENROUTER_API_KEY=sk-or-...
CHROMIUM_USER_DATA_DIR=/home/seu-usuario/.config/chromium-job-agent

# Modelos e Concorrência (opcionais — defaults mostrados)
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
TRIAGE_MODEL=deepseek/deepseek-v4.1-flash-1214
BROWSER_AGENT_MODEL=mistralai/mistral-5-flash
BROWSER_AGENT_MODE=ultrafast
BROWSER_AGENT_USE_VISION=true
TRIAGE_CONCURRENCY=4
TRIAGE_MIN_SCORE=65.0
TRIAGE_MAX_REQUIRED_YEARS=4
MAX_DAILY_APPLICATIONS=10

# TypeSafe Jev (System 1)
JEV_ENABLED=true
JEV_MODEL=~typesafe/jev-latest
JEV_TRIAGE_MODE=pre_filter          # pre_filter | only
JEV_PREFILTER_MIN_SCORE=0.35
JEV_CONCURRENCY=8
JEV_BROWSER_GUARD_ENABLED=true

# Chromium / Scraper (HEADLESS=false evita bloqueios no Glassdoor)
CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium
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
RESUMEMATCHER_PROMPT_ID=nudge       # nudge | keywords | full | heavy
OPENROUTER_PROXY_AUTOSTART=true
OPENROUTER_PROXY_URL=http://127.0.0.1:8787
OPENROUTER_PROXY_REASONING_MODE=enabled_false   # enabled_false | effort_none

# Gmail e Logs
GMAIL_QUERY=label:vagas is:unread
SESSION_LOGS_ENABLED=true
```

---

## 3. Como Rodar o Pipeline

### Execução etapa por etapa

```bash
# 1. Fase 1: Ler e-mails não lidos (label:vagas), resolver links e salvar vagas NEW no SQLite
uv run main.py ingest [--max-emails 10] [--no-mark-read]

# 2. Fase 2.1: Abrir vagas NEW no Chromium, limpar conteúdo e filtrar títulos incompatíveis
uv run main.py fetch-jd [--max-jobs 50] [--headless | --no-headless]

# 3. Fase 2.2: Triagem Stage 0 -> Jev -> TRIAGE_MODEL (TRIAGED_IN / TRIAGED_OUT)
uv run main.py triage [--max-jobs 30] [--concurrency 4]

# 4. Fase 2.3: Sobe proxy :8787 + Resume-Matcher (:8000/:3000) e gera PDFs (CV_READY)
uv run main.py build-cv [--max-jobs 5]

# 5. Fase 3: Candidatura assistida via browser-use (para no HITL antes do envio por padrão)
uv run main.py apply [--max-jobs 1] [--job-id <id>] [--dry-run] [--retry-hitl] [--retry-errors] [--auto-submit] [--no-interactive]
```

### Comandos auxiliares

```bash
# Executa etapas 1 -> 4 em sequência
uv run main.py pipeline [--max-emails 10] [--max-jobs 20] [--concurrency 4]

# Auditoria resumida do banco data/jobs.db
uv run main.py status [--limit 10]

# Servidor MCP em transporte stdio (auditoria, HITL e triggers)
uv run main.py mcp

# Executar proxy no-think manualmente (opcional — build-cv sobe automaticamente)
uv run python scripts/openrouter_nothink_proxy.py --host 127.0.0.1 --port 8787
```

Flags globais disponíveis antes do subcomando: `--log-level {DEBUG,INFO,WARNING,ERROR}`, `--log-format {text,json}`, `--no-session-log`.
Por padrão, cada execução cria uma sessão completa em `data/logs/sessions/<timestamp>_<cmd>_<pid>/` (`session.jsonl` + `pages/*.json`).

---

## 4. Testes Automatizados

Execute toda a suíte via `unittest`:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

> **Nota de ambiente:** os 3 testes de navegador real em `tests/test_phase2.py` abrem o Chromium em modo `--headless`. Em ambientes com sandbox restrito (onde o Chromium pode falhar com `SIGTRAP`), execute a suíte no ambiente local padrão com suporte ao binário do Chromium.

---

## 5. Versionamento

- O projeto adota **Semantic Versioning (`MAJOR.MINOR.PATCH`)**, com a versão canônica definida em [`pyproject.toml`](pyproject.toml) (atual: **`0.2.1`**).
  - **`PATCH` (`0.1.x`):** correções de bugs, ajustes de seletores/prompts e melhorias sem quebra de fluxo ou schema.
  - **`MINOR` (`0.x.0`):** novas funcionalidades compatíveis (novos provedores ATS, flags CLI, estágios de triagem, tools MCP).
  - **`MAJOR` (`x.0.0`):** mudanças incompatíveis em schema de banco (`jobs.db`), formato de `CandidateProfile` ou contratos públicos da CLI/MCP.
- Releases estáveis devem ser marcadas com tag anotada na `main` (ex.: `git tag -a v0.1.0 -m "Release 0.1.0"`).

---

## 6. Fluxo de Git, Branches e Regras de Pull Request

### Criação e nomeação de branches
- A branch **`main`** deve permanecer sempre estável e deployável; **nunca commite diretamente na `main`**.
- Crie sempre uma branch dedicada a partir da `main` atualizada seguindo os prefixos:
  - `feat/<descricao-curta>` — nova funcionalidade (ex.: `feat/add-jev-browser-use-ultrafast`)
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
  - `docs: add architecture guide and README`
  - `test(apply): cover post-hitl submission confirmation`

### Regras de Pull Request (PR)
Antes de abrir ou aprovar um PR para a `main`:
1. **Escopo focado:** um objetivo claro por PR; descreva o problema, a solução adotada e eventuais mudanças em variáveis `.env` ou schema SQLite.
2. **Qualidade e testes obrigatórios:**
   - Toda a suíte `.venv/bin/python -m unittest discover -s tests -v` deve passar **100%** após o último commit (incluindo testes novos para novas regras/correções).
   - Se a mudança alterar scraping ao vivo, triagem ou `apply`, documente no PR o resultado do teste manual/log de sessão correspondente.
3. **Segurança e higiene de arquivos (verificação obrigatória):**
   - **Nunca** inclua `.env`, `credentials.json`, `token.json`, `data/jobs.db`, `data/perfil.json`, PDFs ou `data/logs/` no commit.
   - Confira `git diff` garantindo ausência de chaves de API, dados pessoais (`PII`) ou paths sensíveis hardcoded.
4. **Revisão e merge:** todo PR exige revisão completa das alterações e atualização limpa com `main` (preferencialmente **Squash and merge** ou merge commit sem conflitos) antes da remoção da branch de trabalho.

---

## 7. Licença

**A definir.** Os termos de licenciamento deste repositório serão escolhidos e adicionados em um arquivo `LICENSE` futuramente.
