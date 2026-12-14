# Arquitetura e Revisão Técnica — `job-agent`

> Documento de referência arquitetural, inventário de implementação e revisão técnica do projeto **`job-agent`** (versão atual `0.1.1` na branch `feat/tauri-ui`, incorporando o backend local de `feat/tauri-backend`).
>
> Para guia rápido de instalação, execução e fluxo de contribuição, veja [README.md](../README.md). Para o roteiro prático de validações pendentes e pendências técnicas, veja [CHECKLIST.md](CHECKLIST.md). Para planos futuros exploratórios (extensão Chrome, i18n PT-BR/EN e distribuição), veja [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md).

---

## 1. Visão Geral e Princípios de Design

O `job-agent` é um pipeline assíncrono local em Python (`>= 3.12`) que automatiza a descoberta, extração, triagem, adaptação de currículo e preenchimento assistido de candidaturas a vagas de engenharia de software, operando sobre **SQLite local**, **Playwright / Chromium persistente**, **OpenRouter** (LLMs de raciocínio + modelo **System 1 TypeSafe Jev**), **Resume-Matcher**, **`browser-use` 1.x**, um **servidor local Starlette REST/WebSocket** e um **app desktop nativo em Tauri v2 + React/TypeScript**.

### Princípios centrais

1. **Deduplicação canônica determinística:** toda vaga recebe `id = sha256(canonical_url)` com inserção `INSERT OR IGNORE` em `data/jobs.db`, eliminando duplicatas vindas de múltiplos e-mails/plataformas.
2. **Arquitetura de funil com custo decrescente (System 0 → System 1 → System 2):** regras determinísticas (regex de título, anos e senioridade) barram descartes óbvios a custo zero; o modelo rápido **TypeSafe Jev** (`~typesafe/jev-latest`, `/api/alpha/decisions`) atua como filtro preliminar e guardrail visual de página; LLMs mais caros (`meta-llama/llama-3.3-70b-instruct` e modelos multimodais de navegador) só atuam nas vagas que passam nos filtros anteriores.
3. **Human-in-the-Loop (HITL) obrigatório por segurança e veracidade:** `CandidateProfile` v2 valida estritamente (`extra="forbid"`) os dados reais do candidato e aplica `strict_constraints` (`never_claim_skills`, `forbidden_actions`, `fixed_answers`, `unknown_answer_policy`). Por padrão (`auto_submit=False`), o agente para antes do envio final e ante qualquer bloqueio (CAPTCHA, login, teste técnico ou pergunta eliminatória ausente no perfil), preservando as abas abertas para revisão humana.
4. **Resiliência a falhas transitórias e anti-bot com Chromium dedicado:** execução visível (`HEADLESS=False` por padrão) com perfil persistente do Chromium em `pt-BR`, delays configuráveis (`SCRAPER_MIN_DELAY_SECONDS`–`SCRAPER_MAX_DELAY_SECONDS`), polling de desafios transitórios Cloudflare e aborto seguro sem corromper status quando há bloqueio persistente de sessão/authwall. Na interface desktop, o navegador é sempre aberto em janela normal visível (opção `headless` removida da UI; sem redimensionamento forçado de janelas).
5. **Observabilidade estruturada por sessão CLI e UI:** cada execução grava logs `DEBUG` em JSONL sanitizado (`data/logs/sessions/<session_id>/session.jsonl`) e artefatos estruturados de página e transcripts (`pages/*.json`), com redação automática de segredos e omissão de payloads binários/imagens — além de streaming em tempo real para o app desktop via WebSocket.
6. **App desktop nativo acoplado via sidecar local (`Tauri v2 + Starlette ASGI`):** o shell Rust (`desktop/src-tauri`) gerencia o ciclo de vida do servidor Python em `127.0.0.1:8788`, enquanto a UI React consome REST + WebSocket para disparar etapas, revisar fila HITL com preview inline de PDF (`pdfjs-dist`), inspecionar sessões, configurar `.env`/`perfil.json` e abrir o Chromium persistente ou o diretório do PDF no gerenciador de arquivos do sistema.

---

## 2. Arquitetura de Alto Nível e Fluxo do Pipeline

