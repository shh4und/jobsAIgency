"""Serviços de API para Cover Letter e Interview Prep nativos por vaga (FUT-5)."""

from __future__ import annotations

import logging
import re
from typing import Any

from openai import AsyncOpenAI

from src.config import Settings, load_profile
from src.db import JobRepository
from src.llm.transports import (
    LLMProviderNotConfiguredError,
    LLMTransport,
    validate_stage_provider_ready,
)
from src.resume.engine.cover_letter import generate_cover_letter, sanitize_cover_letter_text
from src.resume.engine.interview_prep import generate_interview_prep
from src.resume.engine.language import detect_job_language
from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.model_recommendations import get_recommended_models
from src.resume.engine.renderer import DEFAULT_TEMPLATE_SETTINGS, NativePdfRenderer

logger = logging.getLogger(__name__)


class CareerKitConflictError(RuntimeError):
    """Indica pré-condição ausente para gerar/salvar Cover Letter ou Interview Prep (HTTP 409)."""


def _count_words(text: str | None) -> int:
    if not text:
        return 0
    return len([tok for tok in re.split(r"\s+", text.strip()) if tok])


def _load_forbidden_skills(settings: Settings) -> tuple[str, ...]:
    profile_path = getattr(settings, "PROFILE_PATH", None)
    if profile_path is None or not profile_path.exists():
        return ()
    try:
        profile = load_profile(profile_path)
        return tuple(profile.strict_constraints.never_claim_skills)
    except Exception as exc:
        logger.debug("perfil indisponível para guardrails do Career Kit: %s", exc)
        return ()


def _require_stage_provider_ready(
    settings: Settings,
    *,
    stage: str,
    provider: str | None,
    model: str | None,
    openai_client: AsyncOpenAI | None,
    llm_transport: LLMTransport | None,
) -> bool:
    if llm_transport is not None:
        return llm_transport.is_cli
    try:
        cfg = validate_stage_provider_ready(
            settings,
            stage,
            explicit_provider=provider,
            explicit_model=model,
            openai_client=openai_client,
        )
        return cfg.is_cli
    except LLMProviderNotConfiguredError as exc:
        raise CareerKitConflictError(str(exc)) from exc


def _extract_missing_keywords(ats_details: Any) -> list[str]:
    if not isinstance(ats_details, dict):
        return []
    raw = ats_details.get("missing_keywords")
    if not isinstance(raw, list):
        return []
    return [str(k).strip() for k in raw if isinstance(k, str) and k.strip()]


def _resolve_language(
    requested: str | None,
    *,
    tailored: dict[str, Any] | None,
    job_title: str,
    raw_jd: str | None,
) -> str:
    if requested and str(requested).strip():
        return "en" if str(requested).strip().lower().startswith("en") else "pt"
    if tailored and str(tailored.get("language") or "").strip():
        return "en" if str(tailored["language"]).strip().lower().startswith("en") else "pt"
    return "en" if detect_job_language(job_title, raw_jd or "").lower().startswith("en") else "pt"


def _serialize_career_kit(
    settings: Settings,
    *,
    job_id: str,
    job_title: str,
    company: str,
    raw_jd: str | None,
    tailored: dict[str, Any] | None,
) -> dict[str, Any]:
    cl_models = get_recommended_models(settings, task="cover_letter")
    ip_models = get_recommended_models(settings, task="interview_prep")
    language = _resolve_language(
        None,
        tailored=tailored,
        job_title=job_title,
        raw_jd=raw_jd,
    )
    cover_letter = tailored.get("cover_letter") if tailored else None
    interview_prep = tailored.get("interview_prep") if tailored else None
    structured = tailored.get("structured_data") if tailored else None
    personal_info = (
        structured.get("personalInfo")
        if isinstance(structured, dict) and isinstance(structured.get("personalInfo"), dict)
        else {}
    )
    return {
        "job_id": job_id,
        "has_tailored_resume": tailored is not None,
        "tailored_resume_id": tailored["id"] if tailored else None,
        "language": language,
        "has_raw_jd": bool((raw_jd or "").strip()),
        "cover_letter": cover_letter,
        "cover_letter_word_count": _count_words(cover_letter),
        "cover_letter_model": tailored.get("cover_letter_model") if tailored else None,
        "cover_letter_updated_at": tailored.get("cover_letter_updated_at") if tailored else None,
        "interview_prep": interview_prep,
        "interview_prep_model": tailored.get("interview_prep_model") if tailored else None,
        "interview_prep_updated_at": tailored.get("interview_prep_updated_at") if tailored else None,
        "personal_info": personal_info,
        "template_settings": (
            tailored.get("template_settings")
            if tailored and isinstance(tailored.get("template_settings"), dict)
            else DEFAULT_TEMPLATE_SETTINGS
        ),
        "job_title": job_title,
        "company": company,
        "default_cover_letter_model": cl_models["default_model"],
        "recommended_cover_letter_models": cl_models["models"],
        "default_interview_prep_model": ip_models["default_model"],
        "recommended_interview_prep_models": ip_models["models"],
    }


