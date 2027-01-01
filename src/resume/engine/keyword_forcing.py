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
# Modified from upstream Resume-Matcher (apps/backend/app/services/keyword_forcing.py)
# to run natively inside job-agent using NativeResumeLLMClient.

"""Work user-attested job keywords into a tailored resume with fact verification."""

from __future__ import annotations

import json
import logging
from typing import Any

from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.prompts import KEYWORD_PLACEMENT_PROMPT, get_language_name
from src.resume.engine.schemas import ImproveDiffResult, KeywordPlacement, ResumeChange
from src.resume.engine.tailor import (
    apply_diffs,
    extract_all_resume_text,
    resolve_path,
    sanitize_user_input,
)
from src.resume.engine.text_match import keyword_in_text
from src.resume.engine.writing_quality import (
    fact_violations,
    iter_writing_units,
    path_for_original,
    scrub_em_dashes,
)

logger = logging.getLogger(__name__)

MAX_LINES_PER_KEYWORD = 2
_SKILLS_PATH = "additional.technicalSkills"


def _validate_placement(result: dict[str, Any]) -> dict[str, Any]:
    if "changes" not in result:
        raise ValueError("Keyword placement response is missing 'changes'")
    return ImproveDiffResult.model_validate(
        {"changes": result["changes"], "strategy_notes": ""}
    ).model_dump()


def _skills(data: dict[str, Any]) -> list[str]:
    additional = data.get("additional")
    skills = additional.get("technicalSkills") if isinstance(additional, dict) else []
    return [s for s in skills or [] if isinstance(s, str)]


def _verified_changes(
    data: dict[str, Any], keywords: list[str], proposed: list[ResumeChange]
) -> list[ResumeChange]:
    wanted = {k.casefold(): k for k in keywords}
    known = _skills(data)
    lines_used: dict[str, int] = {}
    seen_paths: set[str] = set()
    accepted: list[ResumeChange] = []

    for change in proposed:
        if change.action == "add_skill":
            value = change.value.strip() if isinstance(change.value, str) else ""
            keyword = wanted.get(value.casefold())
            if change.path == _SKILLS_PATH and keyword:
                accepted.append(change.model_copy(update={"value": keyword, "original": None}))
            continue
        if change.action != "replace" or not isinstance(change.value, str):
            continue
        new_text = change.value
        change = change.model_copy(
            update={"path": path_for_original(data, change.original, change.path)}
        )
        if change.path in seen_paths or (
            change.path != "summary"
            and not change.path.startswith(("workExperience[", "personalProjects["))
        ):
            continue
        before, resolved = resolve_path(data, change.path)
        if not resolved or not isinstance(before, str):
            continue
        after = scrub_em_dashes(new_text)
        placed = [
            k
            for k in keywords
            if keyword_in_text(k, after) and not keyword_in_text(k, before)
        ]
        if not placed or any(lines_used.get(k, 0) >= MAX_LINES_PER_KEYWORD for k in placed):
            continue
        violations = fact_violations(
            before, after, known_terms=known, allowed_additions=placed
        )
        if violations:
            logger.info("Keyword placement dropped at %s: %s", change.path, violations)
            continue
        for k in placed:
            lines_used[k] = lines_used.get(k, 0) + 1
        seen_paths.add(change.path)
        accepted.append(change.model_copy(update={"value": after}))
    return accepted


def keyword_placements(
    before: dict[str, Any], after: dict[str, Any], keywords: list[str]
) -> list[KeywordPlacement]:
    old_units = dict(iter_writing_units(before))
    new_units = dict(iter_writing_units(after))
    old_skills = {s.casefold() for s in _skills(before)}
    new_skills = {s.casefold() for s in _skills(after)}
    placements: list[KeywordPlacement] = []
    for keyword in keywords:
        paths = [
            path
            for path, text in new_units.items()
            if keyword_in_text(keyword, text)
            and not keyword_in_text(keyword, old_units.get(path, ""))
        ]
        if keyword.casefold() in new_skills and keyword.casefold() not in old_skills:
            paths.append(_SKILLS_PATH)
        placements.append(KeywordPlacement(keyword=keyword, paths=paths))
    return placements


async def force_keywords(
    data: dict[str, Any],
    keywords: list[str],
    job_description: str,
    language: str,
    llm_client: NativeResumeLLMClient,
) -> dict[str, Any]:
    pending = [k for k in keywords if not keyword_in_text(k, extract_all_resume_text(data))]
    if not pending:
        return data

    prompt = KEYWORD_PLACEMENT_PROMPT.format(
        keywords="\n".join(f"- {k}" for k in pending),
        resume=json.dumps(
            {
                key: data.get(key)
                for key in ("summary", "workExperience", "personalProjects", "additional")
            },
            ensure_ascii=False,
        ),
        job_description=sanitize_user_input(job_description)[:4000],
        output_language=get_language_name(language),
    )
    try:
        raw = await llm_client.complete_json(
            prompt=prompt,
            system_prompt="You are a careful resume editor. Output only valid JSON.",
            operation="keyword_placement",
            max_tokens=2048,
            temperature=0.0,
            response_validator=_validate_placement,
        )
        proposed = ImproveDiffResult.model_validate(raw).changes
    except Exception as exc:
        logger.warning("Keyword placement failed, falling back to skills list: %s", exc)
        proposed = []

    changes = _verified_changes(data, pending, proposed)
    result, _, _ = apply_diffs(data, changes, allowed_skill_targets=pending)

    skills_text = " ".join(_skills(result))
    summary = result.get("summary") if isinstance(result.get("summary"), str) else ""
    missing = [
        k
        for k in pending
        if not keyword_in_text(k, skills_text) and not keyword_in_text(k, summary)
    ]
    if missing:
        fallback = [
            ResumeChange(
                path=_SKILLS_PATH,
                action="add_skill",
                original=None,
                value=k,
                reason="requested keyword",
            )
            for k in missing
        ]
        result, _, _ = apply_diffs(result, fallback, allowed_skill_targets=missing)
    return result