```mermaid
flowchart LR
    subgraph Desktop["App Desktop Tauri v2 (desktop/)"]
        UI["React 19 + TypeScript + Tailwind v4<br/>(Dashboard, Vagas, HITL, Sessoes, Config)"]
        RUST["Shell Rust (src-tauri)<br/>SidecarState + Notifications + Opener"]
    end

    subgraph Server["API Local (src/server/, 127.0.0.1:8788)"]
        API["Starlette ASGI + Uvicorn<br/>REST /api/* + WS /ws/events"]
        RUNNER["PipelineRunner<br/>(lock 1 tarefa ativa + EventHub)"]
    end

    RUST -->|"autostart / healthcheck<br/>main.py serve"| API
    UI <-->|"HTTP + WebSocket<br/>logs, progresso e HITL"| API
    API --> RUNNER
    API -->|"POST /api/browser/launch"| CHROME["Chromium Persistente<br/>(janela normal, perfil pt-BR)"]

    G["Gmail API OAuth2<br/>(label:vagas is:unread)"] -->|"Fase 1: ingest"| LR["LinkResolver<br/>Unwrap + HTTP Redirects<br/>+ Descarte Preventivo"]
    LR -->|"INSERT OR IGNORE<br/>sha256(canonical_url)"| DB[("SQLite WAL<br/>data/jobs.db")]

    DB -->|"Status: NEW<br/>Fase 2.1: fetch-jd"| JDE["JDExtractor<br/>Playwright Chromium<br/>Persistente (pt-BR)"]
    JDE -->|"Titulo excluido"| TO["TRIAGED_OUT"]
    JDE -->|"Vaga encerrada"| EXP["EXPIRED"]
    JDE -->|"Auth/CAPTCHA persistente"| ABORT["Aborta lote<br/>(mantem NEW)"]
    JDE -->|"JD extraida e limpa"| JDF["JD_FETCHED"]

    JDF -->|"Fase 2.2: triage"| S0["Stage 0: Regras<br/>(Titulo, Anos, Senioridade)"]
    S0 -->|"Aprovada"| S1["Stage 1: TypeSafe Jev<br/>score / pre_filter"]
    S1 -->|"Fail-open ou score >= min"| S2["Stage 2: LLM OpenRouter<br/>JSON Estrito + Travas Pos-LLM"]
    S2 -->|"match_score >= 65"| TIN["TRIAGED_IN"]
    S2 -->|"REJECT / < 65"| TO

    TIN -->|"Fase 2.3: build-cv"| PROXY["Proxy No-Think Local<br/>127.0.0.1:8787"]
    PROXY <-->|"reasoning: enabled=false"| OR["OpenRouter API"]
    TIN -->|"autostart proxy -> backend -> frontend"| RM["Resume-Matcher<br/>FastAPI :8000 + Next :3000"]
    RM <-->|"llm calls"| PROXY
    RM -->|"PDF adaptado + ATS score<br/>(fallback local Playwright)"| CVR["CV_READY"]

    CVR -->|"Fase 3: apply"| GUARD["Guardrail Multimodal Jev<br/>(Screenshot + DOM)"]
    GUARD -->|"already_applied"| APP["APPLIED"]
    GUARD -->|"expired"| EXP
    GUARD -->|"captcha/login/final_review"| HITL["HITL_PENDING"]
    GUARD -->|"job_open / form_in_progress"| BU["browser-use Agent<br/>(mode=ultrafast, REPL + OOPIF)"]
    BU -->|"request_human_review<br/>(sem confirmacao na pagina)"| HITL
    BU -->|"auto_submit=True ou<br/>confirmacao detectada pos-HITL"| APP

    RUNNER -->|"orquestra etapas"| G
    RUNNER -->|"orquestra etapas"| JDE
    RUNNER -->|"orquestra etapas"| S0
    RUNNER -->|"orquestra etapas"| RM
    RUNNER -->|"orquestra etapas"| GUARD
    API <-->|"leitura/escrita SQL + PDF"| DB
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
    TRIAGED_IN --> ERROR: falha Resume-Matcher / PDF

    CV_READY --> HITL_PENDING: request_human_review / auto_submit=False
    CV_READY --> APPLIED: auto_submit=True / already_applied / confirmacao pos-HITL
    CV_READY --> EXPIRED: vaga encerrada no apply / guardrail
    CV_READY --> ERROR: falha no agente / timeout

    HITL_PENDING --> APPLIED: --retry-hitl / confirmacao detectada / UI HITL / MCP mark_job_status
    ERROR --> CV_READY: --retry-errors (se possuir pdf_path)
```

---

## 3. Inventário Técnico — O Que Temos Até Agora

### 3.1. Núcleo, Configuração, Banco e CLI

| Módulo | Responsabilidades Principais | Detalhes-Chave |
| :--- | :--- | :--- |
| [main.py](../main.py) | CLI `argparse` unificada | 9 subcomandos: `ingest`, `fetch-jd`, `triage`, `build-cv`, `pipeline`, `apply`, `mcp`, `serve`, `status`. Flags globais `--log-level`, `--log-format` (`text`/`json`), `--no-session-log`. Códigos de saída `0` (`EXIT_OK`), `1` (`EXIT_PARTIAL`), `2` (`EXIT_CONFIG`), `130` (`Ctrl+C`). |
| [src/config.py](../src/config.py) | `Settings` (`pydantic-settings`), modelos de domínio e `CandidateProfile` v2 | Carrega `.env` em modo *lazy* (PEP 562), incluindo `BROWSER_CDP_URL` opcional para acoplamento a sessão Chromium existente. `JobPosting` valida SHA-256 da URL. `CandidateProfile` usa `_StrictModel(extra="forbid")` com `personal` (inclui `zip_code`, `phone` E.164), `links`, `tech_stack`, `experience`, `education`, `projects`, `languages`, `salary`, `location`, `target_seniority` e `strict_constraints`. |
| [src/db.py](../src/db.py) | Persistência SQLite (`data/jobs.db`) sem ORM | Modo `WAL`, `timeout=10s`, índice `idx_jobs_status_created`. Migração automática idempotente (`_needs_table_migration` / `_migrate_jobs_table`) mantendo dados ao atualizar colunas ou `CHECK (status IN (...))`. Métodos dedicados para cada transição (`save_extracted_jd`, `save_triage_result`, `mark_hitl_pending`, `mark_applied`, `mark_already_applied`, `count_applied_today`, `get_pipeline_summary`). |
| [src/logging_utils.py](../src/logging_utils.py) | Logging estruturado e rastreamento de sessão | Cria `data/logs/sessions/<ts>_<cmd>_<pid>/session.jsonl` (`DEBUG`) + pasta `pages/`. `sanitize_log_payload` mascara tokens (`Bearer ...`, `api_key`, `secret`, `token`, preservando contadores como `input_tokens`) e resume bytes/imagens (`data:image/...`). Deduplica logs de `browser_use` via `_SessionRecordDedupFilter` + `_handler_reachable_above` e silencia `httpx`, `httpx2`, `httpcore`, `httpcore2`, `openai._base_client`, `cdp_use` abaixo de `WARNING`. |

