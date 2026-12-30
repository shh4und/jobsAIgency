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
# Modified from upstream Resume-Matcher (apps/frontend/components/resume/
# resume-single-column.tsx, styles/_base.module.css, styles/_tokens.css,
# styles/swiss-single.module.css, lib/types/template-settings.ts,
# lib/utils/skill-groups.ts, lib/print/running-header.ts) to render native
# HTML/CSS and Playwright PDFs inside job-agent without Next.js.

"""Renderizador HTML/CSS nativo do template ``swiss-single`` e geração de PDF via Playwright."""

from __future__ import annotations

import asyncio
import copy
import html
import json
import logging
import os
import re
import shutil
import struct
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal

from playwright.async_api import Browser, Playwright, async_playwright
from playwright.async_api import Error as PlaywrightError

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Constantes e mapas de template-settings (paridade com Resume-Matcher)
# --------------------------------------------------------------------------- #
SKILL_ROW_BREAK = "---"
SPLIT_ENTRY_MIN_BULLETS = 4

COMPACT_MULTIPLIER = 0.6
COMPACT_LINE_HEIGHT_MULTIPLIER = 0.92

SECTION_SPACING_MAP: dict[int, str] = {
    1: "0.375rem",
    2: "0.625rem",
    3: "1rem",
    4: "1.25rem",
    5: "1.5rem",
}

ITEM_SPACING_MAP: dict[int, str] = {
    1: "0.125rem",
    2: "0.25rem",
    3: "0.5rem",
    4: "0.75rem",
    5: "1rem",
}

LINE_HEIGHT_MAP: dict[int, float] = {
    1: 1.15,
    2: 1.25,
    3: 1.35,
    4: 1.45,
    5: 1.55,
}

FONT_SIZE_MAP: dict[int, str] = {
    1: "11px",
    2: "12px",
    3: "14px",
    4: "15px",
    5: "16px",
}

HEADER_SCALE_MAP: dict[int, float] = {
    1: 1.5,
    2: 1.75,
    3: 2.0,
    4: 2.25,
    5: 2.5,
}

SECTION_HEADER_SCALE_MAP: dict[int, float] = {
    1: 1.0,
    2: 1.1,
    3: 1.2,
    4: 1.3,
    5: 1.4,
}

FONT_FAMILY_MAP: dict[str, str] = {
    "serif": '"Noto Serif", ui-serif, Georgia, Cambria, "Times New Roman", Times, serif',
    "sans-serif": '"Noto Sans", ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    "mono": '"Noto Sans Mono", ui-monospace, SFMono-Regular, "SF Mono", Menlo, Monaco, Consolas, monospace',
}

ACCENT_COLOR_MAP: dict[str, tuple[str, str]] = {
    "blue": ("#1D4ED8", "#DBEAFE"),
    "green": ("#15803D", "#DCFCE7"),
    "orange": ("#EA580C", "#FED7AA"),
    "red": ("#DC2626", "#FEE2E2"),
}

DEFAULT_TEMPLATE_SETTINGS: dict[str, Any] = {
    "template": "swiss-single",
    "pageSize": "A4",
    "margins": {"top": 8, "bottom": 8, "left": 8, "right": 8},
    "spacing": {"section": 3, "item": 2, "lineHeight": 3},
    "fontSize": {
        "base": 2,
        "headerScale": 3,
        "headerFont": "serif",
        "bodyFont": "sans-serif",
    },
    "compactMode": True,
    "showContactIcons": True,
    "accentColor": "blue",
    "linkStyle": "chip",
    "listStyle": {
        "skills": "comma",
        "languages": "comma",
        "certifications": "pills",
        "awards": "pills",
    },
    "photoSide": "right",
}

SWISS_TEMPLATE_PRESETS: list[dict[str, Any]] = [
    {
        "id": "compact_one_page",
        "label": "Compacto 1 Página",
        "description": (
            "Densidade otimizada para caber em 1 página A4 com margens enxutas (8mm), "
            "títulos serifados e corpo sans-serif limpo."
        ),
        "is_default": True,
        "settings": {
            "template": "swiss-single",
            "pageSize": "A4",
            "margins": {"top": 8, "bottom": 8, "left": 8, "right": 8},
            "spacing": {"section": 3, "item": 2, "lineHeight": 3},
            "fontSize": {
                "base": 2,
                "headerScale": 3,
                "headerFont": "serif",
                "bodyFont": "sans-serif",
            },
            "compactMode": True,
            "showContactIcons": True,
            "accentColor": "blue",
            "linkStyle": "chip",
            "listStyle": {
                "skills": "comma",
                "languages": "comma",
                "certifications": "pills",
                "awards": "pills",
            },
            "photoSide": "right",
        },
    },
    {
        "id": "classic_swiss",
        "label": "Clássico Suíço",
        "description": (
            "Respiro editorial equilibrado (margens 12mm, modo confortável), "
            "títulos serifados e leitura elegante para currículos de 1 a 2 páginas."
        ),
        "is_default": False,
        "settings": {
            "template": "swiss-single",
            "pageSize": "A4",
            "margins": {"top": 12, "bottom": 12, "left": 12, "right": 12},
            "spacing": {"section": 3, "item": 3, "lineHeight": 3},
            "fontSize": {
                "base": 2,
                "headerScale": 3,
                "headerFont": "serif",
                "bodyFont": "sans-serif",
            },
            "compactMode": False,
            "showContactIcons": True,
            "accentColor": "blue",
            "linkStyle": "chip",
            "listStyle": {
                "skills": "comma",
                "languages": "comma",
                "certifications": "pills",
                "awards": "pills",
            },
            "photoSide": "right",
        },
    },
    {
        "id": "modern_sans",
        "label": "Moderno Sans",
        "description": (
            "Visual técnico contemporâneo 100% sans-serif com skills em pílulas, "
            "links diretos e destaque em verde esmeralda."
        ),
        "is_default": False,
        "settings": {
            "template": "swiss-single",
            "pageSize": "A4",
            "margins": {"top": 10, "bottom": 10, "left": 10, "right": 10},
            "spacing": {"section": 3, "item": 2, "lineHeight": 3},
            "fontSize": {
                "base": 2,
                "headerScale": 3,
                "headerFont": "sans-serif",
                "bodyFont": "sans-serif",
            },
            "compactMode": False,
            "showContactIcons": True,
            "accentColor": "green",
            "linkStyle": "url",
            "listStyle": {
                "skills": "pills",
                "languages": "comma",
                "certifications": "pills",
                "awards": "pills",
            },
            "photoSide": "right",
        },
    },
]


def get_template_presets() -> list[dict[str, Any]]:
    """Retorna os presets de estilo do template nativo ``swiss-single`` normalizados."""
    return [
        {
            "id": preset["id"],
            "label": preset["label"],
            "description": preset["description"],
            "is_default": bool(preset.get("is_default", False)),
            "settings": normalize_template_settings(preset["settings"]),
        }
        for preset in SWISS_TEMPLATE_PRESETS
    ]

DEFAULT_SECTION_META: list[dict[str, Any]] = [
    {
        "id": "personalInfo",
        "key": "personalInfo",
        "displayName": "Personal Info",
        "sectionType": "personalInfo",
        "isDefault": True,
        "isVisible": True,
        "order": 0,
    },
    {
        "id": "summary",
        "key": "summary",
        "displayName": "Summary",
        "sectionType": "text",
        "isDefault": True,
        "isVisible": True,
        "order": 1,
    },
    {
        "id": "workExperience",
        "key": "workExperience",
        "displayName": "Experience",
        "sectionType": "itemList",
        "isDefault": True,
        "isVisible": True,
        "order": 2,
    },
    {
        "id": "education",
        "key": "education",
        "displayName": "Education",
        "sectionType": "itemList",
        "isDefault": True,
        "isVisible": True,
        "order": 3,
    },
    {
        "id": "personalProjects",
        "key": "personalProjects",
        "displayName": "Projects",
        "sectionType": "itemList",
        "isDefault": True,
        "isVisible": True,
        "order": 4,
    },
    {
        "id": "additional",
        "key": "additional",
        "displayName": "Skills & Awards",
        "sectionType": "stringList",
        "isDefault": True,
        "isVisible": True,
        "order": 5,
    },
]

_DEFAULT_EN_NAMES: dict[str, str] = {
    meta["id"]: meta["displayName"] for meta in DEFAULT_SECTION_META
}

