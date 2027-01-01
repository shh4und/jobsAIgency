# Arquitetura e Revisão Técnica — `job-agent`

> Documento de referência arquitetural, inventário de implementação e revisão técnica do projeto **`job-agent`** (versão atual **`0.3.0`**).
>
> Para guia rápido de instalação, execução e fluxo de contribuição, veja [README.md](../README.md). Para o roteiro prático de validações pendentes, dívidas técnicas e backlog, veja [CHECKLIST.md](CHECKLIST.md). Para planos futuros exploratórios (extensão Chrome, i18n completo da UI e distribuição), veja [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md).

---

## 1. Visão Geral e Princípios de Design

O `job-agent` é uma plataforma local-first em Python (`>= 3.12`) + **app desktop nativo Tauri v2 + React 19 + Typst Rust** que automatiza a descoberta (Gmail OAuth2 ou cadastro manual), extração de descrições, triagem em múltiplos estágios, **geração nativa de currículos bilíngues (PT-BR/EN) + Cover Letter + Interview Prep**, onboarding assistido por IA e preenchimento assistido de candidaturas a vagas de engenharia de software. Todo o estado operacional fica consolidado em um único banco **SQLite local (WAL + FTS5)** (`data/jobs.db`), sem depender de servidores externos de currículo.

### Princípios centrais

1. **Deduplicação canônica determinística + plataformas dinâmicas + controle de duplicatas:** toda vaga recebe `id = sha256(canonical_url)` com inserção `INSERT OR IGNORE` em `data/jobs.db`, classificação de plataforma em **3 camadas** (eliminando `'other'` genérico), deduplicação exata/cross-city na triagem e selo visual de possível duplicata (`company` + `title`) dispensável pelo usuário com regra de tamanho de grupo (`>= 2`).
2. **Arquitetura de funil com custo decrescente (System 0 → System 1 → System 2) calibrada por benchmarks:** regras determinísticas (allowlist/exclusão de títulos, anos, senioridade, modalidade/localização e diversidade) barram descartes óbvios a custo zero; o modelo rápido **TypeSafe Jev** (`~typesafe/jev-latest`, `/api/alpha/decisions`) atua como filtro preliminar e guardrail visual de página; modelos OpenRouter calibrados empiricamente (`deepseek/deepseek-v4.1-flash-1214` na triagem, `anthropic/claude-haiku-5.5` no tailoring e `mistralai/mistral-5-flash` com visão cirúrgica no `apply`) operam apenas nas vagas elegíveis.
3. **Motor nativo de currículos + PDF instantâneo em Rust (`Typst 0.15.1`):** a dependência externa do `Resume-Matcher` (3 processos auxiliares e banco separado) foi eliminada em favor do subpacote `src/resume/engine/` (conformidade Apache 2.0 em `THIRD_PARTY_NOTICES.md`), persistindo **2 slots de Currículos Master (`PT-BR` e `EN`)**, currículos adaptados, **Cover Letters** e **Interview Prep** em `data/jobs.db`. A renderização `swiss-single` roda localmente em ~10–50 ms via **Typst 0.15.1 em Rust** (`desktop/src-tauri/src/typst_pdf.rs` + worker `job-agent-typst-pdf --serve`) com fallback automático para Playwright.
4. **Modo Coding Agent por inversão de controle (`LLM_PROVIDER=agent`):** alternativa 100% compatível com os Termos de Uso de todos os provedores para operar o `job-agent` sem `OPENROUTER_API_KEY`. Em vez de encapsular assinaturas via proxy ou subprocessos CLI, o agente de código escolhido pelo usuário (Claude Code, Codex, Antigravity, Cursor) executa o raciocínio de IA seguindo [`AGENTS.md`](../AGENTS.md) e [`.claude/skills/job-agent/SKILL.md`](../.claude/skills/job-agent/SKILL.md), enquanto o `job-agent` expõe **26 ferramentas determinísticas** idênticas via **MCP Server stdio** (`job-agent-mcp`) e **CLI JSON** (`job-agent-tool`), integradas à UI via `AgentPromptDialog`.
5. **Human-in-the-Loop (HITL) obrigatório por segurança e veracidade:** `CandidateProfile` v2 valida estritamente (`extra="forbid"`) os dados reais do candidato (incluindo CPF/documento alfanumérico, pretensão CLT/PJ/BRL/USD/EUR, `diversity`, `familiar_concepts` e `strict_constraints`). Por padrão (`auto_submit=False`), o agente para antes do envio final, bloqueia cliques em portais 1-click (InfoJobs/Catho) e pausa ante qualquer bloqueio (CAPTCHA, login, teste técnico ou pergunta ausente no perfil), registrando perguntas novas em `form_questions` e priorizando respostas anteriores da mesma empresa.
6. **Resiliência anti-bot, privacidade e reuso CDP:** `ANONYMIZED_TELEMETRY=false` é aplicado por padrão antes de qualquer importação do `browser_use`; o Chromium roda visível (`HEADLESS=False`) com perfil persistente em `pt-BR`, delays configuráveis, reuso automático via `BROWSER_CDP_PORT` (`9222`) / `DevToolsActivePort`, preflight de cookies ATS via CDP `Storage.getCookies` e aborto seguro sem corromper status diante de authwall/CAPTCHA persistente.
7. **Observabilidade estruturada, relatórios de sessão e telemetria financeira USD → BRL:** cada execução grava `session.jsonl` (`DEBUG` sanitizado), artefatos em `pages/*.json` e um relatório estruturado persistido (`report.json`) exibido no Dashboard e como aba prioritária em `SessionsPage`. Custos USD e tokens são consolidados em `llm_usage_events`, acompanhados de serviço de câmbio **USD → BRL com IOF configurável** (`fx_rates` / `fx_fetch_attempts`) sob limite rígido de **1 requisição externa por dia civil**.
8. **App desktop nativo (`Tauri v2 + Starlette ASGI`) com Editorial UI v2:** o shell Rust gerencia o sidecar Python (`127.0.0.1:8788`), o motor PDF Typst e notificações nativas, enquanto a UI React (9 views em 3 grupos semânticos, 6 temas, 4 escalas `rem`, datas padronizadas `BR`/`USA`, central de alertas e guarda global de alterações não salvas) consome **56 endpoints REST + 1 WebSocket**.

---

## 2. Arquitetura de Alto Nível e Fluxo do Pipeline

```mermaid
flowchart LR
    subgraph Desktop["App Desktop Tauri v2 (desktop/ — Editorial UI v2)"]
        UI["React 19 + TS + Tailwind v4<br/>9 Views em 3 Grupos + NotificationCenter<br/>+ SessionReportView + AgentPromptDialog"]
        RUST["Shell Rust (src-tauri)<br/>SidecarState + Typst 0.15.1 PDF<br/>+ Notifications + Opener"]
    end

    subgraph CodingAgent["Modo Coding Agent (LLM_PROVIDER=agent)"]
        CA["Agente de Codigo do Usuario<br/>(Claude Code / Codex / Antigravity / Cursor)<br/>AGENTS.md + SKILL.md"]
        TOOLS["26 Tools Deterministicas<br/>job-agent-mcp (stdio) / job-agent-tool (CLI)"]
    end

    subgraph Server["API Local (src/server/, 127.0.0.1:8788)"]
        API["Starlette ASGI + Uvicorn<br/>56 rotas REST /api/* + WS /ws/events"]
        RUNNER["PipelineRunner<br/>(lock 1 tarefa ativa, sequencias, job_id,<br/>report.json + EventHub + FX 1 req/dia)"]
    end

    RUST -->|"autostart / healthcheck<br/>main.py serve"| API
    UI <-->|"HTTP + WebSocket<br/>logs, alertas, progresso, HITL"| API
    UI -.->|"IPC direto (~10-50ms)<br/>render PDF & Downloads"| RUST
    API --> RUNNER
    API -->|"POST /api/browser/launch"| CHROME["Chromium Persistente<br/>(CDP :9222, perfil pt-BR)"]

    G["Gmail API OAuth2<br/>ou Adicao Manual UI/API"] -->|"Fase 1: ingest / POST /api/jobs"| LR["LinkResolver<br/>Unwrap + Redirects + Descarte<br/>+ Plataformas Dinamicas (3 camadas)"]
    LR -->|"INSERT OR IGNORE<br/>sha256(canonical_url)"| DB[("SQLite WAL + FTS5<br/>data/jobs.db<br/>7 tabelas + form_questions_fts")]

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

    TIN -->|"Fase 2.3: build-cv"| ENGINE["Motor Nativo (src/resume/engine/)<br/>Master CV PT/EN (jobs.db)<br/>+ OpenRouter (claude-haiku-5.5)<br/>+ ATS + Anti-Alucinacao + Career Kit"]
    ENGINE -->|"PDF_ENGINE=auto"| TYPST["Typst 0.15.1 Rust (--serve)<br/>fallback Playwright swiss-single<br/>Nome humanizado (.pdf)"]
    TYPST -->|"PDF adaptado + ATS score"| CVR["CV_READY"]

    CVR -->|"Fase 3: apply"| CDP["CDP Preflight Health<br/>(Storage.getCookies)<br/>+ Guardrail Multimodal Jev"]
    CDP -->|"already_applied"| APP["APPLIED"]
    CDP -->|"expired"| EXP
    CDP -->|"captcha/login/final_review"| HITL["HITL_PENDING"]
    CDP -->|"job_open / form_in_progress"| BU["browser-use Agent<br/>(mistral-5-flash + vision,<br/>14 ATS Playbooks + Q&A DB)"]
    BU -->|"request_human_review<br/>(sem confirmacao na pagina)"| HITL
    BU -->|"auto_submit=True ou<br/>confirmacao detectada pos-HITL"| APP

    CA <-->|"MCP stdio ou CLI JSON"| TOOLS
    TOOLS <-->|"Validacao, ATS, DB e PDF"| DB
    TOOLS -->|"Render PDF"| ENGINE
    RUNNER -->|"orquestra etapas"| G
    RUNNER -->|"orquestra etapas"| JDE
    RUNNER -->|"orquestra etapas"| S0
    RUNNER -->|"orquestra etapas"| ENGINE
    RUNNER -->|"orquestra etapas"| CDP
    API <-->|"SQL + PDF + FX + Onboarding"| DB
```