### 3.2. Fase 1 — Ingestão e Resolução de Links

- **[src/ingestion/gmail_client.py](../src/ingestion/gmail_client.py):**
  - Autenticação OAuth2 (`gmail.modify`) via `credentials.json` + `token.json` com escrita atômica (`chmod 0600`) e refresh automático.
  - Busca mensagens por `GMAIL_QUERY` (padrão `label:vagas is:unread`), percorre partes MIME (`text/html` preferencial, fallback `text/plain`) em thread separada via `asyncio.to_thread` (pois `httplib2` não é thread-safe) e só marca como lido após persistência bem-sucedida (respeitando `--no-mark-read`).
- **[src/ingestion/link_resolver.py](../src/ingestion/link_resolver.py):**
  - Extrai links com BeautifulSoup (`lxml`), normaliza wrappers conhecidos (`linkedin.com/comm/...`, `l.facebook.com`, redirects do Indeed/Glassdoor/Click trackers) inclusive com suporte a `urljoin` para redirects relativos.
  - Aplica descarte preventivo **zero-HTTP** (`should_discard_url`) para domínios agregadores/ruído (`trabajo.org`, `bebee.com`, `jooble.org`, `neuvoo.com`, redes sociais) e caminhos de listagem/busca sem vaga específica (`/jobs/search/`, `/jobs/search-results`, `/empregos-...`, `/Vaga/...-SRCH`, `/job-listing/` sem ID).
  - Resolvido o HTTP assíncrono (`httpx` com semáforo `HTTP_MAX_CONCURRENCY=8`, retries e `HTTP_MAX_REDIRECTS=10`), valida `is_job_url` (exige esquema `http`/`https` e `netloc` não vazio) e aplica `canonicalize_url` para deduplicação consistente.

### 3.3. Fase 2.1 — Extração e Limpeza de JDs (`JDExtractor`)

- **[src/scraper/jd_extractor.py](../src/scraper/jd_extractor.py):**
  - Executa Playwright com `launch_persistent_context` (ou `connect_over_cdp` quando `BROWSER_CDP_URL` está definido), `locale="pt-BR"`, `HEADLESS=False` por padrão, `viewport=1366x900` e flags de disfarce de automação (`--disable-blink-features=AutomationControlled`).
  - Expande botões `"Ver mais"` / `"Show more"` (`_EXPAND_SELECTORS`), sonda o DOM (`_probe_dom`) para banners, formulários de login e iframes de CAPTCHA.
  - **Ordem de extração (`extract_job_content_from_html`):**
    1. Gupy (`[data-testid='text-section']`);
    2. Seletores específicos de JD (`#job-details`, `.jobs-description__content`, `[data-test='jobDescriptionContent']`, `[data-testid='expandable-text-box']`, etc.);
    3. JSON-LD `JobPosting` (`_extract_json_ld_job`) antes de fallbacks genéricos;
    4. Fallbacks amplos (`article`, `main`, `[role='main']`, `body`).
  - **Limpeza estrutural do LinkedIn (`clean_linkedin_jd_text`, bilíngue EN + PT-BR):** quando o LinkedIn logado cai no fallback `<main>`, preserva apenas cabeçalho conciso (empresa, título, local, modalidade/regime) + `Sobre a vaga` / `About the job`, removendo botões de IA/ações, `Pessoas que você pode contatar` / `People you can contact`, `Ative um alerta...` / `Set alert...`, `Estatísticas sobre as candidaturas/empresa` (Bing/Concorrentes), card `Sobre a empresa` / `About the company` e `Mais vagas` / `More jobs`.
  - **Cloudflare & Anti-bot (`detect_auth_block`):** espera ativa para desafios transitórios (EN + PT-BR, incluindo `"Verificação adicional necessária"` / `"Just a moment"` / `"Um momento"`), e bloqueio seguro (`AuthBlockError`) se login/CAPTCHA persistir (preservando status `NEW` e salvando snapshot diagnóstico `*_jd_blocked_*.json`).
  - **Descarte preventivo por título:** títulos casando `TITLE_EXCLUDE_PATTERNS` vão direto para `TRIAGED_OUT` em `fetch-jd` antes de qualquer chamada de LLM.
  - **Correção de estabilidade no Chromium:** `_reset_page` abre a nova aba antes de fechar a antiga para evitar erro `Target.createTarget: Failed to open a new tab` quando a janela fecharia com zero abas.

### 3.4. Fase 2.2 — Triagem Inteligente em 3 Estágios + TypeSafe Jev

- **[src/llm/jev_client.py](../src/llm/jev_client.py):**
  - Cliente `httpx.AsyncClient` para a OpenRouter Decisions API (`https://openrouter.ai/api/alpha/decisions`, modelo padrão `~typesafe/jev-latest`).
  - Suporta perguntas `noul` (binária calibrada `[0, 1]`), `choice` (distribuição discreta + confiança) e `score` (escala ordinal normalizada para `[0.0, 1.0]`).
  - Normaliza imagens base64 via Pillow (`_MIN_IMAGE_DIM=280`, `_MAX_IMAGE_DIM=1568`, `_MAX_IMAGE_PIXELS`), controla concorrência (`JEV_CONCURRENCY=8`) e faz retries com backoff em `429`, `5xx` e timeouts.
