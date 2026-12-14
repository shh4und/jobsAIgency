# Checklist de Verificação, Dívidas Técnicas e Backlog — `job-agent`

> Lista prática para acompanhar o que já está validado, o que falta testar ao vivo e quais ajustes técnicos preparar antes de consolidar novas releases.
> Consulte a visão completa em [ARCHITECTURE.md](ARCHITECTURE.md) e o rascunho de planos futuros em [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md).

---

## 1. Pré-voo do Ambiente (Antes de Rodar Ao Vivo)

- [ ] `.env` preenchido com `OPENROUTER_API_KEY`, `BROWSER_AGENT_MODEL` e `CHROMIUM_USER_DATA_DIR` (sem commitar).
- [ ] `credentials.json` válido (OAuth Desktop App da Gmail API) e `token.json` autenticado para `label:vagas`.
- [ ] `data/perfil.json` validado pelo `CandidateProfile` v2 (incluindo `personal.zip_code`, `personal.phone` em E.164 `+55...`, `target_seniority` e `strict_constraints`).
- [ ] Chromium persistente (`CHROMIUM_USER_DATA_DIR`) logado nas sessões do LinkedIn, Glassdoor, Indeed e Gupy.
- [ ] Repositório irmão `Resume-Matcher` presente em `../Resume-Matcher` (`apps/backend` + `apps/frontend`) e configurado com `api_base: "http://127.0.0.1:8787/api/v1"`.
- [ ] Suíte Python verde (`84` testes em 7 arquivos): `.venv/bin/python -m unittest discover -s tests -v`.
- [ ] Suíte Desktop verde (`13` testes Vitest + `4` testes Rust): `npm --prefix desktop run typecheck`, `npm --prefix desktop test`, `npm --prefix desktop run build` e `cargo test --offline --manifest-path desktop/src-tauri/Cargo.toml`.

---

## 2. Testes Ao Vivo Pendentes (QA em Produção / App Desktop + Navegador Real)

- [ ] **App Desktop Tauri (`npm --prefix desktop run tauri dev`):**
  - Confirmar autostart do sidecar `main.py serve` em `127.0.0.1:8788`, status WebSocket conectado no `Sidebar`/`LiveLogDrawer` e desligamento limpo ao fechar a janela.
  - Disparar etapa pelo `DashboardPage`, validar logs ao vivo, abrir Chromium pelo `TopBar` / `JobsPage` em janela normal, testar preview inline via `PdfViewer` (`pdfjs-dist`), botão de revelar PDF no gerenciador de arquivos (`revealItemInDir`) e notificação desktop quando uma vaga entrar em `HITL_PENDING`.
- [ ] **InHire — Formulário completo após remoção do corte (`Jump`, `f9e82b2edb04`):**
  - Rodar `uv run main.py apply --retry-hitl --job-id f9e82b2edb04f634b654a6f086ec7ee8c854f1808c5fd2327c6b09b13b018514`.
  - Confirmar no transcript que o agente chamou `bu.state(max=30000)` / `js(...)` ao detectar `cut here`, preencheu `Nome`, `E-mail`, `Celular (+55)`, `LinkedIn`, `CEP`, `Currículo` e `Pretensão`, e verificou se o botão de envio deixou de estar `disabled` (ou reportou reCAPTCHA no HITL).
- [ ] **InHire — Iframe cross-origin (`form-app.inhire.app` / OOPIF):**
  - Testar uma nova vaga da InHire com perguntas finais em iframe cross-origin usando `iframe_target` + `js(..., target_id=tid)` + `click_at_xy`.
- [ ] **Indeed + Cloudflare em Português (`ef0f04caebc3`):**
  - Rodar `uv run main.py fetch-jd` na vaga resetada para `NEW` e validar o comportamento diante de `"Verificação adicional necessária"` (superação automática vs `AuthBlockError` mantendo status `NEW`).
- [ ] **Fluxo Glassdoor → `smartapply.indeed.com`:**
  - Testar uma vaga do Glassdoor que abre nova aba em `smartapply.indeed.com`: checar `list_tabs()`, `switch_tab()`, detecção de `"Você se candidatou"` (`mark_already_applied`) e captura de `pages/*_post_*.json`.
- [ ] **Autostart completo do Proxy OpenRouter No-Think + `build-cv`:**
  - Com proxy (`:8787`), backend (`:8000`) e frontend (`:3000`) parados, rodar `uv run main.py build-cv --max-jobs 1`.
  - Confirmar ordem `proxy -> backend -> frontend -> llm` em `session.jsonl` e verificar em `data/openrouter_proxy.log` que `deepseek/deepseek-v4.1-flash` recebeu `reasoning: {"enabled": false}` com `status=200`.
