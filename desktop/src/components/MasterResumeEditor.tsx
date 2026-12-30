import {
  AlertCircle,
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  Braces,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  Eye,
  EyeOff,
  FileCode2,
  FileText,
  GripVertical,
  Loader2,
  Palette,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "../lib/api";
import { isTauri, renderResumePdfTypst } from "../lib/tauri";
import type {
  MasterResumeSlot,
  MasterResumeSlotId,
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
import { PdfViewer } from "./PdfViewer";

type EditorLeftTab = "visual" | "template" | "json";
type PreviewPaneMode = "pdf" | "html";

export const FALLBACK_DEFAULT_TEMPLATE_SETTINGS: ResumeTemplateSettings = {
  template: "swiss-single",
  pageSize: "A4",
  margins: { top: 8, bottom: 8, left: 8, right: 8 },
  spacing: { section: 3, item: 2, lineHeight: 3 },
  fontSize: {
    base: 2,
    headerScale: 3,
    headerFont: "serif",
    bodyFont: "sans-serif",
  },
  compactMode: true,
  showContactIcons: true,
  accentColor: "blue",
  linkStyle: "chip",
  listStyle: {
    skills: "comma",
    languages: "comma",
    certifications: "pills",
    awards: "pills",
  },
  photoSide: "right",
};

export const FALLBACK_TEMPLATE_PRESETS: TemplatePreset[] = [
  {
    id: "compact_one_page",
    label: "Compacto 1 Página",
    description:
      "Densidade máxima (margens 8mm, fonte 11px, modo compacto) com títulos serifados, corpo sans-serif e links em chip azul.",
    is_default: true,
    settings: {
      ...FALLBACK_DEFAULT_TEMPLATE_SETTINGS,
      spacing: { section: 2, item: 2, lineHeight: 2 },
      fontSize: {
        base: 1,
        headerScale: 2,
        headerFont: "serif",
        bodyFont: "sans-serif",
      },
      compactMode: true,
    },
  },
  {
    id: "classic_swiss",
    label: "Clássico Suíço",
    description:
      "Editorial amplo 100% serifado (margens 14mm, fonte 13.5px, espaçamento confortável e links discretos) para 1 a 2 páginas.",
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
    description:
      "Visual técnico contemporâneo 100% sans-serif com skills em pílulas, URLs diretas e destaque em verde esmeralda.",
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
        languages: "comma",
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
    v === "blue" || v === "green" || v === "orange" || v === "red" ? v : def;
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

interface MasterResumeEditorProps {
  slot: MasterResumeSlot;
  templatePresets: TemplatePreset[];
  defaultTemplateSettings: ResumeTemplateSettings;
  onClose: () => void;
  onSaved: (updated: MasterResumeSlot) => Promise<void> | void;
}

export function MasterResumeEditor({
  slot,
  templatePresets,
  defaultTemplateSettings,
  onClose,
  onSaved,
}: MasterResumeEditorProps) {
  const effectivePresets =
    templatePresets.length > 0 ? templatePresets : FALLBACK_TEMPLATE_PRESETS;
  const effectiveDefaultSettings =
    defaultTemplateSettings || FALLBACK_DEFAULT_TEMPLATE_SETTINGS;

  const [title, setTitle] = useState(slot.title ?? slot.label);
  const [resumeData, setResumeData] = useState<ResumeDataModel>(() =>
    coerceResumeData(slot.structured_data, slot.slot),
  );
  const [templateSettings, setTemplateSettings] =
    useState<ResumeTemplateSettings>(() =>
      coerceTemplateSettings(slot.template_settings, effectiveDefaultSettings),
    );
  const [slotStatus, setSlotStatus] = useState(slot.status);
  const [leftTab, setLeftTab] = useState<EditorLeftTab>("visual");
  const [previewMode, setPreviewMode] = useState<PreviewPaneMode>("pdf");
  const [isDirty, setIsDirty] = useState(false);

  // JSON tab state
  const [jsonText, setJsonText] = useState(() =>
    JSON.stringify(coerceResumeData(slot.structured_data, slot.slot), null, 2),
  );
  const [jsonError, setJsonError] = useState<string | null>(null);

  // Collapsible sections state
  const [collapsedSections, setCollapsedSections] = useState<Record<string, boolean>>({});

  // Drag-and-drop state
  const [dragSectionKey, setDragSectionKey] = useState<string | null>(null);
  const [dragOverSectionKey, setDragOverSectionKey] = useState<string | null>(null);
  const [dragItem, setDragItem] = useState<{
    group: string;
    index: number;
  } | null>(null);
  const [dragOverItem, setDragOverItem] = useState<{
    group: string;
    index: number;
  } | null>(null);

  // Live Preview state (PDF & HTML)
  const [pdfBytes, setPdfBytes] = useState<Uint8Array | null>(null);
  const [pdfLoading, setPdfLoading] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [pdfEngineBadge, setPdfEngineBadge] = useState<string | null>(null);
  const [previewHtml, setPreviewHtml] = useState<string>("");
  const [htmlLoading, setHtmlLoading] = useState(false);
  const [htmlError, setHtmlError] = useState<string | null>(null);
  const [previewNonce, setPreviewNonce] = useState(0);

  // Save state
  const [saving, setSaving] = useState(false);
  const [saveFeedback, setSaveFeedback] = useState<{
    kind: "ok" | "error";
    text: string;
  } | null>(null);

  const previewAbortRef = useRef<AbortController | null>(null);
  const previewSeqRef = useRef(0);
  const [pdfEnginePref, setPdfEnginePref] = useState<"auto" | "typst" | "playwright">("auto");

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

  // Keep JSON textarea synced when entering JSON tab
  useEffect(() => {
    if (leftTab === "json") {
      setJsonText(JSON.stringify(resumeData, null, 2));
      setJsonError(null);
    }
  }, [leftTab, resumeData]);

  const updateResume = useCallback(
    (updater: (prev: ResumeDataModel) => ResumeDataModel) => {
      setResumeData((prev) => updater(prev));
      setIsDirty(true);
      setSaveFeedback(null);
    },
    [],
  );

  const updateTemplate = useCallback(
    (updater: (prev: ResumeTemplateSettings) => ResumeTemplateSettings) => {
      setTemplateSettings((prev) => updater(prev));
      setIsDirty(true);
      setSaveFeedback(null);
    },
    [],
  );

  // Trigger live HTML or PDF preview with debounce (instant ~15ms via Typst Rust inside Tauri)
  useEffect(() => {
    const useTauriTypst = isTauri() && pdfEnginePref !== "playwright";
    const debounceMs =
      previewMode === "html" ? 200 : useTauriTypst ? 110 : 550;
    const seq = ++previewSeqRef.current;

    const timer = window.setTimeout(() => {
      previewAbortRef.current?.abort();
      const controller = new AbortController();
      previewAbortRef.current = controller;

      if (previewMode === "html") {
        setHtmlLoading(true);
        setHtmlError(null);
        void api
          .previewMasterResumeHtml(
            slot.slot,
            {
              structured_data: resumeData,
              template_settings: templateSettings,
            },
            controller.signal,
          )
          .then((res) => {
            if (!controller.signal.aborted && seq === previewSeqRef.current) {
              setPreviewHtml(res.html);
            }
          })
          .catch((err) => {
            if (controller.signal.aborted || seq !== previewSeqRef.current) return;
            setHtmlError(
              err instanceof ApiError
                ? err.message
                : err instanceof Error
                  ? err.message
                  : "Falha ao renderizar preview HTML.",
            );
          })
          .finally(() => {
            if (!controller.signal.aborted && seq === previewSeqRef.current) {
              setHtmlLoading(false);
            }
          });
      } else {
        setPdfLoading(true);
        setPdfError(null);
        const renderPdf = async () => {
          const started = performance.now();
          if (useTauriTypst) {
            try {
              const localBytes = await renderResumePdfTypst({
                resumeData,
                templateSettings,
                lang: slot.slot,
              });
              if (localBytes && localBytes.byteLength > 0) {
                const ms = Math.max(1, Math.round(performance.now() - started));
                if (!controller.signal.aborted && seq === previewSeqRef.current) {
                  setPdfBytes(localBytes);
                  setPdfEngineBadge(`Typst Rust · ${ms} ms`);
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
          const ms = Math.max(1, Math.round(performance.now() - started));
          if (!controller.signal.aborted && seq === previewSeqRef.current) {
            setPdfBytes(bytes);
            setPdfEngineBadge(
              pdfEnginePref === "playwright"
                ? `Playwright · ${ms} ms`
                : `Backend · ${ms} ms`,
            );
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
      }
    }, debounceMs);

    return () => {
      window.clearTimeout(timer);
    };
  }, [
    previewMode,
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

  const handleApplyJson = useCallback(() => {
    try {
      const parsed = JSON.parse(jsonText);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        setJsonError("O JSON deve ser um objeto ResumeData válido.");
        return;
      }
      const next = coerceResumeData(parsed as Record<string, unknown>, slot.slot);
      setResumeData(next);
      setJsonError(null);
      setIsDirty(true);
      setSaveFeedback({
        kind: "ok",
        text: "JSON aplicado ao editor visual e ao preview.",
      });
    } catch (err) {
      setJsonError(
        err instanceof Error ? err.message : "Erro de sintaxe no JSON.",
      );
    }
  }, [jsonText, slot.slot]);

  const handleSave = useCallback(
    async (markReady: boolean) => {
      setSaving(true);
      setSaveFeedback(null);
      try {
        const res = await api.updateMasterResume(slot.slot, {
          title: title.trim() || slot.label,
          structured_data: resumeData,
          template_settings: templateSettings,
          mark_ready: markReady,
        });
        setSlotStatus(res.slot.status);
        setIsDirty(false);
        setSaveFeedback({
          kind: "ok",
          text: markReady
            ? `${slot.label} salvo e marcado como Pronto para o build-cv!`
            : `Rascunho de ${slot.label} salvo (aguardando revisão).`,
        });
        await onSaved(res.slot);
      } catch (err) {
        setSaveFeedback({
          kind: "error",
          text:
            err instanceof ApiError
              ? err.message
              : err instanceof Error
                ? err.message
                : "Falha ao salvar o currículo Master.",
        });
      } finally {
        setSaving(false);
      }
    },
    [onSaved, resumeData, slot.label, slot.slot, templateSettings, title],
  );

  const handleDownloadPdf = useCallback(() => {
    if (!pdfBytes) return;
    const blob = new Blob([pdfBytes.slice()], { type: "application/pdf" });
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = `master_${slot.slot}.pdf`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  }, [pdfBytes, slot.slot]);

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
              const isOver =
                dragOverItem?.group === group && dragOverItem.index === expIdx;
              return (
                <div
                  key={`exp-${exp.id}-${expIdx}`}
                  draggable
                  onDragStart={(e) => {
                    e.stopPropagation();
                    setDragItem({ group, index: expIdx });
                    e.dataTransfer.effectAllowed = "move";
                  }}
                  onDragOver={(e) => {
                    if (dragItem?.group !== group) return;
                    e.preventDefault();
                    e.stopPropagation();
                    setDragOverItem({ group, index: expIdx });
                  }}
                  onDrop={(e) => {
                    if (dragItem?.group !== group) return;
                    e.preventDefault();
                    e.stopPropagation();
                    updateResume((prev) => ({
                      ...prev,
                      workExperience: reorderList(
                        prev.workExperience,
                        dragItem.index,
                        expIdx,
                      ),
                    }));
                    setDragItem(null);
                    setDragOverItem(null);
                  }}
                  onDragEnd={() => {
                    setDragItem(null);
                    setDragOverItem(null);
                  }}
                  className={`rounded-[var(--radius-control)] border bg-canvas p-3 transition-colors ${
                    isOver ? "border-accent ring-1 ring-accent/40" : "border-hairline"
                  }`}
                >
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-medium text-ink-secondary">
                      <GripVertical className="h-3.5 w-3.5 cursor-grab text-ink-muted" />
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
                      const bOver =
                        dragOverItem?.group === bGroup &&
                        dragOverItem.index === bIdx;
                      const style = exp.descriptionStyles?.[bIdx] ?? "bullet";
                      return (
                        <div
                          key={`${bGroup}-${bIdx}`}
                          draggable
                          onDragStart={(e) => {
                            e.stopPropagation();
                            setDragItem({ group: bGroup, index: bIdx });
                            e.dataTransfer.effectAllowed = "move";
                          }}
                          onDragOver={(e) => {
                            if (dragItem?.group !== bGroup) return;
                            e.preventDefault();
                            e.stopPropagation();
                            setDragOverItem({ group: bGroup, index: bIdx });
                          }}
                          onDrop={(e) => {
                            if (dragItem?.group !== bGroup) return;
                            e.preventDefault();
                            e.stopPropagation();
                            updateResume((prev) => ({
                              ...prev,
                              workExperience: prev.workExperience.map((item, i) => {
                                if (i !== expIdx) return item;
                                const nextDesc = reorderList(
                                  item.description,
                                  dragItem.index,
                                  bIdx,
                                );
                                const nextStyles = reorderList(
                                  alignStyles(
                                    item.description,
                                    item.descriptionStyles,
                                  ),
                                  dragItem.index,
                                  bIdx,
                                );
                                return {
                                  ...item,
                                  description: nextDesc,
                                  descriptionStyles: nextStyles,
                                };
                              }),
                            }));
                            setDragItem(null);
                            setDragOverItem(null);
                          }}
                          onDragEnd={() => {
                            setDragItem(null);
                            setDragOverItem(null);
                          }}
                          className={`flex items-start gap-1.5 rounded-[var(--radius-control)] border p-1 ${
                            bOver
                              ? "border-accent bg-accent-subtle/20"
                              : "border-transparent"
                          }`}
                        >
                          <GripVertical className="mt-1.5 h-3.5 w-3.5 shrink-0 cursor-grab text-ink-muted" />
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
              const isOver =
                dragOverItem?.group === group && dragOverItem.index === eduIdx;
              return (
                <div
                  key={`edu-${edu.id}-${eduIdx}`}
                  draggable
                  onDragStart={(e) => {
                    e.stopPropagation();
                    setDragItem({ group, index: eduIdx });
                    e.dataTransfer.effectAllowed = "move";
                  }}
                  onDragOver={(e) => {
                    if (dragItem?.group !== group) return;
                    e.preventDefault();
                    e.stopPropagation();
                    setDragOverItem({ group, index: eduIdx });
                  }}
                  onDrop={(e) => {
                    if (dragItem?.group !== group) return;
                    e.preventDefault();
                    e.stopPropagation();
                    updateResume((prev) => ({
                      ...prev,
                      education: reorderList(
                        prev.education,
                        dragItem.index,
                        eduIdx,
                      ),
                    }));
                    setDragItem(null);
                    setDragOverItem(null);
                  }}
                  onDragEnd={() => {
                    setDragItem(null);
                    setDragOverItem(null);
                  }}
                  className={`rounded-[var(--radius-control)] border bg-canvas p-3 ${
                    isOver ? "border-accent ring-1 ring-accent/40" : "border-hairline"
                  }`}
                >
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs text-ink-secondary">
                      <GripVertical className="h-3.5 w-3.5 cursor-grab text-ink-muted" />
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
              const isOver =
                dragOverItem?.group === group && dragOverItem.index === projIdx;
              return (
                <div
                  key={`proj-${proj.id}-${projIdx}`}
                  draggable
                  onDragStart={(e) => {
                    e.stopPropagation();
                    setDragItem({ group, index: projIdx });
                    e.dataTransfer.effectAllowed = "move";
                  }}
                  onDragOver={(e) => {
                    if (dragItem?.group !== group) return;
                    e.preventDefault();
                    e.stopPropagation();
                    setDragOverItem({ group, index: projIdx });
                  }}
                  onDrop={(e) => {
                    if (dragItem?.group !== group) return;
                    e.preventDefault();
                    e.stopPropagation();
                    updateResume((prev) => ({
                      ...prev,
                      personalProjects: reorderList(
                        prev.personalProjects,
                        dragItem.index,
                        projIdx,
                      ),
                    }));
                    setDragItem(null);
                    setDragOverItem(null);
                  }}
                  onDragEnd={() => {
                    setDragItem(null);
                    setDragOverItem(null);
                  }}
                  className={`rounded-[var(--radius-control)] border bg-canvas p-3 ${
                    isOver ? "border-accent ring-1 ring-accent/40" : "border-hairline"
                  }`}
                >
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs text-ink-secondary">
                      <GripVertical className="h-3.5 w-3.5 cursor-grab text-ink-muted" />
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
                    {proj.description.map((bullet, bIdx) => (
                      <div key={`p-${projIdx}-b-${bIdx}`} className="flex items-start gap-1.5">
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
                    ))}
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
                const isOver =
                  dragOverItem?.group === group && dragOverItem.index === sIdx;
                return (
                  <div
                    key={`skill-${sIdx}`}
                    draggable
                    onDragStart={(e) => {
                      e.stopPropagation();
                      setDragItem({ group, index: sIdx });
                      e.dataTransfer.effectAllowed = "move";
                    }}
                    onDragOver={(e) => {
                      if (dragItem?.group !== group) return;
                      e.preventDefault();
                      e.stopPropagation();
                      setDragOverItem({ group, index: sIdx });
                    }}
                    onDrop={(e) => {
                      if (dragItem?.group !== group) return;
                      e.preventDefault();
                      e.stopPropagation();
                      updateResume((prev) => ({
                        ...prev,
                        additional: {
                          ...prev.additional,
                          technicalSkills: reorderList(
                            prev.additional.technicalSkills,
                            dragItem.index,
                            sIdx,
                          ),
                        },
                      }));
                      setDragItem(null);
                      setDragOverItem(null);
                    }}
                    onDragEnd={() => {
                      setDragItem(null);
                      setDragOverItem(null);
                    }}
                    className={`flex items-center gap-1.5 rounded-[var(--radius-control)] border p-0.5 ${
                      isOver ? "border-accent bg-accent-subtle/20" : "border-transparent"
                    }`}
                  >
                    <GripVertical className="h-3.5 w-3.5 shrink-0 cursor-grab text-ink-muted" />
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
              Seção personalizada vazia. Use a aba JSON para estrutura avançada.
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
        return (
          <p className="text-xs text-ink-muted">
            Esta seção personalizada ({custom.items?.length ?? 0} itens) pode ser
            reordenada aqui e editada em detalhes na aba JSON.
          </p>
        );
      }
    }
  };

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
            onClick={onClose}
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

      {saveFeedback && (
        <div
          role={saveFeedback.kind === "error" ? "alert" : "status"}
          className={`flex items-center gap-2 border-b px-5 py-2 text-xs ${
            saveFeedback.kind === "ok"
              ? "border-status-ok/30 bg-status-ok/10 text-status-ok"
              : "border-status-err/30 bg-status-err/10 text-status-err-fg"
          }`}
        >
          {saveFeedback.kind === "ok" ? (
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
          ) : (
            <AlertCircle className="h-3.5 w-3.5 shrink-0" />
          )}
          <span>{saveFeedback.text}</span>
        </div>
      )}

      {/* Split-Screen Workspace */}
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-12">
        {/* Left Pane: Visual Drag-and-Drop Editor / Template Controls / JSON */}
        <div className="flex min-h-0 flex-col border-b border-hairline bg-surface-1 lg:col-span-6 lg:border-b-0 lg:border-r">
          <div
            role="tablist"
            aria-label="Modo de edição do currículo"
            className="flex items-center gap-1 border-b border-hairline bg-surface-2/60 px-4 py-2"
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
              <span>Template (swiss-single)</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={leftTab === "json"}
              onClick={() => setLeftTab("json")}
              className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-3 py-1.5 text-xs font-medium transition-colors ${
                leftTab === "json"
                  ? "bg-surface-1 text-ink-primary shadow-xs"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              <Braces className="h-3.5 w-3.5" />
              <span>JSON</span>
            </button>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto p-4">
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
                  const isDropTarget =
                    dragSectionKey !== null &&
                    dragSectionKey !== sec.key &&
                    dragOverSectionKey === sec.key;

                  return (
                    <section
                      key={sec.key}
                      data-section-key={sec.key}
                      draggable
                      onDragStart={(e) => {
                        if (dragItem !== null) return;
                        setDragSectionKey(sec.key);
                        e.dataTransfer.effectAllowed = "move";
                      }}
                      onDragOver={(e) => {
                        if (dragSectionKey === null || dragItem !== null) return;
                        e.preventDefault();
                        setDragOverSectionKey(sec.key);
                      }}
                      onDrop={(e) => {
                        if (dragSectionKey === null || dragItem !== null) return;
                        e.preventDefault();
                        const fromIdx = orderedSections.findIndex(
                          (s) => s.key === dragSectionKey,
                        );
                        if (fromIdx >= 0 && fromIdx !== secIdx) {
                          moveSection(fromIdx, secIdx);
                        }
                        setDragSectionKey(null);
                        setDragOverSectionKey(null);
                      }}
                      onDragEnd={() => {
                        setDragSectionKey(null);
                        setDragOverSectionKey(null);
                      }}
                      className={`rounded-[var(--radius-card)] border p-3.5 transition-colors ${
                        isDropTarget
                          ? "border-accent bg-accent-subtle/20 ring-1 ring-accent/40"
                          : sec.isVisible
                            ? "border-hairline bg-surface-2/35"
                            : "border-hairline bg-surface-2/15 opacity-65"
                      }`}
                    >
                      <div className="flex items-center gap-2">
                        <GripVertical
                          className="h-4 w-4 shrink-0 cursor-grab text-ink-muted"
                          aria-hidden="true"
                        />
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

            {/* TAB 2: Template Styling (swiss-single presets + controls) */}
            {leftTab === "template" && (
              <div className="space-y-5">
                {/* Style Presets */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold text-ink-primary">
                      Presets de estilo (`swiss-single`)
                    </h3>
                    <button
                      type="button"
                      onClick={() =>
                        updateTemplate(() =>
                          coerceTemplateSettings(
                            effectiveDefaultSettings,
                            FALLBACK_DEFAULT_TEMPLATE_SETTINGS,
                          ),
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[0.6875rem] text-ink-secondary hover:text-ink-primary"
                    >
                      <RotateCcw className="h-3 w-3" />
                      <span>Restaurar padrão</span>
                    </button>
                  </div>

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
                                preset.settings,
                                effectiveDefaultSettings,
                              ),
                            )
                          }
                          className={`flex flex-col rounded-[var(--radius-control)] border p-3 text-left transition-colors ${
                            active
                              ? "border-accent bg-accent-subtle/30"
                              : "border-hairline bg-canvas hover:border-accent/50"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-1">
                            <span className="text-xs font-semibold text-ink-primary">
                              {preset.label}
                            </span>
                            {active && (
                              <Check className="h-3.5 w-3.5 shrink-0 text-accent" />
                            )}
                          </div>
                          <p className="mt-1 text-[0.6875rem] leading-snug text-ink-secondary">
                            {preset.description}
                          </p>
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
                    <select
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
                    </select>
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
                        <select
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
                        </select>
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
                      <select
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
                      </select>
                    </div>
                    <div>
                      <label className="block text-[0.6875rem] text-ink-muted">
                        Fonte do corpo
                      </label>
                      <select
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
                      </select>
                    </div>
                    <div>
                      <label className="block text-[0.6875rem] text-ink-muted">
                        Tamanho base do texto
                      </label>
                      <select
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
                      </select>
                    </div>
                    <div>
                      <label className="block text-[0.6875rem] text-ink-muted">
                        Escala do cabeçalho
                      </label>
                      <select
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
                      </select>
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
                      <select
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
                        <option value="url">URL direta</option>
                        <option value="text">Texto simples</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-[0.6875rem] text-ink-muted">
                        Lista de Habilidades Técnicas
                      </label>
                      <select
                        value={templateSettings.listStyle.skills}
                        onChange={(e) =>
                          updateTemplate((prev) => ({
                            ...prev,
                            listStyle: {
                              ...prev.listStyle,
                              skills: e.target.value as ResumeListStyleMode,
                            },
                          }))
                        }
                        className="mt-0.5 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                      >
                        <option value="comma">Separadas por vírgula (ATS)</option>
                        <option value="pills">Pílulas / Tags</option>
                      </select>
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* TAB 3: Raw JSON Editor */}
            {leftTab === "json" && (
              <div className="flex h-full flex-col space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs text-ink-secondary">
                    Edição avançada direta do schema{" "}
                    <code className="font-mono">ResumeData</code>.
                  </p>
                  <button
                    type="button"
                    onClick={handleApplyJson}
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3 py-1 text-xs font-medium text-accent-contrast hover:opacity-90"
                  >
                    <Check className="h-3.5 w-3.5" />
                    <span>Aplicar JSON</span>
                  </button>
                </div>

                {jsonError && (
                  <div
                    role="alert"
                    className="flex items-center gap-2 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/10 px-3 py-2 text-xs text-status-err-fg"
                  >
                    <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                    <span>{jsonError}</span>
                  </div>
                )}

                <textarea
                  aria-label="JSON estruturado ResumeData"
                  value={jsonText}
                  onChange={(e) => {
                    setJsonText(e.target.value);
                    setJsonError(null);
                  }}
                  spellCheck={false}
                  className="min-h-[420px] flex-1 resize-y rounded-[var(--radius-control)] border border-hairline bg-canvas p-3 font-mono text-[0.75rem] leading-relaxed text-ink-primary focus:border-accent focus:outline-none"
                />
              </div>
            )}
          </div>
        </div>

        {/* Right Pane: Live Preview (PdfViewer + Instant HTML WYSIWYG) */}
        <div className="flex min-h-0 flex-col bg-surface-2/50 lg:col-span-6">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-1 px-4 py-2">
            <div
              role="tablist"
              aria-label="Modo de preview do currículo"
              className="flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-0.5"
            >
              <button
                type="button"
                role="tab"
                aria-selected={previewMode === "pdf"}
                onClick={() => setPreviewMode("pdf")}
                className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
                  previewMode === "pdf"
                    ? "bg-surface-1 text-ink-primary shadow-xs"
                    : "text-ink-secondary hover:text-ink-primary"
                }`}
              >
                <FileText className="h-3.5 w-3.5" />
                <span>Preview PDF</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={previewMode === "html"}
                onClick={() => setPreviewMode("html")}
                className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
                  previewMode === "html"
                    ? "bg-surface-1 text-ink-primary shadow-xs"
                    : "text-ink-secondary hover:text-ink-primary"
                }`}
              >
                <FileCode2 className="h-3.5 w-3.5" />
                <span>Preview HTML (instantâneo)</span>
              </button>
            </div>

            <div className="flex items-center gap-1.5">
              {previewMode === "pdf" && pdfEngineBadge && !pdfLoading && (
                <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-1.5 py-0.5 text-[0.65rem] text-ink-muted">
                  {pdfEngineBadge}
                </span>
              )}
              {(pdfLoading || htmlLoading) && (
                <span className="inline-flex items-center gap-1 text-[0.6875rem] text-ink-muted">
                  <Loader2 className="h-3 w-3 animate-spin text-accent" />
                  <span>Atualizando...</span>
                </span>
              )}
              <button
                type="button"
                onClick={() => setPreviewNonce((n) => n + 1)}
                title="Atualizar preview agora"
                className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[0.6875rem] font-medium text-ink-secondary hover:border-accent/40 hover:text-ink-primary"
              >
                <RefreshCw className="h-3 w-3" />
                <span>Atualizar</span>
              </button>
              {previewMode === "pdf" && pdfBytes && (
                <button
                  type="button"
                  onClick={handleDownloadPdf}
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[0.6875rem] font-medium text-ink-secondary hover:border-accent/40 hover:text-ink-primary"
                >
                  <Download className="h-3 w-3" />
                  <span>Baixar PDF</span>
                </button>
              )}
            </div>
          </div>

          <div className="relative flex min-h-0 flex-1 flex-col">
            {previewMode === "pdf" ? (
              pdfError ? (
                <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
                  <AlertTriangle className="h-6 w-6 text-status-warn" />
                  <div className="max-w-md space-y-1">
                    <p className="text-xs font-semibold text-ink-primary">
                      Não foi possível renderizar o PDF agora
                    </p>
                    <p className="text-xs text-ink-secondary">{pdfError}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setPreviewNonce((n) => n + 1)}
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-primary hover:border-accent/40"
                    >
                      Tentar novamente
                    </button>
                    <button
                      type="button"
                      onClick={() => setPreviewMode("html")}
                      className="rounded-[var(--radius-control)] bg-accent px-3 py-1.5 text-xs font-medium text-accent-contrast hover:opacity-90"
                    >
                      Usar Preview HTML (instantâneo)
                    </button>
                  </div>
                </div>
              ) : pdfBytes ? (
                <PdfViewer pdfBytes={pdfBytes} fill className="flex-1" />
              ) : (
                <div className="flex flex-1 items-center justify-center gap-2 text-xs text-ink-muted">
                  <Loader2 className="h-4 w-4 animate-spin text-accent" />
                  <span>Gerando preview PDF em swiss-single...</span>
                </div>
              )
            ) : htmlError ? (
              <div className="flex flex-1 items-center justify-center gap-2 p-6 text-xs text-status-err-fg">
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>{htmlError}</span>
              </div>
            ) : previewHtml ? (
              <div className="flex-1 overflow-auto p-4">
                <div className="mx-auto max-w-[820px] overflow-hidden rounded-[2px] border border-hairline bg-white shadow-md">
                  <iframe
                    title={`Preview HTML ao vivo de ${slot.label}`}
                    srcDoc={previewHtml}
                    sandbox=""
                    className="h-[1080px] w-full border-0 bg-white"
                  />
                </div>
              </div>
            ) : (
              <div className="flex flex-1 items-center justify-center gap-2 text-xs text-ink-muted">
                <Loader2 className="h-4 w-4 animate-spin text-accent" />
                <span>Carregando preview HTML...</span>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