- **[src/triage/classifier.py](../src/triage/classifier.py):**
  - **Estágio 0 (Determinístico):** `check_hard_disqualifiers` rejeita títulos em `TITLE_EXCLUDE_PATTERNS`, suporte/helpdesk, `jovem aprendiz`, cargos não-TI e JDs que exijam senioridade incompatível ou `> TRIAGE_MAX_REQUIRED_YEARS` (padrão `4` anos).
  - **Estágio 1 (TypeSafe Jev):** quando `JEV_ENABLED=True`, avalia um resumo da vaga (`_MAX_JEV_JD_CHARS=3000`) com escala de 5 níveis (`0..4`). No modo `pre_filter` (padrão), vagas com score normalizado `< JEV_PREFILTER_MIN_SCORE` (`0.35`) são rejeitadas como `TRIAGED_OUT`; falhas no Jev operam em **fail-open** encaminhando ao Estágio 2. No modo `only`, o Jev decide diretamente sem Estágio 2.
  - **Estágio 2 (`TRIAGE_MODEL` via `AsyncOpenAI`):** executa em paralelo sob semáforo (`--concurrency` ou `TRIAGE_CONCURRENCY=4`), exigindo JSON estrito validado por `TriageResult`, enquanto persistências SQLite ocorrem apenas no event loop principal após coleta/conclusão segura. Aplica travas pós-LLM (corte em `TRIAGE_MIN_SCORE=65.0` e checagem de `seniority`/anos).

### 3.5. Fase 2.3 — Resume-Matcher, Prompt Nudge e Proxy OpenRouter No-Think

- **[scripts/openrouter_nothink_proxy.py](../scripts/openrouter_nothink_proxy.py):**
  - Micro-proxy ASGI (`Starlette` + `uvicorn` + `httpx`, escuta padrão `127.0.0.1:8787`) que expõe `/health` e repassa chamadas para `https://openrouter.ai/api/v1`.
  - Em `POST .../chat/completions`, remove `"reasoning_effort"` (evitando conflito ou ativação indesejada em modelos que não aceitam `"minimal"` ou cujo backend do Resume-Matcher rejeita `"none"`) e injeta `"reasoning": {"enabled": false}` (ou `{"effort": "none"}`), com suporte completo a respostas streaming SSE e não-streaming.
- **[src/resume/matcher_bridge.py](../src/resume/matcher_bridge.py):**
  - **Ciclo de autostart em `run()`:** verifica e sobe em ordem estrita:
    1. `ensure_proxy_running()` (`GET /health` em `OPENROUTER_PROXY_URL` → sobe `scripts/openrouter_nothink_proxy.py` com log em `data/openrouter_proxy.log`);
    2. `ensure_backend_running()` (`GET /api/v1/health` → sobe `uv run app` em `RESUMEMATCHER_BACKEND_DIR` com log em `data/resumematcher_backend.log`);
    3. `ensure_frontend_running()` (sobe `npm run start` ou `npm run dev` em `RESUMEMATCHER_FRONTEND_DIR` para renderização fiel do `/pdf`);
    4. `ensure_llm_configured()` (configura provedor/modelo caso não configurado, sincroniza `enable_interview_prep` via `/api/v1/config/features` e sincroniza `default_prompt_id` para `RESUMEMATCHER_PROMPT_ID`, padrão `"nudge"`, via `/api/v1/config/prompts`).
  - **Geração e exportação:** limpa a JD (`clean_jd_for_tailoring` removendo ruídos de benefícios/LGPD antes do tailoring), envia `prompt_id` para `POST /api/v1/resumes/improve`, sanitiza e ajusta headline quando compatível (`sanitize_headline_title`), captura `ats_score` e detalhes (`sub_scores`, `missing_keywords`, `recommendations`), exporta PDF via `/api/v1/resumes/{id}/pdf` e usa renderização local HTML→PDF via Playwright (`render_resume_data_to_html`) como fallback se o backend PDF não estiver disponível.

### 3.6. Fase 3 — Candidatura Autônoma (`browser-use`), HITL, OOPIF e MCP

- **[src/agent/applicator.py](../src/agent/applicator.py):**
  - **Guardrail pré-agente (`_run_browser_guardrail`):** antes de gastar tokens do agente visual pesado, navega/sonda a aba (`_GUARD_PROBE_JS`) e captura screenshot opcional, pedindo ao TypeSafe Jev (`choice`) a classificação em 7 estados (`job_open`, `already_applied`, `expired`, `captcha_cloudflare`, `login_required`, `form_in_progress`, `final_review`). Vagas já candidatadas (`APPLIED` sem consumir cota diária), expiradas (`EXPIRED`) ou bloqueadas (`HITL_PENDING` com pausa interativa opcional no terminal) são resolvidas antes de abrir o loop principal.
  - **Locale & Fingerprint PT-BR:** `_ensure_chromium_pt_br_preferences` grava `intl.accept_languages` e `selected_languages` (`"pt-BR,pt"`) no `Default/Preferences` do perfil persistente antes de iniciar o Chromium, combinado com override temporário de `LANGUAGE="pt_BR:pt"` durante `browser.start()` e comandos CDP `Emulation.setLocaleOverride` / `Emulation.setUserAgentOverride` (`acceptLanguage="pt-BR,pt;q=0.9"`). Suporta conexão opcional via `BROWSER_CDP_URL`.
  - **Agente `browser-use` (`mode="ultrafast"`):**
    - `Request` + execução em REPL Python persistente com tools do agente: `request_human_review`, `mark_already_applied` e `mark_job_expired`.
    - `_install_live_history_tracker` usa hooks de `CombinedCapability` (`before_model_request`, `after_model_request`, `before_tool_execute`, `after_tool_execute`) + fallback em `agent._reports.rec.steps` para salvar transcripts completos (`*_transcript.json`, incluindo steps, uso de tokens e `cost_usd`) mesmo quando cancelado por HITL ou `Ctrl+C`.
    - **Regras operacionais injetadas no prompt & system extension:**
      - Anti-truncamento: chamar `bu.state(max=30000)` ou `js(...)` sempre que `bu.state(max=3000)` exibir `cut here` / `lines cut` (ex.: formulários `*.inhire.app` abaixo de JD longa);
      - Telefone DDI `+55` e `zip_code` literal do perfil (nunca enviar com prefixo `+1`/EUA);
      - Playbook para Glassdoor → `smartapply.indeed.com` (`list_tabs()` + `switch_tab(...)`, diferenciar "Candidatar" de "Salvar vaga");
      - Playbook OOPIF / iframes cross-origin (`form-app.inhire.app`): `iframe_target(...)`, `js(..., target_id=tid)` e `click_at_xy(x, y)` com coordenadas somadas do iframe;
      - Rádios/checkboxes customizados ocultos (`Target hidden`): clicar em `<label>`/`<span>` via `js(...)` ou `click_at_xy(...)`;
      - Verificação pré-HITL de campos `*` preenchidos e botão de envio não `disabled`.
  - **Reconciliação pós-HITL (`detect_submission_confirmation` / `_resolve_hitl_or_manual_submission`):** captura o catálogo da página (`_capture_page_catalog`) ao parar por HITL ou `auto_submit=False`; se detectar banners bilíngues explícitos de candidatura enviada (`"sua candidatura foi enviada"`, `"candidatura enviada agora"`, `"your application was sent"`, `"application submitted"`, etc.), promove automaticamente o registro no banco para `APPLIED` em vez de deixá-lo preso em `HITL_PENDING`.
