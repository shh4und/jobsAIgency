# Arquitetura e Revisão Técnica — `job-agent`

> Documento de referência arquitetural, inventário de implementação e revisão técnica do projeto **`job-agent`** (versão atual `0.1.0` na branch `feature/add-jev-browser-use-ultrafast`).
>
> Para guia rápido de instalação, execução e fluxo de contribuição, veja [README.md](../README.md). Para o roteiro prático de validações pendentes e pendências técnicas, veja [CHECKLIST.md](CHECKLIST.md).

---

## 1. Visão Geral e Princípios de Design

O `job-agent` é um pipeline assíncrono local em Python (`>= 3.12`) que automatiza a descoberta, extração, triagem, adaptação de currículo e preenchimento assistido de candidaturas a vagas de engenharia de software, operando sobre **SQLite local**, **Playwright / Chromium persistente**, **OpenRouter** (LLMs de raciocínio + modelo **System 1 TypeSafe Jev**), **Resume-Matcher** e **`browser-use` 1.x**.

### Princípios centrais

1. **Deduplicação canônica determinística:** toda vaga recebe `id = sha256(canonical_url)` com inserção `INSERT OR IGNORE` em `data/jobs.db`, eliminando duplicatas vindas de múltiplos e-mails/plataformas.
2. **Arquitetura de funil com custo decrescente (System 0 → System 1 → System 2):** regras determinísticas (regex de título, anos e senioridade) barram descartes óbvios a custo zero; o modelo rápido **TypeSafe Jev** (`~typesafe/jev-latest`, `/api/alpha/decisions`) atua como filtro preliminar e guardrail visual de página; LLMs mais caros (`meta-llama/llama-3.3-70b-instruct` e modelos multimodais de navegador) só atuam nas vagas que passam nos filtros anteriores.
3. **Human-in-the-Loop (HITL) obrigatório por segurança e veracidade:** `CandidateProfile` v2 valida estritamente (`extra="forbid"`) os dados reais do candidato e aplica `strict_constraints` (`never_claim_skills`, `forbidden_actions`, `fixed_answers`, `unknown_answer_policy`). Por padrão (`auto_submit=False`), o agente para antes do envio final e ante qualquer bloqueio (CAPTCHA, login, teste técnico ou pergunta eliminatória ausente no perfil), preservando as abas abertas para revisão humana.
4. **Resiliência a falhas transitórias e anti-bot:** `HEADLESS=False` por padrão com perfil persistente do Chromium em `pt-BR`, delays configuráveis (`SCRAPER_MIN_DELAY_SECONDS`–`SCRAPER_MAX_DELAY_SECONDS`), polling de desafios transitórios Cloudflare e aborto seguro sem corromper status quando há bloqueio persistente de sessão/authwall.
5. **Observabilidade estruturada por sessão CLI:** cada execução grava logs `DEBUG` em JSONL sanitizado (`data/logs/sessions/<session_id>/session.jsonl`) e artefatos estruturados de página e transcripts (`pages/*.json`), com redação automática de segredos e omissão de payloads binários/imagens.

---

## 2. Arquitetura de Alto Nível e Fluxo do Pipeline

```mermaid
flowchart LR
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

    HITL_PENDING --> APPLIED: --retry-hitl / confirmacao detectada / MCP mark_job_status
    ERROR --> CV_READY: --retry-errors (se possuir pdf_path)
```

---

## 3. Inventário Técnico — O Que Temos Até Agora

### 3.1. Núcleo, Configuração, Banco e CLI

