# Copyright 2024-2026 Resume-Matcher Contributors
# Modifications Copyright 2026 job-agent Contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Modified from upstream Resume-Matcher (apps/backend/app/services/improver.py,
# refiner.py, tailoring.py) into a linear, FastAPI/DB/LiteLLM-free tailoring
# pipeline running natively inside job-agent.

"""Motor linear de tailoring: extração de keywords, diffs verificados, refinamento e ATS."""

from __future__ import annotations

import copy
import json
import logging
import re
from collections import Counter
from collections.abc import Sequence
from typing import Any

from src.resume.engine.ats import compute_ats_score
from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.prompts import (
    AI_PHRASE_BLACKLIST,
    AI_PHRASE_REPLACEMENTS,
    DEFAULT_IMPROVE_PROMPT_ID,
    DIFF_IMPROVE_PROMPT,
    DIFF_STRATEGY_INSTRUCTIONS,
    EXTRACT_KEYWORDS_PROMPT,
    KEYWORD_INJECTION_PROMPT,
    SKILL_TARGET_PLAN_PROMPT,
    get_language_name,
)
from src.resume.engine.resume_preservation import (
    finalize_ai_resume,
    pair_with_source,
)
from src.resume.engine.safety_nets import (
    preserve_original_skills,
    preserve_personal_info,
    protect_custom_sections,
    restore_original_dates,
)
from src.resume.engine.schemas import (
    SKILL_ROW_BREAK,
    AlignmentReport,
    AlignmentViolation,
    ATSScoreRecord,
    ImproveDiffResult,
    KeywordGapAnalysis,
    RefinementConfig,
    RefinementResult,
    ResumeChange,
    ResumeData,
    TailoringResult,
    has_skill_row_layout,
    normalize_resume_data,
    skill_names,
    skills_end_in_open_label,
)
from src.resume.engine.text_match import (
    ats_keyword_in_text,
    keyword_in_text,
    normalize_skill_key,
)

logger = logging.getLogger(__name__)

_INJECTION_PATTERNS: tuple[str, ...] = (
    r"ignore\s+(?:all\s+)?(?:previous|above|prior)\s+instructions?",
    r"disregard\s+(?:all\s+)?(?:previous|above|prior)\s+instructions?",
    r"you\s+are\s+now\s+(?:a|an)\s+",
    r"<\|\s*(?:im_start|im_end|system|assistant|user)\s*\|>",
)

_PATH_SEGMENT_RE = re.compile(r"([a-zA-Z_]+)(?:\[(\d+)\])?")
_ALLOWED_PATH_PATTERNS = (
    re.compile(r"^summary$"),
    re.compile(r"^workExperience\[\d+\]\.description(\[\d+\])?$"),
    re.compile(r"^personalProjects\[\d+\]\.description(\[\d+\])?$"),
    re.compile(r"^education\[\d+\]\.description$"),
    re.compile(r"^additional\.technicalSkills$"),
    re.compile(r"^additional\.languages$"),
    re.compile(r"^additional\.certificationsTraining$"),
    re.compile(r"^additional\.awards$"),
)
_BLOCKED_PATH_PREFIXES = frozenset({"personalInfo", "customSections", "sectionMeta"})
_BLOCKED_FIELD_NAMES = frozenset(
    {
        "years", "company", "institution", "title", "degree", "name", "role",
        "github", "website", "location", "id",
    }
)
_METRIC_RE = re.compile(r"(?<!\d)\d+[%x]|\$\d+")
_BULLET_LIST_PATH_RE = re.compile(
    r"^(?:workExperience|personalProjects)\[\d+\]\.description$"
)
_GROUPED_SKILL_LINE_RE = re.compile(r"^\s*([^,:：，、]{1,50})\s*[:：]\s*\S")

_SHOWN_TARGETS_HEADING = (
    "Shown by the resume (you may use these words in the summary and bullets, "
    "where the text already demonstrates them):"
)
_JD_ONLY_TARGETS_HEADING = (
    "NOT shown by the resume (the only allowed use is add_skill on "
    "additional.technicalSkills; never in the summary or any description):"
)

_PLURAL_REPLACEMENTS: dict[str, str] = {
    "paradigm": "approaches",
    "deep dive": "analyses",
    "bandwidth": "capacities",
    "low-hanging fruit": "quick wins",
    "move the needle": "make progress",
}


# --------------------------------------------------------------------------- #
# Sanitização e validadores de resposta LLM
# --------------------------------------------------------------------------- #
def sanitize_user_input(text: str) -> str:
    sanitized = text
    for pattern in _INJECTION_PATTERNS:
        sanitized = re.sub(pattern, "[REDACTED]", sanitized, flags=re.IGNORECASE)
    return sanitized


def _validate_string_list_field(result: dict[str, Any], field: str) -> list[str]:
    value = result.get(field)
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"Field '{field}' must be a list of strings")
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _validate_keyword_result(result: dict[str, Any]) -> dict[str, Any]:
    validated = dict(result)
    for field in (
        "required_skills",
        "preferred_skills",
        "keywords",
        "experience_requirements",
        "education_requirements",
        "key_responsibilities",
    ):
        validated[field] = _validate_string_list_field(result, field)
    validated["company"] = str(result.get("company") or "").strip()
    validated["role"] = str(result.get("role") or "").strip()
    validated["seniority_level"] = str(result.get("seniority_level") or "").strip()
    try:
        validated["experience_years"] = int(result.get("experience_years") or 0)
    except (TypeError, ValueError):
        validated["experience_years"] = 0
    return validated


def _validate_diff_result(result: dict[str, Any]) -> dict[str, Any]:
    if "changes" not in result:
        raise ValueError("LLM diff response is missing 'changes'")
    return ImproveDiffResult.model_validate(result).model_dump()


