# Plano de Implementação: `browser-use` (`mode="ultrafast"`) + TypeSafe Jev (System 1)

> **Status:** Concluído e integrado na `main` (referência histórica de design; para o estado atual em `v0.2.5`, consulte [ARCHITECTURE.md](../ARCHITECTURE.md)).

- **Data:** 2026-12-08
- **Branch alvo:** `feature/add-jev-browser-use-ultrafast`
- **Escopo:** Melhoria de confiabilidade/custo na fase `apply` (Gemma 4 e demais VLMs/LLMs) via `browser-use 1.0.9` `mode="ultrafast"` + integração do modelo System 1 **TypeSafe Jev** (`~typesafe/jev-latest` via OpenRouter Decisions API) para triagem em 2 estágios (backlog de ~197 e-mails / ~600–800+ vagas) e guardrail multimodal pré-ação no navegador.

---

## 1. Decisões Fechadas & Regras Invioláveis

1. **Modo da triagem (Frente C.1):** `JEV_TRIAGE_MODE = "pre_filter"`.
   - Estágio 0 determinístico (`check_hard_disqualifiers`) sem custo.
   - Estágio 1 (Jev System 1 em paralelo) descarta incompatíveis óbvias como `TRIAGED_OUT`.
   - Estágio 2 (`TRIAGE_MODEL` em concorrência controlada via `--concurrency` / `TRIAGE_CONCURRENCY`) avalia somente as pré-aprovadas para preencher `title`, `company`, `missing_requirements` e `triage_reasoning`.
2. **Quando filtrar as vagas dos e-mails:** **apenas após `fetch-jd`** (na fase `triage`, além do descarte preventivo por título já existente em `src/scraper/jd_extractor.py`), para não descartar vagas cujos cards no e-mail não exibem stack nem senioridade. `src/ingestion/link_resolver.py` e `src/ingestion/gmail_client.py` ficam fora deste escopo.
3. **Guardrail multimodal no `apply` (Frente C.2):** **incluído**. Classificar o estado da página (screenshot + estado visível) antes de o agente principal (`Gemma 4` / outro LLM) executar ações para interceptar `expired`, `already_applied`, `captcha_cloudflare` e `login_required`.
4. **Política anti-bot / CAPTCHA:** **nunca** automatizar resolução ou bypass de CAPTCHA/Cloudflare/Turnstile. Quando detectado `captcha_cloudflare` ou `login_required`, acionar a pausa interativa humana (`--interactive`) ou encerrar em `HITL_PENDING`.
5. **SQLite thread-safety:** `src/db.py` usa `sqlite3.Connection` padrão na thread principal. Toda escrita em `JobRepository` deve ocorrer exclusivamente na thread principal do event loop (em corrotinas assíncronas) ou via `main_loop.call_soon_threadsafe(...)` quando disparada por worker threads do `browser-use`.
6. **Regra obrigatória de testes locais (`.venv`):**
   - Sempre validar toda a suíte ao final com `.venv/bin/python -m unittest discover -s tests -v`.
   - Testes unitários sem navegador real (`test_jev.py`, `test_phase3.py`, testes de triagem) rodam na sandbox padrão.
   - Testes que abrem Chromium real (`tests/test_phase2.py`, ex.: `TestJDExtractorBrowser`) sofrem `SIGTRAP` no `chrome_crashpad_handler` em sandbox restrita e exigem execução fora da sandbox restrita (`BypassSandbox: true` / ambiente local sem bloqueio de sandbox).

---

## 2. Topologia Sugerida para `/swarm` e Propriedade de Arquivos

> O **Passo 0** é pré-requisito bloqueante para finalizar parsers e mocks das Frentes B e C. As Frentes **A**, **B** e **C.1** possuem fronteiras limpas entre módulos e podem ser executadas em paralelo após o Passo 0 (com integração final da Frente C.2 no `applicator.py` assim que `JevClient` estiver pronto).

| Etapa / Worker | Dono / Escopo | Arquivos Alvo |
| :--- | :--- | :--- |
| **Passo 0** (Spike de contrato) | Coordenador | Chamada live isolada (sem alterar código do repo) |
| **Frente B** (`JevClient` + Config) | Worker `jev-client` | `src/config.py`, `src/llm/__init__.py` (novo), `src/llm/jev_client.py` (novo), `tests/test_jev.py` (novo) |
| **Frente A + C.2** (`apply` ultrafast + guardrail) | Worker `apply-ultrafast` | `src/agent/applicator.py`, `src/db.py` (se ajuste em `already_applied`), `tests/test_phase3.py` |
| **Frente C.1** (Triagem 2 estágios + `--concurrency`) | Worker `triage-jev` | `src/triage/classifier.py`, `main.py`, `tests/test_triage_jev.py` (novo) |
| **Integração & QA** | Coordenador / Revisor | Revisão cruzada de `src/config.py`, integração Jev↔`applicator`/`classifier`, suíte completa |

