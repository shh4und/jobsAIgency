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
# Modified from upstream Resume-Matcher (apps/backend/app/services/text_match.py)
# to run natively inside job-agent.

"""Whole-term keyword matching shared by ATS scoring, tailoring, and refinement."""

from __future__ import annotations

import re

_CJK_CHAR_CLASS = (
    r"[ᄀ-ᇿ぀-ヿ㄰-㆏ㇰ-ㇿ"
    r"㐀-鿿ꥠ-꥿가-퟿豈-﫿"
    r"ｦ-ￜ\U0001b000-\U0001b16f\U00020000-\U0003ffff]"
)
_CJK_RE = re.compile(_CJK_CHAR_CLASS)

_COMPOUND_ORTHOGRAPHY: dict[str, str] = {
    "frontend": r"front[\s-]?end",
    "front-end": r"front[\s-]?end",
    "front end": r"front[\s-]?end",
    "backend": r"back[\s-]?end",
    "back-end": r"back[\s-]?end",
    "back end": r"back[\s-]?end",
    "fullstack": r"full[\s-]?stack",
    "full-stack": r"full[\s-]?stack",
    "full stack": r"full[\s-]?stack",
    "ecommerce": r"e[\s-]?commerce",
    "e-commerce": r"e[\s-]?commerce",
    "microservices": r"micro[\s-]?services",
    "micro-services": r"micro[\s-]?services",
    "micro services": r"micro[\s-]?services",
    "realtime": r"real[\s-]?time",
    "real-time": r"real[\s-]?time",
    "real time": r"real[\s-]?time",
    "multiagent": r"multi[\s-]?agent",
    "multi-agent": r"multi[\s-]?agent",
    "multi agent": r"multi[\s-]?agent",
}

_DOT_JS_TS_RE = re.compile(
    r"^(node|nest|next|vue|react|express|nuxt|angular|three|ember|svelte)\.?([jt]s)$"
)

_ATOMIC_SLASH_TERMS = frozenset(
    {
        "ci/cd",
        "tcp/ip",
        "http/https",
        "ui/ux",
        "ux/ui",
        "i/o",
        "pl/sql",
        "t/sql",
        "b2b/b2c",
        "html/css",
        "rest/json",
    }
)


def _term_regex_body(normalized_keyword: str) -> str:
    compound = _COMPOUND_ORTHOGRAPHY.get(normalized_keyword)
    if compound is not None:
        return compound

    js_match = _DOT_JS_TS_RE.match(normalized_keyword)
    if js_match is not None:
        root, ext = js_match.groups()
        return rf"{re.escape(root)}\.?{re.escape(ext)}"

    if "-" in normalized_keyword and re.fullmatch(
        r"[a-z0-9]{2,}(?:-[a-z0-9]{2,})+", normalized_keyword
    ):
        parts = [re.escape(part) for part in normalized_keyword.split("-")]
        return r"[\s-]+".join(parts)

    return re.escape(normalized_keyword)


def keyword_in_text(keyword: str, text: str) -> bool:
    """Check for a CJK substring or a bounded non-CJK term in text."""
    normalized_keyword = keyword.strip().lower()
    if not normalized_keyword:
        return False
    normalized_text = text.lower()
    if _CJK_RE.search(normalized_keyword):
        return normalized_keyword in normalized_text
    body = _term_regex_body(normalized_keyword)
    pattern = (
        rf"(?:(?<!\w)|(?<={_CJK_CHAR_CLASS}))"
        rf"{body}"
        rf"(?:(?!\w)|(?={_CJK_CHAR_CLASS}))"
    )
    return bool(re.search(pattern, normalized_text))


def ats_keyword_in_text(keyword: str, text: str) -> bool:
    """ATS-scoring keyword matcher with safe slash-alternative splitting (D6)."""
    if keyword_in_text(keyword, text):
        return True
    normalized = keyword.strip().lower()
    if "/" not in normalized or normalized in _ATOMIC_SLASH_TERMS:
        return False
    parts = [part.strip() for part in normalized.split("/") if len(part.strip()) >= 2]
    if len(parts) < 2:
        return False
    return any(keyword_in_text(part, text) for part in parts)


def normalize_skill_key(skill: str) -> str:
    """Normalize a skill for case-insensitive comparisons."""
    return re.sub(r"\s+", " ", skill.strip()).casefold()