def _validate_skill_plan_result(result: dict[str, Any]) -> dict[str, Any]:
    raw_targets = result.get("target_skills")
    if not isinstance(raw_targets, list):
        raise ValueError("LLM skill plan requires a 'target_skills' list")
    normalized: list[dict[str, str]] = []
    for target in raw_targets:
        if isinstance(target, str):
            skill, reason = target.strip(), ""
        elif isinstance(target, dict):
            raw_skill = target.get("skill")
            raw_reason = target.get("reason", "")
            if not isinstance(raw_skill, str) or not isinstance(raw_reason, str):
                raise ValueError("Skill targets require text skill and reason fields")
            skill, reason = raw_skill.strip(), raw_reason.strip()
        else:
            raise ValueError("Skill targets must be strings or objects")
        if skill:
            normalized.append({"skill": skill, "reason": reason})
    return {
        "target_skills": normalized,
        "strategy_notes": str(result.get("strategy_notes") or "").strip(),
    }


# --------------------------------------------------------------------------- #
# Extração de texto e cálculo de keyword match
# --------------------------------------------------------------------------- #
def extract_all_resume_text(data: dict[str, Any]) -> str:
    parts: list[str] = []
    if data.get("summary"):
        parts.append(str(data["summary"]))
    for exp in data.get("workExperience", []):
        if isinstance(exp, dict):
            parts.append(str(exp.get("title", "")))
            parts.append(str(exp.get("company", "")))
            desc = exp.get("description", [])
            if isinstance(desc, list):
                parts.extend(str(d) for d in desc)
    for edu in data.get("education", []):
        if isinstance(edu, dict):
            parts.append(str(edu.get("degree", "")))
            parts.append(str(edu.get("institution", "")))
            if edu.get("description"):
                parts.append(str(edu["description"]))
    for proj in data.get("personalProjects", []):
        if isinstance(proj, dict):
            parts.append(str(proj.get("name", "")))
            parts.append(str(proj.get("role", "")))
            desc = proj.get("description", [])
            if isinstance(desc, list):
                parts.extend(str(d) for d in desc)
    additional = data.get("additional", {})
    if isinstance(additional, dict):
        for k in ("technicalSkills", "certificationsTraining", "languages", "awards"):
            vals = additional.get(k, [])
            if isinstance(vals, list):
                parts.extend(str(v) for v in vals)
    custom_sections = data.get("customSections", {})
    if isinstance(custom_sections, dict):
        for section in custom_sections.values():
            if not isinstance(section, dict):
                continue
            st = section.get("sectionType", "")
            if st == "itemList":
                for item in section.get("items", []) or []:
                    if isinstance(item, dict):
                        parts.append(str(item.get("title", "")))
                        parts.append(str(item.get("subtitle", "")))
                        desc = item.get("description", [])
                        if isinstance(desc, list):
                            parts.extend(str(d) for d in desc)
                        elif isinstance(desc, str):
                            parts.append(desc)
            elif st == "text" and isinstance(section.get("text"), str):
                parts.append(section["text"])
            elif st == "stringList" and isinstance(section.get("strings"), list):
                parts.extend(str(i) for i in section["strings"])
    return " ".join(p for p in parts if p)


def job_keyword_terms(jd_keywords: dict[str, Any]) -> list[str]:
    terms: dict[str, None] = {}
    for field in ("required_skills", "preferred_skills", "keywords"):
        for term in jd_keywords.get(field) or []:
            if isinstance(term, str) and term.strip():
                terms.setdefault(term.strip(), None)
    return list(terms)


def calculate_keyword_match(resume: dict[str, Any], jd_keywords: dict[str, Any]) -> float:
    resume_text = extract_all_resume_text(resume).lower()
    all_keywords = job_keyword_terms(jd_keywords)
    if not all_keywords:
        return 0.0
    matched = sum(1 for kw in all_keywords if ats_keyword_in_text(kw, resume_text))
    return (matched / len(all_keywords)) * 100.0


def analyze_keyword_gaps(
    jd_keywords: dict[str, Any],
    tailored: dict[str, Any],
    master: dict[str, Any],
) -> KeywordGapAnalysis:
    tailored_text = extract_all_resume_text(tailored).lower()
    master_text = extract_all_resume_text(master).lower()
    all_jd_keywords = job_keyword_terms(jd_keywords)

    missing: list[str] = []
    injectable: list[str] = []
    non_injectable: list[str] = []
    for kw in all_jd_keywords:
        if not ats_keyword_in_text(kw, tailored_text):
            missing.append(kw)
            if ats_keyword_in_text(kw, master_text):
                injectable.append(kw)
            else:
                non_injectable.append(kw)

    total = len(all_jd_keywords) if all_jd_keywords else 1
    return KeywordGapAnalysis(
        missing_keywords=missing,
        injectable_keywords=injectable,
        non_injectable_keywords=non_injectable,
        current_match_percentage=(total - len(missing)) / total * 100.0,
        potential_match_percentage=(total - len(non_injectable)) / total * 100.0,
    )


# --------------------------------------------------------------------------- #
# Path resolution & 4-gate apply_diffs
# --------------------------------------------------------------------------- #
def _is_path_allowed(path: str) -> bool:
    return any(p.match(path) for p in _ALLOWED_PATH_PATTERNS)


def _is_path_blocked(path: str) -> bool:
    for prefix in _BLOCKED_PATH_PREFIXES:
        if path == prefix or path.startswith(prefix + ".") or path.startswith(prefix + "["):
            return True
    segments = path.split(".")
    if segments:
        field_name = re.sub(r"\[\d+\]$", "", segments[-1])
        if field_name in _BLOCKED_FIELD_NAMES and field_name != "description":
            return True
    if path.startswith("education") and not re.match(r"^education\[\d+\]\.description$", path):
        return True
    return False


