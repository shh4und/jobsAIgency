"""Serviços da API para os 2 slots de Master CVs (FUT-2 — Entrada & Extração Estruturada)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from openai import AsyncOpenAI

from src.config import Settings
from src.db import MASTER_RESUME_SLOTS, JobRepository
from src.resume.engine.extractor import extract_master_resume
from src.resume.engine.ingestion import (
    ALLOWED_RESUME_EXTENSIONS,
    MAX_RESUME_TEXT_CHARS,
    MAX_RESUME_UPLOAD_BYTES,
    MIN_RESUME_TEXT_CHARS,
    ParsedResumeDocument,
    ResumeIngestionError,
    parse_resume_pasted_text,
    parse_resume_upload,
)
from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.model_recommendations import get_recommended_models
from src.resume.engine.schemas import has_meaningful_resume_content
from src.resume.engine.translator import translate_master_resume

MasterSlot = Literal["pt", "en"]

_SLOT_META: dict[MasterSlot, dict[str, str]] = {
    "pt": {
        "language": "pt-BR",
        "label": "Master PT-BR",
        "description": "Usado automaticamente para vagas em português.",
    },
    "en": {
        "language": "en",
        "label": "Master EN",
        "description": "Usado automaticamente para vagas em inglês.",
    },
}


class MasterResumeConflictError(ValueError):
    """Erro de pré-condição para operações entre slots (ex.: tradução sem slot de origem)."""


def normalize_master_slot(slot: str) -> MasterSlot:
    normalized = (slot or "").strip().lower()
    if normalized not in MASTER_RESUME_SLOTS:
        raise ValueError(f"Slot de Master CV inválido: {slot!r} (use 'pt' ou 'en').")
    return "en" if normalized == "en" else "pt"


def _effective_translation_model(settings: Settings) -> str:
    return (
        (getattr(settings, "TAILORING_MODEL", None) or "").strip()
        or (getattr(settings, "RESUMEMATCHER_MODEL", None) or "").strip()
        or settings.TRIAGE_MODEL
    )


def _summarize_structured_data(data: dict[str, Any]) -> dict[str, Any] | None:
    if not has_meaningful_resume_content(data):
        return None
    personal = data.get("personalInfo") if isinstance(data.get("personalInfo"), dict) else {}
    additional = data.get("additional") if isinstance(data.get("additional"), dict) else {}
    skills = [
        s
        for s in (additional.get("technicalSkills") or [])
        if isinstance(s, str) and s.strip() and s.strip() != "---"
    ]
    languages = [
        lang
        for lang in (additional.get("languages") or [])
        if isinstance(lang, str) and lang.strip()
    ]
    certifications = [
        cert
        for cert in (additional.get("certificationsTraining") or [])
        if isinstance(cert, str) and cert.strip()
    ]
    return {
        "name": str(personal.get("name") or "").strip() or None,
        "headline": str(personal.get("title") or "").strip() or None,
        "has_summary": bool(str(data.get("summary") or "").strip()),
        "experience_count": len(data.get("workExperience") or []),
        "education_count": len(data.get("education") or []),
        "projects_count": len(data.get("personalProjects") or []),
        "skills_count": len(skills),
        "languages_count": len(languages),
        "certifications_count": len(certifications),
    }


def serialize_master_slot(
    slot: MasterSlot,
    record: dict[str, Any] | None,
    *,
    other_ready: bool,
    include_content: bool = False,
) -> dict[str, Any]:
    meta = _SLOT_META[slot]
    other_slot: MasterSlot = "en" if slot == "pt" else "pt"
    raw_text = str(record.get("raw_text") or "") if record else ""
    structured_data = (
        record.get("structured_data")
        if record and isinstance(record.get("structured_data"), dict)
        else {}
    )
    has_structured = has_meaningful_resume_content(structured_data)
    has_raw = bool(raw_text.strip())

    if has_structured:
        status: Literal["ready", "raw_only", "empty"] = "ready"
    elif has_raw:
        status = "raw_only"
    else:
        status = "empty"

    payload: dict[str, Any] = {
        "slot": slot,
        "language": meta["language"],
        "label": meta["label"],
        "description": meta["description"],
        "status": status,
        "title": record.get("title") if record else None,
        "source_filename": record.get("source_filename") if record else None,
        "has_raw_text": has_raw,
        "raw_text_length": len(raw_text),
        "raw_text_preview": raw_text[:600],
        "has_structured_data": has_structured,
        "structured_summary": _summarize_structured_data(structured_data),
        "content_hash": record.get("content_hash") if record else None,
        "legacy_resume_id": record.get("legacy_resume_id") if record else None,
        "created_at": record.get("created_at") if record else None,
        "updated_at": record.get("updated_at") if record else None,
        "can_translate_from_other": other_ready,
        "other_slot": other_slot,
    }
    if include_content:
        payload["raw_text"] = raw_text
        payload["structured_data"] = structured_data if has_structured else None
        payload["template_settings"] = record.get("template_settings") if record else None
    return payload


def list_master_resume_slots(
    repo: JobRepository,
    settings: Settings,
) -> dict[str, Any]:
    """Retorna os 2 slots fixos (``pt`` e ``en``) com estado e limites de entrada."""
    records = {rec["slot"]: rec for rec in repo.list_master_resumes()}
    pt_rec = records.get("pt")
    en_rec = records.get("en")
    pt_ready = bool(pt_rec and has_meaningful_resume_content(pt_rec.get("structured_data") or {}))
    en_ready = bool(en_rec and has_meaningful_resume_content(en_rec.get("structured_data") or {}))

    slots = [
        serialize_master_slot("pt", pt_rec, other_ready=en_ready, include_content=False),
        serialize_master_slot("en", en_rec, other_ready=pt_ready, include_content=False),
    ]
    extraction_recs = get_recommended_models(settings, task="resume_extraction")
    return {
        "slots": slots,
        "ready_count": int(pt_ready) + int(en_ready),
        "limits": {
            "allowed_extensions": sorted(ALLOWED_RESUME_EXTENSIONS),
            "max_upload_bytes": MAX_RESUME_UPLOAD_BYTES,
            "max_text_chars": MAX_RESUME_TEXT_CHARS,
            "min_text_chars": MIN_RESUME_TEXT_CHARS,
        },
        "default_translation_model": _effective_translation_model(settings),
        "default_extraction_model": extraction_recs["default_model"],
        "recommended_extraction_models": extraction_recs["models"],
    }


def get_onboarding_recommended_models(
    settings: Settings,
    *,
    task: str = "resume_extraction",
) -> dict[str, Any]:
    """Retorna sugestões de modelos OpenRouter para tarefas de Master CV e Onboarding."""
    return get_recommended_models(settings, task=task)


def get_master_resume_slot(repo: JobRepository, slot: str) -> dict[str, Any]:
    normalized = normalize_master_slot(slot)
    other_slot: MasterSlot = "en" if normalized == "pt" else "pt"
    rec = repo.get_master_resume(normalized)
    other_rec = repo.get_master_resume(other_slot)
    other_ready = bool(
        other_rec and has_meaningful_resume_content(other_rec.get("structured_data") or {})
    )
    return serialize_master_slot(
        normalized,
        rec,
        other_ready=other_ready,
        include_content=True,
    )


def _persist_ingested_input(
    repo: JobRepository,
    *,
    slot: MasterSlot,
    parsed: ParsedResumeDocument,
    title: str | None = None,
) -> dict[str, Any]:
    existing = repo.get_master_resume(slot)
    existing_structured = (
        existing.get("structured_data")
        if existing and isinstance(existing.get("structured_data"), dict)
        else {}
    )
    existing_template = existing.get("template_settings") if existing else None
    existing_legacy_id = existing.get("legacy_resume_id") if existing else None

    clean_title = (title or "").strip() or None
    if clean_title is None:
        if parsed.source_filename:
            clean_title = Path(parsed.source_filename).stem or _SLOT_META[slot]["label"]
        elif existing and existing.get("title"):
            clean_title = str(existing["title"])
        else:
            clean_title = _SLOT_META[slot]["label"]

    source_filename = (
        parsed.source_filename
        if parsed.source_filename
        else (f"pasted_{slot}.md" if parsed.source_type == "paste" else None)
    )

    saved = repo.upsert_master_resume(
        slot,
        language=_SLOT_META[slot]["language"],
        structured_data=existing_structured,
        title=clean_title,
        source_filename=source_filename,
        raw_text=parsed.raw_text,
        template_settings=existing_template,
        content_hash=parsed.content_hash,
        legacy_resume_id=existing_legacy_id,
    )

    other_slot: MasterSlot = "en" if slot == "pt" else "pt"
    other_rec = repo.get_master_resume(other_slot)
    other_ready = bool(
        other_rec and has_meaningful_resume_content(other_rec.get("structured_data") or {})
    )
    return {
        "slot": serialize_master_slot(
            slot,
            saved,
            other_ready=other_ready,
            include_content=True,
        ),
        "ingestion": parsed.as_dict(),
    }


def ingest_master_resume_upload(
    repo: JobRepository,
    *,
    slot: str,
    filename: str,
    data: bytes,
    title: str | None = None,
) -> dict[str, Any]:
    """Processa upload ``.pdf``/``.docx``/``.txt``/``.md`` e salva o texto bruto no slot."""
    normalized = normalize_master_slot(slot)
    parsed = parse_resume_upload(filename, data, target_slot=normalized)
    return _persist_ingested_input(repo, slot=normalized, parsed=parsed, title=title)


def ingest_master_resume_paste(
    repo: JobRepository,
    *,
    slot: str,
    text: str,
    title: str | None = None,
    source_filename: str | None = None,
) -> dict[str, Any]:
    """Processa conteúdo colado (Markdown ou texto livre) e salva no slot."""
    normalized = normalize_master_slot(slot)
    parsed = parse_resume_pasted_text(
        text,
        source_filename=source_filename,
        target_slot=normalized,
    )
    return _persist_ingested_input(repo, slot=normalized, parsed=parsed, title=title)


async def extract_master_resume_slot(
    repo: JobRepository,
    settings: Settings,
    *,
    slot: str,
    model: str | None = None,
    reasoning_mode: str | None = None,
    openai_client: AsyncOpenAI | None = None,
) -> dict[str, Any]:
    """Converte o ``raw_text`` do ``slot`` em ``ResumeData`` estruturado via LLM."""
    normalized = normalize_master_slot(slot)
    existing = repo.get_master_resume(normalized)
    raw_text = str(existing.get("raw_text") or "").strip() if existing else ""
    if len(raw_text) < MIN_RESUME_TEXT_CHARS:
        slot_label = _SLOT_META[normalized]["label"]
        raise MasterResumeConflictError(
            f"O slot {slot_label} ainda não possui texto fonte suficiente carregado "
            "para extração estruturada. Envie um arquivo ou cole o conteúdo primeiro."
        )

    if openai_client is None and not settings.OPENROUTER_API_KEY.get_secret_value().strip():
        raise ValueError(
            "OPENROUTER_API_KEY não configurada. Configure a chave em Configurações antes de extrair."
        )

    effective_model = (model or "").strip() or get_recommended_models(
        settings, task="resume_extraction"
    )["default_model"]

    llm_client = NativeResumeLLMClient(
        settings,
        model=effective_model,
        reasoning_mode=reasoning_mode,
        openai_client=openai_client,
        repository=repo,
        stage="master-cv",
    )
    try:
        extraction = await extract_master_resume(
            raw_text,
            target_slot=normalized,
            llm_client=llm_client,
        )
    finally:
        await llm_client.aclose()

    saved = repo.upsert_master_resume(
        normalized,
        language=_SLOT_META[normalized]["language"],
        structured_data=extraction.structured_data,
        title=existing.get("title") if existing else _SLOT_META[normalized]["label"],
        source_filename=existing.get("source_filename") if existing else None,
        raw_text=str(existing.get("raw_text") or "") if existing else raw_text,
        template_settings=existing.get("template_settings") if existing else None,
        content_hash=extraction.content_hash,
        legacy_resume_id=existing.get("legacy_resume_id") if existing else None,
    )

    other_slot: MasterSlot = "en" if normalized == "pt" else "pt"
    other_rec = repo.get_master_resume(other_slot)
    other_ready = bool(
        other_rec and has_meaningful_resume_content(other_rec.get("structured_data") or {})
    )

    return {
        "slot": serialize_master_slot(
            normalized,
            saved,
            other_ready=other_ready,
            include_content=True,
        ),
        "extraction": {
            "slot": extraction.slot,
            "model": extraction.model,
            "warnings": extraction.warnings,
            "grounding": extraction.grounding.as_dict(),
            "summary": _summarize_structured_data(extraction.structured_data),
            "llm_usage": extraction.llm_usage,
        },
    }


async def translate_master_resume_slot(
    repo: JobRepository,
    settings: Settings,
    *,
    target_slot: str,
    model: str | None = None,
    reasoning_mode: str | None = None,
    openai_client: AsyncOpenAI | None = None,
) -> dict[str, Any]:
    """Gera o Master CV do ``target_slot`` traduzindo o outro slot já existente."""
    normalized_target = normalize_master_slot(target_slot)
    source_slot: MasterSlot = "en" if normalized_target == "pt" else "pt"

    source_rec = repo.get_master_resume(source_slot)
    if source_rec is None or not has_meaningful_resume_content(
        source_rec.get("structured_data") or {}
    ):
        source_label = _SLOT_META[source_slot]["label"]
        raise MasterResumeConflictError(
            f"O slot de origem ({source_label}) ainda não possui currículo estruturado pronto "
            "para ser traduzido."
        )

    if openai_client is None and not settings.OPENROUTER_API_KEY.get_secret_value().strip():
        raise ValueError(
            "OPENROUTER_API_KEY não configurada. Configure a chave em Configurações antes de traduzir."
        )

    llm_client = NativeResumeLLMClient(
        settings,
        model=model,
        reasoning_mode=reasoning_mode,
        openai_client=openai_client,
        repository=repo,
        stage="master-cv",
    )
    try:
        translation = await translate_master_resume(
            source_rec["structured_data"],
            source_slot=source_slot,
            target_slot=normalized_target,
            llm_client=llm_client,
        )
    finally:
        await llm_client.aclose()

    source_title = str(source_rec.get("title") or "").strip()
    target_title = (
        f"{_SLOT_META[normalized_target]['label']} (traduzido de {source_slot.upper()})"
        if not source_title
        else f"{source_title} ({normalized_target.upper()})"
    )

    saved = repo.upsert_master_resume(
        normalized_target,
        language=_SLOT_META[normalized_target]["language"],
        structured_data=translation.translated_data,
        title=target_title,
        source_filename=f"translated_from_{source_slot}.json",
        raw_text=translation.raw_text,
        template_settings=source_rec.get("template_settings"),
        content_hash=translation.content_hash,
    )

    return {
        "slot": serialize_master_slot(
            normalized_target,
            saved,
            other_ready=True,
            include_content=True,
        ),
        "translation": {
            "source_slot": translation.source_slot,
            "target_slot": translation.target_slot,
            "model": translation.model,
            "warnings": translation.warnings,
            "llm_usage": translation.llm_usage,
        },
    }


def clear_master_resume_slot(repo: JobRepository, slot: str) -> dict[str, Any]:
    """Remove o registro de um slot Master CV."""
    normalized = normalize_master_slot(slot)
    deleted = repo.delete_master_resume(normalized)
    other_slot: MasterSlot = "en" if normalized == "pt" else "pt"
    other_rec = repo.get_master_resume(other_slot)
    other_ready = bool(
        other_rec and has_meaningful_resume_content(other_rec.get("structured_data") or {})
    )
    return {
        "deleted": deleted,
        "slot": serialize_master_slot(
            normalized,
            None,
            other_ready=other_ready,
            include_content=True,
        ),
    }


__all__ = [
    "MasterResumeConflictError",
    "ResumeIngestionError",
    "clear_master_resume_slot",
    "extract_master_resume_slot",
    "get_master_resume_slot",
    "get_onboarding_recommended_models",
    "ingest_master_resume_paste",
    "ingest_master_resume_upload",
    "list_master_resume_slots",
    "normalize_master_slot",
    "serialize_master_slot",
    "translate_master_resume_slot",
]
