"""Módulo do agente autônomo de candidaturas (Fase 3)."""

from src.agent.applicator import (
    ApplicationReport,
    JobApplicator,
    apply_for_ready_jobs,
    build_application_prompt,
)

__all__ = [
    "ApplicationReport",
    "JobApplicator",
    "apply_for_ready_jobs",
    "build_application_prompt",
]
