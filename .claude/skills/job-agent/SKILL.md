---
name: job-agent
description: Opera o job-agent sem chave OpenRouter (Modo Coding Agent, LLM_PROVIDER=agent), com você fazendo o trabalho de IA e o job-agent validando, pontuando (ATS/escrita), salvando em data/jobs.db e renderizando PDFs nativamente via job-agent-tool ou MCP (job-agent-mcp). Use quando o usuário pedir para triar vagas, criar/traduzir Currículos Master, montar perfil.json, adaptar currículos para vagas, escrever Cover Letters, gerar Interview Prep ou responder perguntas de formulários (Q&A) no job-agent.
argument-hint: "[status | triage | tailor | master | profile | cover-letter | interview-prep | qa]"
---

# job-agent no Modo Coding Agent

Você é o cérebro de IA. O `job-agent` é a camada determinística: ele valida schemas e preservação anti-alucinação, calcula ATS Score e qualidade de escrita, persiste tudo em `data/jobs.db` e `data/perfil.json`, e renderiza PDFs nativamente (~20ms via Typst Rust ou fallback Playwright). Tudo o que você salvar aparece imediatamente no app Desktop do `job-agent`.

Converse sempre no idioma do usuário. Não invente experiência, métricas, ferramentas ou habilidades que não estejam nas fontes do candidato.

## Como invocar as ferramentas

Se o servidor MCP `job-agent-mcp` estiver conectado ao seu cliente, chame as ferramentas diretamente via MCP. Caso contrário, use o CLI determinístico a partir da raiz do repositório:

```bash
./scripts/job-agent-tool <ferramenta> [argumentos]
# Equivalente:
uv run main.py tool <ferramenta> [argumentos]
```

Regras do CLI:
- `./scripts/job-agent-tool --help` lista todas as 26 ferramentas.
- `./scripts/job-agent-tool <ferramenta> --help` imprime a descrição e o JSON Schema dos argumentos.
- Argumentos aceitam um único objeto JSON (`'{"job_id":"..."}'`, `@args.json`, `-` via stdin) **ou** pares nomeados:
  - `chave=valor` (string)
  - `chave=@arquivo.md` (string lida de arquivo)
  - `chave:=json` (número, booleano, lista ou objeto JSON)
  - `chave:=@dados.json` (JSON lido de arquivo)
- A saída é JSON puro no `stdout`. Exit `1` = erro da ferramenta (`stderr`). Exit `2` = erro de uso (`stderr`).
- Grave payloads grandes (currículos, `perfil.json`, `interview_prep`) em `data/.work/` (`mkdir -p data/.work` antes). Essa pasta é ignorada pelo Git.

## 1. Diagnóstico inicial (sempre comece por aqui)

```bash
./scripts/job-agent-tool get_agent_status
```

Ele retorna:
- Se `agent_mode` (`LLM_PROVIDER=agent`) está ativo;
- Se `data/perfil.json` existe e está válido;
- Estado dos 2 slots de Master CV (`pt` e `en`: `ready`, `needs_review`, `raw_only`, `empty`);
- Contagens de vagas por status (`NEW`, `JD_FETCHED`, `TRIAGED_IN`, `CV_READY`, `HITL_PENDING`, `APPLIED`);
- Contagem de perguntas abertas em `form_questions`.

Etapas **100% determinísticas** (Gmail + scraping Playwright) podem rodar diretamente pelo CLI/MCP mesmo em `LLM_PROVIDER=agent`:
- `./scripts/job-agent-tool trigger_pipeline_step step=ingest limit:=20`
- `./scripts/job-agent-tool trigger_pipeline_step step=fetch-jd limit:=10`

## 2. Currículos Master (`pt` e `en`)

### Extrair um Master CV a partir de arquivo ou texto carregado
1. Se o usuário já subiu um arquivo/texto na aba **Currículos Master**, leia `raw_text` com:
   `./scripts/job-agent-tool get_master_resume slot=pt` (ou `en`).
   Se o usuário informou um arquivo local (PDF/DOCX/MD/TXT), extraia o texto com:
   `./scripts/job-agent-tool extract_document_text file_path=/caminho/absoluto/cv.pdf`.
2. Consulte o schema exato: `./scripts/job-agent-tool get_resume_schema`.
3. Monte `structured_data` **fielmente** a partir do texto original:
   - Copie nomes, empresas, cargos, datas (`years`), locais e bullets sem inventar fatos, números ou tecnologias.
   - Se uma entrada (ex.: graduação) não tiver data no original, deixe `"years": ""`.
4. Salve em `data/.work/master_pt.json` e persista:
   ```bash
   ./scripts/job-agent-tool save_master_resume slot=pt structured_data:=@data/.work/master_pt.json is_reviewed:=false
   ```
   *(Deixe `is_reviewed:=false` para o usuário revisar e confirmar na aba **Currículos Master**, a menos que ele peça explicitamente para já marcar como pronto.)*

