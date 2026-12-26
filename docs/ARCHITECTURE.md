# Arquitetura e Revisão Técnica — `job-agent`

> Documento de referência arquitetural, inventário de implementação e revisão técnica do projeto **`job-agent`** (versão atual **`0.2.5`** na branch **`main`**).
>
> Para guia rápido de instalação, execução e fluxo de contribuição, veja [README.md](../README.md). Para o roteiro prático de validações pendentes, dívidas técnicas e backlog, veja [CHECKLIST.md](CHECKLIST.md). Para planos futuros exploratórios (extensão Chrome, i18n completo da UI e distribuição), veja [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md).

---

## 1. Visão Geral e Princípios de Design

O `job-agent` é um pipeline assíncrono local em Python (`>= 3.12`) que automatiza a descoberta, extração, triagem, adaptação de currículo bilíngue (PT-BR/EN) e preenchimento assistido de candidaturas a vagas de engenharia de software, operando sobre **SQLite local (WAL + FTS5)**, **Playwright / Chromium persistente com reuso CDP**, **OpenRouter** (LLMs calibrados por benchmark + modelo **System 1 TypeSafe Jev**), **Resume-Matcher**, **`browser-use` 1.x** com **catálogo modular de 13 playbooks ATS**, um **servidor local Starlette REST/WebSocket** e um **app desktop nativo em Tauri v2 + React 19 (Editorial UI v2)**.

### Princípios centrais

1. **Deduplicação canônica determinística + detecção de duplicatas:** toda vaga recebe `id = sha256(canonical_url)` com inserção `INSERT OR IGNORE` em `data/jobs.db`, complementada por deduplicação de JD exata/cross-city na triagem e alerta visual de possíveis duplicatas (`company` + `title`) na UI.
2. **Arquitetura de funil com custo decrescente (System 0 → System 1 → System 2) calibrada por benchmarks:** regras determinísticas (allowlist/exclusão de títulos, anos, senioridade, modalidade/localização e diversidade) barram descartes óbvios a custo zero; o modelo rápido **TypeSafe Jev** (`~typesafe/jev-latest`, `/api/alpha/decisions`) atua como filtro preliminar e guardrail visual de página; modelos calibrados empiricamente via suítes de benchmark (`deepseek/deepseek-v4.1-flash-1214` na triagem, `anthropic/claude-haiku-5.5` no tailoring e `mistralai/mistral-5-flash` com visão cirúrgica no `apply`) operam apenas nas vagas elegíveis.
3. **Human-in-the-Loop (HITL) obrigatório por segurança e veracidade:** `CandidateProfile` v2 valida estritamente (`extra="forbid"`) os dados reais do candidato (incluindo `diversity`, `familiar_concepts` e pretensão BRL/USD) e aplica `strict_constraints` (`never_claim_skills`, `forbidden_actions`, `fixed_answers`, `unknown_answer_policy`). Por padrão (`auto_submit=False`), o agente para antes do envio final, bloqueia cliques em portais 1-click (InfoJobs/Catho) e pausa ante qualquer bloqueio (CAPTCHA, login, teste técnico ou pergunta ausente no perfil), registrando perguntas novas na base `form_questions`.
4. **Resiliência anti-bot e reuso de sessão Chromium via CDP:** execução visível (`HEADLESS=False` por padrão) com perfil persistente em `pt-BR`, delays configuráveis (`SCRAPER_MIN_DELAY_SECONDS`–`SCRAPER_MAX_DELAY_SECONDS`), reuso automático de instância Chromium via `BROWSER_CDP_PORT` (`9222`) / `DevToolsActivePort`, preflight de saúde de cookies ATS via CDP `Storage.getCookies` e aborto seguro sem corromper status diante de bloqueio persistente de sessão/authwall.
5. **Observabilidade estruturada e telemetria financeira unificada:** cada execução grava logs `DEBUG` em JSONL sanitizado (`data/logs/sessions/<session_id>/session.jsonl`) e artefatos estruturados em `pages/*.json`, enquanto custos USD e tokens de todas as etapas (`triage`, `build-cv`, `apply` e Jev) são consolidados em `llm_usage_events` no SQLite (com suporte a backfill de sessões antigas e consulta de créditos OpenRouter).
6. **App desktop nativo acoplado via sidecar local (`Tauri v2 + Starlette ASGI`):** o shell Rust (`desktop/src-tauri`) gerencia o ciclo de vida do servidor Python em `127.0.0.1:8788`, enquanto a UI React (Editorial UI v2 com 6 temas, 4 escalas tipográficas `rem` e fontes offline `@fontsource`) consome 32 endpoints REST + WebSocket para disparar etapas individuais ou sequências multi-etapa (com seletor de `job_id`), revisar fila HITL, gerenciar base de perguntas, acompanhar custos, editar perfil/configurações e controlar serviços locais.

---

## 2. Arquitetura de Alto Nível e Fluxo do Pipeline

