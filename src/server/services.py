"""Serviços de dados, configuração, sessões, saúde e navegador para a API local."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import unicodedata
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from src.config import (
    PROJECT_ROOT,
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
    compute_job_id,
    get_settings,
    load_candidate_profile,
    normalize_platform,
    utcnow,
)
from src.db import _COLUMNS, JobRepository, _extract_tokens_and_cost, _row_to_job
from src.ingestion.link_resolver import LinkResolver, canonicalize_url, detect_platform

_SAFE_SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
_NOISY_TRANSPORT_LOGGER_RE = re.compile(
    r"^(?:websockets(?:\.|$)|cdp_use(?:\.|$)|httpx(?:\.|$)|httpcore(?:\.|$)|urllib3(?:\.|$))",
    re.IGNORECASE,
)
_SUMMARY_METRIC_PRIORITY: tuple[str, ...] = (
    "jobs_inserted",
    "new_jobs",
    "emails_processed",
    "jobs_fetched",
    "jd_fetched",
    "jobs_evaluated",
    "jobs_approved",
    "triaged_in",
    "jobs_rejected",
    "triaged_out",
    "jobs_hitl",
    "cvs_built",
    "cvs_generated",
    "avg_ats_score",
    "applied",
    "hitl_pending",
    "hitl",
    "dry_run_count",
    "questions_captured",
    "jobs_expired",
    "expired",
    "errors",
    "jobs_failed",
    "emails_failed",
    "cvs_failed",
    "failed",
    "total_cost_usd",
)
_NESTED_STAGE_KEYS: tuple[str, ...] = (
    "ingest",
    "fetch_jd",
    "fetch-jd",
    "fetch",
    "scrape",
    "triage",
    "build_cv",
    "build-cv",
    "resume",
    "apply",
)
_ALLOWED_LOG_LEVEL_FILTERS = frozenset(
    {"ALL", "INFO+", "WARNING+", "DEBUG", "INFO", "WARNING", "WARN", "ERROR", "CRITICAL", "FATAL"}
)

_EDITABLE_ENV_KEYS = frozenset(
    {
        "OPENROUTER_API_KEY",
        "OPENROUTER_BASE_URL",
        "LLM_PROVIDER",
        "TRIAGE_PROVIDER",
        "TAILORING_PROVIDER",
        "MASTER_CV_PROVIDER",
        "ONBOARDING_PROVIDER",
        "CAREER_KIT_PROVIDER",
        "APPLY_PROVIDER",
        "CLI_LLM_CONCURRENCY",
        "CLI_TRIAGE_CONCURRENCY",
        "CLI_LLM_TIMEOUT_SECONDS",
        "AGY_CLI_BIN",
        "CLAUDE_CLI_BIN",
        "CODEX_CLI_BIN",
        "OPENCODE_CLI_BIN",
        "AGY_CLI_MODEL",
        "CLAUDE_CLI_MODEL",
        "CODEX_CLI_MODEL",
        "OPENCODE_CLI_MODEL",
        "TRIAGE_MODEL",
        "BROWSER_AGENT_MODEL",
        "BROWSER_AGENT_MODE",
        "TRIAGE_CONCURRENCY",
        "TRIAGE_MIN_SCORE",
        "TRIAGE_MAX_REQUIRED_YEARS",
        "MAX_DAILY_APPLICATIONS",
        "JEV_ENABLED",
        "JEV_MODEL",
        "JEV_TRIAGE_MODE",
        "JEV_PREFILTER_MIN_SCORE",
        "JEV_CONCURRENCY",
        "JEV_BROWSER_GUARD_ENABLED",
        "CHROMIUM_USER_DATA_DIR",
        "CHROMIUM_EXECUTABLE_PATH",
        "BROWSER_CDP_URL",
        "HEADLESS",
        "SCRAPER_MIN_DELAY_SECONDS",
        "SCRAPER_MAX_DELAY_SECONDS",
        "SCRAPER_NAV_TIMEOUT_MS",
        "TAILORING_MODEL",
        "TAILORING_PROMPT_ID",
        "TAILORING_REASONING_MODE",
        "PDF_ENGINE",
        "GMAIL_QUERY",
        "SESSION_LOGS_ENABLED",
    }
)


_DUPLICATE_STATUS_PRIORITY: dict[str, int] = {
    JobStatus.APPLIED.value: 100,
    JobStatus.CV_READY.value: 90,
    JobStatus.HITL_PENDING.value: 80,
    JobStatus.TRIAGED_IN.value: 70,
    JobStatus.JD_FETCHED.value: 50,
    JobStatus.NEW.value: 40,
    JobStatus.ERROR.value: 30,
    JobStatus.TRIAGED_OUT.value: 20,
    JobStatus.EXPIRED.value: 10,
}

_SESSION_COST_EVENTS = frozenset(
    {
        "jev decision response",
        "triagem Stage 2 LLM resposta",
        "apply: resumo da execução do agente",
        "apply: custo passo",
        "Resume-Matcher LLM custo",
    }
)


def _normalize_dup_token(text: str | None) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text.strip())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    alnum = re.sub(r"[^a-z0-9]+", " ", stripped.casefold())
    return " ".join(alnum.split())


def _duplicate_key(company: str | None, title: str | None) -> tuple[str, str] | None:
    norm_company = _normalize_dup_token(company)
    norm_title = _normalize_dup_token(title)
    if not norm_company or not norm_title:
        return None
    return (norm_company, norm_title)


def _pick_best_duplicate(
    job_id: str,
    candidates: list[dict[str, Any]],
) -> dict[str, Any] | None:
    others = [c for c in candidates if c["id"] != job_id]
    if not others:
        return None
    best = max(
        others,
        key=lambda c: (
            _DUPLICATE_STATUS_PRIORITY.get(str(c["status"]), 0),
            str(c.get("updated_at") or ""),
            str(c["id"]),
        ),
    )
    return {
        "id": str(best["id"]),
        "status": str(best["status"]),
        "title": best["title"],
        "company": best["company"],
    }


def _build_duplicate_index(repo: JobRepository) -> dict[tuple[str, str], list[dict[str, Any]]]:
    rows = repo.conn.execute(
        "SELECT id, title, company, status, updated_at FROM jobs "
        "WHERE COALESCE(duplicate_dismissed, 0) = 0 "
        "  AND title IS NOT NULL AND trim(title) != '' "
        "  AND company IS NOT NULL AND trim(company) != ''"
    ).fetchall()
    index: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        key = _duplicate_key(row["company"], row["title"])
        if key is None:
            continue
        index.setdefault(key, []).append(
            {
                "id": row["id"],
                "title": row["title"],
                "company": row["company"],
                "status": row["status"],
                "updated_at": row["updated_at"],
            }
        )
    return index


def find_possible_duplicate(repo: JobRepository, job: JobPosting) -> dict[str, Any] | None:
    """Retorna referência leve a possível vaga duplicada (mesma empresa + título normalizados).

    Vagas com ``duplicate_dismissed=True`` não recebem o selo e não participam do grupo;
    se o grupo ativo ficar com menos de 2 vagas, nenhuma delas recebe o selo.
    """
    if job.duplicate_dismissed:
        return None
    key = _duplicate_key(job.company, job.title)
    if key is None:
        return None
    index = _build_duplicate_index(repo)
    candidates = index.get(key)
    if not candidates:
        return None
    return _pick_best_duplicate(job.id, candidates)


def dismiss_job_duplicate(
    repo: JobRepository,
    job_id: str,
    *,
    dismissed: bool = True,
) -> dict[str, Any]:
    """Dispensar (ou restaurar) o selo de possível duplicata para ``job_id``.

    Quando um grupo tinha apenas 2 vagas ativas e uma é dispensada, a vaga remanescente
    também deixa de possuir duplicata ativa (pois são necessárias >= 2 vagas ativas no grupo)
    e ambos os IDs são retornados em ``cleared_job_ids``.
    """
    job = repo.get_job(job_id)
    if job is None:
        raise KeyError(job_id)

    repo.set_duplicate_dismissed(job_id, dismissed=dismissed)
    refreshed = repo.get_job(job_id)
    assert refreshed is not None

    dup_index = _build_duplicate_index(repo)
    key = _duplicate_key(refreshed.company, refreshed.title)

    cleared_job_ids: list[str] = []
    if dismissed:
        cleared_job_ids.append(job_id)
        if key is not None:
            active_in_group = dup_index.get(key, [])
            if len(active_in_group) == 1:
                remaining_id = str(active_in_group[0]["id"])
                if remaining_id != job_id:
                    cleared_job_ids.append(remaining_id)

    dup_ref = (
        None
        if refreshed.duplicate_dismissed or key is None or key not in dup_index
        else _pick_best_duplicate(refreshed.id, dup_index[key])
    )
    return {
        "job": serialize_job(refreshed, include_raw_jd=True, possible_duplicate_of=dup_ref),
        "cleared_job_ids": cleared_job_ids,
    }


def serialize_job(
    job: JobPosting,
    *,
    include_raw_jd: bool = False,
    possible_duplicate_of: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Serializa :class:`JobPosting` em dicionário JSON amigável à UI."""
    pdf_exists = bool(job.pdf_path and job.pdf_path.is_file())
    data: dict[str, Any] = {
        "id": job.id,
        "canonical_url": job.canonical_url,
        "source_platform": str(job.source_platform),
        "title": job.title,
        "company": job.company,
        "status": job.status.value,
        "match_score": job.match_score,
        "ats_score": job.ats_score,
        "ats_details": job.ats_details,
        "missing_requirements": list(job.missing_requirements),
        "triage_reasoning": job.triage_reasoning,
        "pdf_path": str(job.pdf_path) if job.pdf_path else None,
        "has_pdf": pdf_exists,
        "hitl_reason": job.hitl_reason,
        "hitl_url": job.hitl_url,
        "applied_at": job.applied_at.isoformat() if job.applied_at else None,
        "posted_at": job.posted_at,
        "posted_at_source": job.posted_at_source,
        "expires_at": job.expires_at,
        "duplicate_dismissed": bool(job.duplicate_dismissed),
        "possible_duplicate_of": possible_duplicate_of,
        "last_error": job.last_error,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat() if job.updated_at else job.created_at.isoformat(),
        "raw_jd_length": len(job.raw_jd or ""),
    }
    if include_raw_jd:
        data["raw_jd"] = job.raw_jd
    return data