_LOCALIZED_SECTION_NAMES: dict[str, dict[str, str]] = {
    "pt": {
        "personalInfo": "Informações Pessoais",
        "summary": "Resumo",
        "workExperience": "Experiência",
        "education": "Formação",
        "personalProjects": "Projetos",
        "additional": "Habilidades e Prêmios",
        "earlierExperience": "Experiência anterior",
    },
    "en": {
        "personalInfo": "Personal Info",
        "summary": "Summary",
        "workExperience": "Experience",
        "education": "Education",
        "personalProjects": "Projects",
        "additional": "Skills & Awards",
        "earlierExperience": "Earlier experience",
    },
}

_LOCALIZED_ADDITIONAL_LABELS: dict[str, dict[str, str]] = {
    "pt": {
        "technicalSkills": "Habilidades Técnicas:",
        "languages": "Idiomas:",
        "certifications": "Certificações:",
        "awards": "Prêmios:",
    },
    "en": {
        "technicalSkills": "Technical Skills:",
        "languages": "Languages:",
        "certifications": "Certifications:",
        "awards": "Awards:",
    },
}

# Lucide-equivalent inline SVG icons (12px for contacts, 10px for project links)
_CONTACT_ICONS: dict[str, str] = {
    "Email": (
        '<svg class="contact-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<rect width="20" height="16" x="2" y="4" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/></svg>'
    ),
    "Phone": (
        '<svg class="contact-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 '
        '19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 '
        '2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 '
        '12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"/></svg>'
    ),
    "Location": (
        '<svg class="contact-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg>'
    ),
    "Website": (
        '<svg class="contact-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/>'
        '<path d="M2 12h20"/></svg>'
    ),
    "LinkedIn": (
        '<svg class="contact-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M16 8a6 6 0 0 1 6 6v7h-4v-7a2 2 0 0 0-2-2 2 2 0 0 0-2 2v7h-4v-7a6 6 0 0 1 6-6z"/>'
        '<rect width="4" height="12" x="2" y="9"/><circle cx="4" cy="4" r="2"/></svg>'
    ),
    "GitHub": (
        '<svg class="contact-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 '
        '0-3.5 0 0-1 0-3 1.5-2.64-.5-5.36-.5-8 0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.403 5.403 0 0 0 '
        '4 9c0 3.5 3 5.5 6 5.5-.39.49-.68 1.05-.85 1.65-.17.6-.22 1.23-.15 1.85v4"/>'
        '<path d="M9 18c-4.51 2-5-2-7-2"/></svg>'
    ),
}

_PROJECT_LINK_ICONS: dict[str, str] = {
    "github": (
        '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 '
        '0-3.5 0 0-1 0-3 1.5-2.64-.5-5.36-.5-8 0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.403 5.403 0 0 0 '
        '4 9c0 3.5 3 5.5 6 5.5-.39.49-.68 1.05-.85 1.65-.17.6-.22 1.23-.15 1.85v4"/>'
        '<path d="M9 18c-4.51 2-5-2-7-2"/></svg>'
    ),
    "website": (
        '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M15 3h6v6"/><path d="M10 14 21 3"/>'
        '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>'
    ),
}

_LABELED_SKILL_RE = re.compile(r"^([^,:：，、]{1,40})(?::(?:\s+(.*))?|：\s*(.*))$")
_DATE_MONTH_YEAR_PAIR_RE = re.compile(
    r"(?<![A-Za-z])([A-Za-z]+\.?\s+\d{4})\s+([A-Za-z]+\.?\s+\d{4})"
)
_DATE_YEAR_PAIR_RE = re.compile(r"(\d{4})\s+(\d{4})")
_DATE_MONTH_PRESENT_RE = re.compile(
    r"(?<![a-z])([a-z]+\.?\s+\d{4})\s+(Present|Current|Now|Ongoing)",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- #
# Helpers puros de normalização, sanitização e skill grouping
# --------------------------------------------------------------------------- #
def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))


def _parse_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
    return default