```mermaid
flowchart LR
    subgraph Desktop["App Desktop Tauri v2 (desktop/ — Editorial UI v2)"]
        UI["React 19 + TS + Tailwind v4<br/>Dashboard, Vagas, HITL, Perguntas,<br/>Sessoes, Custos, Perfil, Config"]
        RUST["Shell Rust (src-tauri)<br/>SidecarState + Notifications + Opener"]
    end

    subgraph Server["API Local (src/server/, 127.0.0.1:8788)"]
        API["Starlette ASGI + Uvicorn<br/>32 rotas REST /api/* + WS /ws/events"]
        RUNNER["PipelineRunner<br/>(lock 1 tarefa ativa, sequencias multi-etapa,<br/>job_id por etapa + EventHub)"]
    end

    RUST -->|"autostart / healthcheck<br/>main.py serve"| API
    UI <-->|"HTTP + WebSocket<br/>logs, progresso e HITL"| API
    API --> RUNNER
    API -->|"POST /api/browser/launch"| CHROME["Chromium Persistente<br/>(CDP :9222, perfil pt-BR)"]

    G["Gmail API OAuth2<br/>(label:vagas is:unread)"] -->|"Fase 1: ingest"| LR["LinkResolver<br/>Unwrap + HTTP Redirects<br/>+ Descarte Preventivo"]
    LR -->|"INSERT OR IGNORE<br/>sha256(canonical_url)"| DB[("SQLite WAL + FTS5<br/>data/jobs.db<br/>(jobs, form_questions,<br/>llm_usage_events)")]

    DB -->|"Status: NEW<br/>Fase 2.1: fetch-jd"| JDE["JDExtractor + browser_cdp<br/>Playwright Chromium + SDUI<br/>+ Datas (posted_at/expires_at)"]
    JDE -->|"Titulo excluido"| TO["TRIAGED_OUT"]
    JDE -->|"Vaga encerrada"| EXP["EXPIRED"]
    JDE -->|"Auth/CAPTCHA persistente"| ABORT["Aborta lote<br/>(mantem NEW)"]
    JDE -->|"JD extraida e limpa"| JDF["JD_FETCHED"]

    JDF -->|"Fase 2.2: triage"| S0["Stage 0: Regras<br/>(Titulo, Anos, Localizacao,<br/>Diversidade, Dedup)"]
    S0 -->|"Aprovada"| S1["Stage 1: TypeSafe Jev<br/>score / pre_filter"]
    S1 -->|"Fail-open ou score >= min"| S2["Stage 2: deepseek-v4.1-flash<br/>Evidence-First + Travas Pos-LLM"]
    S2 -->|"match_score >= 65"| TIN["TRIAGED_IN"]
    S2 -->|"REJECT / < 65"| TO

    TIN -->|"Fase 2.3: build-cv"| PROXY["Proxy No-Think Local<br/>127.0.0.1:8787<br/>+ usage JSONL"]
    PROXY <-->|"reasoning effort=none"| OR["OpenRouter API"]
    TIN -->|"precheck expired + idioma PT/EN<br/>autostart proxy -> backend -> frontend"| RM["Resume-Matcher<br/>FastAPI :8000 + Next :3000<br/>(claude-haiku-5.5, swiss-single)"]
    RM <-->|"llm calls"| PROXY
    RM -->|"PDF adaptado + ATS score<br/>(fallback local Playwright)"| CVR["CV_READY"]

    CVR -->|"Fase 3: apply"| CDP["CDP Preflight Health<br/>(Storage.getCookies)<br/>+ Guardrail Multimodal Jev"]
    CDP -->|"already_applied"| APP["APPLIED"]
    CDP -->|"expired"| EXP
    CDP -->|"captcha/login/final_review"| HITL["HITL_PENDING"]
    CDP -->|"job_open / form_in_progress"| BU["browser-use Agent<br/>(mistral-5-flash + vision,<br/>13 ATS Playbooks + Q&A DB)"]
    BU -->|"request_human_review<br/>(sem confirmacao na pagina)"| HITL
    BU -->|"auto_submit=True ou<br/>confirmacao detectada pos-HITL"| APP

    RUNNER -->|"orquestra etapas"| G
    RUNNER -->|"orquestra etapas"| JDE
    RUNNER -->|"orquestra etapas"| S0
    RUNNER -->|"orquestra etapas"| RM
    RUNNER -->|"orquestra etapas"| CDP
    API <-->|"SQL + PDF + Servicos"| DB
    MCP["MCPServer stdio<br/>(src/mcp_server.py)"] <-->|"Auditoria, HITL e Triggers"| DB
```

### Máquina de Estados (`JobStatus` em `data/jobs.db`)

```mermaid
stateDiagram-v2
    [*] --> NEW: ingest (URL canonica unica)
    NEW --> JD_FETCHED: fetch-jd OK
    NEW --> TRIAGED_OUT: fetch-jd titulo excluido
    NEW --> EXPIRED: fetch-jd vaga encerrada
    NEW --> ERROR: falha scraping / HTTP >= 400

    JD_FETCHED --> TRIAGED_IN: Stage 0 + Jev + Stage 2 APPROVE (>= 65)
    JD_FETCHED --> TRIAGED_OUT: Stage 0 / Jev / Stage 2 REJECT (< 65)
    JD_FETCHED --> ERROR: falha de classificacao apos retries

    TRIAGED_IN --> CV_READY: build-cv PDF + ats_score
    TRIAGED_IN --> EXPIRED: precheck expired antes do build-cv
    TRIAGED_IN --> ERROR: falha Resume-Matcher / PDF

    CV_READY --> HITL_PENDING: request_human_review / auto_submit=False / 1-click guard
    CV_READY --> APPLIED: auto_submit=True / already_applied / confirmacao pos-HITL
    CV_READY --> EXPIRED: vaga encerrada no apply / guardrail
    CV_READY --> ERROR: falha no agente / timeout

    HITL_PENDING --> APPLIED: --retry-hitl / confirmacao detectada / UI HITL / MCP mark_job_status
    ERROR --> CV_READY: --retry-errors (somente se pdf_path existir em disco)
```

---

## 3. Inventário Técnico — Estado Atual (`v0.2.5`)

### 3.1. Núcleo, Configuração, Banco e CLI

