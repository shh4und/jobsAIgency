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
# Modified from upstream Resume-Matcher (apps/backend/app/services/cover_letter.py
# and apps/backend/app/prompts/templates.py) to run natively inside job-agent over
# (tailored_resume, raw_jd) with OpenRouter usage tracking and anti-hallucination guards.

"""Gerador nativo de Cover Letter (Carta de Apresentação) grounded no currículo adaptado."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Sequence

from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.prompts import get_language_name

_MAX_JD_CHARS = 14_000
_MAX_RESUME_CHARS = 24_000
_FENCE_RE = re.compile(r"^```(?:[a-zA-Z0-9_-]+)?\s*\n?(.*?)\n?```$", re.DOTALL)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")

COVER_LETTER_PROMPT = """Write a tailored cover letter for this job application.

IMPORTANT: Write in {output_language}.

Job Description:
{job_description}

Candidate Resume (JSON):
{resume_data}

Plan silently before writing:
- Identify the target role, company, and the job's most important requirements.
- Infer regional conventions from the supplied job description and resume. For Brazilian Portuguese, use a natural, direct, professional tone (e.g., "Olá," or "Prezado(a) recrutador(a)," and sign off with "Atenciosamente," + candidate name). For English, use US/UK/AU conventions when clear, otherwise neutral professional ("Dear Hiring Manager," and "Kind regards," or "Sincerely,").
- Match employer tone: direct and concrete for startups/tech, measured for corporate roles.
- Select the two or three strongest evidence-backed matches from the resume. Prioritize relevance over impressiveness.

Requirements:
- Keep the letter under one page, normally 200-300 words, in 3-4 concise paragraphs.
- Address a named hiring person only when one appears in the supplied inputs; never invent a name.
- Opening hook: Explain why this role or its current challenge matters to the candidate, anchored in ONE specific detail from the job description. Never open with generic filler like "I am writing to express my interest" or "Venho por meio desta".
- Match paragraph: Connect the selected experience examples directly to stated requirements with brief context and real measurable results from the resume.
- Company-fit paragraph: Reference a specific product, mission, project, technical challenge, or goal stated in the job description and explain why it matters to the candidate. Never invent company facts not present in the JD.
- Closing: Include a confident, specific call to action about how the candidate can support the team's stated work. Sign off with the candidate's real name from personalInfo.name (if present).
- Extract role and company name from the supplied inputs. NEVER output placeholder brackets like [Company] or [Role].
- Do NOT invent experience, skills, metrics, motivations, company facts, or information not in the supplied resume and job description.
- Avoid unsupported superlatives ("perfect candidate"), generic flattery ("innovative company"), and weak phrasing.
- Do NOT use an em dash ("—") anywhere in the output; replace it with commas, parentheses, or periods.
{constraints_block}
{custom_instructions_block}
Output plain text only. No JSON, no markdown formatting."""


@dataclass(slots=True)
class CoverLetterResult:
    """Resultado da geração nativa de Cover Letter."""

    cover_letter: str
    language: str
    model: str
    word_count: int
    usage: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {
            "cover_letter": self.cover_letter,
            "language": self.language,
            "model": self.model,
            "word_count": self.word_count,
            "usage": self.usage,
        }


def sanitize_cover_letter_text(text: str) -> str:
    """Remove cercas markdown residuais, substitui em-dash e normaliza quebras de linha."""
    cleaned = (text or "").strip()
    fence_match = _FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.replace(" — ", ", ").replace("—", ", ")
    cleaned = _MULTI_BLANK_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def _truncate_text(value: str, limit: int) -> str:
    text = (value or "").strip()
    if len(text) <= limit:
        return text
    return (
        f"{text[:limit].rstrip()}\n\n"
        "[Content truncated for prompt length. Use only the visible evidence.]"
    )


def _count_words(text: str) -> int:
    return len([tok for tok in re.split(r"\s+", (text or "").strip()) if tok])


async def generate_cover_letter(
    resume_data: dict[str, Any],
    job_description: str,
    llm_client: NativeResumeLLMClient,
    *,
    language: str = "pt",
    forbidden_skills: Sequence[str] = (),
    custom_instructions: str | None = None,
) -> CoverLetterResult:
    """Gera uma carta de apresentação personalizada a partir de ``(tailored_resume, raw_jd)``."""
    jd_clean = (job_description or "").strip()
    if not jd_clean:
        raise ValueError("Descrição da vaga (raw_jd) vazia para geração de Cover Letter.")
    if not isinstance(resume_data, dict) or not resume_data:
        raise ValueError("Currículo estruturado vazio para geração de Cover Letter.")

    normalized_lang = "en" if str(language or "").strip().lower().startswith("en") else "pt"
    output_language = get_language_name(normalized_lang)

    forbidden_clean = [s.strip() for s in forbidden_skills if isinstance(s, str) and s.strip()]
    constraints_block = ""
    if forbidden_clean:
        constraints_block = (
            "\nSTRICT NEGATIVE CONSTRAINT: NEVER claim or imply experience with any of these "
            f"skills/technologies: {', '.join(forbidden_clean[:30])}."
        )

    custom_clean = (custom_instructions or "").strip()[:1000]
    custom_instructions_block = ""
    if custom_clean:
        custom_instructions_block = (
            "\nAdditional candidate preferences (respect factual truthfulness):\n"
            f"{custom_clean}"
        )

    resume_json = _truncate_text(
        json.dumps(resume_data, ensure_ascii=False),
        _MAX_RESUME_CHARS,
    )
    prompt = COVER_LETTER_PROMPT.format(
        output_language=output_language,
        job_description=_truncate_text(jd_clean, _MAX_JD_CHARS),
        resume_data=resume_json,
        constraints_block=constraints_block,
        custom_instructions_block=custom_instructions_block,
    )

    before_count = len(llm_client.usage_records)
    raw = await llm_client.complete_text(
        prompt=prompt,
        system_prompt=(
            "You are a professional career coach and resume writer. "
            "Write concise, factual, resume-grounded cover letters with zero fabricated claims."
        ),
        operation="cover_letter",
        max_tokens=2048,
        temperature=0.4,
    )
    letter = sanitize_cover_letter_text(raw)
    if not letter:
        raise ValueError("LLM retornou carta de apresentação vazia.")

    return CoverLetterResult(
        cover_letter=letter,
        language=normalized_lang,
        model=llm_client.model,
        word_count=_count_words(letter),
        usage=list(llm_client.usage_records[before_count:]),
    )