def normalize_template_settings(raw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Mescla ``template_settings`` arbitrários sobre ``DEFAULT_TEMPLATE_SETTINGS``."""
    cfg = copy.deepcopy(DEFAULT_TEMPLATE_SETTINGS)
    if not isinstance(raw, dict):
        return cfg

    template = raw.get("template")
    if isinstance(template, str) and template.strip():
        cfg["template"] = template.strip()

    page_size = str(raw.get("pageSize") or cfg["pageSize"]).strip().upper()
    cfg["pageSize"] = "LETTER" if page_size == "LETTER" else "A4"

    margins = raw.get("margins")
    if isinstance(margins, dict):
        for side in ("top", "bottom", "left", "right"):
            cfg["margins"][side] = _clamp_int(
                margins.get(side), 5, 25, cfg["margins"][side]
            )

    spacing = raw.get("spacing")
    if isinstance(spacing, dict):
        for key in ("section", "item", "lineHeight"):
            cfg["spacing"][key] = _clamp_int(
                spacing.get(key), 1, 5, cfg["spacing"][key]
            )

    font_size = raw.get("fontSize")
    if isinstance(font_size, dict):
        cfg["fontSize"]["base"] = _clamp_int(
            font_size.get("base"), 1, 5, cfg["fontSize"]["base"]
        )
        cfg["fontSize"]["headerScale"] = _clamp_int(
            font_size.get("headerScale"), 1, 5, cfg["fontSize"]["headerScale"]
        )
        hf = font_size.get("headerFont")
        if hf in FONT_FAMILY_MAP:
            cfg["fontSize"]["headerFont"] = hf
        bf = font_size.get("bodyFont")
        if bf in FONT_FAMILY_MAP:
            cfg["fontSize"]["bodyFont"] = bf

    cfg["compactMode"] = _parse_bool(raw.get("compactMode"), cfg["compactMode"])
    cfg["showContactIcons"] = _parse_bool(
        raw.get("showContactIcons"), cfg["showContactIcons"]
    )

    accent = raw.get("accentColor")
    if accent in ACCENT_COLOR_MAP:
        cfg["accentColor"] = accent

    link_style = raw.get("linkStyle")
    if link_style in ("chip", "url", "text"):
        cfg["linkStyle"] = link_style

    list_style = raw.get("listStyle")
    if isinstance(list_style, dict):
        for row in ("skills", "languages", "certifications", "awards"):
            val = list_style.get(row)
            if val in ("pills", "comma"):
                cfg["listStyle"][row] = val

    photo_side = raw.get("photoSide")
    if photo_side in ("left", "right"):
        cfg["photoSide"] = photo_side

    return cfg


def format_date_range(date_string: str | None) -> str:
    """Normaliza separadores de intervalo de datas para hífen ASCII (ATS-friendly)."""
    if not date_string:
        return ""
    formatted = re.sub(r"[–—]", "-", str(date_string))
    segments = formatted.split("-")
    normalized_segments: list[str] = []
    for idx, seg in enumerate(segments):
        part = seg.lstrip() if idx > 0 else seg
        part = part.rstrip() if idx < len(segments) - 1 else part
        normalized_segments.append(part)
    formatted = " - ".join(normalized_segments)
    formatted = _DATE_MONTH_YEAR_PAIR_RE.sub(r"\1 - \2", formatted)
    formatted = _DATE_YEAR_PAIR_RE.sub(r"\1 - \2", formatted)
    formatted = _DATE_MONTH_PRESENT_RE.sub(r"\1 - \2", formatted)
    return formatted


def _css_string(value: str) -> str:
    """Escapa uma string para literal CSS ``"..."`` com segurança total."""
    out: list[str] = []
    for ch in value:
        if ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ("0" <= ch <= "9") or ch == " ":
            out.append(ch)
        else:
            out.append(f"\\{ord(ch):x} ")
    return '"' + "".join(out) + '"'


def build_running_header_css(name: str | None) -> str:
    """Regra ``@page`` para cabeçalho ``Nome · 2 / 3`` nas páginas 2+."""
    trimmed = re.sub(r"\s+", " ", (name or "")).strip()
    prefix = f"{_css_string(f'{trimmed} · ')} " if trimmed else ""
    return "\n".join(
        [
            "@page {",
            "  @top-right {",
            f'    content: {prefix}counter(page) " / " counter(pages);',
            "    font: 7.5pt/1 Helvetica, Arial, sans-serif;",
            "    color: #6b6b6b;",
            "    vertical-align: bottom;",
            "    padding-bottom: 2mm;",
            "  }",
            "}",
            "@page :first {",
            "  @top-right { content: none; }",
            "}",
        ]
    )


def _split_skills(text: str) -> list[str]:
    """Divide skills por vírgula fora de parênteses/colchetes."""
    items: list[str] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(text):
        if ch in "([（":
            depth += 1
        elif ch in ")]）" and depth > 0:
            depth -= 1
        elif ch in ",，、" and depth == 0:
            items.append(text[start:idx])
            start = idx + 1
    items.append(text[start:])
    return [item.strip() for item in items if item.strip()]


@dataclass(slots=True)
class SkillRow:
    label: str | None
    items: list[str]


def group_skills(lines: list[Any]) -> list[SkillRow]:
    """Agrupa linhas de ``technicalSkills`` respeitando ``Label: a, b`` e ``---``."""
    rows: list[SkillRow] = []
    open_row: SkillRow | None = None
    for raw in lines:
        line = raw.strip() if isinstance(raw, str) else ""
        if not line:
            continue
        if line == SKILL_ROW_BREAK:
            open_row = None
            continue
        match = _LABELED_SKILL_RE.match(line)
        if match and match.group(1).strip():
            label = match.group(1).strip()
            rest = match.group(2) if match.group(2) is not None else (match.group(3) or "")
            row = SkillRow(label=label, items=_split_skills(rest))
            rows.append(row)
            open_row = row if not row.items else None
            continue
        if open_row is None:
            open_row = SkillRow(label=None, items=[])
            rows.append(open_row)
        open_row.items.append(line)
    return [row for row in rows if row.items]


class _SafeInlineHtmlSanitizer(HTMLParser):
    """Permite apenas tags inline seguras (strong/b/em/i/u/a) como SafeHtml/DOMPurify."""

    _ALLOWED_TAGS = frozenset({"strong", "b", "em", "i", "u", "a"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._stack: list[str] = []

    @staticmethod
    def _safe_href(href: str) -> str | None:
        cleaned = href.strip()
        if not cleaned:
            return None
        low = cleaned.lower()
        if low.startswith(("http://", "https://", "mailto:", "tel:")):
            return cleaned
        return None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low not in self._ALLOWED_TAGS:
            return
        if low == "a":
            href: str | None = None
            for k, v in attrs:
                if k.lower() == "href" and v is not None:
                    href = self._safe_href(v)
                    break
            if href:
                self._parts.append(
                    f'<a href="{html.escape(href, quote=True)}" '
                    'target="_blank" rel="noopener noreferrer">'
                )
            else:
                self._parts.append("<a>")
        else:
            self._parts.append(f"<{low}>")
        self._stack.append(low)

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in self._ALLOWED_TAGS and low in self._stack:
            # Fecha até a tag correspondente para manter HTML bem-formado
            while self._stack:
                top = self._stack.pop()
                self._parts.append(f"</{top}>")
                if top == low:
                    break

    def handle_data(self, data: str) -> None:
        self._parts.append(html.escape(data, quote=False))

    def get_html(self) -> str:
        while self._stack:
            self._parts.append(f"</{self._stack.pop()}>")
        return "".join(self._parts)


def sanitize_inline_html(text: str) -> str:
    """Sanitiza texto de bullet preservando apenas formatação inline segura."""
    if not text:
        return ""
    if "<" not in text:
        return html.escape(text, quote=False)
    parser = _SafeInlineHtmlSanitizer()
    parser.feed(text)
    parser.close()
    return parser.get_html()


def _bare_url(url: str) -> str:
    cleaned = re.sub(r"^https?://", "", url.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"^www\.", "", cleaned, flags=re.IGNORECASE)
    return cleaned.rstrip("/")


def _url_host(url: str) -> str:
    return _bare_url(url).split("/", 1)[0]


def _normalize_href(url: str) -> str:
    stripped = url.strip()
    if re.match(r"^https?://", stripped, flags=re.IGNORECASE):
        return stripped
    return f"https://{stripped}"


def _localized_sorted_sections(
    resume_data: dict[str, Any], lang: Literal["pt", "en"]
) -> list[dict[str, Any]]:
    raw_meta = resume_data.get("sectionMeta")
    sections = (
        [copy.deepcopy(m) for m in raw_meta if isinstance(m, dict)]
        if isinstance(raw_meta, list) and raw_meta
        else copy.deepcopy(DEFAULT_SECTION_META)
    )
    lang_names = _LOCALIZED_SECTION_NAMES[lang]
    localized: list[dict[str, Any]] = []
    for sec in sections:
        if sec.get("isVisible", True) is False:
            continue
        sec_id = str(sec.get("id") or sec.get("key") or "")
        display_name = str(sec.get("displayName") or "")
        if sec.get("isDefault", True) and sec_id in _DEFAULT_EN_NAMES:
            if not display_name or display_name == _DEFAULT_EN_NAMES[sec_id]:
                sec["displayName"] = lang_names.get(sec_id, display_name)
        localized.append(sec)
    localized.sort(key=lambda s: int(s.get("order", 0)) if isinstance(s.get("order"), (int, float)) else 0)
    return localized


def _settings_to_css_vars(settings: dict[str, Any], *, print_mode: bool = True) -> dict[str, str]:
    compact = bool(settings["compactMode"])
    spacing = settings["spacing"]
    font_size = settings["fontSize"]
    margins = settings["margins"]
    accent_primary, accent_light = ACCENT_COLOR_MAP[settings["accentColor"]]

    sec_gap = SECTION_SPACING_MAP[spacing["section"]]
    item_gap = ITEM_SPACING_MAP[spacing["item"]]
    line_height = LINE_HEIGHT_MAP[spacing["lineHeight"]]
    if compact:
        sec_gap = f"calc({sec_gap} * {COMPACT_MULTIPLIER})"
        item_gap = f"calc({item_gap} * {COMPACT_MULTIPLIER})"
        line_height = round(line_height * COMPACT_LINE_HEIGHT_MULTIPLIER, 4)

    # No modo print do Playwright, as margens vão no page.pdf(margin=...),
    # zerando o padding interno para que cada página receba margens uniformes.
    if print_mode:
        m_top = m_bottom = m_left = m_right = "0mm"
    else:
        m_top = f"{margins['top']}mm"
        m_bottom = f"{margins['bottom']}mm"
        m_left = f"{margins['left']}mm"
        m_right = f"{margins['right']}mm"

    return {
        "--section-gap": sec_gap,
        "--item-gap": item_gap,
        "--line-height": str(line_height),
        "--font-size-base": FONT_SIZE_MAP[font_size["base"]],
        "--header-scale": str(HEADER_SCALE_MAP[font_size["headerScale"]]),
        "--section-header-scale": str(SECTION_HEADER_SCALE_MAP[font_size["headerScale"]]),
        "--header-font": FONT_FAMILY_MAP[font_size["headerFont"]],
        "--body-font": FONT_FAMILY_MAP[font_size["bodyFont"]],
        "--margin-top": m_top,
        "--margin-bottom": m_bottom,
        "--margin-left": m_left,
        "--margin-right": m_right,
        "--resume-accent-primary": accent_primary,
        "--resume-accent-light": accent_light,
    }


def _resume_item_attr(bullets: list[Any] | None = None) -> str:
    if bullets and len(bullets) >= SPLIT_ENTRY_MIN_BULLETS:
        return 'data-resume-item="split"'
    return 'data-resume-item=""'


def _render_description_list(
    items: Any, styles: Any = None, *, text_class: str = "resume-text-sm"
) -> str:
    if not isinstance(items, list) or not items:
        return ""
    style_list = styles if isinstance(styles, list) else []
    li_parts: list[str] = []
    for idx, raw in enumerate(items):
        if not isinstance(raw, str) or not raw.strip():
            continue
        show_marker = not (idx < len(style_list) and style_list[idx] == "plain")
        li_cls = "desc-li desc-li-bullet" if show_marker else "desc-li"
        marker_html = (
            '<span class="desc-marker" aria-hidden="true">•&nbsp;</span>'
            if show_marker
            else ""
        )
        li_parts.append(
            f'<li class="{li_cls}">{marker_html}'
            f'<span class="safe-html">{sanitize_inline_html(raw)}</span></li>'
        )
    if not li_parts:
        return ""
    return f'<ul class="resume-list {text_class}">{"".join(li_parts)}</ul>'


def _render_project_link(kind: Literal["github", "website"], url: str) -> str:
    href = html.escape(_normalize_href(url), quote=True)
    bare = html.escape(_bare_url(url))
    label = "GitHub" if kind == "github" else html.escape(_url_host(url))
    icon = _PROJECT_LINK_ICONS[kind]
    return (
        f'<a href="{href}" target="_blank" rel="noopener noreferrer" class="resume-link-pill">'
        f'<span class="resume-link-icon" aria-hidden="true">{icon}</span>'
        f'<span class="resume-link-url">{bare}</span>'
        f'<span class="resume-link-label">{label}</span>'
        "</a>"
    )


def _render_tag_list(items: list[str], row: str) -> str:
    parts: list[str] = []
    for idx, item in enumerate(items):
        if idx > 0:
            parts.append('<span class="resume-tag-separator">, </span>')
        parts.append(f'<span class="resume-skill-pill">{html.escape(item)}</span>')
    return f'<span class="resume-tag-list" data-list-row="{html.escape(row, quote=True)}">{"".join(parts)}</span>'


def _render_contact_detail(
    label: str,
    value: str | None,
    *,
    href_prefix: str = "",
    show_icons: bool = True,
) -> str | None:
    if not value or not str(value).strip():
        return None
    raw_val = str(value).strip()
    final_prefix = href_prefix
    if (
        label in ("Website", "LinkedIn", "GitHub")
        and not raw_val.lower().startswith(("http://", "https://", "//"))
    ):
        final_prefix = "https://"

    href = final_prefix + raw_val
    is_link = final_prefix.startswith(("http", "mailto:", "tel:"))

    display = raw_val
    if is_link and label in ("LinkedIn", "GitHub", "Website"):
        display = re.sub(r"^https?://", "", display, flags=re.IGNORECASE)
        display = re.sub(r"^www\.", "", display, flags=re.IGNORECASE)

    icon_html = _CONTACT_ICONS.get(label, "") if show_icons else ""
    if is_link:
        inner = (
            f'<a href="{html.escape(href, quote=True)}" target="_blank" '
            f'rel="noopener noreferrer" class="resume-link">{html.escape(display)}</a>'
        )
    else:
        inner = f'<span style="color: var(--resume-text-primary);">{html.escape(display)}</span>'
    return f'<span class="contact-item">{icon_html}{inner}</span>'


def _render_earlier_experience(items: list[dict[str, Any]], label: str) -> str:
    lines: list[str] = []
    for entry in items:
        parts = [
            str(entry.get("title") or "").strip(),
            str(entry.get("company") or "").strip(),
            format_date_range(entry.get("years")).strip(),
        ]
        joined = ", ".join(p for p in parts if p)
        if joined:
            lines.append(f'<li class="resume-text">{html.escape(joined)}</li>')
    if not lines:
        return ""
    return (
        '<div class="resume-item" data-earlier-experience="">'
        f'<p data-resume-section-title="" class="resume-item-title">{html.escape(label)}</p>'
        f'<ul class="earlier-list">{"".join(lines)}</ul>'
        "</div>"
    )


def _render_additional_section(
    additional: dict[str, Any],
    display_name: str,
    labels: dict[str, str],
) -> str:
    raw_skills = additional.get("technicalSkills") or []
    raw_langs = additional.get("languages") or []
    raw_certs = additional.get("certificationsTraining") or []
    raw_awards = additional.get("awards") or []

    skill_rows = group_skills(raw_skills if isinstance(raw_skills, list) else [])
    languages = [s.strip() for s in raw_langs if isinstance(s, str) and s.strip()]
    certs = [s.strip() for s in raw_certs if isinstance(s, str) and s.strip()]
    awards = [s.strip() for s in raw_awards if isinstance(s, str) and s.strip()]

    if not (skill_rows or languages or certs or awards):
        return ""

    row_blocks: list[str] = []
    for idx, row in enumerate(skill_rows):
        row_label = html.escape(labels["technicalSkills"]) if idx == 0 else ""
        tags_html = _render_tag_list(row.items, "skills")
        if row.label:
            content = (
                f'<span class="min-w-0"><span class="font-bold">{html.escape(row.label)}: </span>'
                f"{tags_html}</span>"
            )
        else:
            content = tags_html
        row_blocks.append(
            f'<div {_resume_item_attr()} class="additional-row">'
            f'<span class="additional-label">{row_label}</span>'
            f"{content}</div>"
        )

    for row_key, items_list, label_key in (
        ("languages", languages, "languages"),
        ("certifications", certs, "certifications"),
        ("awards", awards, "awards"),
    ):
        if items_list:
            row_blocks.append(
                f'<div {_resume_item_attr()} class="additional-row">'
                f'<span class="additional-label">{html.escape(labels[label_key])}</span>'
                f"{_render_tag_list(items_list, row_key)}</div>"
            )

    return (
        '<div data-resume-section="" class="resume-section">'
        f'<h3 data-resume-section-title="" class="resume-section-title">{html.escape(display_name)}</h3>'
        f'<div class="resume-stack resume-text-sm">{"".join(row_blocks)}</div>'
        "</div>"
    )


def _render_custom_section(
    section_meta: dict[str, Any],
    custom_section: dict[str, Any],
) -> str:
    sec_type = str(section_meta.get("sectionType") or custom_section.get("sectionType") or "")
    display_name = str(section_meta.get("displayName") or section_meta.get("key") or "")
    body = ""

    if sec_type == "text":
        text = str(custom_section.get("text") or "").strip()
        if not text:
            return ""
        body = f'<p class="text-justify resume-text">{html.escape(text)}</p>'
    elif sec_type == "stringList":
        strings = [
            s.strip()
            for s in (custom_section.get("strings") or [])
            if isinstance(s, str) and s.strip()
        ]
        if not strings:
            return ""
        body = f'<div class="resume-text-sm">{html.escape(", ".join(strings))}</div>'
    elif sec_type == "itemList":
        items = custom_section.get("items") or []
        if not isinstance(items, list) or not items:
            return ""
        item_html: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            title = html.escape(str(item.get("title") or ""))
            years = format_date_range(item.get("years"))
            subtitle = str(item.get("subtitle") or "").strip()
            location = str(item.get("location") or "").strip()
            desc = item.get("description") if isinstance(item.get("description"), list) else []
            styles = item.get("descriptionStyles")
            years_html = (
                f'<span class="resume-meta-sm shrink-0 ml-4">{html.escape(years)}</span>'
                if years
                else ""
            )
            sub_row = ""
            if subtitle or location:
                sub_parts = []
                if subtitle:
                    sub_parts.append(f"<span>{html.escape(subtitle)}</span>")
                if location:
                    sub_parts.append(f"<span>{html.escape(location)}</span>")
                sub_row = (
                    f'<div class="row-between-center resume-row resume-item-subtitle">'
                    f'{"".join(sub_parts)}</div>'
                )
            item_html.append(
                f'<div {_resume_item_attr(desc)} class="resume-item">'
                f'<div class="row-between-baseline resume-row-tight">'
                f'<h4 class="resume-item-title">{title}</h4>{years_html}</div>'
                f"{sub_row}"
                f"{_render_description_list(desc, styles)}"
                "</div>"
            )
        if not item_html:
            return ""
        body = f'<div class="resume-items">{"".join(item_html)}</div>'
    else:
        return ""

    return (
        '<div data-resume-section="" class="resume-section">'
        f'<h3 data-resume-section-title="" class="resume-section-title">{html.escape(display_name)}</h3>'
        f"{body}"
        "</div>"
    )


_SWISS_SINGLE_CSS = """
*, *::before, *::after {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}

html, body {
  background: #ffffff;
  color: #1f2937;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}

.resume-print {
  width: 100%;
  background: #ffffff;
}

.resume-body {
  --resume-font-mono: "Noto Sans Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  --resume-text-primary: #000000;
  --resume-text-secondary: #374151;
  --resume-text-tertiary: #4b5563;
  --resume-text-body: #1f2937;
  --resume-border-primary: #9ca3af;
  --resume-border-secondary: #d1d5db;
  --resume-border-tertiary: #e5e7eb;
  --resume-accent-bg: #f3f4f6;
  --resume-accent-primary: #1d4ed8;
  --resume-accent-light: #dbeafe;

  --section-gap: 1rem;
  --item-gap: 0.25rem;
  --line-height: 1.35;
  --font-size-base: 14px;
  --header-scale: 2;
  --section-header-scale: 1.2;
  --header-font: "Noto Serif", ui-serif, Georgia, Cambria, "Times New Roman", Times, serif;
  --body-font: "Noto Sans", ui-sans-serif, system-ui, sans-serif;
  --margin-top: 0mm;
  --margin-bottom: 0mm;
  --margin-left: 0mm;
  --margin-right: 0mm;

  font-family: var(--body-font);
  font-size: var(--font-size-base);
  line-height: var(--line-height);
  color: var(--resume-text-body);
  text-rendering: geometricPrecision;
  padding: var(--margin-top) var(--margin-right) var(--margin-bottom) var(--margin-left);
}

.swiss-container {
  width: 100%;
}

.resume-header {
  text-align: center;
  margin-bottom: var(--section-gap);
  padding-bottom: calc(var(--item-gap) * 1.25);
  border-bottom: 1px solid var(--resume-border-primary);
}

.resume-photo-header {
  --resume-photo-width: 27mm;
  position: relative;
  box-sizing: content-box;
  padding-inline-end: calc(var(--resume-photo-width) + 4mm);
  padding-inline-start: calc(var(--resume-photo-width) + 4mm);
  min-height: calc(var(--resume-photo-width) * 45 / 35);
}

.resume-photo {
  position: absolute;
  top: 0;
  right: 0;
  width: var(--resume-photo-width);
  aspect-ratio: 35 / 45;
  object-fit: cover;
}

.resume-body[data-photo-side='left'] .resume-photo {
  right: auto;
  left: 0;
}

.resume-name {
  font-size: calc(var(--font-size-base) * var(--header-scale));
  font-family: var(--header-font);
  font-weight: 700;
  color: var(--resume-text-primary);
  letter-spacing: -0.025em;
  text-transform: uppercase;
  margin-bottom: 0.25rem;
}

.resume-title {
  font-size: calc(var(--font-size-base) * 1.15);
  font-family: var(--resume-font-mono);
  font-weight: 400;
  color: var(--resume-text-tertiary);
  letter-spacing: 0.025em;
  text-transform: uppercase;
  margin-bottom: 0.75rem;
}

.resume-meta {
  font-family: var(--resume-font-mono);
  font-size: calc(var(--font-size-base) * 0.82);
  color: var(--resume-text-tertiary);
}

.resume-meta-sm {
  font-family: var(--resume-font-mono);
  font-size: calc(var(--font-size-base) * 0.75);
  color: var(--resume-text-tertiary);
}

.contact-line {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  column-gap: 0.25rem;
  row-gap: 0.25rem;
}

.contact-item {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
}

.contact-icon {
  flex-shrink: 0;
}

.text-muted {
  color: var(--resume-text-tertiary);
}

.resume-link {
  color: var(--resume-text-primary);
  text-decoration: none;
  overflow-wrap: anywhere;
}

.resume-link:hover {
  text-decoration: underline;
}

.resume-section {
  margin-bottom: var(--section-gap);
}

.resume-section:last-child {
  margin-bottom: 0;
}

.resume-section-title {
  font-size: calc(var(--font-size-base) * var(--section-header-scale));
  font-family: var(--header-font);
  font-weight: 700;
  text-transform: uppercase;
  border-bottom: 1px solid var(--resume-border-primary);
  margin-bottom: var(--item-gap);
  padding-bottom: 0.125rem;
  letter-spacing: 0.05em;
  color: var(--resume-text-primary);
  break-after: avoid;
  page-break-after: avoid;
  orphans: 3;
  widows: 3;
}

.resume-items {
  display: flex;
  flex-direction: column;
  gap: calc(var(--item-gap) * 2);
}

.resume-item {
  margin-bottom: var(--item-gap);
}

.resume-item:last-child {
  margin-bottom: 0;
}

.resume-items > .resume-item {
  margin-bottom: 0;
}

.row-between-baseline {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
}

.row-between-center {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.project-title-group {
  display: flex;
  align-items: baseline;
  gap: 0.5rem;
  flex-wrap: wrap;
}

.project-links {
  display: inline-flex;
  gap: 0.375rem;
  align-items: center;
}

.resume-row {
  margin-bottom: var(--item-gap);
}

.resume-row-tight {
  margin-bottom: calc(var(--item-gap) * 0.6);
}

.resume-item-title {
  font-family: var(--body-font);
  font-size: var(--font-size-base);
  font-weight: 700;
  color: var(--resume-text-primary);
}

.resume-item-subtitle {
  font-family: var(--body-font);
  font-size: calc(var(--font-size-base) * 0.95);
  font-weight: 600;
  color: var(--resume-text-secondary);
}

.resume-date {
  font-family: var(--resume-font-mono);
  font-size: calc(var(--font-size-base) * 0.75);
  color: var(--resume-text-tertiary);
  white-space: nowrap;
  flex-shrink: 0;
  text-align: right;
  margin-left: 1rem;
}

.ml-4 {
  margin-left: 1rem;
}

.shrink-0 {
  flex-shrink: 0;
}

.min-w-0 {
  min-width: 0;
}

.font-bold {
  font-weight: 700;
}

.text-justify {
  text-align: justify;
}

.resume-text {
  font-family: var(--body-font);
}

.resume-text-sm {
  font-family: var(--body-font);
  font-size: calc(var(--font-size-base) * 0.92);
}

.resume-stack {
  display: flex;
  flex-direction: column;
  gap: var(--item-gap);
}

.resume-list {
  display: flex;
  flex-direction: column;
  gap: calc(var(--item-gap) * 0.75);
  list-style: none;
  padding: 0;
  margin: 0;
}

.desc-li {
  display: flex;
}

.desc-li-bullet {
  margin-left: 1rem;
}

.desc-marker {
  margin-right: 0.375rem;
  flex-shrink: 0;
}

.earlier-list {
  list-style: none;
  padding: 0;
  margin: 0;
}

.additional-row {
  display: flex;
  align-items: baseline;
}

.additional-label {
  font-weight: 700;
  width: 8rem;
  flex-shrink: 0;
}

.resume-skill-pill {
  font-family: var(--resume-font-mono);
  font-size: calc(var(--font-size-base) * 0.75);
  padding: 0.125rem 0.375rem;
  background-color: var(--resume-accent-bg);
  color: var(--resume-text-body);
  border: 1px solid var(--resume-border-secondary);
  border-radius: 4px;
  max-width: 100%;
  overflow-wrap: anywhere;
}

.resume-tag-list .resume-skill-pill {
  display: inline-block;
  margin-bottom: 0.25rem;
}

.resume-tag-separator {
  color: transparent;
}

.resume-link-pill {
  font-family: var(--resume-font-mono);
  font-size: calc(var(--font-size-base) * 0.7);
  padding: 0.125rem 0.375rem;
  color: var(--resume-text-primary);
  border: 1px solid var(--resume-border-secondary);
  border-radius: 2px;
  text-decoration: none;
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
}

.resume-link-label {
  display: none;
}

.resume-body[data-link-style='url'] .resume-link-pill,
.resume-body[data-link-style='text'] .resume-link-pill {
  font-family: inherit;
  font-size: inherit;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: none;
  text-decoration: underline;
  text-underline-offset: 2px;
}

.resume-body[data-link-style='url'] .resume-link-icon,
.resume-body[data-link-style='text'] .resume-link-icon,
.resume-body[data-link-style='text'] .resume-link-url {
  display: none;
}

.resume-body[data-link-style='text'] .resume-link-label {
  display: inline;
}

.resume-body[data-list-skills='comma'] [data-list-row='skills'] .resume-skill-pill,
.resume-body[data-list-languages='comma'] [data-list-row='languages'] .resume-skill-pill,
.resume-body[data-list-certifications='comma'] [data-list-row='certifications'] .resume-skill-pill,
.resume-body[data-list-awards='comma'] [data-list-row='awards'] .resume-skill-pill {
  display: inline;
  margin-bottom: 0;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: none;
  font: inherit;
  color: inherit;
}

.resume-body[data-list-skills='comma'] [data-list-row='skills'] .resume-tag-separator,
.resume-body[data-list-languages='comma'] [data-list-row='languages'] .resume-tag-separator,
.resume-body[data-list-certifications='comma'] [data-list-row='certifications'] .resume-tag-separator,
.resume-body[data-list-awards='comma'] [data-list-row='awards'] .resume-tag-separator {
  display: inline;
  width: auto;
  color: inherit;
  white-space: normal;
}

.safe-html strong, .safe-html b { font-weight: 700; }
.safe-html em, .safe-html i { font-style: italic; }
.safe-html u { text-decoration: underline; }
.safe-html a { color: inherit; text-decoration: underline; }

/* Page-break hooks (paridade com Resume-Matcher globals.css) */
[data-resume-item],
[data-no-break],
[data-resume-section] li {
  break-inside: avoid;
}

[data-resume-item='split'] {
  break-inside: auto;
}

[data-resume-item='split']
  :not(ul, ol, li, li *, :has(ul, ol), :is(ul, ol) ~ *, :is(ul, ol) ~ * *) {
  break-after: avoid;
}

[data-resume-item='split'] :is(ul, ol) {
  break-before: avoid;
}

[data-resume-item='split'] li:first-child {
  break-after: avoid;
}

[data-resume-item='split'] li:last-child {
  break-before: avoid;
}

@media print {
  .resume-section-title {
    break-after: avoid !important;
    page-break-after: avoid !important;
  }

  .resume-section-title + .resume-items > *:first-child,
  .resume-section-title + p,
  .resume-section-title + ul,
  .resume-section-title + .resume-item {
    break-before: avoid !important;
    page-break-before: avoid !important;
  }

  .safe-html a {
    color: inherit !important;
    text-decoration: underline !important;
  }
}
"""


def render_swiss_single_html(
    resume_data: dict[str, Any],
    *,
    template_settings: dict[str, Any] | None = None,
    lang: str = "pt",
    photo: str | None = None,
    print_mode: bool = True,
) -> str:
    """Renderiza ``ResumeData`` no template ``swiss-single`` em HTML autônomo."""
    eff_lang: Literal["pt", "en"] = "en" if str(lang or "pt").lower().startswith("en") else "pt"
    html_lang = "en" if eff_lang == "en" else "pt-BR"
    cfg = normalize_template_settings(template_settings)
    css_vars = _settings_to_css_vars(cfg, print_mode=print_mode)
    inline_vars = "; ".join(f"{k}: {v}" for k, v in css_vars.items())

    personal = resume_data.get("personalInfo") or {}
    if not isinstance(personal, dict):
        personal = {}

    summary = str(resume_data.get("summary") or "").strip()
    work_exp = resume_data.get("workExperience") or []
    education = resume_data.get("education") or []
    projects = resume_data.get("personalProjects") or []
    additional = resume_data.get("additional") or {}
    custom_sections = resume_data.get("customSections") or {}

    sorted_sections = _localized_sorted_sections(resume_data, eff_lang)
    add_labels = _LOCALIZED_ADDITIONAL_LABELS[eff_lang]
    earlier_label = _LOCALIZED_SECTION_NAMES[eff_lang]["earlierExperience"]

    # Header
    header_html = ""
    if personal:
        name = str(personal.get("name") or "").strip()
        title = str(personal.get("title") or "").strip()
        show_icons = bool(cfg["showContactIcons"])

        contact_entries: list[str] = []
        for label, key, prefix in (
            ("Email", "email", "mailto:"),
            ("Phone", "phone", "tel:"),
            ("Location", "location", ""),
            ("Website", "website", ""),
            ("LinkedIn", "linkedin", ""),
            ("GitHub", "github", ""),
        ):
            rendered = _render_contact_detail(
                label, personal.get(key), href_prefix=prefix, show_icons=show_icons
            )
            if rendered:
                if contact_entries:
                    contact_entries.append('<span class="text-muted">,</span>')
                contact_entries.append(rendered)

        photo_cls = " resume-photo-header" if photo else ""
        photo_img = (
            f'<img src="{html.escape(photo, quote=True)}" alt="" class="resume-photo" />'
            if photo
            else ""
        )
        name_html = f'<h1 class="resume-name">{html.escape(name)}</h1>' if name else ""
        title_html = f'<h2 class="resume-title">{html.escape(title)}</h2>' if title else ""
        contacts_html = (
            f'<div class="contact-line resume-meta">{"".join(contact_entries)}</div>'
            if contact_entries
            else ""
        )
        header_html = (
            f'<header class="resume-header{photo_cls}">'
            f"{name_html}{title_html}{contacts_html}{photo_img}</header>"
        )

    # Body sections
    sections_html: list[str] = []
    for sec in sorted_sections:
        key = str(sec.get("key") or "")
        display_name = str(sec.get("displayName") or key)
        if key == "personalInfo":
            continue

        if key == "summary":
            if summary:
                sections_html.append(
                    '<div data-resume-section="" class="resume-section">'
                    f'<h3 data-resume-section-title="" class="resume-section-title">{html.escape(display_name)}</h3>'
                    f'<p class="text-justify resume-text">{html.escape(summary)}</p>'
                    "</div>"
                )
        elif key == "workExperience":
            if isinstance(work_exp, list) and work_exp:
                full_entries = [
                    e for e in work_exp if isinstance(e, dict) and not e.get("condensed")
                ]
                condensed_entries = [
                    e for e in work_exp if isinstance(e, dict) and e.get("condensed")
                ]
                items_parts: list[str] = []
                for exp in full_entries:
                    desc = exp.get("description") if isinstance(exp.get("description"), list) else []
                    styles = exp.get("descriptionStyles")
                    loc = str(exp.get("location") or "").strip()
                    loc_html = f"<span>{html.escape(loc)}</span>" if loc else ""
                    items_parts.append(
                        f'<div {_resume_item_attr(desc)} class="resume-item">'
                        '<div class="row-between-baseline resume-row-tight">'
                        f'<h4 class="resume-item-title">{html.escape(str(exp.get("title") or ""))}</h4>'
                        f'<span class="resume-date">{html.escape(format_date_range(exp.get("years")))}</span>'
                        "</div>"
                        '<div class="row-between-center resume-row resume-item-subtitle">'
                        f'<span>{html.escape(str(exp.get("company") or ""))}</span>'
                        f"{loc_html}"
                        "</div>"
                        f"{_render_description_list(desc, styles)}"
                        "</div>"
                    )
                if condensed_entries:
                    items_parts.append(_render_earlier_experience(condensed_entries, earlier_label))
                if items_parts:
                    sections_html.append(
                        '<div data-resume-section="" class="resume-section">'
                        f'<h3 data-resume-section-title="" class="resume-section-title">{html.escape(display_name)}</h3>'
                        f'<div class="resume-items">{"".join(items_parts)}</div>'
                        "</div>"
                    )
        elif key == "personalProjects":
            if isinstance(projects, list) and projects:
                proj_parts: list[str] = []
                for proj in projects:
                    if not isinstance(proj, dict):
                        continue
                    desc = proj.get("description") if isinstance(proj.get("description"), list) else []
                    styles = proj.get("descriptionStyles")
                    links: list[str] = []
                    if proj.get("github"):
                        links.append(_render_project_link("github", str(proj["github"])))
                    if proj.get("website"):
                        links.append(_render_project_link("website", str(proj["website"])))
                    links_html = f'<span class="project-links">{"".join(links)}</span>' if links else ""
                    years = format_date_range(proj.get("years"))
                    years_html = (
                        f'<span class="resume-date">{html.escape(years)}</span>' if years else ""
                    )
                    role = str(proj.get("role") or "").strip()
                    role_html = (
                        f'<div class="resume-row resume-item-subtitle"><span>{html.escape(role)}</span></div>'
                        if role
                        else ""
                    )
                    proj_parts.append(
                        f'<div {_resume_item_attr(desc)} class="resume-item">'
                        '<div class="row-between-baseline resume-row-tight">'
                        '<div class="project-title-group">'
                        f'<h4 class="resume-item-title">{html.escape(str(proj.get("name") or ""))}</h4>'
                        f"{links_html}"
                        "</div>"
                        f"{years_html}"
                        "</div>"
                        f"{role_html}"
                        f"{_render_description_list(desc, styles)}"
                        "</div>"
                    )
                if proj_parts:
                    sections_html.append(
                        '<div data-resume-section="" class="resume-section">'
                        f'<h3 data-resume-section-title="" class="resume-section-title">{html.escape(display_name)}</h3>'
                        f'<div class="resume-items">{"".join(proj_parts)}</div>'
                        "</div>"
                    )
        elif key == "education":
            if isinstance(education, list) and education:
                edu_parts: list[str] = []
                for edu in education:
                    if not isinstance(edu, dict):
                        continue
                    desc_text = str(edu.get("description") or "").strip()
                    desc_html = (
                        f'<p class="resume-text-sm">{html.escape(desc_text)}</p>'
                        if desc_text
                        else ""
                    )
                    edu_parts.append(
                        f'<div {_resume_item_attr()} class="resume-item">'
                        '<div class="row-between-baseline resume-row-tight">'
                        f'<h4 class="resume-item-title">{html.escape(str(edu.get("institution") or ""))}</h4>'
                        f'<span class="resume-date">{html.escape(format_date_range(edu.get("years")))}</span>'
                        "</div>"
                        '<div class="row-between-baseline resume-item-subtitle resume-row-tight">'
                        f'<span>{html.escape(str(edu.get("degree") or ""))}</span>'
                        "</div>"
                        f"{desc_html}"
                        "</div>"
                    )
                if edu_parts:
                    sections_html.append(
                        '<div data-resume-section="" class="resume-section">'
                        f'<h3 data-resume-section-title="" class="resume-section-title">{html.escape(display_name)}</h3>'
                        f'<div class="resume-items">{"".join(edu_parts)}</div>'
                        "</div>"
                    )
        elif key == "additional":
            if isinstance(additional, dict) and additional:
                rendered_add = _render_additional_section(additional, display_name, add_labels)
                if rendered_add:
                    sections_html.append(rendered_add)
        else:
            if not sec.get("isDefault", True) and isinstance(custom_sections, dict):
                cs = custom_sections.get(key)
                if isinstance(cs, dict):
                    rendered_cs = _render_custom_section(sec, cs)
                    if rendered_cs:
                        sections_html.append(rendered_cs)

    list_style = cfg["listStyle"]
    data_attrs = " ".join(
        [
            f'data-link-style="{html.escape(cfg["linkStyle"], quote=True)}"',
            f'data-list-skills="{html.escape(list_style["skills"], quote=True)}"',
            f'data-list-languages="{html.escape(list_style["languages"], quote=True)}"',
            f'data-list-certifications="{html.escape(list_style["certifications"], quote=True)}"',
            f'data-list-awards="{html.escape(list_style["awards"], quote=True)}"',
            f'data-photo-side="{html.escape(cfg["photoSide"], quote=True)}"',
        ]
    )
    running_header = build_running_header_css(personal.get("name"))
    page_title = html.escape(str(personal.get("name") or "Resume"))

    return (
        f'<!DOCTYPE html><html lang="{html_lang}"><head><meta charset="utf-8" />'
        f"<title>{page_title}</title>"
        f"<style>{_SWISS_SINGLE_CSS}\n{running_header}</style>"
        "</head><body>"
        f'<div class="resume-print" lang="{html_lang}">'
        f'<div class="resume-body" {data_attrs} style="{html.escape(inline_vars, quote=True)}">'
        f'<div class="swiss-container">{header_html}{"".join(sections_html)}</div>'
        "</div></div></body></html>"
    )


def render_cover_letter_html(
    cover_letter: str,
    *,
    personal_info: dict[str, Any] | None = None,
    job_title: str | None = None,
    company: str | None = None,
    template_settings: dict[str, Any] | None = None,
    lang: str = "pt",
) -> str:
    """Renderiza uma Cover Letter em HTML editorial compatível com o estilo ``swiss-single``."""
    cfg = normalize_template_settings(template_settings)
    accent_primary, _ = ACCENT_COLOR_MAP[cfg["accentColor"]]
    header_font = FONT_FAMILY_MAP[cfg["fontSize"]["headerFont"]]
    body_font = FONT_FAMILY_MAP[cfg["fontSize"]["bodyFont"]]
    html_lang = "en" if str(lang or "").lower().startswith("en") else "pt-BR"

    pi = personal_info if isinstance(personal_info, dict) else {}
    name = str(pi.get("name") or "").strip()
    title = str(pi.get("title") or "").strip()
    contact_parts: list[str] = []
    for key in ("email", "phone", "location", "linkedin", "github", "website"):
        val = str(pi.get(key) or "").strip()
        if val:
            contact_parts.append(html.escape(val))

    paragraphs = [
        p.strip()
        for p in re.split(r"\n\s*\n", (cover_letter or "").strip())
        if p.strip()
    ]
    body_html = "".join(
        f"<p>{html.escape(p).replace(chr(10), '<br />')}</p>" for p in paragraphs
    )
    subtitle_parts = [s.strip() for s in (job_title or "", company or "") if s and s.strip()]
    ref_line = (
        f'<div class="cl-ref">{html.escape(" · ".join(subtitle_parts))}</div>'
        if subtitle_parts
        else ""
    )
    header_html = ""
    if name or contact_parts:
        header_html = (
            '<header class="cl-header">'
            + (f'<h1 class="cl-name">{html.escape(name)}</h1>' if name else "")
            + (f'<div class="cl-title">{html.escape(title)}</div>' if title else "")
            + (
                f'<div class="cl-contacts">{" &bull; ".join(contact_parts)}</div>'
                if contact_parts
                else ""
            )
            + "</header>"
        )

    doc_title = html.escape(
        f"{name} - Cover Letter" if name else "Cover Letter"
    )
    css = f"""
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      background: #ffffff;
      color: #111827;
      font-family: {body_font};
      font-size: 10.5pt;
      line-height: 1.55;
      -webkit-print-color-adjust: exact;
      print-color-adjust: exact;
    }}
    .cl-shell {{ width: 100%; }}
    .cl-header {{
      border-bottom: 1.5pt solid {accent_primary};
      padding-bottom: 10pt;
      margin-bottom: 16pt;
    }}
    .cl-name {{
      margin: 0;
      font-family: {header_font};
      font-size: 20pt;
      font-weight: 700;
      color: #0f172a;
      line-height: 1.15;
    }}
    .cl-title {{
      margin-top: 2pt;
      font-size: 10.5pt;
      color: {accent_primary};
      font-weight: 600;
    }}
    .cl-contacts {{
      margin-top: 6pt;
      font-size: 8.5pt;
      color: #475569;
    }}
    .cl-ref {{
      margin-bottom: 14pt;
      font-size: 9pt;
      font-weight: 600;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      color: #64748b;
    }}
    .cl-body p {{
      margin: 0 0 11pt 0;
      text-align: left;
    }}
    """
    return (
        f'<!DOCTYPE html><html lang="{html_lang}"><head><meta charset="utf-8" />'
        f"<title>{doc_title}</title><style>{css}</style></head><body>"
        f'<div class="cl-shell">{header_html}{ref_line}<main class="cl-body">{body_html}</main></div>'
        "</body></html>"
    )


def resolve_pdf_options(template_settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Calcula argumentos ``page.pdf(...)`` do Playwright a partir de ``template_settings``."""
    cfg = normalize_template_settings(template_settings)
    margins = cfg["margins"]
    return {
        "format": "Letter" if cfg["pageSize"] == "LETTER" else "A4",
        "print_background": True,
        "margin": {
            "top": f"{margins['top']}mm",
            "bottom": f"{margins['bottom']}mm",
            "left": f"{margins['left']}mm",
            "right": f"{margins['right']}mm",
        },
    }


def resolve_typst_pdf_bin(configured: Path | None = None) -> Path | None:
    """Localiza o binário Rust ``job-agent-typst-pdf`` compilado pelo workspace Tauri."""
    exe_name = "job-agent-typst-pdf.exe" if os.name == "nt" else "job-agent-typst-pdf"
    candidates: list[Path] = []
    if configured is not None:
        candidates.append(Path(configured))
    env_bin = os.environ.get("TYPST_PDF_BIN", "").strip()
    if env_bin:
        candidates.append(Path(env_bin))

    project_root = Path(__file__).resolve().parents[3]
    tauri_target = project_root / "desktop" / "src-tauri" / "target"
    candidates.extend(
        [
            tauri_target / "release" / exe_name,
            tauri_target / "debug" / exe_name,
        ]
    )

    for candidate in candidates:
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
        except OSError:
            continue

    which_hit = shutil.which(exe_name) or shutil.which("job-agent-typst-pdf")
    if which_hit:
        return Path(which_hit)
    return None


class _TypstPdfWorker:
    """Mantém um processo ``job-agent-typst-pdf --serve`` aquecido (FontStore em memória)."""

    def __init__(self, binary_path: Path) -> None:
        self._binary_path = binary_path
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()

    async def _ensure_started(self) -> asyncio.subprocess.Process:
        if self._proc is not None and self._proc.returncode is None:
            return self._proc
        self._proc = await asyncio.create_subprocess_exec(
            str(self._binary_path),
            "--serve",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        return self._proc

    async def render(self, payload: dict[str, Any], *, timeout: float = 30.0) -> bytes:
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._lock:
            proc = await self._ensure_started()
            assert proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(line)
                await asyncio.wait_for(proc.stdin.drain(), timeout=timeout)
                header = await asyncio.wait_for(proc.stdout.readexactly(5), timeout=timeout)
                status = header[0]
                length = struct.unpack(">I", header[1:5])[0]
                body = await asyncio.wait_for(proc.stdout.readexactly(length), timeout=timeout)
            except Exception as exc:
                await self._kill_locked()
                raise RuntimeError(f"Falha na comunicação com job-agent-typst-pdf: {exc}") from exc

            if status != 0:
                err_msg = body.decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"Erro no motor Typst Rust: {err_msg or 'desconhecido'}")
            if not body.startswith(b"%PDF-"):
                raise RuntimeError("Motor Typst Rust retornou bytes inválidos (sem cabeçalho %PDF-).")
            return body

    async def _kill_locked(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin and not self._proc.stdin.is_closing():
                    self._proc.stdin.close()
            except Exception:
                pass
            if self._proc.returncode is None:
                try:
                    await asyncio.wait_for(self._proc.wait(), timeout=1.5)
                except Exception:
                    try:
                        self._proc.terminate()
                        await asyncio.wait_for(self._proc.wait(), timeout=1.5)
                    except Exception:
                        try:
                            self._proc.kill()
                            await self._proc.wait()
                        except Exception:
                            pass
            transport = getattr(self._proc, "_transport", None)
            if transport is not None:
                try:
                    transport.close()
                except Exception:
                    pass
            self._proc = None

    async def aclose(self) -> None:
        async with self._lock:
            await self._kill_locked()


class NativePdfRenderer:
    """Gerencia renderização de PDF ``swiss-single`` (Typst Rust ou Playwright Chromium)."""

    def __init__(
        self,
        *,
        chromium_executable_path: Path | None = None,
        pdf_engine: str = "auto",
        typst_pdf_bin: Path | None = None,
    ) -> None:
        self._executable_path = chromium_executable_path
        normalized_engine = (pdf_engine or "auto").strip().lower()
        self._pdf_engine = (
            normalized_engine if normalized_engine in ("auto", "typst", "playwright") else "auto"
        )
        self._typst_pdf_bin = typst_pdf_bin
        self._typst_worker: _TypstPdfWorker | None = None
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self.last_engine_used: str | None = None
        self.last_render_ms: float | None = None

    def _should_try_typst(self) -> bool:
        if self._pdf_engine == "playwright":
            return False
        if self._pdf_engine == "typst":
            return True
        return (
            type(self).render_html_to_pdf_bytes
            is NativePdfRenderer.render_html_to_pdf_bytes
        )

    def _get_typst_worker(self) -> _TypstPdfWorker | None:
        if not self._should_try_typst():
            return None
        if self._typst_worker is not None:
            return self._typst_worker
        resolved = resolve_typst_pdf_bin(self._typst_pdf_bin)
        if resolved is None:
            return None
        self._typst_worker = _TypstPdfWorker(resolved)
        return self._typst_worker

    async def _try_render_typst(self, payload: dict[str, Any]) -> bytes | None:
        worker = self._get_typst_worker()
        if worker is None:
            if self._pdf_engine == "typst":
                raise RuntimeError(
                    "PDF_ENGINE='typst' configurado, mas o binário 'job-agent-typst-pdf' não foi "
                    "encontrado. Compile com 'cargo build --manifest-path desktop/src-tauri/Cargo.toml --bin job-agent-typst-pdf' "
                    "ou use PDF_ENGINE=auto."
                )
            return None

        started = time.perf_counter()
        try:
            pdf_bytes = await worker.render(payload)
            self.last_engine_used = "typst"
            self.last_render_ms = round((time.perf_counter() - started) * 1000.0, 1)
            return pdf_bytes
        except Exception as exc:
            if self._pdf_engine == "typst":
                raise
            logger.warning(
                "Falha no renderizador Typst Rust; usando fallback Playwright: %s",
                exc,
            )
            return None

    async def _get_browser(self) -> Browser:
        if self._browser is not None and self._browser.is_connected():
            return self._browser
        if self._playwright is None:
            self._playwright = await async_playwright().start()
        executable = (
            str(self._executable_path)
            if self._executable_path and self._executable_path.exists()
            else None
        )
        self._browser = await self._playwright.chromium.launch(
            executable_path=executable,
            headless=True,
        )
        return self._browser

    async def render_html_to_pdf_bytes(
        self,
        html_doc: str,
        *,
        template_settings: dict[str, Any] | None = None,
    ) -> bytes:
        started = time.perf_counter()
        pdf_opts = resolve_pdf_options(template_settings)
        browser = await self._get_browser()
        page = await browser.new_page()
        try:
            await page.set_content(html_doc, wait_until="load", timeout=30_000)
            pdf_bytes = await page.pdf(**pdf_opts)
            self.last_engine_used = "playwright"
            self.last_render_ms = round((time.perf_counter() - started) * 1000.0, 1)
            return pdf_bytes
        finally:
            await page.close()

    async def render_resume_pdf_bytes(
        self,
        resume_data: dict[str, Any],
        *,
        template_settings: dict[str, Any] | None = None,
        lang: str = "pt",
        photo: str | None = None,
    ) -> bytes:
        # Foto inline (se presente) usa caminho HTML/Playwright; currículos padrão vão direto para Typst
        if not photo:
            typst_bytes = await self._try_render_typst(
                {
                    "kind": "resume",
                    "resume_data": resume_data,
                    "template_settings": normalize_template_settings(template_settings),
                    "lang": "en" if str(lang or "").lower().startswith("en") else "pt",
                }
            )
            if typst_bytes is not None:
                return typst_bytes

        html_doc = render_swiss_single_html(
            resume_data,
            template_settings=template_settings,
            lang=lang,
            photo=photo,
            print_mode=True,
        )
        return await self.render_html_to_pdf_bytes(
            html_doc, template_settings=template_settings
        )

    async def render_cover_letter_pdf_bytes(
        self,
        cover_letter: str,
        *,
        personal_info: dict[str, Any] | None = None,
        job_title: str | None = None,
        company: str | None = None,
        template_settings: dict[str, Any] | None = None,
        lang: str = "pt",
    ) -> bytes:
        typst_bytes = await self._try_render_typst(
            {
                "kind": "cover_letter",
                "cover_letter": cover_letter,
                "personal_info": personal_info or {},
                "job_title": job_title,
                "company": company,
                "template_settings": normalize_template_settings(template_settings),
                "lang": "en" if str(lang or "").lower().startswith("en") else "pt",
            }
        )
        if typst_bytes is not None:
            return typst_bytes

        html_doc = render_cover_letter_html(
            cover_letter,
            personal_info=personal_info,
            job_title=job_title,
            company=company,
            template_settings=template_settings,
            lang=lang,
        )
        cl_settings = normalize_template_settings(template_settings)
        cl_settings["margins"] = {"top": 18, "bottom": 18, "left": 18, "right": 18}
        return await self.render_html_to_pdf_bytes(
            html_doc, template_settings=cl_settings
        )

    async def aclose(self) -> None:
        if self._typst_worker is not None:
            await self._typst_worker.aclose()
            self._typst_worker = None
        if self._browser is not None:
            try:
                await self._browser.close()
            except PlaywrightError:
                pass
            self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except PlaywrightError:
                pass
            self._playwright = None