| Módulo | Responsabilidades Principais | Detalhes-Chave |
| :--- | :--- | :--- |
| [main.py](../main.py) | CLI `argparse` unificada | 9 subcomandos: `ingest`, `fetch-jd`, `triage`, `build-cv`, `pipeline`, `apply`, `mcp`, `serve`, `status`. Suporte a `--job-id <id>` em todas as etapas por vaga (`fetch-jd`, `triage`, `build-cv`, `apply`). Flags globais `--log-level`, `--log-format` (`text`/`json`), `--no-session-log`. Códigos de saída `0` (`EXIT_OK`), `1` (`EXIT_PARTIAL`), `2` (`EXIT_CONFIG`), `130` (`Ctrl+C`). |
| [src/config.py](../src/config.py) | `Settings` (`pydantic-settings`), modelos de domínio e `CandidateProfile` v2 | Carrega `.env` em modo *lazy* (PEP 562). Inclui `TITLE_INCLUDE_PATTERNS` / `TITLE_EXCLUDE_PATTERNS`, `TRIAGE_MAX_TOKENS`, `TRIAGE_REASONING_MODE`, `TRIAGE_MIN_JD_CHARS_HITL`, `TRIAGE_CROSS_CITY_DEDUP_SIMILARITY`, `BROWSER_AGENT_USE_VISION=True`, `BROWSER_AGENT_MAX_STEPS=50`, `BROWSER_AGENT_REASONING_MODE`, `BROWSER_CDP_PORT=9222`, `RESUMEMATCHER_MODEL="anthropic/claude-haiku-5.5"`, `RESUMEMATCHER_MASTER_RESUME_ID_PT/EN`, `BUILD_CV_PRECHECK_EXPIRED=True` e `USD_BRL_FALLBACK_RATE=5.5`. `CandidateProfile` v2 (`extra="forbid"`) engloba `personal`, `links`, `tech_stack` (com `familiar_concepts` e `professional`), `experience`, `education` (com `gpa_local`/`gpa_us`), `projects`, `languages`, `salary` (BRL + USD + `max_salary_multiplier_hitl`), `location` (`hybrid_cities`, `onsite_cities`, `require_explicit_work_model_for_remote`), `diversity` (`DiversityInfo`: PcD, sexo biológico, identidade de gênero, orientação sexual, raça/etnia), `open_questions` e `strict_constraints`. |
| [src/db.py](../src/db.py) | Persistência SQLite (`data/jobs.db`) sem ORM | Modo `WAL`, `timeout=10s`, migração automática idempotente de schema e constraints. Mantém **3 tabelas**: (1) `jobs` (incluindo `posted_at`, `posted_at_source` com hierarquia de prioridade e `expires_at`); (2) `form_questions` + tabela virtual `form_questions_fts` (FTS5 `unicode61 remove_diacritics 2` mantida por triggers `ai`/`ad`/`au`); (3) `llm_usage_events` (telemetria de tokens/custo USD por etapa/modelo/sessão com `source_key` único idempotente e `backfill_llm_usage_from_sessions`). |
| [src/logging_utils.py](../src/logging_utils.py) | Logging estruturado e rastreamento de sessão | Cria `data/logs/sessions/<ts>_<cmd>_<pid>/session.jsonl` (`DEBUG`) + pasta `pages/`. `sanitize_log_payload` mascara tokens (`Bearer ...`, `api_key`, `secret`, `token`, preservando contadores como `input_tokens`) e resume bytes/imagens (`data:image/...`). Deduplica logs de `browser_use` via `_SessionRecordDedupFilter` + `_handler_reachable_above` e silencia clientes HTTP/CDP abaixo de `WARNING`. |
| [src/browser_cdp.py](../src/browser_cdp.py) | Reuso de Chromium via CDP e preflight de sessão ATS | Resolve automaticamente instâncias ativas via `BROWSER_CDP_URL`, `BROWSER_CDP_PORT` (`9222`) ou `DevToolsActivePort`; garante inicialização segura respeitando `SingletonLock`; abre abas via `/json/new`; diagnostica saúde de cookies de sessão via WebSocket CDP `Storage.getCookies` (`check_ats_session_health`) para **Gupy**, **Sólides** (com margem mínima de 10 min no JWT `exp`), **Jobbol** e **InfoJobs**, sem nunca registrar valores brutos de cookies/tokens. |

### 3.2. Fase 1 — Ingestão e Resolução de Links

- **[src/ingestion/gmail_client.py](../src/ingestion/gmail_client.py):**
  - Autenticação OAuth2 (`gmail.modify`) via `credentials.json` + `token.json` com escrita atômica (`chmod 0600`) e refresh automático.
  - Busca mensagens por `GMAIL_QUERY` (padrão `label:vagas is:unread`), percorre partes MIME (`text/html` preferencial, fallback `text/plain`) em thread separada via `asyncio.to_thread` (pois `httplib2` não é thread-safe), preserva `email_date` como fallback de `posted_at` e só marca como lido após persistência bem-sucedida (`--no-mark-read`).
- **[src/ingestion/link_resolver.py](../src/ingestion/link_resolver.py):**
  - Extrai links com BeautifulSoup (`lxml`), normaliza wrappers conhecidos (`linkedin.com/comm/...`, `l.facebook.com`, redirects do Indeed/Glassdoor/Click trackers) inclusive com `urljoin` para redirects relativos.
  - Aplica descarte preventivo **zero-HTTP** (`should_discard_url`) para domínios agregadores/ruído, páginas institucionais/não-vaga e listagens sem ID específico.
  - Resolve HTTP assíncrono (`httpx` com semáforo `HTTP_MAX_CONCURRENCY=8`, retries e `HTTP_MAX_REDIRECTS=10`), valida `is_job_url` e aplica `canonicalize_url` para deduplicação consistente.

### 3.3. Fase 2.1 — Extração de JDs, SDUI e Datas (`JDExtractor`)

- **[src/scraper/jd_extractor.py](../src/scraper/jd_extractor.py):**
  - Executa Playwright reutilizando Chromium ativo via CDP (`src/browser_cdp.py`) ou `launch_persistent_context`, `locale="pt-BR"`, `HEADLESS=False` por padrão e flags anti-detecção (`--disable-blink-features=AutomationControlled`).
  - Expande botões `"Ver mais"` / `"Show more"` e sonda o DOM para banners, formulários de login e iframes de CAPTCHA.
  - **Extração estruturada e enriquecida:**
    - Suporte a Gupy, seletores específicos de JD, JSON-LD `JobPosting`, **LinkedIn SDUI** (`_extract_linkedin_sdui_pre_heading_lines`, `_extract_linkedin_top_card_metadata`) com cabeçalho enriquecido e limpeza bilíngue EN/PT-BR (`clean_linkedin_jd_text`), além de parser dedicado de cabeçalho/título/empresa/expiração no **Glassdoor** (`_resolve_glassdoor_title_company`, `_is_inside_glassdoor_sidebar`).
    - **Extração de datas (`extract_job_dates_from_html`):** extrai `posted_at` (com prioridade de fonte `json_ld > dom_exact > meta/api > dom > dom_relative > jd_text > email_date`) e `expires_at` para Gupy, Glassdoor, LinkedIn e JSON-LD.
  - **Cloudflare & Anti-bot (`detect_auth_block` / `is_hard_auth_redirect`):** espera ativa para desafios transitórios EN/PT-BR e aborto seguro (`AuthBlockError`) preservando `NEW` + snapshot diagnóstico em `pages/`.
  - **Descarte preventivo por título:** combina `TITLE_INCLUDE_PATTERNS` e `TITLE_EXCLUDE_PATTERNS` para rejeitar títulos incompatíveis antes de gastar tokens de LLM.

