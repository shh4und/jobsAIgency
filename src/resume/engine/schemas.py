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
# Modified from upstream Resume-Matcher (apps/backend/app/schemas/models.py,
# refinement.py, writing.py, writing_report.py) to run natively inside
# job-agent without FastAPI, SQLAlchemy, or LiteLLM dependencies.

"""Schemas enxutos do motor nativo de currículos (``ResumeData``, ``ATSScoreRecord``, diffs)."""

from __future__ import annotations

import copy
import math
import re
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field, field_validator, model_validator

_TEXT_VALUE_KEYS = (
    "text",
    "summary",
    "description",
    "value",
    "content",
    "title",
    "subtitle",
    "name",
    "label",
)
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s*")
SKILL_ROW_BREAK = "---"
_SKILL_LABEL_RE = re.compile(r"^([^,:：，、]{1,40})(?::(?:\s+(.*))?|：\s*(.*))$")


def _skill_line_kind(item: Any) -> str:
    line = item.strip() if isinstance(item, str) else ""
    if line == SKILL_ROW_BREAK:
        return "break"
    match = _SKILL_LABEL_RE.match(line)
    if match and match.group(1).strip():
        return "label" if (match.group(2) or match.group(3) or "").strip() else "bare"
    return "skill"


def _split_skill_items(text: str) -> list[str]:
    items: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(text):
        if char in "([（":
            depth += 1
        elif char in ")]）" and depth > 0:
            depth -= 1
        elif char in ",，、" and depth == 0:
            items.append(text[start:index])
            start = index + 1
    items.append(text[start:])
    return [item.strip() for item in items if item.strip()]


def skill_names(items: list[Any]) -> set[str]:
    """Casefolded skill names in a skills list, including skills inside ``Label: a, b`` lines."""
    names: set[str] = set()
    for item in items:
        line = item.strip() if isinstance(item, str) else ""
        if not line or line == SKILL_ROW_BREAK:
            continue
        names.add(line.casefold())
        match = _SKILL_LABEL_RE.match(line)
        if match and match.group(1).strip():
            rest = match.group(2) or match.group(3) or ""
            names.update(skill.casefold() for skill in _split_skill_items(rest))
    return names


def has_skill_row_layout(items: list[Any]) -> bool:
    """True when ``---`` breaks or bare ``Label:`` lines carry row-layout meaning."""
    return any(_skill_line_kind(item) in ("break", "bare") for item in items)


def skills_end_in_open_label(items: list[Any]) -> bool:
    """True when a skill appended at the end would join a bare label's group."""
    open_label = False
    for item in items:
        kind = _skill_line_kind(item)
        if kind in ("break", "label"):
            open_label = False
        elif kind == "bare":
            open_label = True
    return open_label


def _extract_text_fragments(value: Any, depth: int = 0, max_depth: int = 10) -> list[str]:
    if depth >= max_depth or value is None:
        return []
    if isinstance(value, str):
        stripped = value.strip()
        return [stripped] if stripped else []
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [str(value)]
    if isinstance(value, list):
        fragments: list[str] = []
        for item in value:
            fragments.extend(_extract_text_fragments(item, depth + 1, max_depth))
        return fragments
    if isinstance(value, dict):
        fragments = []
        for key in _TEXT_VALUE_KEYS:
            if key in value:
                fragments.extend(_extract_text_fragments(value.get(key), depth + 1, max_depth))
        if fragments:
            return fragments
        for nested in value.values():
            fragments.extend(_extract_text_fragments(nested, depth + 1, max_depth))
        return fragments
    return []


def _none_to_empty(value: Any) -> Any:
    return "" if value is None else value


def _none_to_zero(value: Any) -> Any:
    return 0 if value is None else value


Text = Annotated[str, BeforeValidator(_none_to_empty)]
EntryId = Annotated[int, BeforeValidator(_none_to_zero)]