def get_job_career_kit(settings: Settings, job_id: str) -> dict[str, Any]:
    """Carrega o estado atual de Cover Letter & Interview Prep para ``job_id``."""
    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise FileNotFoundError(f"Vaga não encontrada: {job_id}")
        tailored = repo.get_tailored_resume_by_job(job_id)
    return _serialize_career_kit(
        settings,
        job_id=job.id,
        job_title=job.title,
        company=job.company,
        raw_jd=job.raw_jd,
        tailored=tailored,
    )


async def generate_job_cover_letter(
    settings: Settings,
    job_id: str,
    *,
    model: str | None = None,
    provider: str | None = None,
    language: str | None = None,
    custom_instructions: str | None = None,
    openai_client: AsyncOpenAI | None = None,
    llm_transport: LLMTransport | None = None,
) -> dict[str, Any]:
    """Gera e persiste Cover Letter para ``job_id`` sobre ``(tailored_resume, raw_jd)``."""
    is_cli = _require_stage_provider_ready(
        settings,
        stage="cover-letter",
        provider=provider,
        model=model,
        openai_client=openai_client,
        llm_transport=llm_transport,
    )
    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise FileNotFoundError(f"Vaga não encontrada: {job_id}")
        tailored = repo.get_tailored_resume_by_job(job_id)
        if tailored is None:
            raise CareerKitConflictError(
                "Esta vaga ainda não possui currículo adaptado salvo. "
                "Execute build-cv antes de gerar a Carta de Apresentação."
            )
        if not (job.raw_jd or "").strip():
            raise CareerKitConflictError(
                "Esta vaga não possui descrição completa (raw_jd) para gerar a Carta de Apresentação."
            )

        effective_lang = _resolve_language(
            language,
            tailored=tailored,
            job_title=job.title,
            raw_jd=job.raw_jd,
        )
        recommended = get_recommended_models(settings, task="cover_letter")
        effective_model = (model or "").strip() or (None if is_cli else recommended["default_model"])
        forbidden_skills = _load_forbidden_skills(settings)

        llm_client = NativeResumeLLMClient(
            settings,
            model=effective_model,
            provider=provider,
            openai_client=openai_client,
            transport=llm_transport,
            repository=repo,
            job_id=job.id,
            stage="cover-letter",
        )
        try:
            result = await generate_cover_letter(
                resume_data=tailored["structured_data"],
                job_description=job.raw_jd or "",
                llm_client=llm_client,
                language=effective_lang,
                forbidden_skills=forbidden_skills,
                custom_instructions=custom_instructions,
            )
        finally:
            await llm_client.aclose()

        updated_tailored = repo.save_tailored_cover_letter(
            job.id,
            result.cover_letter,
            model=result.model,
        )

    payload = _serialize_career_kit(
        settings,
        job_id=job.id,
        job_title=job.title,
        company=job.company,
        raw_jd=job.raw_jd,
        tailored=updated_tailored,
    )
    payload["usage"] = result.usage
    return payload


def save_job_cover_letter(
    settings: Settings,
    job_id: str,
    *,
    cover_letter: str,
) -> dict[str, Any]:
    """Salva edições manuais da Carta de Apresentação de ``job_id`` em ``jobs.db``."""
    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise FileNotFoundError(f"Vaga não encontrada: {job_id}")
        tailored = repo.get_tailored_resume_by_job(job_id)
        if tailored is None:
            raise CareerKitConflictError(
                "Esta vaga ainda não possui currículo adaptado salvo em jobs.db."
            )
        cleaned = sanitize_cover_letter_text(cover_letter) if (cover_letter or "").strip() else None
        updated_tailored = repo.save_tailored_cover_letter(job.id, cleaned)

    return _serialize_career_kit(
        settings,
        job_id=job.id,
        job_title=job.title,
        company=job.company,
        raw_jd=job.raw_jd,
        tailored=updated_tailored,
    )