### 3.4. Fase 2.2 — Triagem Inteligente em 3 Estágios + TypeSafe Jev

- **[src/llm/jev_client.py](../src/llm/jev_client.py):**
  - Cliente `httpx.AsyncClient` para a OpenRouter Decisions API (`https://openrouter.ai/api/alpha/decisions`, modelo padrão `~typesafe/jev-latest`), suportando `noul`, `choice` e `score`, normalização multimodal via Pillow, concorrência (`JEV_CONCURRENCY=8`), retries com backoff e registro de custos em `llm_usage_events`.
- **[src/triage/classifier.py](../src/triage/classifier.py):**
  - **Estágio 0 (Determinístico endurecido):**
    - Rejeita títulos fora de `TITLE_INCLUDE_PATTERNS` ou casando `TITLE_EXCLUDE_PATTERNS`, suporte/helpdesk, `jovem aprendiz`, cargos não-TI, senioridade incompatível e requisitos acima de `TRIAGE_MAX_REQUIRED_YEARS` (`4` anos).
    - Filtra **localização e modelo de trabalho** (remoto/híbrido/presencial comparados contra `location.work_models`, `hybrid_cities`, `onsite_cities` e `require_explicit_work_model_for_remote`).
    - Filtra **vagas afirmativas / PcD** comparando critérios explícitos da JD contra `profile.diversity` (`DiversityInfo`).
    - Deduplica vagas com **JD exata ou cross-city** (`TRIAGE_CROSS_CITY_DEDUP_SIMILARITY=0.85`) e sinaliza JDs curtas (`< TRIAGE_MIN_JD_CHARS_HITL`) ou salários outliers (`max_salary_multiplier_hitl`).
  - **Estágio 1 (TypeSafe Jev):** escala de 5 níveis (`0..4`) em modo `pre_filter` (corte padrão `JEV_PREFILTER_MIN_SCORE=0.35`, fail-open) ou `only`.
  - **Estágio 2 (`TRIAGE_MODEL`, padrão calibrado `deepseek/deepseek-v4.1-flash-1214`):** prompt *evidence-first*, `temperature=0.0`, reasoning desativado (`TRIAGE_REASONING_MODE="effort_none"`), `TRIAGE_MAX_TOKENS=1600`, concorrência sob semáforo (`TRIAGE_CONCURRENCY=4`), validação Pydantic estrita, travas pós-LLM (`TRIAGE_MIN_SCORE=65.0`) e persistência de custo USD/tokens em `llm_usage_events`.

### 3.5. Fase 2.3 — Resume-Matcher Bilíngue, `swiss-single` e Proxy OpenRouter No-Think

- **[scripts/openrouter_nothink_proxy.py](../scripts/openrouter_nothink_proxy.py):**
  - Micro-proxy ASGI (`Starlette` + `uvicorn` + `httpx`, escuta `127.0.0.1:8787`) que expõe `/health`, remove `reasoning_effort`, injeta `reasoning` conforme `OPENROUTER_PROXY_REASONING_MODE` (`effort_none` ou `enabled_false`), suporta SSE e grava telemetria de uso/custo em `data/openrouter_proxy_usage.jsonl` (posteriormente consolidada em `llm_usage_events`).
- **[src/resume/matcher_bridge.py](../src/resume/matcher_bridge.py):**
  - **Pré-checagem e idioma:** opcionalmente valida se a vaga expirou antes de gerar CV (`BUILD_CV_PRECHECK_EXPIRED=True`), detecta automaticamente o idioma da vaga (`detect_job_language` → `pt`/`en`), seleciona o Master Resume correspondente (`RESUMEMATCHER_MASTER_RESUME_ID_PT` ou `RESUMEMATCHER_MASTER_RESUME_ID_EN`) e sincroniza `content_language` no Resume-Matcher.
  - **Ciclo de autostart ordenado:** `proxy (:8787)` → `backend (:8000)` → `frontend (:3000)` → `ensure_llm_configured` (modelo padrão calibrado `anthropic/claude-haiku-5.5`, `default_prompt_id="nudge"`, `enable_interview_prep=False`).
  - **Tailoring seguro e exportação PDF:** limpa a JD, repassa restrições de `never_claim_skills`, sanitiza a headline (`sanitize_headline_title`), captura `ats_score`/`sub_scores`/`missing_keywords` e exporta PDF com parâmetros `swiss-single` (`build_pdf_query_params`), mantendo fallback local HTML→PDF via Playwright.
  - **Re-exportação sem re-tailoring (`reexport_job_pdf`):** permite regenerar apenas o PDF no Resume-Matcher (via API `/api/jobs/{job_id}/pdf/reexport` e botão `PdfSplitButton` na UI) sem refazer a chamada LLM.

### 3.6. Fase 3 — Candidatura Autônoma (`browser-use`), 13 Playbooks ATS, Visão e MCP

- **[src/agent/ats_playbooks.py](../src/agent/ats_playbooks.py):**
  - Arquitetura em 2 camadas amigável a *prefix-cache*: camada 1 enxuta no system prompt + camada 2 modular com **13 famílias ATS** (`greenhouse`, `workable`, `linkedin`, `glassdoor`, `smartapply`, `inhire`, `gupy`, `solides`, `jobbol`, `geekhunter`, `infojobs`, `workatastartup`, `catho`).
  - Injeção zero-step quando o host inicial é conhecido + `_ATSPlaybookGuard` append-only em redirects/OOPIFs + tool `get_ats_playbook(host)`.
  - Normalizadores de URL (ex.: remove `view=true` na GeekHunter), marcadores dedicados (`already_applied_markers`, `expired_markers`, `confirmation_markers`, `fresh_submission_markers`) e proteção contra **envio 1-click** em InfoJobs e Catho (`one_click_submit_risk=True`).