| Módulo | Responsabilidades Principais | Detalhes-Chave |
| :--- | :--- | :--- |
| [main.py](../main.py) | CLI `argparse` unificada | 8 subcomandos: `ingest`, `fetch-jd`, `triage`, `build-cv`, `pipeline`, `apply`, `mcp`, `status`. Flags globais `--log-level`, `--log-format` (`text`/`json`), `--no-session-log`. Códigos de saída `0` (`EXIT_OK`), `1` (`EXIT_PARTIAL`), `2` (`EXIT_CONFIG`), `130` (`Ctrl+C`). |
| [src/config.py](../src/config.py) | `Settings` (`pydantic-settings`), modelos de domínio e `CandidateProfile` v2 | Carrega `.env` em modo *lazy* (PEP 562). `JobPosting` valida SHA-256 da URL. `CandidateProfile` usa `_StrictModel(extra="forbid")` com `personal` (inclui `zip_code`, `phone` E.164), `links`, `tech_stack`, `experience`, `education`, `projects`, `languages`, `salary`, `location`, `target_seniority` e `strict_constraints`. |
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
  - Executa Playwright com `launch_persistent_context`, `locale="pt-BR"`, `HEADLESS=False` por padrão, `viewport=1366x900` e flags de disfarce de automação (`--disable-blink-features=AutomationControlled`).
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
  - **Locale & Fingerprint PT-BR:** `_ensure_chromium_pt_br_preferences` grava `intl.accept_languages` e `selected_languages` (`"pt-BR,pt"`) no `Default/Preferences` do perfil persistente antes de iniciar o Chromium, combinado com override temporário de `LANGUAGE="pt_BR:pt"` durante `browser.start()` e comandos CDP `Emulation.setLocaleOverride` / `Emulation.setUserAgentOverride` (`acceptLanguage="pt-BR,pt;q=0.9"`).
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

### 3.7. Cobertura de Testes Atual (`79` testes)

| Arquivo de Teste | Foco | Quantidade |
| :--- | :--- | :---: |
| [tests/test_jev.py](../tests/test_jev.py) | `JevClient` (noul, choice, score, batch, normalização multimodal, retries, concorrência) e defaults | 6 |
| [tests/test_openrouter_nothink_proxy.py](../tests/test_openrouter_nothink_proxy.py) | Reescrita de payload (`enabled_false` / `effort_none`), normalização de path e forwarding | 4 |
| [tests/test_phase2.py](../tests/test_phase2.py) | Config/regex de títulos, `LinkResolver`, `JDExtractor` Chromium real, limpeza LinkedIn EN/PT-BR, Cloudflare bilíngue, `ResumeMatcherBridge` + autostart de proxy | 23 |
| [tests/test_phase3.py](../tests/test_phase3.py) | Migração SQLite, `JobApplicator`, guardrail Jev, locale `pt-BR`, HITL thread-safe, promoção pós-HITL, captura parcial no cancelamento, MCPServer e CLI | 27 |
| [tests/test_session_logging.py](../tests/test_session_logging.py) | Sanitização, `session.jsonl`, supressão de ruído HTTP/OpenAI/CDP, não-duplicação de `browser_use` | 7 |
| [tests/test_triage_jev.py](../tests/test_triage_jev.py) | Desqualificadores Stage 0, funil Jev (`pre_filter` / `only` / fail-open), Stage 2 paralelo e thread-safety SQLite | 12 |
| **Total** | **Suíte completa verificada (requer ambiente fora de sandbox restrito para os 3 testes que abrem Chromium)** | **79** |

---

## 4. Revisão Crítica — O Que Falta Averiguar, Testar e Corrigir

### 4.1. Testes Ao Vivo Ainda Pendentes (Após Correções Recentes)

Mesmo com **79/79** testes unitários passando (com mocks de OpenRouter/HTTP e servidor HTTP local no Playwright), os seguintes fluxos em sites reais ainda dependem de execução prática para confirmação fim a fim:

1. **InHire — Formulário longo com campos no meio (`Jump`, `f9e82b2edb04`):**
   - Validar em execução real (`--retry-hitl`) se o novo reforço de `bu.state(max=30000)` faz o Gemma 4 enxergar `Nome`, `E-mail`, `phoneCountry` (`+55`), `phone` e `linkedinUsername` que antes ficavam dentro do corte `... 17 lines cut here`, preenchendo tudo até habilitar o botão de envio ou reportando corretamente eventual trava de reCAPTCHA (`g-recaptcha-response`).
