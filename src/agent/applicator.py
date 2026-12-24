"""Executor de candidaturas autônomas via ``browser-use`` 1.x com controle HITL."""

from __future__ import annotations

import ast
import asyncio
import base64
import concurrent.futures
import contextlib
import inspect
import json
import logging
import math
import os
import re
import sys
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit

os.environ.setdefault("BROWSER_USE_SETUP_LOGGING", "false")

from src.config import CandidateProfile, JobPosting, JobStatus, Settings, load_candidate_profile
from src.db import JobRepository
from src.logging_utils import (
    attach_session_file_handler,
    get_active_session,
    save_session_artifact,
)

if TYPE_CHECKING:
    from browser_use import Browser, ChatOpenAI

logger = logging.getLogger(__name__)

_DEFAULT_MAX_STEPS = 35
_DEFAULT_GUARD_MIN_CONFIDENCE = 0.70
_BROWSER_GUARD_OPTIONS: dict[str, str] = {
    "job_open": (
        "Active job listing page with an available Apply / Candidatar-se / "
        "Candidatura rápida button, or company career page ready to start applying."
    ),
    "already_applied": (
        "Page explicitly shows the candidate already applied to this job "
        "('Você se candidatou', 'Você já se candidatou', 'Candidatou-se', "
        "'Já se candidatou', 'Already applied', 'Application submitted')."
    ),
    "expired": (
        "Job posting is explicitly closed, expired, removed, or no longer accepting "
        "applications ('Vaga encerrada', 'Esta vaga expirou', 'No longer accepting "
        "applications', 'Job not found'), and is NOT a CAPTCHA, login wall, or "
        "already-applied notice."
    ),
    "captcha_cloudflare": (
        "Page is blocked by an anti-bot challenge, CAPTCHA, Cloudflare Turnstile, "
        "reCAPTCHA, hCaptcha, or 'Verify you are human' / 'Um momento...' verification."
    ),
    "login_required": (
        "Page requires signing in / authentication / creating an account before "
        "viewing or applying ('Sign in', 'Entrar', 'Fazer login', 'Log in', "
        "expired session)."
    ),
    "form_in_progress": (
        "An active job application form with input fields, file upload, or "
        "multi-step questions is currently visible and ready to fill."
    ),
    "final_review": (
        "Application form is already filled and on the final review or submit "
        "confirmation step."
    ),
}
_BROWSER_GUARD_QUERY = (
    "Classify the current browser page state for this job application URL before "
    "the browser automation agent acts."
)
_GUARD_PROBE_JS = r"""(() => {
  const bodyText = (document.body && document.body.innerText) ? document.body.innerText : '';
  return JSON.stringify({
    url: location.href || '',
    title: document.title || '',
    ready: document.readyState || '',
    text: bodyText.replace(/\s+/g, ' ').trim().slice(0, 3500)
  });
})()"""
_PAGE_CATALOG_JS = r"""(() => {
  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  const findLabel = (el) => {
    try {
      if (el.labels && el.labels.length > 0) {
        return clean(Array.from(el.labels).map((l) => l.innerText || l.textContent).join(' ')).slice(0, 140);
      }
    } catch (_) {}
    const fs = el.closest && el.closest('fieldset');
    if (fs) {
      const lg = fs.querySelector('legend');
      if (lg) return clean(lg.innerText || lg.textContent).slice(0, 140);
    }
    return '';
  };
  const sel = 'input, textarea, select, button, a[href], [role="button"], [role="radio"], [role="checkbox"], fieldset';
  const controls = Array.from(document.querySelectorAll(sel)).slice(0, 120).map((el) => {
    const tag = (el.tagName || '').toLowerCase();
    const item = { tag };
    const type = el.getAttribute && el.getAttribute('type');
    if (type) item.type = type;
    if (el.id) item.id = el.id;
    const name = el.getAttribute && el.getAttribute('name');
    if (name) item.name = name;
    const role = el.getAttribute && el.getAttribute('role');
    if (role) item.role = role;
    const aria = el.getAttribute && el.getAttribute('aria-label');
    if (aria) item.aria_label = clean(aria).slice(0, 140);
    const ph = el.getAttribute && el.getAttribute('placeholder');
    if (ph) item.placeholder = clean(ph).slice(0, 120);
    const lbl = findLabel(el);
    if (lbl) item.label = lbl;
    if (tag === 'select') {
      const opts = Array.from(el.options || []).slice(0, 8).map((o) => clean(o.text || o.label)).filter(Boolean);
      item.options_count = (el.options || []).length;
      if (opts.length) item.sample_options = opts;
    } else if (tag === 'button' || tag === 'a' || role === 'button') {
      const txt = clean(el.innerText || el.textContent).slice(0, 120);
      if (txt) item.text = txt;
    } else if (tag === 'fieldset') {
      const lg = el.querySelector('legend');
      if (lg) item.legend = clean(lg.innerText || lg.textContent).slice(0, 140);
    }
    if (el.disabled) item.disabled = true;
    if (el.required) item.required = true;
    return item;
  });
  const bodyText = (document.body && document.body.innerText) ? document.body.innerText : '';
  return JSON.stringify({
    url: location.href || '',
    title: document.title || '',
    ready: document.readyState || '',
    visible_text: bodyText.replace(/\s+/g, ' ').trim().slice(0, 4000),
    controls
  });
})()"""


_SUBMISSION_CONFIRMATION_MARKERS: tuple[str, ...] = (
    "sua candidatura foi enviada",
    "candidatura enviada agora",
    "candidatura enviada com sucesso",
    "sua inscrição foi enviada",
    "inscrição enviada com sucesso",
    "inscrição feita com sucesso",
    "inscricao feita com sucesso",
    "você se inscreveu na vaga",
    "voce se inscreveu na vaga",
    "você se candidatou a esta vaga",
    "você se candidatou em",
    "sua candidatura foi registrada",
    "candidatura recebida",
    "your application was sent",
    "your application has been submitted",
    "application submitted",
    "application received",
    "you've applied",
    "you applied on",
    "applied to this job",
)

_FRESH_SUBMISSION_MARKERS: tuple[str, ...] = (
    "candidatura finalizada",
    "candidatura enviada",
    "enviada com sucesso",
    "enviado com sucesso",
    "sua candidatura foi enviada",
    "sua candidatura foi registrada",
    "candidatura recebida",
    "candidatura concluída",
    "candidatura concluida",
    "candidatura realizada com sucesso",
    "inscrição enviada",
    "inscricao enviada",
    "inscrição feita com sucesso",
    "inscricao feita com sucesso",
    "você se inscreveu na vaga",
    "voce se inscreveu na vaga",
    "inscrição concluída",
    "inscricao concluida",
    "inscrição finalizada",
    "inscricao finalizada",
    "sua inscrição foi enviada",
    "application submitted",
    "application has been submitted",
    "application was sent",
    "application sent",
    "application received",
    "application complete",
    "application completed",
    "submitted successfully",
    "successfully submitted",
    "thank you for applying",
    "obrigado por se candidatar",
    "obrigada por se candidatar",
)

_FINAL_SUBMIT_BUTTON_RE = re.compile(
    r"\b(?:"
    r"(?:finalizar|enviar|concluir|confirmar|submeter)"
    r"(?:\s+(?:e\s+enviar|(?:o\s+)?envio\s+d[ae]|a|o|minha|sua))?"
    r"\s+(?:a\s+)?(?:minha\s+|sua\s+)?"
    r"(?:candidatura|inscri[çc][aã]o)"
    r"|(?:finalizar|confirmar)\s+e\s+enviar"
    r"|(?:submit|send|complete|finish|confirm)\s+(?:my\s+|your\s+|this\s+)?application"
    r")\b",
    re.IGNORECASE,
)

_GUPY_PERSONALIZE_BTN_RE = re.compile(
    r"\bpersonalizar\s+(?:a\s+minha\s+)?candidatura\b",
    re.IGNORECASE,
)
_GUPY_PERSONALIZE_HINT_RE = re.compile(
    r"(?:personalizar\s+(?:a\s+minha\s+)?candidatura|apresente-se!?)",
    re.IGNORECASE,
)
_FORM_PROGRESSION_BTN_RE = re.compile(
    r"\b(?:"
    r"continuar|salvar\s+e\s+continuar|pr[óo]ximo|avan[çc]ar|revisar|personalizar|"
    r"finalizar|enviar|concluir|confirmar|submeter|"
    r"next|continue|save\s+and\s+continue|review|submit|send|complete|finish"
    r")\b",
    re.IGNORECASE,
)
_INITIAL_ENTRY_BTN_RE = re.compile(
    r"^\s*(?:candidatar-se(?:\s+agora)?|candidatura\s+(?:r[áa]pida|simplificada)|"
    r"apply(?:\s+now)?|easy\s+apply|entrar|sign\s+in|log\s+in|"
    r"aceitar(?:\s+cookies)?|fechar|close)\s*$",
    re.IGNORECASE,
)
_FORM_INPUT_ROLES = frozenset(
    {
        "textbox",
        "searchbox",
        "combobox",
        "select",
        "listbox",
        "option",
        "checkbox",
        "radio",
        "switch",
        "slider",
        "spinbutton",
        "file",
    }
)
_NON_CLICKABLE_SUBMIT_ROLES = frozenset({"textbox", "searchbox", "textarea"})

_AX_STATE_HEADER_RE = re.compile(r"\[state\]\s+.*?\|\s+(https?://\S+)", re.IGNORECASE)
_AX_ELEMENT_LINE_RE = re.compile(
    r"^\s*\*?\[(\d+)\]\s+([A-Za-z0-9_-]+)(?:\s+(?:\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|\\.)*)'))?(.*)$",
    re.MULTILINE,
)
_CLICK_CALL_FALLBACK_RE = re.compile(
    r"(?:\bbu\.)?\bclick\s*\(\s*(?:(?:id|node_id|backend_node_id)\s*=\s*)?(\d+)\b"
)
_JS_DIRECT_SUBMIT_RE = re.compile(r"\.\s*(?:requestSubmit|submit)\s*\(", re.IGNORECASE)
_JS_CLICK_RE = re.compile(r"\.\s*click\s*\(", re.IGNORECASE)
_JS_SUBMIT_SELECTOR_RE = re.compile(
    r"""type\s*=\s*['"]?submit['"]?|input\[type\s*=\s*['"]?submit|button\[type\s*=\s*['"]?submit""",
    re.IGNORECASE,
)
_JS_FORM_MUTATION_RE = re.compile(
    r"(?:\.value\s*=|\.checked\s*=|dispatchEvent\s*\(\s*new\s+(?:Event|InputEvent)\s*\(\s*['\"](?:input|change)['\"]|setFileInputFiles)",
    re.IGNORECASE,
)


def is_gupy_url(url: str | None) -> bool:
    """Retorna True se ``url`` pertence a ``*.gupy.io``."""
    host = (urlsplit(str(url or "")).hostname or "").strip().lower()
    return host == "gupy.io" or host.endswith(".gupy.io")


def is_fresh_submission_signal(reason: str, page_state_text: str = "") -> bool:
    """Detecta se ``reason`` ou o estado recente da página indicam envio recém-realizado."""
    combined = " ".join(f"{reason or ''} {(page_state_text or '')[:3000]}".split()).casefold()
    if not combined:
        return False
    return any(marker in combined for marker in _FRESH_SUBMISSION_MARKERS)


def _extract_text_from_tool_result(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, (list, tuple)):
        parts: list[str] = []
        for item in result:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts)
    if isinstance(result, dict):
        for key in ("output", "text", "content", "extracted_content"):
            val = result.get(key)
            if isinstance(val, str):
                return val
    return ""


def _parse_ax_state_snapshot(
    state_text: str,
) -> tuple[str | None, dict[int, tuple[str, str]]]:
    """Extrai a URL mais recente e mapa ``{id: (role, label)}`` do output de ``bu.state``."""
    if not state_text:
        return None, {}

    header_matches = list(_AX_STATE_HEADER_RE.finditer(state_text))
    latest_url: str | None = None
    parse_slice = state_text
    if header_matches:
        last_header = header_matches[-1]
        latest_url = last_header.group(1).strip().rstrip(".,;)")
        parse_slice = state_text[last_header.start() :]

    elements: dict[int, tuple[str, str]] = {}
    for match in _AX_ELEMENT_LINE_RE.finditer(parse_slice):
        elem_id = int(match.group(1))
        role = (match.group(2) or "").strip().lower()
        label = match.group(3) if match.group(3) is not None else (match.group(4) or "")
        label = label.strip()
        if not label:
            tail = (match.group(5) or "").strip()
            if tail and not tail.startswith("="):
                label = tail
        elements[elem_id] = (role, label)
    return latest_url, elements


def _extract_python_code_actions(
    code: str,
) -> tuple[list[int], list[str], bool, bool]:
    """Analisa ``code`` Python e retorna ``(clicked_ids, js_snippets, has_type_or_upload, has_click_at_xy)``."""
    if not code or not isinstance(code, str):
        return [], [], False, False

    clicked_ids: list[int] = []
    js_snippets: list[str] = []
    has_type_or_upload = False
    has_click_at_xy = False

    try:
        tree = ast.parse(code)
    except SyntaxError:
        clicked_ids = [int(m) for m in _CLICK_CALL_FALLBACK_RE.findall(code)]
        has_type_or_upload = bool(
            re.search(
                r"(?:\bbu\.)?\btype\s*\(|\bupload_file\s*\(|DOM\.setFileInputFiles",
                code,
            )
        )
        has_click_at_xy = bool(re.search(r"\bclick_at_xy\s*\(", code))
        if re.search(r"\bjs\s*\(|Runtime\.evaluate", code):
            js_snippets.append(code)
        return clicked_ids, js_snippets, has_type_or_upload, has_click_at_xy

    int_vars: dict[str, int] = {}
    str_vars: dict[str, str] = {}

    def _resolve_int(node: ast.AST | None) -> int | None:
        if node is None:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
            return int(node.value)
        if isinstance(node, ast.Name) and node.id in int_vars:
            return int_vars[node.id]
        return None

    def _resolve_str(node: ast.AST | None) -> str | None:
        if node is None:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name) and node.id in str_vars:
            return str_vars[node.id]
        if isinstance(node, ast.JoinedStr):
            parts: list[str] = []
            for v in node.values:
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    parts.append(v.value)
                elif isinstance(v, ast.FormattedValue):
                    resolved = _resolve_str(v.value)
                    if resolved is not None:
                        parts.append(resolved)
            return "".join(parts)
        return None

    def _call_name(node: ast.Call) -> tuple[str | None, str | None]:
        func = node.func
        if isinstance(func, ast.Name):
            return None, func.id
        if isinstance(func, ast.Attribute):
            owner = func.value.id if isinstance(func.value, ast.Name) else None
            return owner, func.attr
        return None, None

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            var_name = node.targets[0].id
            ival = _resolve_int(node.value)
            if ival is not None:
                int_vars[var_name] = ival
            else:
                sval = _resolve_str(node.value)
                if sval is not None:
                    str_vars[var_name] = sval

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        owner, name = _call_name(node)
        if name == "click" and owner in (None, "bu"):
            target_node: ast.AST | None = node.args[0] if node.args else None
            if target_node is None:
                for kw in node.keywords:
                    if kw.arg in {"id", "node_id", "backend_node_id"}:
                        target_node = kw.value
                        break
            resolved = _resolve_int(target_node)
            if resolved is not None:
                clicked_ids.append(resolved)
        elif name == "type" and owner in (None, "bu"):
            has_type_or_upload = True
        elif name == "upload_file" and owner in (None, "bu"):
            has_type_or_upload = True
        elif name == "click_at_xy" and owner in (None, "bu"):
            has_click_at_xy = True
        elif name == "js" and owner in (None, "bu"):
            expr_node = node.args[0] if node.args else None
            if expr_node is None:
                for kw in node.keywords:
                    if kw.arg in {"expression", "code", "script"}:
                        expr_node = kw.value
                        break
            js_str = _resolve_str(expr_node)
            if js_str:
                js_snippets.append(js_str)
            else:
                js_snippets.append(ast.unparse(node))
        elif name == "cdp" and owner in (None, "bu"):
            method_name = _resolve_str(node.args[0]) if node.args else None
            if method_name == "DOM.setFileInputFiles":
                has_type_or_upload = True
            elif method_name == "Runtime.evaluate":
                for kw in node.keywords:
                    if kw.arg == "expression":
                        expr_str = _resolve_str(kw.value)
                        if expr_str:
                            js_snippets.append(expr_str)
                        else:
                            js_snippets.append(ast.unparse(node))

    return clicked_ids, js_snippets, has_type_or_upload, has_click_at_xy


def _detect_js_final_submit(js_snippets: list[str], *, has_click_at_xy: bool = False) -> str | None:
    """Retorna rótulo descritivo se algum trecho JS invoca envio final do formulário."""
    for snippet in js_snippets:
        if not snippet:
            continue
        if _JS_DIRECT_SUBMIT_RE.search(snippet):
            return "form.submit() via JS"
        if _JS_CLICK_RE.search(snippet):
            final_match = _FINAL_SUBMIT_BUTTON_RE.search(snippet)
            if final_match:
                return final_match.group(0).strip()
            if _JS_SUBMIT_SELECTOR_RE.search(snippet):
                return "button[type=submit] via JS"
        if has_click_at_xy:
            final_match = _FINAL_SUBMIT_BUTTON_RE.search(snippet)
            if final_match:
                return final_match.group(0).strip()
    return None


def _code_interacts_with_form(
    code: str,
    elements_by_id: dict[int, tuple[str, str]],
) -> bool:
    """Indica se o trecho Python interage/preenche ou avança o formulário da candidatura."""
    clicked_ids, js_snippets, has_type_or_upload, _ = _extract_python_code_actions(code)
    if has_type_or_upload:
        return True
    for snippet in js_snippets:
        if _JS_FORM_MUTATION_RE.search(snippet) or _JS_DIRECT_SUBMIT_RE.search(snippet):
            return True
        if _JS_CLICK_RE.search(snippet) and (
            _JS_SUBMIT_SELECTOR_RE.search(snippet) or _FORM_PROGRESSION_BTN_RE.search(snippet)
        ):
            return True
    for cid in clicked_ids:
        role, label = elements_by_id.get(cid, ("", ""))
        if role in _FORM_INPUT_ROLES:
            return True
        if label:
            if _INITIAL_ENTRY_BTN_RE.match(label):
                continue
            if _FORM_PROGRESSION_BTN_RE.search(label):
                return True
    return False


