"""Módulo do agente autônomo de candidaturas (Fase 3)."""

from src.agent.applicator import (
    ApplicationReport,
    JobApplicator,
    apply_for_ready_jobs,
    build_application_prompt,
)
from src.agent.ats_playbooks import (
    ATS_PLAYBOOKS,
    ATSPlaybook,
    format_ats_playbook_block,
    get_ats_playbook,
    match_ats_family,
    normalize_ats_url,
)

__all__ = [
    "ATS_PLAYBOOKS",
    "ATSPlaybook",
    "ApplicationReport",
    "JobApplicator",
    "apply_for_ready_jobs",
    "build_application_prompt",
    "format_ats_playbook_block",
    "get_ats_playbook",
    "match_ats_family",
    "normalize_ats_url",
]
