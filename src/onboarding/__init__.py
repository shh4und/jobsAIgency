"""Módulos de onboarding assistido por IA (FUT-3 Perfil e FUT-4 Banco de Perguntas)."""

from src.onboarding.profile_extractor import (
    MAX_CONTEXT_DOCUMENTS,
    MAX_CONTEXT_TEXT_CHARS,
    ContextDocumentInput,
    EssentialFieldCheck,
    ProfileExtractionResult,
    ProfileGroundingReport,
    evaluate_essential_profile_fields,
    extract_candidate_profile,
    verify_and_sanitize_profile_draft,
)

__all__ = [
    "ContextDocumentInput",
    "EssentialFieldCheck",
    "MAX_CONTEXT_DOCUMENTS",
    "MAX_CONTEXT_TEXT_CHARS",
    "ProfileExtractionResult",
    "ProfileGroundingReport",
    "evaluate_essential_profile_fields",
    "extract_candidate_profile",
    "verify_and_sanitize_profile_draft",
]