_ALLOWED_SORT_BY: frozenset[str] = frozenset(
    {
        "updated_at",
        "created_at",
        "title",
        "source_platform",
        "match_score",
        "ats_score",
    }
)
_ALLOWED_SORT_DIR: frozenset[str] = frozenset({"desc", "asc"})
_ALLOWED_HAS_PDF: frozenset[str] = frozenset({"all", "true", "false"})
_ALLOWED_JOB_TAGS: frozenset[str] = frozenset({"all", "possible_duplicate"})


def _build_jobs_order_by(sort_by: str | None, sort_dir: str | None) -> tuple[str, str, str]:
    clean_sort = (sort_by or "updated_at").strip().lower()
    if clean_sort not in _ALLOWED_SORT_BY:
        raise ValueError(
            f"Parâmetro 'sort_by' inválido: {sort_by!r}. "
            f"Use um de: {', '.join(sorted(_ALLOWED_SORT_BY))}."
        )
    clean_dir = (sort_dir or "desc").strip().lower()
    if clean_dir not in _ALLOWED_SORT_DIR:
        raise ValueError(
            f"Parâmetro 'sort_dir' inválido: {sort_dir!r}. Use 'asc' ou 'desc'."
        )
    dir_sql = "ASC" if clean_dir == "asc" else "DESC"
    if clean_sort == "updated_at":
        order_sql = (
            f"CASE WHEN updated_at IS NULL THEN 1 ELSE 0 END ASC, "
            f"updated_at {dir_sql}, created_at {dir_sql}"
        )
    elif clean_sort == "created_at":
        order_sql = (
            f"CASE WHEN created_at IS NULL THEN 1 ELSE 0 END ASC, "
            f"created_at {dir_sql}, updated_at {dir_sql}"
        )
    elif clean_sort == "title":
        order_sql = (
            f"CASE WHEN title IS NULL OR TRIM(title) = '' THEN 1 ELSE 0 END ASC, "
            f"LOWER(title) {dir_sql}, updated_at DESC, created_at DESC"
        )
    elif clean_sort == "source_platform":
        order_sql = (
            f"CASE WHEN source_platform IS NULL OR TRIM(source_platform) = '' THEN 1 ELSE 0 END ASC, "
            f"LOWER(source_platform) {dir_sql}, updated_at DESC, created_at DESC"
        )
    elif clean_sort == "match_score":
        order_sql = (
            f"CASE WHEN match_score IS NULL THEN 1 ELSE 0 END ASC, "
            f"match_score {dir_sql}, updated_at DESC, created_at DESC"
        )
    else:  # ats_score
        order_sql = (
            f"CASE WHEN ats_score IS NULL THEN 1 ELSE 0 END ASC, "
            f"ats_score {dir_sql}, updated_at DESC, created_at DESC"
        )
    return clean_sort, clean_dir, order_sql


def _normalize_has_pdf_filter(has_pdf: str | bool | None) -> str:
    if has_pdf is None:
        return "all"
    if isinstance(has_pdf, bool):
        return "true" if has_pdf else "false"
    cleaned = str(has_pdf).strip().lower()
    if not cleaned:
        return "all"
    if cleaned not in _ALLOWED_HAS_PDF:
        raise ValueError(
            f"Parâmetro 'has_pdf' inválido: {has_pdf!r}. Use 'all', 'true' ou 'false'."
        )
    return cleaned


def _normalize_tag_filter(tag: str | None) -> str:
    if tag is None:
        return "all"
    cleaned = str(tag).strip().lower()
    if not cleaned:
        return "all"
    if cleaned not in _ALLOWED_JOB_TAGS:
        raise ValueError(
            f"Parâmetro 'tag' inválido: {tag!r}. Use 'all' ou 'possible_duplicate'."
        )
    return cleaned


def _query_filtered_jobs_sql(
    *,
    status: str | None = None,
    platform: str | None = None,
    query: str | None = None,
    has_pdf: str | bool | None = None,
    tag: str | None = None,
    sort_by: str | None = None,
    sort_dir: str | None = None,
) -> tuple[str, list[Any], str, str, str]:
    clauses: list[str] = []
    params: list[Any] = []

    if status and status.strip().upper() != "ALL":
        parsed_status = JobStatus(status.strip().upper())
        clauses.append("status = ?")
        params.append(parsed_status.value)

    if platform and platform.strip().lower() != "all":
        parsed_platform = str(normalize_platform(platform))
        clauses.append("source_platform = ?")
        params.append(parsed_platform)

    if query and query.strip():
        needle = f"%{query.strip()}%"
        clauses.append("(title LIKE ? OR company LIKE ? OR canonical_url LIKE ?)")
        params.extend([needle, needle, needle])

    pdf_filter = _normalize_has_pdf_filter(has_pdf)
    tag_filter = _normalize_tag_filter(tag)
    _, _, order_sql = _build_jobs_order_by(sort_by, sort_dir)

    if pdf_filter == "true":
        clauses.append("pdf_path IS NOT NULL AND TRIM(pdf_path) != ''")
    if tag_filter == "possible_duplicate":
        clauses.append("COALESCE(duplicate_dismissed, 0) = 0")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params, order_sql, pdf_filter, tag_filter