- **[src/agent/applicator.py](../src/agent/applicator.py):**
  - **Preflight CDP & Guardrail Multimodal Jev:** verifica saúde dos cookies de sessão ATS via `check_ats_session_health` (exibindo avisos acionáveis), executa sonda de página + screenshot (com fallback via CDP) e classifica o estado em 7 categorias via Jev antes de iniciar o agente principal.
  - **Agente `browser-use` (`mode="ultrafast"`, padrão calibrado `mistralai/mistral-5-flash`, `BROWSER_AGENT_USE_VISION=True`, `max_steps=50`):**
    - Prompt C1 de visão cirúrgica promovido após benchmark Fase 4-C/F.
    - Tools expostas no REPL: `request_human_review`, `mark_already_applied`, `mark_job_expired`, `get_ats_playbook`, `search_saved_answers` (consulta FTS5 em `form_questions`) e `record_open_question` (salva perguntas novas para resposta humana).
    - Guarda determinística de envio final (`_detect_js_final_submit`, `_detect_blocked_submit_label`, `_detect_catho_one_click_submit`), suporte a personalização Gupy (incluindo avanço de etapas com botão desabilitado) e tratamento de reCAPTCHA passivo/OOPIF.
    - Reconciliação pós-HITL (`detect_submission_confirmation` / `_resolve_hitl_or_manual_submission`) protegida contra falsos positivos e falsos negativos, registrando `applied_at` e gravando custo por passo e resumo em `llm_usage_events`.
- **[src/mcp_server.py](../src/mcp_server.py):**
  - Servidor `MCPServer` (`mcp >= 2.3.0`) em transporte `stdio` com 4 tools: `get_pipeline_summary`, `list_hitl_jobs`, `mark_job_status` (com trava impedindo promover para `CV_READY` sem arquivo PDF existente em disco) e `trigger_pipeline_step` (`ingest`, `fetch-jd`, `triage`, `build-cv`).

### 3.7. API Local REST & WebSocket (`src/server/`)

Subida via `uv run main.py serve` (padrão `127.0.0.1:8788`), expõe **32 rotas REST + 1 canal WebSocket**:

- **[src/server/app.py](../src/server/app.py):**
  - `CORSMiddleware` restrita a `localhost`, `127.0.0.1`, `tauri://localhost` e `https://tauri.localhost`.
  - **Saúde e Resumo:** `GET /api/health`, `GET /api/summary`.
  - **Vagas e PDFs:** `GET /api/jobs` (filtros `status`, `platform`, `q`, `limit`, `offset`), `GET /api/jobs/{job_id}` (inclui detecção de `possible_duplicate_of`), `PATCH /api/jobs/{job_id}` (edição de `title`/`company`), `POST /api/jobs/{job_id}/status`, `GET /api/jobs/{job_id}/pdf` (`no-store` anti-cache + proteção contra path traversal), `POST /api/jobs/{job_id}/pdf/reexport`.
  - **Pipeline:** `GET /api/pipeline/status`, `POST /api/pipeline/run` (suporta `step` único ou lista `steps` para sequências multi-etapa e `job_id` em `fetch-jd`/`triage`/`build-cv`/`apply`), `POST /api/pipeline/cancel`.
  - **Sessões & Artefatos:** `GET /api/sessions`, `GET /api/sessions/{session_id}`, `GET /api/sessions/{session_id}/artifacts/{artifact_name}`.
  - **Configuração, Perfil e Contas:** `GET`/`PUT /api/config/profile`, `GET`/`PATCH /api/config/settings`, `GET /api/accounts/status`.
  - **Controle de Serviços Locais:** `GET /api/services/status`, `POST /api/services/start`, `POST /api/services/stop`, `POST /api/services/restart` (gerencia proxy `:8787`, Resume-Matcher backend `:8000` e frontend `:3000`).
  - **Base de Perguntas (`form_questions`):** `GET /api/questions`, `POST /api/questions`, `PATCH /api/questions/{question_id}`, `DELETE /api/questions/{question_id}`.
  - **Telemetria de Custos:** `GET /api/costs/summary` (filtros por data/modelo/etapa e `group_by`), `GET /api/costs/events`, `POST /api/costs/backfill`, `GET /api/costs/openrouter-credits`.
  - **Navegador:** `POST /api/browser/launch` (inicia/reutiliza Chromium persistente com porta CDP).
  - **Tempo Real:** `WebSocket /ws/events` (envia `hello` inicial com resumo/pipeline/histórico, heartbeat `ping`/`pong`, e eventos `log`, `task_started`, `task_finished`, `task_failed`, `task_cancelled`, `db_updated`, `hitl_pending`).
- **[src/server/events.py](../src/server/events.py):** `EventHub` thread-safe com buffer de histórico (`250`) e captura sanitizada de logs.
- **[src/server/runner.py](../src/server/runner.py):** `PipelineRunner` com lock de concorrência (`HTTP 409`), resolução de sequências multi-etapa (`_resolve_steps_sequence`), validação de `job_id` por etapa, criação de sessões `ui_<step>` / `ui_seq_<steps>` e disparo de eventos `hitl_pending`.
- **[src/server/services.py](../src/server/services.py):** consultas SQLite, detecção de duplicatas, re-exportação de PDF, atualização atômica do `.env` com whitelist e rollback, controle de processos dos serviços locais, consulta de créditos OpenRouter e `launch_browser_session`.

### 3.8. App Desktop Nativo (`desktop/` — Tauri v2 + Editorial UI v2)

- **Shell Nativo Rust ([desktop/src-tauri/](../desktop/src-tauri)):**
  - [sidecar.rs](../desktop/src-tauri/src/sidecar.rs): `SidecarState` localiza a raiz do projeto (ou `JOB_AGENT_ROOT`), detecta backend prévio em `127.0.0.1:8788` ou sobe `<root>/.venv/bin/python main.py serve` (fallback `uv run`), aguarda `/api/health`, expõe comandos IPC `backend_status`/`restart_backend` e realiza shutdown gracioso (`SIGTERM`).
  - Plugins nativos: `tauri-plugin-notification` (alertas desktop para `hitl_pending`) e `tauri-plugin-opener` (abertura de links e `revealItemInDir` para revelar PDFs no gerenciador de arquivos).
