# Checklist de Verificação, Dívidas Técnicas e Backlog — `job-agent`

> Lista prática para acompanhar o que já está validado, o que falta testar ao vivo e quais ajustes técnicos preparar antes de consolidar novas releases.
> Consulte a visão completa em [ARCHITECTURE.md](ARCHITECTURE.md).

---

## 1. Pré-voo do Ambiente (Antes de Rodar Ao Vivo)

- [ ] `.env` preenchido com `OPENROUTER_API_KEY`, `BROWSER_AGENT_MODEL` e `CHROMIUM_USER_DATA_DIR` (sem commitar).
- [ ] `credentials.json` válido (OAuth Desktop App da Gmail API) e `token.json` autenticado para `label:vagas`.
- [ ] `data/perfil.json` validado pelo `CandidateProfile` v2 (incluindo `personal.zip_code`, `personal.phone` em E.164 `+55...`, `target_seniority` e `strict_constraints`).
- [ ] Chromium persistente (`CHROMIUM_USER_DATA_DIR`) logado nas sessões do LinkedIn, Glassdoor, Indeed e Gupy.
- [ ] Repositório irmão `Resume-Matcher` presente em `../Resume-Matcher` (`apps/backend` + `apps/frontend`) e configurado com `api_base: "http://127.0.0.1:8787/api/v1"`.
- [ ] Suíte automatizada verde (`79` testes): `.venv/bin/python -m unittest discover -s tests -v`.

---

## 2. Testes Ao Vivo Pendentes (QA em Produção / Navegador Real)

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
- [ ] Declarar `starlette`, `uvicorn` e `pillow` explicitamente em `dependencies` no [pyproject.toml](../pyproject.toml).
- [ ] Revisar se `ANONYMIZED_TELEMETRY=false` deve ser injetado por padrão antes de importar `browser_use`.
- [ ] Configurar `ruff` (lint + formatação) e `mypy`/`pyright` no projeto e adicionar workflow de CI (GitHub Actions) rodando testes offline a cada PR.
- [ ] Avaliar adição de subcomando ou script para checar/parar processos em background (`:8787`, `:8000`, `:3000`).
- [ ] Garantir que `git status` não tenha arquivos temporários ou dados sensíveis e validar os `79/79` testes antes do Pull Request.

---

## 4. Backlog de Features Futuras

- [ ] **Telemetria consolidada no SQLite:** gravar custo USD, tokens e modelo por etapa (`triage`, `build-cv`, `apply`) e exibir resumo financeiro em `uv run main.py status`.
- [ ] **Concorrência controlada no `build-cv`:** adicionar `--concurrency` também na geração/exportação de CVs.
- [ ] **CLI para reprocessamento:** `fetch-jd --refresh-platform` / `--retry-errors` e comando para marcar/inspecionar `HITL_PENDING` direto no terminal.
- [ ] **Playbooks dedicados por ATS:** adaptadores leves para `*.inhire.app`, `smartapply.indeed.com`, `*.gupy.io`, Greenhouse e Lever.
- [ ] **Notificações de HITL:** alerta desktop/webhook quando uma candidatura pausar esperando revisão humana ou resolução de CAPTCHA.
- [ ] **Painel de Auditoria HITL (Web local ou MCP App):** visualização lado a lado da JD limpa, score ATS, PDF gerado e estado capturado da página.
- [ ] **Novas fontes de ingestão:** conectores além do Gmail (RSS, webhooks, APIs públicas de ATS).
