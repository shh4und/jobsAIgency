# Checklist de Verificação, Dívidas Técnicas e Backlog — `job-agent`

> Lista prática para acompanhar o que já está validado na **`v0.3.0`**, o que falta testar ao vivo e quais ajustes técnicos preparar antes das próximas releases.
> Consulte a visão arquitetural completa em [ARCHITECTURE.md](ARCHITECTURE.md) e o rascunho de planos futuros em [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md).

---

## 1. Pré-voo do Ambiente (Antes de Rodar Ao Vivo)

- [ ] `.env` criado a partir de [`.env.example`](../.env.example) com `LLM_PROVIDER=openrouter` (+ `OPENROUTER_API_KEY`) **ou** `LLM_PROVIDER=agent` (Modo Coding Agent sem API key), `CHROMIUM_USER_DATA_DIR`, `PDF_ENGINE=auto` e modelos calibrados (`TRIAGE_MODEL=deepseek/deepseek-v4.1-flash-1214`, `TAILORING_MODEL=anthropic/claude-haiku-5.5`, `BROWSER_AGENT_MODEL=mistralai/mistral-5-flash`) — sem commitar.
- [ ] *(Opcional se usar apenas adição manual de vagas)* `credentials.json` válido (OAuth Desktop App da Gmail API) e `token.json` autenticado para `label:vagas`.
- [ ] Currículos Master (`PT-BR` e/ou `EN`) cadastrados e marcados como **Pronto** na página **Currículos Master** (`data/jobs.db` → `master_resumes`).
- [ ] `data/perfil.json` validado pelo `CandidateProfile` v2 (copiado de [`data/perfil.example.json`](../data/perfil.example.json) ou gerado via **Gerar Perfil com IA** na página **Perfil** com revisão confirmada).
- [ ] Chromium persistente (`CHROMIUM_USER_DATA_DIR`) aberto com porta CDP (`BROWSER_CDP_PORT=9222` ou via botão **Abrir Chromium** da UI) e autenticado no LinkedIn, Glassdoor, Indeed, Gupy, Sólides, Jobbol, InfoJobs e Ashby.
- [ ] Suíte Python verde (**400** testes em 46 arquivos): `.venv/bin/python -m unittest discover -s tests -v`.
- [ ] Suíte Desktop verde (**148** testes Vitest em 33 arquivos + **9** testes Rust):
  - `npm --prefix desktop run typecheck`
  - `npm --prefix desktop test`
  - `npm --prefix desktop run build`
  - `cargo test --offline --manifest-path desktop/src-tauri/Cargo.toml`

---

## 2. Entregas Já Consolidadas (`v0.2.0` – `v0.3.0`)