### Máquina de Estados (`JobStatus` em `data/jobs.db`)

```mermaid
stateDiagram-v2
    [*] --> NEW: ingest ou cadastro manual por link
    [*] --> JD_FETCHED: cadastro manual (link + descricao)
    [*] --> TRIAGED_IN: cadastro manual aprovado direto

    NEW --> JD_FETCHED: fetch-jd OK
    NEW --> TRIAGED_OUT: fetch-jd titulo excluido
    NEW --> EXPIRED: fetch-jd vaga encerrada
    NEW --> ERROR: falha scraping / HTTP >= 400

    JD_FETCHED --> TRIAGED_IN: Stage 0 + Jev + Stage 2 APPROVE (>= 65) ou Coding Agent
    JD_FETCHED --> TRIAGED_OUT: Stage 0 / Jev / Stage 2 REJECT (< 65)
    JD_FETCHED --> HITL_PENDING: JD curta / salario outlier (revisao humana de triagem)
    JD_FETCHED --> ERROR: falha de classificacao apos retries

    TRIAGED_IN --> CV_READY: build-cv PDF (Typst/Playwright) + ats_score
    TRIAGED_IN --> EXPIRED: precheck expired antes do build-cv
    TRIAGED_IN --> ERROR: falha motor nativo / PDF

    CV_READY --> HITL_PENDING: request_human_review / auto_submit=False / 1-click guard
    CV_READY --> APPLIED: auto_submit=True / already_applied / confirmacao pos-HITL
    CV_READY --> EXPIRED: vaga encerrada no apply / guardrail
    CV_READY --> ERROR: falha no agente / timeout

    HITL_PENDING --> TRIAGED_IN: aprovacao de HITL de triagem (limpa hitl_reason/hitl_url)
    HITL_PENDING --> APPLIED: --retry-hitl / confirmacao detectada / UI HITL / MCP mark_job_status
    ERROR --> CV_READY: --retry-errors (somente se pdf_path existir em disco)
```

---

## 3. Inventário Técnico — Estado Atual (`v0.3.0`)

### 3.1. Núcleo, Configuração, Banco, Logging e CLI

| Módulo | Responsabilidades Principais | Detalhes-Chave |
| :--- | :--- | :--- |
| [main.py](../main.py) | CLI `argparse` unificada | **11 subcomandos:** `ingest`, `fetch-jd`, `triage`, `build-cv`, `pipeline`, `apply`, `mcp`, `tool`, `serve`, `status`, `migrate-pdf-names`. Suporte a `--job-id <id>` em todas as etapas por vaga (`fetch-jd`, `triage`, `build-cv`, `apply`). Flags globais `--log-level`, `--log-format` (`text`/`json`), `--no-session-log`. Códigos de saída `0` (`EXIT_OK`), `1` (`EXIT_PARTIAL`), `2` (`EXIT_CONFIG`), `130` (`Ctrl+C`). |
| [src/__init__.py](../src/__init__.py) | Inicialização de pacote e higiene | Aplica `os.environ.setdefault("ANONYMIZED_TELEMETRY", "false")` antes de qualquer importação de `browser_use` (respeitando override explícito). |
| [src/config.py](../src/config.py) | `Settings` (`pydantic-settings`), modelos de domínio e `CandidateProfile` v2 | Carrega `.env` em modo *lazy* (PEP 562). Inclui `LLM_PROVIDER` (`"openrouter"` \| `"agent"`, com fallback seguro para valores CLI legados), `TAILORING_MODEL` (`anthropic/claude-haiku-5.5`), `TAILORING_PROMPT_ID` (`nudge`), `TAILORING_REASONING_MODE` (`effort_none`), `PDF_ENGINE` (`auto` \| `typst` \| `playwright`), `TYPST_PDF_BIN`, `FX_IOF_PCT` (`3.5`), `USD_BRL_FALLBACK_RATE` (`5.5`), `EUR_BRL_FALLBACK_RATE` (`6.2`), `BUILD_CV_PRECHECK_EXPIRED=True`, parâmetros de triagem/Jev/Chromium/CDP e `JobPosting` (com `source_platform` dinâmico e `duplicate_dismissed`). `CandidateProfile` v2 (`extra="forbid"`) engloba `personal` (com suporte a CPF/ID alfanumérico de 11 chars), `links`, `tech_stack`, `experience`, `education`, `projects`, `languages`, `salary` (CLT/PJ + BRL/USD/EUR + `max_salary_multiplier_hitl`), `location`, `diversity` (`DiversityInfo`), `open_questions` e `strict_constraints`. |
| [src/db.py](../src/db.py) | Persistência SQLite (`data/jobs.db`) sem ORM | Modo `WAL`, `timeout=10s`, migração automática idempotente de schema/constraints e backfill de plataformas `'other'`. Mantém **7 tabelas + 1 tabela virtual FTS5**: (1) `jobs` (`posted_at`, `posted_at_source`, `expires_at`, `duplicate_dismissed`, limpeza automática de `hitl_reason`/`hitl_url` ao aprovar `TRIAGED_IN`); (2) `form_questions` + `form_questions_fts` (FTS5 `unicode61 remove_diacritics 2`, triggers `ai`/`ad`/`au` e busca com priorização por empresa); (3) `llm_usage_events` (telemetria USD/tokens com `source_key` idempotente e backfill); (4) `master_resumes` (slots `pt`/`en`, `is_reviewed`, `structured_json`, `template_settings`, `raw_text`, `content_hash`); (5) `tailored_resumes` (CV adaptado JSON, scores ATS/escrita, `cover_letter_text`, `interview_prep_json`); (6) `fx_rates` e (7) `fx_fetch_attempts` (cache diário USD-BRL e rate limit rígido de 1 tentativa externa por dia civil). |
| [src/logging_utils.py](../src/logging_utils.py) | Logging estruturado e rastreamento de sessão | Cria `data/logs/sessions/<ts>_<cmd>_<pid>/session.jsonl` (`DEBUG`) + pasta `pages/`. `sanitize_log_payload` mascara segredos/tokens preservando contadores de tokens, resume `data:image/...`, deduplica logs do `browser_use` e silencia ruído HTTP/CDP abaixo de `WARNING`. |
| [src/browser_cdp.py](../src/browser_cdp.py) | Reuso de Chromium via CDP e preflight de sessão ATS | Resolve instâncias ativas via `BROWSER_CDP_URL`, `BROWSER_CDP_PORT` (`9222`) ou `DevToolsActivePort`; respeita `SingletonLock`; abre abas via `/json/new`; diagnostica saúde de cookies de sessão via WebSocket CDP `Storage.getCookies` (`check_ats_session_health`) para **Gupy**, **Sólides** (margem de 10 min no JWT `exp`), **Jobbol** e **InfoJobs** sem registrar valores brutos. |
| [src/llm/transports/](../src/llm/transports/) | Camada limpa de transporte LLM | `base.py` (`LLMTransport`, `LLMUsage`, `LLMAgentModeError`), `openrouter.py` (`OpenRouterTransport` com reasoning control e tracking de uso) e `factory.py` (`is_agent_mode`, `create_llm_transport`, bloqueio limpo quando `LLM_PROVIDER=agent`). |

