import {
  AlertCircle,
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  Download,
  Eye,
  EyeOff,
  FileText,
  FolderOpen,
  GripVertical,
  Loader2,
  Palette,
  Plus,
  RefreshCw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  Wand2,
  X,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { ApiError, api } from "../lib/api";
import type { AgentPromptRequest } from "../lib/agentPrompts";
import { pushNotification } from "../lib/notifications";
import {
  isTauri,
  renderResumePdfTypst,
  revealInFileManager,
  savePdfFile,
} from "../lib/tauri";
import type {
  MasterResumeExtractResponse,
  MasterResumeSlot,
  MasterResumeSlotId,
  RecommendedModelPreset,
  ResumeAccentColor,
  ResumeCustomSection,
  ResumeDataModel,
  ResumeDescriptionStyle,
  ResumeEducationItem,
  ResumeExperienceItem,
  ResumeFontFamily,
  ResumeLinkStyle,
  ResumeListStyleMode,
  ResumeProjectItem,
  ResumeSectionMeta,
  ResumeTemplateSettings,
  TemplatePreset,
} from "../lib/types";
import {
  CUSTOM_MODEL_OPTION,
  DEFAULT_EXTRACTION_MODELS,
  ExtractionModelPicker,
  resolveSelectedModel,
} from "./ExtractionModelPicker";
import { PdfViewer } from "./PdfViewer";
import { Select } from "./Select";

type EditorLeftTab = "visual" | "template";

export const FALLBACK_DEFAULT_TEMPLATE_SETTINGS: ResumeTemplateSettings = {
  template: "swiss-single",
  pageSize: "A4",
  margins: { top: 10, bottom: 10, left: 10, right: 10 },
  spacing: { section: 3, item: 2, lineHeight: 3 },
  fontSize: {
    base: 2,
    headerScale: 3,
    headerFont: "serif",
    bodyFont: "sans-serif",
  },
  compactMode: false,
  showContactIcons: true,
  accentColor: "neutral",
  linkStyle: "url",
  listStyle: {
    skills: "pills",
    languages: "pills",
    certifications: "pills",
    awards: "pills",
  },
  photoSide: "right",
};

export const FALLBACK_TEMPLATE_PRESETS: TemplatePreset[] = [
  {
    id: "default",
    label: "Padrão",
    description: "",
    is_default: true,
    settings: {
      ...FALLBACK_DEFAULT_TEMPLATE_SETTINGS,
    },
  },
  {
    id: "classic_swiss",
    label: "Clássico Suíço",
    description: "",
    is_default: false,
    settings: {
      ...FALLBACK_DEFAULT_TEMPLATE_SETTINGS,
      margins: { top: 14, bottom: 14, left: 14, right: 14 },
      spacing: { section: 4, item: 3, lineHeight: 4 },
      fontSize: {
        base: 3,
        headerScale: 4,
        headerFont: "serif",
        bodyFont: "serif",
      },
      compactMode: false,
      showContactIcons: false,
      accentColor: "neutral",
      linkStyle: "text",
      listStyle: {
        skills: "comma",
        languages: "comma",
        certifications: "comma",
        awards: "comma",
      },
    },
  },
  {
    id: "modern_sans",
    label: "Moderno Sans",
    description: "",
    is_default: false,
    settings: {
      ...FALLBACK_DEFAULT_TEMPLATE_SETTINGS,
      margins: { top: 10, bottom: 10, left: 10, right: 10 },
      spacing: { section: 3, item: 2, lineHeight: 3 },
      fontSize: {
        base: 2,
        headerScale: 3,
        headerFont: "sans-serif",
        bodyFont: "sans-serif",
      },
      compactMode: false,
      showContactIcons: true,
      accentColor: "green",
      linkStyle: "url",
      listStyle: {
        skills: "pills",
        languages: "pills",
        certifications: "pills",
        awards: "pills",
      },
    },
  },
];

function defaultSectionMetaForSlot(slot: MasterResumeSlotId): ResumeSectionMeta[] {
  const pt = slot === "pt";
  return [
    {
      id: "personalInfo",
      key: "personalInfo",
      displayName: pt ? "Informações Pessoais" : "Personal Info",
      sectionType: "personalInfo",
      isDefault: true,
      isVisible: true,
      order: 0,
    },
    {
      id: "summary",
      key: "summary",
      displayName: pt ? "Resumo" : "Summary",
      sectionType: "text",
      isDefault: true,
      isVisible: true,
      order: 1,
    },
    {
      id: "workExperience",
      key: "workExperience",
      displayName: pt ? "Experiência" : "Experience",
      sectionType: "itemList",
      isDefault: true,
      isVisible: true,
      order: 2,
    },
    {
      id: "education",
      key: "education",
      displayName: pt ? "Formação" : "Education",
      sectionType: "itemList",
      isDefault: true,
      isVisible: true,
      order: 3,
    },
    {
      id: "personalProjects",
      key: "personalProjects",
      displayName: pt ? "Projetos" : "Projects",
      sectionType: "itemList",
      isDefault: true,
      isVisible: true,
      order: 4,
    },
    {
      id: "additional",
      key: "additional",
      displayName: pt ? "Habilidades e Prêmios" : "Skills & Awards",
      sectionType: "stringList",
      isDefault: true,
      isVisible: true,
      order: 5,
    },
  ];
}

function asString(v: unknown): string {
  return typeof v === "string" ? v : "";
}

function asOptString(v: unknown): string | null {
  return typeof v === "string" && v.trim() ? v : null;
}

function asStringArray(v: unknown): string[] {
  if (!Array.isArray(v)) return [];
  return v.filter((item): item is string => typeof item === "string");
}

function alignStyles(
  desc: string[],
  styles: unknown,
): ResumeDescriptionStyle[] {
  const arr = Array.isArray(styles) ? styles : [];
  return desc.map((_, i) => (arr[i] === "plain" ? "plain" : "bullet"));
}

function coerceResumeData(
  raw: Record<string, unknown> | null | undefined,
  slot: MasterResumeSlotId,
): ResumeDataModel {
  const obj = raw && typeof raw === "object" ? raw : {};
  const pi =
    obj.personalInfo && typeof obj.personalInfo === "object"
      ? (obj.personalInfo as Record<string, unknown>)
      : {};
  const add =
    obj.additional && typeof obj.additional === "object"
      ? (obj.additional as Record<string, unknown>)
      : {};

  const workExperience: ResumeExperienceItem[] = Array.isArray(obj.workExperience)
    ? obj.workExperience.map((item, idx) => {
        const rec = (item && typeof item === "object"
          ? item
          : {}) as Record<string, unknown>;
        const desc = asStringArray(rec.description);
        return {
          id: typeof rec.id === "number" && rec.id > 0 ? rec.id : idx + 1,
          title: asString(rec.title),
          company: asString(rec.company),
          location: asOptString(rec.location),
          years: asString(rec.years),
          description: desc,
          descriptionStyles: alignStyles(desc, rec.descriptionStyles),
          condensed: Boolean(rec.condensed),
        };
      })
    : [];

  const education: ResumeEducationItem[] = Array.isArray(obj.education)
    ? obj.education.map((item, idx) => {
        const rec = (item && typeof item === "object"
          ? item
          : {}) as Record<string, unknown>;
        return {
          id: typeof rec.id === "number" && rec.id > 0 ? rec.id : idx + 1,
          institution: asString(rec.institution),
          degree: asString(rec.degree),
          years: asString(rec.years),
          description: asOptString(rec.description),
        };
      })
    : [];

  const personalProjects: ResumeProjectItem[] = Array.isArray(
    obj.personalProjects,
  )
    ? obj.personalProjects.map((item, idx) => {
        const rec = (item && typeof item === "object"
          ? item
          : {}) as Record<string, unknown>;
        const desc = asStringArray(rec.description);
        return {
          id: typeof rec.id === "number" && rec.id > 0 ? rec.id : idx + 1,
          name: asString(rec.name),
          role: asString(rec.role),
          years: asString(rec.years),
          github: asOptString(rec.github),
          website: asOptString(rec.website),
          description: desc,
          descriptionStyles: alignStyles(desc, rec.descriptionStyles),
        };
      })
    : [];

  const customSections: Record<string, ResumeCustomSection> =
    obj.customSections && typeof obj.customSections === "object"
      ? (obj.customSections as Record<string, ResumeCustomSection>)
      : {};

  const fallbackMeta = defaultSectionMetaForSlot(slot);
  const rawMeta = Array.isArray(obj.sectionMeta) ? obj.sectionMeta : [];
  const sectionMeta: ResumeSectionMeta[] =
    rawMeta.length > 0
      ? rawMeta.map((m, idx) => {
          const rec = (m && typeof m === "object"
            ? m
            : {}) as Record<string, unknown>;
          const key = asString(rec.key) || asString(rec.id) || `section_${idx}`;
          const matchDefault = fallbackMeta.find((d) => d.key === key);
          return {
            id: asString(rec.id) || key,
            key,
            displayName:
              asString(rec.displayName) || matchDefault?.displayName || key,
            sectionType:
              (rec.sectionType as ResumeSectionMeta["sectionType"]) ||
              matchDefault?.sectionType ||
              "text",
            isDefault:
              typeof rec.isDefault === "boolean"
                ? rec.isDefault
                : Boolean(matchDefault),
            isVisible:
              typeof rec.isVisible === "boolean" ? rec.isVisible : true,
            order: typeof rec.order === "number" ? rec.order : idx,
          };
        })
      : fallbackMeta;

  // Garante que todas as seções padrão existem em sectionMeta
  const existingKeys = new Set(sectionMeta.map((s) => s.key));
  let maxOrder = sectionMeta.reduce((acc, s) => Math.max(acc, s.order), 0);
  for (const def of fallbackMeta) {
    if (!existingKeys.has(def.key)) {
      maxOrder += 1;
      sectionMeta.push({ ...def, order: def.key === "personalInfo" ? 0 : maxOrder });
    }
  }
  sectionMeta.sort((a, b) => a.order - b.order);

  return {
    personalInfo: {
      name: asString(pi.name),
      title: asString(pi.title),
      email: asString(pi.email),
      phone: asString(pi.phone),
      location: asString(pi.location),
      website: asOptString(pi.website),
      linkedin: asOptString(pi.linkedin),
      github: asOptString(pi.github),
    },
    summary: asString(obj.summary),
    workExperience,
    education,
    personalProjects,
    additional: {
      technicalSkills: asStringArray(add.technicalSkills),
      languages: asStringArray(add.languages),
      certificationsTraining: asStringArray(add.certificationsTraining),
      awards: asStringArray(add.awards),
    },
    sectionMeta,
    customSections,
  };
}

function coerceTemplateSettings(
  raw: ResumeTemplateSettings | Record<string, unknown> | null | undefined,
  fallback: ResumeTemplateSettings,
): ResumeTemplateSettings {
  if (!raw || typeof raw !== "object") {
    return structuredClone(fallback);
  }
  const obj = raw as Record<string, unknown>;
  const m = (obj.margins && typeof obj.margins === "object"
    ? obj.margins
    : {}) as Record<string, unknown>;
  const sp = (obj.spacing && typeof obj.spacing === "object"
    ? obj.spacing
    : {}) as Record<string, unknown>;
  const fs = (obj.fontSize && typeof obj.fontSize === "object"
    ? obj.fontSize
    : {}) as Record<string, unknown>;
  const ls = (obj.listStyle && typeof obj.listStyle === "object"
    ? obj.listStyle
    : {}) as Record<string, unknown>;

  const clampNum = (v: unknown, min: number, max: number, def: number) => {
    const n = Number(v);
    if (!Number.isFinite(n)) return def;
    return Math.max(min, Math.min(max, Math.round(n)));
  };

  const fontOr = (v: unknown, def: ResumeFontFamily): ResumeFontFamily =>
    v === "serif" || v === "sans-serif" || v === "mono" ? v : def;
  const accentOr = (v: unknown, def: ResumeAccentColor): ResumeAccentColor =>
    v === "blue" || v === "green" || v === "orange" || v === "red" || v === "neutral"
      ? v
      : def;
  const linkOr = (v: unknown, def: ResumeLinkStyle): ResumeLinkStyle =>
    v === "chip" || v === "url" || v === "text" ? v : def;
  const listOr = (v: unknown, def: ResumeListStyleMode): ResumeListStyleMode =>
    v === "comma" || v === "pills" ? v : def;

  return {
    template: typeof obj.template === "string" && obj.template.trim() ? obj.template : "swiss-single",
    pageSize: obj.pageSize === "LETTER" ? "LETTER" : "A4",
    margins: {
      top: clampNum(m.top, 5, 25, fallback.margins.top),
      bottom: clampNum(m.bottom, 5, 25, fallback.margins.bottom),
      left: clampNum(m.left, 5, 25, fallback.margins.left),
      right: clampNum(m.right, 5, 25, fallback.margins.right),
    },
    spacing: {
      section: clampNum(sp.section, 1, 5, fallback.spacing.section),
      item: clampNum(sp.item, 1, 5, fallback.spacing.item),
      lineHeight: clampNum(sp.lineHeight, 1, 5, fallback.spacing.lineHeight),
    },
    fontSize: {
      base: clampNum(fs.base, 1, 5, fallback.fontSize.base),
      headerScale: clampNum(fs.headerScale, 1, 5, fallback.fontSize.headerScale),
      headerFont: fontOr(fs.headerFont, fallback.fontSize.headerFont),
      bodyFont: fontOr(fs.bodyFont, fallback.fontSize.bodyFont),
    },
    compactMode:
      typeof obj.compactMode === "boolean" ? obj.compactMode : fallback.compactMode,
    showContactIcons:
      typeof obj.showContactIcons === "boolean"
        ? obj.showContactIcons
        : fallback.showContactIcons,
    accentColor: accentOr(obj.accentColor, fallback.accentColor),
    linkStyle: linkOr(obj.linkStyle, fallback.linkStyle),
    listStyle: {
      skills: listOr(ls.skills, fallback.listStyle.skills),
      languages: listOr(ls.languages, fallback.listStyle.languages),
      certifications: listOr(ls.certifications, fallback.listStyle.certifications),
      awards: listOr(ls.awards, fallback.listStyle.awards),
    },
    photoSide: obj.photoSide === "left" ? "left" : "right",
  };
}

function reorderList<T>(list: T[], fromIndex: number, toIndex: number): T[] {
  if (
    fromIndex < 0 ||
    toIndex < 0 ||
    fromIndex >= list.length ||
    toIndex >= list.length ||
    fromIndex === toIndex
  ) {
    return list;
  }
  const next = list.slice();
  const [moved] = next.splice(fromIndex, 1);
  next.splice(toIndex, 0, moved);
  return next;
}

function settingsEqual(
  a: ResumeTemplateSettings,
  b: ResumeTemplateSettings,
): boolean {
  const na = coerceTemplateSettings(a, FALLBACK_DEFAULT_TEMPLATE_SETTINGS);
  const nb = coerceTemplateSettings(b, FALLBACK_DEFAULT_TEMPLATE_SETTINGS);
  return (
    na.pageSize === nb.pageSize &&
    na.compactMode === nb.compactMode &&
    na.showContactIcons === nb.showContactIcons &&
    na.accentColor === nb.accentColor &&
    na.linkStyle === nb.linkStyle &&
    na.photoSide === nb.photoSide &&
    na.margins.top === nb.margins.top &&
    na.margins.bottom === nb.margins.bottom &&
    na.margins.left === nb.margins.left &&
    na.margins.right === nb.margins.right &&
    na.spacing.section === nb.spacing.section &&
    na.spacing.item === nb.spacing.item &&
    na.spacing.lineHeight === nb.spacing.lineHeight &&
    na.fontSize.base === nb.fontSize.base &&
    na.fontSize.headerScale === nb.fontSize.headerScale &&
    na.fontSize.headerFont === nb.fontSize.headerFont &&
    na.fontSize.bodyFont === nb.fontSize.bodyFont &&
    na.listStyle.skills === nb.listStyle.skills &&
    na.listStyle.languages === nb.listStyle.languages &&
    na.listStyle.certifications === nb.listStyle.certifications &&
    na.listStyle.awards === nb.listStyle.awards
  );
}

const ACCENT_SWATCHES: Array<{
  id: ResumeAccentColor;
  label: string;
  hex: string;
}> = [
  { id: "neutral", label: "Neutro", hex: "#1F2937" },
  { id: "blue", label: "Azul", hex: "#1D4ED8" },
  { id: "green", label: "Verde", hex: "#15803D" },
  { id: "orange", label: "Laranja", hex: "#EA580C" },
  { id: "red", label: "Vermelho", hex: "#DC2626" },
];

const FONT_SIZE_LABELS: Record<number, string> = {
  1: "11px (Extra compacto)",
  2: "12px (Padrão)",
  3: "14px (Confortável)",
  4: "15px (Amplo)",
  5: "16px (Grande)",
};

const DENSITY_LABELS: Record<number, string> = {
  1: "1 · Muito justo",
  2: "2 · Compacto",
  3: "3 · Equilibrado",
  4: "4 · Espaçado",
  5: "5 · Amplo",
};

const PRIMARY_SECTION_KEYS = new Set([
  "personalInfo",
  "summary",
  "workExperience",
]);

function buildInitialCollapsedSections(
  data: ResumeDataModel,
): Record<string, boolean> {
  const initial: Record<string, boolean> = {
    personalInfo: false,
  };
  for (const sec of data.sectionMeta) {
    if (sec.key === "personalInfo") continue;
    initial[sec.key] = !PRIMARY_SECTION_KEYS.has(sec.key);
  }
  return initial;
}

interface MasterResumeEditorProps {
  slot: MasterResumeSlot;
  templatePresets: TemplatePreset[];
  defaultTemplateSettings: ResumeTemplateSettings;
  defaultExtractionModel?: string;
  recommendedExtractionModels?: RecommendedModelPreset[];
  agentMode?: boolean;
  onOpenAgentPrompt?: (request: AgentPromptRequest) => void;
  onClose: () => void;
  onSaved: (updated: MasterResumeSlot) => Promise<void> | void;
}

export function MasterResumeEditor({
  slot,
  templatePresets,
  defaultTemplateSettings: _defaultTemplateSettings,
  defaultExtractionModel,
  recommendedExtractionModels,
  agentMode = false,
  onOpenAgentPrompt,
  onClose,
  onSaved,
}: MasterResumeEditorProps) {
  const effectiveDefaultSettings = FALLBACK_DEFAULT_TEMPLATE_SETTINGS;
  const effectiveExtractionModels =
    recommendedExtractionModels && recommendedExtractionModels.length > 0
      ? recommendedExtractionModels
      : DEFAULT_EXTRACTION_MODELS;
  const initialExtractionModel =
    defaultExtractionModel ||
    effectiveExtractionModels.find((m) => m.is_default)?.model ||
    effectiveExtractionModels[0]?.model ||
    "";
  const effectivePresets = useMemo<TemplatePreset[]>(() => {
    const defaultPreset: TemplatePreset = {
      id: "default",
      label: "Padrão",
      description: "",
      is_default: true,
      settings: { ...effectiveDefaultSettings },
    };
    const others = (
      templatePresets.length > 0 ? templatePresets : FALLBACK_TEMPLATE_PRESETS
    ).filter(
      (p) =>
        !p.is_default &&
        p.id !== "default" &&
        p.id !== "compact_one_page",
    );
    return [defaultPreset, ...others];
  }, [templatePresets, effectiveDefaultSettings]);

  const initialResumeData = useMemo(
    () => coerceResumeData(slot.structured_data, slot.slot),
    [slot.structured_data, slot.slot],
  );
  const [title, setTitle] = useState(slot.title ?? slot.label);
  const [resumeData, setResumeData] = useState<ResumeDataModel>(initialResumeData);
  const [templateSettings, setTemplateSettings] =
    useState<ResumeTemplateSettings>(() =>
      coerceTemplateSettings(slot.template_settings, effectiveDefaultSettings),
    );
  const [slotStatus, setSlotStatus] = useState(slot.status);
  const [leftTab, setLeftTab] = useState<EditorLeftTab>("visual");
  const [isDirty, setIsDirty] = useState(false);

  // Guard modal when navigating back with unsaved changes
  const [showDiscardModal, setShowDiscardModal] = useState(false);

  // Optional Re-extract modal sharing <ExtractionModelPicker />
  const [showReextractModal, setShowReextractModal] = useState(false);
  const [selectedExtractionPreset, setSelectedExtractionPreset] = useState(
    initialExtractionModel,
  );
  const [customExtractionModel, setCustomExtractionModel] = useState("");
  const [reextracting, setReextracting] = useState(false);
  const [reextractError, setReextractError] = useState<string | null>(null);

  // Collapsible sections state (secondary sections start collapsed)
  const [collapsedSections, setCollapsedSections] = useState<
    Record<string, boolean>
  >(() => buildInitialCollapsedSections(initialResumeData));

  // Pointer-based drag-and-drop state (works reliably in Tauri/WebKitGTK without broken HTML5 ghosts)
  const [pointerDrag, setPointerDrag] = useState<{
    group: string;
    fromIndex: number;
    overIndex: number;
  } | null>(null);
  const pointerDragRef = useRef<{
    group: string;
    fromIndex: number;
    overIndex: number;
    onCommit: (from: number, to: number) => void;
  } | null>(null);
  const leftScrollRef = useRef<HTMLDivElement | null>(null);

  const startPointerDrag = useCallback(
    (
      event: ReactPointerEvent<HTMLElement>,
      group: string,
      fromIndex: number,
      onCommit: (from: number, to: number) => void,
    ) => {
      if (event.button !== 0) return;
      event.preventDefault();
      event.stopPropagation();

      pointerDragRef.current = {
        group,
        fromIndex,
        overIndex: fromIndex,
        onCommit,
      };
      setPointerDrag({ group, fromIndex, overIndex: fromIndex });
      document.body.style.userSelect = "none";
      document.body.style.cursor = "grabbing";

      const safeGroup = group.replace(/\\/g, "\\\\").replace(/"/g, '\\"');

      const handleMove = (moveEvent: PointerEvent) => {
        const active = pointerDragRef.current;
        if (!active) return;

        // Auto-scroll left editor container when dragging near top/bottom edge
        const host = leftScrollRef.current;
        if (host) {
          const hostRect = host.getBoundingClientRect();
          const edge = 48;
          if (moveEvent.clientY < hostRect.top + edge) {
            host.scrollTop -= 14;
          } else if (moveEvent.clientY > hostRect.bottom - edge) {
            host.scrollTop += 14;
          }
        }

        const nodes = Array.from(
          document.querySelectorAll<HTMLElement>(
            `[data-dnd-group="${safeGroup}"]`,
          ),
        );
        if (nodes.length === 0) return;

        let targetIdx = active.overIndex;
        for (const node of nodes) {
          const rawIdx = Number(node.dataset.dndIndex);
          if (!Number.isFinite(rawIdx)) continue;
          const rect = node.getBoundingClientRect();
          if (moveEvent.clientY >= rect.top && moveEvent.clientY <= rect.bottom) {
            targetIdx = rawIdx;
            break;
          }
          if (moveEvent.clientY < rect.top + rect.height / 2) {
            targetIdx = rawIdx;
            break;
          }
          targetIdx = rawIdx;
        }

        if (targetIdx !== active.overIndex) {
          active.overIndex = targetIdx;
          setPointerDrag({
            group: active.group,
            fromIndex: active.fromIndex,
            overIndex: targetIdx,
          });
        }
      };

      const finish = (commit: boolean) => {
        window.removeEventListener("pointermove", handleMove);
        window.removeEventListener("pointerup", handleUp);
        window.removeEventListener("pointercancel", handleCancel);
        document.body.style.userSelect = "";
        document.body.style.cursor = "";

        const active = pointerDragRef.current;
        pointerDragRef.current = null;
        setPointerDrag(null);

        if (commit && active && active.overIndex !== active.fromIndex) {
          active.onCommit(active.fromIndex, active.overIndex);
        }
      };

      const handleUp = () => finish(true);
      const handleCancel = () => finish(false);

      window.addEventListener("pointermove", handleMove);
      window.addEventListener("pointerup", handleUp);
      window.addEventListener("pointercancel", handleCancel);
    },
    [],
  );

  // Live Preview state (PDF)
  const [pdfBytes, setPdfBytes] = useState<Uint8Array | null>(null);
  const [pdfLoading, setPdfLoading] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [previewNonce, setPreviewNonce] = useState(0);

  // Save & download state
  const [saving, setSaving] = useState(false);
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [lastSavedPdfPath, setLastSavedPdfPath] = useState<string | null>(null);

  useEffect(() => {
    if (!showDiscardModal && !showReextractModal) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (showDiscardModal) {
          setShowDiscardModal(false);
        } else if (showReextractModal && !reextracting) {
          setShowReextractModal(false);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [showDiscardModal, showReextractModal, reextracting]);

  const handleRequestClose = useCallback(() => {
    if (isDirty) {
      setShowDiscardModal(true);
      return;
    }
    onClose();
  }, [isDirty, onClose]);

  const previewAbortRef = useRef<AbortController | null>(null);
  const previewSeqRef = useRef(0);
  const prevTemplateSettingsRef = useRef(templateSettings);
  const [pdfEnginePref, setPdfEnginePref] = useState<"auto" | "typst" | "playwright">("auto");
  const [showBusyIndicator, setShowBusyIndicator] = useState(false);

  // Avoid flashing "Atualizando..." on fast (~15-40ms) Typst Rust renders
  useEffect(() => {
    if (!pdfLoading) {
      setShowBusyIndicator(false);
      return;
    }
    const timer = window.setTimeout(() => {
      setShowBusyIndicator(true);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [pdfLoading]);

  useEffect(() => {
    if (typeof api?.getSettings !== "function") return;
    let active = true;
    api
      .getSettings()
      .then((s) => {
        if (active && s?.PDF_ENGINE) {
          setPdfEnginePref(s.PDF_ENGINE);
        }
      })
      .catch(() => {
        // fallback padrão "auto"
      });
    return () => {
      active = false;
    };
  }, []);

  const updateResume = useCallback(
    (updater: (prev: ResumeDataModel) => ResumeDataModel) => {
      setResumeData((prev) => updater(prev));
      setIsDirty(true);
      setSaveError(null);
    },
    [],
  );

  const updateTemplate = useCallback(
    (updater: (prev: ResumeTemplateSettings) => ResumeTemplateSettings) => {
      setTemplateSettings((prev) => updater(prev));
      setIsDirty(true);
      setSaveError(null);
    },
    [],
  );

  // Trigger live PDF preview with debounce (instant ~15ms via Typst Rust inside Tauri)
  useEffect(() => {
    const templateChanged = prevTemplateSettingsRef.current !== templateSettings;
    prevTemplateSettingsRef.current = templateSettings;
    const useTauriTypst = isTauri() && pdfEnginePref !== "playwright";
    const debounceMs = useTauriTypst ? (templateChanged ? 35 : 140) : 550;
    const seq = ++previewSeqRef.current;

    const timer = window.setTimeout(() => {
      previewAbortRef.current?.abort();
      const controller = new AbortController();
      previewAbortRef.current = controller;

      setPdfLoading(true);
      setPdfError(null);
      const renderPdf = async () => {
        if (useTauriTypst) {
          try {
            const localBytes = await renderResumePdfTypst({
              resumeData,
              templateSettings,
              lang: slot.slot,
            });
            if (localBytes && localBytes.byteLength > 0) {
              if (!controller.signal.aborted && seq === previewSeqRef.current) {
                setPdfBytes(localBytes);
              }
              return;
            }
          } catch {
            // Fallback transparente para o backend Python (/preview-pdf)
          }
        }
        const bytes = await api.previewMasterResumePdf(
          slot.slot,
          {
            structured_data: resumeData,
            template_settings: templateSettings,
          },
          controller.signal,
        );
        if (!controller.signal.aborted && seq === previewSeqRef.current) {
          setPdfBytes(bytes);
        }
      };

      void renderPdf()
        .catch((err) => {
          if (controller.signal.aborted || seq !== previewSeqRef.current) return;
          setPdfError(
            err instanceof ApiError
              ? err.message
              : err instanceof Error
                ? err.message
                : "Falha ao gerar preview PDF.",
          );
        })
        .finally(() => {
          if (!controller.signal.aborted && seq === previewSeqRef.current) {
            setPdfLoading(false);
          }
        });
    }, debounceMs);

    return () => {
      window.clearTimeout(timer);
    };
  }, [
    resumeData,
    templateSettings,
    slot.slot,
    previewNonce,
    pdfEnginePref,
  ]);

  useEffect(() => {
    return () => {
      previewAbortRef.current?.abort();
    };
  }, []);

  // Reorderable sections (everything except personalInfo)
  const orderedSections = useMemo(() => {
    return resumeData.sectionMeta
      .filter((s) => s.key !== "personalInfo")
      .slice()
      .sort((a, b) => a.order - b.order);
  }, [resumeData.sectionMeta]);

  const moveSection = useCallback(
    (fromIndex: number, toIndex: number) => {
      updateResume((prev) => {
        const personal = prev.sectionMeta.find((s) => s.key === "personalInfo");
        const rest = prev.sectionMeta
          .filter((s) => s.key !== "personalInfo")
          .slice()
          .sort((a, b) => a.order - b.order);
        const reordered = reorderList(rest, fromIndex, toIndex).map((s, idx) => ({
          ...s,
          order: idx + 1,
        }));
        return {
          ...prev,
          sectionMeta: personal
            ? [{ ...personal, order: 0 }, ...reordered]
            : reordered,
        };
      });
    },
    [updateResume],
  );

  const toggleSectionVisibility = useCallback(
    (key: string) => {
      updateResume((prev) => ({
        ...prev,
        sectionMeta: prev.sectionMeta.map((s) =>
          s.key === key ? { ...s, isVisible: !s.isVisible } : s,
        ),
      }));
    },
    [updateResume],
  );

  const updateSectionTitle = useCallback(
    (key: string, displayName: string) => {
      updateResume((prev) => ({
        ...prev,
        sectionMeta: prev.sectionMeta.map((s) =>
          s.key === key ? { ...s, displayName } : s,
        ),
      }));
    },
    [updateResume],
  );

  const toggleCollapse = useCallback((key: string) => {
    setCollapsedSections((prev) => ({ ...prev, [key]: !prev[key] }));
  }, []);

  const allSectionKeys = useMemo(
    () => ["personalInfo", ...orderedSections.map((s) => s.key)],
    [orderedSections],
  );

  const allSectionsExpanded = useMemo(
    () => allSectionKeys.every((key) => !collapsedSections[key]),
    [allSectionKeys, collapsedSections],
  );

  const handleToggleAllSections = useCallback(() => {
    const nextCollapsed = allSectionsExpanded;
    setCollapsedSections(() => {
      const next: Record<string, boolean> = {};
      for (const key of allSectionKeys) {
        next[key] = nextCollapsed;
      }
      return next;
    });
  }, [allSectionKeys, allSectionsExpanded]);

  const handleSave = useCallback(
    async (markReady: boolean) => {
      setSaving(true);
      setSaveError(null);
      try {
        const res = await api.updateMasterResume(slot.slot, {
          title: title.trim() || slot.label,
          structured_data: resumeData,
          template_settings: templateSettings,
          mark_ready: markReady,
        });
        setSlotStatus(res.slot.status);
        setIsDirty(false);
        pushNotification({
          category: "system",
          kind: "success",
          title: markReady
            ? `${slot.label} marcado como Pronto`
            : `Rascunho de ${slot.label} salvo`,
          body: markReady
            ? `${slot.label} salvo e marcado como Pronto para o build-cv!`
            : `Rascunho de ${slot.label} salvo (aguardando revisão).`,
        });
        await onSaved(res.slot);
      } catch (err) {
        setSaveError(
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Falha ao salvar o currículo Master.",
        );
      } finally {
        setSaving(false);
      }
    },
    [onSaved, resumeData, slot.label, slot.slot, templateSettings, title],
  );

  const handleDownloadPdf = useCallback(async () => {
    if (!pdfBytes) return;
    setDownloadingPdf(true);
    setSaveError(null);
    try {
      const baseName = title.trim() || `master_${slot.slot}`;
      const result = await savePdfFile(pdfBytes, baseName);
      setLastSavedPdfPath(result.savedPath);
      pushNotification({
        category: "system",
        kind: "success",
        title: "PDF exportado",
        body: result.savedPath
          ? `PDF salvo em ${result.savedPath}`
          : `Download iniciado: ${result.filename}`,
      });
    } catch (err) {
      setSaveError(
        err instanceof Error
          ? err.message
          : "Não foi possível salvar o arquivo PDF.",
      );
    } finally {
      setDownloadingPdf(false);
    }
  }, [pdfBytes, slot.slot, title]);

  const handleReextractInEditor = useCallback(async () => {
    if (agentMode && onOpenAgentPrompt) {
      setShowReextractModal(false);
      onOpenAgentPrompt({
        task: "extract_master",
        slot: slot.slot,
        sourceFilename: slot.source_filename ?? null,
      });
      return;
    }
    setReextractError(null);
    if (
      selectedExtractionPreset === CUSTOM_MODEL_OPTION &&
      !customExtractionModel.trim()
    ) {
      setReextractError(
        "Informe o identificador do modelo OpenRouter personalizado antes de re-extrair.",
      );
      return;
    }

    const effectiveModel = resolveSelectedModel(
      selectedExtractionPreset,
      customExtractionModel,
    );
    setReextracting(true);
    try {
      const res: MasterResumeExtractResponse = await api.extractMasterResume(
        slot.slot,
        { model: effectiveModel || undefined },
      );
      const nextData = coerceResumeData(res.slot.structured_data, slot.slot);
      setResumeData(nextData);
      setSlotStatus(res.slot.status);
      setIsDirty(false);
      setCollapsedSections(buildInitialCollapsedSections(nextData));
      setShowReextractModal(false);
      const hasWarnings = res.extraction.warnings.length > 0;
      pushNotification({
        category: "system",
        kind: hasWarnings ? "warning" : "success",
        title: `${slot.label} re-extraído com ${res.extraction.model}`,
        body: hasWarnings
          ? res.extraction.warnings.join(" · ")
          : "Dados estruturados atualizados a partir do texto fonte.",
      });
      await onSaved(res.slot);
    } catch (err) {
      setReextractError(
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Falha ao re-extrair currículo estruturado via LLM.",
      );
    } finally {
      setReextracting(false);
    }
  }, [
    customExtractionModel,
    onSaved,
    selectedExtractionPreset,
    slot.label,
    slot.slot,
  ]);

  const uniformMarginValue = useMemo(() => {
    const { top, bottom, left, right } = templateSettings.margins;
    return top === bottom && bottom === left && left === right ? top : null;
  }, [templateSettings.margins]);

  const renderSectionContent = (sec: ResumeSectionMeta) => {
    switch (sec.key) {
      case "summary":
        return (
          <div className="space-y-1.5">
            <label
              htmlFor={`editor-summary-${slot.slot}`}
              className="block text-[0.75rem] font-medium text-ink-secondary"
            >
              Resumo profissional
            </label>
            <textarea
              id={`editor-summary-${slot.slot}`}
              rows={4}
              value={resumeData.summary}
              onChange={(e) =>
                updateResume((prev) => ({ ...prev, summary: e.target.value }))
              }
              placeholder="Descreva sua atuação, stack principal e entregas relevantes..."
              className="w-full resize-y rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-2 text-xs leading-relaxed text-ink-primary focus:border-accent focus:outline-none"
            />
          </div>
        );

      case "workExperience":
        return (
          <div className="space-y-3">
            {resumeData.workExperience.map((exp, expIdx) => {
              const group = "workExperience";
              const isDragging =
                pointerDrag?.group === group && pointerDrag.fromIndex === expIdx;
              const isOver =
                pointerDrag?.group === group &&
                pointerDrag.overIndex === expIdx &&
                pointerDrag.fromIndex !== expIdx;
              return (
                <div
                  key={`exp-${exp.id}-${expIdx}`}
                  data-dnd-group={group}
                  data-dnd-index={expIdx}
                  className={`rounded-[var(--radius-control)] border bg-canvas p-3 transition-colors ${
                    isOver
                      ? "border-accent bg-accent-subtle/15 ring-1 ring-accent/50"
                      : isDragging
                        ? "border-accent/60 opacity-60"
                        : "border-hairline"
                  }`}
                >
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-medium text-ink-secondary">
                      <button
                        type="button"
                        aria-label={`Arrastar experiência ${expIdx + 1}`}
                        onPointerDown={(e) =>
                          startPointerDrag(e, group, expIdx, (from, to) =>
                            updateResume((prev) => ({
                              ...prev,
                              workExperience: reorderList(prev.workExperience, from, to),
                            })),
                          )
                        }
                        className="cursor-grab touch-none rounded p-0.5 text-ink-muted hover:text-ink-primary active:cursor-grabbing"
                      >
                        <GripVertical className="h-3.5 w-3.5" />
                      </button>
                      <span className="font-mono text-[0.6875rem]">
                        Experiência #{expIdx + 1}
                      </span>
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        aria-label={`Subir experiência ${expIdx + 1}`}
                        disabled={expIdx === 0}
                        onClick={() =>
                          updateResume((prev) => ({
                            ...prev,
                            workExperience: reorderList(
                              prev.workExperience,
                              expIdx,
                              expIdx - 1,
                            ),
                          }))
                        }
                        className="rounded border border-hairline bg-surface-2 p-1 text-ink-secondary hover:text-ink-primary disabled:opacity-35"
                      >
                        <ArrowUp className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        aria-label={`Descer experiência ${expIdx + 1}`}
                        disabled={expIdx === resumeData.workExperience.length - 1}
                        onClick={() =>
                          updateResume((prev) => ({
                            ...prev,
                            workExperience: reorderList(
                              prev.workExperience,
                              expIdx,
                              expIdx + 1,
                            ),
                          }))
                        }
                        className="rounded border border-hairline bg-surface-2 p-1 text-ink-secondary hover:text-ink-primary disabled:opacity-35"
                      >
                        <ArrowDown className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        aria-label={`Remover experiência ${expIdx + 1}`}
                        onClick={() =>
                          updateResume((prev) => ({
                            ...prev,
                            workExperience: prev.workExperience.filter(
                              (_, i) => i !== expIdx,
                            ),
                          }))
                        }
                        className="rounded border border-hairline bg-surface-2 p-1 text-ink-muted hover:border-status-err/40 hover:text-status-err-fg"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <input
                      type="text"
                      aria-label={`Cargo da experiência ${expIdx + 1}`}
                      value={exp.title}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          workExperience: prev.workExperience.map((item, i) =>
                            i === expIdx ? { ...item, title: e.target.value } : item,
                          ),
                        }))
                      }
                      placeholder="Cargo (ex.: Engenheiro de Software)"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      aria-label={`Empresa da experiência ${expIdx + 1}`}
                      value={exp.company}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          workExperience: prev.workExperience.map((item, i) =>
                            i === expIdx ? { ...item, company: e.target.value } : item,
                          ),
                        }))
                      }
                      placeholder="Empresa"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      aria-label={`Período da experiência ${expIdx + 1}`}
                      value={exp.years}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          workExperience: prev.workExperience.map((item, i) =>
                            i === expIdx ? { ...item, years: e.target.value } : item,
                          ),
                        }))
                      }
                      placeholder="Período (ex.: Jan 2022 - Atual)"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      aria-label={`Local da experiência ${expIdx + 1}`}
                      value={exp.location ?? ""}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          workExperience: prev.workExperience.map((item, i) =>
                            i === expIdx
                              ? { ...item, location: e.target.value || null }
                              : item,
                          ),
                        }))
                      }
                      placeholder="Local (opcional)"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                  </div>

                  {/* Bullets da experiência (drag-and-drop) */}
                  <div className="mt-2.5 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-[0.6875rem] font-medium text-ink-muted">
                        Bullets / Entregas ({exp.description.length})
                      </span>
                      <label className="inline-flex items-center gap-1.5 text-[0.6875rem] text-ink-muted">
                        <input
                          type="checkbox"
                          checked={Boolean(exp.condensed)}
                          onChange={(e) =>
                            updateResume((prev) => ({
                              ...prev,
                              workExperience: prev.workExperience.map((item, i) =>
                                i === expIdx
                                  ? { ...item, condensed: e.target.checked }
                                  : item,
                              ),
                            }))
                          }
                          className="accent-accent"
                        />
                        <span>Condensado (experiência anterior)</span>
                      </label>
                    </div>

                    {exp.description.map((bullet, bIdx) => {
                      const bGroup = `exp-bullet-${expIdx}`;
                      const bDragging =
                        pointerDrag?.group === bGroup && pointerDrag.fromIndex === bIdx;
                      const bOver =
                        pointerDrag?.group === bGroup &&
                        pointerDrag.overIndex === bIdx &&
                        pointerDrag.fromIndex !== bIdx;
                      const style = exp.descriptionStyles?.[bIdx] ?? "bullet";
                      return (
                        <div
                          key={`${bGroup}-${bIdx}`}
                          data-dnd-group={bGroup}
                          data-dnd-index={bIdx}
                          className={`flex items-start gap-1.5 rounded-[var(--radius-control)] border p-1 transition-colors ${
                            bOver
                              ? "border-accent bg-accent-subtle/20"
                              : bDragging
                                ? "border-accent/60 opacity-60"
                                : "border-transparent"
                          }`}
                        >
                          <button
                            type="button"
                            aria-label={`Arrastar bullet ${bIdx + 1}`}
                            onPointerDown={(e) =>
                              startPointerDrag(e, bGroup, bIdx, (from, to) =>
                                updateResume((prev) => ({
                                  ...prev,
                                  workExperience: prev.workExperience.map((item, i) => {
                                    if (i !== expIdx) return item;
                                    const nextDesc = reorderList(
                                      item.description,
                                      from,
                                      to,
                                    );
                                    const nextStyles = reorderList(
                                      alignStyles(
                                        item.description,
                                        item.descriptionStyles,
                                      ),
                                      from,
                                      to,
                                    );
                                    return {
                                      ...item,
                                      description: nextDesc,
                                      descriptionStyles: nextStyles,
                                    };
                                  }),
                                })),
                              )
                            }
                            className="mt-1 shrink-0 cursor-grab touch-none rounded p-0.5 text-ink-muted hover:text-ink-primary active:cursor-grabbing"
                          >
                            <GripVertical className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            title={
                              style === "bullet"
                                ? "Com marcador (clique para texto simples)"
                                : "Texto simples (clique para marcador)"
                            }
                            onClick={() =>
                              updateResume((prev) => ({
                                ...prev,
                                workExperience: prev.workExperience.map((item, i) => {
                                  if (i !== expIdx) return item;
                                  const styles = alignStyles(
                                    item.description,
                                    item.descriptionStyles,
                                  );
                                  styles[bIdx] =
                                    styles[bIdx] === "plain" ? "bullet" : "plain";
                                  return { ...item, descriptionStyles: styles };
                                }),
                              }))
                            }
                            className="mt-1 shrink-0 rounded border border-hairline bg-surface-2 px-1.5 py-0.5 font-mono text-[0.625rem] text-ink-secondary hover:text-ink-primary"
                          >
                            {style === "bullet" ? "•" : "¶"}
                          </button>
                          <textarea
                            rows={2}
                            value={bullet}
                            onChange={(e) =>
                              updateResume((prev) => ({
                                ...prev,
                                workExperience: prev.workExperience.map((item, i) =>
                                  i === expIdx
                                    ? {
                                        ...item,
                                        description: item.description.map((d, j) =>
                                          j === bIdx ? e.target.value : d,
                                        ),
                                      }
                                    : item,
                                ),
                              }))
                            }
                            className="min-w-0 flex-1 resize-y rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-1 text-xs leading-snug text-ink-primary focus:border-accent focus:outline-none"
                          />
                          <button
                            type="button"
                            aria-label={`Remover bullet ${bIdx + 1}`}
                            onClick={() =>
                              updateResume((prev) => ({
                                ...prev,
                                workExperience: prev.workExperience.map((item, i) => {
                                  if (i !== expIdx) return item;
                                  const nextDesc = item.description.filter(
                                    (_, j) => j !== bIdx,
                                  );
                                  const nextStyles = alignStyles(
                                    item.description,
                                    item.descriptionStyles,
                                  ).filter((_, j) => j !== bIdx);
                                  return {
                                    ...item,
                                    description: nextDesc,
                                    descriptionStyles: nextStyles,
                                  };
                                }),
                              }))
                            }
                            className="mt-1 shrink-0 rounded p-1 text-ink-muted hover:text-status-err-fg"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        </div>
                      );
                    })}

                    <button
                      type="button"
                      onClick={() =>
                        updateResume((prev) => ({
                          ...prev,
                          workExperience: prev.workExperience.map((item, i) =>
                            i === expIdx
                              ? {
                                  ...item,
                                  description: [...item.description, ""],
                                  descriptionStyles: [
                                    ...alignStyles(
                                      item.description,
                                      item.descriptionStyles,
                                    ),
                                    "bullet",
                                  ],
                                }
                              : item,
                          ),
                        }))
                      }
                      className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-dashed border-hairline-strong px-2 py-1 text-[0.6875rem] font-medium text-ink-secondary hover:border-accent/50 hover:text-ink-primary"
                    >
                      <Plus className="h-3 w-3" />
                      <span>Adicionar bullet</span>
                    </button>
                  </div>
                </div>
              );
            })}

            <button
              type="button"
              onClick={() =>
                updateResume((prev) => ({
                  ...prev,
                  workExperience: [
                    ...prev.workExperience,
                    {
                      id:
                        prev.workExperience.reduce(
                          (m, e) => Math.max(m, e.id),
                          0,
                        ) + 1,
                      title: "",
                      company: "",
                      location: null,
                      years: "",
                      description: [""],
                      descriptionStyles: ["bullet"],
                      condensed: false,
                    },
                  ],
                }))
              }
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary hover:border-accent/50"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>Adicionar experiência</span>
            </button>
          </div>
        );

      case "education":
        return (
          <div className="space-y-3">
            {resumeData.education.map((edu, eduIdx) => {
              const group = "education";
              const isDragging =
                pointerDrag?.group === group && pointerDrag.fromIndex === eduIdx;
              const isOver =
                pointerDrag?.group === group &&
                pointerDrag.overIndex === eduIdx &&
                pointerDrag.fromIndex !== eduIdx;
              return (
                <div
                  key={`edu-${edu.id}-${eduIdx}`}
                  data-dnd-group={group}
                  data-dnd-index={eduIdx}
                  className={`rounded-[var(--radius-control)] border bg-canvas p-3 transition-colors ${
                    isOver
                      ? "border-accent bg-accent-subtle/15 ring-1 ring-accent/50"
                      : isDragging
                        ? "border-accent/60 opacity-60"
                        : "border-hairline"
                  }`}
                >
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs text-ink-secondary">
                      <button
                        type="button"
                        aria-label={`Arrastar formação ${eduIdx + 1}`}
                        onPointerDown={(e) =>
                          startPointerDrag(e, group, eduIdx, (from, to) =>
                            updateResume((prev) => ({
                              ...prev,
                              education: reorderList(prev.education, from, to),
                            })),
                          )
                        }
                        className="cursor-grab touch-none rounded p-0.5 text-ink-muted hover:text-ink-primary active:cursor-grabbing"
                      >
                        <GripVertical className="h-3.5 w-3.5" />
                      </button>
                      <span className="font-mono text-[0.6875rem]">
                        Formação #{eduIdx + 1}
                      </span>
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        disabled={eduIdx === 0}
                        onClick={() =>
                          updateResume((prev) => ({
                            ...prev,
                            education: reorderList(
                              prev.education,
                              eduIdx,
                              eduIdx - 1,
                            ),
                          }))
                        }
                        className="rounded border border-hairline bg-surface-2 p-1 text-ink-secondary hover:text-ink-primary disabled:opacity-35"
                      >
                        <ArrowUp className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        disabled={eduIdx === resumeData.education.length - 1}
                        onClick={() =>
                          updateResume((prev) => ({
                            ...prev,
                            education: reorderList(
                              prev.education,
                              eduIdx,
                              eduIdx + 1,
                            ),
                          }))
                        }
                        className="rounded border border-hairline bg-surface-2 p-1 text-ink-secondary hover:text-ink-primary disabled:opacity-35"
                      >
                        <ArrowDown className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          updateResume((prev) => ({
                            ...prev,
                            education: prev.education.filter((_, i) => i !== eduIdx),
                          }))
                        }
                        className="rounded border border-hairline bg-surface-2 p-1 text-ink-muted hover:text-status-err-fg"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <input
                      type="text"
                      value={edu.institution}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          education: prev.education.map((item, i) =>
                            i === eduIdx
                              ? { ...item, institution: e.target.value }
                              : item,
                          ),
                        }))
                      }
                      placeholder="Instituição"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      value={edu.degree}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          education: prev.education.map((item, i) =>
                            i === eduIdx ? { ...item, degree: e.target.value } : item,
                          ),
                        }))
                      }
                      placeholder="Curso / Grau"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      value={edu.years}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          education: prev.education.map((item, i) =>
                            i === eduIdx ? { ...item, years: e.target.value } : item,
                          ),
                        }))
                      }
                      placeholder="Período (ex.: 2017 - 2021)"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      value={edu.description ?? ""}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          education: prev.education.map((item, i) =>
                            i === eduIdx
                              ? { ...item, description: e.target.value || null }
                              : item,
                          ),
                        }))
                      }
                      placeholder="Nota / ênfase (opcional)"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                  </div>
                </div>
              );
            })}
            <button
              type="button"
              onClick={() =>
                updateResume((prev) => ({
                  ...prev,
                  education: [
                    ...prev.education,
                    {
                      id: prev.education.reduce((m, e) => Math.max(m, e.id), 0) + 1,
                      institution: "",
                      degree: "",
                      years: "",
                      description: null,
                    },
                  ],
                }))
              }
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary hover:border-accent/50"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>Adicionar formação</span>
            </button>
          </div>
        );

      case "personalProjects":
        return (
          <div className="space-y-3">
            {resumeData.personalProjects.map((proj, projIdx) => {
              const group = "personalProjects";
              const isDragging =
                pointerDrag?.group === group && pointerDrag.fromIndex === projIdx;
              const isOver =
                pointerDrag?.group === group &&
                pointerDrag.overIndex === projIdx &&
                pointerDrag.fromIndex !== projIdx;
              return (
                <div
                  key={`proj-${proj.id}-${projIdx}`}
                  data-dnd-group={group}
                  data-dnd-index={projIdx}
                  className={`rounded-[var(--radius-control)] border bg-canvas p-3 transition-colors ${
                    isOver
                      ? "border-accent bg-accent-subtle/15 ring-1 ring-accent/50"
                      : isDragging
                        ? "border-accent/60 opacity-60"
                        : "border-hairline"
                  }`}
                >
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs text-ink-secondary">
                      <button
                        type="button"
                        aria-label={`Arrastar projeto ${projIdx + 1}`}
                        onPointerDown={(e) =>
                          startPointerDrag(e, group, projIdx, (from, to) =>
                            updateResume((prev) => ({
                              ...prev,
                              personalProjects: reorderList(
                                prev.personalProjects,
                                from,
                                to,
                              ),
                            })),
                          )
                        }
                        className="cursor-grab touch-none rounded p-0.5 text-ink-muted hover:text-ink-primary active:cursor-grabbing"
                      >
                        <GripVertical className="h-3.5 w-3.5" />
                      </button>
                      <span className="font-mono text-[0.6875rem]">
                        Projeto #{projIdx + 1}
                      </span>
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        disabled={projIdx === 0}
                        onClick={() =>
                          updateResume((prev) => ({
                            ...prev,
                            personalProjects: reorderList(
                              prev.personalProjects,
                              projIdx,
                              projIdx - 1,
                            ),
                          }))
                        }
                        className="rounded border border-hairline bg-surface-2 p-1 text-ink-secondary hover:text-ink-primary disabled:opacity-35"
                      >
                        <ArrowUp className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        disabled={
                          projIdx === resumeData.personalProjects.length - 1
                        }
                        onClick={() =>
                          updateResume((prev) => ({
                            ...prev,
                            personalProjects: reorderList(
                              prev.personalProjects,
                              projIdx,
                              projIdx + 1,
                            ),
                          }))
                        }
                        className="rounded border border-hairline bg-surface-2 p-1 text-ink-secondary hover:text-ink-primary disabled:opacity-35"
                      >
                        <ArrowDown className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          updateResume((prev) => ({
                            ...prev,
                            personalProjects: prev.personalProjects.filter(
                              (_, i) => i !== projIdx,
                            ),
                          }))
                        }
                        className="rounded border border-hairline bg-surface-2 p-1 text-ink-muted hover:text-status-err-fg"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <input
                      type="text"
                      value={proj.name}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          personalProjects: prev.personalProjects.map((item, i) =>
                            i === projIdx ? { ...item, name: e.target.value } : item,
                          ),
                        }))
                      }
                      placeholder="Nome do projeto"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      value={proj.role}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          personalProjects: prev.personalProjects.map((item, i) =>
                            i === projIdx ? { ...item, role: e.target.value } : item,
                          ),
                        }))
                      }
                      placeholder="Papel (ex.: Criador / Autor)"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      value={proj.years}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          personalProjects: prev.personalProjects.map((item, i) =>
                            i === projIdx ? { ...item, years: e.target.value } : item,
                          ),
                        }))
                      }
                      placeholder="Ano / Período"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      value={proj.github ?? ""}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          personalProjects: prev.personalProjects.map((item, i) =>
                            i === projIdx
                              ? { ...item, github: e.target.value || null }
                              : item,
                          ),
                        }))
                      }
                      placeholder="URL GitHub (opcional)"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      value={proj.website ?? ""}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          personalProjects: prev.personalProjects.map((item, i) =>
                            i === projIdx
                              ? { ...item, website: e.target.value || null }
                              : item,
                          ),
                        }))
                      }
                      placeholder="URL Demo / Site (opcional)"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none sm:col-span-2"
                    />
                  </div>
                  <div className="mt-2.5 space-y-1.5">
                    <span className="block text-[0.6875rem] font-medium text-ink-muted">
                      Bullets do projeto ({proj.description.length})
                    </span>
                    {proj.description.map((bullet, bIdx) => {
                      const bGroup = `proj-bullet-${projIdx}`;
                      const bDragging =
                        pointerDrag?.group === bGroup && pointerDrag.fromIndex === bIdx;
                      const bOver =
                        pointerDrag?.group === bGroup &&
                        pointerDrag.overIndex === bIdx &&
                        pointerDrag.fromIndex !== bIdx;
                      const style = proj.descriptionStyles?.[bIdx] ?? "bullet";
                      return (
                        <div
                          key={`${bGroup}-${bIdx}`}
                          data-dnd-group={bGroup}
                          data-dnd-index={bIdx}
                          className={`flex items-start gap-1.5 rounded-[var(--radius-control)] border p-1 transition-colors ${
                            bOver
                              ? "border-accent bg-accent-subtle/20"
                              : bDragging
                                ? "border-accent/60 opacity-60"
                                : "border-transparent"
                          }`}
                        >
                          <button
                            type="button"
                            aria-label={`Arrastar bullet ${bIdx + 1} do projeto ${projIdx + 1}`}
                            onPointerDown={(e) =>
                              startPointerDrag(e, bGroup, bIdx, (from, to) =>
                                updateResume((prev) => ({
                                  ...prev,
                                  personalProjects: prev.personalProjects.map((item, i) => {
                                    if (i !== projIdx) return item;
                                    const nextDesc = reorderList(
                                      item.description,
                                      from,
                                      to,
                                    );
                                    const nextStyles = reorderList(
                                      alignStyles(
                                        item.description,
                                        item.descriptionStyles,
                                      ),
                                      from,
                                      to,
                                    );
                                    return {
                                      ...item,
                                      description: nextDesc,
                                      descriptionStyles: nextStyles,
                                    };
                                  }),
                                })),
                              )
                            }
                            className="mt-1 shrink-0 cursor-grab touch-none rounded p-0.5 text-ink-muted hover:text-ink-primary active:cursor-grabbing"
                          >
                            <GripVertical className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            title={
                              style === "bullet"
                                ? "Com marcador (clique para texto simples)"
                                : "Texto simples (clique para marcador)"
                            }
                            onClick={() =>
                              updateResume((prev) => ({
                                ...prev,
                                personalProjects: prev.personalProjects.map((item, i) => {
                                  if (i !== projIdx) return item;
                                  const styles = alignStyles(
                                    item.description,
                                    item.descriptionStyles,
                                  );
                                  styles[bIdx] =
                                    styles[bIdx] === "plain" ? "bullet" : "plain";
                                  return { ...item, descriptionStyles: styles };
                                }),
                              }))
                            }
                            className="mt-1 shrink-0 rounded border border-hairline bg-surface-2 px-1.5 py-0.5 font-mono text-[0.625rem] text-ink-secondary hover:text-ink-primary"
                          >
                            {style === "bullet" ? "•" : "¶"}
                          </button>
                          <textarea
                            rows={2}
                            value={bullet}
                            onChange={(e) =>
                              updateResume((prev) => ({
                                ...prev,
                                personalProjects: prev.personalProjects.map((item, i) =>
                                  i === projIdx
                                    ? {
                                        ...item,
                                        description: item.description.map((d, j) =>
                                          j === bIdx ? e.target.value : d,
                                        ),
                                      }
                                    : item,
                                ),
                              }))
                            }
                            className="min-w-0 flex-1 resize-y rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-1 text-xs leading-snug text-ink-primary focus:border-accent focus:outline-none"
                          />
                          <button
                            type="button"
                            aria-label={`Remover bullet ${bIdx + 1} do projeto ${projIdx + 1}`}
                            onClick={() =>
                              updateResume((prev) => ({
                                ...prev,
                                personalProjects: prev.personalProjects.map((item, i) => {
                                  if (i !== projIdx) return item;
                                  return {
                                    ...item,
                                    description: item.description.filter(
                                      (_, j) => j !== bIdx,
                                    ),
                                    descriptionStyles: alignStyles(
                                      item.description,
                                      item.descriptionStyles,
                                    ).filter((_, j) => j !== bIdx),
                                  };
                                }),
                              }))
                            }
                            className="mt-1 shrink-0 rounded p-1 text-ink-muted hover:text-status-err-fg"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        </div>
                      );
                    })}
                    <button
                      type="button"
                      onClick={() =>
                        updateResume((prev) => ({
                          ...prev,
                          personalProjects: prev.personalProjects.map((item, i) =>
                            i === projIdx
                              ? {
                                  ...item,
                                  description: [...item.description, ""],
                                  descriptionStyles: [
                                    ...alignStyles(
                                      item.description,
                                      item.descriptionStyles,
                                    ),
                                    "bullet",
                                  ],
                                }
                              : item,
                          ),
                        }))
                      }
                      className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-dashed border-hairline-strong px-2 py-1 text-[0.6875rem] font-medium text-ink-secondary hover:border-accent/50 hover:text-ink-primary"
                    >
                      <Plus className="h-3 w-3" />
                      <span>Adicionar bullet</span>
                    </button>
                  </div>
                </div>
              );
            })}
            <button
              type="button"
              onClick={() =>
                updateResume((prev) => ({
                  ...prev,
                  personalProjects: [
                    ...prev.personalProjects,
                    {
                      id:
                        prev.personalProjects.reduce(
                          (m, p) => Math.max(m, p.id),
                          0,
                        ) + 1,
                      name: "",
                      role: "",
                      years: "",
                      github: null,
                      website: null,
                      description: [""],
                      descriptionStyles: ["bullet"],
                    },
                  ],
                }))
              }
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary hover:border-accent/50"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>Adicionar projeto</span>
            </button>
          </div>
        );

      case "additional":
        return (
          <div className="space-y-4">
            {/* Technical skills (draggable rows) */}
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="text-[0.75rem] font-medium text-ink-secondary">
                  Habilidades Técnicas
                </span>
                <span className="text-[0.6875rem] text-ink-muted">
                  Use <code className="font-mono">Categoria: item1, item2</code> ou{" "}
                  <code className="font-mono">---</code> para quebra
                </span>
              </div>
              {resumeData.additional.technicalSkills.map((line, sIdx) => {
                const group = "technicalSkills";
                const isDragging =
                  pointerDrag?.group === group && pointerDrag.fromIndex === sIdx;
                const isOver =
                  pointerDrag?.group === group &&
                  pointerDrag.overIndex === sIdx &&
                  pointerDrag.fromIndex !== sIdx;
                return (
                  <div
                    key={`skill-${sIdx}`}
                    data-dnd-group={group}
                    data-dnd-index={sIdx}
                    className={`flex items-center gap-1.5 rounded-[var(--radius-control)] border p-0.5 transition-colors ${
                      isOver
                        ? "border-accent bg-accent-subtle/20"
                        : isDragging
                          ? "border-accent/60 opacity-60"
                          : "border-transparent"
                    }`}
                  >
                    <button
                      type="button"
                      aria-label={`Arrastar habilidade ${sIdx + 1}`}
                      onPointerDown={(e) =>
                        startPointerDrag(e, group, sIdx, (from, to) =>
                          updateResume((prev) => ({
                            ...prev,
                            additional: {
                              ...prev.additional,
                              technicalSkills: reorderList(
                                prev.additional.technicalSkills,
                                from,
                                to,
                              ),
                            },
                          })),
                        )
                      }
                      className="shrink-0 cursor-grab touch-none rounded p-0.5 text-ink-muted hover:text-ink-primary active:cursor-grabbing"
                    >
                      <GripVertical className="h-3.5 w-3.5" />
                    </button>
                    <input
                      type="text"
                      value={line}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          additional: {
                            ...prev.additional,
                            technicalSkills: prev.additional.technicalSkills.map(
                              (v, i) => (i === sIdx ? e.target.value : v),
                            ),
                          },
                        }))
                      }
                      className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <button
                      type="button"
                      onClick={() =>
                        updateResume((prev) => ({
                          ...prev,
                          additional: {
                            ...prev.additional,
                            technicalSkills: prev.additional.technicalSkills.filter(
                              (_, i) => i !== sIdx,
                            ),
                          },
                        }))
                      }
                      className="rounded p-1 text-ink-muted hover:text-status-err-fg"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                );
              })}
              <div className="flex flex-wrap gap-1.5 pt-1">
                <button
                  type="button"
                  onClick={() =>
                    updateResume((prev) => ({
                      ...prev,
                      additional: {
                        ...prev.additional,
                        technicalSkills: [
                          ...prev.additional.technicalSkills,
                          "",
                        ],
                      },
                    }))
                  }
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-dashed border-hairline-strong px-2 py-1 text-[0.6875rem] font-medium text-ink-secondary hover:border-accent/50 hover:text-ink-primary"
                >
                  <Plus className="h-3 w-3" />
                  <span>Adicionar linha</span>
                </button>
                <button
                  type="button"
                  onClick={() =>
                    updateResume((prev) => ({
                      ...prev,
                      additional: {
                        ...prev.additional,
                        technicalSkills: [
                          ...prev.additional.technicalSkills,
                          "---",
                        ],
                      },
                    }))
                  }
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-dashed border-hairline-strong px-2 py-1 font-mono text-[0.6875rem] text-ink-muted hover:border-accent/50 hover:text-ink-primary"
                >
                  <span>+ Quebra (---)</span>
                </button>
              </div>
            </div>

            {(
              [
                ["languages", "Idiomas"],
                ["certificationsTraining", "Certificações & Cursos"],
                ["awards", "Prêmios & Reconhecimentos"],
              ] as const
            ).map(([field, label]) => (
              <div key={field} className="space-y-1.5">
                <span className="block text-[0.75rem] font-medium text-ink-secondary">
                  {label}
                </span>
                {resumeData.additional[field].map((val, idx) => (
                  <div key={`${field}-${idx}`} className="flex items-center gap-1.5">
                    <input
                      type="text"
                      value={val}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          additional: {
                            ...prev.additional,
                            [field]: prev.additional[field].map((v, i) =>
                              i === idx ? e.target.value : v,
                            ),
                          },
                        }))
                      }
                      className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <button
                      type="button"
                      onClick={() =>
                        updateResume((prev) => ({
                          ...prev,
                          additional: {
                            ...prev.additional,
                            [field]: prev.additional[field].filter(
                              (_, i) => i !== idx,
                            ),
                          },
                        }))
                      }
                      className="rounded p-1 text-ink-muted hover:text-status-err-fg"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                ))}
                <button
                  type="button"
                  onClick={() =>
                    updateResume((prev) => ({
                      ...prev,
                      additional: {
                        ...prev.additional,
                        [field]: [...prev.additional[field], ""],
                      },
                    }))
                  }
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-dashed border-hairline-strong px-2 py-1 text-[0.6875rem] font-medium text-ink-secondary hover:border-accent/50 hover:text-ink-primary"
                >
                  <Plus className="h-3 w-3" />
                  <span>Adicionar</span>
                </button>
              </div>
            ))}
          </div>
        );

      default: {
        const custom = resumeData.customSections[sec.key];
        if (!custom) {
          return (
            <p className="text-xs text-ink-muted">
              Seção personalizada sem conteúdo estruturado no momento.
            </p>
          );
        }
        if (custom.sectionType === "text") {
          return (
            <textarea
              rows={3}
              value={custom.text ?? ""}
              onChange={(e) =>
                updateResume((prev) => ({
                  ...prev,
                  customSections: {
                    ...prev.customSections,
                    [sec.key]: { ...custom, text: e.target.value },
                  },
                }))
              }
              className="w-full resize-y rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
            />
          );
        }
        if (custom.sectionType === "stringList") {
          const list = custom.strings ?? [];
          return (
            <div className="space-y-1.5">
              {list.map((entry, idx) => (
                <div key={`cs-${sec.key}-${idx}`} className="flex items-center gap-1.5">
                  <input
                    type="text"
                    value={entry}
                    onChange={(e) =>
                      updateResume((prev) => ({
                        ...prev,
                        customSections: {
                          ...prev.customSections,
                          [sec.key]: {
                            ...custom,
                            strings: list.map((v, i) =>
                              i === idx ? e.target.value : v,
                            ),
                          },
                        },
                      }))
                    }
                    className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1 text-xs text-ink-primary focus:border-accent focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() =>
                      updateResume((prev) => ({
                        ...prev,
                        customSections: {
                          ...prev.customSections,
                          [sec.key]: {
                            ...custom,
                            strings: list.filter((_, i) => i !== idx),
                          },
                        },
                      }))
                    }
                    className="rounded p-1 text-ink-muted hover:text-status-err-fg"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </div>
              ))}
              <button
                type="button"
                onClick={() =>
                  updateResume((prev) => ({
                    ...prev,
                    customSections: {
                      ...prev.customSections,
                      [sec.key]: { ...custom, strings: [...list, ""] },
                    },
                  }))
                }
                className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-dashed border-hairline-strong px-2 py-1 text-[0.6875rem] font-medium text-ink-secondary hover:border-accent/50 hover:text-ink-primary"
              >
                <Plus className="h-3 w-3" />
                <span>Adicionar item</span>
              </button>
            </div>
          );
        }
        const items = custom.items ?? [];
        return (
          <div className="space-y-2.5">
            {items.length === 0 ? (
              <p className="text-xs text-ink-muted">
                Nenhum item nesta seção personalizada.
              </p>
            ) : (
              items.map((item, idx) => (
                <div
                  key={`csi-${sec.key}-${item.id}-${idx}`}
                  className="space-y-2 rounded-[var(--radius-control)] border border-hairline bg-canvas p-2.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[0.6875rem] text-ink-muted">
                      Item #{idx + 1}
                    </span>
                    <button
                      type="button"
                      aria-label={`Remover item ${idx + 1} de ${sec.displayName}`}
                      onClick={() =>
                        updateResume((prev) => ({
                          ...prev,
                          customSections: {
                            ...prev.customSections,
                            [sec.key]: {
                              ...custom,
                              items: items.filter((_, i) => i !== idx),
                            },
                          },
                        }))
                      }
                      className="rounded p-1 text-ink-muted hover:text-status-err-fg"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <input
                      type="text"
                      value={item.title}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          customSections: {
                            ...prev.customSections,
                            [sec.key]: {
                              ...custom,
                              items: items.map((entry, i) =>
                                i === idx
                                  ? { ...entry, title: e.target.value }
                                  : entry,
                              ),
                            },
                          },
                        }))
                      }
                      placeholder="Título"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      value={item.subtitle ?? ""}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          customSections: {
                            ...prev.customSections,
                            [sec.key]: {
                              ...custom,
                              items: items.map((entry, i) =>
                                i === idx
                                  ? {
                                      ...entry,
                                      subtitle: e.target.value || null,
                                    }
                                  : entry,
                              ),
                            },
                          },
                        }))
                      }
                      placeholder="Subtítulo / organização (opcional)"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      value={item.years}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          customSections: {
                            ...prev.customSections,
                            [sec.key]: {
                              ...custom,
                              items: items.map((entry, i) =>
                                i === idx
                                  ? { ...entry, years: e.target.value }
                                  : entry,
                              ),
                            },
                          },
                        }))
                      }
                      placeholder="Período"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                    <input
                      type="text"
                      value={item.location ?? ""}
                      onChange={(e) =>
                        updateResume((prev) => ({
                          ...prev,
                          customSections: {
                            ...prev.customSections,
                            [sec.key]: {
                              ...custom,
                              items: items.map((entry, i) =>
                                i === idx
                                  ? {
                                      ...entry,
                                      location: e.target.value || null,
                                    }
                                  : entry,
                              ),
                            },
                          },
                        }))
                      }
                      placeholder="Local (opcional)"
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                  </div>
                </div>
              ))
            )}
            <button
              type="button"
              onClick={() =>
                updateResume((prev) => ({
                  ...prev,
                  customSections: {
                    ...prev.customSections,
                    [sec.key]: {
                      ...custom,
                      items: [
                        ...items,
                        {
                          id:
                            items.reduce((m, entry) => Math.max(m, entry.id), 0) +
                            1,
                          title: "",
                          subtitle: null,
                          location: null,
                          years: "",
                          description: [],
                        },
                      ],
                    },
                  },
                }))
              }
              className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-dashed border-hairline-strong px-2 py-1 text-[0.6875rem] font-medium text-ink-secondary hover:border-accent/50 hover:text-ink-primary"
            >
              <Plus className="h-3 w-3" />
              <span>Adicionar item</span>
            </button>
          </div>
        );
      }
    }
  };

  const pdfHeaderLeading = (
    <div className="flex min-w-0 items-center gap-1.5">
      <FileText className="h-3.5 w-3.5 shrink-0 text-accent" />
      <span className="truncate text-xs font-medium text-ink-primary">
        Preview PDF
      </span>
      {showBusyIndicator && (
        <span className="inline-flex items-center gap-1 text-[0.6875rem] text-ink-muted">
          <Loader2 className="h-3 w-3 animate-spin text-accent" />
          <span>Atualizando...</span>
        </span>
      )}
    </div>
  );

  const pdfHeaderTrailing = (
    <div className="flex items-center gap-1.5 border-l border-hairline pl-1.5">
      <button
        type="button"
        onClick={() => setPreviewNonce((n) => n + 1)}
        title="Atualizar preview agora"
        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[0.6875rem] font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary"
      >
        <RefreshCw className="h-3 w-3" />
        <span>Atualizar</span>
      </button>
      {pdfBytes && (
        <button
          type="button"
          disabled={downloadingPdf}
          onClick={() => void handleDownloadPdf()}
          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[0.6875rem] font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary disabled:opacity-50"
        >
          {downloadingPdf ? (
            <Loader2 className="h-3 w-3 animate-spin" />
          ) : (
            <Download className="h-3 w-3" />
          )}
          <span>Baixar PDF</span>
        </button>
      )}
      {lastSavedPdfPath && (
        <button
          type="button"
          onClick={() => void revealInFileManager(lastSavedPdfPath)}
          title="Mostrar último PDF na pasta"
          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[0.6875rem] font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary"
        >
          <FolderOpen className="h-3 w-3" />
          <span>Pasta</span>
        </button>
      )}
    </div>
  );

  return (
    <div
      aria-label={`Editor de template e revisão para ${slot.label}`}
      className="flex h-full min-h-0 flex-col bg-canvas"
    >
      {/* Top Studio Toolbar */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-hairline bg-surface-1 px-5 py-3">
        <div className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            onClick={handleRequestClose}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>Voltar aos slots</span>
          </button>

          <div className="flex min-w-0 items-center gap-2">
            <span className="font-mono text-[0.6875rem] uppercase tracking-[0.12em] text-ink-muted">
              {slot.label}
            </span>
            <input
              type="text"
              aria-label="Título do Master CV"
              value={title}
              onChange={(e) => {
                setTitle(e.target.value);
                setIsDirty(true);
              }}
              className="w-48 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1 text-xs font-medium text-ink-primary focus:border-accent focus:outline-none sm:w-64"
            />
            <span
              className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[0.6875rem] font-medium ${
                slotStatus === "ready"
                  ? "border-status-ok/35 bg-status-ok/12 text-status-ok"
                  : "border-status-warn/35 bg-status-warn/12 text-status-warn"
              }`}
            >
              {slotStatus === "ready" ? "Pronto" : "Aguardando revisão"}
            </span>
            {isDirty && (
              <span className="text-[0.6875rem] text-status-warn">
                • Não salvo
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {slot.has_raw_text && (
            <button
              type="button"
              disabled={saving || reextracting}
              onClick={() => {
                setReextractError(null);
                setShowReextractModal(true);
              }}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary disabled:opacity-50"
            >
              <Wand2 className="h-3.5 w-3.5" />
              <span>Re-extrair</span>
            </button>
          )}

          {slotStatus !== "ready" && (
            <button
              type="button"
              disabled={saving}
              onClick={() => void handleSave(false)}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              <span>Salvar rascunho</span>
            </button>
          )}

          <button
            type="button"
            disabled={saving}
            onClick={() => void handleSave(true)}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3.5 py-1.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90 disabled:opacity-50"
          >
            {saving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <CheckCircle2 className="h-3.5 w-3.5" />
            )}
            <span>
              {slotStatus === "ready"
                ? "Salvar alterações"
                : "Salvar & Marcar como Pronto"}
            </span>
          </button>
        </div>
      </header>

      {saveError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 border-b border-status-err/30 bg-status-err/10 px-5 py-2 text-xs text-status-err-fg"
        >
          <div className="flex min-w-0 items-center gap-2">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" />
            <span className="truncate">{saveError}</span>
          </div>
          <button
            type="button"
            aria-label="Fechar erro"
            onClick={() => setSaveError(null)}
            className="shrink-0 rounded p-0.5 text-status-err-fg/80 transition-colors hover:bg-status-err/15 hover:text-status-err-fg"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Split-Screen Workspace */}
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-12">
        {/* Left Pane: Visual Drag-and-Drop Editor / Template Controls */}
        <div className="flex min-h-0 flex-col border-b border-hairline bg-surface-1 lg:col-span-6 lg:border-b-0 lg:border-r">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-2/60 px-4 py-2">
            <div
              role="tablist"
              aria-label="Modo de edição do currículo"
              className="flex items-center gap-1"
            >
              <button
                type="button"
                role="tab"
                aria-selected={leftTab === "visual"}
                onClick={() => setLeftTab("visual")}
                className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-3 py-1.5 text-xs font-medium transition-colors ${
                  leftTab === "visual"
                    ? "bg-surface-1 text-ink-primary shadow-xs"
                    : "text-ink-secondary hover:text-ink-primary"
                }`}
              >
                <SlidersHorizontal className="h-3.5 w-3.5" />
                <span>Seções & Blocos</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={leftTab === "template"}
                onClick={() => setLeftTab("template")}
                className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-3 py-1.5 text-xs font-medium transition-colors ${
                  leftTab === "template"
                    ? "bg-surface-1 text-ink-primary shadow-xs"
                    : "text-ink-secondary hover:text-ink-primary"
                }`}
              >
                <Palette className="h-3.5 w-3.5" />
                <span>Template</span>
              </button>
            </div>

            {leftTab === "visual" && (
              <button
                type="button"
                onClick={handleToggleAllSections}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-[0.6875rem] font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary"
              >
                {allSectionsExpanded ? (
                  <ChevronsDownUp className="h-3 w-3" />
                ) : (
                  <ChevronsUpDown className="h-3 w-3" />
                )}
                <span>
                  {allSectionsExpanded ? "Recolher tudo" : "Expandir tudo"}
                </span>
              </button>
            )}
          </div>

          <div ref={leftScrollRef} className="min-h-0 flex-1 overflow-y-auto p-4">
            {/* TAB 1: Visual WYSIWYG Drag-and-Drop Editor */}
            {leftTab === "visual" && (
              <div className="space-y-3">
                <p className="rounded-[var(--radius-control)] border border-hairline bg-surface-2/60 px-3 py-2 text-[0.75rem] text-ink-secondary">
                  Arraste pelas alças <span className="font-mono">⋮⋮</span> (ou use
                  as setas ↑/↓) para reordenar seções, experiências, projetos,
                  bullets e skills. Alterações refletem automaticamente no preview.
                </p>

                {/* Informações Pessoais (sempre no topo) */}
                <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-2/35 p-3.5">
                  <button
                    type="button"
                    aria-expanded={!collapsedSections.personalInfo}
                    onClick={() => toggleCollapse("personalInfo")}
                    className="flex w-full items-center justify-between text-left"
                  >
                    <span className="text-xs font-semibold text-ink-primary">
                      Cabeçalho & Contato
                    </span>
                    {collapsedSections.personalInfo ? (
                      <ChevronRight className="h-4 w-4 text-ink-muted" />
                    ) : (
                      <ChevronDown className="h-4 w-4 text-ink-muted" />
                    )}
                  </button>

                  {!collapsedSections.personalInfo && (
                    <div className="mt-3 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      <div>
                        <label className="block text-[0.6875rem] text-ink-muted">
                          Nome completo
                        </label>
                        <input
                          type="text"
                          aria-label="Nome completo"
                          value={resumeData.personalInfo.name}
                          onChange={(e) =>
                            updateResume((prev) => ({
                              ...prev,
                              personalInfo: {
                                ...prev.personalInfo,
                                name: e.target.value,
                              },
                            }))
                          }
                          className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                        />
                      </div>
                      <div>
                        <label className="block text-[0.6875rem] text-ink-muted">
                          Headline / Cargo
                        </label>
                        <input
                          type="text"
                          aria-label="Headline / Cargo"
                          value={resumeData.personalInfo.title}
                          onChange={(e) =>
                            updateResume((prev) => ({
                              ...prev,
                              personalInfo: {
                                ...prev.personalInfo,
                                title: e.target.value,
                              },
                            }))
                          }
                          className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                        />
                      </div>
                      <div>
                        <label className="block text-[0.6875rem] text-ink-muted">
                          E-mail
                        </label>
                        <input
                          type="text"
                          value={resumeData.personalInfo.email}
                          onChange={(e) =>
                            updateResume((prev) => ({
                              ...prev,
                              personalInfo: {
                                ...prev.personalInfo,
                                email: e.target.value,
                              },
                            }))
                          }
                          className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                        />
                      </div>
                      <div>
                        <label className="block text-[0.6875rem] text-ink-muted">
                          Telefone
                        </label>
                        <input
                          type="text"
                          value={resumeData.personalInfo.phone}
                          onChange={(e) =>
                            updateResume((prev) => ({
                              ...prev,
                              personalInfo: {
                                ...prev.personalInfo,
                                phone: e.target.value,
                              },
                            }))
                          }
                          className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                        />
                      </div>
                      <div>
                        <label className="block text-[0.6875rem] text-ink-muted">
                          Localização
                        </label>
                        <input
                          type="text"
                          value={resumeData.personalInfo.location}
                          onChange={(e) =>
                            updateResume((prev) => ({
                              ...prev,
                              personalInfo: {
                                ...prev.personalInfo,
                                location: e.target.value,
                              },
                            }))
                          }
                          className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                        />
                      </div>
                      <div>
                        <label className="block text-[0.6875rem] text-ink-muted">
                          LinkedIn
                        </label>
                        <input
                          type="text"
                          value={resumeData.personalInfo.linkedin ?? ""}
                          onChange={(e) =>
                            updateResume((prev) => ({
                              ...prev,
                              personalInfo: {
                                ...prev.personalInfo,
                                linkedin: e.target.value || null,
                              },
                            }))
                          }
                          className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                        />
                      </div>
                      <div>
                        <label className="block text-[0.6875rem] text-ink-muted">
                          GitHub
                        </label>
                        <input
                          type="text"
                          value={resumeData.personalInfo.github ?? ""}
                          onChange={(e) =>
                            updateResume((prev) => ({
                              ...prev,
                              personalInfo: {
                                ...prev.personalInfo,
                                github: e.target.value || null,
                              },
                            }))
                          }
                          className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                        />
                      </div>
                      <div>
                        <label className="block text-[0.6875rem] text-ink-muted">
                          Website / Portfólio
                        </label>
                        <input
                          type="text"
                          value={resumeData.personalInfo.website ?? ""}
                          onChange={(e) =>
                            updateResume((prev) => ({
                              ...prev,
                              personalInfo: {
                                ...prev.personalInfo,
                                website: e.target.value || null,
                              },
                            }))
                          }
                          className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                        />
                      </div>
                    </div>
                  )}
                </div>

                {/* Seções arrastáveis (sectionMeta) */}
                {orderedSections.map((sec, secIdx) => {
                  const isCollapsed = Boolean(collapsedSections[sec.key]);
                  const isDragging =
                    pointerDrag?.group === "sections" &&
                    pointerDrag.fromIndex === secIdx;
                  const isDropTarget =
                    pointerDrag?.group === "sections" &&
                    pointerDrag.overIndex === secIdx &&
                    pointerDrag.fromIndex !== secIdx;

                  return (
                    <section
                      key={sec.key}
                      data-section-key={sec.key}
                      data-dnd-group="sections"
                      data-dnd-index={secIdx}
                      className={`rounded-[var(--radius-card)] border p-3.5 transition-colors ${
                        isDropTarget
                          ? "border-accent bg-accent-subtle/20 ring-1 ring-accent/50"
                          : isDragging
                            ? "border-accent/60 bg-surface-2/50 opacity-60"
                            : sec.isVisible
                              ? "border-hairline bg-surface-2/35"
                              : "border-hairline bg-surface-2/15 opacity-65"
                      }`}
                    >
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          aria-label={`Arrastar seção ${sec.displayName}`}
                          onPointerDown={(e) =>
                            startPointerDrag(e, "sections", secIdx, (from, to) =>
                              moveSection(from, to),
                            )
                          }
                          className="shrink-0 cursor-grab touch-none rounded p-0.5 text-ink-muted hover:text-ink-primary active:cursor-grabbing"
                        >
                          <GripVertical className="h-4 w-4" aria-hidden="true" />
                        </button>
                        <input
                          type="text"
                          aria-label={`Título da seção ${sec.key}`}
                          value={sec.displayName}
                          onChange={(e) =>
                            updateSectionTitle(sec.key, e.target.value)
                          }
                          className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-transparent bg-transparent px-1.5 py-0.5 text-xs font-semibold text-ink-primary hover:border-hairline focus:border-accent focus:bg-canvas focus:outline-none"
                        />
                        <div className="flex shrink-0 items-center gap-1">
                          <button
                            type="button"
                            aria-label={`Subir seção ${sec.displayName}`}
                            disabled={secIdx === 0}
                            onClick={() => moveSection(secIdx, secIdx - 1)}
                            className="rounded border border-hairline bg-surface-1 p-1 text-ink-secondary hover:text-ink-primary disabled:opacity-35"
                          >
                            <ArrowUp className="h-3 w-3" />
                          </button>
                          <button
                            type="button"
                            aria-label={`Descer seção ${sec.displayName}`}
                            disabled={secIdx === orderedSections.length - 1}
                            onClick={() => moveSection(secIdx, secIdx + 1)}
                            className="rounded border border-hairline bg-surface-1 p-1 text-ink-secondary hover:text-ink-primary disabled:opacity-35"
                          >
                            <ArrowDown className="h-3 w-3" />
                          </button>
                          <button
                            type="button"
                            aria-label={
                              sec.isVisible
                                ? `Ocultar seção ${sec.displayName}`
                                : `Mostrar seção ${sec.displayName}`
                            }
                            onClick={() => toggleSectionVisibility(sec.key)}
                            className="rounded border border-hairline bg-surface-1 p-1 text-ink-secondary hover:text-ink-primary"
                          >
                            {sec.isVisible ? (
                              <Eye className="h-3 w-3" />
                            ) : (
                              <EyeOff className="h-3 w-3" />
                            )}
                          </button>
                          <button
                            type="button"
                            aria-expanded={!isCollapsed}
                            aria-label={
                              isCollapsed
                                ? `Expandir seção ${sec.displayName}`
                                : `Recolher seção ${sec.displayName}`
                            }
                            onClick={() => toggleCollapse(sec.key)}
                            className="rounded border border-hairline bg-surface-1 p-1 text-ink-secondary hover:text-ink-primary"
                          >
                            {isCollapsed ? (
                              <ChevronRight className="h-3 w-3" />
                            ) : (
                              <ChevronDown className="h-3 w-3" />
                            )}
                          </button>
                        </div>
                      </div>

                      {!isCollapsed && (
                        <div className="mt-3">{renderSectionContent(sec)}</div>
                      )}
                    </section>
                  );
                })}
              </div>
            )}

            {/* TAB 2: Template Styling (presets + controls) */}
            {leftTab === "template" && (
              <div className="space-y-5">
                {/* Style Presets */}
                <div className="space-y-2">
                  <h3 className="text-xs font-semibold text-ink-primary">
                    Presets de estilo
                  </h3>

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                    {effectivePresets.map((preset) => {
                      const active = settingsEqual(
                        templateSettings,
                        preset.settings,
                      );
                      return (
                        <button
                          key={preset.id}
                          type="button"
                          onClick={() =>
                            updateTemplate(() =>
                              coerceTemplateSettings(
                                preset.is_default
                                  ? effectiveDefaultSettings
                                  : preset.settings,
                                effectiveDefaultSettings,
                              ),
                            )
                          }
                          className={`flex items-center justify-between gap-2 rounded-[var(--radius-control)] border px-3 py-2.5 text-left transition-colors ${
                            active
                              ? "border-accent bg-accent-subtle/30"
                              : "border-hairline bg-canvas hover:border-accent/50"
                          }`}
                        >
                          <span className="text-xs font-semibold text-ink-primary">
                            {preset.label}
                          </span>
                          {active && (
                            <Check className="h-3.5 w-3.5 shrink-0 text-accent" />
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Página & Modo */}
                <div className="grid grid-cols-1 gap-3 rounded-[var(--radius-control)] border border-hairline bg-canvas p-3.5 sm:grid-cols-3">
                  <div>
                    <label
                      htmlFor={`tpl-pagesize-${slot.slot}`}
                      className="block text-[0.6875rem] font-medium text-ink-secondary"
                    >
                      Tamanho da página
                    </label>
                    <Select
                      id={`tpl-pagesize-${slot.slot}`}
                      value={templateSettings.pageSize}
                      onChange={(e) =>
                        updateTemplate((prev) => ({
                          ...prev,
                          pageSize:
                            e.target.value === "LETTER" ? "LETTER" : "A4",
                        }))
                      }
                      className="mt-1 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    >
                      <option value="A4">A4 (210 × 297 mm)</option>
                      <option value="LETTER">US Letter (8.5 × 11 in)</option>
                    </Select>
                  </div>

                  <label className="flex cursor-pointer items-center gap-2 self-end rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs text-ink-primary">
                    <input
                      type="checkbox"
                      checked={templateSettings.compactMode}
                      onChange={(e) =>
                        updateTemplate((prev) => ({
                          ...prev,
                          compactMode: e.target.checked,
                        }))
                      }
                      className="accent-accent"
                    />
                    <span>Modo compacto</span>
                  </label>

                  <label className="flex cursor-pointer items-center gap-2 self-end rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs text-ink-primary">
                    <input
                      type="checkbox"
                      checked={templateSettings.showContactIcons}
                      onChange={(e) =>
                        updateTemplate((prev) => ({
                          ...prev,
                          showContactIcons: e.target.checked,
                        }))
                      }
                      className="accent-accent"
                    />
                    <span>Ícones de contato</span>
                  </label>
                </div>

                {/* Margens */}
                <div className="space-y-3 rounded-[var(--radius-control)] border border-hairline bg-canvas p-3.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-ink-primary">
                      Margens (mm)
                    </span>
                    <span className="font-mono text-[0.6875rem] text-ink-muted">
                      {uniformMarginValue !== null
                        ? `${uniformMarginValue}mm uniforme`
                        : "Personalizado"}
                    </span>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="text-[0.6875rem] text-ink-muted">
                      Uniforme
                    </span>
                    <input
                      type="range"
                      aria-label="Margem uniforme (mm)"
                      min={5}
                      max={25}
                      value={uniformMarginValue ?? templateSettings.margins.top}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        updateTemplate((prev) => ({
                          ...prev,
                          margins: { top: v, bottom: v, left: v, right: v },
                        }));
                      }}
                      className="flex-1 accent-accent"
                    />
                  </div>
                  <div className="grid grid-cols-4 gap-2">
                    {(
                      [
                        ["top", "Topo"],
                        ["bottom", "Base"],
                        ["left", "Esq."],
                        ["right", "Dir."],
                      ] as const
                    ).map(([side, label]) => (
                      <div key={side}>
                        <label className="block text-[0.6875rem] text-ink-muted">
                          {label}
                        </label>
                        <input
                          type="number"
                          min={5}
                          max={25}
                          value={templateSettings.margins[side]}
                          onChange={(e) => {
                            const v = Math.max(
                              5,
                              Math.min(25, Number(e.target.value) || 8),
                            );
                            updateTemplate((prev) => ({
                              ...prev,
                              margins: { ...prev.margins, [side]: v },
                            }));
                          }}
                          className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-1 font-mono text-xs text-ink-primary focus:border-accent focus:outline-none"
                        />
                      </div>
                    ))}
                  </div>
                </div>

                {/* Densidade / Espaçamento */}
                <div className="space-y-2.5 rounded-[var(--radius-control)] border border-hairline bg-canvas p-3.5">
                  <span className="block text-xs font-semibold text-ink-primary">
                    Densidade & Espaçamento
                  </span>
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                    {(
                      [
                        ["section", "Entre seções"],
                        ["item", "Entre itens"],
                        ["lineHeight", "Entrelinha"],
                      ] as const
                    ).map(([key, label]) => (
                      <div key={key}>
                        <label className="block text-[0.6875rem] text-ink-muted">
                          {label}
                        </label>
                        <Select
                          value={templateSettings.spacing[key]}
                          onChange={(e) =>
                            updateTemplate((prev) => ({
                              ...prev,
                              spacing: {
                                ...prev.spacing,
                                [key]: Number(e.target.value),
                              },
                            }))
                          }
                          className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                        >
                          {[1, 2, 3, 4, 5].map((lvl) => (
                            <option key={lvl} value={lvl}>
                              {DENSITY_LABELS[lvl]}
                            </option>
                          ))}
                        </Select>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Tipografia */}
                <div className="space-y-2.5 rounded-[var(--radius-control)] border border-hairline bg-canvas p-3.5">
                  <span className="block text-xs font-semibold text-ink-primary">
                    Tipografia
                  </span>
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                    <div>
                      <label className="block text-[0.6875rem] text-ink-muted">
                        Fonte dos títulos
                      </label>
                      <Select
                        value={templateSettings.fontSize.headerFont}
                        onChange={(e) =>
                          updateTemplate((prev) => ({
                            ...prev,
                            fontSize: {
                              ...prev.fontSize,
                              headerFont: e.target.value as ResumeFontFamily,
                            },
                          }))
                        }
                        className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                      >
                        <option value="serif">Serif (Noto Serif / Editorial)</option>
                        <option value="sans-serif">Sans-serif (Noto Sans)</option>
                        <option value="mono">Monospace (Noto Mono)</option>
                      </Select>
                    </div>
                    <div>
                      <label className="block text-[0.6875rem] text-ink-muted">
                        Fonte do corpo
                      </label>
                      <Select
                        value={templateSettings.fontSize.bodyFont}
                        onChange={(e) =>
                          updateTemplate((prev) => ({
                            ...prev,
                            fontSize: {
                              ...prev.fontSize,
                              bodyFont: e.target.value as ResumeFontFamily,
                            },
                          }))
                        }
                        className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                      >
                        <option value="sans-serif">Sans-serif (Noto Sans)</option>
                        <option value="serif">Serif (Noto Serif)</option>
                        <option value="mono">Monospace (Noto Mono)</option>
                      </Select>
                    </div>
                    <div>
                      <label className="block text-[0.6875rem] text-ink-muted">
                        Tamanho base do texto
                      </label>
                      <Select
                        value={templateSettings.fontSize.base}
                        onChange={(e) =>
                          updateTemplate((prev) => ({
                            ...prev,
                            fontSize: {
                              ...prev.fontSize,
                              base: Number(e.target.value),
                            },
                          }))
                        }
                        className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                      >
                        {[1, 2, 3, 4, 5].map((lvl) => (
                          <option key={lvl} value={lvl}>
                            {FONT_SIZE_LABELS[lvl]}
                          </option>
                        ))}
                      </Select>
                    </div>
                    <div>
                      <label className="block text-[0.6875rem] text-ink-muted">
                        Escala do cabeçalho
                      </label>
                      <Select
                        value={templateSettings.fontSize.headerScale}
                        onChange={(e) =>
                          updateTemplate((prev) => ({
                            ...prev,
                            fontSize: {
                              ...prev.fontSize,
                              headerScale: Number(e.target.value),
                            },
                          }))
                        }
                        className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                      >
                        {[1, 2, 3, 4, 5].map((lvl) => (
                          <option key={lvl} value={lvl}>
                            Nível {lvl}
                          </option>
                        ))}
                      </Select>
                    </div>
                  </div>
                </div>

                {/* Cor de destaque, links e listas */}
                <div className="space-y-3 rounded-[var(--radius-control)] border border-hairline bg-canvas p-3.5">
                  <div>
                    <span className="block text-xs font-semibold text-ink-primary">
                      Cor de destaque
                    </span>
                    <div className="mt-2 flex flex-wrap gap-2">
                      {ACCENT_SWATCHES.map((swatch) => {
                        const selected =
                          templateSettings.accentColor === swatch.id;
                        return (
                          <button
                            key={swatch.id}
                            type="button"
                            onClick={() =>
                              updateTemplate((prev) => ({
                                ...prev,
                                accentColor: swatch.id,
                              }))
                            }
                            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors ${
                              selected
                                ? "border-accent bg-accent-subtle text-ink-primary"
                                : "border-hairline bg-surface-1 text-ink-secondary hover:text-ink-primary"
                            }`}
                          >
                            <span
                              className="h-2.5 w-2.5 rounded-full"
                              style={{ backgroundColor: swatch.hex }}
                            />
                            <span>{swatch.label}</span>
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                    <div>
                      <label className="block text-[0.6875rem] text-ink-muted">
                        Estilo de links em projetos
                      </label>
                      <Select
                        value={templateSettings.linkStyle}
                        onChange={(e) =>
                          updateTemplate((prev) => ({
                            ...prev,
                            linkStyle: e.target.value as ResumeLinkStyle,
                          }))
                        }
                        className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                      >
                        <option value="chip">Badge / Chip</option>
                        <option value="url">URL simples</option>
                        <option value="text">Texto simples</option>
                      </Select>
                    </div>
                    <div>
                      <label className="block text-[0.6875rem] text-ink-muted">
                        Habilidades & Idiomas
                      </label>
                      <Select
                        value={templateSettings.listStyle.skills}
                        onChange={(e) => {
                          const mode = e.target.value as ResumeListStyleMode;
                          updateTemplate((prev) => ({
                            ...prev,
                            listStyle: {
                              ...prev.listStyle,
                              skills: mode,
                              languages: mode,
                            },
                          }));
                        }}
                        className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                      >
                        <option value="comma">Separadas por vírgula (ATS)</option>
                        <option value="pills">Pílulas / Tags</option>
                      </Select>
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Right Pane: Live PDF Preview (unified PdfViewer toolbar via headerLeading/headerTrailing) */}
        <div className="flex min-h-0 flex-col bg-surface-2/50 lg:col-span-6">
          <div className="relative flex min-h-0 flex-1 flex-col">
            {pdfError ? (
              <>
                <div className="flex min-h-9 shrink-0 items-center justify-between gap-2 border-b border-hairline bg-surface-1 px-3 py-1.5">
                  {pdfHeaderLeading}
                  {pdfHeaderTrailing}
                </div>
                <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
                  <AlertTriangle className="h-6 w-6 text-status-warn" />
                  <div className="max-w-md space-y-1">
                    <p className="text-xs font-semibold text-ink-primary">
                      Não foi possível renderizar o PDF agora
                    </p>
                    <p className="text-xs text-ink-secondary">{pdfError}</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setPreviewNonce((n) => n + 1)}
                    className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-primary hover:border-accent/40"
                  >
                    Tentar novamente
                  </button>
                </div>
              </>
            ) : pdfBytes ? (
              <PdfViewer
                pdfBytes={pdfBytes}
                fill
                className="flex-1"
                headerLeading={pdfHeaderLeading}
                headerTrailing={pdfHeaderTrailing}
              />
            ) : (
              <>
                <div className="flex min-h-9 shrink-0 items-center justify-between gap-2 border-b border-hairline bg-surface-1 px-3 py-1.5">
                  {pdfHeaderLeading}
                  {pdfHeaderTrailing}
                </div>
                <div className="flex flex-1 items-center justify-center gap-2 text-xs text-ink-muted">
                  <Loader2 className="h-4 w-4 animate-spin text-accent" />
                  <span>Gerando preview PDF...</span>
                </div>
              </>
            )}
          </div>
        </div>
      </div>

      {/* Modal de confirmação de saída com alterações não salvas */}
      {showDiscardModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
          role="dialog"
          aria-modal="true"
          aria-labelledby={`discard-editor-title-${slot.slot}`}
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setShowDiscardModal(false);
            }
          }}
        >
          <div className="flex w-full max-w-md flex-col overflow-hidden rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 shadow-2xl">
            <div className="flex items-center justify-between border-b border-hairline px-5 py-3.5">
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 text-status-warn" />
                <h3
                  id={`discard-editor-title-${slot.slot}`}
                  className="text-sm font-semibold text-ink-primary"
                >
                  Alterações não salvas
                </h3>
              </div>
              <button
                type="button"
                aria-label="Fechar confirmação de saída"
                onClick={() => setShowDiscardModal(false)}
                className="rounded-[var(--radius-control)] p-1 text-ink-muted transition-colors hover:bg-surface-2 hover:text-ink-primary"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-2.5 px-5 py-4 text-xs leading-relaxed text-ink-secondary">
              <p>
                Você tem alterações pendentes em <strong>{slot.label}</strong>. Se
                voltar aos slots agora, essas edições serão descartadas.
              </p>
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-hairline bg-surface-2/40 px-5 py-3">
              <button
                type="button"
                onClick={() => setShowDiscardModal(false)}
                className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/40"
              >
                Continuar editando
              </button>
              <button
                type="button"
                onClick={() => {
                  setShowDiscardModal(false);
                  onClose();
                }}
                className="rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/20 px-3.5 py-1.5 text-xs font-medium text-status-err-fg transition-colors hover:bg-status-err/30"
              >
                Descartar e voltar
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal de Re-extração no editor usando <ExtractionModelPicker /> compartilhado */}
      {showReextractModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
          role="dialog"
          aria-modal="true"
          aria-labelledby={`editor-reextract-title-${slot.slot}`}
          onClick={(e) => {
            if (e.target === e.currentTarget && !reextracting) {
              setShowReextractModal(false);
            }
          }}
        >
          <div className="flex max-h-[90vh] w-full max-w-lg flex-col overflow-hidden rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 shadow-2xl">
            <div className="flex items-center justify-between border-b border-hairline px-5 py-3.5">
              <div className="flex items-center gap-2">
                <Wand2 className="h-4 w-4 text-accent" />
                <h3
                  id={`editor-reextract-title-${slot.slot}`}
                  className="text-sm font-semibold text-ink-primary"
                >
                  Re-extrair {slot.label}
                </h3>
              </div>
              <button
                type="button"
                disabled={reextracting}
                aria-label="Fechar popup de re-extração"
                onClick={() => setShowReextractModal(false)}
                className="rounded-[var(--radius-control)] p-1 text-ink-muted transition-colors hover:bg-surface-2 hover:text-ink-primary disabled:opacity-50"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-3.5 overflow-y-auto px-5 py-4">
              <p className="text-xs leading-relaxed text-ink-secondary">
                Reprocessa o texto fonte salvo em <strong>{slot.label}</strong>{" "}
                substituindo os campos estruturados atuais no editor.
              </p>

              <ExtractionModelPicker
                idPrefix={`editor-reextract-${slot.slot}`}
                label="Modelo OpenRouter para re-extração"
                models={effectiveExtractionModels}
                selectedPreset={selectedExtractionPreset}
                customModel={customExtractionModel}
                disabled={reextracting}
                presetCardClassName="bg-surface-2/60"
                onSelectedPresetChange={(val) => {
                  setSelectedExtractionPreset(val);
                  setReextractError(null);
                }}
                onCustomModelChange={(val) => {
                  setCustomExtractionModel(val);
                  setReextractError(null);
                }}
              />

              <div className="flex items-start gap-2 text-[0.75rem] text-ink-muted">
                <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-ok" />
                <span>
                  Política estrita anti-alucinação ativa: preserva datas literais,
                  empresas, instituições, contatos e tecnologias do texto fonte.
                </span>
              </div>

              {reextractError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/10 px-3 py-2 text-xs text-status-err-fg"
                >
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>{reextractError}</span>
                </div>
              )}
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-hairline bg-surface-2/40 px-5 py-3">
              <button
                type="button"
                disabled={reextracting}
                onClick={() => setShowReextractModal(false)}
                className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:text-ink-primary disabled:opacity-50"
              >
                Cancelar
              </button>
              <button
                type="button"
                disabled={reextracting}
                onClick={() => void handleReextractInEditor()}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3.5 py-1.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {reextracting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Wand2 className="h-3.5 w-3.5" />
                )}
                <span>
                  {reextracting
                    ? "Extraindo currículo com IA..."
                    : "Re-extrair currículo (LLM)"}
                </span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