- **[src/mcp_server.py](../src/mcp_server.py):**
  - Servidor `MCPServer` (`mcp >= 2.3.0`) em transporte `stdio` expondo 4 tools: `get_pipeline_summary`, `list_hitl_jobs`, `mark_job_status` e `trigger_pipeline_step` (`ingest`, `fetch-jd`, `triage`, `build-cv`).

### 3.7. API Local REST & WebSocket (`src/server/`)

Subida via `uv run main.py serve` (padrão `127.0.0.1:8788`), fornece a ponte local desacoplada entre o pipeline Python e a interface Tauri:

- **[src/server/app.py](../src/server/app.py):**
  - Aplicação `Starlette` + `Uvicorn` com `CORSMiddleware` restrita a `localhost`, `127.0.0.1`, `tauri://localhost` e `https://tauri.localhost`.
  - **Endpoints REST:**
    - `GET /api/health` e `GET /api/summary` (contagens por status, aplicados hoje, médias de score e `max_daily_applications`);
    - `GET /api/jobs` (filtros `status`, `platform`, `q`, `limit`, `offset`), `GET /api/jobs/{job_id}`, `POST /api/jobs/{job_id}/status` e `GET /api/jobs/{job_id}/pdf` (streaming `FileResponse` com `content_disposition_type="inline"` e validação de caminho dentro de `RESUMES_DIR`/`DATA_DIR`);
    - `GET /api/pipeline/status`, `POST /api/pipeline/run`, `POST /api/pipeline/cancel`;
    - `GET /api/sessions`, `GET /api/sessions/{session_id}` e `GET /api/sessions/{session_id}/artifacts/{artifact_name}` (validação de ID contra path traversal via `_SAFE_SESSION_ID_RE`);
    - `GET`/`PUT /api/config/profile` (`CandidateProfile` v2), `GET`/`PATCH /api/config/settings` (mascaramento de `OPENROUTER_API_KEY` e atualização atômica do `.env`), `GET /api/accounts/status`, `GET /api/services/status` (proxy `:8787`, Resume-Matcher `:8000` e `:3000`);
    - `POST /api/browser/launch` (abre o Chromium persistente dedicado com a URL alvo).
  - **WebSocket `GET /ws/events`:** envia snapshot inicial (`hello` com `summary`, `pipeline` e `recent_events`), suporta heartbeat `ping`/`pong` e transmite eventos em tempo real.
- **[src/server/events.py](../src/server/events.py):**
  - `EventHub` thread-safe (`loop.call_soon_threadsafe`) com histórico em memória (`history_limit=250`) e filas assinantes (`queue_maxsize=512`).
  - `WebSocketLogHandler` + `capture_logs_to_hub` anexam temporariamente aos loggers root e `browser_use`, sanitizando payloads via `sanitize_log_payload` antes de emitir eventos `log`.
- **[src/server/runner.py](../src/server/runner.py):**
  - `PipelineRunner` garante no máximo 1 execução em background por vez (`PipelineConflictError` → HTTP `409`), cria sessão em `SESSION_LOGS_DIR` (`ui_<step>`) e publica `task_started`, `task_finished`, `task_failed`, `task_cancelled`, `db_updated` e `hitl_pending` (detectando novas vagas que entraram em `HITL_PENDING` ao final da etapa).
- **[src/server/services.py](../src/server/services.py):**
  - Camada de serviços para consultas/paginação SQLite, resolução segura de PDFs, leitura/escrita atômica do `.env` (whitelist `_EDITABLE_ENV_KEYS` + rollback automático em caso de erro de validação em `Settings`), manipulação de `data/perfil.json`, leitura paginada de `session.jsonl`/`pages/*.json` e inicialização direta do Chromium persistente em janela normal (`launch_browser_session`, com `--lang=pt-BR` e `--disable-blink-features=AutomationControlled`).

### 3.8. App Desktop Nativo (`desktop/` — Tauri v2 + React/TypeScript)

