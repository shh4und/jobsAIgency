"""Motor nativo de currículos do job-agent (schemas, tailoring, ATS, migração e PDF)."""

from src.resume.engine.ats import WEIGHTS, compute_ats_score, compute_title_match
from src.resume.engine.cover_letter import (
    CoverLetterResult,
    generate_cover_letter,
    sanitize_cover_letter_text,
)
from src.resume.engine.extractor import (
    ExtractionGroundingReport,
    MasterExtractionResult,
    extract_master_resume,
    verify_and_sanitize_extraction,
)
from src.resume.engine.ingestion import (
    ALLOWED_RESUME_EXTENSIONS,
    MAX_RESUME_UPLOAD_BYTES,
    ParsedResumeDocument,
    ResumeIngestionError,
    detect_resume_language,
    extract_text_from_docx,
    extract_text_from_pdf,
    extract_text_from_plain,
    normalize_extracted_text,
    parse_resume_pasted_text,
    parse_resume_upload,
    resume_data_to_raw_text,
)
from src.resume.engine.interview_prep import (
    InterviewPrepData,
    InterviewPrepQuestion,
    InterviewPrepResult,
    InterviewPrepSkillGap,
    generate_interview_prep,
)
from src.resume.engine.keyword_forcing import force_keywords, keyword_placements
from src.resume.engine.language import detect_job_language
from src.resume.engine.llm_client import NativeResumeLLMClient, parse_llm_json
from src.resume.engine.model_recommendations import (
    RecommendedModelPreset,
    get_recommended_models,
    normalize_model_task,
)
from src.resume.engine.migration import MigrationReport, migrate_from_resume_matcher_db
from src.resume.engine.renderer import (
    DEFAULT_TEMPLATE_SETTINGS,
    SWISS_TEMPLATE_PRESETS,
    NativePdfRenderer,
    build_running_header_css,
    format_date_range,
    get_template_presets,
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
from src.resume.engine.translator import (
    DEFAULT_SECTION_DISPLAY_NAMES,
    MasterTranslationResult,
    preserve_translated_facts,
    translate_master_resume,
)

__all__ = [
    "ALLOWED_RESUME_EXTENSIONS",
    "ATSScoreRecord",
    "ATSSubScores",
    "CoverLetterResult",
    "DEFAULT_SECTION_DISPLAY_NAMES",
    "DEFAULT_TEMPLATE_SETTINGS",
    "ExtractionGroundingReport",
    "ImproveDiffResult",
    "InterviewPrepData",
    "InterviewPrepQuestion",
    "InterviewPrepResult",
    "InterviewPrepSkillGap",
    "MAX_RESUME_UPLOAD_BYTES",
    "MONTH_PATTERN",
    "MasterExtractionResult",
    "MasterTranslationResult",
    "MigrationReport",
    "NativePdfRenderer",
    "NativeResumeEngine",
    "NativeResumeLLMClient",
    "ParsedResumeDocument",
    "RecommendedModelPreset",
    "ResumeChange",
    "ResumeData",
    "ResumeIngestionError",
    "SWISS_TEMPLATE_PRESETS",
    "TailoringResult",
    "WEIGHTS",
    "analyze_keyword_gaps",
    "apply_diffs",
    "ats_keyword_in_text",
    "build_running_header_css",
    "calculate_keyword_match",
    "compute_ats_score",
    "compute_title_match",
    "detect_job_language",
    "detect_resume_language",
    "extract_job_keywords",
    "extract_master_resume",
    "extract_text_from_docx",
    "extract_text_from_pdf",
    "extract_text_from_plain",
    "finalize_ai_resume",
    "force_keywords",
    "format_date_range",
    "generate_cover_letter",
    "generate_interview_prep",
    "get_recommended_models",
    "get_template_presets",
    "grounding_review_warnings",
    "group_skills",
    "keyword_in_text",
    "keyword_placements",
    "migrate_from_resume_matcher_db",
    "normalize_extracted_text",
    "normalize_model_task",
    "normalize_resume_data",
    "normalize_skill_key",
    "normalize_template_settings",
    "pair_with_source",
    "parse_llm_json",
    "parse_resume_pasted_text",
    "parse_resume_upload",
    "preserve_original_skills",
    "preserve_personal_info",
    "preserve_translated_facts",
    "protect_custom_sections",
    "remove_ai_phrases",
    "render_swiss_single_html",
    "resolve_pdf_options",
    "restore_original_dates",
    "resume_data_to_raw_text",
    "sanitize_cover_letter_text",
    "tailor_resume",
    "translate_master_resume",
    "validate_master_alignment",
    "verify_and_sanitize_extraction",
]