def _coerce_text(value: Any, joiner: str = " ") -> str:
    return joiner.join(_extract_text_fragments(value)).strip()


def _coerce_optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = _coerce_text(value)
    return text or None


def _split_description_lines(
    value: str, *, preserve_line_break_marker: bool = False
) -> list[str]:
    items: list[str] = []
    for raw_line in re.split(r"\r?\n+", value):
        raw = raw_line.strip()
        if preserve_line_break_marker and raw == SKILL_ROW_BREAK:
            items.append(raw)
            continue
        line = _BULLET_PREFIX_RE.sub("", raw)
        if line:
            items.append(line)
    return items


def _coerce_string_list(
    value: Any, *, preserve_line_break_marker: bool = False
) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return _split_description_lines(
            value, preserve_line_break_marker=preserve_line_break_marker
        )
    if isinstance(value, list):
        items: list[str] = []
        for entry in value:
            if isinstance(entry, str):
                items.extend(
                    _split_description_lines(
                        entry, preserve_line_break_marker=preserve_line_break_marker
                    )
                )
                continue
            coerced = _coerce_text(entry)
            if coerced:
                items.append(coerced)
        return items
    coerced = _coerce_text(value)
    return [coerced] if coerced else []


def _coerce_description_styles(value: Any) -> list[Literal["bullet", "plain"]]:
    if not isinstance(value, list):
        return []
    return ["plain" if entry == "plain" else "bullet" for entry in value]


def _align_description_styles(
    description: list[str],
    description_styles: list[Literal["bullet", "plain"]],
) -> list[Literal["bullet", "plain"]]:
    return [
        description_styles[index] if index < len(description_styles) else "bullet"
        for index, _ in enumerate(description)
    ]


# --------------------------------------------------------------------------- #
# ResumeData & submodels
# --------------------------------------------------------------------------- #
class SectionType(str, Enum):
    PERSONAL_INFO = "personalInfo"
    TEXT = "text"
    ITEM_LIST = "itemList"
    STRING_LIST = "stringList"


class PersonalInfo(BaseModel):
    name: Text = ""
    title: Text = ""
    email: Text = ""
    phone: Text = ""
    location: Text = ""
    website: str | None = None
    linkedin: str | None = None
    github: str | None = None


