# Plano Exploratório: Evolução de Produto, Extensão Chrome, i18n (PT-BR/EN) e Distribuição

> **Status:** Rascunho Exploratório / Em Aberto — nada neste documento está definido de forma definitiva; requisitos, escopo e prioridades podem ser modificados ou descartados conforme a evolução do projeto.
>
> Consolidado a partir da análise de viabilidade de produto, requisitos de compliance, extensão de ingestão sem OAuth e requisito de internacionalização com currículos bilíngues (PT-BR e EN). Para o estado atual implementado, consulte [ARCHITECTURE.md](../ARCHITECTURE.md) e [CHECKLIST.md](../CHECKLIST.md).

---

## 1. Posicionamento, Arquitetura Base e Modelo Exploratório

### Princípios desejáveis em qualquer evolução
- **Local-first + BYOK (*Bring Your Own Key*):** execução principal na máquina do usuário (SQLite local, Chromium persistente, chaves próprias do usuário como OpenRouter / modelo escolhido) como diferencial técnico e de privacidade.
- **Posicionamento de produto e conformidade com ToS:** enquadrar e comunicar o projeto explicitamente como **assistente local de organização, triagem de aderência e preenchimento assistido com revisão humana obrigatória (HITL)** — evitando posicionamento como "robô de candidatura automática em massa", reduzindo risco jurídico/administrativo frente a Termos de Uso de portais (LinkedIn, Gupy, Indeed, etc.).

### Hipótese futura de distribuição (apenas após validação gratuita)
Caso o projeto ganhe tração orgânica após estabilização do app Tauri e playbooks ATS:
- **Código aberto + BYOK gratuito:** repositório público (ex.: licença MIT ou AGPLv3 a definir) para qualquer pessoa clonar, compilar/executar via CLI ou Tauri com suas próprias chaves sem custo.
- **Camada paga opcional / "Zero-Setup" (hipótese a avaliar):**
  - **Problema endereçado:** configurar ambiente Python/`uv`, compilar Tauri/Rust, gerenciar OAuth2 e acompanhar mudanças frequentes de DOM em ATSs é uma barreira para usuários não técnicos; além disso, busca por emprego tem *churn* natural elevado (uso intenso por ~1–3 meses).
  - **Possível formato:** assinatura mensal acessível ou passe temporário (*"Job Hunt Pass"*, ex.: trimestral) liberando instaladores pré-compilados com *auto-update*, atualizações prioritárias de playbooks ATS e, opcionalmente, chave/relay gerenciado.
  - **Processamento de pagamentos/licenças (se adotado):** uso de *Merchant of Record* (ex.: Polar.sh, LemonSqueezy ou Stripe) para emissão de chaves de licença, webhooks de validação e gestão tributária.

---

## 2. Extensão Chrome (Manifest V3) — Ingestão Sem Google Cloud Console

### Objetivo
Eliminar o principal gargalo de onboarding atual (criar projeto no Google Cloud, habilitar Gmail API, configurar tela de consentimento OAuth2 e baixar `credentials.json`), funcionando como porta de entrada simples e **gratuita** integrada ao app desktop Tauri.

### Arquitetura proposta
1. **Fluxo principal (1-clique / assistido no webmail):**
   - O usuário abre o Gmail (`https://mail.google.com/*`) na sessão em que já está autenticado no navegador.
   - Sob clique explícito do usuário ou observação controlada (`MutationObserver`) em e-mails de alerta de vagas, o *content script* extrai **exclusivamente os atributos `href`** dos links contidos nas mensagens.
   - A extensão envia um `POST` local para o servidor do `job-agent` (ex.: `http://127.0.0.1:8788/api/ingest/urls` ou rota versionada `/api/v1/ingest/urls`), reaproveitando o pipeline já existente:
     - `LinkResolver` (unwrap de trackers, resolução HTTP, descarte preventivo zero-HTTP);
     - Deduplicação determinística por `sha256(canonical_url)` no `data/jobs.db`.
2. **Coexistência com `gmail_client.py`:**
   - Manter [src/ingestion/gmail_client.py](../../src/ingestion/gmail_client.py) ativo para usuários avançados ou execuções em segundo plano sem aba aberta.
   - Documentar claramente a limitação operacional da extensão: diferente da Gmail API em background, a extensão requer uma aba do webmail aberta/ativa para capturar novos alertas.

