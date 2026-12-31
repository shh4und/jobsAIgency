import { ApiError } from "@/lib/api";
import type { CandidateProfile } from "@/lib/types";

export type ProfileTabId =
  | "identity"
  | "career"
  | "salary"
  | "diversity"
  | "rules"
  | "json";

export type ProfileSectionKey =
  | "other_links"
  | "summary"
  | "skills"
  | "experience"
  | "projects"
  | "education"
  | "languages"
  | "open_questions"
  | "advanced_rules"
  | "salary_advanced";

export type SalaryConditionalKey = "pj" | "usd" | "eur";

export interface ProfileFieldTarget {
  tab: ProfileTabId;
  elementId?: string;
  section?: ProfileSectionKey;
  salaryToggle?: SalaryConditionalKey;
}

export interface ParsedValidationIssue {
  text: string;
  loc: Array<string | number>;
  target?: ProfileFieldTarget;
}

export interface ParsedApiError {
  message: string;
  issues: ParsedValidationIssue[];
}

interface PydanticIssue {
  loc?: Array<string | number>;
  msg?: string;
  type?: string;
}

export interface ProfileTabMeta {
  id: ProfileTabId;
  label: string;
  shortLabel: string;
}

export const PROFILE_TABS: ReadonlyArray<ProfileTabMeta> = [
  { id: "identity", label: "Identidade & Links", shortLabel: "Identidade" },
  { id: "career", label: "Carreira & Experiência", shortLabel: "Carreira" },
  {
    id: "salary",
    label: "Salário & Disponibilidade",
    shortLabel: "Salário",
  },
  { id: "diversity", label: "Diversidade", shortLabel: "Diversidade" },
  { id: "rules", label: "Regras & Q&A", shortLabel: "Regras & Q&A" },
  { id: "json", label: "JSON", shortLabel: "JSON" },
];

export function resolveEssentialCheckTarget(
  checkId: string,
  profile: CandidateProfile | null,
): ProfileFieldTarget {
  switch (checkId) {
    case "personal.full_name":
      return { tab: "identity", elementId: "profile-field-personal-full_name" };
    case "personal.email":
      return { tab: "identity", elementId: "profile-field-personal-email" };
    case "personal.phone":
      return { tab: "identity", elementId: "profile-field-personal-phone" };
    case "personal.city_state": {
      const cityFilled = Boolean(profile?.personal?.city?.trim());
      return {
        tab: "identity",
        elementId: cityFilled
          ? "profile-field-personal-state"
          : "profile-field-personal-city",
      };
    }
    case "personal.zip_code":
      return { tab: "identity", elementId: "profile-field-personal-zip_code" };
    case "tech_stack.primary_role":
      return {
        tab: "career",
        elementId: "profile-field-tech_stack-primary_role",
      };
    case "tech_stack.skills": {
      const hasFirstSkill = Boolean(profile?.tech_stack?.skills?.length);
      return {
        tab: "career",
        section: "skills",
        elementId: hasFirstSkill
          ? "profile-skill-0-name"
          : "profile-action-add-skill",
      };
    }
    case "career.history": {
      const experiences = profile?.experience ?? [];
      const badExpIdx = experiences.findIndex(
        (item) =>
          !item.role?.trim() ||
          !item.company?.trim() ||
          !item.start_date?.trim(),
      );
      if (badExpIdx >= 0) {
        const badExp = experiences[badExpIdx];
        const suffix = !badExp.role?.trim()
          ? "role"
          : !badExp.company?.trim()
            ? "company"
            : "start_date";
        return {
          tab: "career",
          section: "experience",
          elementId: `profile-exp-${badExpIdx}-${suffix}`,
        };
      }
      const educations = profile?.education ?? [];
      const badEduIdx = educations.findIndex(
        (item) =>
          !item.institution?.trim() ||
          !item.degree?.trim() ||
          !item.start_date?.trim(),
      );
      if (badEduIdx >= 0) {
        const badEdu = educations[badEduIdx];
        const suffix = !badEdu.institution?.trim()
          ? "institution"
          : !badEdu.degree?.trim()
            ? "degree"
            : "start_date";
        return {
          tab: "career",
          section: "education",
          elementId: `profile-edu-${badEduIdx}-${suffix}`,
        };
      }
      return {
        tab: "career",
        section: "experience",
        elementId: "profile-action-add-experience",
      };
    }
    case "location.work_models": {
      const hasCurrentLocation = Boolean(
        profile?.location?.current_location?.trim(),
      );
      return {
        tab: "salary",
        elementId: hasCurrentLocation
          ? "profile-field-location-work_models"
          : "profile-field-location-current_location",
      };
    }
    case "salary.contract_types":
      return {
        tab: "salary",
        elementId: "profile-field-salary-contract_types",
      };
    case "diversity.is_pcd":
      return {
        tab: "diversity",
        elementId: "profile-field-diversity-is_pcd",
      };
    case "strict_constraints.unknown_answer_policy":
      return {
        tab: "rules",
        elementId: "profile-field-strict_constraints-unknown_answer_policy",
      };
    default:
      return { tab: "identity" };
  }
}

