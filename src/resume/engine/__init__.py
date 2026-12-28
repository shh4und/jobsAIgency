"""Motor nativo de currículos do job-agent (schemas, tailoring, ATS, migração e PDF)."""

from src.resume.engine.ats import WEIGHTS, compute_ats_score, compute_title_match
from src.resume.engine.keyword_forcing import force_keywords, keyword_placements
from src.resume.engine.llm_client import NativeResumeLLMClient, parse_llm_json
from src.resume.engine.migration import MigrationReport, migrate_from_resume_matcher_db
from src.resume.engine.renderer import (
    DEFAULT_TEMPLATE_SETTINGS,
    NativePdfRenderer,
    build_running_header_css,
    format_date_range,
    group_skills,
    normalize_template_settings,
    render_swiss_single_html,
    resolve_pdf_options,
)
from src.resume.engine.resume_preservation import (
    finalize_ai_resume,
    grounding_review_warnings,
    pair_with_source,
)
from src.resume.engine.safety_nets import (
    MONTH_PATTERN,
    preserve_original_skills,
    preserve_personal_info,
    protect_custom_sections,
    restore_original_dates,
)
from src.resume.engine.schemas import (
    ATSScoreRecord,
    ATSSubScores,
    ImproveDiffResult,
    ResumeChange,
    ResumeData,
    TailoringResult,
    normalize_resume_data,
)
from src.resume.engine.service import NativeResumeEngine
from src.resume.engine.tailor import (
    analyze_keyword_gaps,
    apply_diffs,
    calculate_keyword_match,
    extract_job_keywords,
    remove_ai_phrases,
    tailor_resume,
    validate_master_alignment,
)
from src.resume.engine.text_match import (
    ats_keyword_in_text,
    keyword_in_text,
    normalize_skill_key,
)

__all__ = [
    "ATSScoreRecord",
    "ATSSubScores",
    "DEFAULT_TEMPLATE_SETTINGS",
    "ImproveDiffResult",
    "MONTH_PATTERN",
    "MigrationReport",
    "NativePdfRenderer",
    "NativeResumeEngine",
    "NativeResumeLLMClient",
    "ResumeChange",
    "ResumeData",
    "TailoringResult",
    "WEIGHTS",
    "analyze_keyword_gaps",
    "apply_diffs",
    "ats_keyword_in_text",
    "build_running_header_css",
    "calculate_keyword_match",
    "compute_ats_score",
    "compute_title_match",
    "extract_job_keywords",
    "finalize_ai_resume",
    "force_keywords",
    "format_date_range",
    "grounding_review_warnings",
    "group_skills",
    "keyword_in_text",
    "keyword_placements",
    "migrate_from_resume_matcher_db",
    "normalize_resume_data",
    "normalize_skill_key",
    "normalize_template_settings",
    "pair_with_source",
    "parse_llm_json",
    "preserve_original_skills",
    "preserve_personal_info",
    "protect_custom_sections",
    "remove_ai_phrases",
    "render_swiss_single_html",
    "resolve_pdf_options",
    "restore_original_dates",
    "tailor_resume",
    "validate_master_alignment",
]