def resolve_path(data: dict[str, Any], path: str) -> tuple[Any, bool]:
    current: Any = data
    for seg in _PATH_SEGMENT_RE.finditer(path):
        key = seg.group(1)
        idx_str = seg.group(2)
        if not isinstance(current, dict) or key not in current:
            return None, False
        current = current[key]
        if idx_str is not None:
            idx = int(idx_str)
            if not isinstance(current, list) or idx < 0 or idx >= len(current):
                return None, False
            current = current[idx]
    return current, True


def _set_at_path(data: dict[str, Any], path: str, value: Any) -> bool:
    segments = list(_PATH_SEGMENT_RE.finditer(path))
    if not segments:
        return False
    current: Any = data
    for seg in segments[:-1]:
        key, idx_str = seg.group(1), seg.group(2)
        if not isinstance(current, dict) or key not in current:
            return False
        current = current[key]
        if idx_str is not None:
            idx = int(idx_str)
            if not isinstance(current, list) or idx < 0 or idx >= len(current):
                return False
            current = current[idx]
    last = segments[-1]
    key, idx_str = last.group(1), last.group(2)
    if idx_str is not None:
        if not isinstance(current, dict) or key not in current:
            return False
        target = current[key]
        idx = int(idx_str)
        if not isinstance(target, list) or idx < 0 or idx >= len(target):
            return False
        target[idx] = value
    else:
        if not isinstance(current, dict):
            return False
        current[key] = value
    return True


def _verify_original_matches(actual: Any, expected: str | list[str] | None) -> bool:
    if not isinstance(expected, str) or not isinstance(actual, str):
        return False
    return actual.strip().casefold() == expected.strip().casefold()


def _skill_group_prefix(item: str) -> str | None:
    match = _GROUPED_SKILL_LINE_RE.match(item)
    if not match:
        return None
    label = re.sub(r"\s+", " ", match.group(1)).strip().casefold()
    return label or None


def _build_allowed_skill_target_keys(
    allowed_skill_targets: Sequence[dict[str, Any] | str] | None,
) -> set[str]:
    keys: set[str] = set()
    for target in allowed_skill_targets or []:
        skill = target if isinstance(target, str) else (
            str(target.get("skill", "")) if isinstance(target, dict) else ""
        )
        if skill.strip():
            keys.add(normalize_skill_key(skill))
    return keys


def merge_unsupported_skills(
    unsupported_skills: Sequence[str],
    forbidden_skills: Sequence[str] = (),
) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for raw in (*unsupported_skills, *forbidden_skills):
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned:
            continue
        key = normalize_skill_key(cleaned) or cleaned.casefold()
        if key not in seen:
            seen.add(key)
            merged.append(cleaned)
    return merged


def _matches_forbidden_skill(
    skill: str, forbidden_skills: Sequence[str], forbidden_keys: set[str]
) -> bool:
    if not forbidden_skills:
        return False
    norm = normalize_skill_key(skill)
    if norm and norm in forbidden_keys:
        return True
    return any(
        keyword_in_text(f, skill)
        for f in forbidden_skills
        if isinstance(f, str) and f.strip()
    )


def _names_unsupported_skill(
    change: ResumeChange, unsupported_skills: Sequence[str]
) -> bool:
    if not isinstance(change.value, str) or change.path.startswith("additional."):
        return False
    return any(keyword_in_text(skill, change.value) for skill in unsupported_skills)


def _bullet_order(source_rows: list[Any], proposed: list[Any]) -> list[int] | None:
    if len(proposed) != len(source_rows) or not all(isinstance(i, str) for i in proposed):
        return None
    remaining: dict[str, list[int]] = {}
    for idx, row in enumerate(source_rows):
        if not isinstance(row, str):
            return None
        remaining.setdefault(row.strip().casefold(), []).append(idx)
    order: list[int] = []
    for item in proposed:
        bucket = remaining.get(item.strip().casefold())
        if not bucket:
            return None
        order.append(bucket.pop(0))
    return order


def _apply_bullet_order(result: dict[str, Any], path: str, order: list[int]) -> bool:
    entry_path = path.rsplit(".", 1)[0]
    entry, resolved = resolve_path(result, entry_path)
    if not resolved or not isinstance(entry, dict):
        return False
    rows = entry.get("description")
    if not isinstance(rows, list) or len(rows) != len(order):
        return False
    entry["description"] = [rows[i] for i in order]
    styles = entry.get("descriptionStyles")
    if isinstance(styles, list) and len(styles) == len(order):
        entry["descriptionStyles"] = [styles[i] for i in order]
    return True