export function resolvePydanticLocTarget(
  rawLoc: Array<string | number>,
): ProfileFieldTarget {
  const loc = rawLoc[0] === "body" ? rawLoc.slice(1) : rawLoc;
  const root = String(loc[0] ?? "");
  const field = loc[1] !== undefined ? String(loc[1]) : "";
  const subField = loc[2] !== undefined ? String(loc[2]) : "";

  if (root === "personal") {
    return {
      tab: "identity",
      elementId: field ? `profile-field-personal-${field}` : undefined,
    };
  }
  if (root === "links") {
    if (field === "other") {
      return {
        tab: "identity",
        section: "other_links",
        elementId: "profile-section-other_links",
      };
    }
    return {
      tab: "identity",
      elementId: field ? `profile-field-links-${field}` : undefined,
    };
  }
  if (root === "tech_stack") {
    if (field === "skills") {
      const idx = typeof loc[2] === "number" ? loc[2] : Number(loc[2]);
      const prop = loc[3] ? String(loc[3]) : "name";
      return {
        tab: "career",
        section: "skills",
        elementId: Number.isFinite(idx)
          ? `profile-skill-${idx}-${prop}`
          : "profile-section-skills",
      };
    }
    if (field === "certifications") {
      return {
        tab: "career",
        section: "skills",
        elementId: "profile-field-tech_stack-certifications",
      };
    }
    return {
      tab: "career",
      elementId: field ? `profile-field-tech_stack-${field}` : undefined,
    };
  }
  if (root === "target_seniority") {
    return {
      tab: "career",
      elementId: "profile-field-target_seniority",
    };
  }
  if (root === "summary") {
    return {
      tab: "career",
      section: "summary",
      elementId: "profile-field-summary",
    };
  }
  if (root === "experience") {
    const idx = typeof loc[1] === "number" ? loc[1] : Number(loc[1]);
    return {
      tab: "career",
      section: "experience",
      elementId: Number.isFinite(idx)
        ? `profile-exp-${idx}-${subField || "role"}`
        : "profile-section-experience",
    };
  }
  if (root === "projects") {
    const idx = typeof loc[1] === "number" ? loc[1] : Number(loc[1]);
    return {
      tab: "career",
      section: "projects",
      elementId: Number.isFinite(idx)
        ? `profile-proj-${idx}-${subField || "name"}`
        : "profile-section-projects",
    };
  }
  if (root === "education") {
    const idx = typeof loc[1] === "number" ? loc[1] : Number(loc[1]);
    return {
      tab: "career",
      section: "education",
      elementId: Number.isFinite(idx)
        ? `profile-edu-${idx}-${subField || "institution"}`
        : "profile-section-education",
    };
  }
  if (root === "languages") {
    const idx = typeof loc[1] === "number" ? loc[1] : Number(loc[1]);
    return {
      tab: "career",
      section: "languages",
      elementId: Number.isFinite(idx)
        ? `profile-lang-${idx}-${subField || "language"}`
        : "profile-section-languages",
    };
  }
  if (root === "salary") {
    let salaryToggle: SalaryConditionalKey | undefined;
    let section: ProfileSectionKey | undefined;
    if (
      field.startsWith("pj_") ||
      field === "has_active_cnpj" ||
      field === "has_pj_experience"
    ) {
      salaryToggle = "pj";
    } else if (field.startsWith("usd_")) {
      salaryToggle = "usd";
    } else if (field.startsWith("eur_")) {
      salaryToggle = "eur";
    } else if (
      field === "accept_min_offer_above" ||
      field === "last_remuneration" ||
      field === "last_benefits" ||
      field === "prefer_not_disclose_last_salary" ||
      field === "max_salary_multiplier_hitl"
    ) {
      section = "salary_advanced";
    }
    return {
      tab: "salary",
      salaryToggle,
      section,
      elementId: field ? `profile-field-salary-${field}` : undefined,
    };
  }
  if (root === "location") {
    return {
      tab: "salary",
      elementId: field ? `profile-field-location-${field}` : undefined,
    };
  }
  if (root === "diversity") {
    return {
      tab: "diversity",
      elementId: field
        ? `profile-field-diversity-${field}`
        : "profile-field-diversity-is_pcd",
    };
  }
  if (root === "strict_constraints") {
    const advancedFields = new Set([
      "require_human_review_for",
      "forbidden_actions",
      "fixed_answers",
      "rules",
    ]);
    return {
      tab: "rules",
      section: advancedFields.has(field) ? "advanced_rules" : undefined,
      elementId: field
        ? `profile-field-strict_constraints-${field}`
        : undefined,
    };
  }
  if (root === "open_questions") {
    return {
      tab: "rules",
      section: "open_questions",
      elementId: "profile-section-open_questions",
    };
  }
  return { tab: "json" };
}