- **Shell Nativo Rust ([desktop/src-tauri/](../desktop/src-tauri)):**
  - Escolhido Tauri v2 (no Linux via WebKitGTK) em vez de Electron porque `browser-use` 1.x exige `Target.createTarget` via CDP, não suportado por `WebContentsView` do Electron; assim o app nativo permanece dedicado à operação/monitoramento enquanto o Chromium persistente roda isolado em janela normal sob demanda.
  - [desktop/src-tauri/src/sidecar.rs](../desktop/src-tauri/src/sidecar.rs): `SidecarState` localiza a raiz do projeto (ou `JOB_AGENT_ROOT`), detecta backend prévio em `127.0.0.1:8788` (`managed = false`) ou inicia `<root>/.venv/bin/python main.py serve` (fallback `uv run`), aguarda `/api/health`, expõe comandos IPC `backend_status` e `restart_backend`, e encerra o processo filho graciosamente no fechamento da janela (`SIGTERM` com fallback `kill`).
  - [desktop/src-tauri/src/lib.rs](../desktop/src-tauri/src/lib.rs), [tauri.conf.json](../desktop/src-tauri/tauri.conf.json) e [capabilities/default.json](../desktop/src-tauri/capabilities/default.json): janela principal `960x900` (`minWidth: 640`, `minHeight: 600`), plugins `tauri-plugin-notification` (alertas nativos para `hitl_pending`) e `tauri-plugin-opener` (`openExternalUrl` e `revealItemInDir` para abrir o gerenciador de arquivos do sistema na pasta do PDF).
- **Interface React ([desktop/src/](../desktop/src)):**
  - Stack: React 19, TypeScript, Vite, Tailwind CSS v4, `lucide-react` e `pdfjs-dist`.
  - **Navegação (`Sidebar` + `TopBar` + `App.tsx`):**
    - **Dashboard ([DashboardPage.tsx](../desktop/src/pages/DashboardPage.tsx)):** cards do funil, cota diária, médias de Match/ATS e disparo parametrizado de etapas (`ingest`, `fetch-jd`, `triage`, `build-cv`, `pipeline`, `apply`) com limites explícitos validados nos inputs e sem opção `headless` na UI.
    - **Vagas ([JobsPage.tsx](../desktop/src/pages/JobsPage.tsx)):** busca textual, filtros por status e plataforma, lista e inspetor detalhado com `CopyableText` para URL/ID, atualização manual de status, abertura do link no Chromium persistente, botão para revelar PDF no gerenciador de arquivos do SO e preview inline do currículo.
    - **Revisão HITL ([HitlReviewPage.tsx](../desktop/src/pages/HitlReviewPage.tsx)):** fila `HITL_PENDING` com visualização lado a lado de JD/triagem/motivo HITL, preview do PDF, abertura no Chromium, disparo `--retry-hitl` por vaga e promoção manual de status.
    - **Sessões & Logs ([SessionsPage.tsx](../desktop/src/pages/SessionsPage.tsx)):** listagem de sessões (`data/logs/sessions/`), leitura paginada de `session.jsonl` e visualização de artefatos JSON em `pages/`.
    - **Configurações ([SettingsPage.tsx](../desktop/src/pages/SettingsPage.tsx)):** status de contas/serviços (`OpenRouter`, `Gmail`, `Chromium`, `Resume-Matcher` e proxy `:8787`), editor seguro de variáveis `.env` (sem exposição de `HEADLESS` na UI) e editor visual de `data/perfil.json` (`CandidateProfile` v2).
    - **Drawer ao Vivo ([LiveLogDrawer.tsx](../desktop/src/components/LiveLogDrawer.tsx)):** stream WebSocket (`EventStreamClient` em [ws.ts](../desktop/src/lib/ws.ts)) com buffer de até 500 entradas, filtro por nível e reconexão exponencial automática.
  - **Adaptações de UX para WebKitGTK / Desktop:**
    - [PdfViewer.tsx](../desktop/src/components/PdfViewer.tsx): renderiza PDFs em `<canvas>` via `pdfjs-dist` (com zoom), evitando `<iframe>` em branco no WebKitGTK (que não possui visualizador PDF nativo embutido).
    - [Select.tsx](../desktop/src/components/Select.tsx): dropdown customizado via portal React respeitando o tema escuro em vez do popup nativo claro do GTK.

### 3.9. Cobertura de Testes Atual (`101` testes)

#### Backend e Pipeline Python (`84` testes)

| Arquivo de Teste | Foco | Quantidade |
| :--- | :--- | :---: |
| [tests/test_jev.py](../tests/test_jev.py) | `JevClient` (noul, choice, score, batch, normalização multimodal, retries, concorrência) e defaults | 6 |
| [tests/test_openrouter_nothink_proxy.py](../tests/test_openrouter_nothink_proxy.py) | Reescrita de payload (`enabled_false` / `effort_none`), normalização de path e forwarding | 4 |
| [tests/test_phase2.py](../tests/test_phase2.py) | Config/regex de títulos, `LinkResolver`, `JDExtractor` Chromium real, limpeza LinkedIn EN/PT-BR, Cloudflare bilíngue, `ResumeMatcherBridge` + autostart de proxy | 23 |
| [tests/test_phase3.py](../tests/test_phase3.py) | Migração SQLite, `JobApplicator`, guardrail Jev, locale `pt-BR`, HITL thread-safe, promoção pós-HITL, captura parcial no cancelamento, MCPServer e CLI | 27 |
| [tests/test_server.py](../tests/test_server.py) | Parser CLI `serve`, `/api/health`, `/api/summary`, filtros/PDF traversal, conflito `409`/cancelamento, WebSocket `/ws/events` ao vivo, config/sessions | 5 |
| [tests/test_session_logging.py](../tests/test_session_logging.py) | Sanitização, `session.jsonl`, supressão de ruído HTTP/OpenAI/CDP, não-duplicação de `browser_use` | 7 |
| [tests/test_triage_jev.py](../tests/test_triage_jev.py) | Desqualificadores Stage 0, funil Jev (`pre_filter` / `only` / fail-open), Stage 2 paralelo e thread-safety SQLite | 12 |
| **Subtotal Python** | **Requer ambiente fora de sandbox restrito para os 3 testes que abrem Chromium em `test_phase2.py`** | **84** |

