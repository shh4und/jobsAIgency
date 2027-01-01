import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  FileText,
  Paperclip,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { ApiError, api } from "@/lib/api";
import type { AgentPromptRequest } from "@/lib/agentPrompts";
import type {
  ExtractProfileResponse,
  MasterResumeSlot,
  MasterResumeSlotId,
  RecommendedModelPreset,
} from "@/lib/types";

const MAX_CONTEXT_DOCS = 2;
const MAX_FILE_BYTES = 5 * 1024 * 1024;
const MAX_CONTEXT_TEXT_CHARS = 30_000;
const ACCEPTED_EXTENSIONS = ".pdf,.docx,.txt,.md";

const CONTEXT_CHIPS: ReadonlyArray<{ label: string; snippet: string }> = [
  {
    label: "Pretensão CLT/PJ",
    snippet: "Pretensão salarial CLT: mínimo R$ ... / alvo R$ ... (mensal). Aceito PJ: ...",
  },
  {
    label: "Modelo & Localização",
    snippet: "CEP: ... | Cidade/UF: ... | Modelo: remoto/híbrido | Aviso prévio: ... dias.",
  },
  {
    label: "Restrições (Anti-alucinação)",
    snippet: "Nunca declarar experiência profissional com: ...",
  },
  {
    label: "Diversidade / PcD",
    snippet: "PcD: Não (ou Sim — tipo ...).",
  },
];

type PrimarySourceMode = "master" | "standalone_file" | "standalone_text";

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatEstimatedCost(cost: number | null): string {
  if (cost === null || cost === undefined) return "variável";
  if (cost < 0.01) return `~$${cost.toFixed(3)}`;
  return `~$${cost.toFixed(2)}`;
}

