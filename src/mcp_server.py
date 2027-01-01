"""Servidor MCP (``mcp 2.x`` / ``MCPServer``) do job-agent — Modo Coding Agent.

Expõe ferramentas 100% determinísticas (sem chamadas LLM internas) para que um
Coding Agent externo (Claude Code, Codex, Antigravity, Cursor, Copilot) atue
como o cérebro de IA do pipeline, enquanto o job-agent valida, calcula scores,
persiste em ``data/jobs.db`` / ``data/perfil.json`` e renderiza PDFs nativamente.

Pode ser usado:
- Como servidor MCP via stdio: ``uv run main.py mcp`` ou ``uv run python -m src.mcp_server``
- Como CLI determinístico (``job-agent-tool``): ``uv run main.py tool <ferramenta> [args]``
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import logging
import sys
import uuid
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pypdf import PdfReader

from src.config import (
    CandidateProfile,
    JobStatus,
    Settings,
    get_settings,
    load_candidate_profile,
)
from src.db import JobRepository
from src.ingestion.gmail_client import ingest_job_alerts
from src.llm.transports import is_agent_mode
from src.resume.engine.ats import compute_ats_score
from src.resume.engine.cover_letter import sanitize_cover_letter_text
from src.resume.engine.ingestion import parse_resume_upload
from src.resume.engine.interview_prep import InterviewPrepData
from src.resume.engine.language import detect_job_language
from src.resume.engine.prompts import AI_PHRASE_BLACKLIST
from src.resume.engine.renderer import DEFAULT_TEMPLATE_SETTINGS, NativePdfRenderer
from src.resume.engine.resume_preservation import (
    finalize_ai_resume,
    grounding_review_warnings,
)
from src.resume.engine.safety_nets import (
    preserve_original_skills,
    preserve_personal_info,
    protect_custom_sections,
    restore_original_dates,
)
from src.resume.engine.schemas import (
    ResumeData,
    has_meaningful_resume_content,
    normalize_resume_data,
)
from src.resume.engine.service import NativeResumeEngine
from src.resume.engine.tailor import (
    analyze_keyword_gaps,
    calculate_keyword_match,
    validate_master_alignment,
)
from src.resume.engine.text_match import keyword_in_text
from src.resume.engine.writing_quality import writing_report
from src.resume.matcher_bridge import (
    _cleanup_obsolete_pdf,
    _extract_ats_summary,
    _write_and_validate_pdf,
    build_resume_pdf_filename,
    build_resumes_for_triaged_jobs,
    sanitize_headline_title,
)
from src.scraper.jd_extractor import fetch_pending_jds
from src.server.master_resumes import (
    get_master_resume_slot,
    list_master_resume_slots,
    normalize_master_slot,
)
from src.server.services import (
    create_manual_job,
    find_possible_duplicate,
    list_jobs_filtered,
    read_candidate_profile,
    save_candidate_profile as _save_candidate_profile_service,
    serialize_job,
)
from src.triage.classifier import triage_fetched_jobs

logger = logging.getLogger("job_agent.mcp")

FastMCP = MCPServer

INSTRUCTIONS = """\
job-agent é um orquestrador determinístico de vagas, currículos, cartas de
apresentação, preparação para entrevista e Q&A de formulários. No Modo Coding
Agent (LLM_PROVIDER=agent), VOCÊ é o modelo de IA: você analisa vagas, adapta
currículos, escreve cover letters e prepara entrevistas; estas ferramentas
validam, pontuam (ATS e qualidade de escrita), persistem em data/jobs.db /
data/perfil.json e renderizam PDFs nativamente (Typst Rust / Playwright).

Nenhuma ferramenta aqui apaga vagas ou currículos. Ferramentas de escrita
(save_*, mark_job_status) sobrescrevem o alvo especificado — leia primeiro.

Fluxo típico:
1. get_agent_status / get_pipeline_summary para inspecionar o estado atual.
2. Etapas determinísticas: trigger_pipeline_step(step="ingest" ou "fetch-jd").
3. Perfil e Master CVs: extract_document_text -> get_resume_schema ->
   save_master_resume (slots "pt" e "en"); get_profile_schema ->
   save_candidate_profile.
4. Triagem: list_jobs(status="JD_FETCHED") -> get_job + get_candidate_profile ->
   save_triage_result (decision: APPROVE | REJECT | HITL).
5. Adaptação de CV: list_jobs(status="TRIAGED_IN") -> get_job +
   get_master_resume -> (opcional) validate_tailored_resume ->
   save_tailored_resume (valida preservação, pontua ATS/escrita, salva e gera
   PDF) -> verify_tailored_resume (refinamento em 2 rodadas de escrita).
6. Career Kit: save_cover_letter e save_interview_prep.
7. Q&A e HITL: list_form_questions -> save_form_question_answer;
   list_hitl_jobs -> mark_job_status.