- [x] **Triagem calibrada (Fase 2):** prompt *evidence-first*, `temperature=0.0`, reasoning off (`effort_none`), filtros de localização/modalidade, diversidade/PcD (`DiversityInfo`), deduplicação exata/cross-city e `deepseek/deepseek-v4.1-flash-1214`.
- [x] **Motor Nativo de Currículos & PDF Instantâneo Typst Rust (`FUT-1` + `FUT-5.2`):** eliminação total da dependência externa do `Resume-Matcher` (`:8787/:8000/:3000`), pacote `src/resume/engine/` (conformidade Apache 2.0), persistência unificada em `data/jobs.db` (`master_resumes` + `tailored_resumes`), `typst 0.15.1` embutido em Rust (~10–50 ms) com worker `--serve`, fallback Playwright e exportação nativa em `~/Downloads`.
- [x] **2 Slots de Master CVs PT-BR/EN + Editor Visual (`FUT-2`):** página **Currículos Master** com upload (`.pdf`/`.docx`/`.txt`/`.md`), colagem, tradução cruzada, extração estruturada via LLM com anti-alucinação, drag-and-drop via Pointer Events, preset unificado `Padrão`, live preview PDF double-buffered e gate de revisão explícita.
- [x] **Onboarding IA de Perfil (`FUT-3`):** geração de rascunho de `perfil.json` a partir de 1 Master CV (ou CV avulso) + até 2 documentos complementares + texto livre de contexto, com checklist clicável obrigatório de campos essenciais e backup automático ao salvar.
- [x] **Cover Letter & Interview Prep Nativos (`FUT-5.1`):** geração anti-alucinação sobre `(tailored_resume, raw_jd)`, persistência em `tailored_resumes`, edição manual, exportação Markdown/PDF e painel integrado nas sub-abas da `JobsPage`.
- [x] **Modo Coding Agent (`LLM_PROVIDER=agent`):** 26 ferramentas determinísticas expostas em `job-agent-mcp` (MCP stdio) e `job-agent-tool` (CLI JSON), `AGENTS.md`, `.claude/skills/job-agent/SKILL.md`, alternador 1-clique em Configurações e `AgentPromptDialog` com prompts contextualizados em toda a UI.
- [x] **Produtividade, Higiene & Alertas (Ondas 1 e 2):** `ANONYMIZED_TELEMETRY=false` por padrão, templates `.env.example` e `data/perfil.example.json`, nomes humanizados de PDF + CLI `migrate-pdf-names`, selo de duplicata dispensável, plataformas dinâmicas em 3 camadas, adição manual de vaga, ordenação (`NULLS LAST`) e filtros avançados, ações em massa (`POST /api/jobs/bulk-status`) e Central de Notificações (`NotificationCenter` + `ToastStack` + preferências + eventos WS enriquecidos).
- [x] **Agente `apply` com visão & 14 Playbooks ATS:** catálogo modular `src/agent/ats_playbooks.py` (incluindo Ashby), proteção 1-click (InfoJobs/Catho), reuso CDP e preflight `Storage.getCookies`, suíte sintética S1–S13, priorização de respostas por empresa em `form_questions` e `mistralai/mistral-5-flash` + visão cirúrgica C1.
- [x] **Programa Completo de Evolução UX (`UX-1`–`UX-5` + Redesign HITL):** `Sidebar` em 3 grupos semânticos, padronização global de datas `BR`/`USA` (`dateFormat.ts`), guarda global de `unsaved changes`, redesign modular de `HitlReviewPage`, `JobsPage` (4 sub-abas), `ProfilePage` (6 sub-abas), `SettingsPage` (accordions pesquisáveis `.env`), `DashboardPage` (progressive disclosure + funil 2 camadas), **Relatórios de Sessão** persistidos (`report.json` + `SessionReportView` como aba prioritária em `SessionsPage`) e **Conversor USD → BRL com IOF configurável** (`fx_rates`, 1 req externa/dia) na `CostsPage`.

---

## 3. Testes Ao Vivo Pendentes (QA em Produção / App Desktop + Navegador Real)

- [ ] **App Desktop Tauri v2 + Typst Rust (`npm --prefix desktop run tauri dev`):**
  - Validar autostart/shutdown do sidecar `:8788`, renderização instantânea via `typst 0.15.1`, botão *Salvar em Downloads* (`save_pdf_to_downloads`), notificações nativas desktop (`tauri-plugin-notification`) e guarda global de alterações não salvas.
  - Validar alternância para **Modo Coding Agent** em **Configurações → Contas & Serviços**, abertura do `AgentPromptDialog` nas telas de IA e atualização automática da UI ao voltar o foco após execução de `job-agent-tool` / `job-agent-mcp`.
- [ ] **Relatórios de Sessão & Câmbio USD → BRL (`UX-4` / `UX-5`):**
  - Executar uma sequência multi-etapa pelo `DashboardPage`, conferir a geração de `report.json` na pasta da sessão, validar a exibição na aba prioritária `Relatório` da `SessionsPage` e conferir o cache diário `USD → BRL` + toggle de IOF na `CostsPage`.
- [ ] **Preflight CDP de Sessão ATS & Reuso de Navegador:**
  - Validar ao vivo a detecção automática via `BROWSER_CDP_PORT=9222` / `DevToolsActivePort` e os avisos de saúde de cookies (Gupy, Sólides, Jobbol, InfoJobs) no início de `uv run main.py apply`.
- [ ] **Fluxos ATS Específicos ao Vivo (InHire OOPIF, Glassdoor → SmartApply, Gupy, Ashby, Portais EN):**
  - Validar preenchimento em `iframe` cross-origin (`form-app.inhire.app`), troca de aba Glassdoor → `smartapply.indeed.com`, avanço de etapas com botão desabilitado na Gupy, playbook `ashby` e pipeline completo em vagas 100% em Inglês (Master Resume EN + confirmação bilíngue).