def apply_diffs(
    original: dict[str, Any],
    changes: list[ResumeChange],
    allowed_skill_targets: Sequence[dict[str, Any] | str] | None = None,
    *,
    allow_bullet_reorder: bool = False,
    unsupported_skills: Sequence[str] = (),
    forbidden_skills: Sequence[str] = (),
) -> tuple[dict[str, Any], list[ResumeChange], list[ResumeChange]]:
    """Apply verified diffs through 4 deterministic gates."""
    result = copy.deepcopy(original)
    applied: list[ResumeChange] = []
    rejected: list[ResumeChange] = []
    allowed_skill_keys = _build_allowed_skill_target_keys(allowed_skill_targets)
    effective_unsupported = merge_unsupported_skills(unsupported_skills, forbidden_skills)
    forbidden_skill_keys = {
        normalize_skill_key(s)
        for s in forbidden_skills
        if isinstance(s, str) and s.strip()
    }
    bullet_orders: list[tuple[ResumeChange, list[int]]] = []

    for change in changes:
        path, action = change.path, change.action
        if not _is_path_allowed(path) or _is_path_blocked(path):
            rejected.append(change)
            continue

        actual_value, resolved = resolve_path(result, path)
        if not resolved:
            rejected.append(change)
            continue

        if action == "replace":
            if (
                not _verify_original_matches(actual_value, change.original)
                or not isinstance(change.value, str)
                or _names_unsupported_skill(change, effective_unsupported)
                or not _set_at_path(result, path, change.value)
            ):
                rejected.append(change)
                continue
            applied.append(change)

        elif action == "append":
            if (
                not isinstance(actual_value, list)
                or not isinstance(change.value, str)
                or not change.value.strip()
                or _names_unsupported_skill(change, effective_unsupported)
            ):
                rejected.append(change)
                continue
            actual_value.append(change.value)
            applied.append(change)

        elif action == "reorder" and _BULLET_LIST_PATH_RE.match(path):
            source_rows, _ = resolve_path(original, path)
            order = (
                _bullet_order(source_rows, change.value)
                if allow_bullet_reorder
                and isinstance(source_rows, list)
                and isinstance(change.value, list)
                else None
            )
            if order is None or any(queued.path == path for queued, _ in bullet_orders):
                rejected.append(change)
                continue
            bullet_orders.append((change, order))

        elif action == "reorder":
            if not isinstance(actual_value, list) or not isinstance(change.value, list):
                rejected.append(change)
                continue
            if path == "additional.technicalSkills" and has_skill_row_layout(actual_value):
                existing = skill_names(actual_value)
                added: list[str] = []
                for item in change.value:
                    skill = item.strip() if isinstance(item, str) else ""
                    if (
                        skill
                        and skill.casefold() not in existing
                        and normalize_skill_key(skill) in allowed_skill_keys
                        and not _matches_forbidden_skill(
                            skill, forbidden_skills, forbidden_skill_keys
                        )
                    ):
                        added.append(skill)
                        existing.add(skill.casefold())
                if not added:
                    rejected.append(change)
                    continue
                if skills_end_in_open_label(actual_value):
                    actual_value.append(SKILL_ROW_BREAK)
                actual_value.extend(added)
                applied.append(change)
                continue

            orig_set = sorted(s.casefold() for s in actual_value if isinstance(s, str))
            new_set = sorted(s.casefold() for s in change.value if isinstance(s, str))
            reordered: list[str] = []
            if orig_set == new_set:
                cf_to_orig: dict[str, list[str]] = {}
                for item in actual_value:
                    if isinstance(item, str):
                        cf_to_orig.setdefault(item.casefold(), []).append(item)
                for item in change.value:
                    if isinstance(item, str):
                        origs = cf_to_orig.get(item.casefold(), [])
                        reordered.append(origs.pop(0) if origs else item)
            else:
                cf_to_orig = {}
                prefix_to_orig_cfs: dict[str, list[str]] = {}
                is_skills = path == "additional.technicalSkills"
                for item in actual_value:
                    if isinstance(item, str):
                        cf_orig = item.casefold()
                        cf_to_orig.setdefault(cf_orig, []).append(item)
                        if is_skills:
                            prefix = _skill_group_prefix(item)
                            if prefix is not None:
                                prefix_to_orig_cfs.setdefault(prefix, []).append(cf_orig)
                orig_cfs = set(cf_to_orig)
                proposed_exact = Counter(
                    item.casefold()
                    for item in change.value
                    if isinstance(item, str) and item.casefold() in orig_cfs
                )
                added_new: set[str] = set()
                for item in change.value:
                    if not isinstance(item, str):
                        continue
                    cf = item.casefold()
                    if cf in orig_cfs:
                        bucket = cf_to_orig[cf]
                        if bucket:
                            reordered.append(bucket.pop(0))
                    elif is_skills:
                        matched_prefix = False
                        prefix = _skill_group_prefix(item)
                        if prefix is not None and prefix in prefix_to_orig_cfs:
                            for orig_cf in prefix_to_orig_cfs[prefix]:
                                bucket = cf_to_orig[orig_cf]
                                if bucket and proposed_exact[orig_cf] == 0:
                                    reordered.append(bucket.pop(0))
                                    matched_prefix = True
                                    break
                        if matched_prefix:
                            continue
                        if cf not in added_new:
                            skill = item.strip()
                            if (
                                skill
                                and normalize_skill_key(skill) in allowed_skill_keys
                                and not _matches_forbidden_skill(
                                    skill, forbidden_skills, forbidden_skill_keys
                                )
                            ):
                                reordered.append(skill)
                                added_new.add(cf)
                for item in actual_value:
                    if isinstance(item, str):
                        bucket = cf_to_orig[item.casefold()]
                        if bucket:
                            reordered.append(bucket.pop(0))
            if not _set_at_path(result, path, reordered):
                rejected.append(change)
                continue
            applied.append(change)

        elif action == "add_skill":
            if (
                path != "additional.technicalSkills"
                or not isinstance(actual_value, list)
                or not isinstance(change.value, str)
                or not change.value.strip()
            ):
                rejected.append(change)
                continue
            new_skill = change.value.strip()
            if (
                new_skill.casefold() in skill_names(actual_value)
                or _matches_forbidden_skill(new_skill, forbidden_skills, forbidden_skill_keys)
                or normalize_skill_key(new_skill) not in allowed_skill_keys
            ):
                rejected.append(change)
                continue
            if skills_end_in_open_label(actual_value):
                actual_value.append(SKILL_ROW_BREAK)
            actual_value.append(new_skill)
            applied.append(change)
        else:
            rejected.append(change)

    for change, order in bullet_orders:
        if _apply_bullet_order(result, change.path, order):
            applied.append(change)
        else:
            rejected.append(change)

    return result, applied, rejected