#### App Desktop Tauri (`17` testes)

| Camada / Arquivo | Foco | Quantidade |
| :--- | :--- | :---: |
| [desktop/src/__tests__/api.test.ts](../desktop/src/__tests__/api.test.ts) | Cliente HTTP tipado (`src/lib/api.ts`), serialização de filtros e tratamento de `ApiError` | 5 |
| [desktop/src/__tests__/ws.test.ts](../desktop/src/__tests__/ws.test.ts) | `EventStreamClient`, estados de conexão, heartbeat e reconexão | 2 |
| [desktop/src/__tests__/pages.smoke.test.tsx](../desktop/src/__tests__/pages.smoke.test.tsx) | Smoke render das 5 páginas (`DashboardPage`, `JobsPage`, `HitlReviewPage`, `SessionsPage`, `SettingsPage`), `CopyableText`, `PdfViewer` e `Select` customizado | 6 |
| [desktop/src-tauri/src/sidecar.rs](../desktop/src-tauri/src/sidecar.rs) | Testes unitários Rust: resolução de raiz do projeto, fallback `JOB_AGENT_ROOT` e parser de resposta HTTP `/api/health` | 4 |
| **Subtotal Desktop** | **`npm --prefix desktop test` + `cargo test --offline`** | **17** |

---

## 4. Revisão Crítica — O Que Falta Averiguar, Testar e Corrigir

### 4.1. Testes Ao Vivo Ainda Pendentes (Após Correções Recentes)

Mesmo com **84** testes Python + **17** testes do App Desktop passando em ambiente de testes, os seguintes fluxos em sites reais e na janela nativa Tauri ainda dependem de execução prática fim a fim:

1. **Validação ao vivo do App Tauri (`npm --prefix desktop run tauri dev`):**
   - Validar ciclo completo: autostart do sidecar `:8788`, WebSocket em tempo real no `LiveLogDrawer`, disparo de etapas no `DashboardPage`, abertura do Chromium em janela normal, preview `PdfViewer` + botão `revealItemInDir` no gerenciador de arquivos e disparo de notificação nativa ao entrar vaga em `HITL_PENDING`.
2. **InHire — Formulário longo com campos no meio (`Jump`, `f9e82b2edb04`):**
   - Validar em execução real (`--retry-hitl`) se o novo reforço de `bu.state(max=30000)` faz o Gemma 4 enxergar `Nome`, `E-mail`, `phoneCountry` (`+55`), `phone` e `linkedinUsername` que antes ficavam dentro do corte `... 17 lines cut here`, preenchendo tudo até habilitar o botão de envio ou reportando corretamente eventual trava de reCAPTCHA (`g-recaptcha-response`).
3. **InHire — Formulário final em `iframe` cross-origin (`form-app.inhire.app`):**
   - Na tentativa anterior com a *Grupo AG Capital*, o preenchimento das perguntas dentro do iframe foi concluído manualmente. Falta observar uma execução completa onde o agente use `iframe_target` + `js(..., target_id=tid)` + `click_at_xy(...)` autonomamente até a tela final.
4. **Indeed (`co.indeed.com`) com Cloudflare PT-BR (`ef0f04caebc3`):**
   - Vaga resetada para `NEW` no banco; falta rodar `fetch-jd` ao vivo para validar o polling/bloqueio com `"Verificação adicional necessária"` e observar o comportamento do `apply` na sequência.
5. **Glassdoor → `smartapply.indeed.com` em produção:**
   - Validar em uma vaga real do Glassdoor que redireciona para `smartapply.indeed.com` a troca automática de aba (`list_tabs()` + `switch_tab()`), detecção de `"Você se candidatou"` via `mark_already_applied`, e coleta do catálogo pós-página caso surjam etapas novas.
6. **Autostart completo do `build-cv` com proxy `openrouter_nothink_proxy.py` + `Resume-Matcher`:**
   - Garantir que, com proxy e backend desligados, `uv run main.py build-cv` sobe automaticamente o proxy `:8787`, o backend `:8000` e o frontend `:3000`, e checar `data/openrouter_proxy.log` confirmando `dropped_reasoning_effort=... status=200` com `deepseek/deepseek-v4.1-flash`.
7. **Páginas em Inglês (EN) de ponta a ponta:**
   - Testar ao vivo `fetch-jd` → `triage` → `build-cv` → `apply` em vagas 100% em inglês (ex.: TuxCare `16f16f61ed3f`, Sezzle `ec85b057962a`, Adobe `ef7fffa1ebf1`), confirmando `clean_linkedin_jd_text`, extração de requisitos e detecção bilíngue no `apply`.
8. **Flags e superfícies menos exercitadas ao vivo:**
   - `--retry-errors`, `--auto-submit` (em ambiente/vaga controlada), `--log-format json`, comando `pipeline` integrado e uso real do `uv run main.py mcp` conectado a um cliente MCP (ex.: Claude Desktop / IDE / Antigravity).

### 4.2. Gaps Arquiteturais e Dívidas Técnicas Identificadas