"""

_READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
_ADDITIVE = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=False,
)
_WRITE_OVERWRITE = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
_OPEN_WORLD = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=True,
)

_SETTINGS_OVERRIDE: Settings | None = None
_VALID_PIPELINE_STEPS = frozenset({"ingest", "fetch-jd", "triage", "build-cv"})
_VALID_TRIAGE_DECISIONS = frozenset({"APPROVE", "REJECT", "HITL"})
_AGENT_MODEL_TAG = "coding-agent"


def configure_mcp_settings(settings: Settings | None) -> None:
    """Define (ou limpa com ``None``) o ``Settings`` usado pelas tools MCP."""
    global _SETTINGS_OVERRIDE
    _SETTINGS_OVERRIDE = settings


def _resolve_settings() -> Settings:
    return _SETTINGS_OVERRIDE if _SETTINGS_OVERRIDE is not None else get_settings()


def _load_profile_safe(settings: Settings) -> CandidateProfile | None:
    if not settings.PROFILE_PATH.is_file():
        return None
    try:
        return load_candidate_profile(settings.PROFILE_PATH)
    except Exception:
        return None


def _normalize_job_keywords(raw: dict[str, Any] | None, job_title: str | None = None, company: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}
    out: dict[str, Any] = {}
    for field in (
        "required_skills",
        "preferred_skills",
        "keywords",
        "experience_requirements",
        "education_requirements",
        "key_responsibilities",
    ):
        val = raw.get(field)
        if isinstance(val, list):
            out[field] = [str(item).strip() for item in val if isinstance(item, str) and str(item).strip()]
        else:
            out[field] = []
    out["company"] = str(raw.get("company") or company or "").strip()
    out["role"] = str(raw.get("role") or job_title or "").strip()
    out["seniority_level"] = str(raw.get("seniority_level") or "").strip()
    try:
        out["experience_years"] = int(raw.get("experience_years") or 0)
    except (TypeError, ValueError):
        out["experience_years"] = 0
    return out


def _resolve_master_record(
    repo: JobRepository,
    *,
    requested_slot: str | None,
    language: str,
) -> dict[str, Any]:
    preferred = (
        normalize_master_slot(requested_slot)
        if requested_slot and requested_slot.strip()
        else ("en" if language.lower().startswith("en") else "pt")
    )
    rec = repo.get_master_resume(preferred)
    if rec and has_meaningful_resume_content(rec.get("structured_data") or {}):
        return rec
    other = "pt" if preferred == "en" else "en"
    fallback = repo.get_master_resume(other)
    if fallback and has_meaningful_resume_content(fallback.get("structured_data") or {}):
        return fallback
    raise ValueError(
        f"Nenhum Master CV estruturado encontrado em jobs.db (tentado slot '{preferred}' e '{other}'). "
        "Cadastre e salve um Master CV com save_master_resume antes de adaptar currículos."
    )


def _check_forbidden_skills(
    structured_data: dict[str, Any],
    forbidden_skills: list[str] | tuple[str, ...],
) -> list[str]:
    if not forbidden_skills:
        return []
    blob = json.dumps(structured_data, ensure_ascii=False)
    return [skill for skill in forbidden_skills if skill.strip() and keyword_in_text(skill, blob)]


def _evaluate_tailored_candidate(
    *,
    master_data: dict[str, Any],
    candidate_data: dict[str, Any],
    language: str,
    job_keywords: dict[str, Any] | None,
    forbidden_skills: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Executa preservação, safety nets, alinhamento, escrita e ATS sem tocar no banco."""
    normalized_master = normalize_resume_data(master_data)
    normalized_candidate = normalize_resume_data(candidate_data)

    # Aplica reparos determinísticos seguros em uma cópia para oferecer como repaired_resume_data
    repaired = copy.deepcopy(normalized_candidate)
    repaired, _pi_restored = preserve_personal_info(normalized_master, repaired)
    repaired = restore_original_dates(normalized_master, repaired)
    repaired = preserve_original_skills(normalized_master, repaired)
    repaired = protect_custom_sections(normalized_master, repaired)
    repaired = finalize_ai_resume(normalized_master, repaired)

    alignment = validate_master_alignment(repaired, normalized_master)
    violations: list[dict[str, Any]] = [v.model_dump() for v in alignment.violations]

    forbidden_hits = _check_forbidden_skills(repaired, forbidden_skills)
    for hit in forbidden_hits:
        violations.append(
            {
                "code": "FORBIDDEN_SKILL",
                "section": "resume",
                "detail": f"Skill proibida em strict_constraints.never_claim_skills encontrada no currículo: {hit}",
                "severity": "error",
            }
        )

    hard_violations = [v for v in violations if v.get("severity", "error") == "error"]
    grounding_warnings = grounding_review_warnings(normalized_master, repaired)

    lang_code = "en" if language.lower().startswith("en") else "pt"
    writing = writing_report(repaired, language=lang_code, ai_phrases=AI_PHRASE_BLACKLIST)

    ats_details: dict[str, Any] | None = None
    ats_score: float | None = None
    missing_keywords: list[str] = []
    injectable_keywords: list[str] = []

    has_any_kw = bool(
        job_keywords
        and any(
            job_keywords.get(k)
            for k in ("required_skills", "preferred_skills", "keywords")
        )
    )
    if has_any_kw and job_keywords is not None:
        gap = analyze_keyword_gaps(job_keywords, repaired, normalized_master)
        missing_keywords = list(gap.missing_keywords)
        injectable_keywords = list(gap.injectable_keywords)
        kw_pct = calculate_keyword_match(repaired, job_keywords)
        ats_details = compute_ats_score(
            repaired,
            job_keywords,
            kw_pct,
            missing_keywords,
            injectable_keywords,
        )
        ats_score = float(ats_details.get("overall_score", 0.0))

    issues: list[str] = []
    if hard_violations:
        issues.append("alignment_violations")
    if not has_any_kw:
        issues.append("no_job_keywords")
    if injectable_keywords:
        issues.append("injectable_keywords")
    if any(f.severity == "hard" for f in writing.findings) or writing.score < 85:
        issues.append("weak_writing")

    return {
        "valid": len(hard_violations) == 0,
        "violations": violations,
        "grounding_warnings": grounding_warnings,
        "writing": writing.model_dump(),
        "ats_score": ats_score,
        "ats_details": ats_details,
        "missing_keywords": missing_keywords,
        "injectable_keywords": injectable_keywords,
        "issues": issues,
        "repaired_resume_data": repaired,
    }


def _count_pdf_pages(pdf_bytes_or_path: bytes | Path) -> int | None:
    try:
        if isinstance(pdf_bytes_or_path, Path):
            reader = PdfReader(str(pdf_bytes_or_path))
        else:
            reader = PdfReader(io.BytesIO(pdf_bytes_or_path))
        return len(reader.pages)
    except Exception:
        return None