# --------------------------------------------------------------------------- #
# Skill-target planning & unsupported skill guards
# --------------------------------------------------------------------------- #
def _extract_skill_index(items: Any) -> dict[str, str]:
    if not isinstance(items, list):
        return {}
    index: dict[str, str] = {}
    for item in items:
        if isinstance(item, str) and item.strip():
            index.setdefault(normalize_skill_key(item), item.strip())
    return index


def _extract_jd_skill_index(
    job_keywords: dict[str, Any], job_description: str | None = None
) -> dict[str, str]:
    index: dict[str, str] = {}
    for field in ("required_skills", "preferred_skills"):
        for value in job_keywords.get(field) or []:
            if not isinstance(value, str) or not value.strip():
                continue
            skill = value.strip()
            if job_description is None or keyword_in_text(skill, job_description):
                index.setdefault(normalize_skill_key(skill), skill)
    return index


def jd_skills_missing_from_resume(
    job_keywords: dict[str, Any],
    job_description: str,
    resume_data: dict[str, Any],
) -> list[str]:
    resume_text = json.dumps(resume_data, ensure_ascii=False)
    return [
        skill
        for skill in _extract_jd_skill_index(job_keywords, job_description).values()
        if not keyword_in_text(skill, resume_text)
    ]


def verify_skill_target_plan(
    raw_plan: dict[str, Any],
    original_resume_data: dict[str, Any],
    job_keywords: dict[str, Any],
    job_description: str | None = None,
    *,
    forbidden_skills: Sequence[str] = (),
) -> dict[str, Any]:
    original_skills = _extract_skill_index(
        (original_resume_data.get("additional") or {}).get("technicalSkills", [])
    )
    jd_skills = _extract_jd_skill_index(job_keywords, job_description)
    forbidden_keys = {
        normalize_skill_key(s)
        for s in forbidden_skills
        if isinstance(s, str) and s.strip()
    }
    resume_text = json.dumps(original_resume_data, ensure_ascii=False)

    accepted: list[dict[str, str]] = []
    rejected: list[dict[str, str]] = []
    seen: set[str] = set()
    raw_targets = raw_plan.get("target_skills") or []
    if not isinstance(raw_targets, list):
        raw_targets = []

    for target in raw_targets:
        if isinstance(target, str):
            skill, reason = target.strip(), ""
        elif isinstance(target, dict):
            skill = str(target.get("skill") or "").strip()
            reason = str(target.get("reason") or "").strip()
        else:
            continue
        skill_key = normalize_skill_key(skill)
        if not skill or skill_key in seen:
            continue
        seen.add(skill_key)

        if _matches_forbidden_skill(skill, forbidden_skills, forbidden_keys):
            rejected.append({"skill": skill, "source": "forbidden", "reason": "In forbidden_skills"})
        elif skill_key in original_skills:
            accepted.append(
                {
                    "skill": original_skills[skill_key],
                    "source": "existing",
                    "reason": reason or "Already present in resume skills",
                }
            )
        elif keyword_in_text(skill, resume_text):
            accepted.append(
                {
                    "skill": skill,
                    "source": "supported_by_resume",
                    "reason": reason or "Appears in the existing resume content",
                }
            )
        elif skill_key in jd_skills:
            accepted.append(
                {
                    "skill": jd_skills[skill_key],
                    "source": "jd_added",
                    "reason": reason or "Required or preferred by the job description",
                }
            )
        else:
            rejected.append(
                {
                    "skill": skill,
                    "source": "unsupported",
                    "reason": reason or "Not found in resume or job keywords",
                }
            )

    return {
        "accepted": accepted,
        "rejected": rejected,
        "strategy_notes": str(raw_plan.get("strategy_notes") or ""),
    }


def _newly_named(skills: Sequence[str], before: Any, after: Any) -> bool:
    if not isinstance(after, str):
        return False
    earlier = before if isinstance(before, str) else ""
    return any(
        keyword_in_text(skill, after) and not keyword_in_text(skill, earlier)
        for skill in skills
    )


def restore_unsupported_skill_claims(
    trusted: dict[str, Any],
    written: dict[str, Any],
    unsupported_skills: Sequence[str],
) -> dict[str, Any]:
    if not unsupported_skills:
        return written
    result = copy.deepcopy(written)

    if _newly_named(unsupported_skills, trusted.get("summary"), result.get("summary")):
        result["summary"] = trusted.get("summary")

    for section in ("workExperience", "personalProjects", "education"):
        sources = trusted.get(section)
        entries = result.get(section)
        if not isinstance(sources, list) or not isinstance(entries, list):
            continue
        paired = pair_with_source(sources, entries, section)
        for entry, source in zip(entries, paired):
            if not isinstance(entry, dict) or source is None:
                continue
            rows, source_rows = entry.get("description"), source.get("description")
            if not isinstance(rows, list) or not isinstance(source_rows, list):
                if _newly_named(unsupported_skills, source_rows, rows):
                    entry["description"] = source_rows
                continue
            if len(rows) == len(source_rows):
                styles = entry.get("descriptionStyles")
                source_styles = source.get("descriptionStyles")
                for row_idx, (after, before) in enumerate(zip(rows, source_rows)):
                    if _newly_named(unsupported_skills, before, after):
                        rows[row_idx] = source_rows[row_idx]
                        if (
                            isinstance(styles, list)
                            and isinstance(source_styles, list)
                            and row_idx < len(styles)
                            and row_idx < len(source_styles)
                        ):
                            styles[row_idx] = source_styles[row_idx]
            else:
                source_text = "\n".join(r for r in source_rows if isinstance(r, str))
                if any(_newly_named(unsupported_skills, source_text, r) for r in rows):
                    entry["description"] = copy.deepcopy(source_rows)
                    if "descriptionStyles" in source:
                        entry["descriptionStyles"] = copy.deepcopy(source["descriptionStyles"])
    return result