class Experience(BaseModel):
    id: EntryId = 0
    title: Text = ""
    company: Text = ""
    location: str | None = None
    years: Text = ""
    description: list[str] = Field(default_factory=list)
    descriptionStyles: list[Literal["bullet", "plain"]] = Field(default_factory=list)
    condensed: bool = False

    @field_validator("description", mode="before")
    @classmethod
    def _normalize_description(cls, value: Any) -> list[str]:
        return _coerce_string_list(value)

    @field_validator("descriptionStyles", mode="before")
    @classmethod
    def _normalize_description_styles(cls, value: Any) -> list[Literal["bullet", "plain"]]:
        return _coerce_description_styles(value)

    @field_validator("condensed", mode="before")
    @classmethod
    def _normalize_condensed(cls, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() == "true"

    @model_validator(mode="after")
    def _sync_description_styles(self) -> Experience:
        self.descriptionStyles = _align_description_styles(
            self.description, self.descriptionStyles
        )
        return self


class Education(BaseModel):
    id: EntryId = 0
    institution: Text = ""
    degree: Text = ""
    years: Text = ""
    description: str | None = None

    @field_validator("description", mode="before")
    @classmethod
    def _normalize_description(cls, value: Any) -> str | None:
        return _coerce_optional_text(value)


class Project(BaseModel):
    id: EntryId = 0
    name: Text = ""
    role: Text = ""
    years: Text = ""
    github: str | None = None
    website: str | None = None
    description: list[str] = Field(default_factory=list)
    descriptionStyles: list[Literal["bullet", "plain"]] = Field(default_factory=list)

    @field_validator("description", mode="before")
    @classmethod
    def _normalize_description(cls, value: Any) -> list[str]:
        return _coerce_string_list(value)

    @field_validator("descriptionStyles", mode="before")
    @classmethod
    def _normalize_description_styles(cls, value: Any) -> list[Literal["bullet", "plain"]]:
        return _coerce_description_styles(value)

    @model_validator(mode="after")
    def _sync_description_styles(self) -> Project:
        self.descriptionStyles = _align_description_styles(
            self.description, self.descriptionStyles
        )
        return self


class AdditionalInfo(BaseModel):
    technicalSkills: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    certificationsTraining: list[str] = Field(default_factory=list)
    awards: list[str] = Field(default_factory=list)

    @field_validator("technicalSkills", mode="before")
    @classmethod
    def _normalize_technical_skills(cls, value: Any) -> list[str]:
        return _coerce_string_list(value, preserve_line_break_marker=True)

    @field_validator("languages", "certificationsTraining", "awards", mode="before")
    @classmethod
    def _normalize_string_fields(cls, value: Any) -> list[str]:
        return _coerce_string_list(value)


class SectionMeta(BaseModel):
    id: str
    key: str
    displayName: str
    sectionType: SectionType
    isDefault: bool = True
    isVisible: bool = True
    order: int = 0


class CustomSectionItem(BaseModel):
    id: EntryId = 0
    title: Text = ""
    subtitle: str | None = None
    location: str | None = None
    years: Text = ""
    description: list[str] = Field(default_factory=list)
    descriptionStyles: list[Literal["bullet", "plain"]] = Field(default_factory=list)

    @field_validator("description", mode="before")
    @classmethod
    def _normalize_description(cls, value: Any) -> list[str]:
        return _coerce_string_list(value)

    @field_validator("descriptionStyles", mode="before")
    @classmethod
    def _normalize_description_styles(cls, value: Any) -> list[Literal["bullet", "plain"]]:
        return _coerce_description_styles(value)

    @model_validator(mode="after")
    def _sync_description_styles(self) -> CustomSectionItem:
        self.descriptionStyles = _align_description_styles(
            self.description, self.descriptionStyles
        )
        return self


class CustomSection(BaseModel):
    sectionType: SectionType
    items: list[CustomSectionItem] | None = None
    strings: list[str] | None = None
    text: str | None = None

    @field_validator("items", mode="before")
    @classmethod
    def _normalize_items(cls, value: Any) -> Any:
        if value is None or not isinstance(value, list):
            return value
        return [
            {"id": idx + 1, "title": item} if isinstance(item, str) else item
            for idx, item in enumerate(value)
        ]

    @field_validator("strings", mode="before")
    @classmethod
    def _normalize_strings(cls, value: Any) -> list[str] | None:
        return None if value is None else _coerce_string_list(value)

    @field_validator("text", mode="before")
    @classmethod
    def _normalize_text(cls, value: Any) -> str | None:
        return _coerce_optional_text(value)


DEFAULT_SECTION_META: list[dict[str, Any]] = [
    {
        "id": "personalInfo",
        "key": "personalInfo",
        "displayName": "Personal Info",
        "sectionType": SectionType.PERSONAL_INFO.value,
        "isDefault": True,
        "isVisible": True,
        "order": 0,
    },
    {
        "id": "summary",
        "key": "summary",
        "displayName": "Summary",
        "sectionType": SectionType.TEXT.value,
        "isDefault": True,
        "isVisible": True,
        "order": 1,
    },
    {
        "id": "workExperience",
        "key": "workExperience",
        "displayName": "Experience",
        "sectionType": SectionType.ITEM_LIST.value,
        "isDefault": True,
        "isVisible": True,
        "order": 2,
    },
    {
        "id": "education",
        "key": "education",
        "displayName": "Education",
        "sectionType": SectionType.ITEM_LIST.value,
        "isDefault": True,
        "isVisible": True,
        "order": 3,
    },
    {
        "id": "personalProjects",
        "key": "personalProjects",
        "displayName": "Projects",
        "sectionType": SectionType.ITEM_LIST.value,
        "isDefault": True,
        "isVisible": True,
        "order": 4,
    },
    {
        "id": "additional",
        "key": "additional",
        "displayName": "Skills & Awards",
        "sectionType": SectionType.STRING_LIST.value,
        "isDefault": True,
        "isVisible": True,
        "order": 5,
    },
]

_DEFAULT_SECTION_KEYS = frozenset(meta["key"] for meta in DEFAULT_SECTION_META)


def _custom_section_display_name(key: str) -> str:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", key)
    words = re.split(r"[\s_-]+", spaced.strip())
    return " ".join(word[:1].upper() + word[1:] for word in words if word) or key


def _sync_custom_section_meta(
    section_meta: list[Any], custom_sections: dict[str, Any]
) -> list[Any]:
    synced = [
        {**meta, "isDefault": False}
        if isinstance(meta, dict)
        and isinstance(meta.get("key"), str)
        and meta.get("isDefault", True)
        and meta["key"] not in _DEFAULT_SECTION_KEYS
        else meta
        for meta in section_meta
    ]
    entries = [meta for meta in synced if isinstance(meta, dict)]
    known_keys = {meta["key"] for meta in entries if isinstance(meta.get("key"), str)}
    used_ids = {meta["id"] for meta in entries if isinstance(meta.get("id"), str)}
    orders = [
        order
        for order in (meta.get("order") for meta in entries)
        if isinstance(order, (int, float))
        and not isinstance(order, bool)
        and (isinstance(order, int) or math.isfinite(order))
    ]
    next_order = int(max(orders, default=0)) + 1
    for key, section in custom_sections.items():
        section_type = section.get("sectionType") if isinstance(section, dict) else None
        if key in known_keys or key in _DEFAULT_SECTION_KEYS or not section_type:
            continue
        section_id, suffix = key, 2
        while section_id in used_ids:
            section_id, suffix = f"{key}_{suffix}", suffix + 1
        used_ids.add(section_id)
        synced.append(
            {
                "id": section_id,
                "key": key,
                "displayName": _custom_section_display_name(key),
                "sectionType": section_type,
                "isDefault": False,
                "isVisible": True,
                "order": next_order,
            }
        )
        next_order += 1
    return synced


def normalize_resume_data(data: dict[str, Any]) -> dict[str, Any]:
    """Garante ``sectionMeta`` e ``customSections`` consistentes no dict do currículo."""
    out = copy.deepcopy(data) if isinstance(data, dict) else {}
    if not out.get("sectionMeta"):
        out["sectionMeta"] = copy.deepcopy(DEFAULT_SECTION_META)
    if "customSections" not in out:
        out["customSections"] = {}
    if isinstance(out["sectionMeta"], list) and isinstance(out["customSections"], dict):
        out["sectionMeta"] = _sync_custom_section_meta(
            out["sectionMeta"], out["customSections"]
        )
    return out


class ResumeData(BaseModel):
    """Estrutura completa de um currículo (Master ou Tailored)."""

    personalInfo: PersonalInfo = Field(default_factory=PersonalInfo)
    summary: str = ""
    workExperience: list[Experience] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    personalProjects: list[Project] = Field(default_factory=list)
    additional: AdditionalInfo = Field(default_factory=AdditionalInfo)
    sectionMeta: list[SectionMeta] = Field(default_factory=list)
    customSections: dict[str, CustomSection] = Field(default_factory=dict)

    @field_validator("summary", mode="before")
    @classmethod
    def _normalize_summary(cls, value: Any) -> str:
        return _coerce_text(value)


def has_meaningful_resume_content(data: dict[str, Any]) -> bool:
    """Verifica se o ``ResumeData`` possui algum conteúdo aproveitável."""
    if not isinstance(data, dict):
        return False
    personal = data.get("personalInfo") or {}
    if isinstance(personal, dict) and any(
        isinstance(personal.get(k), str) and personal[k].strip()
        for k in ("name", "email", "phone", "title")
    ):
        return True
    if isinstance(data.get("summary"), str) and data["summary"].strip():
        return True
    for key in ("workExperience", "education", "personalProjects"):
        if isinstance(data.get(key), list) and data[key]:
            return True
    add = data.get("additional") or {}
    if isinstance(add, dict) and any(
        isinstance(add.get(k), list) and add[k]
        for k in ("technicalSkills", "languages", "certificationsTraining", "awards")
    ):
        return True
    return False


# --------------------------------------------------------------------------- #
# Diffs, Refinamento, Writing Quality e ATS Score
# --------------------------------------------------------------------------- #
class ResumeChange(BaseModel):
    path: str
    action: Literal["replace", "append", "reorder", "add_skill"]
    original: str | list[str] | None = None
    value: str | list[str]
    reason: str = ""


class ImproveDiffResult(BaseModel):
    changes: list[ResumeChange] = Field(default_factory=list)
    strategy_notes: str = ""


class AlignmentViolation(BaseModel):
    field_path: str
    violation_type: str
    value: str
    severity: Literal["critical", "warning", "info"] = "warning"


class AlignmentReport(BaseModel):
    is_aligned: bool
    violations: list[AlignmentViolation] = Field(default_factory=list)
    confidence_score: float = 1.0


class KeywordGapAnalysis(BaseModel):
    missing_keywords: list[str] = Field(default_factory=list)
    injectable_keywords: list[str] = Field(default_factory=list)
    non_injectable_keywords: list[str] = Field(default_factory=list)
    current_match_percentage: float = 0.0
    potential_match_percentage: float = 0.0


class RefinementConfig(BaseModel):
    enable_keyword_injection: bool = True
    enable_ai_phrase_removal: bool = True
    enable_master_alignment_check: bool = True


class RefinementResult(BaseModel):
    refined_data: dict[str, Any]
    passes_completed: int = 0
    passes_attempted: int = 0
    keywords_applied: list[str] = Field(default_factory=list)
    alignment_violations_fixed: int = 0
    keyword_analysis: KeywordGapAnalysis | None = None
    alignment_report: AlignmentReport | None = None
    ai_phrases_removed: list[str] = Field(default_factory=list)
    final_match_percentage: float = 0.0


WritingRule = Literal[
    "em_dash",
    "weak_opener",
    "first_person",
    "ai_phrase",
    "long_bullet",
    "no_metric",
    "repeated_opener",
]


class WritingFinding(BaseModel):
    path: str
    rule: WritingRule
    severity: Literal["hard", "soft"]
    excerpt: str = ""


class WritingReport(BaseModel):
    score: int | None = None
    findings: list[WritingFinding] = Field(default_factory=list)


class KeywordPlacement(BaseModel):
    keyword: str
    paths: list[str] = Field(default_factory=list)


class ATSSubScores(BaseModel):
    keyword_match: float | None = None
    skills_coverage: float | None = None
    title_match: float | None = None
    section_completeness: float | None = None
    date_consistency: float | None = None


class ATSScoreRecord(BaseModel):
    overall_score: float
    sub_scores: ATSSubScores
    missing_keywords: list[str] = Field(default_factory=list)
    injectable_keywords: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)


class TailoringResult(BaseModel):
    tailored_resume: dict[str, Any]
    job_keywords: dict[str, Any] = Field(default_factory=dict)
    ats_score: ATSScoreRecord
    headline_applied: str | None = None
    applied_changes: list[ResumeChange] = Field(default_factory=list)
    rejected_changes: list[ResumeChange] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    ai_phrases_removed: list[str] = Field(default_factory=list)
    llm_usage: list[dict[str, Any]] = Field(default_factory=list)