export function parseProfileApiError(err: unknown): ParsedApiError {
  if (err instanceof ApiError) {
    const issues: ParsedValidationIssue[] = [];
    if (Array.isArray(err.details)) {
      for (const raw of err.details) {
        if (raw && typeof raw === "object") {
          const item = raw as PydanticIssue;
          const loc = Array.isArray(item.loc) ? item.loc : [];
          const locStr = loc
            .filter((part, idx) => !(idx === 0 && part === "body"))
            .map(String)
            .join(".");
          const msg = item.msg ?? JSON.stringify(raw);
          issues.push({
            text: locStr ? `${locStr}: ${msg}` : msg,
            loc,
            target: loc.length > 0 ? resolvePydanticLocTarget(loc) : undefined,
          });
        } else {
          issues.push({ text: String(raw), loc: [] });
        }
      }
    } else if (typeof err.details === "string" && err.details.trim()) {
      issues.push({ text: err.details.trim(), loc: [] });
    } else if (err.details && typeof err.details === "object") {
      issues.push({ text: JSON.stringify(err.details), loc: [] });
    }
    return {
      message: `${err.message} (HTTP ${err.status})`,
      issues,
    };
  }
  if (err instanceof Error) {
    return { message: err.message, issues: [] };
  }
  return { message: "Erro inesperado ao comunicar com o servidor.", issues: [] };
}

export function focusAndScrollProfileField(elementId: string): boolean {
  const el = document.getElementById(elementId);
  if (!el) return false;

  if (typeof el.scrollIntoView === "function") {
    el.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  const focusable =
    el.matches("input, select, textarea, button, [tabindex]")
      ? el
      : el.querySelector<HTMLElement>(
          'input, select, textarea, button:not([disabled]), [tabindex]:not([tabindex="-1"])',
        );

  if (focusable && typeof focusable.focus === "function") {
    focusable.focus();
  }
  return true;
}