# =========================================================================== #
# 1. Status, Resumo e Configuração
# =========================================================================== #


def get_pipeline_summary() -> dict[str, Any]:
    """Retorna contagem de vagas por status e médias de match_score e ats_score."""
    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        summary = repo.get_pipeline_summary()
    summary["max_daily_applications"] = settings.MAX_DAILY_APPLICATIONS
    return summary


def get_agent_status() -> dict[str, Any]:
    """Retorna diagnóstico completo do ambiente para o Coding Agent iniciar trabalho."""
    settings = _resolve_settings()
    profile_exists = settings.PROFILE_PATH.is_file()
    profile_valid = False
    profile_error: str | None = None
    if profile_exists:
        try:
            load_candidate_profile(settings.PROFILE_PATH)
            profile_valid = True
        except Exception as exc:
            profile_error = str(exc)

    with JobRepository(settings.DB_PATH) as repo:
        pipeline = repo.get_pipeline_summary()
        masters = list_master_resume_slots(repo, settings)
        question_counts = repo.count_form_questions_by_status()

    return {
        "llm_provider": getattr(settings, "LLM_PROVIDER", "openrouter"),
        "agent_mode": is_agent_mode(settings),
        "db_path": str(settings.DB_PATH),
        "resumes_dir": str(settings.RESUMES_DIR),
        "pdf_engine": getattr(settings, "PDF_ENGINE", "auto"),
        "triage_min_score": settings.TRIAGE_MIN_SCORE,
        "triage_max_required_years": settings.TRIAGE_MAX_REQUIRED_YEARS,
        "max_daily_applications": settings.MAX_DAILY_APPLICATIONS,
        "profile": {
            "path": str(settings.PROFILE_PATH),
            "exists": profile_exists,
            "valid": profile_valid,
            "error": profile_error,
        },
        "master_resumes": {
            "ready_count": masters["ready_count"],
            "needs_review_count": masters["needs_review_count"],
            "slots": [
                {
                    "slot": s["slot"],
                    "language": s["language"],
                    "status": s["status"],
                    "is_reviewed": s["is_reviewed"],
                    "has_raw_text": s["has_raw_text"],
                    "has_structured_data": s["has_structured_data"],
                    "source_filename": s["source_filename"],
                }
                for s in masters["slots"]
            ],
        },
        "pipeline": pipeline,
        "form_questions": question_counts,
    }


# =========================================================================== #
# 2. Vagas (Leitura, Criação, HITL, Status & Etapas Determinísticas)
# =========================================================================== #


def list_jobs(
    status: str = "ALL",
    platform: str = "all",
    query: str = "",
    has_pdf: str = "all",
    limit: int = 25,
    offset: int = 0,
) -> dict[str, Any]:
    """Lista vagas do SQLite com filtros de status, plataforma, busca e paginação."""
    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        return list_jobs_filtered(
            repo,
            status=status,
            platform=platform,
            query=query,
            has_pdf=has_pdf,
            limit=limit,
            offset=offset,
        )


def get_job(job_id: str) -> dict[str, Any]:
    """Retorna os detalhes completos de uma vaga, incluindo raw_jd e estado de currículo/career kit."""
    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise ValueError(f"Vaga não encontrada: {job_id}")
        dup_ref = find_possible_duplicate(repo, job)
        tailored = repo.get_tailored_resume_by_job(job_id)

    payload = serialize_job(job, include_raw_jd=True, possible_duplicate_of=dup_ref)
    payload["detected_language"] = detect_job_language(job.title, job.raw_jd or "")
    payload["has_tailored_resume"] = tailored is not None
    payload["tailored_resume_id"] = tailored["id"] if tailored else None
    payload["has_cover_letter"] = bool(tailored and (tailored.get("cover_letter") or "").strip())
    payload["has_interview_prep"] = bool(tailored and tailored.get("interview_prep"))
    return payload


def add_job(
    url: str,
    raw_jd: str = "",
    title: str = "",
    company: str = "",
    initial_status: str = "",
    expires_at: str = "",
    overwrite_existing: bool = False,
) -> dict[str, Any]:
    """Adiciona (ou sobrescreve se overwrite_existing=True) uma vaga manualmente em jobs.db."""
    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        return create_manual_job(
            repo,
            url=url,
            raw_jd=raw_jd or None,
            title=title or None,
            company=company or None,
            initial_status=initial_status or None,
            expires_at=expires_at or None,
            overwrite_existing=overwrite_existing,
        )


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
                    "mova para TRIAGED_IN e gere o currículo primeiro."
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


async def trigger_pipeline_step(step: str, limit: int = 5) -> dict[str, Any]:
    """Dispara uma etapa do pipeline: ingest, fetch-jd, triage ou build-cv."""
    normalized = step.strip().lower()
    if normalized not in _VALID_PIPELINE_STEPS:
        valid = ", ".join(sorted(_VALID_PIPELINE_STEPS))
        raise ValueError(f"Etapa inválida: {step!r}. Use uma de: {valid}")
    if limit < 1:
        raise ValueError("limit deve ser >= 1")

    settings = _resolve_settings()
    if is_agent_mode(settings) and normalized in ("triage", "build-cv"):
        raise ValueError(
            f"Modo Coding Agent ativo (LLM_PROVIDER=agent): execute '{normalized}' "
            "usando as ferramentas determinísticas (save_triage_result / save_tailored_resume) "
            "em vez de chamar API LLM. Etapas determinísticas disponíveis: ingest, fetch-jd."
        )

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


# =========================================================================== #
# 3. Triagem (O Coding Agent avalia; a tool valida e persiste)
# =========================================================================== #