def _parse_float_cost(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        val = float(value)
        return val if math.isfinite(val) and val >= 0.0 else None
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        try:
            val = float(cleaned)
            return val if math.isfinite(val) and val >= 0.0 else None
        except ValueError:
            return None
    return None


def _extract_response_cost_and_usage(
    response: Any,
    *,
    default_model: str | None = None,
) -> dict[str, Any]:
    """Extrai custo em USD, provider downstream e tokens de um ``ModelResponse``."""
    is_dict = isinstance(response, dict)
    provider_details = (
        response.get("provider_details") if is_dict else getattr(response, "provider_details", None)
    )
    usage = response.get("usage") if is_dict else getattr(response, "usage", None)
    model_name = (
        (response.get("model_name") if is_dict else getattr(response, "model_name", None))
        or default_model
    )
    provider_name = (
        response.get("provider_name") if is_dict else getattr(response, "provider_name", None)
    )

    downstream_provider: str | None = None
    openrouter_cost_usd: float | None = None
    cost_usd: float | None = None
    if isinstance(provider_details, dict):
        raw_dp = provider_details.get("downstream_provider")
        if isinstance(raw_dp, str) and raw_dp.strip():
            downstream_provider = raw_dp.strip()
        openrouter_cost_usd = _parse_float_cost(provider_details.get("cost"))
        if openrouter_cost_usd is None and isinstance(provider_details.get("usage"), dict):
            openrouter_cost_usd = _parse_float_cost(provider_details["usage"].get("cost"))
        cost_usd = openrouter_cost_usd
        if cost_usd is None and isinstance(provider_details.get("browser_use"), dict):
            cost_usd = _parse_float_cost(provider_details["browser_use"].get("charge_usd"))

    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    if usage is not None:
        if isinstance(usage, dict):
            if cost_usd is None:
                cost_usd = _parse_float_cost(usage.get("cost"))
            if cost_usd is None and isinstance(usage.get("details"), dict):
                cost_usd = _parse_float_cost(usage["details"].get("cost"))
            raw_in = usage.get("input_tokens")
            if raw_in is None:
                raw_in = usage.get("prompt_tokens")
            if raw_in is None:
                raw_in = usage.get("input")
            raw_out = usage.get("output_tokens")
            if raw_out is None:
                raw_out = usage.get("completion_tokens")
            if raw_out is None:
                raw_out = usage.get("output")
            raw_cached = usage.get("cache_read_tokens")
            if raw_cached is None:
                raw_cached = usage.get("cached_tokens")
            if raw_cached is None:
                raw_cached = usage.get("cache_read")
            raw_cache_write = usage.get("cache_write_tokens")
            if raw_cache_write is None:
                raw_cache_write = usage.get("cache_write")
            details_dict = usage.get("details") if isinstance(usage.get("details"), dict) else {}
            comp_details = (
                usage.get("completion_tokens_details")
                if isinstance(usage.get("completion_tokens_details"), dict)
                else {}
            )
            raw_reasoning = details_dict.get("reasoning_tokens")
            if raw_reasoning is None:
                raw_reasoning = comp_details.get("reasoning_tokens")
            if raw_reasoning is None:
                raw_reasoning = usage.get("reasoning_tokens")
        else:
            if cost_usd is None:
                cost_usd = _parse_float_cost(getattr(usage, "cost", None))
            details = getattr(usage, "details", None)
            if cost_usd is None and isinstance(details, dict):
                cost_usd = _parse_float_cost(details.get("cost"))
            raw_in = getattr(usage, "input_tokens", None)
            raw_out = getattr(usage, "output_tokens", None)
            raw_cached = getattr(usage, "cache_read_tokens", None)
            if raw_cached is None:
                raw_cached = getattr(usage, "cached_tokens", None)
            raw_cache_write = getattr(usage, "cache_write_tokens", None)
            raw_reasoning = (
                details.get("reasoning_tokens") if isinstance(details, dict) else None
            )
            if raw_reasoning is None:
                raw_reasoning = getattr(usage, "reasoning_tokens", None)

        if isinstance(raw_in, (int, float)) and not isinstance(raw_in, bool):
            input_tokens = int(raw_in)
        if isinstance(raw_out, (int, float)) and not isinstance(raw_out, bool):
            output_tokens = int(raw_out)
        if isinstance(raw_cached, (int, float)) and not isinstance(raw_cached, bool):
            cached_tokens = int(raw_cached)
        if isinstance(raw_cache_write, (int, float)) and not isinstance(raw_cache_write, bool):
            cache_write_tokens = int(raw_cache_write)
        if isinstance(raw_reasoning, (int, float)) and not isinstance(raw_reasoning, bool):
            reasoning_tokens = int(raw_reasoning)

    return {
        "model": model_name,
        "provider": provider_name,
        "downstream_provider": downstream_provider,
        "openrouter_cost_usd": openrouter_cost_usd,
        "cost_usd": cost_usd,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_tokens": cached_tokens,
        "cache_write_tokens": cache_write_tokens,
        "reasoning_tokens": reasoning_tokens,
    }


_SCREENSHOT_CALL_RE = re.compile(r"\b(?:bu\.)?screenshot\s*\(")
_REPL_ERROR_MARKER_RE = re.compile(
    r"(?:Traceback \(most recent call last\):|\bCellTimeout\b|\bWorkerExited\b|\bSyntaxError:|\bNameError:|\bTypeError:|\bValueError:|\bRuntimeError:)"
)


def _count_binary_image_parts(value: Any) -> int:
    """Conta blocos binários de imagem em retornos de tool ``python``."""
    if value is None:
        return 0
    if isinstance(value, (list, tuple)):
        return sum(_count_binary_image_parts(item) for item in value)
    if isinstance(value, dict):
        if value.get("kind") == "binary":
            media = str(value.get("media_type") or "")
            return 1 if (not media or media.startswith("image/")) else 0
        return 0
    kind = getattr(value, "kind", None)
    if kind == "binary":
        media = str(getattr(value, "media_type", "") or "")
        return 1 if (not media or media.startswith("image/")) else 0
    if hasattr(value, "data") and hasattr(value, "media_type"):
        media = str(getattr(value, "media_type", "") or "")
        if media.startswith("image/"):
            return 1
    return 0


def _extract_final_ats_host(
    *candidate_urls: str | None,
    recorder: Any = None,
) -> str | None:
    """Resolve o host final (ATS) da página de formulário pós-execução."""
    for raw in candidate_urls:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned or cleaned.startswith(("about:", "chrome:", "data:", "javascript:")):
            continue
        if "://" in cleaned:
            host = (urlsplit(cleaned).hostname or "").strip().lower()
        else:
            host = (urlsplit(f"https://{cleaned}").hostname or "").strip().lower()
        if host:
            return host

    rec_steps = getattr(recorder, "steps", None) if recorder is not None else None
    if isinstance(rec_steps, list):
        for step in reversed(rec_steps):
            host_val = str(getattr(step, "host", "") or "").strip().lower()
            if host_val:
                return host_val
    return None


def _build_openrouter_reasoning_config(
    reasoning: str | None,
    reasoning_mode: str = "effort_none",
) -> tuple[dict[str, Any] | None, str]:
    """Traduz ``BROWSER_AGENT_REASONING`` + ``BROWSER_AGENT_REASONING_MODE`` (Decisão D3).

    Retorna ``(openrouter_reasoning_dict | None, reasoning_mode_effective)``.
    Ordem de fallback ao desligar reasoning (``reasoning == "none"``):
      1. ``effort_none`` -> ``{"effort": "none"}``
      2. ``enabled_false`` -> ``{"enabled": False}``
      3. ``default`` -> ``None`` (executa no reasoning padrão do modelo)
    """
    if reasoning is None:
        return None, "default"
    normalized = str(reasoning).strip().lower()
    if not normalized:
        return None, "default"
    if normalized == "none":
        mode = str(reasoning_mode or "effort_none").strip().lower()
        if mode == "enabled_false":
            return {"enabled": False}, "enabled_false"
        if mode == "default":
            return None, "default"
        if mode == "effort_none":
            return {"effort": "none"}, "effort_none"
        raise ValueError(f"BROWSER_AGENT_REASONING_MODE inválido: {reasoning_mode!r}")
    if normalized in {"low", "medium"}:
        return {"effort": normalized, "enabled": True}, f"effort_{normalized}"
    raise ValueError(f"BROWSER_AGENT_REASONING inválido: {reasoning!r}")


def _extract_run_telemetry(
    result: Any,
    agent: Any,
    *,
    raw_messages: list[Any] | None = None,
    usage_dict: dict[str, Any] | None = None,
    final_ats_host: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Extrai métricas estruturadas da execução (Fase 4 — A.4 / Decisão D4)."""
    rec = getattr(getattr(agent, "_reports", None), "rec", None) if agent is not None else None
    rec_steps = getattr(rec, "steps", None) if rec is not None else None
    rec_steps_list = rec_steps if isinstance(rec_steps, list) else []

    step_telemetry = (
        list(getattr(agent, "_step_telemetry", None) or ()) if agent is not None else []
    )
    live_telemetry = getattr(agent, "_live_telemetry", None) if agent is not None else None

    messages = raw_messages if isinstance(raw_messages, list) else []

    # 1. Coletar info por ModelResponse (provider_details + usage detalhado)
    response_infos: list[dict[str, Any]] = []
    for msg in messages:
        if _is_response_message(msg):
            response_infos.append(_extract_response_cost_and_usage(msg))
    if not response_infos and step_telemetry:
        response_infos = list(step_telemetry)

    # 2. Downstream providers & OpenRouter cost
    provider_counts: Counter[str] = Counter()
    last_provider: str | None = None
    openrouter_costs: list[float] = []
    cache_read_vals: list[int] = []
    cache_write_vals: list[int] = []
    reasoning_vals: list[int] = []

    for info in response_infos:
        dp = info.get("downstream_provider")
        if isinstance(dp, str) and dp.strip():
            cleaned_dp = dp.strip()
            provider_counts[cleaned_dp] += 1
            last_provider = cleaned_dp
        or_cost = info.get("openrouter_cost_usd")
        if isinstance(or_cost, (int, float)) and not isinstance(or_cost, bool):
            openrouter_costs.append(float(or_cost))
        cr = info.get("cached_tokens")
        if isinstance(cr, int):
            cache_read_vals.append(cr)
        cw = info.get("cache_write_tokens")
        if isinstance(cw, int):
            cache_write_vals.append(cw)
        rt = info.get("reasoning_tokens")
        if isinstance(rt, int):
            reasoning_vals.append(rt)

    # Complementar downstream_provider/cost a partir de step_telemetry se raw_messages não tiver
    if not provider_counts and step_telemetry:
        for info in step_telemetry:
            dp = info.get("downstream_provider")
            if isinstance(dp, str) and dp.strip():
                cleaned_dp = dp.strip()
                provider_counts[cleaned_dp] += 1
                last_provider = cleaned_dp
    if not openrouter_costs and step_telemetry:
        for info in step_telemetry:
            or_cost = info.get("openrouter_cost_usd")
            if isinstance(or_cost, (int, float)) and not isinstance(or_cost, bool):
                openrouter_costs.append(float(or_cost))

    downstream_provider: str | None = None
    if provider_counts:
        max_count = max(provider_counts.values())
        top_providers = [p for p, cnt in provider_counts.items() if cnt == max_count]
        downstream_provider = last_provider if last_provider in top_providers else top_providers[0]

    downstream_providers = sorted(provider_counts.keys())
    openrouter_cost_usd = round(sum(openrouter_costs), 8) if openrouter_costs else None

    # 3. cache_read, cache_write, reasoning_tokens
    u_dict = usage_dict if isinstance(usage_dict, dict) else {}
    if cache_read_vals:
        cache_read = sum(cache_read_vals)
    elif isinstance(u_dict.get("cache_read"), int):
        cache_read = int(u_dict["cache_read"])
    elif isinstance(u_dict.get("cache_read_tokens"), int):
        cache_read = int(u_dict["cache_read_tokens"])
    elif rec_steps_list:
        cache_read = sum(int(getattr(s, "cached", 0) or 0) for s in rec_steps_list)
    else:
        cache_read = 0

    if cache_write_vals:
        cache_write = sum(cache_write_vals)
    elif isinstance(u_dict.get("cache_write"), int):
        cache_write = int(u_dict["cache_write"])
    elif isinstance(u_dict.get("cache_write_tokens"), int):
        cache_write = int(u_dict["cache_write_tokens"])
    else:
        cache_write = 0

    if reasoning_vals:
        reasoning_tokens = sum(reasoning_vals)
    elif rec_steps_list:
        reasoning_tokens = sum(
            int(getattr(s, "reason", -1))
            for s in rec_steps_list
            if isinstance(getattr(s, "reason", None), int) and int(getattr(s, "reason", -1)) > 0
        )
    else:
        reasoning_tokens = 0

    # 4. screenshot_calls
    screenshot_calls = 0
    if isinstance(live_telemetry, dict) and live_telemetry.get("python_calls", 0) > 0:
        screenshot_calls = int(live_telemetry.get("screenshot_calls", 0) or 0)
    elif rec_steps_list:
        for s in rec_steps_list:
            imgs = int(getattr(s, "imgs", 0) or 0)
            helpers = getattr(s, "helpers", None) or ()
            has_helper = 1 if "screenshot" in helpers else 0
            screenshot_calls += max(imgs, has_helper)
    elif messages:
        code_calls = 0
        image_returns = 0
        for msg in messages:
            parts = msg.get("parts") if isinstance(msg, dict) else getattr(msg, "parts", None)
            if not isinstance(parts, (list, tuple)):
                continue
            for part in parts:
                is_p_dict = isinstance(part, dict)
                t_name = part.get("tool_name") if is_p_dict else getattr(part, "tool_name", None)
                if t_name != "python":
                    continue
                p_kind = part.get("part_kind") if is_p_dict else getattr(part, "part_kind", None)
                args_val = part.get("args") if is_p_dict else getattr(part, "args", None)
                if args_val is not None and p_kind in (None, "tool-call"):
                    if isinstance(args_val, dict):
                        code_txt = str(args_val.get("code") or "")
                    elif isinstance(args_val, str):
                        code_txt = args_val
                    else:
                        code_txt = ""
                    if code_txt:
                        code_calls += len(_SCREENSHOT_CALL_RE.findall(code_txt))
                content_val = part.get("content") if is_p_dict else getattr(part, "content", None)
                if content_val is not None and p_kind in (None, "tool-return"):
                    image_returns += _count_binary_image_parts(content_val)
        screenshot_calls = max(code_calls, image_returns)

    # 5. repl_errors
    repl_errors = 0
    if rec_steps_list:
        repl_errors = sum(1 for s in rec_steps_list if str(getattr(s, "err", "") or "").strip())
    elif isinstance(live_telemetry, dict) and live_telemetry.get("python_calls", 0) > 0:
        repl_errors = int(live_telemetry.get("repl_errors", 0) or 0)
    elif messages:
        for msg in messages:
            parts = msg.get("parts") if isinstance(msg, dict) else getattr(msg, "parts", None)
            if not isinstance(parts, (list, tuple)):
                continue
            for part in parts:
                is_p_dict = isinstance(part, dict)
                p_kind = part.get("part_kind") if is_p_dict else getattr(part, "part_kind", None)
                t_name = part.get("tool_name") if is_p_dict else getattr(part, "tool_name", None)
                if p_kind == "retry-prompt" and t_name == "python":
                    repl_errors += 1
                elif t_name == "python" and p_kind in (None, "tool-return"):
                    content_val = (
                        part.get("content") if is_p_dict else getattr(part, "content", None)
                    )
                    txt = _extract_text_from_tool_result(content_val)
                    if txt and _REPL_ERROR_MARKER_RE.search(txt):
                        repl_errors += 1

    # 6. final_ats_host
    form_state_url = None
    if agent is not None:
        fs = getattr(agent, "_form_state", None)
        if isinstance(fs, dict):
            form_state_url = fs.get("current_url")
    resolved_final_host = _extract_final_ats_host(
        final_ats_host,
        form_state_url,
        recorder=rec,
    )

    _, reasoning_mode_effective = _build_openrouter_reasoning_config(
        getattr(settings, "BROWSER_AGENT_REASONING", None) if settings is not None else None,
        getattr(settings, "BROWSER_AGENT_REASONING_MODE", "effort_none")
        if settings is not None
        else "effort_none",
    )

    return {
        "screenshot_calls": screenshot_calls,
        "repl_errors": repl_errors,
        "cache_read": cache_read,
        "cache_write": cache_write,
        "reasoning_tokens": reasoning_tokens,
        "downstream_provider": downstream_provider,
        "downstream_providers": downstream_providers,
        "openrouter_cost_usd": openrouter_cost_usd,
        "final_ats_host": resolved_final_host,
        "reasoning_mode_effective": reasoning_mode_effective,
    }


def detect_submission_confirmation(page_catalog: dict[str, Any] | None) -> str | None:
    """Detecta banner/confirmação explícita (EN + PT-BR) de que a candidatura atual foi enviada."""
    if not isinstance(page_catalog, dict):
        return None
    visible_text = str(page_catalog.get("visible_text") or "")
    if not visible_text:
        return None
    head = " ".join(visible_text[:2000].split()).casefold()
    for marker in _SUBMISSION_CONFIRMATION_MARKERS:
        if marker in head:
            return marker
    return None


def _host_slug(url: str) -> str:
    host = (urlsplit(url).hostname or "unknown").strip().lower()
    return host.replace(":", "_") or "unknown"


def _strip_binary_fields(obj: Any) -> Any:
    """Remove blobs binários / base64 em mensagens serializadas mantendo metadados."""
    if isinstance(obj, (bytes, bytearray)):
        return f"[binary omitted ({len(obj)} bytes)]"
    if isinstance(obj, list):
        return [_strip_binary_fields(item) for item in obj]
    if isinstance(obj, dict):
        if obj.get("kind") == "binary" and "data" in obj:
            data = obj.get("data")
            size = len(data) if isinstance(data, (str, bytes, bytearray)) else 0
            return {
                **{k: v for k, v in obj.items() if k != "data"},
                "data": f"[binary omitted ({size} chars)]",
            }
        return {k: _strip_binary_fields(v) for k, v in obj.items()}
    return obj


def _serialize_message(msg: Any) -> Any:
    """Serializa ``ModelRequest``/``ModelResponse``/dicts sem blobs binários."""
    if hasattr(msg, "model_dump"):
        return _strip_binary_fields(msg.model_dump(mode="json"))
    if isinstance(msg, dict):
        return _strip_binary_fields(msg)
    try:
        from pydantic_core import to_jsonable_python

        return _strip_binary_fields(to_jsonable_python(msg, fallback=repr))
    except Exception:
        return repr(msg)


try:
    from pydantic_ai.capabilities import (
        AbstractCapability as _PydanticAbstractCapability,
        CombinedCapability as _PydanticCombinedCapability,
    )

    _CAPABILITY_BASE: type[Any] = _PydanticAbstractCapability[Any]
except Exception:  # pragma: no cover
    _PydanticAbstractCapability = None  # type: ignore[assignment]
    _PydanticCombinedCapability = None  # type: ignore[assignment]
    _CAPABILITY_BASE = object


def _attach_agent_capability(agent: Any, capability: Any) -> bool:
    """Anexa ``capability`` ao ``pydantic_ai.Agent`` interno de ``browser_use.Agent``."""
    if agent is None or capability is None or _PydanticCombinedCapability is None:
        return False
    if not (hasattr(agent, "_agent") and callable(getattr(agent, "_build", None))):
        return False

    pending: list[Any] = getattr(agent, "_pending_capabilities", None)
    if pending is None:
        pending = []
        agent._pending_capabilities = pending
    if not any(existing is capability for existing in pending):
        pending.append(capability)

    def _flush_to_inner_agent() -> None:
        inner = getattr(agent, "_agent", None)
        if inner is None:
            return
        caps_to_attach = list(getattr(agent, "_pending_capabilities", None) or ())
        if not caps_to_attach:
            return
        rc = getattr(inner, "root_capability", None)
        existing_caps: list[Any] = (
            list(rc.capabilities)
            if isinstance(rc, _PydanticCombinedCapability)
            else ([rc] if rc is not None else [])
        )
        new_caps = [
            cap
            for cap in caps_to_attach
            if not any(ex is cap for ex in existing_caps)
        ]
        if not new_caps:
            return
        if rc is None:
            inner._root_capability = _PydanticCombinedCapability(new_caps)
        else:
            inner._root_capability = _PydanticCombinedCapability([rc, *new_caps])

    if getattr(agent, "_agent", None) is not None:
        _flush_to_inner_agent()
        return True

    if not getattr(agent, "_capabilities_build_hooked", False):
        agent._capabilities_build_hooked = True
        orig_build = agent._build

        def _wrapped_build(*args: Any, **kwargs: Any) -> Any:
            res = orig_build(*args, **kwargs)
            _flush_to_inner_agent()
            return res

        agent._build = _wrapped_build
    return True


def _update_form_state_from_output(
    form_state: dict[str, Any],
    output_text: str,
) -> None:
    """Atualiza estado DOM/URL observado a partir do retorno textual do REPL ``python``."""
    if not output_text:
        return
    latest_url, parsed_elements = _parse_ax_state_snapshot(output_text)
    if latest_url:
        prev_url = str(form_state.get("current_url") or "")
        if prev_url and prev_url != latest_url:
            form_state["elements_by_id"] = {}
        form_state["current_url"] = latest_url
    if parsed_elements:
        elements_map = form_state.setdefault("elements_by_id", {})
        if "[state]" in output_text:
            elements_map.update(parsed_elements)
        else:
            elements_map.update(parsed_elements)
    if "[state]" in output_text or parsed_elements or not form_state.get("last_state_text"):
        form_state["last_state_text"] = output_text
    if is_gupy_url(form_state.get("current_url")) and _GUPY_PERSONALIZE_HINT_RE.search(output_text):
        form_state["gupy_personalize_visible"] = True


class SubmitGuardCapability(_CAPABILITY_BASE):
    """Bloqueia cliques/submits finais determinísticos quando ``auto_submit=False``.

    Intercepta chamadas à tool ``python`` ANTES da execução de ``handler(...)``:
    - Extrai IDs clicados (``bu.click(id)``, ``click(id)``) e chamadas JS de submit
      (``.submit()``, ``.requestSubmit()``, ``.click()`` em botões de submit).
    - Resolve o rótulo do elemento no último estado ``bu.state`` observado.
    - Quando ``auto_submit=False`` e o rótulo casa com ``_FINAL_SUBMIT_BUTTON_RE``:
      * Em ``*.gupy.io`` com ``"Personalizar a minha candidatura"`` / ``"Apresente-se!"``
        visível e ainda não personalizado: redireciona o agente para personalizar antes.
      * Caso contrário: aciona ``on_submit_blocked(reason, current_url)`` (HITL_PENDING)
        sem executar o clique.
    """

    def __init__(
        self,
        *,
        auto_submit: bool = False,
        on_submit_blocked: Callable[[str, str], None] | None = None,
        job_url: str = "",
        form_state: dict[str, Any] | None = None,
        initial_state_text: str = "",
    ) -> None:
        self.auto_submit = bool(auto_submit)
        self.on_submit_blocked = on_submit_blocked
        self.job_url = job_url
        self.form_state: dict[str, Any] = (
            form_state
            if form_state is not None
            else {
                "form_interacted": False,
                "current_url": job_url,
                "last_state_text": "",
                "elements_by_id": {},
                "gupy_personalize_visible": False,
                "gupy_personalized": False,
            }
        )
        self.form_state.setdefault("form_interacted", False)
        self.form_state.setdefault("current_url", job_url)
        self.form_state.setdefault("last_state_text", "")
        self.form_state.setdefault("elements_by_id", {})
        self.form_state.setdefault("gupy_personalize_visible", False)
        self.form_state.setdefault("gupy_personalized", False)
        self.gupy_redirect_count: int = 0
        self.blocked_events: list[dict[str, Any]] = []
        self._seen_message_count: int = 0
        self._hitl_triggered: bool = False
        if initial_state_text:
            self.update_observed_state(initial_state_text)

    @property
    def current_url(self) -> str:
        return str(self.form_state.get("current_url") or self.job_url or "")

    @property
    def last_state_text(self) -> str:
        return str(self.form_state.get("last_state_text") or "")

    @property
    def elements_by_id(self) -> dict[int, tuple[str, str]]:
        return self.form_state.setdefault("elements_by_id", {})

    @property
    def gupy_personalized(self) -> bool:
        return bool(self.form_state.get("gupy_personalized", False))

    @gupy_personalized.setter
    def gupy_personalized(self, value: bool) -> None:
        self.form_state["gupy_personalized"] = bool(value)

    def update_observed_state(self, output_text: str) -> None:
        _update_form_state_from_output(self.form_state, output_text)

    def _sync_from_ctx_messages(self, ctx: Any) -> None:
        msgs = getattr(ctx, "messages", None)
        if not isinstance(msgs, (list, tuple)):
            return
        if len(msgs) <= self._seen_message_count:
            return
        for msg in msgs[self._seen_message_count :]:
            parts = getattr(msg, "parts", None)
            if not isinstance(parts, (list, tuple)):
                continue
            for part in parts:
                if getattr(part, "tool_name", None) != "python":
                    continue
                content = getattr(part, "content", None)
                text = _extract_text_from_tool_result(content)
                if text:
                    self.update_observed_state(text)
        self._seen_message_count = len(msgs)

    def _find_gupy_personalize_button(self) -> tuple[int, str] | None:
        for elem_id, (_, label) in self.elements_by_id.items():
            if label and _GUPY_PERSONALIZE_BTN_RE.search(label):
                return elem_id, label
        return None

    def _is_on_gupy(self) -> bool:
        effective_url = self.current_url
        if effective_url:
            return is_gupy_url(effective_url)
        return "gupy.io" in self.last_state_text.casefold()

    def _should_redirect_gupy_personalize(self) -> bool:
        if self.gupy_personalized or self.gupy_redirect_count > 0:
            return False
        if not self._is_on_gupy():
            return False
        if bool(self.form_state.get("gupy_personalize_visible")):
            return True
        if _GUPY_PERSONALIZE_HINT_RE.search(self.last_state_text):
            return True
        return self._find_gupy_personalize_button() is not None

    def _detect_blocked_submit_label(self, code: str) -> str | None:
        clicked_ids, js_snippets, _, has_click_at_xy = _extract_python_code_actions(code)
        for elem_id in clicked_ids:
            role, label = self.elements_by_id.get(elem_id, ("", ""))
            if not label:
                continue
            if role in _NON_CLICKABLE_SUBMIT_ROLES:
                continue
            if _FINAL_SUBMIT_BUTTON_RE.search(label):
                return label
        return _detect_js_final_submit(js_snippets, has_click_at_xy=has_click_at_xy)

    def _record_non_blocked_interaction(self, code: str) -> None:
        clicked_ids, _, has_type_or_upload, _ = _extract_python_code_actions(code)
        if _code_interacts_with_form(code, self.elements_by_id):
            self.form_state["form_interacted"] = True

        if self._is_on_gupy():
            for elem_id in clicked_ids:
                _, label = self.elements_by_id.get(elem_id, ("", ""))
                if label and _GUPY_PERSONALIZE_BTN_RE.search(label):
                    self.gupy_personalized = True
                    self.form_state["form_interacted"] = True
            if has_type_or_upload and (
                self.gupy_redirect_count > 0
                or bool(self.form_state.get("gupy_personalize_visible"))
                or _GUPY_PERSONALIZE_HINT_RE.search(self.last_state_text)
            ):
                self.gupy_personalized = True

    async def wrap_tool_execute(
        self,
        ctx: Any,
        *,
        call: Any,
        tool_def: Any,
        args: Any,
        handler: Callable[[Any], Any],
    ) -> Any:
        tool_name = getattr(call, "tool_name", None) or getattr(tool_def, "name", None)
        if tool_name != "python":
            return await handler(args)

        if not self.auto_submit and self._hitl_triggered:
            return ["[SUBMIT GUARD] HITL já acionado; execução bloqueada aguardando revisão manual."]

        self._sync_from_ctx_messages(ctx)
        code = args.get("code") if isinstance(args, dict) else getattr(args, "code", None)
        code_str = code if isinstance(code, str) else ""

        if not self.auto_submit and code_str:
            blocked_label = self._detect_blocked_submit_label(code_str)
            if blocked_label is not None:
                effective_url = self.current_url or self.job_url
                if self._should_redirect_gupy_personalize():
                    self.gupy_redirect_count += 1
                    pers_btn = self._find_gupy_personalize_button()
                    btn_hint = f" (botão [{pers_btn[0]}])" if pers_btn is not None else ""
                    msg = (
                        f"[SUBMIT GUARD] Envio final bloqueado em '{blocked_label}' (auto_submit=False). "
                        f"Na Gupy, clique primeiro em \"Personalizar a minha candidatura\"{btn_hint} "
                        f"e escreva uma apresentação/carta curta, verídica e alinhada à vaga usando "
                        f"apenas os dados do perfil.json e a descrição da vaga. "
                        f"Após preencher/salvar a personalização, NÃO clique em \"{blocked_label}\": "
                        f"chame `request_human_review` para revisão humana."
                    )
                    self.blocked_events.append(
                        {
                            "action": "gupy_personalize_redirect",
                            "label": blocked_label,
                            "url": effective_url,
                        }
                    )
                    logger.info(
                        "submit-guard: redirecionando Gupy para personalização antes do envio final",
                        extra={"label": blocked_label, "current_url": effective_url},
                    )
                    return [msg]

                reason = (
                    f"Envio final bloqueado automaticamente (auto_submit=False): "
                    f"botão '{blocked_label}' interceptado. Revise e finalize manualmente."
                )
                self._hitl_triggered = True
                self.blocked_events.append(
                    {
                        "action": "hitl_blocked",
                        "label": blocked_label,
                        "reason": reason,
                        "url": effective_url,
                    }
                )
                logger.warning(
                    "submit-guard: envio final bloqueado automaticamente (auto_submit=False)",
                    extra={"label": blocked_label, "reason": reason, "current_url": effective_url},
                )
                if self.on_submit_blocked is not None:
                    self.on_submit_blocked(reason, effective_url)
                return [f"[SUBMIT GUARD] {reason}"]

        if code_str:
            self._record_non_blocked_interaction(code_str)

        result = await handler(args)
        output_text = _extract_text_from_tool_result(result)
        if output_text:
            self.update_observed_state(output_text)
        return result


def _install_live_history_tracker(
    agent: Any,
    *,
    job_id: str | None = None,
    model_name: str | None = None,
    repository: Any = None,
    run_db_sync: Callable[[Callable[[], Any]], Any] | None = None,
    form_state: dict[str, Any] | None = None,
) -> None:
    """Anexa uma capability leve em ``browser_use.Agent`` para preservar histórico parcial,
    rastrear interação com formulário e logar custo por passo."""
    if agent is None or getattr(agent, "_live_history_hooked", False):
        return
    if _PydanticAbstractCapability is None:
        return
    if not (hasattr(agent, "_agent") and callable(getattr(agent, "_build", None))):
        return

    agent._live_history_hooked = True
    if not hasattr(agent, "_partial_messages"):
        agent._partial_messages = []
    if not hasattr(agent, "_partial_session"):
        agent._partial_session = None
    if not hasattr(agent, "_partial_started"):
        agent._partial_started = time.monotonic()
    if not hasattr(agent, "_step_costs"):
        agent._step_costs = []
    if not hasattr(agent, "_step_telemetry"):
        agent._step_telemetry = []
    if not hasattr(agent, "_live_telemetry"):
        agent._live_telemetry = {
            "python_calls": 0,
            "screenshot_calls": 0,
            "repl_errors": 0,
        }

    tracked_form_state = form_state
    step_counter = 0

    class _PartialHistoryCapability(_PydanticAbstractCapability[Any]):
        def _snapshot(self, ctx: Any, extra_response: Any = None) -> None:
            deps = getattr(ctx, "deps", None)
            if deps is not None:
                agent._partial_session = deps
            msgs = list(getattr(ctx, "messages", None) or ())
            if extra_response is not None:
                msgs.append(extra_response)
            agent._partial_messages = msgs

        async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
            self._snapshot(ctx)
            return request_context

        async def after_model_request(
            self, ctx: Any, *, request_context: Any, response: Any
        ) -> Any:
            nonlocal step_counter
            self._snapshot(ctx, extra_response=response)
            step_counter += 1
            info = _extract_response_cost_and_usage(response, default_model=model_name)
            agent._step_telemetry.append(info)
            cost_usd = info.get("cost_usd")
            if cost_usd is not None:
                agent._step_costs.append(cost_usd)
                logger.debug(
                    "apply: custo passo",
                    extra={
                        "job_id": job_id,
                        "step": step_counter,
                        "model": info.get("model"),
                        "downstream_provider": info.get("downstream_provider"),
                        "cost_usd": cost_usd,
                        "openrouter_cost_usd": info.get("openrouter_cost_usd"),
                        "input_tokens": info.get("input_tokens"),
                        "output_tokens": info.get("output_tokens"),
                        "cached_tokens": info.get("cached_tokens"),
                        "cache_write_tokens": info.get("cache_write_tokens"),
                        "reasoning_tokens": info.get("reasoning_tokens"),
                    },
                )
                if repository is not None and hasattr(repository, "record_llm_usage"):
                    def _persist_step_cost() -> None:
                        active_session = get_active_session()
                        session_id = (
                            active_session.session_id if active_session is not None else None
                        )
                        source_key = (
                            f"apply:{session_id or 'nosession'}:{job_id or 'unknown'}:step:{step_counter}"
                        )
                        repository.record_llm_usage(
                            session_id=session_id,
                            stage="apply",
                            event_name="apply: custo passo",
                            job_id=job_id,
                            model=info.get("model"),
                            provider=info.get("provider"),
                            input_tokens=info.get("input_tokens"),
                            output_tokens=info.get("output_tokens"),
                            cached_tokens=info.get("cached_tokens"),
                            cost_usd=cost_usd,
                            source_key=source_key,
                        )

                    try:
                        if run_db_sync is not None:
                            run_db_sync(_persist_step_cost)
                        else:
                            _persist_step_cost()
                    except Exception:
                        logger.debug(
                            "falha não-crítica ao registrar custo de passo no repositório",
                            exc_info=True,
                        )
            return response

        async def before_tool_execute(
            self, ctx: Any, *, call: Any, tool_def: Any, args: Any
        ) -> Any:
            self._snapshot(ctx)
            if tracked_form_state is not None:
                tool_name = getattr(call, "tool_name", None) or getattr(tool_def, "name", None)
                if tool_name == "python":
                    code = args.get("code") if isinstance(args, dict) else getattr(args, "code", None)
                    if isinstance(code, str) and code:
                        elements_map = tracked_form_state.get("elements_by_id") or {}
                        if _code_interacts_with_form(code, elements_map):
                            tracked_form_state["form_interacted"] = True
            return args

        async def after_tool_execute(
            self, ctx: Any, *, call: Any, tool_def: Any, args: Any, result: Any
        ) -> Any:
            self._snapshot(ctx)
            tool_name = getattr(call, "tool_name", None) or getattr(tool_def, "name", None)
            if tool_name == "python":
                agent._live_telemetry["python_calls"] = (
                    int(agent._live_telemetry.get("python_calls", 0) or 0) + 1
                )
                code = args.get("code") if isinstance(args, dict) else getattr(args, "code", None)
                code_calls = (
                    len(_SCREENSHOT_CALL_RE.findall(code))
                    if isinstance(code, str) and code
                    else 0
                )
                img_count = _count_binary_image_parts(result)
                shot_delta = max(code_calls, img_count)
                if shot_delta > 0:
                    agent._live_telemetry["screenshot_calls"] = (
                        int(agent._live_telemetry.get("screenshot_calls", 0) or 0) + shot_delta
                    )
                output_text = _extract_text_from_tool_result(result)
                if output_text and _REPL_ERROR_MARKER_RE.search(output_text):
                    agent._live_telemetry["repl_errors"] = (
                        int(agent._live_telemetry.get("repl_errors", 0) or 0) + 1
                    )
                if tracked_form_state is not None and output_text:
                    _update_form_state_from_output(tracked_form_state, output_text)
            return result

    _attach_agent_capability(agent, _PartialHistoryCapability())


def _usage_to_dict(usage_val: Any) -> dict[str, Any] | None:
    if isinstance(usage_val, dict):
        return dict(usage_val)
    if usage_val is not None and hasattr(usage_val, "__dict__"):
        return dict(vars(usage_val))
    if usage_val is not None and hasattr(usage_val, "items"):
        try:
            return dict(usage_val.items())
        except Exception:
            return None
    return None


def _is_response_message(msg: Any) -> bool:
    if isinstance(msg, dict):
        return msg.get("kind") == "response" or msg.get("role") == "assistant"
    return getattr(msg, "kind", None) == "response"


def _serialize_agent_history(
    result: Any,
    agent: Any,
    *,
    final_ats_host: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Serializa ``AgentHistoryList`` (ou estado parcial de ``agent`` em cancelamento) sem blobs base64."""
    session = getattr(agent, "_partial_session", None) if agent is not None else None

    raw_messages = getattr(result, "messages", None)
    if raw_messages is None and agent is not None:
        for candidate in (
            getattr(agent, "_partial_messages", None),
            getattr(session, "messages", None),
            getattr(agent, "_history", None),
        ):
            if candidate:
                raw_messages = candidate
                break

    if isinstance(raw_messages, list) and session is not None:
        secrets = getattr(getattr(session, "repl", None), "secrets", None)
        if secrets:
            with contextlib.suppress(Exception):
                from browser_use.agent.loop import redact_part
                from browser_use.repl.session import secret_forms

                forms = secret_forms(secrets)
                if forms:
                    raw_messages = [
                        type(m)(
                            **{
                                **{
                                    k: getattr(m, k)
                                    for k in getattr(m, "__dataclass_fields__", {})
                                    if k != "parts"
                                },
                                "parts": [redact_part(p, forms) for p in m.parts],
                            }
                        )
                        if hasattr(m, "parts") and hasattr(m, "__dataclass_fields__")
                        else m
                        for m in raw_messages
                    ]

    serialized_messages: list[Any] = []
    if isinstance(raw_messages, list):
        for msg in raw_messages:
            serialized_messages.append(_serialize_message(msg))

    usage_dict = _usage_to_dict(getattr(result, "usage", None))
    status = getattr(result, "status", None)
    steps = getattr(result, "steps", None)
    duration_s = getattr(result, "duration_s", None)
    cost_usd = getattr(result, "cost_usd", None)
    partial = getattr(result, "partial", None)
    error = getattr(result, "error", None)

    if result is None and agent is not None:
        status = "cancelled"
        rec = getattr(getattr(agent, "_reports", None), "rec", None)
        rec_steps = getattr(rec, "steps", None)

        if steps is None:
            if isinstance(raw_messages, list) and raw_messages:
                steps = sum(1 for m in raw_messages if _is_response_message(m))
            if (not steps) and isinstance(rec_steps, list):
                steps = len(rec_steps)

        if usage_dict is None:
            model_msgs = (
                [m for m in raw_messages if hasattr(m, "parts") and _is_response_message(m)]
                if isinstance(raw_messages, list)
                else []
            )
            if model_msgs:
                try:
                    from browser_use.agent.loop import usage_and_cost

                    summaries = list(getattr(session, "summaries", None) or ())
                    model_ref = getattr(agent, "_model_ref", "") or ""
                    computed_usage, computed_cost = usage_and_cost(
                        [*model_msgs, *summaries], model_ref
                    )
                    usage_dict = dict(computed_usage)
                    if cost_usd is None:
                        cost_usd = computed_cost
                except Exception:
                    usage_dict = None
            if usage_dict is None and isinstance(rec_steps, list) and rec_steps:
                usage_dict = {
                    "input": sum(int(getattr(s, "inp", 0) or 0) for s in rec_steps),
                    "output": sum(int(getattr(s, "out", 0) or 0) for s in rec_steps),
                    "cache_read": sum(int(getattr(s, "cached", 0) or 0) for s in rec_steps),
                    "cache_write": 0,
                    "requests": int(getattr(rec, "attempts", len(rec_steps)) or len(rec_steps)),
                }

        if duration_s is None:
            started = getattr(session, "started", None)
            if isinstance(started, (int, float)):
                duration_s = round(max(0.0, time.monotonic() - float(started)), 3)
            else:
                rec_t0 = getattr(rec, "t0", None)
                if isinstance(rec_t0, (int, float)) and rec_t0 > 0:
                    duration_s = round(max(0.0, (time.perf_counter_ns() - int(rec_t0)) / 1e9), 3)
                else:
                    partial_started = getattr(agent, "_partial_started", None)
                    if isinstance(partial_started, (int, float)):
                        duration_s = round(max(0.0, time.monotonic() - float(partial_started)), 3)

        if partial is None and session is not None and callable(getattr(session, "partial", None)):
            with contextlib.suppress(Exception):
                partial = session.partial()

        if error is None and session is not None:
            error = getattr(session, "error_type", None)

    if cost_usd is None and agent is not None:
        step_costs = [
            float(c)
            for c in (getattr(agent, "_step_costs", None) or ())
            if isinstance(c, (int, float)) and not isinstance(c, bool)
        ]
        if step_costs:
            cost_usd = round(sum(step_costs), 8)

    telemetry = _extract_run_telemetry(
        result,
        agent,
        raw_messages=raw_messages if isinstance(raw_messages, list) else None,
        usage_dict=usage_dict,
        final_ats_host=final_ats_host,
        settings=settings,
    )

    return {
        "status": status,
        "success": getattr(result, "success", None),
        "steps": steps,
        "duration_s": duration_s,
        "cost_usd": cost_usd,
        "openrouter_cost_usd": telemetry["openrouter_cost_usd"],
        "downstream_provider": telemetry["downstream_provider"],
        "final_ats_host": telemetry["final_ats_host"],
        "usage": usage_dict,
        "telemetry": telemetry,
        "text": getattr(result, "text", None),
        "partial": partial,
        "error": error,
        "messages": serialized_messages,
    }


_ULTRAFAST_SYSTEM_EXTENSION = (
    "Regras operacionais obrigatórias para candidaturas:\n"
    "1. No REPL Python em mode='ultrafast', use `bu.state(max=3000)` na leitura inicial; se aparecer "
    "`cut here` / `lines cut` (comum no `inhire.app` com descrição longa acima do formulário), "
    "chame OBRIGATORIAMENTE `bu.state(max=30000)` ou `js(...)` para listar TODOS os campos antes de "
    "preencher ou encerrar. Use `bu.click(id)`, `bu.type(id, text, enter=...)` e "
    "`cdp('DOM.setFileInputFiles', backendNodeId=id, files=[...])`. NUNCA execute "
    "`import browser_harness`, `from browser_harness import ...`, `goto(...)`, seletores CSS inválidos "
    "como `span[textContent*=...]` nem loops de `screenshot()`.\n"
    "2. É TERMINANTEMENTE PROIBIDO usar Python (`open`, `os`, `glob`, `pathlib`, `subprocess`, `sqlite3`) "
    "para ler, listar ou inspecionar arquivos locais do workspace ou do sistema "
    "(`/home/dnxx/...`, `src/`, `data/jobs.db`, `data/perfil.json`, `.env`). Toda informação necessária "
    "já foi fornecida na tarefa.\n"
    "3. `request_human_review`, `mark_already_applied` e `mark_job_expired` são tools do agente "
    "(tool calls): NUNCA as chame como funções Python dentro do bloco `python`.\n"
    "4. Playbook Glassdoor -> `smartapply.indeed.com`: diferencie 'Candidatura rápida' / "
    "'Candidatar-se agora' de 'Salvar vaga'; após clicar no botão de candidatura, chame `list_tabs()` "
    "e troque para a nova aba do ATS (`switch_tab(target_id)`) se aberta; se a página exibir "
    "'Você se candidatou', 'Você já se candidatou' ou 'Candidatou-se', chame imediatamente a tool "
    "`mark_already_applied` (NUNCA `mark_job_expired`).\n"
    "5. **Telefone DDI (+55) & CEP:** ANTES de digitar o telefone, confira e troque qualquer seletor "
    "de bandeira/país (`phoneCountry`, dropdown `+1`/EUA) para **`Brasil (+55)`**. Se o campo/prefixo "
    "já exibir `+55`, remova `+55` do início e digite apenas DDD + número (ex.: `79998857727`). "
    "É TERMINANTEMENTE PROIBIDO preencher ou enviar telefone se o prefixo ficar preso em `+1` ou DDI "
    "não brasileiro — acione imediatamente `request_human_review`. Use sempre o `zip_code` exato do `perfil.json`.\n"
    "6. **Rádios/Checkboxes customizados & Validação antes do HITL:** Se `bu.click(id)` em rádio/checkbox "
    "falhar com `Target hidden` (comum no LinkedIn), clique no `<label>` ou `<span>` visível associado "
    "via `js(...)` ou `click_at_xy(...)` e confirme `checked` no `bu.state`. Antes de chamar "
    "`request_human_review` como 'pronto para envio', verifique TODOS os campos `*` (inclusive Nome, E-mail, "
    "Telefone, LinkedIn, CEP, Currículo, Pretensão) e se o botão de envio não está `disabled`.\n"
    "7. **Iframes cross-origin (OOPIF, ex.: `form-app.inhire.app`):** `bu.click(id)` / `bu.type(id)` "
    "e `js(...)` sem `target_id` atuam no documento pai e falham em OOPIFs (`No node with given id found` / "
    "`Target covered`). Para interagir em um iframe externo: encontre `tid = iframe_target('...')`, "
    "inspecione/execute via `js(..., target_id=tid)` e, para clicar, some a origem do `<iframe>` no "
    "documento pai com o centro do elemento no iframe e use `click_at_xy(x, y)`. Se o iframe não "
    "responder após 1-2 tentativas ou exibir testes/perguntas dissertativas, pare e chame `request_human_review`.\n"
    "8. **Gupy (`*.gupy.io`):** A maioria das vagas na Gupy usa o currículo salvo no perfil da plataforma "
    "(sem campo de upload de PDF por vaga — não perca passos procurando upload inexistente). Na tela "
    "`Apresente-se!`, priorize clicar em `Personalizar a minha candidatura` (quando presente) para escrever "
    "uma apresentação/carta curta, verídica e alinhada à vaga baseada estritamente no `perfil.json` + "
    "descrição da vaga ANTES de chamar `request_human_review` (NUNCA clique em `Finalizar candidatura` "
    "quando `auto_submit=False`).\n"
    "9. **Uso cirúrgico de visão (`screenshot()`):** Embora o modo `ultrafast` seja "
    "AX-tree first (e loops de `screenshot()` continuem proibidos), chame `screenshot()` "
    "PONTUALMENTE (1 vez por situação) quando: (a) detectar seletor visual de bandeira/DDI "
    "de telefone (`+1` vs `+55`), (b) ocorrer `Target hidden` / `Target disabled` em rádio, "
    "select dependente ou botão, (c) interagir com `<iframe>` cross-origin (OOPIF), "
    "(d) aparecer desafio anti-bot INTERATIVO bloqueando o acesso (`Verify you are human`, "
    "grade de imagens, Cloudflare Turnstile/interstitial — ATENÇÃO: o selo/badge passivo "
    "`protected by reCAPTCHA` no canto da tela ou input oculto `g-recaptcha-response` em "
    "Greenhouse/Workable NÃO é bloqueio; preencha normalmente), e "
    "(e) 1 vez antes de acionar `request_human_review` como revisão final para confirmar "
    "visualmente que todos os campos `*` estão corretos e o botão de envio não está travado.\n"
    "10. **Sem re-triagem, 404 = EXPIRED e HITL sempre via tool:** A vaga já foi aprovada na "
    "triagem (`CV_READY`): NUNCA aborte a candidatura apenas porque a descrição da vaga (JD) "
    "menciona tecnologias de `never_claim_skills` ou anos de experiência desejáveis — abra o "
    "formulário normalmente e use `never_claim_skills` apenas para responder com honestidade "
    "('Não' / '0') caso o formulário pergunte sobre aquela skill. Se o ATS retornar página 404 / "
    "'Ops! Não encontramos a página' / 'Vaga não encontrada', chame `mark_job_expired` (NUNCA "
    "`request_human_review`). E SEMPRE que parar por pendência, dúvida ou revisão humana, invoque "
    "a tool `request_human_review` — NUNCA encerre apenas escrevendo texto dizendo que encaminhará "
    "para revisão humana."
)
_UNSUBMITTED_OR_HITL_TEXT_RE = re.compile(
    r"(?:"
    r"revisao humana"
    r"|human review"
    r"|\bhitl\b"
    r"|nao foi enviada"
    r"|nao foi submetida"
    r"|nao vou enviar"
    r"|nao vou validar"
    r"|nao prossegui"
    r"|encaminharei para"
    r"|encaminho para revisao"
    r"|aguardando revisao"
    r"|requer revisao"
    r"|precisa de revisao"
    r"|sem resposta direta"
    r"|not submitted"
    r"|did not submit"
    r")",
    re.IGNORECASE,
)


def _looks_like_unsubmitted_or_hitl_text(text: str | None) -> bool:
    """Detecta quando o agente encerrou com texto de revisão/bloqueio sem invocar a tool HITL."""
    if not text or not text.strip():
        return False
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return bool(_UNSUBMITTED_OR_HITL_TEXT_RE.search(ascii_text))
_INTERACTIVE_BLOCKER_HINTS: tuple[str, ...] = (
    "captcha",
    "cloudflare",
    "turnstile",
    "recaptcha",
    "hcaptcha",
    "anti-bot",
    "antibot",
    "verify you are human",
    "verify human",
    "somente humanos",
    "verificação humana",
    "login",
    "autentic",
    "sign in",
    "log in",
    "sessão expirada",
    "session expired",
    "challenge",
    "bloqueio",
)


def is_interactive_blocker_reason(reason: str) -> bool:
    """Identifica bloqueios temporários (CAPTCHA/Cloudflare/login) que podem ser resolvidos ao vivo."""
    lowered = (reason or "").casefold()
    return any(hint in lowered for hint in _INTERACTIVE_BLOCKER_HINTS)


def _prompt_terminal_human_resolution(job: JobPosting, reason: str, current_url: str) -> bool:
    """Pausa em terminal interativo para o usuário resolver CAPTCHA/login no Chromium aberto."""
    print(
        "\n"
        + "=" * 72
        + f"\n[HITL INTERATIVO] Vaga: {job.title or job.id} ({job.company or 'Empresa não informada'})"
        + f"\nMotivo: {reason}"
        + f"\nURL: {current_url}"
        + "\nResolva o CAPTCHA / login na janela aberta do Chromium."
        + "\nPressione [Enter] para o agente continuar ou digite 'h' + [Enter] para parar em HITL_PENDING: ",
        end="",
        file=sys.stderr,
        flush=True,
    )
    try:
        answer = input().strip().casefold()
    except EOFError:
        return False
    return answer not in {"h", "hitl", "p", "parar", "skip", "sair", "q", "quit", "n", "nao", "não"}


class ApplicationError(RuntimeError):
    """Erro operacional ou de pré-condição ao executar candidatura."""


@dataclass(slots=True)
class ApplicationReport:
    jobs_ready: int = 0
    applied: int = 0
    already_applied: int = 0
    hitl_pending: int = 0
    expired: int = 0
    jobs_failed: int = 0
    dry_run_count: int = 0
    skipped_daily_limit: int = 0
    daily_limit_reached: bool = False
    applied_today_start: int = 0
    dry_run_plans: list[dict[str, Any]] = field(default_factory=list)
    session_health_warnings: list[str] = field(default_factory=list)
    duration_s: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _format_profile_hints(profile: CandidateProfile, *, usd_brl_fallback_rate: float = 5.5) -> str:
    """Gera resumo explícito de salário BRL/USD, GPA e perguntas dissertativas base."""
    sal = profile.salary
    rate = sal.usd_brl_rate or usd_brl_fallback_rate
    lines: list[str] = ["DADOS DERIVADOS PARA FORMULÁRIOS (USE EXATAMENTE CONFORME A MOEDA/ESCALA DO CAMPO):"]

    brl_min = sal.minimum
    brl_tgt = sal.target
    if brl_min is not None or brl_tgt is not None:
        lines.append(f"- Salário BRL ({sal.period}): mínimo={brl_min}, alvo={brl_tgt}")

    usd_min = sal.usd_minimum
    usd_tgt = sal.usd_target
    if usd_tgt is None and brl_tgt is not None and rate > 0:
        usd_tgt = round(brl_tgt / rate, 2)
        if usd_min is None and brl_min is not None:
            usd_min = round(brl_min / rate, 2)
        lines.append(
            f"- Salário USD ({sal.usd_period}, convertido de BRL/{rate:.2f}): mínimo={usd_min}, alvo={usd_tgt}"
        )
    elif usd_min is not None or usd_tgt is not None:
        lines.append(f"- Salário USD ({sal.usd_period}): mínimo={usd_min}, alvo={usd_tgt}")

    for edu in profile.education:
        if edu.gpa_local is not None or edu.gpa_us is not None:
            lines.append(
                f"- Média/GPA ({edu.institution}): local={edu.gpa_local}/{edu.gpa_local_scale or 10.0} | US={edu.gpa_us}/4.0"
            )

    if profile.open_questions:
        lines.append(
            "- Perguntas dissertativas comuns: você PODE adaptar de forma verídica as respostas base em `open_questions` "
            "(combinadas com `experience` e `projects`), mantendo `auto_submit=False` para revisão humana antes do envio final."
        )
    return "\n".join(lines)


def _format_saved_answers_block(saved_answers: list[dict[str, Any]] | None) -> str:
    """Formata respostas aprovadas do SQLite (``form_questions``) para injeção no prompt."""
    if not saved_answers:
        return ""
    lines = [
        "MEMÓRIA DE RESPOSTAS APROVADAS PELO CANDIDATO (form_questions - SQLite):",
        "(Você PODE reutilizar ou adaptar veridicamente estas respostas em perguntas iguais ou "
        "similares, ajustando idioma/tom sem inventar fatos novos.)",
    ]
    for item in saved_answers[:20]:
        q = str(item.get("question_text") or "").strip()
        a = str(item.get("answer") or "").strip()
        if not q or not a:
            continue
        cat = str(item.get("category") or "").strip()
        prefix = f"[{cat}] " if cat else ""
        trimmed_a = a if len(a) <= 600 else f"{a[:597]}..."
        lines.append(f"- {prefix}Pergunta: {q}\n  Resposta aprovada: {trimmed_a}")
    return "\n".join(lines) if len(lines) > 2 else ""


_AUTO_SUBMIT_FORBIDDEN_ACTION_RE = re.compile(
    r"(?:enviar|submeter|submit).*(?:\bhitl\b|revis[aã]o\s+humana|aprova[cç][aã]o\s+humana)",
    re.IGNORECASE,
)


def _adapt_profile_payload_for_auto_submit(
    profile_payload: dict[str, Any],
    *,
    auto_submit: bool,
) -> dict[str, Any]:
    """Remove a proibição genérica de envio sem HITL do payload quando ``auto_submit=True``.

    Mantém intactas todas as demais ``forbidden_actions`` (criar conta, pagar/exclusividade,
    resolver CAPTCHA) e toda a lista ``require_human_review_for`` (diversidade/EEO, termos
    legais, perguntas abertas inéditas, campos obrigatórios ausentes).
    """
    if not auto_submit:
        return profile_payload
    constraints = profile_payload.get("strict_constraints")
    if not isinstance(constraints, dict):
        return profile_payload
    forbidden = constraints.get("forbidden_actions")
    if not isinstance(forbidden, list):
        return profile_payload
    filtered = [
        item
        for item in forbidden
        if not (isinstance(item, str) and _AUTO_SUBMIT_FORBIDDEN_ACTION_RE.search(item))
    ]
    if len(filtered) == len(forbidden):
        return profile_payload
    adapted = dict(profile_payload)
    adapted_constraints = dict(constraints)
    adapted_constraints["forbidden_actions"] = filtered
    adapted["strict_constraints"] = adapted_constraints
    return adapted


def build_application_prompt(
    job: JobPosting,
    profile: CandidateProfile,
    *,
    auto_submit: bool = False,
    usd_brl_fallback_rate: float = 5.5,
    saved_answers: list[dict[str, Any]] | None = None,
) -> str:
    """Monta a instrução completa da candidatura com ``perfil.json`` v2 e PDF absoluto."""
    if job.pdf_path is None:
        raise ApplicationError(f"vaga {job.id} sem pdf_path definido")

    abs_pdf = str(job.pdf_path.expanduser().resolve())
    profile_payload = _adapt_profile_payload_for_auto_submit(
        profile.model_dump(mode="json"),
        auto_submit=auto_submit,
    )
    profile_json = json.dumps(profile_payload, ensure_ascii=False, indent=2)
    derived_hints = _format_profile_hints(profile, usd_brl_fallback_rate=usd_brl_fallback_rate)
    saved_answers_block = _format_saved_answers_block(saved_answers)
    saved_answers_section = f"{saved_answers_block}\n\n" if saved_answers_block else ""

    submit_rule = (
        "Como `auto_submit=True` está ativo (com precedência sobre a exigência padrão de "
        "revisão final para formulários completos), se você preencheu TODOS os campos "
        "obrigatórios com dados verificados do perfil e NÃO há nenhum item de "
        "`require_human_review_for` (perguntas abertas sem resposta aprovada, diversidade/EEO, "
        "declarações legais/consentimento, pretensão fora do intervalo ou campo obrigatório "
        "sem resposta), clique no botão final de envio/submissão, aguarde a confirmação na "
        "página e encerre com `finish`."
        if auto_submit
        else "Como `auto_submit=False` (modo padrão seguro), ao alcançar a tela final de "
        "revisão ou antes de clicar no botão definitivo de envio/submissão da candidatura, "
        "NÃO envie: acione OBRIGATORIAMENTE `request_human_review(reason, current_url)`."
    )

    return (
        f"Objetivo: preencher a candidatura da vaga abaixo usando exclusivamente os dados "
        f"verídicos do candidato.\n\n"
        f"VAGA:\n"
        f"- ID: {job.id}\n"
        f"- Título: {job.title or '(não informado)'}\n"
        f"- Empresa: {job.company or '(não informada)'}\n"
        f"- Plataforma: {job.source_platform.value}\n"
        f"- URL de candidatura: {job.canonical_url}\n"
        f"- Caminho absoluto do currículo PDF adaptado (para upload): {abs_pdf}\n\n"
        f"REGRAS OBRIGATÓRIAS DE SEGURANÇA E HUMAN-IN-THE-LOOP (HITL):\n"
        f"1. Nunca invente experiências, datas, salários, tecnologias ou respostas que não "
        f"estejam no perfil.\n"
        f"2. Respeite integralmente `strict_constraints` (especialmente `never_claim_skills`, "
        f"`forbidden_actions`, `fixed_answers` e `require_human_review_for`).\n"
        f"3. Acione OBRIGATORIAMENTE a action `request_human_review(reason, current_url)` e "
        f"pare imediatamente sempre que encontrar qualquer uma destas situações:\n"
        f"   (a) {submit_rule}\n"
        f"   (b) CAPTCHA ou desafio anti-bot INTERATIVO bloqueando a página ('verify you are human', "
        f"grade de imagens, Turnstile/Cloudflare interstitial, 'Humans only', 'Security | Glassdoor', "
        f"URL com `__cf_chl_rt_tk`) ou tela de login/autenticação expirada ou ausente — pare "
        f"IMEDIATAMENTE sem repetir cliques. ATENÇÃO: o badge/selo passivo `protected by reCAPTCHA` / "
        f"`Protegido por reCAPTCHA` no canto inferior da tela ou campo oculto `g-recaptcha-response` "
        f"(padrão invisível em Greenhouse/Workable) NÃO é bloqueio — preencha o formulário normalmente "
        f"e só acione HITL se surgir um desafio interativo real.\n"
        f"   (c) Testes técnicos, desafios de código, testes lógicos ou questionários "
        f"comportamentais/psicométricos.\n"
        f"   (d) Perguntas dissertativas abertas ou eliminatórias que NÃO possuam base em "
        f"`open_questions`, `fixed_answers`, `experience`, `projects` (do `perfil.json`) nem na "
        f"MEMÓRIA DE RESPOSTAS APROVADAS abaixo: antes de parar, você pode consultar "
        f"`search_saved_answers(query)` ou registrar a pergunta com `record_open_question(question, category, language)` "
        f"(que devolve imediatamente a resposta se o candidato já a respondeu antes). Se ainda não houver "
        f"resposta aprovada (ou houver várias perguntas abertas inéditas no mesmo formulário), passe todas elas "
        f"no parâmetro `unanswered_questions=[...]` ao chamar `request_human_review(reason, current_url, unanswered_questions=[...])`.\n"
        f"4. **Já candidatada vs Expirada (NUNCA confundir):**\n"
        f"   (a) Se a página exibir aviso de que você já se candidatou — ex.: 'Você se candidatou', "
        f"'Você já se candidatou', 'Candidatou-se', 'Já se candidatou', 'Already applied' ou "
        f"'Application submitted' (no Glassdoor, `smartapply.indeed.com` ou qualquer ATS) — isso NÃO é "
        f"vaga expirada! NUNCA acione `mark_job_expired` nem `request_human_review`: acione imediatamente "
        f"a tool `mark_already_applied(reason, current_url)`.\n"
        f"   (b) Acione `mark_job_expired(reason, current_url)` SOMENTE quando a página informar "
        f"explicitamente que a vaga foi encerrada, expirada ou não aceita mais candidaturas "
        f"(e NÃO for CAPTCHA/Cloudflare/login nem candidatura já realizada).\n"
        f"5. **Proibição de leitura local (segurança de escopo):** é TERMINANTEMENTE PROIBIDO usar "
        f"o REPL Python (`open`, `os`, `glob`, `pathlib`, `subprocess`, `sqlite3`, etc.) para ler, "
        f"listar ou conectar a arquivos locais do workspace ou do sistema (`/home/dnxx/...`, `src/`, "
        f"`data/jobs.db`, `data/perfil.json`, `.env`). O único caminho local permitido é "
        f"`{abs_pdf}` exclusivamente para upload do currículo no formulário.\n"
        f"6. **Telefone DDI (+55 / Brasil) e CEP (`zip_code`):**\n"
        f"   - Se o formulário tiver seletor de idioma (ex.: `EN` / `Português [BR]`), prefira `Português [BR]`.\n"
        f"   - ANTES de digitar o número de telefone, inspecione o seletor de país/bandeira/DDI "
        f"(`phoneCountry`, dropdown `+1` / EUA, etc.) e troque OBRIGATORIAMENTE para **`Brasil (+55)`**.\n"
        f"   - Se o campo ou prefixo já exibir `+55`, remova `+55` do início de `personal.phone` e "
        f"digite apenas DDD + número (ex.: `79998857727`), sem duplicar `+55`. Só inclua `+55` se o campo "
        f"for texto livre único sem seletor/prefixo de DDI.\n"
        f"   - **É TERMINANTEMENTE PROIBIDO** preencher ou enviar o formulário com o prefixo de telefone "
        f"preso em `+1` ou qualquer país diferente do Brasil: se não conseguir trocar para `Brasil (+55)`, "
        f"pare e chame imediatamente `request_human_review(reason, current_url)`.\n"
        f"   - Sempre verifique e preencha o CEP usando exatamente `personal.zip_code` do `perfil.json` "
        f"(formatando com hífen apenas se a máscara exigir; nunca invente ou altere dígitos).\n"
        f"7. `record_open_question`, `search_saved_answers`, `request_human_review`, "
        f"`mark_already_applied` e `mark_job_expired` são tools do agente: "
        f"invoque-as via tool call, NUNCA como função Python dentro do REPL.\n"
        f"8. **NÃO faça re-triagem da vaga:** esta vaga já foi aprovada na triagem (`CV_READY`). "
        f"NUNCA interrompa antes de abrir o formulário apenas porque a descrição da vaga menciona "
        f"skills de `never_claim_skills` ou mais anos de experiência; use `never_claim_skills` "
        f"apenas para responder com honestidade ('Não' / '0') quando o formulário perguntar "
        f"explicitamente sobre aquela tecnologia. Se o ATS exibir página 404 ('Ops! Não "
        f"encontramos a página' / 'Vaga não encontrada'), invoque `mark_job_expired`. Ao parar "
        f"para revisão humana por qualquer motivo, invoque OBRIGATORIAMENTE a tool "
        f"`request_human_review` (nunca encerre apenas escrevendo texto).\n\n"
        f"PASSO A PASSO (REPL Python / browser-use mode=\"ultrafast\"):\n"
        f"- Os helpers (`bu`, `new_tab`, `goto_url`, `list_tabs`, `switch_tab`, `current_tab`, "
        f"`wait_for_load`, `upload_file`, `cdp`, `js`, `iframe_target`, `click_at_xy`) já estão "
        f"pré-importados no REPL: NUNCA execute `import browser_harness`, `from browser_harness import ...` "
        f"nem `goto(...)`.\n"
        f"- Use sempre os helpers `bu.*` sobre os IDs numéricos exibidos por `bu.state(max=3000)`: "
        f"NUNCA invente seletores CSS inválidos como `span[textContent*=...]` ou "
        f"`:has(span[textContent*=...])`, e evite loops de `screenshot()` (use `screenshot()` "
        f"pontualmente — 1x — em seletores de bandeira/DDI, erros `Target hidden`/`Target disabled`, "
        f"iframes cross-origin/OOPIF, suspeita de CAPTCHA e 1x antes de `request_human_review` "
        f"na revisão final).\n"
        f"- Para strings JS pontuais em `js(...)`, use aspas triplas `'''...'''`.\n"
        f"1. Abra a vaga com `new_tab({json.dumps(job.canonical_url)})`; `wait_for_load()`; e leia os "
        f"elementos com `bu.state(max=3000)`. ATENÇÃO: se aparecer `cut here` / `lines cut` (muito comum "
        f"no `inhire.app`, onde os campos de Nome/E-mail/Telefone/LinkedIn ficam escondidos no corte), "
        f"execute IMEDIATAMENTE `bu.state(max=30000)` ou `js(...)` para inspecionar todos os inputs!\n"
        f"2. Playbook Glassdoor -> `smartapply.indeed.com` / ATS externo:\n"
        f"   - Diferencie o botão de candidatura ('Candidatura rápida', 'Candidatar-se agora', "
        f"'Candidatar-se', 'Easy Apply', 'Apply Now') de 'Salvar vaga' / 'Salvar' — NUNCA clique em "
        f"'Salvar vaga' por engano.\n"
        f"   - Se `bu.state(max=3000)` já mostrar 'Você se candidatou' ou 'Candidatou-se', acione "
        f"a tool `mark_already_applied(reason, current_url)` imediatamente.\n"
        f"   - Após clicar no botão de candidatura com `bu.click(id)`, chame `list_tabs()` para verificar "
        f"se uma nova aba de ATS foi aberta (ex.: `smartapply.indeed.com`, `indeed.com`, `gupy.io`); "
        f"se existir, troque com `switch_tab(target_id)` e rode `bu.state(max=3000)`.\n"
        f"3. Preencha os campos com `bu.type(id, 'texto', enter=False)` (para inputs e `<select>` "
        f"nativos — nunca clique em `<select>` — e `enter=True` apenas quando precisar confirmar), "
        f"clique em botões/radios/checkboxes com `bu.click(id)` (se um radio/checkbox der `Target hidden`, "
        f"clique no `<label>`/`<span>` visível correspondente via `js(...)` ou `click_at_xy(...)` e valide "
        f"`checked`) e faça upload do PDF usando o `id` do input `file` listado em `bu.state(...)` com "
        f"`cdp('DOM.setFileInputFiles', backendNodeId=id, files=[{json.dumps(abs_pdf)}])` "
        f"(ou `upload_file('input[type=\"file\"]', {json.dumps(abs_pdf)})`).\n"
        f"4. **Playbook para iframes cross-origin (OOPIF, ex.: `form-app.inhire.app`):**\n"
        f"   - Quando `bu.state(...)` mostrar `--- frame https://... ---`, NÃO repita `bu.click(id)` em "
        f"loop se retornar `CDP -32000: No node with given id found` ou `Target covered by another element`: "
        f"em OOPIFs o `bu.*` e o `js(...)` padrão operam apenas no documento pai.\n"
        f"   - Use `tid = iframe_target('form-app.inhire.app')` (ou trecho da URL do iframe) e inspecione "
        f"o conteúdo interno com `js('''...''', target_id=tid)`.\n"
        f"   - Para clicar em um botão dentro do iframe (ex.: 'Iniciar'): obtenha a origem `(x, y)` do "
        f"`<iframe>` no documento pai com `js(...)`, some o centro `(x, y)` do botão dentro do iframe "
        f"com `js(..., target_id=tid)` (após `scrollIntoView({{block:'center'}})`), e chame "
        f"`click_at_xy(iframe_x + btn_x, iframe_y + btn_y)` (ou `sid = cdp('Target.attachToTarget', "
        f"targetId=tid, flatten=True)['sessionId']` + `cdp('Target.detachFromTarget', sessionId=sid)`).\n"
        f"   - Se após 1-2 tentativas com `iframe_target` + `click_at_xy` o iframe não avançar, ou se "
        f"contiver testes/perguntas dissertativas, pare imediatamente e chame `request_human_review`.\n"
        f"5. **Playbook Gupy (`*.gupy.io`):**\n"
        f"   - A maioria das vagas na Gupy não oferece campo de upload de PDF por vaga e utiliza o "
        f"currículo salvo no perfil da Gupy — siga sem desperdiçar passos procurando upload inexistente.\n"
        f"   - Na etapa `Apresente-se!`, quando o botão `Personalizar a minha candidatura` estiver "
        f"visível, clique nele prioritariamente para escrever uma apresentação/carta curta, verídica "
        f"e sob medida para a vaga com base estrita no `perfil.json` + descrição da vaga, ANTES de "
        f"chamar `request_human_review` (NUNCA clique em `Finalizar candidatura` quando `auto_submit=False`).\n"
        f"6. Antes de chamar `request_human_review` como revisão final, confirme que TODOS os campos `*` "
        f"(Nome, E-mail, Telefone +55, LinkedIn, CEP, Currículo, Pretensão e perguntas) estão preenchidos "
        f"e que o botão de envio NÃO está `disabled`; se ainda estiver `disabled` ou houver reCAPTCHA, "
        f"informe exatamente o motivo em `reason`. **Saída rápida anti-loop:** se o mesmo botão ou "
        f"combobox falhar 2 vezes seguidas com `Target disabled` ou `Target detached` (ex.: campo "
        f"obrigatório oculto/rejeitando formato ou dropdown dinâmico que não seleciona), NÃO fique "
        f"repetindo cliques até esgotar os passos — pare e chame imediatamente `request_human_review` "
        f"descrevendo qual campo/botão travou. Aplique as regras de HITL acima antes de qualquer envio.\n\n"
        f"{derived_hints}\n\n"
        f"{saved_answers_section}"
        f"PERFIL DO CANDIDATO (data/perfil.json v2):\n"
        f"```json\n{profile_json}\n```"
    )


def _validate_pdf_file(pdf_path: Path | None) -> Path:
    if pdf_path is None:
        raise ApplicationError("vaga sem pdf_path registrado")
    resolved = pdf_path.expanduser().resolve()
    if not resolved.is_file():
        raise ApplicationError(f"PDF não encontrado em disco: {resolved}")
    if resolved.stat().st_size <= 0:
        raise ApplicationError(f"PDF vazio (0 bytes): {resolved}")
    return resolved


def _ensure_chromium_pt_br_preferences(user_data_dir: Path | str | None) -> None:
    """Configura ``intl.accept_languages`` (``pt-BR,pt``) e ``session.restore_on_startup=1`` no Chromium.

    Definir ``session.restore_on_startup = 1`` (*Continue where you left off*) faz o Chromium
    preservar session cookies (ex.: Gupy ``candidate_secure_token``/``candidate_logged_in``,
    Jobbol ``JBSID``, InfoJobs ``ASP.NET_SessionId``) entre reinicializações limpas,
    preservando integralmente as demais chaves já presentes em ``Default/Preferences``.
    """
    if not user_data_dir:
        return
    try:
        prefs_path = Path(user_data_dir).expanduser() / "Default" / "Preferences"
        prefs: dict[str, Any] = {}
        if prefs_path.is_file():
            raw = prefs_path.read_text(encoding="utf-8")
            if raw.strip():
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    prefs = loaded

        changed = False
        intl = prefs.get("intl")
        if not isinstance(intl, dict):
            intl = {}
            prefs["intl"] = intl
            changed = True
        if intl.get("accept_languages") != "pt-BR,pt" or intl.get("selected_languages") != "pt-BR,pt":
            intl["accept_languages"] = "pt-BR,pt"
            intl["selected_languages"] = "pt-BR,pt"
            changed = True

        session = prefs.get("session")
        if not isinstance(session, dict):
            session = {}
            prefs["session"] = session
            changed = True
        restore_val = session.get("restore_on_startup")
        if isinstance(restore_val, bool) or restore_val != 1:
            session["restore_on_startup"] = 1
            changed = True

        if changed:
            prefs_path.parent.mkdir(parents=True, exist_ok=True)
            prefs_path.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    except Exception:
        logger.debug("falha não-crítica ao configurar Preferences pt-BR/sessão do Chromium", exc_info=True)


def _apply_pt_br_locale_cdp(browser: Any) -> None:
    """Aplica override de locale ``pt-BR`` e ``Accept-Language`` ``pt-BR,pt;q=0.9`` via CDP."""
    daemon_name = getattr(browser, "name", None)
    browser_env = getattr(browser, "_env", None)
    if not isinstance(daemon_name, str) or not daemon_name or browser_env is None:
        return
    try:
        from browser_use.browser.browser import _daemon_cdp
    except Exception:
        return

    with contextlib.suppress(Exception):
        _daemon_cdp(daemon_name, "Emulation.setLocaleOverride", locale="pt-BR")

    with contextlib.suppress(Exception):
        version = _daemon_cdp(daemon_name, "Browser.getVersion")
        user_agent = str((version or {}).get("userAgent") or "").strip()
        if user_agent:
            _daemon_cdp(
                daemon_name,
                "Emulation.setUserAgentOverride",
                userAgent=user_agent,
                acceptLanguage="pt-BR,pt;q=0.9",
            )


def _wrap_browser_pt_br_locale(browser: Browser) -> Browser:
    """Envolve ``browser.start`` para aplicar perfil e overrides CDP em ``pt-BR``."""
    orig_start = getattr(browser, "start", None)
    if not callable(orig_start) or getattr(browser, "_pt_br_wrapped", False):
        return browser

    async def _start_with_pt_br(*args: Any, **kwargs: Any) -> Any:
        _ensure_chromium_pt_br_preferences(getattr(browser, "user_data_dir", None))
        prev_language = os.environ.get("LANGUAGE")
        os.environ["LANGUAGE"] = "pt_BR:pt"
        try:
            env = await orig_start(*args, **kwargs)
        finally:
            if prev_language is None:
                os.environ.pop("LANGUAGE", None)
            else:
                os.environ["LANGUAGE"] = prev_language
        await asyncio.to_thread(_apply_pt_br_locale_cdp, browser)
        return env

    browser._pt_br_wrapped = True  # type: ignore[attr-defined]
    browser.start = _start_with_pt_br  # type: ignore[method-assign]
    return browser


def _create_chromium_browser(settings: Settings) -> Browser:
    """Instancia ``browser_use.Browser`` para Chromium nativo persistente ou CDP externo.

    Nota: no ``browser-use`` 1.x, ``BrowserProfile``, ``args``, ``env``, ``locale`` e
    ``ignore_default_args`` foram removidos de ``Browser(...)``; o modo
    ``'chromium'`` já inicia o binário nativamente via CDP sem ``--enable-automation``,
    e o locale ``pt-BR`` (``pt-BR,pt;q=0.9``) é aplicado em ``start()`` via
    ``Default/Preferences``, ``LANGUAGE=pt_BR:pt`` e CDP ``Emulation.*``.
    Quando ``BROWSER_CDP_URL`` está definido, conecta ao navegador já em execução
    (ex.: Electron com ``--remote-debugging-port``).
    """
    from browser_use import Browser
    from src.browser_cdp import resolve_active_cdp_url

    cdp_url = resolve_active_cdp_url(settings)
    if cdp_url:
        logger.info(
            "conectando browser-use via CDP externo",
            extra={"cdp_url": cdp_url},
        )
        return Browser(
            cdp_url=cdp_url,
            keep_alive=True,
        )

    exec_path = settings.CHROMIUM_EXECUTABLE_PATH
    executable = str(exec_path) if exec_path and exec_path.exists() else None
    browser = Browser(
        "chromium",
        executable_path=executable,
        user_data_dir=settings.CHROMIUM_USER_DATA_DIR,
        headless=False,
        keep_alive=True,
    )
    return _wrap_browser_pt_br_locale(browser)


def _create_openrouter_llm(settings: Settings) -> Any:
    """Wrapper LLM compatível com OpenRouter para ``browser-use`` 1.x.

    Quando ``BROWSER_AGENT_TEMPERATURE`` e ``BROWSER_AGENT_REASONING`` forem ``None``,
    preserva o comportamento padrão via ``browser_use.ChatOpenAI``.
    Quando algum deles estiver configurado, instancia ``pydantic_ai.models.openrouter.OpenRouterModel``
    diretamente com ``OpenRouterProvider`` (sempre direto em ``openrouter.ai``, nunca pelo
    proxy local ``127.0.0.1:8787``), replicando o ``profile`` de ``ChatOpenAI.pydantic_model()``
    e preservando prompt caching + ``OpenRouterModelSettings``.
    """
    temperature = getattr(settings, "BROWSER_AGENT_TEMPERATURE", None)
    reasoning = getattr(settings, "BROWSER_AGENT_REASONING", None)
    reasoning_mode = getattr(settings, "BROWSER_AGENT_REASONING_MODE", "effort_none")
    api_key = settings.OPENROUTER_API_KEY.get_secret_value()
    model_name = settings.BROWSER_AGENT_MODEL
    base_url = settings.OPENROUTER_BASE_URL

    if temperature is None and reasoning is None:
        from browser_use import ChatOpenAI

        return ChatOpenAI(
            model=model_name,
            base_url=base_url,
            api_key=api_key,
        )

    host = (urlsplit(base_url or "").hostname or "").strip().lower()
    if host != "openrouter.ai":
        raise ValueError(
            "OpenRouterModel nativo na etapa apply exige OPENROUTER_BASE_URL em openrouter.ai "
            f"(recebido: {base_url!r}); nunca roteie apply pelo proxy local."
        )

    from browser_use.llm import compatible_profile
    from pydantic_ai.models.openrouter import OpenRouterModel, OpenRouterModelSettings
    from pydantic_ai.providers.openrouter import OpenRouterProvider

    reasoning_cfg, _ = _build_openrouter_reasoning_config(reasoning, reasoning_mode)
    model_settings: dict[str, Any] = {}
    if temperature is not None:
        model_settings["temperature"] = float(temperature)
    if reasoning_cfg is not None:
        model_settings["openrouter_reasoning"] = reasoning_cfg

    router = OpenRouterProvider(api_key=api_key)
    profile = {**(router.model_profile(model_name) or {}), **compatible_profile()}
    return OpenRouterModel(
        model_name,
        provider=router,
        profile=cast(Any, profile),
        settings=cast(OpenRouterModelSettings, model_settings) if model_settings else None,
    )


class JobApplicator:
    """Orquestra candidaturas para vagas ``CV_READY`` com limite diário e HITL."""

    def __init__(
        self,
        settings: Settings,
        profile: CandidateProfile | None = None,
        *,
        dry_run: bool = False,
        auto_submit: bool = False,
        interactive: bool = False,
        max_steps: int = _DEFAULT_MAX_STEPS,
        browser_factory: Callable[[Settings], Browser] | None = None,
        llm_factory: Callable[[Settings], Any] | None = None,
        agent_factory: Callable[..., Any] | None = None,
        human_pause_handler: Callable[[JobPosting, str, str], bool] | None = None,
        jev_client: Any | None = None,
        jev_client_factory: Callable[[Settings], Any] | None = None,
        guard_snapshot_fn: Callable[..., Any] | None = None,
        guard_min_confidence: float = _DEFAULT_GUARD_MIN_CONFIDENCE,
    ) -> None:
        if not 0.0 <= guard_min_confidence <= 1.0:
            raise ValueError("guard_min_confidence deve estar entre 0.0 e 1.0")
        self._settings = settings
        self._profile = profile or load_candidate_profile(settings.PROFILE_PATH)
        self._dry_run = dry_run
        self._auto_submit = auto_submit
        self._interactive = interactive
        self._max_steps = max_steps
        self._browser_factory = browser_factory or _create_chromium_browser
        self._llm_factory = llm_factory or _create_openrouter_llm
        self._agent_factory = agent_factory
        self._human_pause_handler = human_pause_handler
        self._jev_client = jev_client
        self._jev_client_factory = jev_client_factory
        self._guard_snapshot_fn = guard_snapshot_fn
        self._guard_min_confidence = guard_min_confidence
        self.last_run_telemetry: dict[str, Any] | None = None

    async def apply_job(
        self,
        job: JobPosting,
        repository: JobRepository,
        *,
        browser: Any = None,
        browser_provider: Callable[[], Any] | None = None,
        jev_client_provider: Callable[[], Any] | None = None,
    ) -> JobStatus:
        """Executa (ou simula em ``dry_run``) a candidatura de uma vaga ``CV_READY``."""
        self.last_run_telemetry = None
        validated_pdf = _validate_pdf_file(job.pdf_path)
        job_with_abs_pdf = job.model_copy(update={"pdf_path": validated_pdf})
        saved_answers = repository.list_answered_questions(limit=20)
        prompt = build_application_prompt(
            job_with_abs_pdf,
            self._profile,
            auto_submit=self._auto_submit,
            usd_brl_fallback_rate=getattr(self._settings, "USD_BRL_FALLBACK_RATE", 5.5),
            saved_answers=saved_answers,
        )

        if self._dry_run:
            logger.info(
                "dry-run: plano de candidatura pronto (sem navegador ou chamada LLM)",
                extra={
                    "job_id": job.id,
                    "title": job.title,
                    "company": job.company,
                    "canonical_url": job.canonical_url,
                    "pdf_path": str(validated_pdf),
                    "pdf_bytes": validated_pdf.stat().st_size,
                    "auto_submit": self._auto_submit,
                    "prompt_chars": len(prompt),
                },
            )
            return job.status

        from browser_use import ActionResult, Tools
        attach_session_file_handler("browser_use")

        owns_browser = browser is None and browser_provider is None
        if browser is None:
            browser = (
                browser_provider()
                if browser_provider is not None
                else self._browser_factory(self._settings)
            )

        hitl_state: dict[str, Any] = {
            "triggered": False,
            "reason": None,
            "current_url": None,
        }
        expired_state: dict[str, Any] = {
            "triggered": False,
            "reason": None,
        }
        already_applied_state: dict[str, Any] = {
            "triggered": False,
            "reason": None,
            "current_url": None,
            "is_fresh_submission": False,
        }
        form_state: dict[str, Any] = {
            "form_interacted": False,
            "current_url": job.canonical_url,
            "last_state_text": "",
            "elements_by_id": {},
            "gupy_personalize_visible": False,
            "gupy_personalized": False,
        }
        preserve_hitl_tabs = False
        captured_post_catalog: dict[str, Any] | None = None
        agent: Any = None
        agent_task: asyncio.Task[Any] | None = None
        result: Any = None
        main_loop = asyncio.get_running_loop()
        main_thread_id = threading.get_ident()

        def _run_db_sync(fn: Callable[[], Any]) -> Any:
            if threading.get_ident() == main_thread_id:
                return fn()
            fut: concurrent.futures.Future[Any] = concurrent.futures.Future()

            def _exec() -> None:
                try:
                    fut.set_result(fn())
                except BaseException as exc:
                    fut.set_exception(exc)

            main_loop.call_soon_threadsafe(_exec)
            return fut.result(timeout=10.0)

        def _trigger_hitl(
            reason: str,
            current_url: str,
            unanswered_questions: list[str] | None = None,
        ) -> None:
            effective_url = (current_url or "").strip() or job.canonical_url
            hitl_state["triggered"] = True
            hitl_state["reason"] = reason
            hitl_state["current_url"] = effective_url
            questions_to_record = [
                str(q).strip()
                for q in (unanswered_questions or [])
                if isinstance(q, str) and q.strip()
            ]

            def _persist_and_cancel_on_main_loop() -> None:
                # pydantic_ai/browser-use pode executar tools síncronas em thread separada;
                # sqlite3.Connection pertence à thread do event loop principal.
                for q_text in questions_to_record:
                    try:
                        repository.record_form_question(
                            q_text,
                            job_id=job.id,
                            company=job.company,
                        )
                    except Exception as exc:
                        logger.debug(
                            "ignorado erro ao salvar pergunta em HITL",
                            extra={"job_id": job.id, "error": str(exc)},
                        )
                repository.mark_hitl_pending(job.id, reason, effective_url)
                if agent_task is not None and not agent_task.done():
                    agent_task.cancel()

            main_loop.call_soon_threadsafe(_persist_and_cancel_on_main_loop)
            logger.warning(
                "HITL acionado pelo agente de candidatura",
                extra={
                    "job_id": job.id,
                    "title": job.title,
                    "reason": reason,
                    "current_url": effective_url,
                    "recorded_questions_count": len(questions_to_record),
                },
            )

        try:
            guard_status, guard_navigated = await self._run_browser_guardrail(
                job=job_with_abs_pdf,
                repository=repository,
                browser=browser,
                owns_browser=owns_browser,
                jev_client_provider=jev_client_provider,
            )
            if guard_status is not None:
                if guard_status == JobStatus.HITL_PENDING:
                    preserve_hitl_tabs = True
                return guard_status

            llm = self._llm_factory(self._settings)
            tools = Tools()

            @tools.action(
                "Marca a vaga como já candidatada anteriormente no site (status APPLIED sem "
                "consumir cota diária) quando a página exibir 'Você se candidatou', "
                "'Você já se candidatou', 'Candidatou-se' ou 'Already applied'. NUNCA usar "
                "mark_job_expired nesses casos."
            )
            def mark_already_applied(reason: str, current_url: str = "") -> Any:
                effective_url = (current_url or "").strip() or job.canonical_url
                is_fresh = bool(form_state.get("form_interacted")) and is_fresh_submission_signal(
                    reason,
                    str(form_state.get("last_state_text") or ""),
                )
                already_applied_state["triggered"] = True
                already_applied_state["reason"] = reason
                already_applied_state["current_url"] = effective_url
                already_applied_state["is_fresh_submission"] = is_fresh

                def _mark_already_applied_and_cancel_on_main_loop() -> None:
                    if is_fresh:
                        repository.mark_applied(job.id)
                    else:
                        repository.mark_already_applied(job.id, reason, effective_url)
                    if agent_task is not None and not agent_task.done():
                        agent_task.cancel()

                main_loop.call_soon_threadsafe(_mark_already_applied_and_cancel_on_main_loop)
                if is_fresh:
                    logger.info(
                        "candidatura recém-enviada detectada via mark_already_applied após interação com formulário; registrando applied_at",
                        extra={
                            "job_id": job.id,
                            "title": job.title,
                            "reason": reason,
                            "current_url": effective_url,
                        },
                    )
                    return ActionResult(
                        extracted_content=(
                            f"Vaga marcada como APPLIED com data de envio registrada ({reason})."
                        )
                    )
                logger.info(
                    "vaga já candidatada anteriormente detectada durante candidatura",
                    extra={
                        "job_id": job.id,
                        "title": job.title,
                        "reason": reason,
                        "current_url": effective_url,
                    },
                )
                return ActionResult(
                    extracted_content=(
                        f"Vaga marcada como APPLIED sem consumir cota diária ({reason})."
                    )
                )

            @tools.action(
                "Marca a vaga como EXPIRED no SQLite quando a página informar explicitamente "
                "que a vaga expirou ou foi encerrada (nunca usar em CAPTCHA/Cloudflare/login "
                "nem quando a página informar que você já se candidatou)."
            )
            def mark_job_expired(reason: str, current_url: str) -> Any:
                expired_state["triggered"] = True
                expired_state["reason"] = reason

                def _mark_expired_and_cancel_on_main_loop() -> None:
                    repository.update_status(
                        job.id,
                        JobStatus.EXPIRED,
                        error=f"expired: {reason}"[:500],
                    )
                    if agent_task is not None and not agent_task.done():
                        agent_task.cancel()

                main_loop.call_soon_threadsafe(_mark_expired_and_cancel_on_main_loop)
                logger.info(
                    "vaga encerrada/expirada detectada durante candidatura",
                    extra={"job_id": job.id, "title": job.title, "reason": reason, "current_url": current_url},
                )
                return ActionResult(
                    extracted_content=f"Vaga marcada como EXPIRED ({reason})."
                )

            @tools.action(
                "Registra uma pergunta aberta/dissertativa encontrada no formulário no banco SQLite "
                "(form_questions). Se o candidato já respondeu essa pergunta antes, devolve a resposta "
                "aprovada imediatamente para preenchimento; caso contrário, salva como PENDING e "
                "incrementa o contador de recorrência."
            )
            def record_open_question(
                question: str,
                category: str = "",
                language: str = "",
            ) -> Any:
                cleaned_q = (question or "").strip()
                if not cleaned_q:
                    return ActionResult(extracted_content="Pergunta vazia ignorada.")
                try:
                    record = _run_db_sync(
                        lambda: repository.record_form_question(
                            cleaned_q,
                            category=category.strip() or None,
                            language=language.strip() or None,
                            job_id=job.id,
                            company=job.company,
                        )
                    )
                except Exception as exc:
                    logger.warning(
                        "falha ao registrar pergunta aberta",
                        extra={"job_id": job.id, "error": str(exc)},
                    )
                    return ActionResult(
                        extracted_content=f"Não foi possível registrar a pergunta: {exc}"
                    )

                logger.info(
                    "pergunta aberta registrada pelo agente",
                    extra={
                        "job_id": job.id,
                        "question_id": record["id"],
                        "status": record["status"],
                        "times_seen": record["times_seen"],
                    },
                )
                if record["status"] == "ANSWERED" and record.get("answer"):
                    return ActionResult(
                        extracted_content=(
                            f"RESPOSTA APROVADA ENCONTRADA (vista {record['times_seen']}x): "
                            f"{record['answer']}\n"
                            "Você pode usar ou adaptar esta resposta veridicamente no formulário."
                        )
                    )
                return ActionResult(
                    extracted_content=(
                        f"Pergunta salva como {record['status']} (vista {record['times_seen']}x). "
                        "Ainda não há resposta aprovada pelo candidato."
                    )
                )

            @tools.action(
                "Busca respostas já aprovadas pelo candidato no banco SQLite (FTS5) para "
                "perguntas abertas semelhantes às do formulário atual."
            )
            def search_saved_answers(query: str, limit: int = 5) -> Any:
                cleaned_query = (query or "").strip()
                try:
                    matches = _run_db_sync(
                        lambda: repository.search_answered_questions(
                            cleaned_query,
                            limit=max(1, min(int(limit), 10)),
                        )
                    )
                except Exception as exc:
                    return ActionResult(
                        extracted_content=f"Erro ao buscar respostas salvas: {exc}"
                    )
                if not matches:
                    return ActionResult(
                        extracted_content=(
                            "Nenhuma resposta aprovada encontrada para essa busca. "
                            "Registre a pergunta com record_open_question ou passe-a em "
                            "request_human_review(..., unanswered_questions=[...])."
                        )
                    )
                lines = ["Respostas aprovadas encontradas:"]
                for item in matches:
                    lines.append(
                        f"- Pergunta: {item['question_text']}\n"
                        f"  Resposta: {item['answer']}"
                    )
                return ActionResult(extracted_content="\n".join(lines))

            @tools.action(
                "Aciona revisão humana obrigatória (HITL), registra HITL_PENDING no SQLite "
                "e encerra o agente mantendo o navegador aberto para intervenção manual. "
                "Opcionalmente recebe `unanswered_questions` (lista de perguntas abertas inéditas "
                "do formulário) para salvá-las como PENDING em uma única chamada."
            )
            def request_human_review(
                reason: str,
                current_url: str,
                unanswered_questions: list[str] | None = None,
            ) -> Any:
                if (
                    self._interactive or self._human_pause_handler is not None
                ) and is_interactive_blocker_reason(reason):
                    pause_fn = self._human_pause_handler or _prompt_terminal_human_resolution
                    logger.warning(
                        "bloqueio interativo detectado; aguardando confirmação humana",
                        extra={
                            "job_id": job.id,
                            "title": job.title,
                            "reason": reason,
                            "current_url": current_url,
                        },
                    )
                    resolved = bool(pause_fn(job, reason, current_url))

                    if resolved:
                        logger.info(
                            "usuário confirmou resolução manual de CAPTCHA/login; retomando agente",
                            extra={"job_id": job.id, "title": job.title, "current_url": current_url},
                        )
                        return ActionResult(
                            extracted_content=(
                                "O usuário confirmou que resolveu o CAPTCHA/login manualmente no navegador. "
                                "Inspecione ou recarregue a página atual e continue o preenchimento da "
                                "candidatura normalmente."
                            )
                        )

                _trigger_hitl(reason, current_url, unanswered_questions=unanswered_questions)
                return ActionResult(
                    extracted_content=(
                        f"HITL_PENDING gravado para {current_url}. "
                        "Agente encerrado para revisão manual."
                    )
                )

            agent_prompt = prompt
            if guard_navigated:
                agent_prompt = (
                    f"{prompt}\n\n"
                    "[OBSERVAÇÃO DA SESSÃO]: A aba atual do navegador já foi pré-aberta na vaga "
                    "pelo guardrail inicial; verifique `current_tab()` / `bu.state(max=3000)` "
                    "antes de chamar `new_tab(...)` para não duplicar abas ou perder login/CAPTCHA "
                    "recém-resolvido."
                )

            agent = self._build_agent(
                task=agent_prompt,
                llm=llm,
                browser=browser,
                tools=tools,
            )
            with contextlib.suppress(Exception):
                agent._form_state = form_state
            _install_live_history_tracker(
                agent,
                job_id=job.id,
                model_name=getattr(self._settings, "BROWSER_AGENT_MODEL", None),
                repository=repository,
                run_db_sync=_run_db_sync,
                form_state=form_state,
            )
            if not self._auto_submit:
                submit_guard = SubmitGuardCapability(
                    auto_submit=False,
                    on_submit_blocked=_trigger_hitl,
                    job_url=job.canonical_url,
                    form_state=form_state,
                )
                _attach_agent_capability(agent, submit_guard)
                with contextlib.suppress(Exception):
                    agent._submit_guard = submit_guard
            await asyncio.to_thread(_apply_pt_br_locale_cdp, browser)

            logger.debug(
                "apply: iniciando agente",
                extra={
                    "job_id": job.id,
                    "title": job.title,
                    "company": job.company,
                    "model": getattr(self._settings, "BROWSER_AGENT_MODEL", None),
                    "mode": getattr(self._settings, "BROWSER_AGENT_MODE", "ultrafast"),
                    "auto_submit": self._auto_submit,
                    "max_steps": self._max_steps,
                    "guard_navigated": guard_navigated,
                    "prompt_chars": len(agent_prompt),
                },
            )
            agent_task = asyncio.create_task(agent.run(max_steps=self._max_steps))
            try:
                result = await agent_task
            except asyncio.CancelledError:
                if agent_task is not None and not agent_task.done():
                    agent_task.cancel()
                    with contextlib.suppress(BaseException):
                        await agent_task
                if (
                    not hitl_state["triggered"]
                    and not expired_state["triggered"]
                    and not already_applied_state["triggered"]
                ):
                    if owns_browser:
                        await self._safe_stop_browser(browser)
                    raise
            except BaseException:
                if agent_task is not None and not agent_task.done():
                    agent_task.cancel()
                    with contextlib.suppress(BaseException):
                        await agent_task
                if owns_browser:
                    await self._safe_stop_browser(browser)
                raise
            finally:
                # Em Browser(keep_alive=True), Agent.run() deixa o subprocesso REPL (e o thread
                # daemon AxHelpers._watch drenando BU_NAME) vivos; fechar o REPL aqui evita
                # múltiplos agentes competindo pelo mesmo buffer de eventos na próxima vaga.
                await self._close_agent_repl(agent, browser)

            if already_applied_state["triggered"]:
                if already_applied_state.get("is_fresh_submission"):
                    repository.mark_applied(job.id)
                else:
                    repository.mark_already_applied(
                        job.id,
                        str(already_applied_state["reason"] or "Candidatura já realizada anteriormente"),
                        str(already_applied_state["current_url"] or job.canonical_url),
                    )
                if owns_browser:
                    await self._safe_stop_browser(browser)
                return JobStatus.APPLIED

            if expired_state["triggered"]:
                repository.update_status(
                    job.id,
                    JobStatus.EXPIRED,
                    error=f"expired: {expired_state['reason'] or 'Vaga encerrada'}"[:500],
                )
                if owns_browser:
                    await self._safe_stop_browser(browser)
                return JobStatus.EXPIRED

            if hitl_state["triggered"]:
                status, captured_post_catalog = await self._resolve_hitl_or_manual_submission(
                    job=job,
                    repository=repository,
                    browser=browser,
                    owns_browser=owns_browser,
                    reason=str(hitl_state["reason"] or "Revisão humana solicitada"),
                    hitl_url=str(hitl_state["current_url"] or job.canonical_url),
                )
                preserve_hitl_tabs = status == JobStatus.HITL_PENDING
                return status

            err_msg = self._extract_agent_error(result)
            agent_status = getattr(result, "status", None)
            if result is None or err_msg or agent_status in {"error", "timeout"}:
                if owns_browser:
                    await self._safe_stop_browser(browser)
                raise ApplicationError(
                    err_msg or f"agente encerrou com falha (status={agent_status})"
                )

            if self._auto_submit and self._is_agent_completed(result):
                final_text = str(getattr(result, "text", None) or "").strip()
                post_catalog = await self._capture_page_catalog(browser, job.canonical_url)
                captured_post_catalog = post_catalog
                confirm_marker = detect_submission_confirmation(post_catalog)
                has_dom_text = bool(str((post_catalog or {}).get("visible_text") or "").strip())
                unsubmitted_text = _looks_like_unsubmitted_or_hitl_text(final_text)

                if unsubmitted_text or (has_dom_text and confirm_marker is None):
                    if unsubmitted_text and final_text:
                        fallback_reason = final_text[:450]
                    else:
                        page_url = (post_catalog or {}).get("url") or job.canonical_url
                        fallback_reason = (
                            "Agente encerrou em auto_submit=True sem confirmação de envio na página "
                            f"(URL: {page_url}); revise manualmente."
                        )
                        if final_text:
                            fallback_reason = f"{fallback_reason} Resumo: {final_text[:280]}"
                    hitl_url = (
                        str((post_catalog or {}).get("url") or "").strip()
                        or str(form_state.get("current_url") or "").strip()
                        or job.canonical_url
                    )
                    repository.mark_hitl_pending(job.id, fallback_reason, hitl_url)
                    logger.warning(
                        "bloqueado falso APPLIED: agente encerrou sem confirmação de envio; marcado como HITL_PENDING",
                        extra={
                            "job_id": job.id,
                            "title": job.title,
                            "company": job.company,
                            "unsubmitted_text": unsubmitted_text,
                            "url": hitl_url,
                        },
                    )
                    preserve_hitl_tabs = True
                    return JobStatus.HITL_PENDING

                repository.mark_applied(job.id)
                if owns_browser:
                    await self._safe_stop_browser(browser)
                logger.info(
                    "candidatura enviada e marcada como APPLIED",
                    extra={
                        "job_id": job.id,
                        "title": job.title,
                        "company": job.company,
                        "confirm_marker": confirm_marker,
                    },
                )
                return JobStatus.APPLIED

            if not self._auto_submit:
                status, captured_post_catalog = await self._resolve_hitl_or_manual_submission(
                    job=job,
                    repository=repository,
                    browser=browser,
                    owns_browser=owns_browser,
                    reason="Execução encerrada sem envio automático (auto_submit=False); revise manualmente.",
                    hitl_url=job.canonical_url,
                )
                preserve_hitl_tabs = status == JobStatus.HITL_PENDING
                return status

            if owns_browser:
                await self._safe_stop_browser(browser)
            raise ApplicationError("agente encerrou sem concluir a candidatura")
        finally:
            if agent is not None:
                history_payload: dict[str, Any] | None = None
                post_catalog: dict[str, Any] | None = captured_post_catalog
                active_session = get_active_session()
                if active_session is not None and post_catalog is None:
                    post_catalog = await self._capture_page_catalog(browser, job.canonical_url)

                rec = getattr(getattr(agent, "_reports", None), "rec", None)
                form_url = form_state.get("current_url")
                observed_form_url = (
                    form_url if isinstance(form_url, str) and form_url != job.canonical_url else None
                )
                final_ats_host = _extract_final_ats_host(
                    (post_catalog or {}).get("url") if isinstance(post_catalog, dict) else None,
                    hitl_state.get("current_url"),
                    already_applied_state.get("current_url"),
                    observed_form_url,
                    recorder=rec,
                ) or _extract_final_ats_host(job.canonical_url)

                if active_session is not None:
                    history_payload = _serialize_agent_history(
                        result,
                        agent,
                        final_ats_host=final_ats_host,
                        settings=self._settings,
                    )
                    self.last_run_telemetry = dict(history_payload.get("telemetry") or {})
                    transcript_path = save_session_artifact(
                        f"{job.id[:12]}_transcript.json",
                        {
                            "job_id": job.id,
                            "title": job.title,
                            "company": job.company,
                            "canonical_url": job.canonical_url,
                            "model": getattr(self._settings, "BROWSER_AGENT_MODEL", None),
                            "mode": getattr(self._settings, "BROWSER_AGENT_MODE", "ultrafast"),
                            "hitl_state": hitl_state,
                            "expired_state": expired_state,
                            "already_applied_state": already_applied_state,
                            "form_interacted": bool(form_state.get("form_interacted")),
                            **history_payload,
                        },
                    )
                    post_page_path: Path | None = None
                    if post_catalog is not None:
                        post_url = str(post_catalog.get("url") or job.canonical_url)
                        post_page_path = save_session_artifact(
                            f"{job.id[:12]}_post_{_host_slug(post_url)}.json",
                            {
                                "job_id": job.id,
                                "canonical_url": job.canonical_url,
                                "final_ats_host": final_ats_host,
                                **post_catalog,
                            },
                        )
                    run_tel = history_payload.get("telemetry") or {}
                    logger.debug(
                        "apply: resumo da execução do agente",
                        extra={
                            "job_id": job.id,
                            "model": getattr(self._settings, "BROWSER_AGENT_MODEL", None),
                            "agent_status": history_payload.get("status"),
                            "steps": history_payload.get("steps"),
                            "duration_s": history_payload.get("duration_s"),
                            "usage": history_payload.get("usage"),
                            "cost_usd": history_payload.get("cost_usd"),
                            "openrouter_cost_usd": run_tel.get("openrouter_cost_usd"),
                            "downstream_provider": run_tel.get("downstream_provider"),
                            "final_ats_host": run_tel.get("final_ats_host"),
                            "screenshot_calls": run_tel.get("screenshot_calls"),
                            "repl_errors": run_tel.get("repl_errors"),
                            "cache_read": run_tel.get("cache_read"),
                            "cache_write": run_tel.get("cache_write"),
                            "reasoning_tokens": run_tel.get("reasoning_tokens"),
                            "reasoning_mode_effective": run_tel.get("reasoning_mode_effective"),
                            "transcript_file": str(transcript_path) if transcript_path else None,
                            "post_page_file": str(post_page_path) if post_page_path else None,
                        },
                    )
                else:
                    history_payload = _serialize_agent_history(
                        result,
                        agent,
                        final_ats_host=final_ats_host,
                        settings=self._settings,
                    )
                    self.last_run_telemetry = dict(history_payload.get("telemetry") or {})
                step_costs = list(getattr(agent, "_step_costs", None) or ())
                if not step_costs and hasattr(repository, "record_llm_usage"):
                    if history_payload is None:
                        history_payload = _serialize_agent_history(
                            result,
                            agent,
                            final_ats_host=final_ats_host,
                            settings=self._settings,
                        )
                    summary_cost = _parse_float_cost(history_payload.get("cost_usd"))
                    if summary_cost is not None:
                        usage_dict = history_payload.get("usage") or {}
                        session_id = (
                            active_session.session_id if active_session is not None else None
                        )
                        try:
                            repository.record_llm_usage(
                                session_id=session_id,
                                stage="apply",
                                event_name="apply: resumo da execução do agente",
                                job_id=job.id,
                                model=getattr(self._settings, "BROWSER_AGENT_MODEL", None),
                                provider=None,
                                input_tokens=usage_dict.get("input") or usage_dict.get("input_tokens"),
                                output_tokens=usage_dict.get("output") or usage_dict.get("output_tokens"),
                                cached_tokens=usage_dict.get("cache_read") or usage_dict.get("cached_tokens"),
                                cost_usd=summary_cost,
                                source_key=f"apply:{session_id or 'nosession'}:{job.id}:summary",
                            )
                        except Exception:
                            logger.debug(
                                "falha não-crítica ao registrar custo resumo no repositório",
                                exc_info=True,
                            )
            if not owns_browser:
                await self._reset_shared_browser_between_jobs(
                    browser,
                    preserve_tabs=preserve_hitl_tabs,
                )

    def _create_jev_client(self) -> Any:
        if self._jev_client_factory is not None:
            return self._jev_client_factory(self._settings)
        from src.llm import JevClient

        return JevClient(self._settings)

    async def _capture_guard_snapshot(
        self,
        browser: Any,
        job: JobPosting,
        *,
        navigate: bool = True,
    ) -> dict[str, Any] | None:
        if self._guard_snapshot_fn is not None:
            try:
                try:
                    res = self._guard_snapshot_fn(browser, job, navigate=navigate)
                except TypeError:
                    res = self._guard_snapshot_fn(browser, job)
                return await res if inspect.isawaitable(res) else res
            except Exception:
                logger.warning(
                    "guardrail Jev: falha ao capturar snapshot customizado; seguindo fail-open",
                    exc_info=True,
                )
                return None

        start_fn = getattr(browser, "start", None)
        if not callable(start_fn):
            return None
        try:
            start_res = start_fn()
            if inspect.isawaitable(start_res):
                await start_res
        except Exception:
            logger.warning(
                "guardrail Jev: falha ao iniciar browser compartilhado; seguindo fail-open",
                exc_info=True,
            )
            return None

        daemon_name = getattr(browser, "name", None)
        browser_env = getattr(browser, "_env", None)
        if not isinstance(daemon_name, str) or not daemon_name or browser_env is None:
            return None

        target_url = job.canonical_url

        def _probe_sync() -> dict[str, Any] | None:
            from browser_use.browser.browser import _daemon_cdp, _daemon_request

            if navigate:
                cur = _daemon_request(daemon_name, {"meta": "current_tab"}, timeout=3.0)
                cur_url = str(cur.get("url") or "")
                is_blank = (
                    cur_url in ("", "about:blank", "data:text/html,")
                    or cur_url.startswith(
                        ("about:blank#", "chrome://newtab", "chrome://new-tab-page")
                    )
                )
                if not is_blank:
                    created = _daemon_cdp(
                        daemon_name,
                        "Target.createTarget",
                        url="about:blank",
                        background=False,
                    )
                    new_tid = created.get("targetId")
                    if new_tid:
                        sid = _daemon_cdp(
                            daemon_name,
                            "Target.attachToTarget",
                            targetId=new_tid,
                            flatten=True,
                        ).get("sessionId")
                        if sid:
                            _daemon_request(
                                daemon_name,
                                {
                                    "meta": "set_session",
                                    "session_id": sid,
                                    "target_id": new_tid,
                                },
                                timeout=5.0,
                            )
                _daemon_cdp(daemon_name, "Page.navigate", url=target_url)

            deadline = time.monotonic() + 6.0
            complete_since: float | None = None
            probe_data: dict[str, Any] | None = None
            pending_dialog: dict[str, Any] | None = None

            while time.monotonic() < deadline:
                with contextlib.suppress(Exception):
                    pending_dialog = _daemon_request(
                        daemon_name, {"meta": "pending_dialog"}, timeout=2.0
                    ).get("dialog")
                if pending_dialog:
                    break
                try:
                    eval_res = _daemon_cdp(
                        daemon_name,
                        "Runtime.evaluate",
                        expression=_GUARD_PROBE_JS,
                        returnByValue=True,
                    )
                    raw_val = (eval_res.get("result") or {}).get("value")
                    if isinstance(raw_val, str) and raw_val:
                        parsed = json.loads(raw_val)
                        if isinstance(parsed, dict):
                            probe_data = parsed
                            ready = str(parsed.get("ready") or "")
                            text = str(parsed.get("text") or "")
                            if ready == "complete":
                                if complete_since is None:
                                    complete_since = time.monotonic()
                                if len(text) >= 40 or (time.monotonic() - complete_since) >= 1.5:
                                    break
                except Exception:
                    pass
                time.sleep(0.3)

            if not probe_data and not pending_dialog:
                return None

            screenshot_bytes: bytes | None = None
            if not pending_dialog:
                shot_error: str | None = None
                visibility_state: str | None = None
                shot_fn = getattr(browser, "_screenshot", None)
                if callable(shot_fn):
                    try:
                        raw_shot = shot_fn(5.0)
                        if isinstance(raw_shot, (bytes, bytearray)) and raw_shot:
                            screenshot_bytes = bytes(raw_shot)
                    except Exception as exc:
                        shot_error = f"_screenshot: {exc}"

                if screenshot_bytes is None:
                    with contextlib.suppress(Exception):
                        vis_res = _daemon_request(
                            daemon_name,
                            {
                                "method": "Runtime.evaluate",
                                "params": {
                                    "expression": "document.visibilityState",
                                    "returnByValue": True,
                                },
                                "session_id": None,
                            },
                            timeout=2.0,
                        )
                        visibility_state = str(
                            ((vis_res.get("result") or {}).get("result") or {}).get("value")
                            or ""
                        ) or None
                    try:
                        cap_res = _daemon_request(
                            daemon_name,
                            {
                                "method": "Page.captureScreenshot",
                                "params": {"format": "jpeg", "quality": 70},
                                "session_id": None,
                            },
                            timeout=3.0,
                        )
                        b64_data = (cap_res.get("result") or {}).get("data")
                        if isinstance(b64_data, str) and b64_data:
                            screenshot_bytes = base64.b64decode(b64_data)
                        elif cap_res.get("error"):
                            shot_error = f"Page.captureScreenshot: {cap_res.get('error')}"
                    except Exception as exc:
                        shot_error = f"Page.captureScreenshot: {exc}"

                if screenshot_bytes is None:
                    logger.debug(
                        "guardrail Jev: screenshot indisponível; seguindo somente com texto",
                        extra={
                            "job_id": job.id,
                            "url": str((probe_data or {}).get("url") or target_url),
                            "visibility_state": visibility_state,
                            "error": shot_error,
                        },
                    )

            cur_tab: dict[str, Any] = {}
            with contextlib.suppress(Exception):
                cur_tab = _daemon_request(daemon_name, {"meta": "current_tab"}, timeout=2.0)

            return {
                "url": str((probe_data or {}).get("url") or cur_tab.get("url") or target_url),
                "title": str((probe_data or {}).get("title") or cur_tab.get("title") or ""),
                "visible_text": str((probe_data or {}).get("text") or ""),
                "dialog": pending_dialog,
                "screenshot": screenshot_bytes,
            }

        try:
            return await asyncio.to_thread(_probe_sync)
        except Exception:
            logger.warning(
                "guardrail Jev: falha ao inspecionar página no browser; seguindo fail-open",
                exc_info=True,
            )
            return None

    async def _classify_guard_snapshot(
        self,
        jev_client: Any,
        job: JobPosting,
        snapshot: dict[str, Any],
    ) -> Any | None:
        dialog_info = snapshot.get("dialog")
        dialog_line = f"\nDialog Open: {json.dumps(dialog_info, ensure_ascii=False)}" if dialog_info else ""
        state_text = (
            f"Job Title: {job.title or ''}\n"
            f"Company: {job.company or ''}\n"
            f"Platform: {job.source_platform.value}\n"
            f"Target URL: {job.canonical_url}\n"
            f"Current URL: {snapshot.get('url') or job.canonical_url}\n"
            f"Page Title: {snapshot.get('title') or ''}"
            f"{dialog_line}\n"
            f"Visible Text:\n{str(snapshot.get('visible_text') or '')[:3500]}"
        )
        try:
            return await jev_client.choice(
                state_text,
                _BROWSER_GUARD_OPTIONS,
                _BROWSER_GUARD_QUERY,
                image_b64=snapshot.get("screenshot"),
            )
        except Exception as exc:
            logger.warning(
                "guardrail Jev falhou (fail-open para o agente principal)",
                extra={"job_id": job.id, "error": str(exc)[:300]},
            )
            return None

    async def _run_browser_guardrail(
        self,
        *,
        job: JobPosting,
        repository: JobRepository,
        browser: Any,
        owns_browser: bool,
        jev_client_provider: Callable[[], Any] | None = None,
    ) -> tuple[JobStatus | None, bool]:
        if not getattr(self._settings, "JEV_ENABLED", False) or not getattr(
            self._settings, "JEV_BROWSER_GUARD_ENABLED", False
        ):
            return None, False

        snapshot = await self._capture_guard_snapshot(browser, job, navigate=True)
        if snapshot is None:
            return None, False

        navigated = self._guard_snapshot_fn is None
        local_client: Any = None
        owns_local_client = False
        try:
            if jev_client_provider is not None:
                client = jev_client_provider()
            elif self._jev_client is not None:
                client = self._jev_client
            else:
                local_client = self._create_jev_client()
                owns_local_client = True
                client = local_client
        except Exception as exc:
            logger.warning(
                "guardrail Jev: falha ao inicializar JevClient (fail-open)",
                extra={"job_id": job.id, "error": str(exc)[:300]},
            )
            return None, navigated

        try:
            choice_res = await self._classify_guard_snapshot(client, job, snapshot)
            if choice_res is None:
                return None, navigated

            label = str(getattr(choice_res, "choice", "") or "").strip()
            confidence = float(getattr(choice_res, "confidence", 0.0) or 0.0)
            probabilities = getattr(choice_res, "probabilities", None)
            current_url = str(snapshot.get("url") or job.canonical_url)

            guard_page_path: Path | None = None
            if get_active_session() is not None:
                guard_page_path = save_session_artifact(
                    f"{job.id[:12]}_guard_{_host_slug(current_url)}.json",
                    {
                        "job_id": job.id,
                        "canonical_url": job.canonical_url,
                        "current_url": current_url,
                        "title": snapshot.get("title"),
                        "dialog": snapshot.get("dialog"),
                        "visible_text": snapshot.get("visible_text"),
                        "guard_choice": label,
                        "guard_confidence": confidence,
                        "guard_probabilities": probabilities,
                    },
                )

            logger.debug(
                "guardrail Jev decisão",
                extra={
                    "job_id": job.id,
                    "url": current_url,
                    "page_title": snapshot.get("title"),
                    "choice": label,
                    "confidence": confidence,
                    "probabilities": probabilities,
                    "guard_page_file": str(guard_page_path) if guard_page_path else None,
                },
            )

            if confidence < self._guard_min_confidence:
                logger.info(
                    "guardrail Jev abaixo do limiar de confiança; prosseguindo fail-open",
                    extra={
                        "job_id": job.id,
                        "choice": label,
                        "confidence": confidence,
                        "min_confidence": self._guard_min_confidence,
                    },
                )
                return None, navigated

            async def _handle_terminal_choice(chosen: str, url: str, conf: float) -> JobStatus | None:
                if chosen == "expired":
                    reason = f"Vaga encerrada/expirada detectada pelo guardrail Jev (conf={conf:.2f})"
                    repository.update_status(
                        job.id,
                        JobStatus.EXPIRED,
                        error=f"expired: {reason}"[:500],
                    )
                    if owns_browser:
                        await self._safe_stop_browser(browser)
                    logger.info(
                        "guardrail Jev interceptou vaga EXPIRED",
                        extra={"job_id": job.id, "confidence": conf, "url": url},
                    )
                    return JobStatus.EXPIRED

                if chosen == "already_applied":
                    reason = (
                        f"Candidatura já realizada detectada pelo guardrail Jev (conf={conf:.2f})"
                    )
                    repository.mark_already_applied(job.id, reason, url)
                    if owns_browser:
                        await self._safe_stop_browser(browser)
                    logger.info(
                        "guardrail Jev interceptou vaga já candidatada (APPLIED sem cota)",
                        extra={"job_id": job.id, "confidence": conf, "url": url},
                    )
                    return JobStatus.APPLIED
                return None

            terminal = await _handle_terminal_choice(label, current_url, confidence)
            if terminal is not None:
                return terminal, navigated

            if label in {"captcha_cloudflare", "login_required"}:
                reason = f"Bloqueio '{label}' detectado pelo guardrail Jev (conf={confidence:.2f})"
                if self._interactive or self._human_pause_handler is not None:
                    pause_fn = self._human_pause_handler or _prompt_terminal_human_resolution
                    logger.warning(
                        "guardrail Jev detectou bloqueio interativo; aguardando resolução humana",
                        extra={"job_id": job.id, "choice": label, "confidence": confidence, "url": current_url},
                    )
                    resolved = bool(pause_fn(job, reason, current_url))
                    if resolved:
                        refreshed = await self._capture_guard_snapshot(
                            browser, job, navigate=False
                        )
                        if refreshed is not None:
                            refreshed_res = await self._classify_guard_snapshot(
                                client, job, refreshed
                            )
                            if refreshed_res is not None:
                                ref_label = str(getattr(refreshed_res, "choice", "") or "").strip()
                                ref_conf = float(getattr(refreshed_res, "confidence", 0.0) or 0.0)
                                ref_url = str(refreshed.get("url") or current_url)
                                if ref_conf >= self._guard_min_confidence:
                                    ref_terminal = await _handle_terminal_choice(
                                        ref_label, ref_url, ref_conf
                                    )
                                    if ref_terminal is not None:
                                        return ref_terminal, navigated
                        return None, navigated

                repository.mark_hitl_pending(job.id, reason, current_url)
                logger.warning(
                    "guardrail Jev encaminhou vaga para HITL_PENDING sem gastar passos do agente",
                    extra={"job_id": job.id, "choice": label, "confidence": confidence, "url": current_url},
                )
                return JobStatus.HITL_PENDING, navigated

            return None, navigated
        finally:
            if owns_local_client and local_client is not None:
                aclose_fn = getattr(local_client, "aclose", None)
                if callable(aclose_fn):
                    with contextlib.suppress(Exception):
                        res = aclose_fn()
                        if asyncio.iscoroutine(res):
                            await res

    def _build_agent(
        self,
        *,
        task: str,
        llm: Any,
        browser: Any,
        tools: Any,
    ) -> Any:
        from browser_use import Agent
        attach_session_file_handler("browser_use")

        factory = self._agent_factory if self._agent_factory is not None else Agent
        kwargs: dict[str, Any] = {
            "task": task,
            "llm": llm,
            "browser": browser,
            "tools": tools,
            "judge": False,
        }
        browser_mode = getattr(self._settings, "BROWSER_AGENT_MODE", None) or "ultrafast"
        optional: dict[str, Any] = {
            "mode": browser_mode,
            "extend_system_message": _ULTRAFAST_SYSTEM_EXTENSION,
        }
        if getattr(self._settings, "BROWSER_AGENT_USE_VISION", True) is False:
            optional["use_vision"] = False

        try:
            sig = inspect.signature(factory)
        except (TypeError, ValueError):
            if factory is Agent:
                kwargs.update(optional)
            return factory(**kwargs)

        params = sig.parameters
        accepts_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
        for key, value in optional.items():
            if accepts_var_kw or key in params:
                kwargs[key] = value
        return factory(**kwargs)

    async def _resolve_hitl_or_manual_submission(
        self,
        *,
        job: JobPosting,
        repository: JobRepository,
        browser: Any,
        owns_browser: bool,
        reason: str,
        hitl_url: str,
    ) -> tuple[JobStatus, dict[str, Any] | None]:
        """Promove para APPLIED se a página já confirmar envio; caso contrário grava HITL_PENDING."""
        post_catalog = await self._capture_page_catalog(browser, job.canonical_url)
        confirm_marker = detect_submission_confirmation(post_catalog)
        if confirm_marker is not None:
            repository.mark_applied(job.id)
            logger.info(
                "confirmação de envio detectada na página após pausa/execução; marcando como APPLIED",
                extra={
                    "job_id": job.id,
                    "title": job.title,
                    "company": job.company,
                    "marker": confirm_marker,
                    "url": (post_catalog or {}).get("url") or job.canonical_url,
                },
            )
            if owns_browser:
                await self._safe_stop_browser(browser)
            return JobStatus.APPLIED, post_catalog

        repository.mark_hitl_pending(job.id, reason, hitl_url)
        return JobStatus.HITL_PENDING, post_catalog

    async def _capture_page_catalog(
        self,
        browser: Any,
        fallback_url: str,
    ) -> dict[str, Any] | None:
        """Captura URL, título, abas abertas e esquema estrutural dos controles da página atual."""
        daemon_name = getattr(browser, "name", None)
        browser_env = getattr(browser, "_env", None)
        if not isinstance(daemon_name, str) or not daemon_name or browser_env is None:
            return None

        def _catalog_sync() -> dict[str, Any] | None:
            from browser_use.browser.browser import _daemon_cdp, _daemon_request

            open_tabs: list[dict[str, str]] = []
            with contextlib.suppress(Exception):
                targets = _daemon_cdp(daemon_name, "Target.getTargets").get(
                    "targetInfos", []
                )
                for target in targets:
                    if target.get("type") == "page":
                        open_tabs.append(
                            {
                                "target_id": str(target.get("targetId") or ""),
                                "url": str(target.get("url") or ""),
                                "title": str(target.get("title") or ""),
                            }
                        )

            cur_tab: dict[str, Any] = {}
            with contextlib.suppress(Exception):
                cur_tab = _daemon_request(daemon_name, {"meta": "current_tab"}, timeout=2.0)

            dom_data: dict[str, Any] = {}
            with contextlib.suppress(Exception):
                eval_res = _daemon_cdp(
                    daemon_name,
                    "Runtime.evaluate",
                    expression=_PAGE_CATALOG_JS,
                    returnByValue=True,
                )
                raw_val = (eval_res.get("result") or {}).get("value")
                if isinstance(raw_val, str) and raw_val:
                    parsed = json.loads(raw_val)
                    if isinstance(parsed, dict):
                        dom_data = parsed

            if not dom_data and not open_tabs and not cur_tab:
                return None

            return {
                "url": str(dom_data.get("url") or cur_tab.get("url") or fallback_url),
                "title": str(dom_data.get("title") or cur_tab.get("title") or ""),
                "ready": str(dom_data.get("ready") or ""),
                "open_tabs": open_tabs,
                "visible_text": str(dom_data.get("visible_text") or ""),
                "controls": dom_data.get("controls") or [],
            }

        try:
            return await asyncio.to_thread(_catalog_sync)
        except Exception:
            logger.debug("falha não-crítica ao catalogar página pós-execução", exc_info=True)
            return None

    @staticmethod
    async def _close_agent_repl(agent: Any, browser: Any) -> None:
        """Encerra o worker REPL (e o thread `AxHelpers._watch`) sem parar o browser."""
        keep_alive = bool(getattr(browser, "keep_alive", False))
        try:
            if keep_alive and callable(getattr(agent, "close", None)):
                res = agent.close()
                if asyncio.iscoroutine(res):
                    await res
                return
            repl = getattr(agent, "_repl", None)
            if repl is not None and callable(getattr(repl, "close", None)):
                res = repl.close()
                if asyncio.iscoroutine(res):
                    await res
                with contextlib.suppress(Exception):
                    agent._repl = None
        except Exception:
            logger.debug("falha não-crítica ao encerrar REPL do agente", exc_info=True)

    @staticmethod
    async def _reset_shared_browser_between_jobs(
        browser: Any,
        *,
        preserve_tabs: bool,
    ) -> None:
        """Limpa abas residuais e drena o buffer de eventos do daemon entre vagas sequenciais."""
        daemon_name = getattr(browser, "name", None)
        browser_env = getattr(browser, "_env", None)
        if not isinstance(daemon_name, str) or not daemon_name or browser_env is None:
            return

        def _cleanup_sync() -> None:
            from browser_use.browser.browser import _daemon_cdp, _daemon_request

            with contextlib.suppress(Exception):
                pending = _daemon_request(
                    daemon_name, {"meta": "pending_dialog"}, timeout=2.0
                ).get("dialog")
                if pending:
                    _daemon_cdp(daemon_name, "Page.handleJavaScriptDialog", accept=False)

            blank_id: str | None = None
            with contextlib.suppress(Exception):
                created = _daemon_cdp(
                    daemon_name,
                    "Target.createTarget",
                    url="about:blank",
                    background=True,
                )
                blank_id = created.get("targetId")
                if blank_id:
                    sid = _daemon_cdp(
                        daemon_name,
                        "Target.attachToTarget",
                        targetId=blank_id,
                        flatten=True,
                    ).get("sessionId")
                    if sid:
                        _daemon_request(
                            daemon_name,
                            {
                                "meta": "set_session",
                                "session_id": sid,
                                "target_id": blank_id,
                            },
                            timeout=5.0,
                        )

            if not preserve_tabs and blank_id:
                with contextlib.suppress(Exception):
                    targets = _daemon_cdp(daemon_name, "Target.getTargets").get(
                        "targetInfos", []
                    )
                    for target in targets:
                        tid = target.get("targetId")
                        if target.get("type") == "page" and tid and tid != blank_id:
                            with contextlib.suppress(Exception):
                                _daemon_cdp(daemon_name, "Target.closeTarget", targetId=tid)

            with contextlib.suppress(Exception):
                _daemon_request(daemon_name, {"meta": "drain_events"}, timeout=2.0)

            _apply_pt_br_locale_cdp(browser)

            remember_fn = getattr(browser, "remember_tab", None)
            if callable(remember_fn):
                with contextlib.suppress(Exception):
                    remember_fn()

        try:
            await asyncio.to_thread(_cleanup_sync)
        except Exception:
            logger.debug("falha não-crítica ao resetar estado do browser compartilhado", exc_info=True)

    @staticmethod
    def _is_agent_completed(result: Any) -> bool:
        if result is None:
            return False
        if hasattr(result, "is_done"):
            done = bool(result.is_done())
            if not done:
                return False
            if hasattr(result, "is_successful"):
                return result.is_successful() is not False
            return True
        return getattr(result, "status", None) == "completed"

    @staticmethod
    def _extract_agent_error(result: Any) -> str | None:
        if result is None:
            return None
        if hasattr(result, "errors"):
            errs = result.errors()
            if errs:
                return "; ".join(str(e) for e in errs)
        return getattr(result, "error", None)

    @staticmethod
    async def _safe_stop_browser(browser: Any) -> None:
        stop_fn = getattr(browser, "stop", None)
        if callable(stop_fn):
            try:
                res = stop_fn()
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                logger.debug("falha não-crítica ao encerrar browser", exc_info=True)

    async def _run_session_health_preflight(
        self,
        jobs: list[JobPosting],
        *,
        cdp_url: str | None,
        report: ApplicationReport,
    ) -> None:
        """Executa diagnóstico não-bloqueante de cookies ATS via CDP antes do lote."""
        if self._dry_run or not jobs:
            return
        try:
            from src.browser_cdp import (
                check_ats_session_health,
                detect_session_health_platforms,
                resolve_active_cdp_url,
            )

            urls: list[str | None] = []
            source_platforms: list[str | None] = []
            for job in jobs:
                urls.append(job.canonical_url)
                if job.hitl_url:
                    urls.append(job.hitl_url)
                source_platforms.append(str(job.source_platform))

            target_platforms = detect_session_health_platforms(
                urls,
                source_platforms=source_platforms,
            )
            if not target_platforms:
                return

            effective_cdp = (cdp_url or "").strip() or None
            if effective_cdp is None and self._browser_factory is _create_chromium_browser:
                effective_cdp = await asyncio.to_thread(resolve_active_cdp_url, self._settings)
            if not effective_cdp:
                return

            health = await asyncio.to_thread(
                check_ats_session_health,
                effective_cdp,
                target_platforms,
            )
            warnings = [str(w) for w in (health.get("warnings") or []) if str(w).strip()]
            if warnings:
                report.session_health_warnings = warnings
                platform_statuses = {
                    name: {
                        "status": info.get("status"),
                        "cookie_present": info.get("cookie_present"),
                        "jwt_exp_iso": info.get("jwt_exp_iso"),
                        "seconds_remaining": info.get("seconds_remaining"),
                    }
                    for name, info in (health.get("platforms") or {}).items()
                    if isinstance(info, dict)
                }
                logger.warning(
                    "preflight de sessão ATS detectou cookies ausentes ou expirados (não-bloqueante)",
                    extra={
                        "platforms": target_platforms,
                        "warnings": warnings,
                        "platform_statuses": platform_statuses,
                    },
                )
            elif not health.get("reachable", False):
                logger.debug(
                    "preflight de sessão ATS indisponível via CDP",
                    extra={"platforms": target_platforms, "error": health.get("error")},
                )
            else:
                logger.info(
                    "preflight de sessão ATS OK",
                    extra={"platforms": target_platforms},
                )
        except Exception:
            logger.debug("falha não-crítica no preflight de sessão ATS", exc_info=True)

    async def run(
        self,
        repository: JobRepository,
        *,
        max_jobs: int | None = None,
        job_id: str | None = None,
        retry_hitl: bool = False,
        retry_errors: bool = False,
        cdp_url: str | None = None,
    ) -> ApplicationReport:
        started = time.perf_counter()
        report = ApplicationReport(applied_today_start=repository.count_applied_today())
        jobs = repository.list_ready_to_apply(
            limit=max_jobs,
            job_id=job_id,
            include_hitl=retry_hitl,
            include_errors=retry_errors,
        )
        report.jobs_ready = len(jobs)
        if not jobs:
            logger.info("nenhuma vaga CV_READY elegível para candidatura")
            report.duration_s = round(time.perf_counter() - started, 3)
            return report

        await self._run_session_health_preflight(jobs, cdp_url=cdp_url, report=report)

        shared_browser: Any = None
        shared_jev_client: Any = self._jev_client
        owns_shared_jev_client = False

        def _get_shared_browser() -> Any:
            nonlocal shared_browser
            if shared_browser is None:
                shared_browser = self._browser_factory(self._settings)
            return shared_browser

        def _get_shared_jev_client() -> Any:
            nonlocal shared_jev_client, owns_shared_jev_client
            if shared_jev_client is None:
                shared_jev_client = self._create_jev_client()
                owns_shared_jev_client = True
            return shared_jev_client

        try:
            for idx, job in enumerate(jobs):
                applied_today = repository.count_applied_today()
                if applied_today >= self._settings.MAX_DAILY_APPLICATIONS:
                    report.daily_limit_reached = True
                    report.skipped_daily_limit = len(jobs) - idx
                    logger.warning(
                        "limite diário de candidaturas atingido; interrompendo fila",
                        extra={
                            "applied_today": applied_today,
                            "max_daily_applications": self._settings.MAX_DAILY_APPLICATIONS,
                            "remaining_jobs": report.skipped_daily_limit,
                        },
                    )
                    break

                try:
                    outcome = await self.apply_job(
                        job,
                        repository,
                        browser_provider=None if self._dry_run else _get_shared_browser,
                        jev_client_provider=None if self._dry_run else _get_shared_jev_client,
                    )
                except Exception as exc:
                    report.jobs_failed += 1
                    repository.update_status(
                        job.id, JobStatus.ERROR, error=f"apply: {exc}"[:500]
                    )
                    logger.error(
                        "falha ao executar candidatura",
                        extra={"job_id": job.id, "title": job.title, "error": str(exc)[:300]},
                    )
                    continue

                if self._dry_run:
                    report.dry_run_count += 1
                    abs_pdf = str(job.pdf_path.expanduser().resolve()) if job.pdf_path else None
                    prompt = build_application_prompt(
                        job.model_copy(update={"pdf_path": Path(abs_pdf)}) if abs_pdf else job,
                        self._profile,
                        auto_submit=self._auto_submit,
                    )
                    report.dry_run_plans.append(
                        {
                            "job_id": job.id,
                            "title": job.title,
                            "company": job.company,
                            "canonical_url": job.canonical_url,
                            "pdf_path": abs_pdf,
                            "auto_submit": self._auto_submit,
                            "prompt": prompt,
                        }
                    )
                elif outcome == JobStatus.APPLIED:
                    saved_job = repository.get_job(job.id)
                    if saved_job is not None and saved_job.applied_at is None:
                        report.already_applied += 1
                    else:
                        report.applied += 1
                elif outcome == JobStatus.HITL_PENDING:
                    report.hitl_pending += 1
                elif outcome == JobStatus.EXPIRED:
                    report.expired += 1
        finally:
            if shared_browser is not None and report.hitl_pending == 0:
                await self._safe_stop_browser(shared_browser)
            if owns_shared_jev_client and shared_jev_client is not None:
                aclose_fn = getattr(shared_jev_client, "aclose", None)
                if callable(aclose_fn):
                    with contextlib.suppress(Exception):
                        res = aclose_fn()
                        if asyncio.iscoroutine(res):
                            await res

        report.duration_s = round(time.perf_counter() - started, 3)
        return report


async def apply_for_ready_jobs(
    *,
    settings: Settings,
    repository: JobRepository,
    profile: CandidateProfile | None = None,
    max_jobs: int | None = None,
    job_id: str | None = None,
    dry_run: bool = False,
    auto_submit: bool = False,
    interactive: bool = False,
    retry_hitl: bool = False,
    retry_errors: bool = False,
) -> ApplicationReport:
    """Entry-point funcional da Fase 3."""
    active_cdp_url: str | None = None
    if not dry_run:
        from src.browser_cdp import ensure_cdp_browser_running

        try:
            active_cdp_url = await asyncio.to_thread(ensure_cdp_browser_running, settings)
        except RuntimeError as exc:
            raise ApplicationError(str(exc)) from exc

    applicator = JobApplicator(
        settings,
        profile,
        dry_run=dry_run,
        auto_submit=auto_submit,
        interactive=interactive,
    )
    return await applicator.run(
        repository,
        max_jobs=max_jobs,
        job_id=job_id,
        retry_hitl=retry_hitl,
        retry_errors=retry_errors,
        cdp_url=active_cdp_url,
    )
