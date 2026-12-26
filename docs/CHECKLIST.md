# Checklist de Verificação, Dívidas Técnicas e Backlog — `job-agent`

> Lista prática para acompanhar o que já está validado na **`v0.2.5`**, o que falta testar ao vivo e quais ajustes técnicos preparar antes das próximas releases.
> Consulte a visão arquitetural completa em [ARCHITECTURE.md](ARCHITECTURE.md) e o rascunho de planos futuros em [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md).

---

## 1. Pré-voo do Ambiente (Antes de Rodar Ao Vivo)

- [ ] `.env` preenchido com `OPENROUTER_API_KEY`, `CHROMIUM_USER_DATA_DIR` e modelos calibrados (`TRIAGE_MODEL=deepseek/deepseek-v4.1-flash-1214`, `RESUMEMATCHER_MODEL=anthropic/claude-haiku-5.5`, `BROWSER_AGENT_MODEL=mistralai/mistral-5-flash`) — sem commitar.
- [ ] `credentials.json` válido (OAuth Desktop App da Gmail API) e `token.json` autenticado para `label:vagas`.
- [ ] `data/perfil.json` validado pelo `CandidateProfile` v2 (incluindo `personal.zip_code`, `personal.phone` em E.164 `+55...`, `diversity`, `familiar_concepts`, `target_seniority` e `strict_constraints`).
- [ ] Chromium persistente (`CHROMIUM_USER_DATA_DIR`) aberto com porta CDP (`BROWSER_CDP_PORT=9222` ou via botão **Abrir Chromium** da UI) e autenticado no LinkedIn, Glassdoor, Indeed, Gupy, Sólides, Jobbol e InfoJobs.
- [ ] Repositório irmão `Resume-Matcher` presente em `../Resume-Matcher` (`apps/backend` + `apps/frontend`), configurado com `api_base: "http://127.0.0.1:8787/api/v1"` e, opcionalmente, `RESUMEMATCHER_MASTER_RESUME_ID_PT` / `RESUMEMATCHER_MASTER_RESUME_ID_EN` definidos.
- [ ] Suíte Python verde (**285** testes em 26 arquivos): `.venv/bin/python -m unittest discover -s tests -v`.
- [ ] Suíte Desktop verde (**55** testes Vitest em 10 arquivos + **4** testes Rust):
  - `npm --prefix desktop run typecheck`
  - `npm --prefix desktop test`
  - `npm --prefix desktop run build`
  - `cargo test --offline --manifest-path desktop/src-tauri/Cargo.toml`

---

## 2. Entregas Já Consolidadas (v0.2.0 – v0.2.5)

- [x] **Triagem calibrada (Fase 2):** prompt *evidence-first*, `temperature=0.0`, reasoning off (`effort_none`), filtros de localização/modalidade, diversidade/PcD (`DiversityInfo`), deduplicação exata/cross-city e promoção de `deepseek/deepseek-v4.1-flash-1214`.
- [x] **Tailoring bilíngue & PDF (Fase 3):** detecção de idioma da vaga, roteamento PT-BR/EN de Master Resumes, `never_claim_skills`, parâmetros `swiss-single`, re-exportação rápida de PDF (`POST /api/jobs/{job_id}/pdf/reexport`) e promoção de `anthropic/claude-haiku-5.5` + `prompt_id=nudge`.
- [x] **Agente `apply` com visão & 13 Playbooks ATS (Fase 4):** catálogo modular `src/agent/ats_playbooks.py` (13 famílias), proteção 1-click (InfoJobs/Catho), reuso CDP e preflight de sessão `Storage.getCookies` (`src/browser_cdp.py`), suíte sintética S1–S13 e promoção de `mistralai/mistral-5-flash` + prompt cirúrgico C1 + `max_steps=50`.
- [x] **Telemetria de Custos & Base de Perguntas:** tabelas `llm_usage_events` e `form_questions` (+ FTS5) no SQLite, APIs `/api/costs/*` e `/api/questions/*`, páginas `CostsPage` e `QuestionsPage`.
- [x] **Controles de Serviços Locais:** endpoints `/api/services/{start,stop,restart}` e controles diretos em `SettingsPage` para proxy `:8787` e Resume-Matcher `:8000/:3000`.
- [x] **Editorial UI v2 + UX de Pipeline e Perfil:** 6 temas (incluindo claro *Papel Jornal*), 4 escalas `rem`, fontes offline `@fontsource`, sidebar recolhível (`Ctrl+B`), `JobsPage` virtualizado (`@tanstack/react-virtual`), `ProfilePage` na sidebar, sequências multi-etapa e seletor de `job_id` por etapa (UI + API + CLI).

---

## 3. Testes Ao Vivo Pendentes (QA em Produção / App Desktop + Navegador Real)

- [ ] **App Desktop Tauri — Editorial UI v2 (`npm --prefix desktop run tauri dev`):**
  - Validar autostart/shutdown do sidecar `:8788`, alternância dos 6 temas (inclusive *Papel Jornal*), escalas tipográficas, sidebar recolhível (`Ctrl+B`) e `LiveLogDrawer` (`Ctrl+\``).
  - Testar disparo de **sequência multi-etapa** (ex.: `fetch-jd → triage → build-cv`) e execução direcionada por `job_id` no `DashboardPage`.
  - Testar **Iniciar/Parar/Reiniciar** serviços locais (`:8787`, `:8000`, `:3000`) na aba **Contas & Serviços**, re-exportação de PDF via `PdfSplitButton` + `revealItemInDir` no gerenciador de arquivos e notificação nativa ao entrar vaga em `HITL_PENDING`.