### 3.2. Fase 1 — Ingestão, Resolução de Links e Plataformas Dinâmicas

- **[src/ingestion/gmail_client.py](../src/ingestion/gmail_client.py):**
  - Autenticação OAuth2 (`gmail.modify`) via `credentials.json` + `token.json` com escrita atômica (`chmod 0600`) e refresh automático.
  - Busca mensagens por `GMAIL_QUERY`, percorre partes MIME (`text/html` preferencial, fallback `text/plain`) em thread separada via `asyncio.to_thread`, preserva `email_date` como fallback de `posted_at` e só marca como lido após persistência bem-sucedida (`--no-mark-read`).
- **[src/ingestion/link_resolver.py](../src/ingestion/link_resolver.py):**
  - Extrai links com BeautifulSoup (`lxml`), normaliza wrappers conhecidos (`linkedin.com/comm/...`, `l.facebook.com`, redirects do Indeed/Glassdoor/Click trackers) inclusive redirects relativos (`urljoin`), aplica descarte preventivo zero-HTTP (`should_discard_url`), resolve redirects assíncronos (`httpx` com `HTTP_MAX_CONCURRENCY=8`, retries e `HTTP_MAX_REDIRECTS=10`) e aplica `canonicalize_url`.
  - **Detecção dinâmica de plataformas em 3 camadas (`detect_platform`):** (1) plataformas core + `match_ats_family(url)` (mapeando `smartapply` → `indeed` e embeds `?gh_jid=` → `greenhouse`); (2) dicionário curado de job boards/ATSs (`catho`, `infojobs`, `geekhunter`, `inhire`, `jobbol`, `pandape`, `workatastartup`, `lever`, `workday`, `bamboohr`, `solides`, `ashby`, `vagas`, etc.); (3) extração automática do domínio registrável (suportando `.com.br`/`.co.uk`; fallback `"other"` apenas para IPs/`localhost`/URLs sem host válido).

### 3.3. Fase 2.1 — Extração de JDs, SDUI e Datas (`JDExtractor`)

- **[src/scraper/jd_extractor.py](../src/scraper/jd_extractor.py):**
  - Executa Playwright reutilizando Chromium ativo via CDP (`src/browser_cdp.py`) ou `launch_persistent_context`, `locale="pt-BR"`, `HEADLESS=False` por padrão e flags anti-detecção.
  - Expande `"Ver mais"` / `"Show more"`, sonda banners/login/CAPTCHA, suporta Gupy, JSON-LD `JobPosting`, **LinkedIn SDUI** com limpeza bilíngue EN/PT-BR (`clean_linkedin_jd_text`) e parser dedicado para **Glassdoor**.
  - **Extração de datas (`extract_job_dates_from_html`):** extrai `posted_at` (prioridade `json_ld > dom_exact > meta/api > dom > dom_relative > jd_text > email_date`) e `expires_at`.
  - **Cloudflare & Anti-bot (`detect_auth_block` / `is_hard_auth_redirect`):** espera ativa para desafios transitórios EN/PT-BR e aborto seguro (`AuthBlockError`) preservando `NEW` + snapshot em `pages/`.
  - **Descarte preventivo por título:** combina `TITLE_INCLUDE_PATTERNS` e `TITLE_EXCLUDE_PATTERNS` antes de gastar tokens de LLM.

### 3.4. Fase 2.2 — Triagem Inteligente em 3 Estágios + TypeSafe Jev

- **[src/llm/jev_client.py](../src/llm/jev_client.py):**
  - Cliente `httpx.AsyncClient` para a OpenRouter Decisions API (`~typesafe/jev-latest`), suportando `noul`, `choice` e `score`, normalização multimodal via Pillow, concorrência (`JEV_CONCURRENCY=8`), retries com backoff e gravação de custos em `llm_usage_events`.
- **[src/triage/classifier.py](../src/triage/classifier.py):**
  - **Estágio 0 (Determinístico endurecido):** filtra títulos (`TITLE_INCLUDE_PATTERNS`/`TITLE_EXCLUDE_PATTERNS`), suporte/helpdesk, `jovem aprendiz`, senioridade, anos máximos (`TRIAGE_MAX_REQUIRED_YEARS=4`), localização/modalidade (`work_models`, `hybrid_cities`, `onsite_cities`, `require_explicit_work_model_for_remote`), vagas afirmativas/PcD (`profile.diversity`), deduplicação exata/cross-city (`TRIAGE_CROSS_CITY_DEDUP_SIMILARITY=0.85`) e encaminhamento HITL para JDs curtas (`< TRIAGE_MIN_JD_CHARS_HITL`) ou salários outliers (`max_salary_multiplier_hitl`).
  - **Estágio 1 (TypeSafe Jev):** escala de 5 níveis (`0..4`) em modo `pre_filter` (`JEV_PREFILTER_MIN_SCORE=0.35`, fail-open) ou `only`.
  - **Estágio 2 (`TRIAGE_MODEL`, padrão `deepseek/deepseek-v4.1-flash-1214`):** prompt *evidence-first*, `temperature=0.0`, reasoning off (`effort_none`), `TRIAGE_MAX_TOKENS=1600`, concorrência (`TRIAGE_CONCURRENCY=4`), validação Pydantic estrita, travas pós-LLM (`TRIAGE_MIN_SCORE=65.0`) e registro em `llm_usage_events`.

### 3.5. Fase 2.3 — Motor Nativo de Currículos, Master CVs, Career Kit, Onboarding IA e Typst Rust PDF

Substituiu integralmente a dependência externa do `Resume-Matcher` (conformidade Apache 2.0 em [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md) e [`LICENSES/Apache-2.0-Resume-Matcher.txt`](../LICENSES/Apache-2.0-Resume-Matcher.txt)):

- **Pacote Nativo [`src/resume/engine/`](../src/resume/engine/):**
  - `schemas.py`: schemas Pydantic (`ResumeData`, `TemplateSettings`, `ATSScoreRecord`, `TailoringResult`, `CoverLetterResult`, `InterviewPrepData`), com preset unificado `default` (**`Padrão`**: cor `Neutro`, links `URL simples`, listas `Pílulas / Tags`, margens 10 mm) e presets `swiss_classic` / `modern_sans`.
  - `ingestion.py`, `extractor.py`, `translator.py`, `model_recommendations.py`: ingestão de `.pdf`/`.docx`/`.txt`/`.md` (máx. 5 MB), extração estruturada via LLM com guarda anti-alucinação (`verify_and_sanitize_extraction`, `ExtractionGroundingReport`), tradução cruzada `PT-BR ↔ EN` preservando fatos (`preserve_translated_facts`) e catálogo reutilizável de modelos recomendados (`resume_extraction`, `resume_translation`, `profile_extraction`, `question_drafting`).
  - `llm_client.py`, `prompts.py`, `tailor.py`, `ats.py`, `text_match.py`, `resume_preservation.py`, `safety_nets.py`, `writing_quality.py`, `keyword_forcing.py`: tailoring direto via OpenRouter (`TAILORING_MODEL=anthropic/claude-haiku-5.5`, `TAILORING_PROMPT_ID=nudge`, `TAILORING_REASONING_MODE=effort_none`), proteção estrita contra fabricação de skills/empresas/datas, pontuação ATS multidimensional (D5/D6) e auditoria de escrita.
  - `cover_letter.py` e `interview_prep.py`: geração nativa de **Cover Letter** (com edição manual, exportação Markdown e PDF) e **Interview Prep** (perguntas técnicas/comportamentais, lacunas, pontos fortes, perguntas ao entrevistador e plano de estudo) sobre `(tailored_resume, raw_jd)` com anti-alucinação e persistência em `tailored_resumes`.
  - `renderer.py` e `service.py` (`NativeResumeEngine`): pré-checagem opcional de vaga expirada (`BUILD_CV_PRECHECK_EXPIRED=True`), detecção automática de idioma (`language.py` → `pt`/`en`), seleção do Master CV revisado em `master_resumes`, nomes humanizados de PDF (`<Nome>_<Sobrenome>-<Titulo_Curto>-<hash8>.pdf` com cleanup de PDFs obsoletos), re-exportação rápida sem re-tailoring e renderização de PDF via **`PDF_ENGINE=auto|typst|playwright`** (priorizando o worker persistente `job-agent-typst-pdf --serve` em Rust com fallback automático para Playwright).
  - `migration.py` (+ [`scripts/migrate_resume_matcher_db.py`](../scripts/migrate_resume_matcher_db.py)): migração idempotente com `--dry-run` e backup de bancos legados `resume_matcher.db` para `data/jobs.db`.
