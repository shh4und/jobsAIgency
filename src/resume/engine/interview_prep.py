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
# Modified from upstream Resume-Matcher (apps/backend/app/services/interview_prep.py,
# apps/backend/app/prompts/templates.py, and apps/backend/app/schemas/models.py)
# to run natively inside job-agent over (tailored_resume, raw_jd) with OpenRouter
# usage tracking and anti-hallucination guardrails.

"""Gerador nativo de Preparação para Entrevista (Interview Prep) grounded no currículo adaptado."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Sequence

from pydantic import BaseModel, Field

from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.prompts import get_language_name

_JOB_DESCRIPTION_PROMPT_CHAR_LIMIT = 12_000
_RESUME_DATA_PROMPT_CHAR_LIMIT = 30_000
_TRUNCATION_NOTICE = (
    "[Content truncated for prompt length. Use only the visible evidence; "
    "do not infer or invent omitted details.]"
)

INTERVIEW_PREP_PROMPT = """Generate structured interview preparation for this tailored resume and job.

IMPORTANT: Write in {output_language}.
Do NOT translate JSON property names. Keep every JSON key exactly as shown in the schema; translate only string values.

Job Description:
{job_description}

Candidate Resume (JSON):
{resume_data}

Truthfulness guardrails:
- Use only evidence from the resume JSON and job description.
- Do NOT invent experience, tools, employers, metrics, certifications, skills, responsibilities, education, projects, or claims beyond the provided evidence.
- Do NOT imply the candidate has a skill or background unless it is present in the resume.
- Skill gaps are preparation targets only. They are not claimed candidate skills.
- If a job requirement is not evidenced by the resume, present it as something to prepare for or explain honestly.
{constraints_block}
{focus_keywords_block}

Return ONLY a valid JSON object with exactly these top-level keys:
{{
  "role_fit_analysis": ["Short evidence-based role-fit observation"],
  "resume_questions": [
    {{
      "question": "Interview question grounded in the resume and job",
      "focus_area": "Resume evidence or job requirement being tested",
      "suggested_answer_points": ["Truthful point based on resume evidence"]
    }}
  ],
  "project_follow_ups": [
    {{
      "question": "Follow-up question about a real resume project or experience",
      "focus_area": "Project, impact, tradeoff, or implementation detail",
      "suggested_answer_points": ["Truthful point based on resume evidence"]
    }}
  ],
  "skill_gaps": [
    {{
      "skill": "Job-relevant skill or topic to prepare",
      "why_it_matters": "Why this topic may come up for this role",
      "preparation_suggestion": "How to prepare without claiming unsupported experience"
    }}
  ],
  "talking_points": ["Concise role-specific talking point grounded in the resume"]
}}