### Requisitos estritos de Compliance (Chrome Web Store)
Extensões com acesso ao domínio do Gmail estão sujeitas às políticas de *User Data Privacy* e *Limited Use* da Google:
- [ ] Restringir `host_permissions` estritamente a `https://mail.google.com/*` (ou acionar via permissão sob demanda `activeTab`).
- [ ] Processar **apenas URLs de vagas em memória**, sem nunca ler, indexar, logar ou transmitir corpos de e-mail, assuntos ou remetentes.
- [ ] Garantir transmissão estritamente local (`http://127.0.0.1:8788`), sem envio de dados para servidores externos/terceiros.

---

## 3. Internacionalização (i18n) e Currículos Bilíngues (PT-BR & EN)

### Objetivo
Permitir que o mesmo usuário opere o app em **Português (PT-BR)** ou **Inglês (EN)** e se candidate tanto a vagas nacionais quanto internacionais usando **dois currículos base distintos** (um em PT-BR e outro em EN) selecionados adequadamente por idioma da vaga.

### Requisitos técnicos levantados
1. **i18n da Interface Desktop (`desktop/src/`):**
   - Extrair strings hardcoded atualmente em Português nas páginas e componentes React (`DashboardPage`, `JobsPage`, `HitlReviewPage`, `SessionsPage`, `SettingsPage`, `Sidebar`, `TopBar`, `LiveLogDrawer`) para dicionários/catálogos de tradução (`pt-BR` e `en`).
   - Adicionar seletor de idioma persistido nas configurações da UI (e alinhamento opcional de datas/números entre `pt-BR` e `en-US`).
2. **Gestão de Perfil e Currículos Base Bilíngues (`PT-BR` e `EN`):** *(parcialmente implementado até a `v0.2.5`)*
   - Já implementado no backend (`src/resume/matcher_bridge.py` + `src/config.py`): detecção automática de idioma da vaga (`detect_job_language`), seleção entre `RESUMEMATCHER_MASTER_RESUME_ID_PT` e `RESUMEMATCHER_MASTER_RESUME_ID_EN` e sincronização de `content_language` no Resume-Matcher.
   - Ainda pendente: override manual do idioma da vaga na `JobsPage` e variantes bilíngues de resumo/experiência diretamente no `CandidateProfile`.
3. **Adaptação do Pipeline (`triage` e `apply`) para Vagas Internacionais:**
   - Ajustar `locale` / `Accept-Language` no Chromium persistente quando necessário ou manter perfil separado/configurável por idioma.
   - Garantir que `Stage 0` (`TITLE_EXCLUDE_PATTERNS`, senioridade e anos), limpeza de JDs e detecção pós-HITL (`detect_submission_confirmation`) funcionem de forma consistente em fluxos em Inglês e em portais internacionais (ex.: Greenhouse, Lever, SmartApply/Indeed EN, LinkedIn EN), mantendo o suporte consolidado a portais PT-BR (Gupy, InHire, Nerdin, LinkedIn PT-BR).

---

## 4. Manutenção Contínua de Playbooks de ATS

Como portais ATS alteram DOM, fluxos multi-etapas e iframes *cross-origin* (OOPIF) frequentemente:
- [x] Estruturar adaptadores/playbooks modulares por domínio desacoplados do loop genérico — implementado em [src/agent/ats_playbooks.py](../../src/agent/ats_playbooks.py) com catálogo de 13 famílias ATS (`greenhouse`, `workable`, `linkedin`, `glassdoor`, `smartapply`, `inhire`, `gupy`, `solides`, `jobbol`, `geekhunter`, `infojobs`, `workatastartup`, `catho`).
- [x] Criar suíte sintética de regressão (`scripts/apply_ats_mock_server.py`, cenários S1–S13, e `tests/fixtures/apply_smoke/`) para detectar quebras antes de liberar atualizações.
- [ ] Expandir continuamente o catálogo com novos provedores (ex.: Lever, Ashby, Workday) conforme demanda real.

---

## 5. Sequência Sugerida (Não Vinculativa)

1. **Base aberta e estável:** finalizar estabilização da UI Tauri v2 e playbooks pendentes (InHire longo + OOPIF), adicionar `.env.example` e `data/perfil.example.json`.
2. **Ingestão 1-clique gratuita:** implementar endpoint local `POST /api/ingest/urls` (reaproveitando `LinkResolver`) + protótipo de extensão Chrome MV3 focada em `href` para `127.0.0.1`.
3. **Bilíngue (PT-BR + EN):** introduzir i18n na UI desktop e seleção de currículo base PT-BR vs EN por idioma da vaga.
4. **Validação com usuários reais & eventual empacotamento:** coletar feedback de uso diário; apenas se houver demanda recorrente real, avaliar empacotamento/auto-update Tauri e modelo Open-Core / *Job Hunt Pass*.
