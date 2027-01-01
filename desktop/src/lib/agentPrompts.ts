/**
 * Biblioteca de prompts contextualizados e exemplos prontos para o Modo Coding Agent
 * (LLM_PROVIDER=agent). Cada prompt orienta Claude Code, Codex, Antigravity, Cursor ou
 * Copilot a usar o skill job-agent + ferramentas determinísticas (job-agent-tool / MCP).
 */

import type { AtomicPipelineStep, MasterResumeSlotId } from "./types";

export type AgentPromptTask =
  | "triage_batch"
  | "triage_job"
  | "tailor_batch"
  | "tailor_job"
  | "cover_letter"
  | "interview_prep"
  | "extract_master"
  | "translate_master"
  | "generate_profile"
  | "answer_questions"
  | "apply_assist"
  | "pipeline_agent";

export interface AgentPromptRequest {
  task: AgentPromptTask;
  jobId?: string | null;
  jobTitle?: string | null;
  company?: string | null;
  slot?: MasterResumeSlotId;
  targetSlot?: MasterResumeSlotId;
  sourceFilename?: string | null;
  language?: MasterResumeSlotId;
  customInstructions?: string | null;
  hitlReason?: string | null;
  hitlUrl?: string | null;
  questionId?: string | null;
  questionText?: string | null;
  pendingCount?: number | null;
  maxJobs?: number | null;
  steps?: AtomicPipelineStep[];
  contextText?: string | null;
}

export interface BuiltAgentPrompt {
  title: string;
  subtitle: string;
  prompt: string;
  note: string;
  cliCommands: string[];
}

export interface AgentPromptExample {
  id: string;
  category: string;
  title: string;
  description: string;
  prompt: string;
}

export const AI_PIPELINE_STEPS = new Set<string>([
  "triage",
  "build-cv",
  "apply",
  "pipeline",
]);

export function hasAiPipelineStep(
  step?: string | null,
  steps?: string[] | null,
): boolean {
  if (step && AI_PIPELINE_STEPS.has(step)) return true;
  if (Array.isArray(steps)) {
    return steps.some((s) => AI_PIPELINE_STEPS.has(s));
  }
  return false;
}

function formatJobContext(jobTitle?: string | null, company?: string | null): string {
  const parts = [jobTitle?.trim(), company?.trim()].filter(Boolean);
  return parts.length > 0 ? parts.join(" — ") : "";
}

function slotLabel(slot: MasterResumeSlotId): string {
  return slot === "en" ? "Master EN (en)" : "Master PT-BR (pt)";
}