def list_jobs_filtered(
    repo: JobRepository,
    *,
    status: str | None = None,
    platform: str | None = None,
    query: str | None = None,
    has_pdf: str | bool | None = None,
    tag: str | None = None,
    sort_by: str | None = None,
    sort_dir: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Lista vagas com filtros avançados, ordenação por allowlist (NULLS LAST) e paginação."""
    where_sql, params, order_sql, pdf_filter, tag_filter = _query_filtered_jobs_sql(
        status=status,
        platform=platform,
        query=query,
        has_pdf=has_pdf,
        tag=tag,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    clamped_limit = max(1, min(limit, 500))
    clamped_offset = max(0, offset)
    needs_python_filter = pdf_filter != "all" or tag_filter != "all"

    if not needs_python_filter:
        total_row = repo.conn.execute(
            f"SELECT COUNT(*) AS n FROM jobs {where_sql}",
            params,
        ).fetchone()
        total = int(total_row["n"]) if total_row else 0

        rows = repo.conn.execute(
            f"SELECT {_COLUMNS} FROM jobs {where_sql} "
            f"ORDER BY {order_sql} LIMIT ? OFFSET ?",
            [*params, clamped_limit, clamped_offset],
        ).fetchall()
        dup_index = _build_duplicate_index(repo) if rows else {}
        items: list[dict[str, Any]] = []
        for row in rows:
            job = _row_to_job(row)
            if job.duplicate_dismissed:
                dup_ref = None
            else:
                dup_key = _duplicate_key(job.company, job.title)
                dup_ref = (
                    _pick_best_duplicate(job.id, dup_index[dup_key])
                    if dup_key is not None and dup_key in dup_index
                    else None
                )
            items.append(serialize_job(job, possible_duplicate_of=dup_ref))
        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    # Filtragem em Python antes da paginação para consistência exata com has_pdf em disco e F2
    all_rows = repo.conn.execute(
        f"SELECT {_COLUMNS} FROM jobs {where_sql} ORDER BY {order_sql}",
        params,
    ).fetchall()
    dup_index = _build_duplicate_index(repo) if all_rows else {}
    matched_serialized: list[dict[str, Any]] = []
    for row in all_rows:
        job = _row_to_job(row)
        pdf_exists = bool(job.pdf_path and job.pdf_path.is_file())
        if pdf_filter == "true" and not pdf_exists:
            continue
        if pdf_filter == "false" and pdf_exists:
            continue

        if job.duplicate_dismissed:
            dup_ref = None
        else:
            dup_key = _duplicate_key(job.company, job.title)
            dup_ref = (
                _pick_best_duplicate(job.id, dup_index[dup_key])
                if dup_key is not None and dup_key in dup_index
                else None
            )
        if tag_filter == "possible_duplicate" and dup_ref is None:
            continue
        matched_serialized.append(serialize_job(job, possible_duplicate_of=dup_ref))

    total = len(matched_serialized)
    page_items = matched_serialized[clamped_offset : clamped_offset + clamped_limit]
    return {
        "items": page_items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


class DuplicateJobError(ValueError):
    """Levantada ao tentar cadastrar manualmente uma vaga cuja URL canônica já existe."""

    def __init__(self, message: str, *, existing_job: dict[str, Any]) -> None:
        super().__init__(message)
        self.existing_job = existing_job


_MANUAL_ALLOWED_STATUSES = frozenset(
    {JobStatus.NEW, JobStatus.JD_FETCHED, JobStatus.TRIAGED_IN}
)
_MANUAL_AUTO_RUN_ORDER: tuple[str, ...] = ("fetch-jd", "triage", "build-cv")
_MANUAL_AUTO_RUN_SET = frozenset(_MANUAL_AUTO_RUN_ORDER)


def _validate_manual_url(raw_url: Any) -> str:
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        raise ValueError("Campo 'url' é obrigatório.")
    parts = urlsplit(cleaned)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("Informe uma URL válida iniciando com http:// ou https://.")
    return cleaned


def _validate_expires_at(raw_value: Any) -> str | None:
    if raw_value is None:
        return None
    cleaned = str(raw_value).strip()
    if not cleaned:
        return None
    try:
        if len(cleaned) == 10:
            date.fromisoformat(cleaned)
        else:
            datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            "Campo 'expires_at' inválido; utilize formato ISO YYYY-MM-DD ou ISO-8601."
        ) from exc
    return cleaned


def normalize_manual_auto_run_steps(raw_steps: Any) -> list[str]:
    """Valida e ordena etapas opcionais de execução imediata pós-cadastro manual."""
    if raw_steps is None:
        return []
    if not isinstance(raw_steps, list):
        raise ValueError("Campo 'auto_run_steps' deve ser uma lista de etapas.")
    selected: set[str] = set()
    for item in raw_steps:
        step = str(item or "").strip().lower()
        if not step:
            continue
        if step not in _MANUAL_AUTO_RUN_SET:
            raise ValueError(
                f"Etapa não permitida em 'auto_run_steps': {step!r}. "
                f"Use apenas: {', '.join(_MANUAL_AUTO_RUN_ORDER)}."
            )
        selected.add(step)
    return [step for step in _MANUAL_AUTO_RUN_ORDER if step in selected]


async def resolve_manual_job_url(url: str, settings: Settings) -> str:
    """Resolve redirecionamentos opcionais sem descartar links colados manualmente."""
    cleaned = _validate_manual_url(url)
    try:
        async with LinkResolver.from_settings(settings) as resolver:
            resolved = await resolver.resolve(cleaned)
            if resolved and resolved.canonical_url:
                return resolved.canonical_url
    except Exception:
        pass
    return canonicalize_url(cleaned)


def create_manual_job(
    repo: JobRepository,
    *,
    url: str,
    raw_jd: str | None = None,
    title: str | None = None,
    company: str | None = None,
    initial_status: str | None = None,
    expires_at: str | None = None,
    overwrite_existing: bool = False,
) -> dict[str, Any]:
    """Cadastra (ou atualiza com overwrite) uma vaga manualmente via API."""
    cleaned_url = _validate_manual_url(url)
    canonical_url = canonicalize_url(cleaned_url)
    platform = detect_platform(canonical_url)
    job_id = compute_job_id(canonical_url)

    clean_jd = str(raw_jd).strip() if raw_jd is not None and str(raw_jd).strip() else None
    clean_title = (
        " ".join(str(title).split()).strip()
        if title is not None and str(title).strip()
        else None
    )
    if clean_title and len(clean_title) > 240:
        raise ValueError("Campo 'title' deve ter no máximo 240 caracteres.")

    clean_company = (
        " ".join(str(company).split()).strip()
        if company is not None and str(company).strip()
        else None
    )
    if clean_company and len(clean_company) > 240:
        clean_company = clean_company[:240]

    clean_expires_at = _validate_expires_at(expires_at)

    if initial_status is None or not str(initial_status).strip():
        target_status = JobStatus.JD_FETCHED if clean_jd else JobStatus.NEW
    else:
        try:
            target_status = JobStatus(str(initial_status).strip().upper())
        except ValueError as exc:
            raise ValueError(
                f"Status inicial inválido: {initial_status!r}. "
                "Use 'NEW', 'JD_FETCHED' ou 'TRIAGED_IN'."
            ) from exc
        if target_status not in _MANUAL_ALLOWED_STATUSES:
            raise ValueError(
                f"Status inicial não permitido para cadastro manual: {target_status.value}. "
                "Use 'NEW', 'JD_FETCHED' ou 'TRIAGED_IN'."
            )

    if clean_jd is None and target_status != JobStatus.NEW:
        raise ValueError(
            "Para cadastrar diretamente em JD_FETCHED ou TRIAGED_IN, informe a descrição ('raw_jd')."
        )
    if target_status == JobStatus.TRIAGED_IN and not clean_title:
        raise ValueError(
            "Campo 'title' é obrigatório ao cadastrar diretamente como TRIAGED_IN."
        )

    existing = repo.get_job(job_id)
    if existing is not None and not overwrite_existing:
        dup_ref = find_possible_duplicate(repo, existing)
        raise DuplicateJobError(
            "Já existe uma vaga cadastrada com esta URL canônica.",
            existing_job=serialize_job(
                existing,
                include_raw_jd=True,
                possible_duplicate_of=dup_ref,
            ),
        )

    now_iso = utcnow().isoformat()
    if existing is None:
        job = JobPosting(
            id=job_id,
            canonical_url=canonical_url,
            source_platform=platform,
            title=clean_title,
            company=clean_company,
            raw_jd=clean_jd,
            status=target_status,
            expires_at=clean_expires_at,
        )
        repo.insert_job(job)
        created = True
        overwritten = False
    else:
        next_title = clean_title if clean_title is not None else existing.title
        next_company = clean_company if clean_company is not None else existing.company
        next_jd = clean_jd if clean_jd is not None else existing.raw_jd
        next_expires = (
            clean_expires_at if clean_expires_at is not None else existing.expires_at
        )
        with repo._transaction() as conn:
            conn.execute(
                """
                UPDATE jobs
                   SET source_platform = ?,
                       title           = ?,
                       company         = ?,
                       raw_jd          = ?,
                       status          = ?,
                       expires_at      = ?,
                       last_error      = NULL,
                       updated_at      = ?
                 WHERE id = ?
                """,
                (
                    str(platform),
                    next_title,
                    next_company,
                    next_jd,
                    target_status.value,
                    next_expires,
                    now_iso,
                    job_id,
                ),
            )
        created = False
        overwritten = True

    saved = repo.get_job(job_id)
    assert saved is not None
    dup_ref = find_possible_duplicate(repo, saved)
    return {
        "created": created,
        "overwritten": overwritten,
        "job": serialize_job(saved, include_raw_jd=True, possible_duplicate_of=dup_ref),
    }


def update_job_status(
    repo: JobRepository,
    job_id: str,
    status: str,
    notes: str = "",
) -> dict[str, Any]:
    """Atualiza status manual de uma vaga (HITL / revisão)."""
    target_status = JobStatus(status.strip().upper())
    existing = repo.get_job(job_id)
    if existing is None:
        raise KeyError(job_id)

    cleaned_notes = notes.strip()
    if target_status == JobStatus.CV_READY:
        pdf_raw = str(existing.pdf_path).strip() if existing.pdf_path else ""
        if not pdf_raw or not Path(pdf_raw).is_file():
            raise ValueError(
                "Não é possível mover para CV_READY sem currículo PDF gerado; "
                "mova para TRIAGED_IN e execute build-cv primeiro."
            )

    if target_status == JobStatus.APPLIED:
        repo.mark_applied(job_id)
    elif target_status == JobStatus.HITL_PENDING:
        repo.mark_hitl_pending(
            job_id,
            cleaned_notes or existing.hitl_reason or "Revisão humana pendente",
            existing.hitl_url or existing.canonical_url,
        )
    else:
        err = cleaned_notes if target_status == JobStatus.ERROR and cleaned_notes else None
        repo.update_status(job_id, target_status, error=err)

    updated = repo.get_job(job_id)
    dup_ref = find_possible_duplicate(repo, updated) if updated else None
    return {
        "updated": True,
        "job": (
            serialize_job(updated, include_raw_jd=True, possible_duplicate_of=dup_ref)
            if updated
            else None
        ),
    }


def _resolve_matching_job_ids(
    repo: JobRepository,
    *,
    filters: dict[str, Any] | None = None,
    exclude_ids: list[str] | None = None,
) -> list[str]:
    flt = filters or {}
    where_sql, params, order_sql, pdf_filter, tag_filter = _query_filtered_jobs_sql(
        status=flt.get("status"),
        platform=flt.get("platform"),
        query=flt.get("q") or flt.get("query"),
        has_pdf=flt.get("has_pdf"),
        tag=flt.get("tag"),
        sort_by=flt.get("sort_by"),
        sort_dir=flt.get("sort_dir"),
    )
    excluded = {str(x).strip() for x in (exclude_ids or []) if str(x).strip()}
    rows = repo.conn.execute(
        f"SELECT {_COLUMNS} FROM jobs {where_sql} ORDER BY {order_sql}",
        params,
    ).fetchall()
    dup_index = (
        _build_duplicate_index(repo)
        if tag_filter == "possible_duplicate" and rows
        else {}
    )
    ids: list[str] = []
    for row in rows:
        job = _row_to_job(row)
        if job.id in excluded:
            continue
        if pdf_filter != "all":
            pdf_exists = bool(job.pdf_path and job.pdf_path.is_file())
            if pdf_filter == "true" and not pdf_exists:
                continue
            if pdf_filter == "false" and pdf_exists:
                continue
        if tag_filter == "possible_duplicate":
            if job.duplicate_dismissed:
                continue
            dup_key = _duplicate_key(job.company, job.title)
            dup_ref = (
                _pick_best_duplicate(job.id, dup_index[dup_key])
                if dup_key is not None and dup_key in dup_index
                else None
            )
            if dup_ref is None:
                continue
        ids.append(job.id)
    return ids


def bulk_update_job_status(
    repo: JobRepository,
    *,
    status: str,
    job_ids: list[str] | None = None,
    select_all_matching: bool = False,
    filters: dict[str, Any] | None = None,
    exclude_ids: list[str] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Atualiza status de múltiplas vagas respeitando guardrails item a item."""
    if not status or not str(status).strip():
        raise ValueError("Campo 'status' é obrigatório.")
    target_status = JobStatus(str(status).strip().upper())

    if select_all_matching:
        if filters is not None and not isinstance(filters, dict):
            raise ValueError("Campo 'filters' deve ser um objeto JSON.")
        if exclude_ids is not None and not isinstance(exclude_ids, list):
            raise ValueError("Campo 'exclude_ids' deve ser uma lista.")
        target_ids = _resolve_matching_job_ids(
            repo,
            filters=filters,
            exclude_ids=exclude_ids,
        )
    else:
        if not isinstance(job_ids, list):
            raise ValueError(
                "Informe 'job_ids' (lista) ou 'select_all_matching: true'."
            )
        seen: set[str] = set()
        target_ids = []
        for raw_id in job_ids:
            clean_id = str(raw_id or "").strip()
            if clean_id and clean_id not in seen:
                seen.add(clean_id)
                target_ids.append(clean_id)

    if not target_ids:
        raise ValueError("Nenhuma vaga selecionada para atualização em massa.")

    updated_ids: list[str] = []
    failed: list[dict[str, Any]] = []
    for job_id in target_ids:
        existing = repo.get_job(job_id)
        if existing is None:
            failed.append(
                {
                    "id": job_id,
                    "title": None,
                    "reason": f"Vaga não encontrada: {job_id}",
                }
            )
            continue
        try:
            update_job_status(repo, job_id, target_status.value, notes=notes)
            updated_ids.append(job_id)
        except ValueError as exc:
            failed.append(
                {
                    "id": job_id,
                    "title": existing.title,
                    "reason": str(exc),
                }
            )

    return {
        "status": target_status.value,
        "requested_count": len(target_ids),
        "updated_count": len(updated_ids),
        "failed_count": len(failed),
        "updated_ids": updated_ids,
        "failed": failed,
    }


def _parse_expires_at_utc(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip()
    try:
        if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
            parsed_date = date.fromisoformat(cleaned)
            return datetime(
                parsed_date.year,
                parsed_date.month,
                parsed_date.day,
                23,
                59,
                59,
                tzinfo=UTC,
            )
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except ValueError:
        return None


def list_expiring_jobs(
    repo: JobRepository,
    *,
    within_hours: int = 48,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Lista vagas em CV_READY/HITL_PENDING com ``expires_at`` dentro das próximas ``within_hours`` horas."""
    ref_now = (now or utcnow()).astimezone(UTC)
    horizon = ref_now + timedelta(hours=max(1, within_hours))
    rows = repo.conn.execute(
        f"SELECT {_COLUMNS} FROM jobs "
        "WHERE status IN (?, ?) AND expires_at IS NOT NULL AND TRIM(expires_at) != ''",
        (JobStatus.CV_READY.value, JobStatus.HITL_PENDING.value),
    ).fetchall()

    expiring: list[tuple[datetime, dict[str, Any]]] = []
    for row in rows:
        job = _row_to_job(row)
        expires_dt = _parse_expires_at_utc(job.expires_at)
        if expires_dt is None:
            continue
        if ref_now <= expires_dt <= horizon:
            hours_remaining = max(0.0, (expires_dt - ref_now).total_seconds() / 3600.0)
            expiring.append(
                (
                    expires_dt,
                    {
                        "id": job.id,
                        "title": job.title,
                        "company": job.company,
                        "status": job.status.value,
                        "source_platform": str(job.source_platform),
                        "expires_at": job.expires_at,
                        "hours_remaining": round(hours_remaining, 1),
                    },
                )
            )
    expiring.sort(key=lambda pair: pair[0])
    return [item for _, item in expiring]


def update_job_metadata(
    repo: JobRepository,
    job_id: str,
    *,
    title: str | None = None,
    company: str | None = None,
    update_title: bool = False,
    update_company: bool = False,
) -> dict[str, Any]:
    """Atualiza manualmente título/cargo e/ou empresa de uma vaga."""
    existing = repo.get_job(job_id)
    if existing is None:
        raise KeyError(job_id)

    if not update_title and not update_company:
        raise ValueError("Informe ao menos 'title' ou 'company' para atualizar.")

    next_title = existing.title
    if update_title:
        cleaned_title = " ".join(str(title or "").split()).strip()
        if not cleaned_title:
            raise ValueError("Campo 'title' não pode ser vazio.")
        if len(cleaned_title) > 240:
            raise ValueError("Campo 'title' deve ter no máximo 240 caracteres.")
        next_title = cleaned_title

    next_company = existing.company
    if update_company:
        cleaned_company = " ".join(str(company or "").split()).strip()
        next_company = cleaned_company[:240] if cleaned_company else None

    with repo._transaction() as conn:
        conn.execute(
            """
            UPDATE jobs
               SET title      = ?,
                   company    = ?,
                   updated_at = ?
             WHERE id = ?
            """,
            (next_title, next_company, utcnow().isoformat(), job_id),
        )

    updated = repo.get_job(job_id)
    dup_ref = find_possible_duplicate(repo, updated) if updated else None
    return {
        "updated": True,
        "job": (
            serialize_job(updated, include_raw_jd=True, possible_duplicate_of=dup_ref)
            if updated
            else None
        ),
    }


def resolve_job_pdf_path(settings: Settings, job: JobPosting) -> Path | None:
    """Resolve e valida o caminho do PDF da vaga dentro dos diretórios permitidos."""
    if not job.pdf_path:
        return None
    candidate = job.pdf_path.expanduser().resolve()
    allowed_roots = (
        settings.RESUMES_DIR.expanduser().resolve(),
        settings.DATA_DIR.expanduser().resolve(),
    )
    if not any(candidate.is_relative_to(root) for root in allowed_roots):
        return None
    return candidate if candidate.is_file() else None


def _mask_secret(secret: str) -> str:
    stripped = secret.strip()
    if not stripped:
        return ""
    if len(stripped) <= 10:
        return "***"
    return f"{stripped[:6]}...{stripped[-4:]}"


def read_public_settings(settings: Settings) -> dict[str, Any]:
    """Retorna configurações atuais mascarando segredos."""
    raw_key = settings.OPENROUTER_API_KEY.get_secret_value()
    return {
        "has_openrouter_key": bool(raw_key.strip()),
        "openrouter_api_key_masked": _mask_secret(raw_key),
        "OPENROUTER_BASE_URL": settings.OPENROUTER_BASE_URL,
        "LLM_PROVIDER": getattr(settings, "LLM_PROVIDER", "openrouter"),
        "TRIAGE_PROVIDER": getattr(settings, "TRIAGE_PROVIDER", None) or "",
        "TAILORING_PROVIDER": getattr(settings, "TAILORING_PROVIDER", None) or "",
        "MASTER_CV_PROVIDER": getattr(settings, "MASTER_CV_PROVIDER", None) or "",
        "ONBOARDING_PROVIDER": getattr(settings, "ONBOARDING_PROVIDER", None) or "",
        "CAREER_KIT_PROVIDER": getattr(settings, "CAREER_KIT_PROVIDER", None) or "",
        "APPLY_PROVIDER": getattr(settings, "APPLY_PROVIDER", None) or "",
        "CLI_LLM_CONCURRENCY": int(getattr(settings, "CLI_LLM_CONCURRENCY", 2)),
        "CLI_TRIAGE_CONCURRENCY": int(getattr(settings, "CLI_TRIAGE_CONCURRENCY", 2)),
        "CLI_LLM_TIMEOUT_SECONDS": float(getattr(settings, "CLI_LLM_TIMEOUT_SECONDS", 180.0)),
        "AGY_CLI_BIN": str(settings.AGY_CLI_BIN) if getattr(settings, "AGY_CLI_BIN", None) else "",
        "CLAUDE_CLI_BIN": (
            str(settings.CLAUDE_CLI_BIN) if getattr(settings, "CLAUDE_CLI_BIN", None) else ""
        ),
        "CODEX_CLI_BIN": (
            str(settings.CODEX_CLI_BIN) if getattr(settings, "CODEX_CLI_BIN", None) else ""
        ),
        "OPENCODE_CLI_BIN": (
            str(settings.OPENCODE_CLI_BIN) if getattr(settings, "OPENCODE_CLI_BIN", None) else ""
        ),
        "AGY_CLI_MODEL": getattr(settings, "AGY_CLI_MODEL", None) or "",
        "CLAUDE_CLI_MODEL": getattr(settings, "CLAUDE_CLI_MODEL", None) or "",
        "CODEX_CLI_MODEL": getattr(settings, "CODEX_CLI_MODEL", None) or "",
        "OPENCODE_CLI_MODEL": getattr(settings, "OPENCODE_CLI_MODEL", None) or "",
        "TRIAGE_MODEL": settings.TRIAGE_MODEL,
        "BROWSER_AGENT_MODEL": settings.BROWSER_AGENT_MODEL,
        "BROWSER_AGENT_MODE": settings.BROWSER_AGENT_MODE,
        "TRIAGE_CONCURRENCY": settings.TRIAGE_CONCURRENCY,
        "TRIAGE_MIN_SCORE": settings.TRIAGE_MIN_SCORE,
        "TRIAGE_MAX_REQUIRED_YEARS": settings.TRIAGE_MAX_REQUIRED_YEARS,
        "MAX_DAILY_APPLICATIONS": settings.MAX_DAILY_APPLICATIONS,
        "JEV_ENABLED": settings.JEV_ENABLED,
        "JEV_MODEL": settings.JEV_MODEL,
        "JEV_TRIAGE_MODE": settings.JEV_TRIAGE_MODE,
        "JEV_PREFILTER_MIN_SCORE": settings.JEV_PREFILTER_MIN_SCORE,
        "JEV_CONCURRENCY": settings.JEV_CONCURRENCY,
        "JEV_BROWSER_GUARD_ENABLED": settings.JEV_BROWSER_GUARD_ENABLED,
        "CHROMIUM_USER_DATA_DIR": str(settings.CHROMIUM_USER_DATA_DIR),
        "CHROMIUM_EXECUTABLE_PATH": (
            str(settings.CHROMIUM_EXECUTABLE_PATH) if settings.CHROMIUM_EXECUTABLE_PATH else ""
        ),
        "BROWSER_CDP_URL": settings.BROWSER_CDP_URL or "",
        "HEADLESS": settings.HEADLESS,
        "SCRAPER_MIN_DELAY_SECONDS": settings.SCRAPER_MIN_DELAY_SECONDS,
        "SCRAPER_MAX_DELAY_SECONDS": settings.SCRAPER_MAX_DELAY_SECONDS,
        "SCRAPER_NAV_TIMEOUT_MS": settings.SCRAPER_NAV_TIMEOUT_MS,
        "TAILORING_MODEL": (
            settings.TAILORING_MODEL or settings.RESUMEMATCHER_MODEL or ""
        ),
        "TAILORING_PROMPT_ID": (
            settings.TAILORING_PROMPT_ID or settings.RESUMEMATCHER_PROMPT_ID
        ),
        "TAILORING_REASONING_MODE": (
            settings.TAILORING_REASONING_MODE
            or settings.OPENROUTER_PROXY_REASONING_MODE
            or "effort_none"
        ),
        "PDF_ENGINE": getattr(settings, "PDF_ENGINE", "auto"),
        "GMAIL_QUERY": settings.GMAIL_QUERY,
        "SESSION_LOGS_ENABLED": settings.SESSION_LOGS_ENABLED,
    }


def _format_env_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value).replace("\r", "").replace("\n", "")
    if any(ch in text for ch in (" ", "#", "'", '"')) and not (
        text.startswith('"') and text.endswith('"')
    ):
        escaped = text.replace('"', '\\"')
        return f'"{escaped}"'
    return text


def patch_env_settings(
    updates: dict[str, Any],
    *,
    env_path: Path | None = None,
) -> dict[str, Any]:
    """Atualiza chaves editáveis no ``.env``, valida via ``Settings`` e recarrega o cache."""
    if not isinstance(updates, dict) or not updates:
        raise ValueError("Nenhum campo fornecido para atualização.")

    filtered: dict[str, str] = {}
    for key, val in updates.items():
        if key not in _EDITABLE_ENV_KEYS:
            raise ValueError(f"Campo não editável ou desconhecido: {key}")
        if key == "OPENROUTER_API_KEY" and (val is None or not str(val).strip()):
            continue
        if val is None:
            filtered[key] = ""
        else:
            filtered[key] = _format_env_value(val)

    target_env = env_path or (PROJECT_ROOT / ".env")
    existing_lines = (
        target_env.read_text(encoding="utf-8").splitlines() if target_env.exists() else []
    )

    seen: set[str] = set()
    new_lines: list[str] = []
    for line in existing_lines:
        match = _ENV_LINE_RE.match(line)
        if match and match.group(1) in filtered:
            key = match.group(1)
            new_lines.append(f"{key}={filtered[key]}")
            seen.add(key)
        else:
            new_lines.append(line)

    for key, formatted in filtered.items():
        if key not in seen:
            new_lines.append(f"{key}={formatted}")

    backup = target_env.read_text(encoding="utf-8") if target_env.exists() else None
    target_env.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_env.with_suffix(".env.tmp")
    tmp_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    os.replace(tmp_path, target_env)

    # Atualiza os.environ apenas para chaves já definidas no ambiente do processo,
    # evitando poluir testes/execuções subsequentes enquanto Settings(_env_file=...)
    # lê os novos valores diretamente do .env atualizado.
    prev_env = {k: os.environ[k] for k in filtered if k in os.environ}
    for key in prev_env:
        raw_val = updates.get(key)
        os.environ[key] = "" if raw_val is None else str(raw_val)

    try:
        validated = Settings(_env_file=target_env)  # type: ignore[call-arg]
    except Exception:
        if backup is not None:
            target_env.write_text(backup, encoding="utf-8")
        for key, old in prev_env.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        raise

    get_settings.cache_clear()
    return read_public_settings(validated)


def read_candidate_profile(settings: Settings) -> dict[str, Any]:
    """Lê e valida ``data/perfil.json``."""
    profile = load_candidate_profile(settings.PROFILE_PATH)
    return profile.model_dump(mode="json")


def _backup_existing_profile(profile_path: Path, new_content: str) -> Path | None:
    """Cria backup automático versionado antes de sobrescrever ``perfil.json``."""
    if not profile_path.is_file():
        return None
    try:
        old_content = profile_path.read_text(encoding="utf-8")
    except OSError:
        return None
    if old_content == new_content:
        return None

    backups_dir = profile_path.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    backup_path = backups_dir / f"{profile_path.stem}_{ts}.json"
    backup_path.write_text(old_content, encoding="utf-8")

    # Mantém apenas os 10 backups mais recentes para evitar acúmulo ilimitado.
    existing_backups = sorted(backups_dir.glob(f"{profile_path.stem}_*.json"))
    for stale in existing_backups[:-10]:
        try:
            stale.unlink()
        except OSError:
            pass
    return backup_path


def save_candidate_profile(settings: Settings, payload: dict[str, Any]) -> dict[str, Any]:
    """Valida :class:`CandidateProfile` v2 e grava ``data/perfil.json`` atomicamente."""
    profile = CandidateProfile.model_validate(payload)
    settings.PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(profile.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
    _backup_existing_profile(settings.PROFILE_PATH, serialized)
    tmp_path = settings.PROFILE_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(serialized, encoding="utf-8")
    os.replace(tmp_path, settings.PROFILE_PATH)
    return profile.model_dump(mode="json")


def get_accounts_status(settings: Settings) -> dict[str, Any]:
    """Retorna estado das credenciais, perfil e navegador persistente."""
    exec_path = settings.CHROMIUM_EXECUTABLE_PATH
    chromium_found = bool(exec_path and exec_path.exists())
    profile_valid = False
    profile_error: str | None = None
    if settings.PROFILE_PATH.is_file():
        try:
            load_candidate_profile(settings.PROFILE_PATH)
            profile_valid = True
        except Exception as exc:
            profile_error = str(exc)

    from src.llm.transports import probe_cli_providers

    return {
        "openrouter": {
            "configured": bool(settings.OPENROUTER_API_KEY.get_secret_value().strip()),
            "base_url": settings.OPENROUTER_BASE_URL,
            "triage_model": settings.TRIAGE_MODEL,
            "browser_model": settings.BROWSER_AGENT_MODEL,
            "jev_enabled": settings.JEV_ENABLED,
        },
        "llm_providers": probe_cli_providers(settings),
        "gmail": {
            "credentials_present": settings.GMAIL_CREDENTIALS_PATH.is_file(),
            "token_present": settings.GMAIL_TOKEN_PATH.is_file(),
            "credentials_path": str(settings.GMAIL_CREDENTIALS_PATH),
            "token_path": str(settings.GMAIL_TOKEN_PATH),
            "query": settings.GMAIL_QUERY,
        },
        "profile": {
            "exists": settings.PROFILE_PATH.is_file(),
            "valid": profile_valid,
            "error": profile_error,
            "path": str(settings.PROFILE_PATH),
        },
        "browser": {
            "user_data_dir": str(settings.CHROMIUM_USER_DATA_DIR),
            "user_data_exists": settings.CHROMIUM_USER_DATA_DIR.exists(),
            "executable_path": str(exec_path) if exec_path else None,
            "executable_exists": chromium_found,
            "cdp_url": settings.BROWSER_CDP_URL,
            "headless": settings.HEADLESS,
        },
    }


async def _probe_http(url: str, *, timeout: float = 1.5) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
            return {
                "url": url,
                "healthy": resp.status_code < 400,
                "status_code": resp.status_code,
            }
    except httpx.HTTPError as exc:
        return {"url": url, "healthy": False, "error": str(exc)}


async def check_services_health(settings: Settings) -> dict[str, Any]:
    """Retorna o status do motor nativo de currículos (in-process em ``jobs.db``)."""
    master_slots: list[str] = []
    tailored_count = 0
    if settings.DB_PATH.exists():
        try:
            from src.resume.engine.schemas import has_meaningful_resume_content

            with JobRepository(settings.DB_PATH) as repo:
                master_slots = [
                    m["slot"]
                    for m in repo.list_master_resumes()
                    if has_meaningful_resume_content(m.get("structured_data") or {})
                    and bool(m.get("is_reviewed", True))
                ]
                tailored_count = len(repo.list_tailored_resumes(limit=10_000))
        except Exception as exc:
            logger.debug("falha ao inspecionar motor nativo em jobs.db: %s", exc)
    from src.resume.engine.renderer import resolve_typst_pdf_bin

    typst_bin = resolve_typst_pdf_bin(getattr(settings, "TYPST_PDF_BIN", None))
    pdf_engine = getattr(settings, "PDF_ENGINE", "auto")
    active_renderer = (
        "typst_swiss_single"
        if (pdf_engine == "typst" or (pdf_engine == "auto" and typst_bin is not None))
        else "playwright_swiss_single"
    )
    return {
        "native_resume_engine": {
            "url": "in-process://src.resume.engine",
            "healthy": True,
            "mode": "native",
            "renderer": active_renderer,
            "pdf_engine": pdf_engine,
            "typst_available": typst_bin is not None,
            "typst_bin": str(typst_bin) if typst_bin is not None else None,
            "master_slots": master_slots,
            "tailored_count": tailored_count,
        }
    }


_ALLOWED_START_SERVICES = frozenset({"ollama"})

_MANAGED_SERVICE_PIDS: dict[str, set[int]] = {}
_SERVICE_LABELS: dict[str, str] = {
    "ollama": "Ollama",
}


def _canonical_service_id(service: str) -> str:
    normalized = service.strip().lower()
    if normalized not in _ALLOWED_START_SERVICES:
        raise ValueError(
            f"Serviço desconhecido ou não permitido: {service!r}. "
            f"Permitidos: {', '.join(sorted(_ALLOWED_START_SERVICES))}."
        )
    return normalized


def _service_port_and_probe(settings: Settings, canonical: str) -> tuple[int, str]:
    _ = (settings, canonical)
    return 11434, "http://127.0.0.1:11434/api/tags"


def _resolve_npm_binary() -> str | None:
    found = shutil.which("npm")
    if found:
        return found
    home = Path.home()
    candidates: list[Path] = [
        home / ".volta" / "bin" / "npm",
        home / ".local" / "bin" / "npm",
        Path("/usr/local/bin/npm"),
        Path("/usr/bin/npm"),
    ]
    nvm_dir = home / ".nvm" / "versions" / "node"
    if nvm_dir.is_dir():
        for version_dir in sorted(nvm_dir.iterdir(), reverse=True):
            candidates.append(version_dir / "bin" / "npm")
    fnm_dir = home / ".local" / "share" / "fnm" / "node-versions"
    if fnm_dir.is_dir():
        for version_dir in sorted(fnm_dir.iterdir(), reverse=True):
            candidates.append(version_dir / "installation" / "bin" / "npm")
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _is_pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # Detect Linux zombie process so we don't wait for it forever.
    stat_path = Path(f"/proc/{pid}/stat")
    try:
        if stat_path.is_file():
            content = stat_path.read_text(encoding="utf-8", errors="ignore")
            rparen = content.rfind(")")
            if rparen != -1:
                state_fields = content[rparen + 2 :].split()
                if state_fields and state_fields[0] == "Z":
                    return False
    except OSError:
        pass
    return True


def _find_listening_pids_for_port(port: int) -> list[int]:
    """Descobre PIDs locais escutando em ``port`` (TCP LISTEN) sem incluir o servidor atual."""
    self_pid = os.getpid()
    pids: set[int] = set()

    ss_bin = shutil.which("ss")
    if ss_bin:
        try:
            res = subprocess.run(
                [ss_bin, "-ltnp", f"sport = :{port}"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            for match in re.finditer(r"pid=(\d+)", res.stdout or ""):
                pid = int(match.group(1))
                if pid > 1 and pid != self_pid:
                    pids.add(pid)
        except (OSError, subprocess.SubprocessError):
            pass

    if not pids:
        lsof_bin = shutil.which("lsof")
        if lsof_bin:
            try:
                res = subprocess.run(
                    [lsof_bin, "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                    check=False,
                )
                for line in (res.stdout or "").splitlines():
                    line = line.strip()
                    if line.isdigit():
                        pid = int(line)
                        if pid > 1 and pid != self_pid:
                            pids.add(pid)
            except (OSError, subprocess.SubprocessError):
                pass

    if not pids:
        fuser_bin = shutil.which("fuser")
        if fuser_bin:
            try:
                res = subprocess.run(
                    [fuser_bin, f"{port}/tcp"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                    check=False,
                )
                for tok in re.findall(r"\b\d+\b", (res.stdout or "") + " " + (res.stderr or "")):
                    pid = int(tok)
                    if pid > 1 and pid != self_pid:
                        pids.add(pid)
            except (OSError, subprocess.SubprocessError):
                pass

    return sorted(pids)


def _send_signal_to_pid(pid: int, sig: int) -> bool:
    """Envia sinal ao grupo de processo (quando isolado) ou diretamente ao PID."""
    if pid <= 1 or pid == os.getpid():
        return False
    try:
        pgid = os.getpgid(pid)
        if pgid > 1 and pgid != os.getpgrp():
            os.killpg(pgid, sig)
            return True
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        os.kill(pid, sig)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return False


def _register_managed_pid(canonical: str, pid: int) -> None:
    if pid > 1:
        _MANAGED_SERVICE_PIDS.setdefault(canonical, set()).add(pid)


async def stop_local_service(
    settings: Settings,
    service: str,
    *,
    force: bool = False,
    grace_seconds: float = 4.0,
) -> dict[str, Any]:
    """Encerra (SIGTERM -> SIGKILL) o processo local de um serviço permitido."""
    normalized = service.strip().lower()
    canonical = _canonical_service_id(service)
    label = _SERVICE_LABELS.get(canonical, canonical)
    port, _probe_url = _service_port_and_probe(settings, canonical)

    self_pid = os.getpid()
    managed_alive = {
        pid
        for pid in _MANAGED_SERVICE_PIDS.get(canonical, set())
        if pid != self_pid and _is_pid_alive(pid)
    }
    listening = set(_find_listening_pids_for_port(port))
    target_pids = sorted((managed_alive | listening) - {self_pid})

    if not target_pids:
        _MANAGED_SERVICE_PIDS.pop(canonical, None)
        return {
            "ok": True,
            "service": normalized,
            "stopped": False,
            "killed_pids": [],
            "forced": False,
            "message": f"{label} já está parado (nenhum processo ativo na porta :{port}).",
        }

    forced = bool(force)
    first_sig = signal.SIGKILL if force else signal.SIGTERM
    signaled: set[int] = set()
    for pid in target_pids:
        if _send_signal_to_pid(pid, first_sig):
            signaled.add(pid)

    deadline = time.monotonic() + (2.0 if force else max(0.5, grace_seconds))
    while time.monotonic() < deadline:
        still_alive = [pid for pid in target_pids if _is_pid_alive(pid)]
        still_listening = _find_listening_pids_for_port(port)
        if not still_alive and not still_listening:
            break
        await asyncio.sleep(0.15)

    survivors = sorted(
        (
            {pid for pid in target_pids if _is_pid_alive(pid)}
            | set(_find_listening_pids_for_port(port))
        )
        - {self_pid}
    )
    if survivors and not force:
        forced = True
        for pid in survivors:
            if _send_signal_to_pid(pid, signal.SIGKILL):
                signaled.add(pid)
        kill_deadline = time.monotonic() + 2.0
        while time.monotonic() < kill_deadline:
            if not any(_is_pid_alive(pid) for pid in survivors) and not _find_listening_pids_for_port(port):
                break
            await asyncio.sleep(0.15)

    remaining = sorted(
        (
            {pid for pid in (set(target_pids) | signaled) if _is_pid_alive(pid)}
            | set(_find_listening_pids_for_port(port))
        )
        - {self_pid}
    )
    _MANAGED_SERVICE_PIDS.pop(canonical, None)

    if remaining:
        return {
            "ok": False,
            "service": normalized,
            "stopped": False,
            "killed_pids": sorted(signaled),
            "forced": forced,
            "message": (
                f"Não foi possível encerrar todos os processos de {label} "
                f"(PIDs restantes: {', '.join(str(p) for p in remaining)})."
            ),
        }

    killed_list = sorted(signaled or set(target_pids))
    suffix = " (SIGKILL)" if forced else ""
    return {
        "ok": True,
        "service": normalized,
        "stopped": True,
        "killed_pids": killed_list,
        "forced": forced,
        "message": (
            f"{label} encerrado{suffix} "
            f"(PIDs: {', '.join(str(p) for p in killed_list)})."
        ),
    }


async def restart_local_service(
    settings: Settings,
    service: str,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Para (se ativo) e inicia novamente um serviço local permitido."""
    normalized = service.strip().lower()
    canonical = _canonical_service_id(service)
    label = _SERVICE_LABELS.get(canonical, canonical)

    stop_res = await stop_local_service(settings, normalized, force=force)
    if not stop_res["ok"]:
        return {
            "ok": False,
            "service": normalized,
            "stopped": False,
            "killed_pids": stop_res["killed_pids"],
            "forced": stop_res["forced"],
            "started": False,
            "pid": None,
            "message": stop_res["message"],
            "command": "",
        }
    if stop_res["stopped"]:
        await asyncio.sleep(0.25)

    start_res = await start_local_service(settings, normalized)
    action_desc = (
        f"{label} reiniciado (PID {start_res['pid']})."
        if start_res["ok"] and start_res.get("started")
        else start_res["message"]
    )
    return {
        "ok": start_res["ok"],
        "service": normalized,
        "stopped": stop_res["stopped"],
        "killed_pids": stop_res["killed_pids"],
        "forced": stop_res["forced"],
        "started": start_res["started"],
        "pid": start_res["pid"],
        "message": action_desc,
        "command": start_res["command"],
    }


async def reexport_job_pdf_service(
    settings: Settings,
    job_id: str,
    *,
    allow_local_fallback: bool = False,
) -> dict[str, Any]:
    """Re-exporta o PDF de uma vaga nativamente a partir de ``tailored_resumes`` em ``jobs.db``."""
    _ = allow_local_fallback
    from src.resume.engine.service import NativeResumeEngine

    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise FileNotFoundError(f"Vaga não encontrada: {job_id}")
        engine = NativeResumeEngine(settings)
        try:
            result = await engine.reexport_job_pdf(job, repository=repo)
            summary = repo.get_pipeline_summary()
        finally:
            await engine.aclose()
    return {**result, "summary": summary}


async def start_local_service(settings: Settings, service: str) -> dict[str, Any]:
    """Inicia de forma desacoplada um serviço local permitido (allowlist)."""
    normalized = service.strip().lower()
    canonical = _canonical_service_id(service)

    # ollama
    suggested = "ollama serve"
    if (await _probe_http("http://127.0.0.1:11434/api/tags")).get("healthy"):
        return {
            "ok": True,
            "service": normalized,
            "started": False,
            "pid": None,
            "message": "Ollama já está em execução.",
            "command": suggested,
        }
    ollama_bin = shutil.which("ollama")
    if not ollama_bin:
        return {
            "ok": False,
            "service": normalized,
            "started": False,
            "pid": None,
            "message": "Binário 'ollama' não encontrado no PATH.",
            "command": suggested,
        }
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = settings.DATA_DIR / "ollama.log"
    with log_path.open("ab") as log_fh:
        proc = subprocess.Popen(
            [ollama_bin, "serve"],
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    _register_managed_pid(canonical, proc.pid)
    return {
        "ok": True,
        "service": normalized,
        "started": True,
        "pid": proc.pid,
        "message": f"Ollama iniciado (PID {proc.pid}).",
        "command": suggested,
    }


def _validate_session_id(session_id: str) -> str:
    cleaned = session_id.strip()
    if not cleaned or not _SAFE_SESSION_ID_RE.match(cleaned) or ".." in cleaned:
        raise ValueError(f"session_id inválido: {session_id!r}")
    return cleaned


def _read_session_report(session_dir: Path) -> dict[str, Any] | None:
    """Lê ``report.json`` da sessão de forma tolerante a ausência ou JSON inválido."""
    report_path = session_dir / "report.json"
    if not report_path.is_file():
        return None
    try:
        parsed = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _is_summary_scalar(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, str) and value.strip():
        return True
    return False


def _extract_session_summary_metrics(
    report_doc: dict[str, Any] | None,
) -> dict[str, int | float | str]:
    """Extrai métricas escalares leves de ``report.json`` para preview na lista de sessões."""
    if not isinstance(report_doc, dict):
        return {}
    raw_report = report_doc.get("report")
    if not isinstance(raw_report, dict) or not raw_report:
        return {}

    summary: dict[str, int | float | str] = {}
    nested_stages = [
        (stage_key, raw_report[stage_key])
        for stage_key in _NESTED_STAGE_KEYS
        if isinstance(raw_report.get(stage_key), dict)
    ]

    if nested_stages:
        total_errors = 0
        has_error_key = False
        stage_headlines: dict[str, tuple[str, ...]] = {
            "ingest": ("jobs_inserted", "new_jobs", "emails_processed"),
            "fetch_jd": ("jobs_fetched", "jd_fetched"),
            "fetch-jd": ("jobs_fetched", "jd_fetched"),
            "fetch": ("jobs_fetched", "jd_fetched"),
            "scrape": ("jobs_fetched", "jd_fetched"),
            "triage": ("jobs_approved", "triaged_in", "jobs_hitl", "jobs_evaluated"),
            "build_cv": ("cvs_built", "cvs_generated"),
            "build-cv": ("cvs_built", "cvs_generated"),
            "resume": ("cvs_built", "cvs_generated"),
            "apply": ("applied", "hitl_pending", "hitl", "dry_run_count"),
        }
        for stage_key, stage_data in nested_stages:
            for metric_key in stage_headlines.get(stage_key, ()):
                val = stage_data.get(metric_key)
                if metric_key not in summary and _is_summary_scalar(val):
                    summary[metric_key] = val
            for err_key in ("errors", "jobs_failed", "emails_failed", "cvs_failed", "failed"):
                err_val = stage_data.get(err_key)
                if isinstance(err_val, (int, float)) and not isinstance(err_val, bool):
                    has_error_key = True
                    total_errors += int(err_val)
        if has_error_key and total_errors > 0:
            summary["errors"] = total_errors
        cost_val = raw_report.get("total_cost_usd")
        if _is_summary_scalar(cost_val):
            summary["total_cost_usd"] = cost_val
        return dict(list(summary.items())[:8])

    for key in _SUMMARY_METRIC_PRIORITY:
        if key in raw_report and _is_summary_scalar(raw_report[key]):
            summary[key] = raw_report[key]
            if len(summary) >= 6:
                break

    if not summary:
        for key, val in raw_report.items():
            if key in ("duration_s", "duration_seconds"):
                continue
            if _is_summary_scalar(val):
                summary[str(key)] = val
                if len(summary) >= 6:
                    break
    return summary


def _is_transport_noise_logger(logger_name: Any) -> bool:
    if not isinstance(logger_name, str) or not logger_name.strip():
        return False
    return bool(_NOISY_TRANSPORT_LOGGER_RE.match(logger_name.strip()))


def _normalize_log_level(level: Any) -> str:
    upper = str(level or "").strip().upper()
    if upper == "WARN":
        return "WARNING"
    if upper in ("CRITICAL", "FATAL"):
        return "ERROR"
    return upper or "INFO"


def _parse_log_level_filter(level: str | None) -> str | None:
    if level is None:
        return None
    cleaned = level.strip().upper()
    if not cleaned or cleaned == "ALL":
        return None
    if cleaned not in _ALLOWED_LOG_LEVEL_FILTERS:
        allowed = ", ".join(sorted(_ALLOWED_LOG_LEVEL_FILTERS))
        raise ValueError(f"Parâmetro 'level' inválido: {level!r}. Valores aceitos: {allowed}")
    if cleaned == "WARN":
        return "WARNING"
    if cleaned in ("CRITICAL", "FATAL"):
        return "ERROR"
    return cleaned


def _entry_matches_level(entry: dict[str, Any], level_filter: str | None) -> bool:
    if level_filter is None:
        return True
    norm = _normalize_log_level(entry.get("level"))
    if level_filter == "INFO+":
        return norm != "DEBUG"
    if level_filter == "WARNING+":
        return norm in ("WARNING", "ERROR")
    return norm == level_filter


def _entry_matches_query(entry: dict[str, Any], needle_lower: str) -> bool:
    for key in ("message", "event", "logger", "ts", "exc_info"):
        val = entry.get(key)
        if isinstance(val, str) and needle_lower in val.casefold():
            return True
    raw_val = entry.get("raw")
    if raw_val is not None:
        raw_text = raw_val if isinstance(raw_val, str) else json.dumps(raw_val, ensure_ascii=False, default=str)
        if needle_lower in raw_text.casefold():
            return True
    extras_payload: dict[str, Any] = {}
    for key, val in entry.items():
        if key in ("ts", "level", "logger", "message", "event", "exc_info", "raw") or val is None:
            continue
        extras_payload[key] = val
    if extras_payload:
        try:
            serialized = json.dumps(extras_payload, ensure_ascii=False, default=str)
            if needle_lower in serialized.casefold():
                return True
        except Exception:
            pass
    return False


def _sum_session_jsonl_cost(jsonl_path: Path) -> float:
    """Soma o custo em USD diretamente de ``session.jsonl`` como fallback quando ausente no DB."""
    if not jsonl_path.is_file():
        return 0.0
    parsed_entries: list[dict[str, Any]] = []
    step_cost_job_keys: set[str] = set()
    try:
        with jsonl_path.open(encoding="utf-8", errors="replace") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                event_name = str(entry.get("event") or entry.get("message") or "").strip()
                if event_name == "apply: custo passo":
                    step_cost_job_keys.add(str(entry.get("job_id") or "__session__"))
                parsed_entries.append(entry)
    except OSError:
        return 0.0

    total = 0.0
    for entry in parsed_entries:
        event_name = str(entry.get("event") or entry.get("message") or "").strip()
        if event_name == "apply: resumo da execução do agente":
            job_key = str(entry.get("job_id") or "__session__")
            if job_key in step_cost_job_keys:
                continue
        if event_name and event_name not in _SESSION_COST_EVENTS:
            # Ainda aceita entradas que declarem cost_usd explicitamente.
            if "cost_usd" not in entry and not (
                isinstance(entry.get("usage"), dict)
                and any(k in entry["usage"] for k in ("cost", "total_cost", "cost_usd"))
            ):
                continue
        cost_usd, _in_tok, _out_tok, _cached = _extract_tokens_and_cost(entry)
        if cost_usd is not None and cost_usd > 0:
            total += cost_usd
    return round(total, 8)


def list_sessions(settings: Settings, *, limit: int = 30) -> list[dict[str, Any]]:
    """Lista sessões gravadas em ``SESSION_LOGS_DIR``, da mais recente para a mais antiga."""
    logs_dir = settings.SESSION_LOGS_DIR
    if not logs_dir.is_dir():
        return []

    dirs = sorted(
        (p for p in logs_dir.iterdir() if p.is_dir()),
        key=lambda p: p.name,
        reverse=True,
    )
    selected_dirs = dirs[: max(1, min(limit, 200))]
    db_costs: dict[str, float] = {}
    if selected_dirs:
        try:
            with JobRepository(settings.DB_PATH) as repo:
                db_costs = repo.get_sessions_costs([p.name for p in selected_dirs])
        except Exception:
            db_costs = {}

    items: list[dict[str, Any]] = []
    for folder in selected_dirs:
        jsonl_path = folder / "session.jsonl"
        pages_dir = folder / "pages"
        artifacts_count = len(list(pages_dir.glob("*.json"))) if pages_dir.is_dir() else 0
        line_count = 0
        size_bytes = 0
        has_jsonl = jsonl_path.is_file()
        if has_jsonl:
            size_bytes = jsonl_path.stat().st_size
            with jsonl_path.open(encoding="utf-8", errors="replace") as fh:
                line_count = sum(1 for _ in fh)
        session_cost = float(db_costs.get(folder.name, 0.0) or 0.0)
        if session_cost <= 0.0 and has_jsonl:
            session_cost = _sum_session_jsonl_cost(jsonl_path)
        report_doc = _read_session_report(folder)
        raw_steps = report_doc.get("steps") if isinstance(report_doc, dict) else None
        steps_list = [str(s) for s in raw_steps] if isinstance(raw_steps, list) else []
        items.append(
            {
                "session_id": folder.name,
                "has_jsonl": has_jsonl,
                "line_count": line_count,
                "size_bytes": size_bytes,
                "artifacts_count": artifacts_count,
                "modified_at": folder.stat().st_mtime,
                "cost_usd": round(session_cost, 8),
                "has_report": report_doc is not None,
                "step": (
                    str(report_doc["step"])
                    if isinstance(report_doc, dict) and report_doc.get("step")
                    else None
                ),
                "steps": steps_list,
                "status": (
                    str(report_doc["status"])
                    if isinstance(report_doc, dict) and report_doc.get("status")
                    else None
                ),
                "duration_seconds": (
                    _opt_finite_float(report_doc.get("duration_seconds"))
                    if isinstance(report_doc, dict)
                    else None
                ),
                "summary_metrics": _extract_session_summary_metrics(report_doc),
            }
        )
    return items


def _opt_finite_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


async def fetch_openrouter_credits(
    settings: Settings,
    *,
    timeout: float = 4.0,
) -> dict[str, Any]:
    """Consulta sob demanda os créditos/uso atuais na OpenRouter sem nunca lançar exceção."""
    api_key = settings.OPENROUTER_API_KEY.get_secret_value().strip()
    if not api_key:
        return {
            "configured": False,
            "available": False,
            "error": "OPENROUTER_API_KEY não configurada.",
        }

    url = "https://openrouter.ai/api/v1/credits"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url, headers=headers)
        if resp.status_code >= 400:
            detail = f"HTTP {resp.status_code}"
            try:
                err_payload = resp.json()
                if isinstance(err_payload, dict):
                    err_obj = err_payload.get("error")
                    if isinstance(err_obj, dict) and err_obj.get("message"):
                        detail = f"HTTP {resp.status_code}: {err_obj['message']}"
                    elif isinstance(err_obj, str) and err_obj.strip():
                        detail = f"HTTP {resp.status_code}: {err_obj.strip()}"
            except Exception:
                pass
            return {
                "configured": True,
                "available": False,
                "error": detail,
            }

        payload = resp.json()
        data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else payload
        if not isinstance(data, dict):
            return {
                "configured": True,
                "available": False,
                "error": "Resposta inesperada da OpenRouter.",
            }

        total_credits = _opt_finite_float(data.get("total_credits"))
        total_usage = _opt_finite_float(data.get("total_usage"))
        remaining_credits = _opt_finite_float(data.get("remaining_credits"))
        if remaining_credits is None and total_credits is not None and total_usage is not None:
            remaining_credits = round(total_credits - total_usage, 8)

        return {
            "configured": True,
            "available": True,
            "total_credits": total_credits,
            "total_usage": total_usage,
            "remaining_credits": remaining_credits,
            "limit": _opt_finite_float(data.get("limit")),
            "limit_remaining": _opt_finite_float(data.get("limit_remaining")),
            "usage_daily": _opt_finite_float(data.get("usage_daily")),
            "usage_weekly": _opt_finite_float(data.get("usage_weekly")),
            "usage_monthly": _opt_finite_float(data.get("usage_monthly")),
            "is_free_tier": (
                bool(data["is_free_tier"]) if isinstance(data.get("is_free_tier"), bool) else None
            ),
            "error": None,
        }
    except Exception as exc:
        return {
            "configured": True,
            "available": False,
            "error": str(exc),
        }


def read_session_logs(
    settings: Settings,
    session_id: str,
    *,
    limit: int = 400,
    offset: int = 0,
    level: str | None = None,
    q: str | None = None,
    hide_transport_noise: bool = False,
) -> dict[str, Any]:
    """Lê e filtra entradas do ``session.jsonl`` de uma sessão no servidor."""
    safe_id = _validate_session_id(session_id)
    session_dir = (settings.SESSION_LOGS_DIR / safe_id).resolve()
    root = settings.SESSION_LOGS_DIR.resolve()
    if not session_dir.is_relative_to(root) or not session_dir.is_dir():
        raise FileNotFoundError(safe_id)

    parsed_level = _parse_log_level_filter(level)
    needle = q.strip().casefold() if isinstance(q, str) and q.strip() else None
    clamped_offset = max(0, offset)
    clamped_limit = max(1, min(limit, 1000))

    jsonl_path = session_dir / "session.jsonl"
    all_entries: list[dict[str, Any]] = []
    if jsonl_path.is_file():
        with jsonl_path.open(encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                raw_line = raw.strip()
                if not raw_line:
                    continue
                try:
                    parsed = json.loads(raw_line)
                    all_entries.append(parsed if isinstance(parsed, dict) else {"raw": parsed})
                except json.JSONDecodeError:
                    all_entries.append({"raw": raw_line})

    unfiltered_total = len(all_entries)
    noise_count = 0
    entries_after_noise: list[dict[str, Any]] = []
    for entry in all_entries:
        is_noise = _is_transport_noise_logger(entry.get("logger"))
        if is_noise:
            noise_count += 1
            if hide_transport_noise:
                continue
        entries_after_noise.append(entry)

    level_counts: dict[str, int] = {
        "INFO+": 0,
        "ALL": len(entries_after_noise),
        "DEBUG": 0,
        "INFO": 0,
        "WARNING": 0,
        "ERROR": 0,
    }
    for entry in entries_after_noise:
        norm = _normalize_log_level(entry.get("level"))
        if norm in level_counts:
            level_counts[norm] += 1
        if norm in ("INFO", "WARNING", "ERROR"):
            level_counts["INFO+"] += 1

    filtered_entries: list[dict[str, Any]] = []
    for entry in entries_after_noise:
        if not _entry_matches_level(entry, parsed_level):
            continue
        if needle is not None and not _entry_matches_query(entry, needle):
            continue
        filtered_entries.append(entry)

    total = len(filtered_entries)
    page_entries = filtered_entries[clamped_offset : clamped_offset + clamped_limit]
    has_more = (clamped_offset + len(page_entries)) < total

    return {
        "session_id": safe_id,
        "total": total,
        "unfiltered_total": unfiltered_total,
        "offset": clamped_offset,
        "limit": clamped_limit,
        "has_more": has_more,
        "filtered_noise_count": noise_count,
        "level_counts": level_counts,
        "entries": page_entries,
    }


def read_session_detail(
    settings: Settings,
    session_id: str,
    *,
    limit: int = 400,
    offset: int = 0,
    level: str | None = None,
    q: str | None = None,
    hide_transport_noise: bool = False,
) -> dict[str, Any]:
    """Lê relatório estruturado (``report.json``), logs filtráveis e artefatos de uma sessão."""
    safe_id = _validate_session_id(session_id)
    session_dir = (settings.SESSION_LOGS_DIR / safe_id).resolve()
    root = settings.SESSION_LOGS_DIR.resolve()
    if not session_dir.is_relative_to(root) or not session_dir.is_dir():
        raise FileNotFoundError(safe_id)

    logs_payload = read_session_logs(
        settings,
        safe_id,
        limit=limit,
        offset=offset,
        level=level,
        q=q,
        hide_transport_noise=hide_transport_noise,
    )
    report_doc = _read_session_report(session_dir)

    pages_dir = session_dir / "pages"
    artifacts: list[str] = []
    if pages_dir.is_dir():
        artifacts = sorted(p.name for p in pages_dir.iterdir() if p.is_file())

    return {
        "session_id": safe_id,
        "has_report": report_doc is not None,
        "report": report_doc,
        "total_lines": logs_payload["unfiltered_total"],
        "total": logs_payload["total"],
        "unfiltered_total": logs_payload["unfiltered_total"],
        "offset": logs_payload["offset"],
        "limit": logs_payload["limit"],
        "has_more": logs_payload["has_more"],
        "filtered_noise_count": logs_payload["filtered_noise_count"],
        "level_counts": logs_payload["level_counts"],
        "entries": logs_payload["entries"],
        "artifacts": artifacts,
    }


def read_session_artifact(
    settings: Settings, session_id: str, artifact_name: str
) -> Any:
    """Lê um artefato JSON salvo em ``pages/`` dentro de uma sessão."""
    safe_id = _validate_session_id(session_id)
    safe_art = _validate_session_id(artifact_name)
    pages_dir = (settings.SESSION_LOGS_DIR / safe_id / "pages").resolve()
    target = (pages_dir / safe_art).resolve()
    if not target.is_relative_to(pages_dir) or not target.is_file():
        raise FileNotFoundError(safe_art)
    return json.loads(target.read_text(encoding="utf-8"))


def launch_browser_session(
    settings: Settings,
    *,
    url: str = "https://www.linkedin.com/jobs/",
    cdp_port: int | None = None,
) -> dict[str, Any]:
    """Abre (ou reutiliza via CDP) o Chromium persistente dedicado em janela normal."""
    from src.browser_cdp import open_cdp_tab, probe_cdp_url

    effective_port = int(cdp_port if cdp_port is not None else getattr(settings, "BROWSER_CDP_PORT", 9222))
    active_cdp = probe_cdp_url(effective_port)
    if active_cdp is not None:
        if url:
            open_cdp_tab(active_cdp, url)
        return {
            "launched": False,
            "reused": True,
            "pid": None,
            "url": url,
            "cdp_url": active_cdp,
        }

    exec_path = settings.CHROMIUM_EXECUTABLE_PATH
    if exec_path is None or not exec_path.exists():
        raise FileNotFoundError(
            "CHROMIUM_EXECUTABLE_PATH não configurado ou inexistente para abertura direta."
        )
    settings.CHROMIUM_USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
    from src.agent.applicator import _ensure_chromium_pt_br_preferences

    _ensure_chromium_pt_br_preferences(settings.CHROMIUM_USER_DATA_DIR)
    cmd = [
        str(exec_path),
        f"--user-data-dir={settings.CHROMIUM_USER_DATA_DIR}",
        "--lang=pt-BR",
        "--password-store=basic",
        "--disable-blink-features=AutomationControlled",
        f"--remote-debugging-port={effective_port}",
    ]
    if url:
        cmd.append(url)

    env = os.environ.copy()
    env.setdefault("LANGUAGE", "pt_BR:pt")
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return {
        "launched": True,
        "reused": False,
        "pid": proc.pid,
        "url": url,
        "cdp_url": f"http://127.0.0.1:{effective_port}",
    }