def save_triage_result(
    job_id: str,
    decision: str,
    match_score: float,
    reasoning: str,
    missing_requirements: list[str] | None = None,
    hitl_reason: str = "",
    title: str = "",
    company: str = "",
) -> dict[str, Any]:
    """Persiste a decisão de triagem de uma vaga (APPROVE -> TRIAGED_IN, REJECT -> TRIAGED_OUT, HITL -> HITL_PENDING)."""
    norm_decision = decision.strip().upper()
    if norm_decision not in _VALID_TRIAGE_DECISIONS:
        valid = ", ".join(sorted(_VALID_TRIAGE_DECISIONS))
        raise ValueError(f"Decisão inválida: {decision!r}. Use uma de: {valid}")

    score = float(match_score)
    if not 0.0 <= score <= 100.0:
        raise ValueError("match_score deve estar entre 0 e 100.")

    clean_reasoning = reasoning.strip()
    if not clean_reasoning:
        raise ValueError("reasoning é obrigatório para rastreabilidade da triagem.")

    clean_missing = [
        str(item).strip()
        for item in (missing_requirements or [])
        if isinstance(item, str) and str(item).strip()
    ]

    settings = _resolve_settings()
    if norm_decision == "APPROVE" and score < settings.TRIAGE_MIN_SCORE:
        target_status = JobStatus.TRIAGED_OUT
        effective_decision = "REJECT"
        clean_reasoning = (
            f"{clean_reasoning} [Ajustado para TRIAGED_OUT: match_score {score:.1f} "
            f"< TRIAGE_MIN_SCORE {settings.TRIAGE_MIN_SCORE:.1f}]"
        )
    elif norm_decision == "APPROVE":
        target_status = JobStatus.TRIAGED_IN
        effective_decision = "APPROVE"
    elif norm_decision == "HITL":
        target_status = JobStatus.HITL_PENDING
        effective_decision = "HITL"
    else:
        target_status = JobStatus.TRIAGED_OUT
        effective_decision = "REJECT"

    with JobRepository(settings.DB_PATH) as repo:
        existing = repo.get_job(job_id)
        if existing is None:
            raise ValueError(f"Vaga não encontrada: {job_id}")

        effective_hitl_reason = (
            (hitl_reason.strip() or clean_reasoning[:280])
            if target_status == JobStatus.HITL_PENDING
            else None
        )
        effective_hitl_url = (
            existing.hitl_url or existing.canonical_url
            if target_status == JobStatus.HITL_PENDING
            else None
        )

        repo.save_triage_result(
            job_id,
            status=target_status,
            match_score=score,
            title=title.strip() or None,
            company=company.strip() or None,
            missing_requirements=clean_missing,
            reasoning=clean_reasoning,
            hitl_reason=effective_hitl_reason,
            hitl_url=effective_hitl_url,
        )
        updated = repo.get_job(job_id)
        assert updated is not None

    return {
        "saved": True,
        "job_id": job_id,
        "decision": effective_decision,
        "status": updated.status.value,
        "match_score": updated.match_score,
        "missing_requirements": list(updated.missing_requirements),
        "triage_reasoning": updated.triage_reasoning,
        "hitl_reason": updated.hitl_reason,
    }


# =========================================================================== #
# 4. Perfil do Candidato (data/perfil.json)
# =========================================================================== #


def get_candidate_profile() -> dict[str, Any]:
    """Lê e valida data/perfil.json. Informa caso o arquivo ainda não exista."""
    settings = _resolve_settings()
    if not settings.PROFILE_PATH.is_file():
        return {
            "exists": False,
            "path": str(settings.PROFILE_PATH),
            "profile": None,
            "hint": "Use get_profile_schema para ver a estrutura e save_candidate_profile para criar data/perfil.json.",
        }
    data = read_candidate_profile(settings)
    return {
        "exists": True,
        "path": str(settings.PROFILE_PATH),
        "profile": data,
    }


def get_profile_schema() -> dict[str, Any]:
    """Retorna o JSON Schema completo de CandidateProfile (v2) para criação/edição segura."""
    return {
        "schema": CandidateProfile.model_json_schema(),
        "notes": [
            "Todos os sub-modelos usam extra='forbid': não invente chaves fora do schema.",
            "strict_constraints.never_claim_skills lista tecnologias que nunca podem ser declaradas.",
            "Campos desconhecidos devem ser perguntados ao usuário ou deixados nulos/vazios.",
        ],
    }


def save_candidate_profile(profile_data: dict[str, Any]) -> dict[str, Any]:
    """Valida CandidateProfile (Pydantic v2) e salva data/perfil.json com backup automático."""
    if not isinstance(profile_data, dict):
        raise ValueError("profile_data deve ser um objeto JSON válido.")
    settings = _resolve_settings()
    saved = _save_candidate_profile_service(settings, profile_data)
    return {
        "saved": True,
        "path": str(settings.PROFILE_PATH),
        "profile": saved,
    }


# =========================================================================== #
# 5. Documentos & Currículos Master (slots pt / en)
# =========================================================================== #


def extract_document_text(file_path: str) -> dict[str, Any]:
    """Extrai texto limpo de um arquivo local (PDF, DOCX, MD ou TXT) sem usar LLM."""
    resolved = Path(file_path).expanduser().resolve()
    if not resolved.is_file():
        raise ValueError(f"Arquivo não encontrado: {resolved}")
    raw_bytes = resolved.read_bytes()
    parsed = parse_resume_upload(
        resolved.name,
        raw_bytes,
        min_chars=1,
        short_warning_chars=None,
    )
    return {
        "file_path": str(resolved),
        "source_filename": parsed.source_filename,
        "char_count": parsed.char_count,
        "page_count": parsed.page_count,
        "content_hash": parsed.content_hash,
        "warnings": list(parsed.warnings),
        "raw_text": parsed.raw_text,
    }