2. **InHire — Formulário final em `iframe` cross-origin (`form-app.inhire.app`):**
   - Na tentativa anterior com a *Grupo AG Capital*, o preenchimento das perguntas dentro do iframe foi concluído manualmente. Falta observar uma execução completa onde o agente use `iframe_target` + `js(..., target_id=tid)` + `click_at_xy(...)` autonomamente até a tela final.
3. **Indeed (`co.indeed.com`) com Cloudflare PT-BR (`ef0f04caebc3`):**
   - Vaga resetada para `NEW` no banco; falta rodar `fetch-jd` ao vivo para validar o polling/bloqueio com `"Verificação adicional necessária"` e observar o comportamento do `apply` na sequência.
4. **Glassdoor → `smartapply.indeed.com` em produção:**
   - Validar em uma vaga real do Glassdoor que redireciona para `smartapply.indeed.com` a troca automática de aba (`list_tabs()` + `switch_tab()`), detecção de `"Você se candidatou"` via `mark_already_applied`, e coleta do catálogo pós-página caso surjam etapas novas.
5. **Autostart completo do `build-cv` com proxy `openrouter_nothink_proxy.py` + `Resume-Matcher`:**
   - Garantir que, com proxy e backend desligados, `uv run main.py build-cv` sobe automaticamente o proxy `:8787`, o backend `:8000` e o frontend `:3000`, e checar `data/openrouter_proxy.log` confirmando `dropped_reasoning_effort=... status=200` com `deepseek/deepseek-v4.1-flash`.
6. **Páginas em Inglês (EN) de ponta a ponta:**
   - Testar ao vivo `fetch-jd` → `triage` → `build-cv` → `apply` em vagas 100% em inglês (ex.: TuxCare `16f16f61ed3f`, Sezzle `ec85b057962a`, Adobe `ef7fffa1ebf1`), confirmando `clean_linkedin_jd_text`, extração de requisitos e detecção bilíngue no `apply`.
7. **Flags e superfícies menos exercitadas ao vivo:**
   - `--retry-errors`, `--auto-submit` (em ambiente/vaga controlada), `--log-format json`, comando `pipeline` integrado e uso real do `uv run main.py mcp` conectado a um cliente MCP (ex.: Claude Desktop / IDE / Antigravity).

### 4.2. Gaps Arquiteturais e Dívidas Técnicas Identificadas

1. **Entrypoint `[project.scripts]` em [pyproject.toml](../pyproject.toml):**
   - `pyproject.toml` declara `job-agent = "job_agent:main"`, mas não há pacote `src/job_agent` nem `job_agent.py` (atualmente tudo roda via `uv run main.py`).
2. **Dependências diretas implícitas em [pyproject.toml](../pyproject.toml):**
   - `scripts/openrouter_nothink_proxy.py` importa `starlette` e `uvicorn`, e `src/llm/jev_client.py` importa `PIL` (`Pillow`). Hoje esses pacotes existem no `uv.lock` apenas como dependências transitivas de `mcp` e `browser-use`; convém declará-los diretamente no `pyproject.toml`.
3. **Falta de templates de onboarding versionados:**
   - `.env`, `data/perfil.json` e `credentials.json` são corretamente ignorados no `.gitignore`, mas ainda não existem `.env.example` nem `data/perfil.example.json` no repositório para novos ambientes/colaboradores.
4. **Ciclo de vida de processos auxiliares em background:**
   - O proxy `:8787`, o backend `:8000` e o frontend `:3000` são iniciados com `start_new_session=True` e permanecem ativos após o `build-cv` (bom para velocidade entre lotes, porém não há comando para inspecionar/encerrar esses daemons locais caso travem ou precisem recarregar configuração).