---

## 3. Passo 0 — Smoke Test do Contrato Real do TypeSafe Jev (Bloqueante)

Antes de implementar `JevClient` ou `httpx.MockTransport`:

1. Executar um script pontual fora da sandbox (`BypassSandbox: true`) lendo `OPENROUTER_API_KEY` do `.env` (sem gravar ou imprimir a chave) contra `https://openrouter.ai/api/alpha/decisions` usando o modelo `~typesafe/jev-latest`.
2. Validar empiricamente os formatos reais de **request** e **response** para:
   - `noul` (classificação binária / booleana),
   - `choice` (seleção entre rótulos fixos, ex.: estados de página no `apply`),
   - `score` (aderência contínua ou confiança),
   - Entrada multimodal (`image_url` base64 / data URI + texto na `state`/contexto).
3. Registrar o schema exato observado (campos, headers, estrutura de probabilidades/decisão e códigos de erro) para guiar os parsers de `src/llm/jev_client.py` e os mocks fiéis em `tests/test_jev.py`.

---

## 4. Frente B — `Settings` e `JevClient` (`src/config.py`, `src/llm/jev_client.py`)

### 4.1. Novas configurações em `src/config.py` (`Settings`)

Adicionar campos configuráveis via `.env` com defaults seguros:
- `BROWSER_AGENT_MODE: str = "ultrafast"`
- `TRIAGE_CONCURRENCY: int = Field(default=4, ge=1, le=32)`
- `JEV_ENABLED: bool = True`
- `JEV_MODEL: str = "~typesafe/jev-latest"`
- `JEV_DECISIONS_URL: str = "https://openrouter.ai/api/alpha/decisions"`
- `JEV_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0)`
- `JEV_CONCURRENCY: int = Field(default=8, ge=1, le=64)`
- `JEV_TRIAGE_MODE: Literal["pre_filter", "only"] = "pre_filter"`
- `JEV_PREFILTER_MIN_SCORE: float = Field(default=0.35, ge=0.0, le=1.0)` *(limiar conservador de aprovação no Estágio 1 para evitar falsos negativos — calibrar após o Passo 0)*
- `JEV_BROWSER_GUARD_ENABLED: bool = True`

### 4.2. Implementação de `src/llm/jev_client.py`

- Usar `httpx.AsyncClient` (já presente em `pyproject.toml`) — sem adicionar nova dependência externa.
- Autenticação via `settings.OPENROUTER_API_KEY.get_secret_value()`.
- Controle de concorrência interno com `asyncio.Semaphore(settings.JEV_CONCURRENCY)`.
- Retries curtos com backoff apenas para falhas transitórias (`TimeoutException`, `TransportError`, HTTP `429`/`5xx`).
- Métodos principais tipados (Pydantic/dataclasses):
  - `noul(state: ..., query: str, image_b64: str | None = None) -> JevBinaryResult`
  - `choice(state: ..., options: Sequence[str], query: str, image_b64: str | None = None) -> JevChoiceResult`
  - `score(state: ..., query: str, image_b64: str | None = None) -> JevScoreResult`
  - `aclose() -> None` + suporte a async context manager (`__aenter__` / `__aexit__`).
- Testes em `tests/test_jev.py` usando `httpx.MockTransport` espelhando exatamente o payload/response verificado no Passo 0 (sucesso em `noul`/`choice`/`score`, envio multimodal `image_url`, semáforo de concorrência, retry em 429 e tratamento de erro/timeout).

---

## 5. Frente A + C.2 — `apply` em `mode="ultrafast"` + Guardrail Multimodal (`src/agent/applicator.py`)

### 5.1. Migração para `browser-use 1.0.9` `mode="ultrafast"`

Por que falhava no `logsllm.md`:
- O modo REPL padrão exige que o LLM escreva código Python/CDP arbitrário, levando a erros de sintaxe/tipagem (`slice`, `dict.lower()`, seletores CSS inválidos) e timeouts em `Page.captureScreenshot`.
- `mode="ultrafast"` injeta automaticamente `AX_PROMPT` e o objeto `bu` no REPL (`bu.state(max=3000)`, `bu.click(id)`, `bu.type(id, text, enter=...)`), reduzindo drasticamente chamadas de screenshot e alucinação de seletores.