def get_resume_schema() -> dict[str, Any]:
    """Retorna o JSON Schema de ResumeData, exemplo canônico e template_settings padrão."""
    return {
        "schema": ResumeData.model_json_schema(),
        "default_template_settings": copy.deepcopy(DEFAULT_TEMPLATE_SETTINGS),
        "minimal_example": {
            "personalInfo": {
                "name": "Nome Completo",
                "title": "Desenvolvedor Backend",
                "email": "email@exemplo.com",
                "phone": "+55 11 99999-9999",
                "location": "São Paulo, SP",
                "linkedin": "https://linkedin.com/in/usuario",
                "github": "https://github.com/usuario",
                "website": "",
            },
            "summary": "Resumo profissional fiel ao currículo original.",
            "workExperience": [
                {
                    "id": 1,
                    "title": "Engenheiro de Software",
                    "company": "Empresa Exemplo",
                    "location": "Remoto",
                    "years": "Jan 2023 - Presente",
                    "description": ["Desenvolveu APIs REST em Python e FastAPI."],
                }
            ],
            "education": [
                {
                    "id": 1,
                    "institution": "Universidade Exemplo",
                    "degree": "Bacharelado em Ciência da Computação",
                    "years": "2019 - 2023",
                }
            ],
            "personalProjects": [],
            "additional": {
                "technicalSkills": ["Python", "FastAPI", "PostgreSQL"],
                "languages": ["Português (Nativo)", "Inglês (Avançado)"],
                "certificationsTraining": [],
                "awards": [],
            },
        },
    }


def list_master_resumes() -> dict[str, Any]:
    """Lista os 2 slots de Master CV (pt e en) com status e resumo estruturado."""
    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        data = list_master_resume_slots(repo, settings)
    return {
        "ready_count": data["ready_count"],
        "needs_review_count": data["needs_review_count"],
        "slots": data["slots"],
    }


def get_master_resume(slot: str) -> dict[str, Any]:
    """Retorna conteúdo completo (raw_text, structured_data, template_settings) do slot 'pt' ou 'en'."""
    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        return get_master_resume_slot(repo, slot)