export function buildAgentPrompt(req: AgentPromptRequest): BuiltAgentPrompt {
  const jobLabel = formatJobContext(req.jobTitle, req.company);
  const jobId = (req.jobId || "").trim();

  switch (req.task) {
    case "triage_job": {
      const target = jobLabel ? `${jobLabel} (job_id: ${jobId})` : `job_id ${jobId}`;
      return {
        title: "Triar vaga com seu Coding Agent",
        subtitle: jobLabel || `Vaga ${jobId.slice(0, 12)}`,
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para fazer a triagem da vaga ${target}.`,
          "",
          `1. Leia o perfil do candidato (get_candidate_profile) e os detalhes completos da vaga (get_job job_id=${jobId}).`,
          "2. Avalie honestamente a aderência de stack, senioridade, anos de experiência, modelo de trabalho e strict_constraints.never_claim_skills.",
          `3. Salve a decisão com save_triage_result (decision: APPROVE | REJECT | HITL, match_score 0-100, reasoning objetivo e missing_requirements reais).`,
          "4. Me mostre um resumo da decisão e dos requisitos ausentes.",
        ].join("\n"),
        note: "O agente grava a triagem direto em data/jobs.db. Ao voltar para esta janela, a vaga e o funil atualizam automaticamente.",
        cliCommands: [
          "./scripts/job-agent-tool get_candidate_profile",
          `./scripts/job-agent-tool get_job job_id=${jobId}`,
          `./scripts/job-agent-tool save_triage_result job_id=${jobId} decision=APPROVE match_score:=82 reasoning="..."`,
        ],
      };
    }

    case "triage_batch": {
      const limit = req.maxJobs && req.maxJobs > 0 ? req.maxJobs : 15;
      return {
        title: "Triar vagas pendentes em lote",
        subtitle: `Até ${limit} vagas com status JD_FETCHED`,
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para triar até ${limit} vagas pendentes (status JD_FETCHED).`,
          "",
          "1. Carregue get_agent_status e get_candidate_profile.",
          `2. Liste as vagas com list_jobs status=JD_FETCHED limit:=${limit} e leia cada JD completa via get_job.`,
          "3. Aplique rigorosamente as regras de senioridade, anos máximos de experiência, localização/modelo e strict_constraints.never_claim_skills.",
          "4. Persista cada avaliação com save_triage_result (APPROVE, REJECT ou HITL).",
          "5. Ao final, me entregue uma tabela com cargo, empresa, decisão, match_score e principais gaps.",
        ].join("\n"),
        note: "Etapas determinísticas (Ingestão Gmail e Coleta de JD) continuam rodando direto pela interface. A triagem salva direto no SQLite.",
        cliCommands: [
          "./scripts/job-agent-tool get_agent_status",
          `./scripts/job-agent-tool list_jobs status=JD_FETCHED limit:=${limit}`,
        ],
      };
    }

    case "tailor_job": {
      const target = jobLabel ? `${jobLabel} (job_id: ${jobId})` : `job_id ${jobId}`;
      return {
        title: "Adaptar currículo e gerar PDF",
        subtitle: jobLabel || `Vaga ${jobId.slice(0, 12)}`,
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para adaptar o currículo e gerar o PDF da vaga ${target}.`,
          "",
          `1. Leia get_job job_id=${jobId} (verifique detected_language) e o Master CV correspondente via get_master_resume (slot pt ou en).`,
          "2. Extraia job_keywords da JD e reescreva apenas summary, bullets existentes e ordem de technicalSkills preservando 100% de personalInfo, empresas, cargos, datas e contagem de entradas (sem inventar skills/métricas nem violar never_claim_skills).",
          "3. Salve e gere o PDF com save_tailored_resume (render_pdf: true, mark_cv_ready: true).",
          "4. Execute até 2 rodadas de refinamento com verify_tailored_resume corrigindo weak_writing, injectable_keywords suportadas pelo Master e over_page_limit.",
          "5. Me informe ATS score, número de páginas, caminho do PDF e lacunas reais (missing_keywords).",
        ].join("\n"),
        note: "O job-agent valida preservação, pontua ATS/escrita e renderiza o PDF via Typst Rust (~20ms) salvando direto em data/resumes/ e data/jobs.db.",
        cliCommands: [
          `./scripts/job-agent-tool get_job job_id=${jobId}`,
          "./scripts/job-agent-tool get_master_resume slot=pt",
          `./scripts/job-agent-tool verify_tailored_resume job_id=${jobId}`,
        ],
      };
    }

    case "tailor_batch": {
      const limit = req.maxJobs && req.maxJobs > 0 ? req.maxJobs : 5;
      return {
        title: "Adaptar currículos em lote (TRIAGED_IN → CV_READY)",
        subtitle: `Até ${limit} vagas aprovadas`,
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para adaptar currículos e gerar PDFs para até ${limit} vagas aprovadas (status TRIAGED_IN).`,
          "",
          `1. Liste as vagas com list_jobs status=TRIAGED_IN limit:=${limit} e carregue os Master CVs com list_master_resumes / get_master_resume.`,
          "2. Para cada vaga: leia get_job, extraia job_keywords, adapte o currículo respeitando 100% das regras de preservação e rubrica de escrita, e salve com save_tailored_resume (render_pdf: true, mark_cv_ready: true).",
          "3. Refaça até 2 rodadas de escrita usando verify_tailored_resume até limpar weak_writing e manter no máximo 2 páginas.",
          "4. Ao final, apresente uma tabela com vaga, empresa, ATS score, páginas e gaps honestos.",
        ].join("\n"),
        note: "Cada currículo adaptado fica salvo em tailored_resumes e o PDF é gerado automaticamente em data/resumes/.",
        cliCommands: [
          `./scripts/job-agent-tool list_jobs status=TRIAGED_IN limit:=${limit}`,
          "./scripts/job-agent-tool list_master_resumes",
        ],
      };
    }

    case "cover_letter": {
      const langLabel = req.language === "en" ? "inglês (en)" : "português (pt-BR)";
      const target = jobLabel ? `${jobLabel} (job_id: ${jobId})` : `job_id ${jobId}`;
      const extraLine = req.customInstructions?.trim()
        ? `Instruções adicionais do usuário: ${req.customInstructions.trim()}`
        : "";
      return {
        title: "Escrever Carta de Apresentação",
        subtitle: `${jobLabel || `Vaga ${jobId.slice(0, 12)}`} · ${langLabel}`,
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para escrever e salvar a Carta de Apresentação em ${langLabel} para a vaga ${target}.`,
          "",
          `1. Leia get_job job_id=${jobId} e get_tailored_resume job_id=${jobId}.`,
          "2. Escreva uma carta objetiva (200 a 300 palavras, 3 a 4 parágrafos) usando exclusivamente fatos do currículo adaptado e da JD, sem inventar habilidades nem usar clichês.",
          ...(extraLine ? [`3. ${extraLine}`] : []),
          `${extraLine ? "4" : "3"}. Salve no banco com save_cover_letter job_id=${jobId} cover_letter=@data/.work/cl.txt.`,
        ].join("\n"),
        note: "Após o agente salvar, a Carta de Apresentação aparecerá pronta para edição e exportação PDF nesta aba.",
        cliCommands: [
          `./scripts/job-agent-tool get_job job_id=${jobId}`,
          `./scripts/job-agent-tool get_tailored_resume job_id=${jobId}`,
          `./scripts/job-agent-tool save_cover_letter job_id=${jobId} cover_letter=@data/.work/cl.txt`,
        ],
      };
    }

    case "interview_prep": {
      const langLabel = req.language === "en" ? "inglês (en)" : "português (pt-BR)";
      const target = jobLabel ? `${jobLabel} (job_id: ${jobId})` : `job_id ${jobId}`;
      return {
        title: "Gerar Preparação para Entrevista",
        subtitle: `${jobLabel || `Vaga ${jobId.slice(0, 12)}`} · ${langLabel}`,
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para gerar e salvar a Preparação para Entrevista em ${langLabel} para a vaga ${target}.`,
          "",
          `1. Leia get_job job_id=${jobId} e get_tailored_resume job_id=${jobId}.`,
          "2. Monte um JSON válido no schema InterviewPrepData (role_fit_analysis, resume_questions, project_follow_ups, skill_gaps como alvos de estudo, talking_points) ancorado 100% em evidências reais do currículo.",
          `3. Salve no banco com save_interview_prep job_id=${jobId} interview_prep:=@data/.work/ip.json.`,
        ].join("\n"),
        note: "A preparação estruturada será exibida automaticamente nos accordions da aba Interview Prep desta vaga.",
        cliCommands: [
          `./scripts/job-agent-tool get_job job_id=${jobId}`,
          `./scripts/job-agent-tool get_tailored_resume job_id=${jobId}`,
          `./scripts/job-agent-tool save_interview_prep job_id=${jobId} interview_prep:=@data/.work/ip.json`,
        ],
      };
    }

    case "extract_master": {
      const slot: MasterResumeSlotId = req.slot === "en" ? "en" : "pt";
      const fileHint = req.sourceFilename ? ` (arquivo carregado: ${req.sourceFilename})` : "";
      return {
        title: `Extrair ${slotLabel(slot)} estruturado`,
        subtitle: `Slot ${slot.toUpperCase()}${fileHint}`,
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para extrair o currículo estruturado do slot '${slot}'${fileHint}.`,
          "",
          `1. Leia o texto bruto já carregado com get_master_resume slot=${slot} (ou use extract_document_text se eu te informar um novo arquivo).`,
          "2. Consulte o schema exato com get_resume_schema.",
          "3. Monte structured_data fielmente sem inventar datas, cargos, empresas, métricas ou tecnologias.",
          `4. Salve em data/.work/master_${slot}.json e execute save_master_resume slot=${slot} structured_data:=@data/.work/master_${slot}.json is_reviewed:=false.`,
          "5. Me avise para eu revisar o preview na aba Currículos Master.",
        ].join("\n"),
        note: "O currículo ficará com status 'Aguardando revisão' para você conferir o PDF e marcar como Pronto na aba Currículos Master.",
        cliCommands: [
          `./scripts/job-agent-tool get_master_resume slot=${slot}`,
          "./scripts/job-agent-tool get_resume_schema",
          `./scripts/job-agent-tool save_master_resume slot=${slot} structured_data:=@data/.work/master_${slot}.json is_reviewed:=false`,
        ],
      };
    }

    case "translate_master": {
      const targetSlot: MasterResumeSlotId = req.targetSlot === "en" ? "en" : "pt";
      const sourceSlot: MasterResumeSlotId = targetSlot === "en" ? "pt" : "en";
      return {
        title: `Traduzir Master CV (${sourceSlot.toUpperCase()} → ${targetSlot.toUpperCase()})`,
        subtitle: `${slotLabel(sourceSlot)} → ${slotLabel(targetSlot)}`,
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para traduzir o Currículo Master do slot '${sourceSlot}' para o slot '${targetSlot}'.`,
          "",
          `1. Leia o currículo de origem com get_master_resume slot=${sourceSlot}.`,
          `2. Traduza todo o conteúdo para ${targetSlot === "en" ? "inglês natural e idiomático" : "português do Brasil natural"} preservando exatamente IDs, empresas, datas, estrutura de seções, contagem de bullets e todos os fatos/métricas.`,
          `3. Salve no slot destino com save_master_resume slot=${targetSlot} structured_data:=@data/.work/master_${targetSlot}.json is_reviewed:=false.`,
        ].join("\n"),
        note: "O slot traduzido aparecerá na aba Currículos Master pronto para revisão visual do PDF.",
        cliCommands: [
          `./scripts/job-agent-tool get_master_resume slot=${sourceSlot}`,
          `./scripts/job-agent-tool save_master_resume slot=${targetSlot} structured_data:=@data/.work/master_${targetSlot}.json is_reviewed:=false`,
        ],
      };
    }

    case "generate_profile": {
      const slotHint = req.slot ? `usando o slot '${req.slot}' de Master CV` : "usando meus Master CVs disponíveis";
      const ctx = req.contextText?.trim();
      return {
        title: "Montar Perfil do Candidato (perfil.json)",
        subtitle: "Schema v2 anti-alucinação com entrevista de lacunas",
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para criar ou atualizar meu data/perfil.json ${slotHint}.`,
          "",
          "1. Leia get_profile_schema, get_candidate_profile e list_master_resumes / get_master_resume.",
          ...(ctx ? [`2. Considere também este contexto adicional que forneci:\n"""\n${ctx}\n"""`] : []),
          `${ctx ? "3" : "2"}. Não invente campos sensíveis (pretensão salarial, CEP/CPF, disponibilidade, diversidade, strict_constraints.never_claim_skills): me pergunte o que estiver faltando antes de finalizar.`,
          `${ctx ? "4" : "3"}. Quando confirmarmos tudo, salve com save_candidate_profile profile_data:=@data/.work/perfil.json.`,
        ].join("\n"),
        note: "save_candidate_profile valida rigorosamente contra CandidateProfile v2 e cria backup automático antes de gravar data/perfil.json.",
        cliCommands: [
          "./scripts/job-agent-tool get_profile_schema",
          "./scripts/job-agent-tool get_candidate_profile",
          "./scripts/job-agent-tool save_candidate_profile profile_data:=@data/.work/perfil.json",
        ],
      };
    }

    case "answer_questions": {
      const focusQuestion = req.questionText?.trim();
      const count = req.pendingCount ?? 0;
      return {
        title: "Responder perguntas abertas (Q&A)",
        subtitle: focusQuestion
          ? "Pergunta selecionada + fila pendente"
          : `${count > 0 ? `${count} pergunta(s) pendente(s)` : "Central de perguntas ATS"}`,
        prompt: [
          "Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para me ajudar a responder perguntas pendentes de formulários ATS.",
          "",
          "1. Leia get_candidate_profile e list_form_questions status=PENDING.",
          ...(focusQuestion
            ? [
                `2. Comece por esta pergunta${req.questionId ? ` (question_id: ${req.questionId})` : ""}: "${focusQuestion}".`,
                "3. Proponha respostas objetivas e verdadeiras baseadas apenas no meu perfil. Para qualquer ponto subjetivo ou ausente no perfil, me pergunte antes de salvar.",
                "4. Após minha aprovação, salve cada resposta com save_form_question_answer.",
              ]
            : [
                "2. Para cada pergunta pendente, proponha uma resposta objetiva e verdadeira baseada apenas no meu perfil (ou me pergunte se faltar informação).",
                "3. Após minha aprovação, salve as respostas com save_form_question_answer.",
              ]),
        ].join("\n"),
        note: "As respostas salvas ficam disponíveis na aba Perguntas / Q&A para consulta e reutilização.",
        cliCommands: [
          "./scripts/job-agent-tool get_candidate_profile",
          "./scripts/job-agent-tool list_form_questions status=PENDING",
        ],
      };
    }

    case "apply_assist": {
      const target = jobLabel ? `${jobLabel} (job_id: ${jobId})` : `job_id ${jobId}`;
      const reasonLine = req.hitlReason?.trim()
        ? `Motivo registrado no HITL: ${req.hitlReason.trim()}`
        : "";
      const urlLine = req.hitlUrl?.trim() ? `URL do formulário: ${req.hitlUrl.trim()}` : "";
      return {
        title: "Assistência de candidatura & Revisão HITL",
        subtitle: jobLabel || `Vaga ${jobId.slice(0, 12)}`,
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para me auxiliar na candidatura da vaga ${target}.`,
          ...(reasonLine ? ["", reasonLine] : []),
          ...(urlLine ? [urlLine] : []),
          "",
          `1. Leia get_job job_id=${jobId}, get_tailored_resume job_id=${jobId}, get_candidate_profile e list_form_questions status=ANSWERED.`,
          "2. Prepare as respostas prontas para os campos do formulário (baseadas apenas em fatos reais do perfil e do CV adaptado) e verifique se o PDF está pronto.",
          `3. Assim que eu confirmar o envio no navegador, atualize o status com mark_job_status job_id=${jobId} status=APPLIED.`,
        ].join("\n"),
        note: "No Modo Coding Agent, o navegador não chama APIs externas de LLM. Se quiser usar o agente autônomo browser-use, alterne para OpenRouter em Configurações.",
        cliCommands: [
          `./scripts/job-agent-tool get_job job_id=${jobId}`,
          `./scripts/job-agent-tool get_tailored_resume job_id=${jobId}`,
          `./scripts/job-agent-tool mark_job_status job_id=${jobId} status=APPLIED`,
        ],
      };
    }

    case "pipeline_agent":
    default: {
      const stepsList = (req.steps && req.steps.length > 0
        ? req.steps
        : ["ingest", "fetch-jd", "triage", "build-cv"]
      ).join(" → ");
      const limit = req.maxJobs && req.maxJobs > 0 ? req.maxJobs : 10;
      const singleJobLine = jobId
        ? `Foque especificamente na vaga job_id=${jobId}${jobLabel ? ` (${jobLabel})` : ""}.`
        : `Processe um lote de até ${limit} vagas.`;
      return {
        title: "Executar fluxo no Modo Coding Agent",
        subtitle: `Etapas: ${stepsList}`,
        prompt: [
          `Use a skill job-agent (ou ./scripts/job-agent-tool / MCP job-agent-mcp) para conduzir a sequência: ${stepsList}.`,
          singleJobLine,
          "",
          "1. Comece com get_agent_status para ver quantas vagas estão em cada status.",
          "2. Para etapas determinísticas incluídas (ingest / fetch-jd), execute trigger_pipeline_step.",
          "3. Para triage: avalie as vagas JD_FETCHED contra get_candidate_profile e persista com save_triage_result.",
          "4. Para build-cv: adapte o Master CV (get_master_resume) para as vagas TRIAGED_IN, salve e gere PDF com save_tailored_resume e refine com verify_tailored_resume.",
          "5. Ao terminar, me apresente um relatório consolidado com resultados, scores e eventuais pendências HITL.",
        ].join("\n"),
        note: "Dica: se quiser rodar apenas Ingestão Gmail ou Coleta de JD aqui no app, desmarque as etapas de IA no Dashboard — etapas determinísticas rodam localmente sem LLM.",
        cliCommands: [
          "./scripts/job-agent-tool get_agent_status",
          `./scripts/job-agent-tool trigger_pipeline_step step=ingest limit:=${limit}`,
          `./scripts/job-agent-tool trigger_pipeline_step step=fetch-jd limit:=${limit}`,
          `./scripts/job-agent-tool list_jobs status=JD_FETCHED limit:=${limit}`,
        ],
      };
    }
  }
}

