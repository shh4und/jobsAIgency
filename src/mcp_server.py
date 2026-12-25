"""Servidor MCP (``mcp 2.x`` / ``MCPServer``) para auditoria e controle do pipeline."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from src.config import JobStatus, Settings, get_settings
from src.db import JobRepository
from src.ingestion.gmail_client import ingest_job_alerts
from src.resume.matcher_bridge import build_resumes_for_triaged_jobs
from src.scraper.jd_extractor import fetch_pending_jds
from src.triage.classifier import triage_fetched_jobs

FastMCP = MCPServer
mcp = MCPServer(
    name="job-agent",
    instructions=(
        "Ferramentas de auditoria, revisão Human-in-the-Loop (HITL) e disparo "
        "controlado das etapas do pipeline job-agent."
    ),
)

_SETTINGS_OVERRIDE: Settings | None = None
_VALID_PIPELINE_STEPS = frozenset({"ingest", "fetch-jd", "triage", "build-cv"})


def configure_mcp_settings(settings: Settings | None) -> None:
    """Define (ou limpa com ``None``) o ``Settings`` usado pelas tools MCP."""
    global _SETTINGS_OVERRIDE
    _SETTINGS_OVERRIDE = settings


def _resolve_settings() -> Settings:
    return _SETTINGS_OVERRIDE if _SETTINGS_OVERRIDE is not None else get_settings()


@mcp.tool()
def get_pipeline_summary() -> dict[str, Any]:
    """Retorna contagem de vagas por status e médias de match_score e ats_score."""
    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        summary = repo.get_pipeline_summary()
    summary["max_daily_applications"] = settings.MAX_DAILY_APPLICATIONS
    return summary


@mcp.tool()
def list_hitl_jobs() -> list[dict[str, Any]]:
    """Lista vagas em HITL_PENDING com dados essenciais para revisão humana."""
    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        jobs = repo.list_by_status(JobStatus.HITL_PENDING)

    return [
        {
            "id": job.id,
            "title": job.title,
            "company": job.company,
            "match_score": job.match_score,
            "ats_score": job.ats_score,
            "hitl_reason": job.hitl_reason,
            "hitl_url": job.hitl_url,
            "pdf_path": str(job.pdf_path) if job.pdf_path else None,
            "canonical_url": job.canonical_url,
        }
        for job in jobs
    ]


@mcp.tool()
def mark_job_status(job_id: str, status: str, notes: str = "") -> dict[str, Any]:
    """Atualiza manualmente o status de uma vaga após revisão humana."""
    raw_status = status.strip().upper()
    try:
        target_status = JobStatus(raw_status)
    except ValueError as exc:
        valid = ", ".join(s.value for s in JobStatus)
        raise ValueError(f"Status inválido: {status!r}. Valores aceitos: {valid}") from exc

    settings = _resolve_settings()
    cleaned_notes = notes.strip()
    with JobRepository(settings.DB_PATH) as repo:
        existing = repo.get_job(job_id)
        if existing is None:
            raise ValueError(f"Vaga não encontrada: {job_id}")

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

    return {
        "updated": True,
        "job_id": job_id,
        "status": target_status.value,
        "notes": cleaned_notes,
    }


@mcp.tool()
async def trigger_pipeline_step(step: str, limit: int = 5) -> dict[str, Any]:
    """Dispara uma etapa do pipeline: ingest, fetch-jd, triage ou build-cv."""
    normalized = step.strip().lower()
    if normalized not in _VALID_PIPELINE_STEPS:
        valid = ", ".join(sorted(_VALID_PIPELINE_STEPS))
        raise ValueError(f"Etapa inválida: {step!r}. Use uma de: {valid}")
    if limit < 1:
        raise ValueError("limit deve ser >= 1")

    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        if normalized == "ingest":
            report = await ingest_job_alerts(
                settings=settings,
                repository=repo,
                max_emails=limit,
            )
        elif normalized == "fetch-jd":
            report = await fetch_pending_jds(
                settings=settings,
                repository=repo,
                max_jobs=limit,
            )
        elif normalized == "triage":
            report = await triage_fetched_jobs(
                settings=settings,
                repository=repo,
                max_jobs=limit,
            )
        else:
            report = await build_resumes_for_triaged_jobs(
                settings=settings,
                repository=repo,
                max_jobs=limit,
            )
        db_totals = {s.value: c for s, c in repo.count_by_status().items()}

    return {
        "step": normalized,
        "limit": limit,
        "report": report.as_dict(),
        "db_totals": db_totals,
    }


def run_mcp_stdio() -> None:
    """Inicia o servidor MCP no transporte stdio."""
    mcp.run(transport="stdio")