def save_master_resume(
    slot: str,
    structured_data: dict[str, Any],
    title: str = "",
    is_reviewed: bool = False,
    raw_text: str = "",
    template_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Valida e salva um Currículo Master estruturado no slot 'pt' ou 'en' em jobs.db."""
    norm_slot = normalize_master_slot(slot)
    if not isinstance(structured_data, dict):
        raise ValueError("structured_data deve ser um objeto JSON válido.")
    normalized = normalize_resume_data(structured_data)
    if not has_meaningful_resume_content(normalized):
        raise ValueError(
            "structured_data não possui conteúdo mínimo de currículo "
            "(informe personalInfo, experiências, formação, projetos ou skills)."
        )
    ResumeData.model_validate(normalized)

    settings = _resolve_settings()
    language = "en" if norm_slot == "en" else "pt-BR"
    with JobRepository(settings.DB_PATH) as repo:
        existing = repo.get_master_resume(norm_slot)
        effective_raw = (
            raw_text
            if raw_text.strip()
            else (str(existing.get("raw_text") or "") if existing else "")
        )
        effective_title = (
            title.strip()
            or (str(existing.get("title") or "").strip() if existing else "")
            or ("Master EN" if norm_slot == "en" else "Master PT-BR")
        )
        effective_template = (
            template_settings
            if isinstance(template_settings, dict)
            else (existing.get("template_settings") if existing else DEFAULT_TEMPLATE_SETTINGS)
        )
        content_hash = hashlib.sha256(
            json.dumps(normalized, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        repo.upsert_master_resume(
            norm_slot,
            language=language,
            structured_data=normalized,
            title=effective_title,
            source_filename=existing.get("source_filename") if existing else None,
            raw_text=effective_raw,
            template_settings=effective_template,
            content_hash=content_hash,
            legacy_resume_id=existing.get("legacy_resume_id") if existing else None,
            is_reviewed=bool(is_reviewed),
        )
        saved_slot = get_master_resume_slot(repo, norm_slot)

    return {
        "saved": True,
        "slot": saved_slot,
    }


# =========================================================================== #
# 6. Tailoring, Verificação Determinística & PDF (tailored_resumes)
# =========================================================================== #


def get_tailored_resume(job_id: str) -> dict[str, Any]:
    """Retorna o currículo adaptado salvo para job_id (structured_data, ATS, cover letter e interview prep)."""
    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise ValueError(f"Vaga não encontrada: {job_id}")
        tailored = repo.get_tailored_resume_by_job(job_id)

    if tailored is None:
        return {
            "exists": False,
            "job_id": job_id,
            "tailored_resume": None,
        }
    return {
        "exists": True,
        "job_id": job_id,
        "pdf_path": str(job.pdf_path) if job.pdf_path else None,
        "has_pdf": bool(job.pdf_path and job.pdf_path.is_file()),
        "tailored_resume": tailored,
    }


def validate_tailored_resume(
    job_id: str,
    structured_data: dict[str, Any],
    master_slot: str = "",
    job_keywords: dict[str, Any] | None = None,
    language: str = "",
) -> dict[str, Any]:
    """Dry-run determinístico: valida preservação, skills proibidas, escrita e ATS sem salvar."""
    if not isinstance(structured_data, dict):
        raise ValueError("structured_data deve ser um objeto JSON válido.")
    settings = _resolve_settings()
    profile = _load_profile_safe(settings)
    forbidden = tuple(profile.strict_constraints.never_claim_skills) if profile else ()

    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise ValueError(f"Vaga não encontrada: {job_id}")
        effective_lang = (
            "en"
            if (language.strip() or detect_job_language(job.title, job.raw_jd or ""))
            .lower()
            .startswith("en")
            else "pt"
        )
        master_rec = _resolve_master_record(
            repo, requested_slot=master_slot, language=effective_lang
        )

    norm_kw = (
        _normalize_job_keywords(job_keywords, job_title=job.title, company=job.company)
        if job_keywords is not None
        else None
    )
    evaluation = _evaluate_tailored_candidate(
        master_data=master_rec["structured_data"],
        candidate_data=structured_data,
        language=effective_lang,
        job_keywords=norm_kw,
        forbidden_skills=forbidden,
    )
    evaluation["job_id"] = job_id
    evaluation["master_slot"] = master_rec["slot"]
    evaluation["language"] = effective_lang
    return evaluation


async def save_tailored_resume(
    job_id: str,
    structured_data: dict[str, Any],
    master_slot: str = "",
    job_keywords: dict[str, Any] | None = None,
    language: str = "",
    headline_override: str = "",
    render_pdf: bool = True,
    mark_cv_ready: bool = True,
) -> dict[str, Any]:
    """Valida preservação/escrita/ATS, salva o CV adaptado em jobs.db, renderiza PDF e atualiza status."""
    if not isinstance(structured_data, dict):
        raise ValueError("structured_data deve ser um objeto JSON válido.")

    settings = _resolve_settings()
    profile = _load_profile_safe(settings)
    forbidden = tuple(profile.strict_constraints.never_claim_skills) if profile else ()
    headline_guards: dict[str, Any] = {}
    if profile is not None:
        headline_guards = {
            "gender_identity": profile.diversity.gender_identity,
            "never_claim_skills": forbidden,
            "allowed_skills": tuple(s.name for s in profile.tech_stack.skills),
        }

    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise ValueError(f"Vaga não encontrada: {job_id}")

        effective_lang = (
            "en"
            if (language.strip() or detect_job_language(job.title, job.raw_jd or ""))
            .lower()
            .startswith("en")
            else "pt"
        )
        master_rec = _resolve_master_record(
            repo, requested_slot=master_slot, language=effective_lang
        )
        template_settings = (
            master_rec.get("template_settings")
            if isinstance(master_rec.get("template_settings"), dict)
            else DEFAULT_TEMPLATE_SETTINGS
        )

        existing_tr = repo.get_tailored_resume_by_job(job.id)
        effective_keywords = (
            _normalize_job_keywords(job_keywords, job_title=job.title, company=job.company)
            if job_keywords is not None
            else (
                existing_tr.get("job_keywords")
                if existing_tr and isinstance(existing_tr.get("job_keywords"), dict)
                else None
            )
        )

        evaluation = _evaluate_tailored_candidate(
            master_data=master_rec["structured_data"],
            candidate_data=structured_data,
            language=effective_lang,
            job_keywords=effective_keywords,
            forbidden_skills=forbidden,
        )

        if not evaluation["valid"]:
            return {
                "saved": False,
                "job_id": job.id,
                "master_slot": master_rec["slot"],
                "language": effective_lang,
                "validation": {
                    "violations": evaluation["violations"],
                    "grounding_warnings": evaluation["grounding_warnings"],
                    "repaired_resume_data": evaluation["repaired_resume_data"],
                },
                "writing": evaluation["writing"],
                "issues": evaluation["issues"],
            }

        final_resume = evaluation["repaired_resume_data"]

        # Aplica headline segura se solicitada ou derivada do título da vaga
        applied_headline = ""
        desired_headline = headline_override.strip() or str(
            (final_resume.get("personalInfo") or {}).get("title") or ""
        ).strip()
        if headline_override.strip():
            safe = sanitize_headline_title(
                headline_override.strip(),
                company=job.company,
                exclude_patterns=settings.TITLE_EXCLUDE_PATTERNS,
                **headline_guards,
            )
            if safe:
                final_resume.setdefault("personalInfo", {})["title"] = safe
                applied_headline = safe
        elif desired_headline:
            applied_headline = desired_headline

        tailored_id = existing_tr["id"] if existing_tr else str(uuid.uuid4())
        ats_score: float | None = None
        ats_details: dict[str, Any] | None = None
        if evaluation["ats_details"] is not None:
            ats_score, ats_details = _extract_ats_summary(
                evaluation["ats_details"],
                tailored_resume_id=tailored_id,
                headline_applied=applied_headline or None,
            )
        else:
            ats_details = {
                "tailored_resume_id": tailored_id,
                "headline_applied": applied_headline or None,
            }

        repo.upsert_tailored_resume(
            job_id=job.id,
            master_slot=master_rec["slot"],
            language=effective_lang,
            structured_data=final_resume,
            resume_id=tailored_id,
            prompt_id="agent",
            model=_AGENT_MODEL_TAG,
            headline_applied=applied_headline or None,
            template_settings=template_settings,
            job_keywords=effective_keywords,
            ats_score=ats_score,
            ats_details=ats_details,
            warnings=evaluation["grounding_warnings"],
        )

        pdf_path: Path | None = None
        page_count: int | None = None
        render_error: str | None = None
        issues = list(evaluation["issues"])

        if render_pdf:
            renderer = NativePdfRenderer(
                chromium_executable_path=settings.CHROMIUM_EXECUTABLE_PATH,
                pdf_engine=getattr(settings, "PDF_ENGINE", "auto"),
                typst_pdf_bin=getattr(settings, "TYPST_PDF_BIN", None),
            )
            try:
                settings.RESUMES_DIR.mkdir(parents=True, exist_ok=True)
                existing_owners = repo.get_pdf_path_owners()
                pdf_filename = build_resume_pdf_filename(
                    job,
                    profile,
                    resumes_dir=settings.RESUMES_DIR,
                    existing_pdf_owners=existing_owners,
                )
                candidate_pdf_path = settings.RESUMES_DIR / pdf_filename
                pdf_bytes = await renderer.render_resume_pdf_bytes(
                    final_resume,
                    template_settings=template_settings,
                    lang=effective_lang,
                )
                _write_and_validate_pdf(candidate_pdf_path, pdf_bytes)
                _cleanup_obsolete_pdf(
                    job.pdf_path,
                    candidate_pdf_path,
                    settings.RESUMES_DIR,
                    repository=repo,
                    current_job_id=job.id,
                )
                pdf_path = candidate_pdf_path
                page_count = _count_pdf_pages(pdf_bytes)
                if page_count is not None and page_count > 2:
                    issues.append("over_page_limit")
            except Exception as exc:
                render_error = str(exc)
                issues.append("render_failed")
            finally:
                await renderer.aclose()

        next_status = job.status
        if mark_cv_ready and pdf_path is not None:
            next_status = JobStatus.CV_READY

        repo.update_status(
            job.id,
            next_status,
            ats_score=ats_score,
            ats_details=ats_details,
            pdf_path=pdf_path,
            error=None,
        )

    return {
        "saved": True,
        "job_id": job.id,
        "tailored_resume_id": tailored_id,
        "master_slot": master_rec["slot"],
        "language": effective_lang,
        "status": next_status.value,
        "pdf_path": str(pdf_path) if pdf_path else None,
        "page_count": page_count,
        "render_error": render_error,
        "ats_score": ats_score,
        "missing_keywords": evaluation["missing_keywords"],
        "injectable_keywords": evaluation["injectable_keywords"],
        "writing": evaluation["writing"],
        "grounding_warnings": evaluation["grounding_warnings"],
        "issues": issues,
    }


def verify_tailored_resume(job_id: str) -> dict[str, Any]:
    """Reavalia o currículo adaptado salvo de job_id (alinhamento, ATS, escrita e páginas do PDF)."""
    settings = _resolve_settings()
    profile = _load_profile_safe(settings)
    forbidden = tuple(profile.strict_constraints.never_claim_skills) if profile else ()

    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise ValueError(f"Vaga não encontrada: {job_id}")
        tailored = repo.get_tailored_resume_by_job(job_id)
        if tailored is None:
            raise ValueError(
                f"A vaga {job_id} ainda não possui currículo adaptado salvo. "
                "Use save_tailored_resume primeiro."
            )
        master_rec = _resolve_master_record(
            repo,
            requested_slot=str(tailored.get("master_slot") or ""),
            language=str(tailored.get("language") or "pt"),
        )

    evaluation = _evaluate_tailored_candidate(
        master_data=master_rec["structured_data"],
        candidate_data=tailored["structured_data"],
        language=str(tailored.get("language") or "pt"),
        job_keywords=tailored.get("job_keywords")
        if isinstance(tailored.get("job_keywords"), dict)
        else None,
        forbidden_skills=forbidden,
    )
    pdf_exists = bool(job.pdf_path and job.pdf_path.is_file())
    page_count = _count_pdf_pages(job.pdf_path) if pdf_exists and job.pdf_path else None
    issues = list(evaluation["issues"])
    if not pdf_exists:
        issues.append("missing_pdf")
    elif page_count is not None and page_count > 2:
        issues.append("over_page_limit")

    return {
        "job_id": job.id,
        "tailored_resume_id": tailored["id"],
        "valid": evaluation["valid"],
        "ats_score": evaluation["ats_score"],
        "missing_keywords": evaluation["missing_keywords"],
        "injectable_keywords": evaluation["injectable_keywords"],
        "writing": evaluation["writing"],
        "violations": evaluation["violations"],
        "grounding_warnings": evaluation["grounding_warnings"],
        "pdf_path": str(job.pdf_path) if job.pdf_path else None,
        "has_pdf": pdf_exists,
        "page_count": page_count,
        "issues": issues,
    }


async def export_job_pdf(job_id: str) -> dict[str, Any]:
    """Re-exporta o PDF do currículo adaptado já salvo para job_id (sem chamada LLM)."""
    settings = _resolve_settings()
    engine = NativeResumeEngine(settings)
    try:
        with JobRepository(settings.DB_PATH) as repo:
            job = repo.get_job(job_id)
            if job is None:
                raise ValueError(f"Vaga não encontrada: {job_id}")
            result = await engine.reexport_job_pdf(job, repository=repo)
    finally:
        await engine.aclose()
    return result


# =========================================================================== #
# 7. Career Kit (Cover Letter & Interview Prep)
# =========================================================================== #


async def save_cover_letter(
    job_id: str,
    cover_letter: str,
    export_pdf: bool = False,
) -> dict[str, Any]:
    """Salva a Carta de Apresentação escrita pelo Coding Agent em jobs.db (e opcionalmente gera PDF)."""
    cleaned = sanitize_cover_letter_text(cover_letter) if (cover_letter or "").strip() else ""
    if not cleaned:
        raise ValueError("cover_letter não pode ser vazio.")

    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise ValueError(f"Vaga não encontrada: {job_id}")
        tailored = repo.get_tailored_resume_by_job(job_id)
        if tailored is None:
            raise ValueError(
                "Esta vaga ainda não possui currículo adaptado salvo em jobs.db. "
                "Salve o currículo com save_tailored_resume primeiro."
            )
        updated = repo.save_tailored_cover_letter(
            job.id,
            cleaned,
            model=_AGENT_MODEL_TAG,
        )

    pdf_path_str: str | None = None
    if export_pdf:
        from src.server.career_kit import render_job_cover_letter_pdf

        pdf_bytes, filename = await render_job_cover_letter_pdf(
            settings,
            job_id,
            cover_letter=cleaned,
        )
        settings.RESUMES_DIR.mkdir(parents=True, exist_ok=True)
        out_path = settings.RESUMES_DIR / filename
        out_path.write_bytes(pdf_bytes)
        pdf_path_str = str(out_path)

    return {
        "saved": True,
        "job_id": job_id,
        "word_count": len(cleaned.split()),
        "cover_letter_model": updated.get("cover_letter_model"),
        "cover_letter_updated_at": updated.get("cover_letter_updated_at"),
        "pdf_path": pdf_path_str,
    }


def save_interview_prep(
    job_id: str,
    interview_prep: dict[str, Any],
) -> dict[str, Any]:
    """Valida InterviewPrepData (Pydantic) e persiste a preparação para entrevista em jobs.db."""
    if not isinstance(interview_prep, dict):
        raise ValueError("interview_prep deve ser um objeto JSON válido.")
    validated = InterviewPrepData.model_validate(interview_prep).model_dump()

    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise ValueError(f"Vaga não encontrada: {job_id}")
        tailored = repo.get_tailored_resume_by_job(job_id)
        if tailored is None:
            raise ValueError(
                "Esta vaga ainda não possui currículo adaptado salvo em jobs.db. "
                "Salve o currículo com save_tailored_resume primeiro."
            )
        updated = repo.save_tailored_interview_prep(
            job.id,
            validated,
            model=_AGENT_MODEL_TAG,
        )

    return {
        "saved": True,
        "job_id": job_id,
        "interview_prep_model": updated.get("interview_prep_model"),
        "interview_prep_updated_at": updated.get("interview_prep_updated_at"),
        "counts": {
            "role_fit_analysis": len(validated["role_fit_analysis"]),
            "resume_questions": len(validated["resume_questions"]),
            "project_follow_ups": len(validated["project_follow_ups"]),
            "skill_gaps": len(validated["skill_gaps"]),
            "talking_points": len(validated["talking_points"]),
        },
    }


# =========================================================================== #
# 8. Perguntas de Formulário (Q&A)
# =========================================================================== #


def list_form_questions(
    status: str = "PENDING",
    query: str = "",
    category: str = "",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Lista perguntas abertas/respondidas/ignoradas capturadas em formulários ATS."""
    settings = _resolve_settings()
    norm_status = None if not status or status.strip().upper() == "ALL" else status.strip().upper()
    with JobRepository(settings.DB_PATH) as repo:
        result = repo.list_form_questions(
            status=norm_status,
            query=query.strip() or None,
            category=category.strip() or None,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )
        counts = repo.count_form_questions_by_status()
    result["counts"] = counts
    return result


def save_form_question_answer(
    question_id: str = "",
    question_text: str = "",
    answer: str = "",
    category: str = "",
    language: str = "",
    status: str = "ANSWERED",
) -> dict[str, Any]:
    """Salva resposta para uma pergunta existente (por question_id) ou cria uma nova em form_questions."""
    clean_status = status.strip().upper() or "ANSWERED"
    if clean_status not in ("PENDING", "ANSWERED", "IGNORED"):
        raise ValueError("status deve ser PENDING, ANSWERED ou IGNORED.")

    settings = _resolve_settings()
    with JobRepository(settings.DB_PATH) as repo:
        if question_id.strip():
            updated = repo.update_form_question(
                question_id.strip(),
                question_text=question_text.strip() or None,
                answer=answer.strip() or None,
                category=category.strip() or None,
                language=language.strip() or None,
                status=clean_status,
                update_answer=True,
                update_category=bool(category.strip()),
                update_language=bool(language.strip()),
            )
            if updated is None:
                raise ValueError(f"Pergunta não encontrada: {question_id}")
            return {"saved": True, "created": False, "question": updated}

        if not question_text.strip():
            raise ValueError("Informe question_id (para atualizar) ou question_text (para criar).")
        created = repo.create_form_question(
            question_text.strip(),
            answer=answer.strip() or None,
            category=category.strip() or None,
            language=language.strip() or None,
            status=clean_status,
        )
        return {"saved": True, "created": True, "question": created}


# =========================================================================== #
# Registro no Servidor MCP
# =========================================================================== #

_READ_ONLY_TOOLS = (
    get_pipeline_summary,
    get_agent_status,
    list_jobs,
    get_job,
    list_hitl_jobs,
    get_candidate_profile,
    get_profile_schema,
    extract_document_text,
    get_resume_schema,
    list_master_resumes,
    get_master_resume,
    get_tailored_resume,
    validate_tailored_resume,
    verify_tailored_resume,
    list_form_questions,
)

_ADDITIVE_TOOLS = (
    add_job,
)

_WRITE_TOOLS = (
    mark_job_status,
    save_triage_result,
    save_candidate_profile,
    save_master_resume,
    save_tailored_resume,
    export_job_pdf,
    save_cover_letter,
    save_interview_prep,
    save_form_question_answer,
)

_OPEN_WORLD_TOOLS = (
    trigger_pipeline_step,
)


def _wrap_for_mcp(fn: Any) -> Any:
    """Preserva assinatura/doc e expõe mensagens de ValueError/ValidationError como ToolError no MCP."""
    import functools
    import inspect

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def _async_wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except ToolError:
                raise
            except Exception as exc:
                raise ToolError(str(exc)) from exc

        return _async_wrapper

    @functools.wraps(fn)
    def _sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(str(exc)) from exc

    return _sync_wrapper


def _register_tools(server: MCPServer) -> MCPServer:
    for fn in _READ_ONLY_TOOLS:
        server.tool(annotations=_READ_ONLY)(_wrap_for_mcp(fn))
    for fn in _ADDITIVE_TOOLS:
        server.tool(annotations=_ADDITIVE)(_wrap_for_mcp(fn))
    for fn in _WRITE_TOOLS:
        server.tool(annotations=_WRITE_OVERWRITE)(_wrap_for_mcp(fn))
    for fn in _OPEN_WORLD_TOOLS:
        server.tool(annotations=_OPEN_WORLD)(_wrap_for_mcp(fn))
    return server


def build_server() -> MCPServer:
    """Constrói uma instância configurada do servidor MCP com todas as tools determinísticas."""
    server = MCPServer(
        name="job-agent",
        instructions=INSTRUCTIONS,
    )
    return _register_tools(server)


# Instância singleton retrocompatível com testes e imports existentes
mcp = build_server()


def run_mcp_stdio() -> None:
    """Inicia o servidor MCP no transporte stdio (stdout reservado ao protocolo)."""
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.WARNING,
        force=True,
    )
    mcp.run(transport="stdio")


def main() -> None:
    run_mcp_stdio()


if __name__ == "__main__":
    main()