1. **Entrypoint `[project.scripts]` em [pyproject.toml](../pyproject.toml):**
   - `pyproject.toml` declara `job-agent = "job_agent:main"`, mas não há pacote `src/job_agent` nem `job_agent.py` (atualmente tudo roda via `uv run main.py`).
2. **Dependência direta implícita em [pyproject.toml](../pyproject.toml):**
   - `starlette`, `uvicorn` e `websockets` já foram declarados diretamente na `feat/tauri-backend`, porém `src/llm/jev_client.py` ainda importa `PIL` (`Pillow`) como dependência transitiva apenas no `uv.lock`; convém declarar `pillow` explicitamente em `pyproject.toml`.
3. **Falta de templates de onboarding versionados:**
   - `.env`, `data/perfil.json` e `credentials.json` são corretamente ignorados no `.gitignore`, mas ainda não existem `.env.example` nem `data/perfil.example.json` no repositório para novos ambientes/colaboradores.
4. **Ciclo de vida de processos auxiliares em background:**
   - O sidecar `:8788` já é gerenciado pelo Tauri (`SidecarState`), mas o proxy `:8787`, o backend `:8000` e o frontend `:3000` do Resume-Matcher são iniciados com `start_new_session=True` pelo `matcher_bridge.py` e permanecem ativos após o `build-cv` sem comando unificado para encerramento ou recarga limpa.
5. **Empacotamento distribuível do app Tauri (`tauri build`):**
   - Hoje o `sidecar.rs` resolve o código-fonte do projeto Python no workspace (`main.py` + `.venv`/`uv`); para distribuição standalone em `.AppImage`/`.deb`/`.msi`/`.dmg`, será necessário empacotar ou provisionar o runtime Python + Chromium de forma autônoma.
6. **Intervenção humana concorrente durante o `apply`:**
   - Embora `detect_submission_confirmation` já reconcilie submissões concluídas até o fim da execução, se o usuário mexer manualmente na aba *enquanto* o agente ainda está no meio de passos intermediários (como ocorreu na Dexian), o agente não sabe pausar ou ceder controle até ser interrompido ou chamar HITL.
7. **Qualidade contínua e automação:**
   - Não há workflow de CI (GitHub Actions), linter/formatter (`ruff`) ou type-checker (`mypy` / `pyright`) configurados no repositório.
8. **Telemetria de terceiros e métricas consolidadas:**
   - O `browser-use` emite log de telemetria anônima a cada execução (`ANONYMIZED_TELEMETRY=false` não está definido por padrão), e os custos/latências de sessão ainda ficam espalhados por arquivos `session.jsonl` sem consolidação direta no `status` ou no SQLite.

---

## 5. Roadmap de Features Futuras (Sujeito a Revisão)

> Os itens estratégicos/exploratórios detalhados (extensão Chrome MV3 para substituir OAuth do Google Cloud, internacionalização e currículos bilíngues PT-BR/EN, manutenção modular de playbooks e eventual modelo de distribuição) estão documentados como rascunho em [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md).

### Curto Prazo (Alta prioridade / Alto impacto)

1. **Templates de onboarding + higiene de pacote:** criar `.env.example` e `data/perfil.example.json`, corrigir `[project.scripts]` e declarar `pillow` em [pyproject.toml](../pyproject.toml), além de avaliar comando para inspecionar/encerrar daemons `:8787/:8000/:3000`.
2. **Persistência de telemetria LLM e custo por vaga no `jobs.db`:** registrar `triage_cost_usd`, `build_cv_cost_usd`, `apply_cost_usd`, modelos usados e `session_id` diretamente no SQLite e exibir totais no `status` e no Dashboard Tauri.
3. **Detecção e playbooks modulares por provedor ATS:** adaptadores desacoplados por domínio (`*.inhire.app`, `smartapply.indeed.com`, `*.gupy.io`, `boards.greenhouse.io`, `jobs.lever.co`).
4. **Modo `re-fetch` / limpeza de JDs:** flag em CLI e ação na UI para re-extrair vagas `JD_FETCHED` ou `ERROR` sem SQL manual (`fetch-jd --retry-errors` ou `--refresh-platform`).

### Médio Prazo (Experiência, Qualidade e Bilíngue)

5. **Extensão Chrome MV3 local-first (`POST /api/ingest/urls`)** *(exploratório)*: extrair somente `href` de alertas no Gmail aberto e enviar para `127.0.0.1:8788`, tornando o setup OAuth2 do Google Cloud opcional.
6. **Internacionalização (i18n) e Currículos Bilíngues (`PT-BR` + `EN`)** *(exploratório)*: interface multi-idioma na UI desktop e seleção/roteamento automático entre currículo base em Português e currículo base em Inglês conforme idioma da vaga.
7. **Concorrência controlada em `build-cv`:** paralelizar upload/exportação no `ResumeMatcherBridge.run()` respeitando o throughput seguro do Resume-Matcher.
8. **CI automatizado (GitHub Actions) + `ruff` + `mypy` + Vitest/Cargo checks:** validar automaticamente backend offline, frontend React e shell Rust a cada PR.

### Longo Prazo (Evolução do Produto)

9. **Novas fontes de ingestão além do Gmail/Extensão:** conectores diretos, RSS/webhooks para Greenhouse, Lever, Gupy e feeds personalizados com a mesma deduplicação `sha256(canonical_url)`.
10. **Ciclo de feedback e empacotamento standalone:** rastrear taxas de resposta/entrevista por `prompt_id`/`match_score`/`ats_score` e avaliar empacotamento/auto-update do app Tauri caso haja adoção externa.