- **Editorial UI v2 ([desktop/src/](../desktop/src)):**
  - Stack: React 19, TypeScript, Vite, Tailwind CSS v4 (`@theme inline`), `@tanstack/react-virtual`, `lucide-react`, `pdfjs-dist` e fontes offline `@fontsource` (`Geist`, `Inter`, `Instrument Serif`, `Newsreader`, `Barlow Condensed`, `Syne`, `IBM Plex Mono`, `JetBrains Mono`).
  - **Design System & Customização ([appearance.ts](../desktop/src/lib/appearance.ts), [AppearanceSettingsTab.tsx](../desktop/src/components/AppearanceSettingsTab.tsx)):**
    - 6 temas (`Obsidiana & Cobre`, `Imprensa Suíça`, `Arquivo Florestal`, `Grafite & Cobalto`, `Monocromo Zinco` e modo claro `Papel Jornal`);
    - 4 escalas tipográficas 100% em `rem` (`Compacta 14px`, `Padrão 15px`, `Confortável 16.5px`, `Ampliada 18px`);
    - Presets selecionáveis de fontes Sans, Display e Mono; barra lateral recolhível em trilho de `56px` (`Ctrl+B`) com `BrandMark` geométrico; `LiveLogDrawer` alternável com `Ctrl+\`` e badges inline de custo.
  - **8 Views Principais ([App.tsx](../desktop/src/App.tsx) + [Sidebar.tsx](../desktop/src/components/Sidebar.tsx)):**
    1. **[DashboardPage.tsx](../desktop/src/pages/DashboardPage.tsx):** funil interativo, cota diária, médias Match/ATS, disparo de etapa única ou **sequências multi-etapa** com mesclagem de parâmetros, seletor de `job_id` existente e placeholders explícitos de defaults.
    2. **[JobsPage.tsx](../desktop/src/pages/JobsPage.tsx):** lista virtualizada (`@tanstack/react-virtual`), split-pane redimensionável, filtros por status/plataforma/busca, edição inline de título e empresa, alerta de possíveis duplicatas, exibição de `posted_at`/`expires_at`, parser amigável de erros ([errorParser.ts](../desktop/src/lib/errorParser.ts)) e [PdfSplitButton.tsx](../desktop/src/components/PdfSplitButton.tsx) (visualizar, re-exportar via Resume-Matcher ou revelar no SO).
    3. **[HitlReviewPage.tsx](../desktop/src/pages/HitlReviewPage.tsx):** fila `HITL_PENDING`, chips de bloqueadores extraídos por [hitlParser.ts](../desktop/src/lib/hitlParser.ts), preview fit-width via [PdfViewer.tsx](../desktop/src/components/PdfViewer.tsx), abertura no Chromium e `--retry-hitl` direcionado.
    4. **[QuestionsPage.tsx](../desktop/src/pages/QuestionsPage.tsx):** gerenciamento completo (CRUD, busca, filtro por status/categoria) das perguntas abertas em `form_questions`.
    5. **[SessionsPage.tsx](../desktop/src/pages/SessionsPage.tsx):** listagem de sessões, leitura paginada de `session.jsonl` com badges de custo e inspeção estruturada de artefatos JSON via [EditorialJsonView.tsx](../desktop/src/components/EditorialJsonView.tsx).
    6. **[CostsPage.tsx](../desktop/src/pages/CostsPage.tsx):** painel financeiro de gastos LLM por etapa, modelo e período, eventos detalhados com link direto para a sessão, saldo/créditos OpenRouter e ação de backfill.
    7. **[ProfilePage.tsx](../desktop/src/pages/ProfilePage.tsx):** view dedicada na Sidebar para edição completa do `CandidateProfile` v2 ([ProfileFormSections.tsx](../desktop/src/components/ProfileFormSections.tsx)), incluindo `DiversityInfo`, `familiar_concepts`, flag `Profissional` por skill e pretensão BRL/USD.
    8. **[SettingsPage.tsx](../desktop/src/pages/SettingsPage.tsx):** 3 abas — **Contas & Serviços** (status + botões Iniciar/Parar/Reiniciar para proxy `:8787`, Resume-Matcher `:8000` e `:3000`, atalhos de login nos portais), **Aparência** e **Variáveis `.env`**.

### 3.9. Suíte de Benchmarks e Validação Empírica (`scripts/`)

| Script | Propósito | Resultado / Artefato Principal |
| :--- | :--- | :--- |
| [scripts/benchmark_triage_models.py](../scripts/benchmark_triage_models.py) | Benchmark controlado (somente leitura, 30 vagas) comparando modelos OpenRouter na Triagem Stage 2 | Calibração de `TRIAGE_MODEL="deepseek/deepseek-v4.1-flash-1214"`, prompt *evidence-first*, `temperature=0.0` e `effort_none` |
| [scripts/benchmark_tailoring_models.py](../scripts/benchmark_tailoring_models.py) | Benchmark isolado de modelos e estratégias (`prompt_id`) no tailoring do Resume-Matcher | Promoção de `RESUMEMATCHER_MODEL="anthropic/claude-haiku-5.5"`, `RESUMEMATCHER_PROMPT_ID="nudge"` e `OPENROUTER_PROXY_REASONING_MODE="effort_none"` |
| [scripts/apply_ats_mock_server.py](../scripts/apply_ats_mock_server.py) | Servidor HTTP dual-port 100% sintético simulando cenários reais de ATS (**S1–S13**, incluindo OOPIF cross-origin, upload múltiplo, DDI, 1-click e botões desabilitados) | Ambiente determinístico e reproduzível para testar o agente `apply` sem bater em portais de produção |
| [scripts/discover_apply_vision_models.py](../scripts/discover_apply_vision_models.py) | Descoberta de VLMs no catálogo OpenRouter, smoke tests de contrato e sondas visuais sobre `tests/fixtures/apply_smoke/` | Triagem rápida de modelos com visão compatíveis com `browser-use` |
| [scripts/benchmark_apply_models.py](../scripts/benchmark_apply_models.py) | Harness determinístico de benchmark da etapa `apply` com hard-gate grading, suporte a `--arms-json` e checkpoint/resume JSONL | Promoção de `BROWSER_AGENT_MODEL="mistralai/mistral-5-flash"` e do prompt de visão cirúrgica C1 (`BROWSER_AGENT_USE_VISION=True`) |

### 3.10. Cobertura de Testes Atual (`344` testes)

#### Backend, Benchmarks e Pipeline Python (`285` testes em `26` arquivos)