- **Motor PDF Typst 0.15.1 em Rust ([`desktop/src-tauri/src/typst_pdf.rs`](../desktop/src-tauri/src/typst_pdf.rs) & [`desktop/src-tauri/src/bin/typst_pdf.rs`](../desktop/src-tauri/src/bin/typst_pdf.rs)):**
  - Compila currículos `swiss-single` e Cover Letters em PDF vetorial em **~10–50 ms** sem abrir navegador, usando `typst 0.15.1`, `typst-pdf` e `typst-kit` com fontes embutidas/do sistema, cabeçalho FULL CAPS centralizado, ícones SVG Lucide inline, links clicáveis (`mailto:`, `tel:` RFC 3966, `<a href>` com micro-ícone `↗`) e pílulas suíças unificadas.
  - Expõe 4 comandos IPC Tauri diretos (`typst_pdf_status`, `render_resume_pdf_typst`, `render_cover_letter_pdf_typst`, `save_pdf_to_downloads`) e modo servidor stdio `--serve` consumido pelo backend Python.
- **Onboarding IA de Perfil ([`src/onboarding/profile_extractor.py`](../src/onboarding/profile_extractor.py)):**
  - Consolida **1 Currículo Master** selecionado (ou 1 currículo avulso standalone) + **0 a 2 documentos complementares anexos** (`.pdf`/`.docx`/`.txt`/`.md`, máx. 5 MB cada) + **texto livre de contexto** (até 30.000 chars) em um rascunho validado de `CandidateProfile` v2 (com auto-reparo Pydantic, precedência de dados operacionais do contexto sobre inferências do CV e lista `missing_essential_fields` + `warnings`), sem gravar diretamente em `data/perfil.json`.

### 3.6. Fase 3 — Candidatura Autônoma (`browser-use`), 14 Playbooks ATS e Visão Cirúrgica

- **[src/agent/ats_playbooks.py](../src/agent/ats_playbooks.py):**
  - Arquitetura em 2 camadas amigável a *prefix-cache* com **14 famílias ATS**: `greenhouse`, `workable`, `linkedin`, `glassdoor`, `smartapply`, `inhire`, `gupy`, `solides`, `jobbol`, `geekhunter`, `infojobs`, `workatastartup`, `catho` e **`ashby`**.
  - Injeção zero-step para host inicial conhecido + `_ATSPlaybookGuard` append-only em redirects/OOPIFs + tool `get_ats_playbook(host)`, normalizadores de URL, marcadores dedicados e proteção contra **envio 1-click** (InfoJobs/Catho).
- **[src/agent/applicator.py](../src/agent/applicator.py):**
  - **Preflight CDP & Guardrail Multimodal Jev:** verifica cookies ATS via `check_ats_session_health` e executa sonda visual de 7 categorias antes de acionar o agente principal.
  - **Agente `browser-use` (`mode="ultrafast"`, `mistralai/mistral-5-flash`, `BROWSER_AGENT_USE_VISION=True`, `max_steps=50`):**
    - Prompt C1 de visão cirúrgica; tools no REPL (`request_human_review`, `mark_already_applied`, `mark_job_expired`, `get_ats_playbook`, `search_saved_answers` com priorização de respostas da mesma empresa e `record_open_question`).
    - Guardas determinísticas de envio final, personalização Gupy por vaga, tratamento de reCAPTCHA passivo/OOPIF, reconciliação pós-HITL (`detect_submission_confirmation`) e telemetria de custo em `llm_usage_events`.

### 3.7. Modo Coding Agent, MCP Server & CLI Determinístico (`26` Ferramentas)

- **[src/mcp_server.py](../src/mcp_server.py) & [src/tool_cli.py](../src/tool_cli.py):**
  - Servidor `MCPServer` (`mcp >= 2.3.0`) em transporte `stdio` (`./scripts/job-agent-mcp` / `uv run main.py mcp`) e cliente CLI determinístico in-memory (`./scripts/job-agent-tool` / `uv run main.py tool ...`) que emite JSON puro em `stdout` e aceita `@arquivo`, `-` (stdin), `chave=valor`, `chave=@arquivo`, `chave:=json`, `chave:=@arquivo` e `--help` com JSON Schema.
  - **26 ferramentas determinísticas** anotadas com `ToolAnnotations` (preservando retrocompatibilidade total com as 4 tools originais):
    - **Status & Pipeline (5):** `get_agent_status`, `get_pipeline_summary`, `list_hitl_jobs`, `trigger_pipeline_step` (`ingest`, `fetch-jd`, `triage`, `build-cv`), `add_job`.
    - **Vagas & Triagem (4):** `list_jobs`, `get_job`, `save_triage_result`, `mark_job_status` (com trava anti-promoção para `CV_READY` sem PDF em disco).
    - **Currículos Master (4):** `list_master_resumes`, `get_master_resume`, `extract_document_text`, `save_master_resume`.
    - **Perfil do Candidato (3):** `get_profile_schema`, `get_candidate_profile`, `save_candidate_profile` (validação estrita + backup automático).
    - **Tailoring, Validação, PDF & Career Kit (8):** `get_resume_schema`, `get_tailored_resume`, `validate_tailored_resume`, `verify_tailored_resume` (ATS + preservação anti-alucinação + auditoria de escrita), `save_tailored_resume`, `export_job_pdf`, `save_cover_letter`, `save_interview_prep`.
    - **Perguntas de Formulários / Q&A (2):** `list_form_questions`, `save_form_question_answer`.
- **Guias e Skills:** [`AGENTS.md`](../AGENTS.md) e [`.claude/skills/job-agent/SKILL.md`](../.claude/skills/job-agent/SKILL.md) (espelhada em `.agents/skills/job-agent/SKILL.md`), orientando o uso do diretório gitignored `data/.work/` para payloads JSON temporários.

### 3.8. API Local REST & WebSocket (`src/server/`)

Subida via `uv run main.py serve` (padrão `127.0.0.1:8788`), expõe **56 rotas REST + 1 canal WebSocket**:

- **[src/server/app.py](../src/server/app.py):**
  - `CORSMiddleware` restrita a `localhost`, `127.0.0.1`, `tauri://localhost` e `https://tauri.localhost`.
  - **Saúde, Resumo & Plataformas (3):** `GET /api/health`, `GET /api/summary`, `GET /api/platforms`.
  - **Vagas, Duplicatas, PDFs & Career Kit (14):** `GET`/`POST /api/jobs` (ordenação allowlisted `NULLS LAST`, `has_pdf`, `tag=possible_duplicate`, adição manual com `HTTP 409` em duplicata), `POST /api/jobs/bulk-status`, `GET`/`PATCH /api/jobs/{job_id}`, `POST /api/jobs/{job_id}/status`, `POST /api/jobs/{job_id}/dismiss-duplicate`, `GET /api/jobs/{job_id}/pdf`, `POST /api/jobs/{job_id}/pdf/reexport`, `GET /api/jobs/{job_id}/career-kit`, `POST /api/jobs/{job_id}/cover-letter/generate`, `PUT /api/jobs/{job_id}/cover-letter`, `POST /api/jobs/{job_id}/cover-letter/pdf`, `POST /api/jobs/{job_id}/interview-prep/generate`.
  - **Pipeline (3):** `GET /api/pipeline/status`, `POST /api/pipeline/run` (bloqueia etapas de IA com `HTTP 409` em `LLM_PROVIDER=agent` mantendo `ingest`/`fetch-jd` livres), `POST /api/pipeline/cancel`.
  - **Sessões, Relatórios & Logs (4):** `GET /api/sessions` (inclui `has_report`, `step`, `status`), `GET /api/sessions/{session_id}` (inclui `report.json`), `GET /api/sessions/{session_id}/logs` (filtros server-side `level`, `q`, `hide_transport_noise` e paginação), `GET /api/sessions/{session_id}/artifacts/{artifact_name}`.
  - **Currículos Master (11):** `GET /api/master-resumes`, `GET`/`PUT`/`DELETE /api/master-resumes/{slot}`, `POST /api/master-resumes/{slot}/{upload,paste,extract,translate,preview-html,preview-pdf}`, `GET /api/master-resumes/{slot}/pdf`.
  - **Perfil, Onboarding IA, Configurações, Contas & Serviços (10):** `GET`/`PUT /api/config/profile`, `GET /api/onboarding/recommended-models`, `POST /api/onboarding/extract-profile`, `GET`/`PATCH /api/config/settings` (inclui `agent_mode`), `GET /api/accounts/status`, `GET /api/services/status`, `POST /api/services/{start,stop,restart}`.
  - **Base de Perguntas (4):** `GET`/`POST /api/questions`, `PATCH`/`DELETE /api/questions/{question_id}`.
  - **Custos, Créditos & Câmbio FX (5):** `GET /api/costs/summary`, `GET /api/costs/events`, `POST /api/costs/backfill`, `GET /api/costs/openrouter-credits`, `GET /api/costs/fx-rate`.
  - **Navegador (1) + WebSocket (1):** `POST /api/browser/launch` e `WebSocket /ws/events` (eventos: `hello` com alertas de vagas expirando e `agent_mode`, `log`, `task_started`, `task_finished`, `task_failed`, `task_cancelled`, `db_updated`, `hitl_pending`, `question_pending`, `daily_limit_reached`, `expiring_jobs_alert`, `settings_updated`).