async def render_job_cover_letter_pdf(
    settings: Settings,
    job_id: str,
    *,
    cover_letter: str | None = None,
    pdf_renderer: Any | None = None,
) -> tuple[bytes, str]:
    """Renderiza a Carta de Apresentação de ``job_id`` em PDF."""
    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise FileNotFoundError(f"Vaga não encontrada: {job_id}")
        tailored = repo.get_tailored_resume_by_job(job_id)
        if tailored is None:
            raise CareerKitConflictError(
                "Esta vaga ainda não possui currículo adaptado salvo em jobs.db."
            )

    effective_text = (
        sanitize_cover_letter_text(cover_letter)
        if cover_letter is not None and cover_letter.strip()
        else str(tailored.get("cover_letter") or "").strip()
    )
    if not effective_text:
        raise ValueError("Nenhuma Carta de Apresentação disponível para exportar em PDF.")

    structured = tailored.get("structured_data") or {}
    personal_info = structured.get("personalInfo") if isinstance(structured, dict) else {}
    template_settings = (
        tailored.get("template_settings")
        if isinstance(tailored.get("template_settings"), dict)
        else DEFAULT_TEMPLATE_SETTINGS
    )
    language = _resolve_language(
        None,
        tailored=tailored,
        job_title=job.title,
        raw_jd=job.raw_jd,
    )

    owns_renderer = pdf_renderer is None
    renderer = pdf_renderer or NativePdfRenderer(
        chromium_executable_path=settings.CHROMIUM_EXECUTABLE_PATH,
        pdf_engine=getattr(settings, "PDF_ENGINE", "auto"),
        typst_pdf_bin=getattr(settings, "TYPST_PDF_BIN", None),
    )
    try:
        pdf_bytes = await renderer.render_cover_letter_pdf_bytes(
            effective_text,
            personal_info=personal_info if isinstance(personal_info, dict) else {},
            job_title=job.title,
            company=job.company,
            template_settings=template_settings,
            lang=language,
        )
    finally:
        if owns_renderer:
            await renderer.aclose()

    safe_company = re.sub(r"[^a-zA-Z0-9_-]+", "_", (job.company or "vaga").strip()).strip("_") or "vaga"
    filename = f"cover_letter_{safe_company[:40]}_{job.id[:8]}.pdf"
    return pdf_bytes, filename


async def generate_job_interview_prep(
    settings: Settings,
    job_id: str,
    *,
    model: str | None = None,
    provider: str | None = None,
    language: str | None = None,
    openai_client: AsyncOpenAI | None = None,
    llm_transport: LLMTransport | None = None,
) -> dict[str, Any]:
    """Gera e persiste Interview Prep estruturado para ``job_id`` sobre ``(tailored_resume, raw_jd)``."""
    is_cli = _require_stage_provider_ready(
        settings,
        stage="interview-prep",
        provider=provider,
        model=model,
        openai_client=openai_client,
        llm_transport=llm_transport,
    )
    with JobRepository(settings.DB_PATH) as repo:
        job = repo.get_job(job_id)
        if job is None:
            raise FileNotFoundError(f"Vaga não encontrada: {job_id}")
        tailored = repo.get_tailored_resume_by_job(job_id)
        if tailored is None:
            raise CareerKitConflictError(
                "Esta vaga ainda não possui currículo adaptado salvo. "
                "Execute build-cv antes de gerar a Preparação para Entrevista."
            )
        if not (job.raw_jd or "").strip():
            raise CareerKitConflictError(
                "Esta vaga não possui descrição completa (raw_jd) para gerar a Preparação para Entrevista."
            )

        effective_lang = _resolve_language(
            language,
            tailored=tailored,
            job_title=job.title,
            raw_jd=job.raw_jd,
        )
        recommended = get_recommended_models(settings, task="interview_prep")
        effective_model = (model or "").strip() or (None if is_cli else recommended["default_model"])
        forbidden_skills = _load_forbidden_skills(settings)
        missing_keywords = _extract_missing_keywords(
            tailored.get("ats_details") or job.ats_details
        )

        llm_client = NativeResumeLLMClient(
            settings,
            model=effective_model,
            provider=provider,
            openai_client=openai_client,
            transport=llm_transport,
            repository=repo,
            job_id=job.id,
            stage="interview-prep",
        )
        try:
            result = await generate_interview_prep(
                resume_data=tailored["structured_data"],
                job_description=job.raw_jd or "",
                llm_client=llm_client,
                language=effective_lang,
                missing_keywords=missing_keywords,
                forbidden_skills=forbidden_skills,
            )
        finally:
            await llm_client.aclose()

        updated_tailored = repo.save_tailored_interview_prep(
            job.id,
            result.interview_prep.model_dump(),
            model=result.model,
        )

    payload = _serialize_career_kit(
        settings,
        job_id=job.id,
        job_title=job.title,
        company=job.company,
        raw_jd=job.raw_jd,
        tailored=updated_tailored,
    )
    payload["usage"] = result.usage
    return payload