- [ ] **Preflight CDP de Sessão ATS & Reuso de Navegador:**
  - Validar ao vivo a detecção automática via `BROWSER_CDP_PORT=9222` / `DevToolsActivePort` e os avisos de saúde de cookies (Gupy, Sólides, Jobbol, InfoJobs) no início de `uv run main.py apply`.
- [ ] **Base de Perguntas (`QuestionsPage` + `search_saved_answers` / `record_open_question`):**
  - Responder perguntas pendentes na `QuestionsPage` e confirmar em execução real do `apply` que o agente reaproveita as respostas gravadas e registra novas perguntas encontradas.
- [ ] **Custos (`CostsPage` + OpenRouter Credits + Backfill):**
  - Executar um ciclo `triage → build-cv → apply` e confirmar que os eventos aparecem em tempo real na `CostsPage`, junto ao saldo da OpenRouter e ao botão de backfill de sessões antigas.
- [ ] **Fluxos ATS Específicos ao Vivo (InHire OOPIF, Glassdoor → SmartApply, Gupy, Portais EN):**
  - Validar preenchimento em `iframe` cross-origin (`form-app.inhire.app`), troca de aba Glassdoor → `smartapply.indeed.com`, avanço de etapas com botão desabilitado na Gupy e pipeline completo em vagas 100% em Inglês (roteamento para Master Resume EN + confirmação bilíngue).
- [ ] **Superfícies Secundárias:**
  - Validar `uv run main.py apply --retry-errors`, `--dry-run`, `--log-format json`, `pipeline` integrado e uso real do `uv run main.py mcp` conectado a um cliente MCP `stdio`.

---

## 4. Dívidas Técnicas & Higiene

- [ ] Criar `.env.example` (sem segredos) e `data/perfil.example.json` versionados para onboarding.
- [ ] Corrigir `[project.scripts]` em [pyproject.toml](../pyproject.toml) (`job-agent = "main:main"` ou empacotar sob `src/job_agent`).
- [ ] Declarar `pillow` explicitamente em `dependencies` no [pyproject.toml](../pyproject.toml).
- [ ] Avaliar injetar `ANONYMIZED_TELEMETRY=false` por padrão antes de importar `browser_use`.
- [ ] Configurar `ruff` (lint + formatação) e `mypy`/`pyright` no projeto e adicionar workflow de CI (GitHub Actions) rodando testes Python offline, Vitest, `tsc --noEmit` e `cargo test` a cada PR.
- [ ] Garantir antes de cada PR que `git status` não tenha arquivos temporários/sensíveis e que os **344** testes (`285` Python + `55` Frontend + `4` Rust) estejam 100% verdes.

---

## 5. Backlog de Features Futuras & Ideias Exploratórias (Não Definitivo)

### Melhorias Técnicas do Pipeline
- [ ] **Concorrência controlada no `build-cv`:** adicionar `--concurrency` na geração/exportação de CVs respeitando o throughput seguro do Resume-Matcher.
- [ ] **Reprocessamento em lote por filtro:** adicionar `fetch-jd --retry-errors` e `--refresh-platform` na CLI e na UI (complementando o `--job-id` unitário já existente).
- [ ] **Novas fontes de ingestão:** conectores além do Gmail (RSS, webhooks, APIs públicas de ATS).

### Evolução Exploratória (Extensão Chrome, i18n completo da UI e Produto)
> Detalhes em [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md) — itens em aberto sujeitos a revisão ou descarte.

- [ ] **Endpoint local de ingestão por URL (`POST /api/ingest/urls`):** receber lista de links em `127.0.0.1:8788` e encaminhar direto ao `LinkResolver` + deduplicação `sha256(canonical_url)`.
- [ ] **Extensão Chrome Manifest V3 gratuita (ingestão 1-clique sem OAuth):**
  - Capturar **apenas atributos `href`** em memória no `mail.google.com/*` (restrito via `host_permissions` / `activeTab`) sem ler/armazenar corpo ou remetente e enviando somente para `127.0.0.1`.
  - Manter `gmail_client.py` para execução headless/avançada sem aba aberta.
- [ ] **Internacionalização (i18n) completa do App Desktop:** traduzir interface React (`pt-BR` / `en`) com seletor de idioma configurável *(o roteamento bilíngue de currículos base PT-BR/EN no `build-cv` já está implementado)*.
- [ ] **Posicionamento e Compliance:** manter comunicação e UX centradas em **assistente local HITL** (não disparo em massa autônomo) e BYOK (*Bring Your Own Key*).
- [ ] **Empacotamento Tauri Zero-Setup & Distribuição (hipótese pós-tração):** avaliar runtime embarcado/instaladores com *auto-update* e eventual modelo Open-Core / *Job Hunt Pass* via *Merchant of Record* apenas se houver validação orgânica recorrente.