- **Módulos auxiliares do servidor:**
  - **[src/server/runner.py](../src/server/runner.py):** `PipelineRunner` com lock de concorrência (`HTTP 409`), sequências multi-etapa, guarda `LLM_PROVIDER=agent`, gravação atômica de `data/logs/sessions/<session_id>/report.json` em `finished`/`failed`/`cancelled` e emissão de eventos enriquecidos.
  - **[src/server/fx.py](../src/server/fx.py):** serviço `USD → BRL` com lock anti-corrida, cache SQLite (`fx_rates` + `fx_fetch_attempts`) garantindo **no máximo 1 requisição externa por dia civil**, fallback em cascata (AwesomeAPI → Frankfurter → última cotação salva marcada `stale: true`) e exposição de `FX_IOF_PCT`.
  - **[src/server/master_resumes.py](../src/server/master_resumes.py)**, **[src/server/career_kit.py](../src/server/career_kit.py)**, **[src/server/onboarding.py](../src/server/onboarding.py)**, **[src/server/services.py](../src/server/services.py)** e **[src/server/events.py](../src/server/events.py)**.

### 3.9. App Desktop Nativo (`desktop/` — Tauri v2 + Typst Rust + Editorial UI v2)

- **Shell Nativo Rust ([desktop/src-tauri/](../desktop/src-tauri)):**
  - [lib.rs](../desktop/src-tauri/src/lib.rs), [sidecar.rs](../desktop/src-tauri/src/sidecar.rs) (`SidecarState` gerenciando `main.py serve` em `:8788`), [typst_pdf.rs](../desktop/src-tauri/src/typst_pdf.rs) (renderização PDF instantânea + `save_pdf_to_downloads`) e [bin/typst_pdf.rs](../desktop/src-tauri/src/bin/typst_pdf.rs) (worker CLI/`--serve` para o backend Python).
  - Plugins nativos: `tauri-plugin-notification` e `tauri-plugin-opener`.