export function ProfileAiGeneratorPanel({
  hasExistingProfile,
  onDraftGenerated,
  onClose,
  inModal = false,
  agentMode = false,
  onOpenAgentPrompt,
}: {
  hasExistingProfile: boolean;
  onDraftGenerated: (result: ExtractProfileResponse) => void;
  onClose?: () => void;
  inModal?: boolean;
  agentMode?: boolean;
  onOpenAgentPrompt?: (request: AgentPromptRequest) => void;
}) {
  const [loadingOptions, setLoadingOptions] = useState<boolean>(true);
  const [masterSlots, setMasterSlots] = useState<MasterResumeSlot[]>([]);
  const [recommendedModels, setRecommendedModels] = useState<
    RecommendedModelPreset[]
  >([]);
  const [selectedModel, setSelectedModel] = useState<string>("");
  const [customModel, setCustomModel] = useState<string>("");

  const [sourceMode, setSourceMode] = useState<PrimarySourceMode>("master");
  const [selectedSlot, setSelectedSlot] = useState<MasterResumeSlotId>("pt");
  const [standaloneFile, setStandaloneFile] = useState<File | null>(null);
  const [standaloneText, setStandaloneText] = useState<string>("");

  const [contextFiles, setContextFiles] = useState<File[]>([]);
  const [contextText, setContextText] = useState<string>("");

  const [extracting, setExtracting] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const standaloneInputRef = useRef<HTMLInputElement | null>(null);
  const contextInputRef = useRef<HTMLInputElement | null>(null);

  const populatedSlots = useMemo(
    () => masterSlots.filter((s) => s.status !== "empty"),
    [masterSlots],
  );

  useEffect(() => {
    const controller = new AbortController();
    setLoadingOptions(true);

    const loadMaster =
      typeof api.listMasterResumes === "function"
        ? api.listMasterResumes(controller.signal).catch(() => null)
        : Promise.resolve(null);
    const loadModels =
      typeof api.getRecommendedModels === "function"
        ? api
            .getRecommendedModels("profile_extraction", controller.signal)
            .catch(() => null)
        : Promise.resolve(null);

    Promise.all([loadMaster, loadModels])
      .then(([masterRes, modelsRes]) => {
        if (controller.signal.aborted) return;

        if (masterRes?.slots) {
          setMasterSlots(masterRes.slots);
          const ptSlot = masterRes.slots.find(
            (s) => s.slot === "pt" && s.status !== "empty",
          );
          const enSlot = masterRes.slots.find(
            (s) => s.slot === "en" && s.status !== "empty",
          );
          if (ptSlot) {
            setSelectedSlot("pt");
            setSourceMode("master");
          } else if (enSlot) {
            setSelectedSlot("en");
            setSourceMode("master");
          } else {
            setSourceMode("standalone_file");
          }
        } else {
          setSourceMode("standalone_file");
        }

        if (modelsRes?.models && modelsRes.models.length > 0) {
          setRecommendedModels(modelsRes.models);
          setSelectedModel(
            modelsRes.default_model || modelsRes.models[0].model,
          );
        } else {
          setSelectedModel("anthropic/claude-haiku-5.5");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingOptions(false);
        }
      });

    return () => controller.abort();
  }, []);

  const handleSelectStandaloneFile = (files: FileList | null) => {
    setErrorMessage(null);
    const file = files?.[0];
    if (!file) return;
    if (file.size > MAX_FILE_BYTES) {
      setErrorMessage(
        `O arquivo "${file.name}" excede o limite de 5 MB (${formatFileSize(file.size)}).`,
      );
      return;
    }
    setStandaloneFile(file);
  };

  const handleAddContextFiles = (files: FileList | null) => {
    setErrorMessage(null);
    if (!files || files.length === 0) return;

    const incoming = Array.from(files);
    const next = [...contextFiles];
    for (const file of incoming) {
      if (next.length >= MAX_CONTEXT_DOCS) {
        setErrorMessage(
          `Limite máximo de ${MAX_CONTEXT_DOCS} documentos complementares atingido.`,
        );
        break;
      }
      if (file.size > MAX_FILE_BYTES) {
        setErrorMessage(
          `O documento "${file.name}" excede o limite de 5 MB (${formatFileSize(file.size)}).`,
        );
        continue;
      }
      const alreadyAdded = next.some(
        (existing) =>
          existing.name === file.name && existing.size === file.size,
      );
      if (!alreadyAdded) {
        next.push(file);
      }
    }
    setContextFiles(next);
    if (contextInputRef.current) {
      contextInputRef.current.value = "";
    }
  };

  const handleRemoveContextFile = (idx: number) => {
    setContextFiles((prev) => prev.filter((_, i) => i !== idx));
    setErrorMessage(null);
  };

  const handleAppendChip = (snippet: string) => {
    setContextText((prev) => {
      const trimmed = prev.trim();
      return trimmed ? `${trimmed}\n${snippet}` : snippet;
    });
  };

  const effectiveModel = customModel.trim() || selectedModel.trim();

  const canSubmit = useMemo(() => {
    if (extracting) return false;
    if (sourceMode === "master") {
      return populatedSlots.some((s) => s.slot === selectedSlot);
    }
    if (sourceMode === "standalone_file") {
      return (
        Boolean(standaloneFile) ||
        contextFiles.length > 0 ||
        contextText.trim().length >= 30
      );
    }
    return (
      standaloneText.trim().length >= 30 ||
      contextFiles.length > 0 ||
      contextText.trim().length >= 30
    );
  }, [
    extracting,
    sourceMode,
    populatedSlots,
    selectedSlot,
    standaloneFile,
    standaloneText,
    contextFiles.length,
    contextText,
  ]);

  const handleGenerate = async () => {
    if (agentMode && onOpenAgentPrompt) {
      onClose?.();
      onOpenAgentPrompt({
        task: "generate_profile",
        slot: sourceMode === "master" ? selectedSlot : undefined,
        contextText: contextText.trim() || standaloneText.trim() || null,
      });
      return;
    }
    setErrorMessage(null);
    if (contextFiles.length > MAX_CONTEXT_DOCS) {
      setErrorMessage(
        `É permitido anexar no máximo ${MAX_CONTEXT_DOCS} documentos complementares.`,
      );
      return;
    }
    if (contextText.length > MAX_CONTEXT_TEXT_CHARS) {
      setErrorMessage(
        `O texto de contexto excede o limite de ${MAX_CONTEXT_TEXT_CHARS.toLocaleString("pt-BR")} caracteres.`,
      );
      return;
    }

    setExtracting(true);
    try {
      const result = await api.extractOnboardingProfile({
        master_slot: sourceMode === "master" ? selectedSlot : null,
        resume_file: sourceMode === "standalone_file" ? standaloneFile : null,
        resume_text: sourceMode === "standalone_text" ? standaloneText : null,
        context_files: contextFiles,
        context_text: contextText,
        model: effectiveModel || null,
      });
      onDraftGenerated(result);
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMessage(err.message);
      } else if (err instanceof Error) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage("Falha inesperada ao gerar rascunho de perfil.");
      }
    } finally {
      setExtracting(false);
    }
  };

  return (
    <section
      aria-label="Gerar perfil com IA"
      className={
        inModal
          ? "space-y-5 p-5"
          : "space-y-5 rounded-[var(--radius-card)] border border-accent/40 bg-surface-1 p-5"
      }
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-hairline pb-3.5">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-accent" />
            <h3 className="text-sm font-semibold text-ink-primary">
              Gerar Perfil com IA (Currículo Master + Contexto Adicional)
            </h3>
          </div>
          <p className="text-xs text-ink-muted">
            Usa <strong>1 único Currículo Master</strong> (sem duplicar versões
            PT-BR/EN) + até <strong>2 documentos complementares</strong> e/ou{" "}
            <strong>texto livre</strong>. Nada é salvo automaticamente antes da
            sua revisão obrigatória.
          </p>
        </div>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Fechar gerador de perfil"
            className="rounded-[var(--radius-control)] border border-hairline bg-canvas p-1.5 text-ink-muted transition hover:border-hairline-strong hover:text-ink-primary"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {hasExistingProfile && (
        <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/10 px-3 py-2 text-xs text-ink-secondary">
          <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-warn" />
          <span>
            Já existe um <code>data/perfil.json</code> salvo. O rascunho gerado
            só substituirá o arquivo atual após sua confirmação explícita — e um{" "}
            <strong>backup automático</strong> será criado em{" "}
            <code>data/backups/</code>.
          </span>
        </div>
      )}

      {errorMessage && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-warn/50 bg-status-warn/12 px-3 py-2.5 text-xs text-status-warn"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{errorMessage}</span>
        </div>
      )}

      {/* 1. Fonte Principal: 1 Currículo Base */}
      <div className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-semibold uppercase tracking-wider text-ink-primary">
            1. Currículo Base (Fonte Principal)
          </span>
          <div className="inline-flex rounded-[var(--radius-control)] border border-hairline bg-canvas p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setSourceMode("master")}
              className={`rounded-[var(--radius-control)] px-2.5 py-1 font-medium transition ${
                sourceMode === "master"
                  ? "bg-surface-2 text-ink-primary"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              Currículo Master
            </button>
            <button
              type="button"
              onClick={() => setSourceMode("standalone_file")}
              className={`rounded-[var(--radius-control)] px-2.5 py-1 font-medium transition ${
                sourceMode === "standalone_file"
                  ? "bg-surface-2 text-ink-primary"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              Upload avulso
            </button>
            <button
              type="button"
              onClick={() => setSourceMode("standalone_text")}
              className={`rounded-[var(--radius-control)] px-2.5 py-1 font-medium transition ${
                sourceMode === "standalone_text"
                  ? "bg-surface-2 text-ink-primary"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              Colar CV
            </button>
          </div>
        </div>

        {loadingOptions ? (
          <div className="h-16 animate-pulse rounded-[var(--radius-control)] border border-hairline bg-canvas" />
        ) : sourceMode === "master" ? (
          populatedSlots.length === 0 ? (
            <div className="rounded-[var(--radius-control)] border border-dashed border-hairline-strong bg-canvas p-3.5 text-xs text-ink-secondary">
              Nenhum Currículo Master cadastrado ainda em{" "}
              <strong>Currículos Master</strong>. Você pode cadastrar lá
              primeiro ou usar as abas <strong>Upload avulso</strong> /{" "}
              <strong>Colar CV</strong> acima sem sobrescrever os slots Master.
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {masterSlots.map((slot) => {
                const isEmpty = slot.status === "empty";
                const isSelected = !isEmpty && selectedSlot === slot.slot;
                return (
                  <button
                    key={slot.slot}
                    type="button"
                    disabled={isEmpty}
                    onClick={() => setSelectedSlot(slot.slot)}
                    className={`flex items-start justify-between gap-2 rounded-[var(--radius-control)] border p-3 text-left transition disabled:cursor-not-allowed disabled:opacity-45 ${
                      isSelected
                        ? "border-accent bg-accent-subtle/50 text-ink-primary"
                        : "border-hairline bg-canvas text-ink-secondary hover:border-hairline-strong"
                    }`}
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-ink-primary">
                        <FileText className="h-3.5 w-3.5 shrink-0 text-accent" />
                        <span>{slot.label}</span>
                      </div>
                      <p className="truncate text-[0.6875rem] text-ink-muted">
                        {isEmpty
                          ? "Slot vazio"
                          : slot.source_filename ||
                            slot.title ||
                            "Currículo carregado"}
                      </p>
                    </div>
                    {isSelected && (
                      <CheckCircle2 className="h-4 w-4 shrink-0 text-accent" />
                    )}
                  </button>
                );
              })}
            </div>
          )
        ) : sourceMode === "standalone_file" ? (
          <div className="rounded-[var(--radius-control)] border border-dashed border-hairline-strong bg-canvas p-3.5">
            <input
              ref={standaloneInputRef}
              type="file"
              accept={ACCEPTED_EXTENSIONS}
              aria-label="Selecionar arquivo de currículo avulso"
              onChange={(e) => handleSelectStandaloneFile(e.target.files)}
              className="hidden"
            />
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="text-xs text-ink-secondary">
                {standaloneFile ? (
                  <span className="inline-flex items-center gap-1.5 font-medium text-ink-primary">
                    <FileText className="h-3.5 w-3.5 text-accent" />
                    {standaloneFile.name} ({formatFileSize(standaloneFile.size)}
                    )
                  </span>
                ) : (
                  <span>
                    Envie 1 currículo (<code>.pdf</code>, <code>.docx</code>,{" "}
                    <code>.txt</code> ou <code>.md</code> — máx. 5 MB) sem
                    alterar seus Master CVs.
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                {standaloneFile && (
                  <button
                    type="button"
                    onClick={() => setStandaloneFile(null)}
                    className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline px-2 py-1 text-xs text-ink-muted hover:text-ink-primary"
                  >
                    <Trash2 className="h-3 w-3" />
                    <span>Remover</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => standaloneInputRef.current?.click()}
                  className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition hover:bg-surface-3"
                >
                  <Upload className="h-3.5 w-3.5" />
                  <span>
                    {standaloneFile ? "Trocar currículo" : "Selecionar arquivo"}
                  </span>
                </button>
              </div>
            </div>
          </div>
        ) : (
          <textarea
            aria-label="Conteúdo do currículo avulso"
            rows={5}
            value={standaloneText}
            onChange={(e) => setStandaloneText(e.target.value)}
            placeholder="Cole aqui o texto ou Markdown do seu currículo..."
            className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas p-3 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
          />
        )}
      </div>

      {/* 2. Contexto Adicional Opcional (até 2 docs + texto livre) */}
      <div className="space-y-3 border-t border-hairline pt-4">
        <div>
          <span className="text-xs font-semibold uppercase tracking-wider text-ink-primary">
            2. Contexto Adicional (Opcional — até 2 documentos + texto livre)
          </span>
          <p className="mt-0.5 text-xs text-ink-muted">
            Adicione informações que normalmente não estão no currículo (ex.:
            pretensão salarial, CEP, modelo de trabalho, disponibilidade, export
            do LinkedIn, restrições ou detalhes extras de projetos).
          </p>
        </div>

        {/* Upload até 2 docs complementares */}
        <div className="rounded-[var(--radius-control)] border border-hairline bg-canvas p-3 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs text-ink-secondary">
              <Paperclip className="h-3.5 w-3.5 text-accent" />
              <span className="font-medium text-ink-primary">
                Documentos complementares
              </span>
              <span className="font-mono text-[0.6875rem] text-ink-muted">
                ({contextFiles.length}/{MAX_CONTEXT_DOCS} · máx. 5 MB cada)
              </span>
            </div>
            <div>
              <input
                ref={contextInputRef}
                type="file"
                multiple
                accept={ACCEPTED_EXTENSIONS}
                aria-label="Anexar documentos complementares"
                onChange={(e) => handleAddContextFiles(e.target.files)}
                className="hidden"
              />
              <button
                type="button"
                disabled={contextFiles.length >= MAX_CONTEXT_DOCS}
                onClick={() => contextInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-45"
              >
                <Upload className="h-3 w-3" />
                <span>Anexar documento</span>
              </button>
            </div>
          </div>

          {contextFiles.length > 0 && (
            <ul className="space-y-1.5">
              {contextFiles.map((file, idx) => (
                <li
                  key={`${file.name}-${file.size}-${idx}`}
                  className="flex items-center justify-between gap-2 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs"
                >
                  <span className="truncate text-ink-primary">
                    {file.name}{" "}
                    <span className="font-mono text-[0.6875rem] text-ink-muted">
                      ({formatFileSize(file.size)})
                    </span>
                  </span>
                  <button
                    type="button"
                    aria-label={`Remover anexo ${file.name}`}
                    onClick={() => handleRemoveContextFile(idx)}
                    className="rounded p-1 text-ink-muted hover:text-status-warn"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Texto livre digitado ou colado */}
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label
              htmlFor="profile-ai-context-text"
              className="text-xs font-medium text-ink-secondary"
            >
              Texto adicional (digitar ou colar contexto)
            </label>
            <span className="font-mono text-[0.6875rem] text-ink-muted">
              {contextText.length.toLocaleString("pt-BR")} /{" "}
              {MAX_CONTEXT_TEXT_CHARS.toLocaleString("pt-BR")}
            </span>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {CONTEXT_CHIPS.map((chip) => (
              <button
                key={chip.label}
                type="button"
                onClick={() => handleAppendChip(chip.snippet)}
                className="rounded-full border border-hairline bg-canvas px-2.5 py-0.5 text-[0.6875rem] text-ink-secondary transition hover:border-accent/50 hover:text-ink-primary"
              >
                + {chip.label}
              </button>
            ))}
          </div>

          <textarea
            id="profile-ai-context-text"
            rows={4}
            value={contextText}
            onChange={(e) => setContextText(e.target.value)}
            placeholder="Ex.: CEP 01310-100, pretensão CLT R$ 11.000–13.500 (aceito PJ R$ 15.000), remoto ou híbrido em SP, aviso prévio 30 dias, nunca declarar Java/C#, não sou PcD..."
            className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas p-3 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
          />
        </div>
      </div>

      {/* 3. Escolha da LLM */}
      <div className="space-y-2.5 border-t border-hairline pt-4">
        <span className="block text-xs font-semibold uppercase tracking-wider text-ink-primary">
          3. Modelo de LLM (OpenRouter)
        </span>

        {recommendedModels.length > 0 && (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {recommendedModels.map((preset) => {
              const active =
                !customModel.trim() && selectedModel === preset.model;
              return (
                <button
                  key={`${preset.id}-${preset.model}`}
                  type="button"
                  onClick={() => {
                    setSelectedModel(preset.model);
                    setCustomModel("");
                  }}
                  className={`flex flex-col justify-between rounded-[var(--radius-control)] border p-2.5 text-left transition ${
                    active
                      ? "border-accent bg-accent-subtle/50"
                      : "border-hairline bg-canvas hover:border-hairline-strong"
                  }`}
                >
                  <div className="space-y-1">
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="text-xs font-semibold text-ink-primary">
                        {preset.label}
                      </span>
                      <span className="font-mono text-[0.6875rem] text-ink-muted">
                        {formatEstimatedCost(preset.estimated_cost_usd)}
                      </span>
                    </div>
                    <p className="font-mono text-[0.6875rem] text-accent">
                      {preset.model}
                    </p>
                    <p className="text-[0.6875rem] leading-snug text-ink-muted">
                      {preset.description}
                    </p>
                  </div>
                </button>
              );
            })}
          </div>
        )}

        <div className="max-w-md">
          <label
            htmlFor="profile-ai-custom-model"
            className="block text-[0.6875rem] font-medium text-ink-secondary"
          >
            Ou informe um modelo OpenRouter personalizado (opcional)
          </label>
          <input
            id="profile-ai-custom-model"
            type="text"
            value={customModel}
            onChange={(e) => setCustomModel(e.target.value)}
            placeholder="ex.: openai/gpt-4.1"
            className="mt-1 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 font-mono text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
          />
        </div>
      </div>

      {/* Action Footer */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-hairline pt-3.5">
        <p className="text-[0.6875rem] text-ink-muted">
          Política anti-alucinação ativa: dados ausentes ficam vazios para
          preenchimento na revisão obrigatória.
        </p>
        <button
          type="button"
          disabled={!canSubmit}
          onClick={() => void handleGenerate()}
          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-4 py-2 text-xs font-semibold text-canvas transition hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-45"
        >
          {extracting ? (
            <RefreshCw className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Sparkles className="h-3.5 w-3.5" />
          )}
          <span>
            {extracting
              ? "Extraindo rascunho de perfil..."
              : "Gerar rascunho de perfil com IA"}
          </span>
        </button>
      </div>
    </section>
  );
}
