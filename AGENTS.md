# AGENTS.md

Instruções para agentes de código (Claude Code, Codex, Antigravity, Cursor, GitHub Copilot e similares) abertos neste repositório.

## Usando o job-agent no Modo Coding Agent (`LLM_PROVIDER=agent`)

Se o usuário quiser **usar** o `job-agent` sem chave da API OpenRouter — triando vagas, extraindo/traduzindo Currículos Master, montando o `perfil.json`, adaptando currículos + PDF, escrevendo Cover Letters, gerando Interview Prep ou respondendo perguntas de formulários (Q&A) — leia e siga [`.claude/skills/job-agent/SKILL.md`](.claude/skills/job-agent/SKILL.md).

Você faz o raciocínio de IA. O `job-agent` executa todas as operações determinísticas (validação Pydantic, preservação anti-alucinação, pontuação ATS, auditoria de escrita, persistência em `data/jobs.db` / `data/perfil.json` e renderização instantânea de PDF via Typst Rust / Playwright) por meio de duas interfaces idênticas:

- **CLI determinístico (`job-agent-tool`):**
  ```bash
  ./scripts/job-agent-tool --help
  # ou
  uv run main.py tool <ferramenta> [argumentos]
  ```
- **Servidor MCP via stdio (`job-agent-mcp`):**
  ```bash
  ./scripts/job-agent-mcp
  # ou
  uv run main.py mcp
  ```

## Privacidade & Higiene de Dados

- **Nunca versione** `.env`, `credentials.json`, `token.json`, `data/jobs.db`, `data/perfil.json`, `data/resumes/` nem `data/.work/`. Todos são ignorados pelo `.gitignore`.
- Use `data/.work/` (`mkdir -p data/.work`) para gravar arquivos JSON temporários de argumentos (currículos grandes, payloads de perfil ou interview prep) antes de passá-los ao `job-agent-tool`.
- Nenhuma ferramenta MCP/CLI apaga vagas ou currículos. Ferramentas `save_*` e `mark_job_status` sobrescrevem o alvo especificado: sempre leia o estado atual antes de gravar.

## Alterando o Código do job-agent

- Backend Python (`src/`, `main.py`, `tests/`): valide alterações com `.venv/bin/python -m unittest ...` (ou `uv run python -m unittest ...`).
- Frontend Desktop (`desktop/` — React + TypeScript + Vite + Tauri): valide com `npm run typecheck`, `npm test` e `npm run build` dentro de `desktop/`. Respeite a invariante de tipografia sem classes `text-[...px]` verificada em `desktop/src/__tests__/appearance.test.ts`.