- **Editorial UI v2 ([desktop/src/](../desktop/src)):**
  - **Design System & Shell Global:** 6 temas (5 escuros + claro *Papel Jornal*), 4 escalas 100% em `rem` (invariante sem classes `text-[...px]` verificada em `appearance.test.ts`), fontes offline `@fontsource`, **`Sidebar`** recolhível (`Ctrl+B`) em **3 grupos semânticos** (*Operação*, *Candidato*, *Sistema*), **`TopBar`** limpa com pílula `Coding Agent` e **`NotificationCenter`** (histórico de 50 alertas), **`ToastStack`** (`top-4 right-4 z-40`), **`LiveLogDrawer`** (`Ctrl+\`` com pausa automática de scroll e filtro compartilhado [logFilters.ts](../desktop/src/lib/logFilters.ts)), padronização global de datas **`BR`/`USA`** ([dateFormat.ts](../desktop/src/lib/dateFormat.ts)), **`AgentPromptDialog`** ([agentPrompts.ts](../desktop/src/lib/agentPrompts.ts)) e **guarda global de `unsaved changes`** (`App.tsx` + `beforeunload`).
  - **9 Views Principais:**
    1. **[DashboardPage.tsx](../desktop/src/pages/DashboardPage.tsx):** funil em 2 camadas, segmented toggle *Pipeline Completo* vs *Etapas Personalizadas*, accordion `Parâmetros avançados` em português humano, combobox `job_id` com teclado e [SessionReportView.tsx](../desktop/src/components/SessionReportView.tsx) na *Última Execução*.
    2. **[JobsPage.tsx](../desktop/src/pages/JobsPage.tsx):** lista virtualizada recolhível (`[`), [AddJobModal.tsx](../desktop/src/components/AddJobModal.tsx), [DuplicateBadge.tsx](../desktop/src/components/DuplicateBadge.tsx), [JobsFiltersPopover.tsx](../desktop/src/components/jobs/JobsFiltersPopover.tsx), [JobsStatusPopover.tsx](../desktop/src/components/jobs/JobsStatusPopover.tsx), ações em massa (`Shift+Click` / `Esc`), inspector em 4 sub-abas (`Visão Geral & JD`, `Currículo PDF`, `Cover Letter`, `Interview Prep`) e [JobCareerKitPanel.tsx](../desktop/src/components/JobCareerKitPanel.tsx) lazy-loaded com guarda `isClDirty`.
    3. **[HitlReviewPage.tsx](../desktop/src/pages/HitlReviewPage.tsx):** arquitetura modular em [`desktop/src/components/hitl/`](../desktop/src/components/hitl/) (`HitlQueueSidebar`, `HitlQueueFiltersPopover`, `HitlWorkspaceHeader`, `HitlDecisionPopover`, `HitlBlockerBanner`, `HitlJdPane`, `HitlPdfPane`), distinção `apply` vs `triage` (`Aprovada`), toolbar unificada no `PdfViewer`, ocultação de PDF ausente e atalhos `[`, `j`/`k`, `1`/`2`/`3`, `o`.
    4. **[QuestionsPage.tsx](../desktop/src/pages/QuestionsPage.tsx):** busca FTS5, filtros categoria/idioma ([questionLabels.ts](../desktop/src/components/questions/questionLabels.ts)), `drafts` esparsos, `Ctrl+Enter`, confirmação de exclusão ([DeleteQuestionButton.tsx](../desktop/src/components/questions/DeleteQuestionButton.tsx)) e aviso de limite.
    5. **[MasterResumesPage.tsx](../desktop/src/pages/MasterResumesPage.tsx) + [MasterResumeEditor.tsx](../desktop/src/components/MasterResumeEditor.tsx):** 2 slots `PT-BR`/`EN`, upload/colagem/tradução, [ExtractionModelPicker.tsx](../desktop/src/components/ExtractionModelPicker.tsx), modais *Re-extrair*/*Limpar*, editor drag-and-drop via Pointer Events, presets `swiss-single` (`Padrão`, *Clássico Suíço*, *Moderno Sans*), live preview PDF double-buffered via Typst e proteção `isDirty`.
    6. **[ProfilePage.tsx](../desktop/src/pages/ProfilePage.tsx):** modularizado em [`desktop/src/components/profile/`](../desktop/src/components/profile/) (6 sub-abas), toggles condicionais PJ/USD/EUR, modal [ProfileAiGeneratorPanel.tsx](../desktop/src/components/ProfileAiGeneratorPanel.tsx) e checklist clicável [ProfileReviewChecklist.tsx](../desktop/src/components/ProfileReviewChecklist.tsx).
    7. **[CostsPage.tsx](../desktop/src/pages/CostsPage.tsx):** componentes em [`desktop/src/components/costs/`](../desktop/src/components/costs/) (`fxUtils.ts`, `BrlHint.tsx`, `CostsActionsMenu.tsx`), anotações `~ R$ ...` com IOF configurável em todos os KPIs/totais, rótulos `STAGE_META`, cross-filtering por `share%`, saldo OpenRouter e backfill.
    8. **[SessionsPage.tsx](../desktop/src/pages/SessionsPage.tsx):** lista recolhível (`[`), sub-abas ordenadas **`Relatório`** (prioritária via `SessionReportView`) → **`Logs`** (filtros server-side e paginação unificada) → **`Artefatos`** (`EditorialJsonView`).
    9. **[SettingsPage.tsx](../desktop/src/pages/SettingsPage.tsx):** 4 abas em [`desktop/src/components/settings/`](../desktop/src/components/settings/) — **Contas & Serviços** (`AccountsStatusTab` + `CodingAgentGuideCard` + CTAs diretos de diagnóstico), **Aparência** (`AppearanceSettingsTab`), **Notificações** (`NotificationsSettingsTab`) e **Variáveis `.env`** (`EnvSettingsTab` + `envSchema.ts` com accordions pesquisáveis e rótulos humanos).

### 3.10. Suíte de Benchmarks e Scripts Auxiliares (`scripts/`)

| Script | Propósito | Resultado / Uso Principal |
| :--- | :--- | :--- |
| [scripts/job-agent-tool](../scripts/job-agent-tool) & [scripts/job-agent-mcp](../scripts/job-agent-mcp) | Wrappers executáveis do Modo Coding Agent | Execução direta das 26 ferramentas determinísticas via CLI JSON ou servidor MCP stdio |
| [scripts/migrate_resume_matcher_db.py](../scripts/migrate_resume_matcher_db.py) | Migração única de bancos legados `resume_matcher.db` | Importa Master CVs e currículos adaptados para `data/jobs.db` com `--dry-run` e backup |
| [scripts/benchmark_triage_models.py](../scripts/benchmark_triage_models.py) | Benchmark controlado (30 vagas) de modelos na Triagem Stage 2 | Calibração de `TRIAGE_MODEL="deepseek/deepseek-v4.1-flash-1214"`, prompt *evidence-first*, `temperature=0.0` e `effort_none` |
| [scripts/benchmark_tailoring_models.py](../scripts/benchmark_tailoring_models.py) | Benchmark isolado de modelos e estratégias (`prompt_id`) de tailoring | Promoção de `TAILORING_MODEL="anthropic/claude-haiku-5.5"`, `TAILORING_PROMPT_ID="nudge"` e `effort_none` |
| [scripts/apply_ats_mock_server.py](../scripts/apply_ats_mock_server.py) | Servidor HTTP dual-port sintético (cenários **S1–S13**) | Ambiente determinístico reproduzível para testar o agente `apply` sem bater em portais reais |
| [scripts/discover_apply_vision_models.py](../scripts/discover_apply_vision_models.py) | Descoberta de VLMs no catálogo OpenRouter e sondas visuais (`tests/fixtures/apply_smoke/`) | Triagem rápida de modelos com visão compatíveis com `browser-use` |
| [scripts/benchmark_apply_models.py](../scripts/benchmark_apply_models.py) | Harness determinístico de benchmark da etapa `apply` com hard-gate grading e checkpoint/resume JSONL | Promoção de `BROWSER_AGENT_MODEL="mistralai/mistral-5-flash"` e do prompt de visão cirúrgica C1 |
| [scripts/openrouter_nothink_proxy.py](../scripts/openrouter_nothink_proxy.py) | Micro-proxy ASGI no-think *(legado)* | Mantido temporariamente apenas para compatibilidade retroativa com testes/benchmarks legados |

### 3.11. Cobertura de Testes Atual (`557` testes)

#### Backend, Motor Nativo, API e Pipeline Python (`400` testes em `46` arquivos)

| Arquivo de Teste | Foco | Quantidade |
| :--- | :--- | :---: |
| [tests/test_alert_events.py](../tests/test_alert_events.py) | Eventos WS enriquecidos (`question_pending`, `daily_limit_reached`, `expiring_jobs_alert`) | 3 |
| [tests/test_apply_guardrails_audit.py](../tests/test_apply_guardrails_audit.py) | Guardrails de envio, proteção 1-click, confirmação e regras pós-auditoria no `apply` | 14 |
| [tests/test_ats_playbooks.py](../tests/test_ats_playbooks.py) | Catálogo modular de 14 playbooks ATS (incl. Ashby), normalizadores de URL e injeção append-only | 10 |
| [tests/test_audit_fixes.py](../tests/test_audit_fixes.py) | Falsos negativos de confirmação, trava `CV_READY` sem PDF, cabeçalho LinkedIn e `max_steps` | 6 |
| [tests/test_benchmark_apply_models.py](../tests/test_benchmark_apply_models.py) | Harness determinístico, cenários S1–S13, hard-gate grading e checkpoint/resume | 17 |
| [tests/test_benchmark_tailoring_models.py](../tests/test_benchmark_tailoring_models.py) | Benchmark de tailoring e validação de configuração calibrada | 5 |
| [tests/test_benchmark_triage_models.py](../tests/test_benchmark_triage_models.py) | Benchmark de triagem Stage 2 e parser de métricas | 5 |
| [tests/test_browser_session_health.py](../tests/test_browser_session_health.py) | Reuso CDP, `DevToolsActivePort`, `SingletonLock` e preflight `Storage.getCookies` | 10 |
| [tests/test_bulk_job_status.py](../tests/test_bulk_job_status.py) | Atualização de status em massa (`POST /api/jobs/bulk-status`) e guardrails parciais | 3 |
| [tests/test_coding_agent_tools.py](../tests/test_coding_agent_tools.py) | 26 tools MCP/CLI (`job-agent-tool`), `LLM_PROVIDER=agent` e guarda HTTP 409 | 6 |
| [tests/test_core_costs_dates_schema.py](../tests/test_core_costs_dates_schema.py) | `CandidateProfile` v2 (CPF/PJ/EUR/Diversidade), datas, `llm_usage_events` e backfill | 13 |
| [tests/test_costs_api.py](../tests/test_costs_api.py) | Endpoints `/api/costs/*` e consulta de créditos OpenRouter | 5 |
| [tests/test_cover_letter_and_interview_prep.py](../tests/test_cover_letter_and_interview_prep.py) | Geração nativa, persistência, anti-alucinação e APIs de Cover Letter & Interview Prep | 4 |
| [tests/test_discover_apply_vision_models.py](../tests/test_discover_apply_vision_models.py) | Descoberta de VLMs OpenRouter e fixtures sintéticas de sondas visuais | 6 |
| [tests/test_duplicate_dismiss.py](../tests/test_duplicate_dismiss.py) | Dispensa de selo de possível duplicata e regra de grupo (`>= 2`) | 3 |
| [tests/test_dynamic_platforms.py](../tests/test_dynamic_platforms.py) | Detecção de plataformas em 3 camadas, backfill automático e `/api/platforms` | 6 |
| [tests/test_form_questions.py](../tests/test_form_questions.py) | Tabela `form_questions`, busca FTS5, priorização por empresa e CRUD `/api/questions` | 5 |
| [tests/test_fx_rates.py](../tests/test_fx_rates.py) | Serviço USD→BRL, cache SQLite, rate limit rígido 1 req/dia, fallback `stale` e `FX_IOF_PCT` | 7 |
| [tests/test_jd_extractor_audit.py](../tests/test_jd_extractor_audit.py) | Extração de JDs, Glassdoor, LinkedIn e detecção de expiração | 19 |
| [tests/test_jev.py](../tests/test_jev.py) | `JevClient` (`noul`, `choice`, `score`, multimodal, retries, concorrência) | 6 |
| [tests/test_jobs_sorting_and_filters.py](../tests/test_jobs_sorting_and_filters.py) | Ordenação allowlisted (`NULLS LAST`), `has_pdf` e `tag=possible_duplicate` | 2 |
| [tests/test_llm_transports.py](../tests/test_llm_transports.py) | `OpenRouterTransport`, fallback de valores CLI legados e `LLMAgentModeError` | 7 |
| [tests/test_manual_job_creation.py](../tests/test_manual_job_creation.py) | Cadastro manual (`POST /api/jobs`), conflito `409` e disparo automático opcional | 5 |
| [tests/test_master_resumes_extraction.py](../tests/test_master_resumes_extraction.py) | Extração estruturada LLM de Master CVs, anti-alucinação e `/api/onboarding/recommended-models` | 8 |
| [tests/test_master_resumes_ingestion.py](../tests/test_master_resumes_ingestion.py) | Upload `.pdf`/`.docx`/`.txt`/`.md`, colagem e tradução cruzada `PT ↔ EN` | 10 |
| [tests/test_master_resumes_persistence.py](../tests/test_master_resumes_persistence.py) | Persistência unificada em `master_resumes` e roteamento bilíngue no `build-cv` | 6 |
| [tests/test_master_resumes_review.py](../tests/test_master_resumes_review.py) | Gate de revisão (`needs_review` → `ready`), presets `swiss-single` e endpoints de preview | 6 |
| [tests/test_native_resume_engine.py](../tests/test_native_resume_engine.py) | Schemas, ATS D5/D6, preservação factual, tailoring OpenRouter e migração de banco | 7 |
| [tests/test_onboarding_profile_extraction.py](../tests/test_onboarding_profile_extraction.py) | Extração IA de `perfil.json` (1 Master CV + até 2 docs + texto livre) e backup ao salvar | 7 |
| [tests/test_openrouter_nothink_proxy.py](../tests/test_openrouter_nothink_proxy.py) | Proxy legado no-think (`enabled_false` / `effort_none`) e usage log | 4 |
| [tests/test_pdf_filenames.py](../tests/test_pdf_filenames.py) | Humanização de nomes PDF, cleanup de obsoletos e CLI `migrate-pdf-names` | 8 |
| [tests/test_phase1_deterministic.py](../tests/test_phase1_deterministic.py) | Travas determinísticas Fase 1, `TITLE_INCLUDE_PATTERNS` e descarte de URLs | 7 |
| [tests/test_phase2.py](../tests/test_phase2.py) | Config/regex, `LinkResolver`, `JDExtractor` (inclui 3 testes com Chromium real) e fluxo `build-cv` | 26 |
| [tests/test_phase2_triage_calibration.py](../tests/test_phase2_triage_calibration.py) | Prompt *evidence-first*, reasoning-off, bounds de verbosidade e calibração Stage 2 | 9 |
| [tests/test_phase3.py](../tests/test_phase3.py) | Migração SQLite, `JobApplicator`, guardrail Jev, locale `pt-BR`, HITL, MCPServer e CLI | 27 |
| [tests/test_phase4_openrouter_config.py](../tests/test_phase4_openrouter_config.py) | Configurações nativas OpenRouterModel, `use_vision`, telemetria enriquecida e defaults | 21 |
| [tests/test_scraper_dates_sdui.py](../tests/test_scraper_dates_sdui.py) | LinkedIn SDUI fallback e extração/prioridade de datas (`posted_at` / `expires_at`) | 10 |
| [tests/test_server.py](../tests/test_server.py) | CLI `serve`, REST `/api/*`, sequências multi-etapa, `job_id` por etapa, conflito `409` e WS | 8 |
| [tests/test_service_controls_and_pdf_reexport.py](../tests/test_service_controls_and_pdf_reexport.py) | Status de serviços nativos e re-exportação de PDF | 11 |
| [tests/test_session_logging.py](../tests/test_session_logging.py) | Sanitização, `session.jsonl`, supressão de ruído HTTP/CDP e dedup `browser_use` | 8 |
| [tests/test_session_reports.py](../tests/test_session_reports.py) | Persistência atômica de `report.json` e filtros server-side em `/api/sessions/{id}/logs` | 6 |
| [tests/test_triage_diversity_dedup.py](../tests/test_triage_diversity_dedup.py) | Filtros de diversidade/PcD e deduplicação de JD exata/cross-city | 12 |
| [tests/test_triage_jev.py](../tests/test_triage_jev.py) | Stage 0, funil Jev (`pre_filter`/`only`/fail-open), Stage 2 paralelo e thread-safety SQLite | 12 |
| [tests/test_triage_link_audit.py](../tests/test_triage_link_audit.py) | Filtro localização/modalidade e auditoria de descarte de URLs não-vaga | 12 |
| [tests/test_typst_pdf_renderer.py](../tests/test_typst_pdf_renderer.py) | Integração `NativePdfRenderer` com worker Typst Rust (`--serve`) e fallback Playwright | 3 |
| [tests/test_wave1_hygiene.py](../tests/test_wave1_hygiene.py) | `ANONYMIZED_TELEMETRY=false` default e anti-drift de `.env.example` / `perfil.example.json` | 5 |
| **Subtotal Python** | **3 testes de Chromium headless em `test_phase2.py` requerem ambiente fora de sandbox restrito** | **400** |

#### App Desktop Tauri (`157` testes: `148` Vitest em `33` arquivos + `9` Rust)

| Camada / Arquivo | Foco | Quantidade |
| :--- | :--- | :---: |
| [desktop/src/__tests__/api.test.ts](../desktop/src/__tests__/api.test.ts) | Cliente HTTP tipado (`src/lib/api.ts`), filtros, re-export e `ApiError` | 7 |
| [desktop/src/__tests__/appearance.test.ts](../desktop/src/__tests__/appearance.test.ts) | Store de aparência, temas, escalas `rem` e invariante sem `text-[...px]` | 7 |
| [desktop/src/__tests__/bulk_job_status.test.tsx](../desktop/src/__tests__/bulk_job_status.test.tsx) | Seleção múltipla, `Shift+Click` e troca de status em massa em `JobsPage` | 2 |
| [desktop/src/__tests__/coding_agent_mode.test.tsx](../desktop/src/__tests__/coding_agent_mode.test.tsx) | Alternador Coding Agent, `AgentPromptDialog`, `CodingAgentGuideCard` e prompts contextuais | 5 |
| [desktop/src/__tests__/costs_page.test.tsx](../desktop/src/__tests__/costs_page.test.tsx) | `CostsPage`: filtros, métricas, eventos, backfill e créditos OpenRouter | 7 |
| [desktop/src/__tests__/dashboard_profile_jobs.test.tsx](../desktop/src/__tests__/dashboard_profile_jobs.test.tsx) | Sequências multi-etapa + `job_id` no Dashboard, `ProfilePage` e `JobsPage` | 5 |
| [desktop/src/__tests__/date_format.test.ts](../desktop/src/__tests__/date_format.test.ts) | Módulo global `dateFormat.ts` (`BR` / `USA`, fuso local e datas somente-dia) | 7 |
| [desktop/src/__tests__/duplicate_dismiss.test.tsx](../desktop/src/__tests__/duplicate_dismiss.test.tsx) | `DuplicateBadge` dispensável e limpeza de grupo | 2 |
| [desktop/src/__tests__/dynamic_platforms.test.tsx](../desktop/src/__tests__/dynamic_platforms.test.tsx) | Labels e dropdown dinâmico de plataformas em `JobsPage` | 2 |
| [desktop/src/__tests__/error_parser.test.ts](../desktop/src/__tests__/error_parser.test.ts) | Parser editorial de erros (`src/lib/errorParser.ts`) | 4 |
| [desktop/src/__tests__/hitl_pdf.test.tsx](../desktop/src/__tests__/hitl_pdf.test.tsx) | Redesign HITL modular, `PdfViewer`, `hitlParser`, atalhos e adaptação HITL de triagem | 11 |
| [desktop/src/__tests__/job_career_kit.test.tsx](../desktop/src/__tests__/job_career_kit.test.tsx) | `JobCareerKitPanel` (Cover Letter, Interview Prep, guarda `isClDirty`, accordions) | 3 |
| [desktop/src/__tests__/jobs_list_virtualization.test.tsx](../desktop/src/__tests__/jobs_list_virtualization.test.tsx) | Estabilidade de cards virtualizados em atualizações da lista | 1 |
| [desktop/src/__tests__/jobs_sorting_filters.test.tsx](../desktop/src/__tests__/jobs_sorting_filters.test.tsx) | Ordenação e filtros de PDF/duplicatas em `JobsPage` e `HitlReviewPage` | 2 |
| [desktop/src/__tests__/manual_job_modal.test.tsx](../desktop/src/__tests__/manual_job_modal.test.tsx) | `AddJobModal` (Por Link, Link + Descrição e conflito `409`) | 3 |
| [desktop/src/__tests__/master_resumes_page.test.tsx](../desktop/src/__tests__/master_resumes_page.test.tsx) | `MasterResumesPage` (upload, colagem, tradução, extração, editor e live preview) | 6 |
| [desktop/src/__tests__/notifications.test.tsx](../desktop/src/__tests__/notifications.test.tsx) | `NotificationCenter`, `ToastStack` e `NotificationsSettingsTab` | 4 |
| [desktop/src/__tests__/pages.smoke.test.tsx](../desktop/src/__tests__/pages.smoke.test.tsx) | Smoke render das páginas principais e componentes base | 8 |
| [desktop/src/__tests__/profile_ai_onboarding.test.tsx](../desktop/src/__tests__/profile_ai_onboarding.test.tsx) | Fluxo FUT-3 (1 Master CV + até 2 docs + texto livre + checklist obrigatório) | 1 |
| [desktop/src/__tests__/questions_sessions.test.tsx](../desktop/src/__tests__/questions_sessions.test.tsx) | `QuestionsPage` CRUD e `SessionsPage` paginação/artefatos | 6 |
| [desktop/src/__tests__/sidebar_appearance.test.tsx](../desktop/src/__tests__/sidebar_appearance.test.tsx) | `Sidebar` recolhível (`Ctrl+B`), `BrandMark` e `AppearanceSettingsTab` | 4 |
| [desktop/src/__tests__/ux1_shell.test.tsx](../desktop/src/__tests__/ux1_shell.test.tsx) | Shell UX-1 (`Sidebar` agrupada, `ToastStack`, `TopBar`, `LiveLogDrawer`) | 3 |
| [desktop/src/__tests__/ux2_jobs_redesign.test.tsx](../desktop/src/__tests__/ux2_jobs_redesign.test.tsx) | Redesign UX-2 (`JobsPage` 4 sub-abas, popovers e lista recolhível) | 2 |
| [desktop/src/__tests__/ux3_navigation_guard.test.tsx](../desktop/src/__tests__/ux3_navigation_guard.test.tsx) | Guarda global de `unsaved changes` na navegação entre views | 2 |
| [desktop/src/__tests__/ux3_profile_redesign.test.tsx](../desktop/src/__tests__/ux3_profile_redesign.test.tsx) | Redesign UX-3A (`ProfilePage` 6 sub-abas, toggles PJ/USD/EUR, modal IA e checklist) | 6 |
| [desktop/src/__tests__/ux3_settings_redesign.test.tsx](../desktop/src/__tests__/ux3_settings_redesign.test.tsx) | Redesign UX-3B (`SettingsPage` accordions `.env`, busca, CTAs de diagnóstico e lazy-load) | 7 |
| [desktop/src/__tests__/ux4_dashboard.test.tsx](../desktop/src/__tests__/ux4_dashboard.test.tsx) | Redesign UX-4C (`DashboardPage` progressive disclosure, funil 2 camadas e `SessionReportView`) | 5 |
| [desktop/src/__tests__/ux4_master_resumes.test.tsx](../desktop/src/__tests__/ux4_master_resumes.test.tsx) | Polimento UX-4D (`MasterResumes` toolbars unificadas, `ExtractionModelPicker` e `isDirty`) | 4 |
| [desktop/src/__tests__/ux4_session_report_view.test.tsx](../desktop/src/__tests__/ux4_session_report_view.test.tsx) | Componente `SessionReportView` (métricas traduzidas, JSON bruto e sessões legadas) | 5 |
| [desktop/src/__tests__/ux4_sessions_report.test.tsx](../desktop/src/__tests__/ux4_sessions_report.test.tsx) | Redesign UX-4B (`SessionsPage` aba prioritária `Relatório` e filtros server-side) | 5 |
| [desktop/src/__tests__/ux5_costs_fx.test.tsx](../desktop/src/__tests__/ux5_costs_fx.test.tsx) | UX-5A/5B (`CostsPage` `BrlHint` + IOF, `STAGE_META`, cross-filtering e menu de ações) | 3 |
| [desktop/src/__tests__/ux5_questions.test.tsx](../desktop/src/__tests__/ux5_questions.test.tsx) | UX-5C (`QuestionsPage` confirmação de delete, `Ctrl+Enter`, `drafts` esparsos e filtros) | 7 |
| [desktop/src/__tests__/ws.test.ts](../desktop/src/__tests__/ws.test.ts) | `EventStreamClient`, estados de conexão, heartbeat e reconexão | 2 |
| [desktop/src-tauri/src/sidecar.rs](../desktop/src-tauri/src/sidecar.rs) | Testes Rust: resolução de raiz do projeto, `JOB_AGENT_ROOT` e parser `/api/health` | 4 |
| [desktop/src-tauri/src/typst_pdf.rs](../desktop/src-tauri/src/typst_pdf.rs) | Testes Rust: renderização Typst `swiss-single`, presets, Cover Letter, links e nomes seguros | 5 |
| **Subtotal Desktop** | **`npm --prefix desktop test` + `cargo test --offline`** | **157** |

---

## 4. Revisão Crítica — Gaps Arquiteturais e Dívidas Técnicas Remanescentes

A versão **`0.3.0`** encerrou as principais dívidas das versões anteriores: removeu a dependência externa do `Resume-Matcher` (3 processos auxiliares), adicionou o motor PDF instantâneo Typst Rust, criou `.env.example` e `data/perfil.example.json`, silenciou `ANONYMIZED_TELEMETRY=false` por padrão, corrigiu `[project.scripts]` (`job-agent-tool` e `job-agent-mcp`), introduziu o Modo Coding Agent com 26 ferramentas determinísticas e padronizou toda a UX do app desktop. Os pontos abaixo permanecem abertos:

1. **Dependência direta implícita (`pillow`) em [pyproject.toml](../pyproject.toml):**
   - `src/llm/jev_client.py` ainda depende de `PIL` (`Pillow`) apenas de forma transitiva via `uv.lock`; convém declará-la explicitamente em `dependencies`.
2. **Remoção final de código legado do `Resume-Matcher`:**
   - Embora `build-cv` e a UI já operem 100% sobre `src/resume/engine/` + `data/jobs.db`, ainda existem resquícios compatíveis em [src/resume/matcher_bridge.py](../src/resume/matcher_bridge.py), [scripts/openrouter_nothink_proxy.py](../scripts/openrouter_nothink_proxy.py) e campos `RESUMEMATCHER_*` / `OPENROUTER_PROXY_*` em [src/config.py](../src/config.py) para compatibilidade retroativa com `.env` antigo e testes legados. Podem ser removidos em uma limpeza futura (`v0.4.0`).
3. **Qualidade contínua e automação (CI/Lint/Types):**
   - Ainda não há workflow de CI (GitHub Actions) nem configuração padronizada de `ruff` e `mypy`/`pyright` no repositório.
4. **Empacotamento distribuível do app Tauri (`tauri build`):**
   - Hoje o `sidecar.rs` resolve o código-fonte do projeto Python no workspace (`main.py` + `.venv`/`uv`); distribuição standalone (`.AppImage`/`.deb`/`.msi`/`.dmg`) exigirá empacotar ou provisionar o runtime Python + Chromium de forma autônoma.
5. **Intervenção humana concorrente durante o `apply`:**
   - Embora `detect_submission_confirmation` reconcilie submissões concluídas ao final da execução, intervenções manuais *durante* passos intermediários do agente ainda dependem de pausa HITL ou cancelamento explícito.

---

## 5. Roadmap de Features Futuras (Sujeito a Revisão)

> Os itens exploratórios de evolução de produto (extensão Chrome MV3, i18n completo da interface e modelo de distribuição) permanecem documentados em [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md).

### Curto Prazo (Alta prioridade / Próxima entrega estrutural)

1. **Banco de Perguntas Compartilhável + Rascunho via IA (`FUT-4`):**
   - Catálogo sanitizado (`data/question_bank_seed.json`, estritamente livre de PII/empresas), camada `src/onboarding/question_bank.py`, rascunho de respostas em 1ª pessoa via LLM (ou Coding Agent) usando `perfil.json` + Master CV (`PT-BR`/`EN`) sem auto-aprovação e fluxo de revisão rápida na `QuestionsPage`.
2. **CI automatizado (GitHub Actions) + `ruff` + `mypy` + `pillow` explícito:** validar automaticamente testes Python offline, Vitest, `tsc --noEmit`, `vite build` e `cargo test` em cada PR.
3. **Limpeza de resquícios legados do `Resume-Matcher`:** aposentar `scripts/openrouter_nothink_proxy.py` e campos `RESUMEMATCHER_*` após janela de transição da `v0.3.0`.
4. **Modo `re-fetch` em lote por filtro:** adicionar `fetch-jd --retry-errors` / `--refresh-platform` em CLI e ação correspondente na UI.

### Médio Prazo (Experiência e Escalabilidade)

5. **Internacionalização (i18n) completa da interface Desktop (`PT-BR` / `EN`):** o roteamento bilíngue de currículos Master (`PT-BR`/`EN`) e a padronização global de datas com preset **`USA`** (`desktop/src/lib/dateFormat.ts`) já estão prontos; falta traduzir as strings da UI React com seletor de idioma.
6. **Extensão Chrome MV3 local-first (`POST /api/ingest/urls`)** *(exploratório)*: extrair somente `href` de alertas no Gmail aberto e enviar para `127.0.0.1:8788`, complementando o cadastro manual já disponível.
7. **Concorrência controlada em `build-cv`:** paralelizar geração/tailoring no `NativeResumeEngine` respeitando limites de rate-limit do provedor.

### Longo Prazo (Evolução do Produto)

8. **Novas fontes de ingestão além do Gmail/Manual:** conectores diretos, RSS/webhooks para Greenhouse, Lever, Ashby, Gupy e feeds personalizados com a mesma deduplicação `sha256(canonical_url)`.
9. **Ciclo de feedback e empacotamento standalone:** correlacionar taxas de entrevista por `prompt_id`/`match_score`/`ats_score` e avaliar empacotamento/auto-update do app Tauri caso haja adoção externa.