Alterações previstas em `src/agent/applicator.py`:
1. Passar `mode=settings.BROWSER_AGENT_MODE` (default `"ultrafast"`) e, se necessário, `extend_system_message=...` ao instanciar `Agent(...)`.
2. **Retrocompatibilidade com `agent_factory`:** os mocks atuais em `tests/test_phase3.py` (como `FakeAgent` com assinatura `(task, llm, browser, tools, judge=False)` sem `**kwargs`) falhariam com `TypeError` se `mode` fosse passado cegamente. Inspecionar a assinatura de `self._agent_factory` (via `inspect.signature`) e passar `mode`/`extend_system_message` apenas para o `Agent` padrão ou quando aceito pela factory; adicionar teste em `tests/test_phase3.py` garantindo que a chamada padrão passa `mode="ultrafast"`.
3. **Verificação de reuso do `_get_shared_browser` em `mode="ultrafast"`:** `browser_use/ax.py` compartilha buffer de daemon por `BU_NAME`. Validar explicitamente em `JobApplicator.run()` com `--max-jobs > 1` (e em teste) que duas vagas sequenciais no mesmo `Browser("chromium", keep_alive=True)` não herdam estado/buffer corrompido nem fecham o navegador antes da hora.

### 5.2. Atualização do prompt e ferramentas do agente

Atualizar `build_application_prompt` (e `extend_system_message`) com base nos erros reais de `data/logsllm.md`:
1. **Uso explícito de `bu.*`:** instruir o agente a sempre chamar `bu.state()` para obter o DOM/AX numerado, `bu.click(id)` e `bu.type(id, "texto", enter=False)` — nunca inventar `span[textContent*=...]` nem `import browser_harness` / `goto(...)`.
2. **Bloqueio de leitura local (segurança de escopo):** proibir explicitamente que o agente use o REPL Python para ler arquivos locais do workspace/sistema (`/home/dnxx/...`, `src/`, `data/jobs.db`, `.env`). Toda informação necessária já vem no prompt.
3. **Playbook Glassdoor → `smartapply.indeed.com`:**
   - Diferenciar `"Candidatura rápida"` / `"Candidatar-se agora"` de `"Salvar vaga"`.
   - Após clicar em candidatar-se no Glassdoor, verificar abas abertas e trocar para a aba de aplicação (`smartapply.indeed.com` ou ATS externo) se aberta em nova aba.
   - Nunca confundir aviso `"Você se candidatou"` / `"Candidatou-se"` com vaga expirada.
4. **Nova ferramenta `mark_already_applied(reason: str, current_url: str = "")`:**
   - Antes de implementar a gravação no banco, verificar em `src/db.py` a constraint `CHECK` de `status` e o cálculo de `count_applied_today` / `MAX_DAILY_APPLICATIONS`.
   - Garantir que vagas já candidatadas anteriormente no site **não** fiquem como `EXPIRED` e **não** consumam a cota diária `applied_today` (`MAX_DAILY_APPLICATIONS=10`), seja adicionando `JobStatus.ALREADY_APPLIED` (com migração compatível em bancos SQLite existentes) ou registrando o estado apropriado sem `applied_at` do dia.

### 5.3. Frente C.2 — Guardrail Multimodal Jev antes do VLM/LLM agir

Quando `settings.JEV_ENABLED` e `settings.JEV_BROWSER_GUARD_ENABLED` estiverem ativos:
1. Antes de iniciar o loop pesado do `Agent` na URL alvo (e/ou após a navegação inicial / abertura da aba da vaga), capturar estado compacto da página (texto visível + screenshot se disponível) e consultar `JevClient.choice(...)` entre rótulos:
   - `job_open`
   - `already_applied`
   - `expired`
   - `captcha_cloudflare`
   - `login_required`
   - `form_in_progress`
   - `final_review`
2. Ações determinísticas por classe (somente acima de limiar de confiança; em dúvida ou erro do Jev, **fail-open** e segue para o agente normal):
   - `captcha_cloudflare` ou `login_required`: aciona pausa interativa humana (mesmo fluxo já existente com `_prompt_terminal_human_resolution`) ou `HITL_PENDING` sem gastar passos do `Gemma 4`.
   - `expired`: chama rotina equivalente a `mark_job_expired(...)`.
   - `already_applied`: chama rotina equivalente a `mark_already_applied(...)`.
   - `job_open` / `form_in_progress` / `final_review`: prossegue normalmente para o `Agent(mode="ultrafast")`.

---

## 6. Frente C.1 — Triagem Paralela em 2 Estágios + `--concurrency` (`src/triage/classifier.py`, `main.py`)

### 6.1. Pipeline de Triagem em `JobTriageClassifier`