- [ ] **Pipeline completo em vagas em Inglês (EN):**
  - Validar `clean_linkedin_jd_text` (EN), `triage`, `build-cv` (ATS & `nudge`) e `apply` (confirmação `"Your application was sent"` / `"Application submitted"`) em vagas 100% em inglês (ex.: TuxCare, Sezzle ou Adobe).
- [ ] **Reconciliação automática `HITL_PENDING` → `APPLIED` ao vivo:**
  - Submeter manualmente uma candidatura aberta no passo final de revisão e confirmar que o snapshot pós-execução promove o registro para `APPLIED` no `data/jobs.db`.
- [ ] **Validação das superfícies secundárias:**
  - `--retry-errors`, `--dry-run`, `--log-format json`, `pipeline --max-emails 5 --max-jobs 5` e conexão real com `uv run main.py mcp` via cliente MCP stdio.

---

## 3. Dívidas Técnicas & Higiene antes do Merge na `main`

- [ ] Criar `.env.example` (sem segredos) e `data/perfil.example.json` versionados para onboarding.
- [ ] Corrigir `[project.scripts]` em [pyproject.toml](../pyproject.toml) (`job-agent = "main:main"` ou empacotar sob `src/job_agent`).
- [ ] Declarar `pillow` explicitamente em `dependencies` no [pyproject.toml](../pyproject.toml) (`starlette`, `uvicorn` e `websockets` já incluídos).
- [ ] Revisar se `ANONYMIZED_TELEMETRY=false` deve ser injetado por padrão antes de importar `browser_use`.
- [ ] Configurar `ruff` (lint + formatação) e `mypy`/`pyright` no projeto e adicionar workflow de CI (GitHub Actions) rodando testes Python offline, Vitest e `cargo test` a cada PR.
- [ ] Avaliar subcomando ou controle na UI para inspecionar/parar processos auxiliares em background (`:8787`, `:8000`, `:3000`).
- [ ] Garantir que `git status` não tenha arquivos temporários ou dados sensíveis e validar todos os testes (`84` Python + `13` Frontend + `4` Rust) antes do Pull Request.

---

## 4. Backlog de Features Futuras & Ideias Exploratórias (Não Definitivo)

### Melhorias Técnicas do Pipeline
- [ ] **Telemetria consolidada no SQLite:** gravar custo USD, tokens e modelo por etapa (`triage`, `build-cv`, `apply`) e exibir resumo financeiro em `status` e no Dashboard.
- [ ] **Concorrência controlada no `build-cv`:** adicionar `--concurrency` também na geração/exportação de CVs.
- [ ] **Reprocessamento seletivo:** `fetch-jd --refresh-platform` / `--retry-errors` em CLI e ação equivalente na UI.
- [ ] **Playbooks modulares por ATS:** adaptadores dedicados e testáveis para `*.inhire.app`, `smartapply.indeed.com`, `*.gupy.io`, `boards.greenhouse.io` e `jobs.lever.co`.
- [ ] **Novas fontes de ingestão:** conectores além do Gmail (RSS, webhooks, APIs públicas de ATS).

### Evolução Exploratória (Extensão Chrome, i18n PT-BR/EN e Produto)
> Detalhes em [docs/plans/2026-12-14-product-evolution-extension-and-i18n.md](plans/2026-12-14-product-evolution-extension-and-i18n.md) — itens em aberto sujeitos a revisão ou descarte.

- [ ] **Endpoint local de ingestão por URL (`POST /api/ingest/urls`):** receber lista de links em `127.0.0.1:8788` e encaminhar direto ao `LinkResolver` + deduplicação `sha256(canonical_url)`.
- [ ] **Extensão Chrome Manifest V3 gratuita (ingestão 1-clique sem OAuth):**
  - Capturar **apenas atributos `href`** em memória no `mail.google.com/*` (restrito via `host_permissions` / `activeTab`) sem ler/armazenar corpo ou remetente e enviando somente para `127.0.0.1`.
  - Manter `gmail_client.py` para execução headless/avançada sem aba aberta.
- [ ] **Internacionalização (i18n) do App Desktop:** traduzir interface React (`pt-BR` / `en`) com troca de idioma configurável.
- [ ] **Perfis e Currículos Base Bilíngues (`PT-BR` + `EN`):** suportar dois currículos base (português e inglês), detecção/override do idioma da vaga e roteamento automático no `build-cv` e `apply`.
- [ ] **Posicionamento e Compliance:** manter comunicação e UX centradas em **assistente local HITL** (não disparo em massa autônomo) e BYOK (*Bring Your Own Key*).
- [ ] **Empacotamento Tauri Zero-Setup & Distribuição (hipótese pós-tração):** avaliar runtime embarcado/instaladores com *auto-update* e eventual modelo Open-Core / *Job Hunt Pass* via *Merchant of Record* (Polar.sh / LemonSqueezy / Stripe) apenas se houver validação orgânica recorrente.