# --------------------------------------------------------------------------- #
# Refinamento local (AI phrases & master alignment)
# --------------------------------------------------------------------------- #
def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    starts_word = phrase[:1].isalnum()
    ends_word = phrase[-1:].isalnum()
    article = r"(?:(?<!\w)(?P<article>an?)\s+)?" if starts_word else ""
    start = r"(?<!\w)" if starts_word else ""
    end = r"(?P<plural>s?)(?!\w)" if ends_word else ""
    return re.compile(f"{article}{start}(?P<phrase>{re.escape(phrase)}){end}", re.IGNORECASE)


def remove_ai_phrases(
    data: dict[str, Any],
    job_description: str = "",
    protected_text: str = "",
) -> tuple[dict[str, Any], list[str]]:
    jd_lower = job_description.lower()
    jd_protected = {p.lower() for p in AI_PHRASE_BLACKLIST if p.lower() in jd_lower}
    patterns = {phrase: _phrase_pattern(phrase) for phrase in AI_PHRASE_BLACKLIST}
    own_words = {
        phrase.lower()
        for phrase, pat in patterns.items()
        if protected_text and pat.search(protected_text)
    }
    removed: set[str] = set()

    def clean_text(text: str) -> str:
        cleaned = text
        for phrase, pattern in patterns.items():
            if phrase.lower() in jd_protected or phrase.lower() in own_words:
                continue
            if not pattern.search(cleaned):
                continue
            removed.add(phrase)
            replacement = AI_PHRASE_REPLACEMENTS.get(phrase.lower(), "")
            plural_replacement = _PLURAL_REPLACEMENTS.get(phrase.lower())

            def substitute(
                match: re.Match[str],
                rep: str = replacement,
                prep: str | None = plural_replacement,
            ) -> str:
                plural = match.groupdict().get("plural") or ""
                if plural and prep:
                    rep, plural = prep, ""
                if rep and match.group("phrase")[0].isupper():
                    rep = rep[0].upper() + rep[1:]
                if rep:
                    rep += plural
                article = match.groupdict().get("article")
                if not article:
                    return rep
                if not rep:
                    return ""
                wanted = "an" if rep[0].lower() in "aeiou" else "a"
                if article[0].isupper():
                    wanted = wanted.capitalize()
                return f"{wanted} {rep}"

            cleaned = pattern.sub(substitute, cleaned)
            if not replacement:
                cleaned = re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", cleaned)
                cleaned = re.sub(r"(?<![ \t])[ \t]+([.,;:!?])", r"\1", cleaned)
                cleaned = cleaned.strip(" \t")
        return cleaned

    def clean_recursive(obj: Any) -> Any:
        if isinstance(obj, str):
            return clean_text(obj)
        if isinstance(obj, list):
            return [clean_recursive(item) for item in obj]
        if isinstance(obj, dict):
            return {k: clean_recursive(v) for k, v in obj.items()}
        return obj

    return clean_recursive(data), sorted(removed)


def validate_master_alignment(
    tailored: dict[str, Any],
    master: dict[str, Any],
    allowed_new_skills: set[str] | None = None,
) -> AlignmentReport:
    violations: list[AlignmentViolation] = []
    tailored_skills = {
        s.lower()
        for s in (tailored.get("additional") or {}).get("technicalSkills", [])
        if isinstance(s, str)
    }
    master_skills = {
        s.lower()
        for s in (master.get("additional") or {}).get("technicalSkills", [])
        if isinstance(s, str)
    }
    allowed_skills = {
        normalize_skill_key(s)
        for s in (allowed_new_skills or set())
        if isinstance(s, str) and s.strip()
    }
    master_full_text = extract_all_resume_text(master).lower()

    for skill in tailored_skills - master_skills:
        if normalize_skill_key(skill) in allowed_skills:
            continue
        has_sub = any(skill in ms or ms in skill for ms in master_skills if ms)
        found_text = keyword_in_text(skill, master_full_text)
        if has_sub or found_text:
            violations.append(
                AlignmentViolation(
                    field_path="additional.technicalSkills",
                    violation_type="skill_variant",
                    value=skill,
                    severity="info",
                )
            )
        else:
            violations.append(
                AlignmentViolation(
                    field_path="additional.technicalSkills",
                    violation_type="fabricated_skill",
                    value=skill,
                    severity="critical",
                )
            )

    tailored_certs = {
        c.lower()
        for c in (tailored.get("additional") or {}).get("certificationsTraining", [])
        if isinstance(c, str)
    }
    master_certs = {
        c.lower()
        for c in (master.get("additional") or {}).get("certificationsTraining", [])
        if isinstance(c, str)
    }
    for cert in tailored_certs - master_certs:
        violations.append(
            AlignmentViolation(
                field_path="additional.certificationsTraining",
                violation_type="fabricated_cert",
                value=cert,
                severity="critical",
            )
        )

    tailored_companies = {
        str(e.get("company") or "").lower()
        for e in tailored.get("workExperience", [])
        if isinstance(e, dict)
    }
    master_companies = {
        str(e.get("company") or "").lower()
        for e in master.get("workExperience", [])
        if isinstance(e, dict)
    }
    for company in tailored_companies - master_companies:
        if company:
            violations.append(
                AlignmentViolation(
                    field_path="workExperience",
                    violation_type="fabricated_company",
                    value=company,
                    severity="critical",
                )
            )

    is_aligned = not any(v.severity == "critical" for v in violations)
    return AlignmentReport(
        is_aligned=is_aligned,
        violations=violations,
        confidence_score=max(0.0, 1.0 - len(violations) * 0.1),
    )