5. **Intervenção humana concorrente durante o `apply`:**
   - Embora `detect_submission_confirmation` já reconcilie submissões concluídas até o fim da execução, se o usuário mexer manualmente na aba *enquanto* o agente ainda está no meio de passos intermediários (como ocorreu na Dexian), o agente não sabe pausar ou ceder controle até ser interrompido ou chamar HITL.
6. **Qualidade contínua e automação:**
   - Não há workflow de CI (GitHub Actions), linter/formatter (`ruff`) ou type-checker (`mypy` / `pyright`) configurados no repositório.
7. **Telemetria de terceiros e métricas consolidadas:**
   - O `browser-use` emite log de telemetria anônima a cada execução (`ANONYMIZED_TELEMETRY=false` não está definido por padrão), e os custos/latências de sessão ainda ficam espalhados por arquivos `session.jsonl` sem consolidação direta no `status` ou no SQLite.

---

## 5. Roadmap de Features Futuras Sugeridas

### Curto Prazo (Alta prioridade / Alto impacto)

1. **Comando `services` (ou flags em CLI) + `.env.example` / `perfil.example.json`:** iniciar/parar/checar o proxy `:8787` e o Resume-Matcher `:8000/:3000`, corrigir `[project.scripts]` e disponibilizar templates de configuração.
2. **Persistência de telemetria LLM e custo por vaga no `jobs.db`:** registrar `triage_cost_usd`, `build_cv_cost_usd`, `apply_cost_usd`, modelos usados e `session_id` diretamente no SQLite e exibir totais em `uv run main.py status`.
3. **Detecção de sucesso/falha em provedores ATS específicos (Playbooks modulares):** suporte estruturado por domínio (`*.inhire.app`, `smartapply.indeed.com`, `*.gupy.io`, `boards.greenhouse.io`, `jobs.lever.co`) com adaptadores ou hints leves por ATS no `applicator.py`.
4. **Modo `re-fetch` / limpeza de JDs em CLI:** flag para re-extrair vagas `JD_FETCHED` ou `ERROR` sem SQL manual (`fetch-jd --retry-errors` ou `--refresh-platform linkedin`).

### Médio Prazo (Qualidade, Escala e Experiência de Uso)

5. **Concorrência controlada em `build-cv`:** hoje o loop de geração de CVs em `ResumeMatcherBridge.run()` é sequencial (~60–90s por vaga); paralelizar upload/exportação respeitando o throughput seguro do Resume-Matcher reduz bastante o tempo total de lotes grandes.
6. **Dashboard Web / TUI de Auditoria HITL:** pequena interface local (ou MCP App) para revisar lado a lado `raw_jd`, `match_score`, `ats_score`, PDF gerado, screenshots/controles de `pages/` e aprovar/marcar `APPLIED`/`TRIAGED_OUT` com um clique.
7. **Detecção de reCAPTCHA / Turnstile em formulários finais antes de desperdício de passos + notificação:** avisar por som/desktop notification/Telegram/Discord quando uma vaga entrar em `HITL_PENDING` aguardando apenas o clique final ou resolução de CAPTCHA.
8. **CI automatizado (GitHub Actions) + `ruff` + `mypy`:** rodar automaticamente os testes offline (excluindo ou marcando adequadamente os testes com Chromium em headless CI) a cada Pull Request.

### Longo Prazo (Evolução do Produto)

9. **Novas fontes de ingestão além do Gmail:** conectores diretos ou RSS/webhooks para Greenhouse, Lever, Gupy, Indeed RSS e feeds personalizados com a mesma deduplicação `sha256(canonical_url)`.
10. **Ciclo de feedback / aprendizado com resultados reais:** rastrear taxas de resposta/entrevista por `prompt_id` (`nudge` vs `keywords`), modelo de LLM e faixa de `match_score`/`ats_score` para calibrar limiares automaticamente.