- [ ] **Superfícies Secundárias:**
  - Validar `uv run main.py apply --retry-errors`, `--dry-run`, `--log-format json`, `pipeline` integrado e conexão real do `./scripts/job-agent-mcp` em um cliente MCP `stdio`.

---

## 4. Dívidas Técnicas & Higiene

- [x] Criar `.env.example` (sem segredos) e `data/perfil.example.json` versionados para onboarding *(resolvido na v0.3.0)*.
- [x] Corrigir `[project.scripts]` em [pyproject.toml](../pyproject.toml) (`job-agent-tool` e `job-agent-mcp`) *(resolvido na v0.3.0)*.
- [x] Injetar `ANONYMIZED_TELEMETRY=false` por padrão antes de importar `browser_use` *(resolvido na v0.3.0)*.
- [ ] Declarar `pillow` explicitamente em `dependencies` no [pyproject.toml](../pyproject.toml).
- [ ] Remover resquícios legados do `Resume-Matcher` (`scripts/openrouter_nothink_proxy.py`, fallback legado em `src/resume/matcher_bridge.py` e variáveis `RESUMEMATCHER_*` / `OPENROUTER_PROXY_*` em `src/config.py`) após janela de transição.
- [ ] Configurar `ruff` (lint + formatação) e `mypy`/`pyright` no projeto e adicionar workflow de CI (GitHub Actions) rodando testes Python offline, Vitest, `tsc --noEmit`, `vite build` e `cargo test` a cada PR.
- [ ] Garantir antes de cada PR que `git status` não tenha arquivos temporários/sensíveis e que os **557** testes (`400` Python + `148` Frontend + `9` Rust) estejam 100% verdes.

---

## 5. Backlog de Features Futuras & Ideias Exploratórias (Não Definitivo)

### Próxima Entrega Estrutural (`FUT-4`)
- [ ] **Banco de Perguntas Compartilhável + Rascunho de Respostas via IA (`FUT-4`):**
  - Catálogo sanitizado (`data/question_bank_seed.json`, estritamente sem PII/empresas), `src/onboarding/question_bank.py`, geração de rascunhos em 1ª pessoa usando `perfil.json` + Master CV (`PT-BR`/`EN`) sem auto-aprovação e aba/modal **Banco de Perguntas** na `QuestionsPage`.

### Melhorias Técnicas do Pipeline
- [ ] **Concorrência controlada no `build-cv`:** adicionar `--concurrency` na geração/tailoring de CVs no `NativeResumeEngine`.
- [ ] **Reprocessamento em lote por filtro:** adicionar `fetch-jd --retry-errors` e `--refresh-platform` na CLI e na UI (complementando o `--job-id` unitário já existente).
- [ ] **Novas fontes de ingestão:** conectores além do Gmail/Manual (RSS, webhooks, APIs públicas de ATS).

### Evolução Exploratória (Extensão Chrome, i18n completo da UI e Produto)
> Detalhes em [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md) — itens em aberto sujeitos a revisão ou descarte.

- [ ] **Endpoint local de ingestão por URL (`POST /api/ingest/urls`):** receber lista de links em `127.0.0.1:8788` e encaminhar direto ao `LinkResolver` + deduplicação `sha256(canonical_url)`.
- [ ] **Extensão Chrome Manifest V3 gratuita (ingestão 1-clique sem OAuth):**
  - Capturar **apenas atributos `href`** em memória no `mail.google.com/*` sem ler/armazenar corpo ou remetente e enviando somente para `127.0.0.1`.
- [ ] **Internacionalização (i18n) completa do App Desktop:** traduzir interface React (`pt-BR` / `en`) com seletor de idioma *(o roteamento bilíngue de currículos base PT-BR/EN e os presets de data `BR`/`USA` em `dateFormat.ts` já estão implementados)*.
- [ ] **Empacotamento Tauri Zero-Setup & Distribuição (hipótese pós-tração):** avaliar runtime embarcado/instaladores com *auto-update* caso haja adoção externa.