### Traduzir um Master CV para o outro slot (`pt` ↔ `en`)
1. Leia o slot de origem: `./scripts/job-agent-tool get_master_resume slot=pt`.
2. Traduza mantendo **exatamente** a mesma estrutura, IDs, empresas, datas (adaptando meses se apropriado, ex.: `Jan 2023 - Present`), quantidade de bullets e fatos — sem adicionar nem remover skills.
3. Salve no slot de destino com `save_master_resume slot=en structured_data:=@data/.work/master_en.json is_reviewed:=false`.

## 3. Perfil do Candidato (`data/perfil.json`)

1. Leia o perfil atual (se existir): `./scripts/job-agent-tool get_candidate_profile`.
2. Leia o schema estrito (todos os modelos usam `extra="forbid"`): `./scripts/job-agent-tool get_profile_schema`.
3. Leia os Master CVs disponíveis (`get_master_resume`) e eventuais arquivos complementares (`extract_document_text`).
4. **Não chute campos sensíveis** (pretensão salarial, CPF, disponibilidade, autorização de trabalho, diversidade, `strict_constraints.never_claim_skills`): pergunte ao usuário o que estiver faltando ou deixe nulo/vazio conforme o schema.
5. Grave em `data/.work/perfil.json` e salve com validação Pydantic + backup automático:
   ```bash
   ./scripts/job-agent-tool save_candidate_profile profile_data:=@data/.work/perfil.json
   ```

## 4. Triagem de Vagas (`JD_FETCHED` → `TRIAGED_IN` / `TRIAGED_OUT` / `HITL_PENDING`)

1. Carregue o perfil: `./scripts/job-agent-tool get_candidate_profile`.
2. Liste vagas aguardando triagem: `./scripts/job-agent-tool list_jobs status=JD_FETCHED limit:=25`.
3. Para cada vaga, leia a descrição completa: `./scripts/job-agent-tool get_job job_id=<id>`.
4. Avalie honestamente comparando a JD com `perfil.json`:
   - **Regras eliminatórias (rejeitar → `REJECT`):** senioridade acima do perfil (ex.: Sênior/Staff/Principal/Tech Lead/Especialista quando o candidato é Júnior/Pleno), anos mínimos de experiência acima de `triage_max_required_years`, vaga fora da área de TI, modelo presencial/híbrido incompatível com `location.work_models`/`hybrid_cities`/`onsite_cities`, ou requisito obrigatório listado em `strict_constraints.never_claim_skills`.
   - **HITL (`HITL`):** JD incompleta/truncada ou ambígua demais para decidir com segurança.
   - **Aprovar (`APPROVE`):** `match_score >= triage_min_score` (padrão `65`), senioridade e modelo compatíveis, boa aderência técnica.
   - Liste em `missing_requirements` apenas requisitos reais da JD ausentes no perfil.
5. Persista cada decisão:
   ```bash
   ./scripts/job-agent-tool save_triage_result \
     job_id=<id> decision=APPROVE match_score:=84 \
     reasoning="Boa aderência em Python, FastAPI e PostgreSQL; vaga remota compatível." \
     missing_requirements:='["GraphQL"]'
   ```
6. Ao final, apresente ao usuário uma tabela resumida com título, empresa, decisão, `match_score` e principais gaps.

## 5. Adaptação de Currículo + PDF (`TRIAGED_IN` → `CV_READY`)

Para cada vaga aprovada (`list_jobs status=TRIAGED_IN` ou `job_id` específico):

1. Leia a vaga completa: `./scripts/job-agent-tool get_job job_id=<id>` (verifique `detected_language`: `"pt"` ou `"en"`).
2. Leia o Master CV correspondente: `./scripts/job-agent-tool get_master_resume slot=<pt|en>`.
   - **Sempre parta exatamente do `structured_data` retornado** (incluindo `sectionMeta`, `customSections`, `id`s e datas).
3. Extraia o objeto `job_keywords` da JD com estas chaves:
   ```json
   {
     "company": "Nome da Empresa",
     "role": "Cargo",
     "seniority_level": "mid",
     "experience_years": 2,
     "required_skills": ["Python", "FastAPI"],
     "preferred_skills": ["Docker"],
     "keywords": ["APIs REST", "PostgreSQL"],
     "experience_requirements": ["..."],
     "education_requirements": ["..."],
     "key_responsibilities": ["..."]
   }
   ```
4. Escreva o `structured_data` adaptado seguindo **todas as regras de preservação** e a **rubrica de escrita** abaixo.
5. Salve, valide e gere o PDF nativo:
   ```bash
   ./scripts/job-agent-tool save_tailored_resume @data/.work/tailor_<id>.json
   ```
   com `{"job_id": "...", "structured_data": {...}, "job_keywords": {...}, "render_pdf": true, "mark_cv_ready": true}`.
   - Se `"saved": false`, inspecione `validation.violations` (e `validation.repaired_resume_data`), corrija e chame novamente.
   - Revise `grounding_warnings` (alertas consultivos de novos termos/números).