| Arquivo de Teste | Foco | Quantidade |
| :--- | :--- | :---: |
| [tests/test_apply_guardrails_audit.py](../tests/test_apply_guardrails_audit.py) | Guardrails de envio, proteção 1-click, confirmação e regras pós-auditoria no `apply` | 14 |
| [tests/test_ats_playbooks.py](../tests/test_ats_playbooks.py) | Catálogo modular de 13 playbooks ATS, normalizadores de URL e injeção append-only | 9 |
| [tests/test_audit_fixes.py](../tests/test_audit_fixes.py) | Correções de falsos negativos de confirmação, trava `CV_READY` sem PDF, cabeçalho LinkedIn e `max_steps` | 6 |
| [tests/test_benchmark_apply_models.py](../tests/test_benchmark_apply_models.py) | Harness determinístico, cenários S1–S13, hard-gate grading e checkpoint/resume | 17 |
| [tests/test_benchmark_tailoring_models.py](../tests/test_benchmark_tailoring_models.py) | Benchmark de tailoring e validação de configuração calibrada | 5 |
| [tests/test_benchmark_triage_models.py](../tests/test_benchmark_triage_models.py) | Benchmark de triagem Stage 2 e parser de métricas | 5 |
| [tests/test_browser_session_health.py](../tests/test_browser_session_health.py) | Reuso CDP, `DevToolsActivePort`, `SingletonLock` e preflight `Storage.getCookies` | 10 |
| [tests/test_core_costs_dates_schema.py](../tests/test_core_costs_dates_schema.py) | `DiversityInfo`, migração de datas, `llm_usage_events` e backfill de custos | 12 |
| [tests/test_costs_api.py](../tests/test_costs_api.py) | Endpoints `/api/costs/*` e consulta de créditos OpenRouter | 5 |
| [tests/test_discover_apply_vision_models.py](../tests/test_discover_apply_vision_models.py) | Descoberta de VLMs OpenRouter e fixtures sintéticas de sondas visuais | 6 |
| [tests/test_form_questions.py](../tests/test_form_questions.py) | Tabela `form_questions`, busca FTS5 e CRUD `/api/questions` | 4 |
| [tests/test_jd_extractor_audit.py](../tests/test_jd_extractor_audit.py) | Auditoria de extração de JDs, Glassdoor, LinkedIn e detecção de expiração | 19 |
| [tests/test_jev.py](../tests/test_jev.py) | `JevClient` (`noul`, `choice`, `score`, multimodal, retries, concorrência) | 6 |
| [tests/test_openrouter_nothink_proxy.py](../tests/test_openrouter_nothink_proxy.py) | Reescrita de payload (`enabled_false` / `effort_none`), forwarding e usage log | 4 |
| [tests/test_phase1_deterministic.py](../tests/test_phase1_deterministic.py) | Travas determinísticas Fase 1, `TITLE_INCLUDE_PATTERNS` e descarte de URLs | 7 |
| [tests/test_phase2.py](../tests/test_phase2.py) | Config/regex, `LinkResolver`, `JDExtractor` (inclui 3 testes com Chromium real), `ResumeMatcherBridge` bilíngue e proxy | 26 |
| [tests/test_phase2_triage_calibration.py](../tests/test_phase2_triage_calibration.py) | Prompt *evidence-first*, reasoning-off, bounds de verbosidade e calibração Stage 2 | 9 |
| [tests/test_phase3.py](../tests/test_phase3.py) | Migração SQLite, `JobApplicator`, guardrail Jev, locale `pt-BR`, HITL, reconciliação pós-HITL, MCPServer e CLI | 27 |
| [tests/test_phase4_openrouter_config.py](../tests/test_phase4_openrouter_config.py) | Configurações nativas OpenRouterModel, `use_vision`, telemetria enriquecida e defaults | 21 |
| [tests/test_scraper_dates_sdui.py](../tests/test_scraper_dates_sdui.py) | LinkedIn SDUI fallback e extração/prioridade de datas (`posted_at` / `expires_at`) | 10 |
| [tests/test_server.py](../tests/test_server.py) | CLI `serve`, REST `/api/*`, sequências multi-etapa, `job_id` por etapa, conflito `409` e WebSocket `/ws/events` | 8 |
| [tests/test_service_controls_and_pdf_reexport.py](../tests/test_service_controls_and_pdf_reexport.py) | Controles start/stop/restart de serviços locais e re-exportação de PDF | 11 |
| [tests/test_session_logging.py](../tests/test_session_logging.py) | Sanitização, `session.jsonl`, supressão de ruído HTTP/CDP e dedup `browser_use` | 8 |
| [tests/test_triage_diversity_dedup.py](../tests/test_triage_diversity_dedup.py) | Filtros de diversidade/PcD e deduplicação de JD exata/cross-city | 12 |
| [tests/test_triage_jev.py](../tests/test_triage_jev.py) | Stage 0, funil Jev (`pre_filter`/`only`/fail-open), Stage 2 paralelo e thread-safety SQLite | 12 |
| [tests/test_triage_link_audit.py](../tests/test_triage_link_audit.py) | Filtro localização/modalidade e auditoria de descarte de URLs não-vaga | 12 |
| **Subtotal Python** | **Requer ambiente fora de sandbox restrito para os 3 testes com Chromium em `test_phase2.py`** | **285** |

#### App Desktop Tauri (`59` testes: `55` Vitest + `4` Rust)