def fix_alignment_violations(
    tailored: dict[str, Any], violations: list[AlignmentViolation]
) -> dict[str, Any]:
    fixed = copy.deepcopy(tailored)
    for v in violations:
        if v.severity != "critical":
            continue
        if v.violation_type == "fabricated_skill":
            skills = (fixed.get("additional") or {}).get("technicalSkills", [])
            fixed.setdefault("additional", {})["technicalSkills"] = [
                s for s in skills if not isinstance(s, str) or s.lower() != v.value.lower()
            ]
        elif v.violation_type == "fabricated_cert":
            certs = (fixed.get("additional") or {}).get("certificationsTraining", [])
            fixed.setdefault("additional", {})["certificationsTraining"] = [
                c for c in certs if not isinstance(c, str) or c.lower() != v.value.lower()
            ]
        elif v.violation_type == "fabricated_company" and "workExperience" in fixed:
            fixed["workExperience"] = [
                exp
                for exp in fixed["workExperience"]
                if not isinstance(exp, dict)
                or str(exp.get("company") or "").lower() != v.value.lower()
            ]
    return fixed


# --------------------------------------------------------------------------- #
# Orquestração linear de tailoring via OpenRouter direto
# --------------------------------------------------------------------------- #
def _prepare_keywords_for_prompt(job_keywords: dict[str, Any]) -> str:
    sections: list[str] = []
    req = job_keywords.get("required_skills") or []
    if req:
        sections.append("Required skills to emphasize:\n- " + "\n- ".join(str(s) for s in req))
    pref = job_keywords.get("preferred_skills") or []
    if pref:
        sections.append(
            "Preferred skills (include only if resume supports them):\n- "
            + "\n- ".join(str(s) for s in pref)
        )
    kws = job_keywords.get("keywords") or []
    if kws:
        sections.append(
            "Additional keywords to weave in naturally:\n- " + "\n- ".join(str(k) for k in kws)
        )
    return "\n\n".join(sections) if sections else "No specific keywords extracted."


def _prepare_skill_targets_for_prompt(skill_targets: list[dict[str, Any]] | None) -> str:
    if not skill_targets:
        return "None."
    shown = [t for t in skill_targets if t.get("source") != "jd_added"]
    jd_only = [t for t in skill_targets if t.get("source") == "jd_added"]
    blocks: list[str] = []
    if shown:
        lines = [f"- {t['skill']}: {t.get('reason', '')}" for t in shown]
        blocks.append(f"{_SHOWN_TARGETS_HEADING}\n" + "\n".join(lines))
    if jd_only:
        lines = [f"- {t['skill']}: {t.get('reason', '')}" for t in jd_only]
        blocks.append(f"{_JD_ONLY_TARGETS_HEADING}\n" + "\n".join(lines))
    return "\n\n".join(blocks) if blocks else "None."


async def extract_job_keywords(
    job_description: str,
    llm_client: NativeResumeLLMClient,
) -> dict[str, Any]:
    sanitized_jd = sanitize_user_input(job_description)
    prompt = EXTRACT_KEYWORDS_PROMPT.format(job_description=sanitized_jd)
    return await llm_client.complete_json(
        prompt=prompt,
        system_prompt="You are an expert job description analyzer.",
        operation="job_keywords",
        max_tokens=2048,
        temperature=0.0,
        response_validator=_validate_keyword_result,
    )


