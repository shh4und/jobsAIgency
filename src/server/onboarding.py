"""Serviços de API para onboarding assistido por IA (FUT-3 Geração de Perfil)."""

from __future__ import annotations

from typing import Any

from openai import AsyncOpenAI

from src.config import Settings
from src.db import JobRepository
from src.llm.transports import (
    LLMProviderNotConfiguredError,
    LLMTransport,
    validate_stage_provider_ready,
)
from src.onboarding.profile_extractor import (
    MAX_CONTEXT_DOCUMENTS,
    MAX_CONTEXT_TEXT_CHARS,
    ContextDocumentInput,
    extract_candidate_profile,
)
from src.resume.engine.ingestion import (
    MAX_RESUME_UPLOAD_BYTES,
    parse_resume_pasted_text,
    parse_resume_upload,
)
from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.model_recommendations import get_recommended_models
from src.resume.engine.schemas import has_meaningful_resume_content
from src.server.master_resumes import normalize_master_slot


class OnboardingConflictError(RuntimeError):
    """Erro de pré-condição para extração de onboarding (mapeado para HTTP 409)."""


async def extract_onboarding_profile(
    repo: JobRepository,
    settings: Settings,
    *,
    master_slot: str | None = None,
    resume_upload: tuple[str, bytes] | None = None,
    resume_text: str | None = None,
    context_uploads: list[tuple[str, bytes]] | None = None,
    context_text: str | None = None,
    model: str | None = None,
    provider: str | None = None,
    reasoning_mode: str | None = None,
    openai_client: AsyncOpenAI | None = None,
    llm_transport: LLMTransport | None = None,
) -> dict[str, Any]:
    """Extrai rascunho de ``perfil.json`` sem gravar em disco.

    Aceita 1 currículo base (slot Master ``pt``/``en`` OU upload/texto avulso) +
    até 2 documentos complementares anexos + texto livre opcional.
    """
    uploads = list(context_uploads or [])
    if len(uploads) > MAX_CONTEXT_DOCUMENTS:
        raise ValueError(
            f"É permitido anexar no máximo {MAX_CONTEXT_DOCUMENTS} documentos complementares "
            f"(recebidos: {len(uploads)})."
        )

    clean_slot = (master_slot or "").strip().lower()
    if clean_slot in ("", "none"):
        clean_slot = ""

    primary_resume_text: str | None = None
    primary_resume_structured: dict[str, Any] | None = None
    primary_resume_label: str | None = None
    extra_warnings: list[str] = []

    if clean_slot:
        normalized_slot = normalize_master_slot(clean_slot)
        record = repo.get_master_resume(normalized_slot)
        rec_raw = str(record.get("raw_text") or "").strip() if record else ""
        rec_structured = (
            record.get("structured_data")
            if record and isinstance(record.get("structured_data"), dict)
            else None
        )
        has_structured = bool(rec_structured and has_meaningful_resume_content(rec_structured))
        if not rec_raw and not has_structured:
            slot_label = "Master PT-BR" if normalized_slot == "pt" else "Master EN"
            raise OnboardingConflictError(
                f"O slot {slot_label} ainda não possui currículo carregado. "
                "Cadastre um Currículo Master ou selecione o modo currículo avulso."
            )
        primary_resume_text = rec_raw or None
        primary_resume_structured = rec_structured if has_structured else None
        slot_title = str(record.get("title") or "").strip() if record else ""
        slot_file = str(record.get("source_filename") or "").strip() if record else ""
        slot_prefix = "Master PT-BR" if normalized_slot == "pt" else "Master EN"
        detail = slot_file or slot_title
        primary_resume_label = f"{slot_prefix} ({detail})" if detail else slot_prefix
    elif resume_upload is not None:
        fname, data = resume_upload
        parsed_resume = parse_resume_upload(fname, data)
        primary_resume_text = parsed_resume.raw_text
        primary_resume_label = f"Currículo avulso ({parsed_resume.source_filename or fname})"
        extra_warnings.extend(parsed_resume.warnings)
    elif resume_text and resume_text.strip():
        parsed_resume = parse_resume_pasted_text(resume_text)
        primary_resume_text = parsed_resume.raw_text
        primary_resume_label = "Currículo avulso (texto colado)"
        extra_warnings.extend(parsed_resume.warnings)

    parsed_context_docs: list[ContextDocumentInput] = []
    for fname, data in uploads:
        parsed_doc = parse_resume_upload(
            fname,
            data,
            min_chars=1,
            short_warning_chars=None,
        )
        parsed_context_docs.append(
            ContextDocumentInput(
                filename=parsed_doc.source_filename or fname,
                raw_text=parsed_doc.raw_text,
                char_count=parsed_doc.char_count,
                page_count=parsed_doc.page_count,
                warnings=list(parsed_doc.warnings),
            )
        )

    if llm_transport is None:
        try:
            stage_cfg = validate_stage_provider_ready(
                settings,
                "onboarding-profile",
                explicit_provider=provider,
                explicit_model=model,
                openai_client=openai_client,
            )
        except LLMProviderNotConfiguredError as exc:
            raise ValueError(str(exc)) from exc
    else:
        stage_cfg = None

    effective_model = (model or "").strip() or (
        None
        if (stage_cfg is not None and stage_cfg.is_cli)
        else get_recommended_models(settings, task="profile_extraction")["default_model"]
    )

    llm_client = NativeResumeLLMClient(
        settings,
        model=effective_model,
        provider=provider,
        reasoning_mode=reasoning_mode,
        openai_client=openai_client,
        transport=llm_transport,
        repository=repo,
        stage="onboarding-profile",
    )
    try:
        result = await extract_candidate_profile(
            llm_client=llm_client,
            primary_resume_text=primary_resume_text,
            primary_resume_structured=primary_resume_structured,
            primary_resume_label=primary_resume_label,
            context_documents=parsed_context_docs,
            context_text=context_text or "",
        )
    finally:
        await llm_client.aclose()

    payload = result.as_dict()
    if extra_warnings:
        merged = list(extra_warnings)
        for item in payload["warnings"]:
            if item not in merged:
                merged.append(item)
        payload["warnings"] = merged

    payload["limits"] = {
        "max_context_documents": MAX_CONTEXT_DOCUMENTS,
        "max_context_text_chars": MAX_CONTEXT_TEXT_CHARS,
        "max_file_bytes": MAX_RESUME_UPLOAD_BYTES,
    }
    return payload


__all__ = [
    "OnboardingConflictError",
    "extract_onboarding_profile",
]