Content requirements:
- role_fit_analysis: 3-5 bullets.
- resume_questions: 5-8 questions.
- project_follow_ups: 3-6 questions.
- skill_gaps: 3-5 preparation targets.
- talking_points: 5-8 concise points.
- Keep all suggested answer points factual and resume-grounded.
- Do NOT use markdown fences or commentary outside the JSON."""


class InterviewPrepQuestion(BaseModel):
    """Pergunta de entrevista ancorada no currículo adaptado e na vaga."""

    question: str
    focus_area: str | None = None
    suggested_answer_points: list[str] = Field(default_factory=list)


class InterviewPrepSkillGap(BaseModel):
    """Alvo de preparação técnica (não representa habilidade afirmada pelo candidato)."""

    skill: str
    why_it_matters: str
    preparation_suggestion: str


class InterviewPrepData(BaseModel):
    """Estrutura completa de preparação para entrevista de uma vaga."""

    role_fit_analysis: list[str] = Field(default_factory=list)
    resume_questions: list[InterviewPrepQuestion] = Field(default_factory=list)
    project_follow_ups: list[InterviewPrepQuestion] = Field(default_factory=list)
    skill_gaps: list[InterviewPrepSkillGap] = Field(default_factory=list)
    talking_points: list[str] = Field(default_factory=list)


@dataclass(slots=True)
class InterviewPrepResult:
    """Resultado completo da geração de preparação para entrevista."""

    interview_prep: InterviewPrepData
    language: str
    model: str
    usage: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {
            "interview_prep": self.interview_prep.model_dump(),
            "language": self.language,
            "model": self.model,
            "usage": self.usage,
        }


def _truncate_text_for_prompt(value: str, max_chars: int) -> str:
    """Limita texto não estruturado sinalizando truncamento explícito."""
    if len(value) <= max_chars:
        return value
    return f"{value[:max_chars].rstrip()}\n\n{_TRUNCATION_NOTICE}"


def _truncate_json_value(
    value: Any,
    *,
    max_string_chars: int,
    max_list_items: int,
) -> Any:
    if isinstance(value, str):
        return _truncate_text_for_prompt(value, max_string_chars)
    if isinstance(value, list):
        truncated = [
            _truncate_json_value(
                item,
                max_string_chars=max_string_chars,
                max_list_items=max_list_items,
            )
            for item in value[:max_list_items]
        ]
        if len(value) > max_list_items:
            truncated.append(
                {
                    "_prompt_truncation_notice": (
                        f"{len(value) - max_list_items} additional items omitted. "
                        "Do not infer omitted details."
                    )
                }
            )
        return truncated
    if isinstance(value, dict):
        return {
            key: _truncate_json_value(
                item,
                max_string_chars=max_string_chars,
                max_list_items=max_list_items,
            )
            for key, item in value.items()
        }
    return value


def _serialize_resume_data_for_prompt(resume_data: dict[str, Any]) -> str:
    resume_json = json.dumps(resume_data, ensure_ascii=False)
    if len(resume_json) <= _RESUME_DATA_PROMPT_CHAR_LIMIT:
        return resume_json

    for max_string_chars, max_list_items in ((2_000, 30), (1_000, 20), (500, 10)):
        bounded = _truncate_json_value(
            resume_data,
            max_string_chars=max_string_chars,
            max_list_items=max_list_items,
        )
        bounded_json = json.dumps(bounded, ensure_ascii=False)
        if len(bounded_json) <= _RESUME_DATA_PROMPT_CHAR_LIMIT:
            return bounded_json

    compact_snapshot = json.dumps(
        _truncate_json_value(resume_data, max_string_chars=250, max_list_items=5),
        ensure_ascii=False,
    )
    return json.dumps(
        {
            "_prompt_truncation_notice": _TRUNCATION_NOTICE,
            "limited_resume_snapshot": _truncate_text_for_prompt(
                compact_snapshot,
                _RESUME_DATA_PROMPT_CHAR_LIMIT - 500,
            ),
        },
        ensure_ascii=False,
    )


def _validate_interview_prep_payload(payload: dict[str, Any]) -> dict[str, Any]:
    validated = InterviewPrepData.model_validate(payload)
    if not (
        validated.role_fit_analysis
        or validated.resume_questions
        or validated.project_follow_ups
        or validated.skill_gaps
        or validated.talking_points
    ):
        raise ValueError("InterviewPrepData retornou todas as seções vazias.")
    return validated.model_dump()


async def generate_interview_prep(
    resume_data: dict[str, Any],
    job_description: str,
    llm_client: NativeResumeLLMClient,
    *,
    language: str = "pt",
    forced_keywords: Sequence[str] = (),
    missing_keywords: Sequence[str] = (),
    forbidden_skills: Sequence[str] = (),
) -> InterviewPrepResult:
    """Gera preparação estruturada para entrevista a partir de ``(tailored_resume, raw_jd)``."""
    jd_clean = (job_description or "").strip()
    if not jd_clean:
        raise ValueError("Descrição da vaga (raw_jd) vazia para geração de Interview Prep.")
    if not isinstance(resume_data, dict) or not resume_data:
        raise ValueError("Currículo estruturado vazio para geração de Interview Prep.")

    normalized_lang = "en" if str(language or "").strip().lower().startswith("en") else "pt"
    output_language = get_language_name(normalized_lang)

    forbidden_clean = [s.strip() for s in forbidden_skills if isinstance(s, str) and s.strip()]
    constraints_block = ""
    if forbidden_clean:
        constraints_block = (
            "\n- NEVER claim the candidate knows or has used these forbidden skills "
            f"(treat them only as honest preparation gaps if mentioned by the JD): "
            f"{', '.join(forbidden_clean[:30])}."
        )

    focus_notes: list[str] = []
    forced_clean = [k.strip() for k in forced_keywords if isinstance(k, str) and k.strip()]
    if forced_clean:
        focus_notes.append(
            "Priority keywords added/emphasized in the tailored resume (help the candidate "
            f"prepare concrete answers for these first): {', '.join(forced_clean[:20])}."
        )
    missing_clean = [k.strip() for k in missing_keywords if isinstance(k, str) and k.strip()]
    if missing_clean:
        focus_notes.append(
            "Job keywords absent from the tailored resume (consider them as honest skill_gaps "
            f"preparation targets): {', '.join(missing_clean[:20])}."
        )
    focus_keywords_block = ("\n" + "\n".join(focus_notes)) if focus_notes else ""

    prompt = INTERVIEW_PREP_PROMPT.format(
        output_language=output_language,
        job_description=_truncate_text_for_prompt(
            jd_clean,
            _JOB_DESCRIPTION_PROMPT_CHAR_LIMIT,
        ),
        resume_data=_serialize_resume_data_for_prompt(resume_data),
        constraints_block=constraints_block,
        focus_keywords_block=focus_keywords_block,
    )

    before_count = len(llm_client.usage_records)
    validated_dict = await llm_client.complete_json(
        prompt=prompt,
        system_prompt=(
            "You are a career interview coach. Output truthful, resume-grounded "
            "interview preparation as JSON only."
        ),
        operation="interview_prep",
        json_schema=InterviewPrepData.model_json_schema(),
        max_tokens=8192,
        temperature=0.2,
        response_validator=_validate_interview_prep_payload,
    )
    prep = InterviewPrepData.model_validate(validated_dict)

    return InterviewPrepResult(
        interview_prep=prep,
        language=normalized_lang,
        model=llm_client.model,
        usage=list(llm_client.usage_records[before_count:]),
    )