async def tailor_resume(
    *,
    master_resume: dict[str, Any],
    job_description: str,
    llm_client: NativeResumeLLMClient,
    language: str = "pt",
    prompt_id: str = DEFAULT_IMPROVE_PROMPT_ID,
    forbidden_skills: Sequence[str] = (),
    enable_keyword_injection: bool = True,
    enable_skill_plan: bool = False,
    headline_override: str | None = None,
) -> TailoringResult:
    """Executa o pipeline completo de tailoring nativo com guardas factuais e ATS."""
    original_data = ResumeData.model_validate(
        normalize_resume_data(master_resume)
    ).model_dump()
    warnings: list[str] = []

    # 1) Extração de keywords da JD
    job_keywords = await extract_job_keywords(job_description, llm_client)

    # 2) Skills da JD ausentes no Master CV + never_claim_skills do perfil
    unsupported_skills = jd_skills_missing_from_resume(
        job_keywords, job_description, original_data
    )
    effective_unsupported = merge_unsupported_skills(unsupported_skills, forbidden_skills)

    # 3) Plano opcional de skill targets (desabilitado no modo enxuto nudge/keywords)
    skill_targets: list[dict[str, Any]] = []
    if enable_skill_plan:
        try:
            existing_skills = (original_data.get("additional") or {}).get(
                "technicalSkills", []
            )
            plan_prompt = SKILL_TARGET_PLAN_PROMPT.format(
                output_language=get_language_name(language),
                existing_skills=json.dumps(existing_skills, ensure_ascii=False),
                job_keywords=_prepare_keywords_for_prompt(job_keywords),
                job_description=sanitize_user_input(job_description),
                original_resume=json.dumps(original_data, ensure_ascii=False),
            )
            raw_plan = await llm_client.complete_json(
                prompt=plan_prompt,
                system_prompt="You are a resume skill planning agent. Output only valid JSON.",
                operation="skill_target_plan",
                max_tokens=2048,
                temperature=0.0,
                response_validator=_validate_skill_plan_result,
            )
            verified = verify_skill_target_plan(
                raw_plan,
                original_data,
                job_keywords,
                job_description,
                forbidden_skills=forbidden_skills,
            )
            skill_targets = list(verified.get("accepted") or [])
        except Exception as exc:
            logger.warning("skill_target_plan falhou; seguindo sem plano: %s", exc)
            warnings.append("Skill target planning failed")

    # 4) Geração de diffs direcionados (1 chamada principal)
    selected_prompt_id = (
        prompt_id if prompt_id in DIFF_STRATEGY_INSTRUCTIONS else DEFAULT_IMPROVE_PROMPT_ID
    )
    diff_prompt = DIFF_IMPROVE_PROMPT.format(
        strategy_instruction=DIFF_STRATEGY_INSTRUCTIONS[selected_prompt_id],
        output_language=get_language_name(language),
        job_keywords=_prepare_keywords_for_prompt(job_keywords),
        skill_targets=_prepare_skill_targets_for_prompt(skill_targets),
        job_description=sanitize_user_input(job_description),
        original_resume=json.dumps(original_data, ensure_ascii=False),
    )
    raw_diffs = await llm_client.complete_json(
        prompt=diff_prompt,
        system_prompt="You are a careful, truthful resume editor. Output only valid JSON.",
        operation="generate_resume_diffs",
        max_tokens=4096,
        temperature=0.0,
        response_validator=_validate_diff_result,
    )
    diff_result = ImproveDiffResult.model_validate(raw_diffs)

    # 5) Aplicação verificada dos diffs (4 gates + forbidden_skills + unsupported_skills)
    improved_data, applied_changes, rejected_changes = apply_diffs(
        original=original_data,
        changes=diff_result.changes,
        allowed_skill_targets=skill_targets,
        allow_bullet_reorder=(selected_prompt_id == "heavy"),
        unsupported_skills=unsupported_skills,
        forbidden_skills=forbidden_skills,
    )
    if rejected_changes:
        warnings.append(f"{len(rejected_changes)} change(s) rejected during verification")

    # 6) Safety nets + contrato determinístico de preservação
    improved_data, pi_warnings = preserve_personal_info(original_data, improved_data)
    warnings.extend(pi_warnings)
    improved_data = restore_original_dates(original_data, improved_data)
    improved_data = preserve_original_skills(original_data, improved_data)
    improved_data = protect_custom_sections(original_data, improved_data)
    improved_data = finalize_ai_resume(
        original_data,
        improved_data,
        allow_appended_rows=any(c.action == "append" for c in applied_changes),
    )
    trusted_data = copy.deepcopy(improved_data)

    # 7) Refinamento multi-pass: keyword injection opcional + AI phrase removal + alignment
    ref_cfg = RefinementConfig(enable_keyword_injection=enable_keyword_injection)
    gap_analysis = analyze_keyword_gaps(job_keywords, improved_data, original_data)

    if ref_cfg.enable_keyword_injection and gap_analysis.injectable_keywords:
        inj_prompt = KEYWORD_INJECTION_PROMPT.format(
            keywords_to_inject=json.dumps(gap_analysis.injectable_keywords, ensure_ascii=False),
            current_resume=json.dumps(improved_data, ensure_ascii=False),
            master_resume=json.dumps(original_data, ensure_ascii=False),
            job_description=sanitize_user_input(job_description),
        )
        try:
            candidate = await llm_client.complete_json(
                prompt=inj_prompt,
                system_prompt=(
                    "You are a resume editor. Inject keywords naturally without adding "
                    "fabricated content. Return only valid JSON matching the input schema."
                ),
                operation="keyword_injection",
                max_tokens=8192,
                temperature=0.0,
            )
            if isinstance(candidate, dict) and "personalInfo" in candidate:
                improved_data = finalize_ai_resume(trusted_data, candidate)
        except Exception as exc:
            logger.warning("keyword_injection falhou; mantendo versão anterior: %s", exc)
            improved_data = copy.deepcopy(trusted_data)

    # Reaplica guarda contra menção a skills ausentes/proibidas em texto livre
    improved_data = restore_unsupported_skill_claims(
        trusted_data, improved_data, effective_unsupported
    )

    ai_phrases_removed: list[str] = []
    if ref_cfg.enable_ai_phrase_removal:
        improved_data, ai_phrases_removed = remove_ai_phrases(
            improved_data,
            job_description=job_description,
            protected_text=extract_all_resume_text(original_data),
        )

    if ref_cfg.enable_master_alignment_check:
        allowed_new_keys = set(_extract_jd_skill_index(job_keywords, job_description))
        allowed_new_keys -= {
            normalize_skill_key(s)
            for s in forbidden_skills
            if isinstance(s, str) and s.strip()
        }
        alignment = validate_master_alignment(
            improved_data, original_data, allowed_new_skills=allowed_new_keys
        )
        if not alignment.is_aligned:
            improved_data = fix_alignment_violations(improved_data, alignment.violations)

    # 8) Ajuste seguro de headline (se fornecido pelo chamador)
    headline_applied: str | None = None
    if headline_override and headline_override.strip():
        personal_info = improved_data.setdefault("personalInfo", {})
        if isinstance(personal_info, dict):
            personal_info["title"] = headline_override.strip()
            headline_applied = headline_override.strip()

    # 9) Cálculo determinístico do ATS score final (D5/D6)
    final_gaps = analyze_keyword_gaps(job_keywords, improved_data, original_data)
    final_match = calculate_keyword_match(improved_data, job_keywords)
    raw_ats = compute_ats_score(
        refined_resume=improved_data,
        job_keywords=job_keywords,
        keyword_match_percentage=final_match,
        missing_keywords=final_gaps.non_injectable_keywords,
        injectable_keywords=final_gaps.injectable_keywords,
    )
    ats_record = ATSScoreRecord.model_validate(raw_ats)

    return TailoringResult(
        tailored_resume=improved_data,
        job_keywords=job_keywords,
        ats_score=ats_record,
        headline_applied=headline_applied,
        applied_changes=applied_changes,
        rejected_changes=rejected_changes,
        warnings=warnings,
        ai_phrases_removed=ai_phrases_removed,
        llm_usage=list(llm_client.usage_records),
    )