| Camada / Arquivo | Foco | Quantidade |
| :--- | :--- | :---: |
| [desktop/src/__tests__/api.test.ts](../desktop/src/__tests__/api.test.ts) | Cliente HTTP tipado (`src/lib/api.ts`), serialização de filtros, serviços, re-export e `ApiError` | 7 |
| [desktop/src/__tests__/appearance.test.ts](../desktop/src/__tests__/appearance.test.ts) | Store de aparência, sanitização, persistência `localStorage` e atributos `data-*` | 7 |
| [desktop/src/__tests__/costs_page.test.tsx](../desktop/src/__tests__/costs_page.test.tsx) | `CostsPage`: filtros, métricas, eventos, backfill e créditos OpenRouter | 7 |
| [desktop/src/__tests__/dashboard_profile_jobs.test.tsx](../desktop/src/__tests__/dashboard_profile_jobs.test.tsx) | Sequências multi-etapa + `job_id` picker no Dashboard, `ProfilePage` (diversidade/skills) e datas/duplicatas no `JobsPage` | 5 |
| [desktop/src/__tests__/error_parser.test.ts](../desktop/src/__tests__/error_parser.test.ts) | Parser editorial de erros (`src/lib/errorParser.ts`) | 4 |
| [desktop/src/__tests__/hitl_pdf.test.tsx](../desktop/src/__tests__/hitl_pdf.test.tsx) | `PdfViewer` fit-width/zoom, chips de bloqueadores `hitlParser` e fluxo HITL | 5 |
| [desktop/src/__tests__/pages.smoke.test.tsx](../desktop/src/__tests__/pages.smoke.test.tsx) | Smoke render das páginas principais, cache-bust de PDF e componentes base | 8 |
| [desktop/src/__tests__/questions_sessions.test.tsx](../desktop/src/__tests__/questions_sessions.test.tsx) | `QuestionsPage` CRUD, `SessionsPage` paginação e badges de custo | 6 |
| [desktop/src/__tests__/sidebar_appearance.test.tsx](../desktop/src/__tests__/sidebar_appearance.test.tsx) | `Sidebar` recolhível (`Ctrl+B`), `BrandMark` e `AppearanceSettingsTab` | 4 |
| [desktop/src/__tests__/ws.test.ts](../desktop/src/__tests__/ws.test.ts) | `EventStreamClient`, estados de conexão, heartbeat e reconexão | 2 |
| [desktop/src-tauri/src/sidecar.rs](../desktop/src-tauri/src/sidecar.rs) | Testes unitários Rust: resolução de raiz do projeto, `JOB_AGENT_ROOT` e parser `/api/health` | 4 |
| **Subtotal Desktop** | **`npm --prefix desktop test` + `cargo test --offline`** | **59** |

---

## 4. Revisão Crítica — Gaps Arquiteturais e Dívidas Técnicas Remanescentes

Grande parte das dívidas listadas na `v0.1.1` já foi resolvida até a `v0.2.5` (playbooks modulares para 13 ATSs, telemetria consolidada de custos no SQLite + `CostsPage`, controles start/stop/restart para serviços locais `:8787/:8000/:3000`, roteamento bilíngue PT/EN de currículos master, re-exportação de PDF sem re-tailoring e preflight CDP de sessão). Os pontos abaixo permanecem abertos:

1. **Entrypoint `[project.scripts]` em [pyproject.toml](../pyproject.toml):**
   - `pyproject.toml` ainda declara `job-agent = "job_agent:main"`, embora o ponto de entrada efetivo seja `main.py` (`uv run main.py`).
2. **Dependência direta implícita (`pillow`) em [pyproject.toml](../pyproject.toml):**
   - `starlette`, `uvicorn` e `websockets` já estão declarados explicitamente, mas `src/llm/jev_client.py` ainda depende de `PIL` (`Pillow`) apenas de forma transitiva via `uv.lock`.
3. **Templates de onboarding versionados ausentes:**
   - `.env`, `data/perfil.json` e `credentials.json` são ignorados pelo Git, mas ainda não há `.env.example` nem `data/perfil.example.json` versionados para acelerar setup de novos ambientes.
4. **Qualidade contínua e automação (CI/Lint/Types):**
   - Ainda não há workflow de CI (GitHub Actions) nem configuração padronizada de `ruff` e `mypy`/`pyright` no repositório.
5. **Empacotamento distribuível do app Tauri (`tauri build`):**
   - Hoje o `sidecar.rs` resolve o código-fonte do projeto Python no workspace (`main.py` + `.venv`/`uv`); distribuição standalone (`.AppImage`/`.deb`/`.msi`/`.dmg`) exigirá empacotar ou provisionar o runtime Python + Chromium de forma autônoma.
6. **Intervenção humana concorrente durante o `apply`:**
   - Embora `detect_submission_confirmation` reconcilie submissões concluídas ao final da execução, intervenções manuais *durante* passos intermediários do agente ainda dependem de pausa HITL ou cancelamento explícito.
7. **Telemetria anônima do `browser-use`:**
   - Avaliar definir `ANONYMIZED_TELEMETRY=false` por padrão antes de importar `browser_use` para silenciar telemetria externa em ambientes locais.

---

## 5. Roadmap de Features Futuras (Sujeito a Revisão)

> Os itens exploratórios de evolução de produto (extensão Chrome MV3, i18n completo da interface e modelo de distribuição) permanecem documentados em [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md).

### Curto Prazo (Alta prioridade / Higiene)

1. **Templates de onboarding + higiene de pacote:** criar `.env.example` e `data/perfil.example.json`, corrigir `[project.scripts]` e declarar `pillow` explicitamente em [pyproject.toml](../pyproject.toml).
2. **CI automatizado (GitHub Actions) + `ruff` + `mypy`:** validar automaticamente testes Python offline, Vitest, `tsc --noEmit` e `cargo test` em cada PR.
3. **Modo `re-fetch` em lote por filtro:** adicionar flag `fetch-jd --retry-errors` / `--refresh-platform` em CLI e ação correspondente na UI (hoje o reprocessamento unitário já funciona via `--job-id` e picker na UI).

### Médio Prazo (Experiência e Escalabilidade)

4. **Extensão Chrome MV3 local-first (`POST /api/ingest/urls`)** *(exploratório)*: extrair somente `href` de alertas no Gmail aberto e enviar para `127.0.0.1:8788`, tornando o setup OAuth2 do Google Cloud opcional.
5. **Internacionalização (i18n) completa da interface Desktop (`PT-BR` / `EN`)** *(exploratório)*: o roteamento bilíngue de currículos (`RESUMEMATCHER_MASTER_RESUME_ID_PT/EN` + `detect_job_language`) já está implementado; falta traduzir as strings da UI React com seletor de idioma.
6. **Concorrência controlada em `build-cv`:** paralelizar geração/exportação no `ResumeMatcherBridge.run()` respeitando o throughput seguro do Resume-Matcher.

### Longo Prazo (Evolução do Produto)

7. **Novas fontes de ingestão além do Gmail/Extensão:** conectores diretos, RSS/webhooks para Greenhouse, Lever, Gupy e feeds personalizados com a mesma deduplicação `sha256(canonical_url)`.
8. **Ciclo de feedback e empacotamento standalone:** correlacionar taxas de entrevista por `prompt_id`/`match_score`/`ats_score` e avaliar empacotamento/auto-update do app Tauri caso haja adoção externa.