6. **Faça até 2 rodadas de refinamento de escrita e ATS:**
   - Observe `issues`, `injectable_keywords`, `writing.findings` e `page_count`:
     - `injectable_keywords`: incorpore nos bullets/skills apenas termos que o Master CV já comprova.
     - `weak_writing`: reescreva apenas as linhas apontadas em `writing.findings` (sem travessões `—`/`--`, sem aberturas fracas, preservando cada fato/número original).
     - `over_page_limit` (`page_count > 2`): torne o resumo e bullets mais concisos sem apagar experiências.
   - Re-salve com `save_tailored_resume` e confirme com `./scripts/job-agent-tool verify_tailored_resume job_id=<id>`.

### Regras de preservação (validadas deterministicamente)
- Preserve `personalInfo`, empresas, cargos, locais, datas (`years`, copiadas exatamente com meses), contagem de experiências/projetos e contagem de bullets.
- Nunca adicione skill, ferramenta, certificação, métrica ou responsabilidade que o Master CV não contenha, nem qualquer item de `strict_constraints.never_claim_skills`. Nunca eleve senioridade.
- Reescreva o `summary` e reformule bullets existentes adotando o vocabulário da vaga onde o Master CV já demonstra aquela experiência. Reordene `technicalSkills` por relevância sem remover skills.
- Escreva no idioma do Master CV / da vaga. Relate `missing_keywords` honestamente ao usuário como lacunas reais.

### Rubrica de escrita
- Comece cada bullet com verbo de ação forte no passado (presente para o cargo atual). Evite aberturas fracas ("Responsável por", "Ajudou em", "Participou de", "Responsible for", "Helped with", "Assisted in", "Worked on").
- Estruture como **Desafio → Ação → Resultado**, mantendo exatamente os números da fonte (nunca invente porcentagens, contagens ou adjetivos de grandeza sem base).
- Uma ideia por bullet (idealmente ≤ 35 palavras), sem pronomes em 1ª pessoa ("eu", "meu", "I", "my").
- Sem travessões (`—`) ou hífens duplos (`--`). Use vírgula, ponto e vírgula ou nova frase.
- Evite clichês genéricos ("spearheaded", "leveraged", "orchestrated", "utilized", "synergy", "cutting-edge", "results-driven").

## 6. Cover Letter & Interview Prep (Career Kit)

Ambos exigem que a vaga já tenha currículo adaptado salvo (`get_tailored_resume job_id=<id>`).

### Cover Letter
- Leia `get_job job_id=<id>` e `get_tailored_resume job_id=<id>`.
- Escreva entre **200 e 300 palavras** em 3–4 parágrafos, no idioma da vaga (ou no idioma pedido pelo usuário):
  1. Abertura específica ligada a um detalhe real da vaga/empresa;
  2. 2–3 exemplos concretos do currículo adaptado que comprovam aderência;
  3. Conexão com a empresa baseada na JD;
  4. Fechamento objetivo e cordial.
- Use apenas fatos presentes no currículo adaptado e na JD; respeite `never_claim_skills`.
- Salve em `data/.work/cl_<id>.txt` e persista:
  ```bash
  ./scripts/job-agent-tool save_cover_letter job_id=<id> cover_letter=@data/.work/cl_<id>.txt
  ```

### Interview Prep
- Leia `get_job job_id=<id>` e `get_tailored_resume job_id=<id>`.
- Gere JSON válido no formato `InterviewPrepData`:
  - `role_fit_analysis`: 3–5 observações factuais de aderência;
  - `resume_questions`: 5–8 perguntas `{question, focus_area, suggested_answer_points}`;
  - `project_follow_ups`: 3–6 perguntas sobre projetos/experiências reais;
  - `skill_gaps`: 3–5 alvos de estudo `{skill, why_it_matters, preparation_suggestion}` (nunca como skill afirmada);
  - `talking_points`: 5–8 pontos curtos baseados no currículo.
- Salve em `data/.work/ip_<id>.json` e persista:
  ```bash
  ./scripts/job-agent-tool save_interview_prep job_id=<id> interview_prep:=@data/.work/ip_<id>.json
  ```

## 7. Perguntas de Formulários (Q&A) & Revisão HITL

- **Q&A (`form_questions`):**
  1. `./scripts/job-agent-tool list_form_questions status=PENDING` + `get_candidate_profile`.
  2. Sugira respostas honestas e diretas baseadas exclusivamente em `perfil.json`. Para perguntas pessoais/subjetivas sem evidência, pergunte ao usuário antes de salvar!
  3. Salve cada resposta aprovada:
     `./scripts/job-agent-tool save_form_question_answer question_id=<id> answer="Resposta..." status=ANSWERED`.
- **HITL:**
  - `./scripts/job-agent-tool list_hitl_jobs` lista pendências.
  - `./scripts/job-agent-tool mark_job_status job_id=<id> status=<APPLIED|TRIAGED_IN|TRIAGED_OUT> notes="..."` atualiza o status após confirmação do usuário.

## 8. Handoff para a Interface Desktop

Ao concluir cada lote ou tarefa, entregue ao usuário um resumo objetivo (tabela com cargo, empresa, status, `match_score`/`ats_score`, páginas do PDF e gaps honestos) e avise que os resultados já estão salvos em `data/jobs.db` — o app Desktop recarrega automaticamente ao voltar para a janela (ou pelo botão **Atualizar**).