export const MCP_CONFIG_SNIPPET = JSON.stringify(
  {
    mcpServers: {
      "job-agent": {
        command: "uv",
        args: ["run", "--directory", "/caminho/para/job-agent", "main.py", "mcp"],
      },
    },
  },
  null,
  2,
);

export const CLI_QUICKSTART_COMMANDS = `# Ver todas as 26 ferramentas determinísticas
./scripts/job-agent-tool --help

# Diagnóstico geral do pipeline, perfil e Master CVs
./scripts/job-agent-tool get_agent_status

# Ingestão de e-mails e coleta de JDs (determinístico, sem LLM)
./scripts/job-agent-tool trigger_pipeline_step step=ingest limit:=20
./scripts/job-agent-tool trigger_pipeline_step step=fetch-jd limit:=10`;

export const AGENT_PROMPT_EXAMPLES: ReadonlyArray<AgentPromptExample> = [
  {
    id: "status",
    category: "Diagnóstico",
    title: "Resumo do estado atual",
    description: "Inspeciona perfil, Master CVs, fila de vagas e perguntas Q&A pendentes.",
    prompt:
      "Use a skill job-agent e rode get_agent_status para me dar um panorama completo do meu pipeline, Master CVs, vagas pendentes e próximos passos recomendados.",
  },
  {
    id: "triage",
    category: "Triagem",
    title: "Triar vagas pendentes (JD_FETCHED)",
    description: "Avalia novas vagas contra data/perfil.json respeitando regras de senioridade e stack.",
    prompt: buildAgentPrompt({ task: "triage_batch", maxJobs: 15 }).prompt,
  },
  {
    id: "tailor",
    category: "Currículos",
    title: "Adaptar currículos aprovados + gerar PDF",
    description: "Gera currículos sob medida com validação anti-alucinação, ATS Score e PDF Typst.",
    prompt: buildAgentPrompt({ task: "tailor_batch", maxJobs: 5 }).prompt,
  },
  {
    id: "master",
    category: "Master CV",
    title: "Criar/extrair Currículo Master PT-BR",
    description: "Converte seu PDF/DOCX/texto carregado no JSON estruturado do slot PT-BR.",
    prompt: buildAgentPrompt({ task: "extract_master", slot: "pt" }).prompt,
  },
  {
    id: "profile",
    category: "Perfil",
    title: "Montar data/perfil.json com entrevista",
    description: "Lê seus Master CVs, pergunta lacunas sensíveis e valida contra CandidateProfile v2.",
    prompt: buildAgentPrompt({ task: "generate_profile" }).prompt,
  },
  {
    id: "qa",
    category: "Q&A",
    title: "Responder perguntas abertas de formulários",
    description: "Sugere respostas baseadas no perfil e salva na memória Q&A após sua confirmação.",
    prompt: buildAgentPrompt({ task: "answer_questions" }).prompt,
  },
];