Para cada vaga em `JD_FETCHED`:
1. **Estágio 0 (Determinístico):** `check_hard_disqualifiers(...)` — descarta instantaneamente títulos excluídos, áreas não-TI, estágio/suporte e >`TRIAGE_MAX_REQUIRED_YEARS`.
2. **Estágio 1 (Jev System 1 paralelo — quando `JEV_ENABLED=True`):**
   - Executa em paralelo controlado por `asyncio.Semaphore(settings.JEV_CONCURRENCY)` enviando resumo estruturado do `CandidateProfile` + `title` + `company` + trecho relevante de `raw_jd`.
   - Verifica se a vaga atende critérios básicos eliminatórios (senioridade Júnior/Pleno ou <= `TRIAGE_MAX_REQUIRED_YEARS`, área de desenvolvimento/TI compatível, modelo de trabalho e aderência mínima >= `JEV_PREFILTER_MIN_SCORE`).
   - **Regra anti falso-negativo (fail-open):** qualquer timeout, erro de API do Jev ou score limítrofe encaminha a vaga para o Estágio 2 em vez de rejeitar silenciosamente.
   - Rejeições claras pelo Jev são gravadas na thread principal como `JobStatus.TRIAGED_OUT` com prefixo `[Jev pre-filter]` em `triage_reasoning`.
   - Se `JEV_TRIAGE_MODE == "only"`, a decisão do Jev encerra a avaliação sem Estágio 2 (registrando veredito estruturado mínimo).
3. **Estágio 2 (`TRIAGE_MODEL` em concorrência controlada):**
   - Processa apenas as vagas pré-aprovadas (ou todas pós-Estágio 0 se Jev desabilitado/indisponível).
   - Executa `_call_llm(job)` em paralelo com `asyncio.Semaphore(concurrency)` onde `concurrency` vem de `--concurrency` (CLI) ou `settings.TRIAGE_CONCURRENCY`.
   - Mantém integralmente as travas determinísticas pós-LLM existentes (`_DISQUALIFIED_SENIORITY_LABELS_RE`, `min_years_required > max_years`, `check_hard_disqualifiers`).
4. **Persistência segura no SQLite:** todas as chamadas `repository.save_triage_result(...)` são feitas na thread principal do loop `asyncio` (após `asyncio.as_completed` / `gather`), nunca dentro de threads paralelas.

### 6.2. Interface CLI em `main.py`

- Adicionar `--concurrency` (`type=int`, opcional, fallback para `settings.TRIAGE_CONCURRENCY`) nos subcomandos `triage` e `pipeline`.
- Repassar `concurrency` para `triage_fetched_jobs(...)` / `JobTriageClassifier.run(..., concurrency=...)`.
- Exibir no resumo `[triage]` quantas vagas foram barradas no Estágio 0 (regras), quantas no Estágio 1 (`Jev pre-filter`) e quantas avaliadas no Estágio 2 (`TRIAGE_MODEL`), facilitando medir economia de tokens no lote dos ~197 e-mails.

---

## 7. Plano de Testes e Critérios de Aceitação

1. **Testes Unitários Isolados (sandbox padrão):**
   - `tests/test_jev.py`: cobertura completa do `JevClient` com `httpx.MockTransport` validado contra o Passo 0.
   - `tests/test_triage_jev.py`: Estágio 0 + Estágio 1 Jev (`pre_filter` rejeitando incompatíveis óbvias, fail-open em erro/borderline, modo `only`), Estágio 2 paralelo com `--concurrency`, e garantia de persistência SQLite na thread principal.
   - `tests/test_phase3.py`: `mode="ultrafast"` no `Agent` padrão preservando `FakeAgent` existente, `mark_already_applied`, guardrail multimodal Jev interceptando `expired` / `already_applied` / `captcha_cloudflare` / `login_required`, e validação de `--concurrency` na CLI (`main.py`).
2. **Suíte Completa ao Final (`.venv` fora da sandbox restrita para Chromium):**
   - Comando: `.venv/bin/python -m unittest discover -s tests -v` (com `BypassSandbox: true` para os testes Playwright em `tests/test_phase2.py`).
   - Critério: 100% dos testes passando sem skips novos ou afrouxamento de asserções.
3. **Verificação Assistida em Ambiente Real (após commit/testes):**
   - `uv run main.py triage --max-jobs 10 --concurrency 4` em amostra das vagas coletadas dos e-mails para confirmar taxa de redução de chamadas ao `TRIAGE_MODEL` e qualidade dos descartes.
   - `uv run main.py apply --max-jobs 1` observando uso de `bu.state()` / `bu.click(id)` / `bu.type(id, text)` e atuação do guardrail Jev antes do `Gemma 4`.
