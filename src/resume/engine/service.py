# Copyright 2026 job-agent Contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Orquestrador nativo de geração e re-exportação de currículos (substitui ResumeMatcherBridge)."""

from __future__ import annotations

import logging
import time
import uuid
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI

from src.config import (
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    load_profile,
)
from src.db import JobRepository
from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.migration import migrate_from_resume_matcher_db
from src.resume.engine.renderer import DEFAULT_TEMPLATE_SETTINGS, NativePdfRenderer
from src.resume.engine.schemas import has_meaningful_resume_content
from src.resume.engine.tailor import tailor_resume

logger = logging.getLogger(__name__)


class NativeResumeEngine:
    """Motor nativo in-process de adaptação (OpenRouter direto) e PDF (Playwright ``swiss-single``)."""

    def __init__(
        self,
        settings: Settings,
        *,
        profile: CandidateProfile | None = None,
        openai_client: AsyncOpenAI | None = None,
        pdf_renderer: NativePdfRenderer | None = None,
    ) -> None:
        self._settings = settings
        self._profile = profile
        self._profile_loaded = profile is not None
        self._openai_client = openai_client
        self._external_renderer = pdf_renderer is not None
        self._pdf_renderer = pdf_renderer or NativePdfRenderer(
            chromium_executable_path=settings.CHROMIUM_EXECUTABLE_PATH
        )

    async def aclose(self) -> None:
        if not self._external_renderer:
            await self._pdf_renderer.aclose()

    def _get_profile(self) -> CandidateProfile | None:
        if not self._profile_loaded:
            self._profile_loaded = True
            profile_path = getattr(self._settings, "PROFILE_PATH", None)
            if profile_path is not None and profile_path.exists():
                try:
                    self._profile = load_profile(profile_path)
                except Exception as exc:
                    logger.debug(
                        "perfil indisponível para guardrails do motor nativo",
                        extra={"profile_path": str(profile_path), "error": str(exc)[:200]},
                    )
        return self._profile

    def _headline_guard_kwargs(self) -> dict[str, Any]:
        profile = self._get_profile()
        if profile is None:
            return {}
        return {
            "gender_identity": profile.diversity.gender_identity,
            "never_claim_skills": tuple(profile.strict_constraints.never_claim_skills),
            "allowed_skills": tuple(s.name for s in profile.tech_stack.skills),
        }

    @staticmethod
    def _is_master_ready(master: dict[str, Any] | None) -> bool:
        if master is None:
            return False
        if not has_meaningful_resume_content(master.get("structured_data") or {}):
            return False
        return bool(master.get("is_reviewed", True))

    def _resolve_master_resume(
        self, repository: JobRepository, slot: str
    ) -> dict[str, Any]:
        from src.resume.matcher_bridge import ResumeMatcherError

        normalized_slot = "en" if slot.lower().startswith("en") else "pt"
        master = repository.get_master_resume(normalized_slot)
        if self._is_master_ready(master):
            assert master is not None
            return master

        # Fallback automático: tenta importar uma única vez do resume_matcher.db legado se existir
        legacy_db = (
            self._settings.RESUMEMATCHER_BACKEND_DIR / "data" / "resume_matcher.db"
        )
        if master is None and legacy_db.is_file():
            logger.info(
                "master_resumes[%s] ausente em jobs.db; importando automaticamente do banco legado",
                normalized_slot,
            )
            migrate_from_resume_matcher_db(
                source_db_path=legacy_db,
                target_db_path=self._settings.DB_PATH,
                preferred_pt_id=self._settings.RESUMEMATCHER_MASTER_RESUME_ID_PT,
                preferred_en_id=self._settings.RESUMEMATCHER_MASTER_RESUME_ID_EN,
                dry_run=False,
                create_backup=False,
                import_tailored=False,
            )
            master = repository.get_master_resume(normalized_slot)
            if self._is_master_ready(master):
                assert master is not None
                return master

        # Se existir o outro slot estruturado e revisado, faz fallback seguro para ele antes de falhar
        other_slot = "pt" if normalized_slot == "en" else "en"
        fallback = repository.get_master_resume(other_slot)
        if self._is_master_ready(fallback):
            assert fallback is not None
            logger.warning(
                "Master CV '%s' não encontrado/pronto em jobs.db; usando slot '%s' como fallback",
                normalized_slot,
                other_slot,
            )
            return fallback

        if (
            master is not None
            and has_meaningful_resume_content(master.get("structured_data") or {})
            and not master.get("is_reviewed", True)
        ) or (
            fallback is not None
            and has_meaningful_resume_content(fallback.get("structured_data") or {})
            and not fallback.get("is_reviewed", True)
        ):
            raise ResumeMatcherError(
                "Seu Master CV foi extraído, mas ainda está aguardando revisão. "
                "Revise o template na aba Currículos Master e clique em 'Marcar como Pronto'."
            )

        raise ResumeMatcherError(
            "Nenhum Master CV pronto cadastrado em jobs.db (tabela master_resumes). "
            "Cadastre, extraia e marque seus Master CVs como Pronto na aba Currículos Master."
        )

    def _effective_prompt_id(self) -> str:
        return (
            getattr(self._settings, "TAILORING_PROMPT_ID", None)
            or getattr(self._settings, "RESUMEMATCHER_PROMPT_ID", None)
            or "nudge"
        )

    def _effective_model(self) -> str:
        return (
            (getattr(self._settings, "TAILORING_MODEL", None) or "").strip()
            or (getattr(self._settings, "RESUMEMATCHER_MODEL", None) or "").strip()
            or self._settings.TRIAGE_MODEL
        )

    async def build_tailored_resume(
        self,
        job: JobPosting,
        *,
        repository: JobRepository,
        lang: str | None = None,
    ) -> Any:
        """Adapta o Master CV para ``job``, persiste em ``tailored_resumes`` e gera PDF nativo."""
        from src.resume.matcher_bridge import (
            ResumeMatcherError,
            TailoredBuildResult,
            _cleanup_obsolete_pdf,
            _extract_ats_summary,
            _write_and_validate_pdf,
            build_resume_pdf_filename,
            clean_jd_for_tailoring,
            detect_job_language,
            sanitize_headline_title,
        )

        if not job.raw_jd or not job.raw_jd.strip():
            raise ResumeMatcherError("vaga sem raw_jd para adaptação de CV")

        effective_lang = (
            "en"
            if (lang or detect_job_language(job.title, job.raw_jd))
            .lower()
            .startswith("en")
            else "pt"
        )
        master_rec = self._resolve_master_resume(repository, effective_lang)
        master_data = master_rec["structured_data"]
        template_settings = (
            master_rec.get("template_settings")
            if isinstance(master_rec.get("template_settings"), dict)
            else DEFAULT_TEMPLATE_SETTINGS
        )

        jd_payload = clean_jd_for_tailoring(job.raw_jd)
        profile = self._get_profile()
        forbidden_skills = (
            tuple(profile.strict_constraints.never_claim_skills)
            if profile is not None
            else ()
        )
        headline_guards = self._headline_guard_kwargs()
        safe_headline = sanitize_headline_title(
            job.title,
            company=job.company,
            exclude_patterns=self._settings.TITLE_EXCLUDE_PATTERNS,
            **headline_guards,
        )

        prompt_id = self._effective_prompt_id()
        model = self._effective_model()
        llm_client = NativeResumeLLMClient(
            self._settings,
            model=model,
            openai_client=self._openai_client,
            repository=repository,
            job_id=job.id,
            stage="build-cv",
        )
        try:
            tailor_res = await tailor_resume(
                master_resume=master_data,
                job_description=jd_payload,
                llm_client=llm_client,
                language=effective_lang,
                prompt_id=prompt_id,
                forbidden_skills=forbidden_skills,
                headline_override=safe_headline,
            )
            # Se job.title não rendeu headline segura, tenta role extraído pela LLM
            if not safe_headline and isinstance(tailor_res.job_keywords, dict):
                extracted_role = str(tailor_res.job_keywords.get("role") or "").strip()
                fallback_headline = sanitize_headline_title(
                    extracted_role,
                    company=job.company,
                    exclude_patterns=self._settings.TITLE_EXCLUDE_PATTERNS,
                    **headline_guards,
                )
                if fallback_headline:
                    pi = tailor_res.tailored_resume.setdefault("personalInfo", {})
                    if isinstance(pi, dict):
                        pi["title"] = fallback_headline
                    tailor_res.headline_applied = fallback_headline
        finally:
            await llm_client.aclose()

        existing_tr = repository.get_tailored_resume_by_job(job.id)
        tailored_id = existing_tr["id"] if existing_tr else str(uuid.uuid4())
        ats_score, ats_details = _extract_ats_summary(
            tailor_res.ats_score.model_dump(),
            tailored_resume_id=tailored_id,
            headline_applied=tailor_res.headline_applied,
        )

        repository.upsert_tailored_resume(
            job_id=job.id,
            master_slot=master_rec["slot"],
            language=effective_lang,
            structured_data=tailor_res.tailored_resume,
            resume_id=tailored_id,
            prompt_id=prompt_id,
            model=model,
            headline_applied=tailor_res.headline_applied,
            template_settings=template_settings,
            job_keywords=tailor_res.job_keywords,
            ats_score=ats_score,
            ats_details=ats_details,
            warnings=tailor_res.warnings,
        )

        self._settings.RESUMES_DIR.mkdir(parents=True, exist_ok=True)
        existing_owners = repository.get_pdf_path_owners()
        pdf_filename = build_resume_pdf_filename(
            job,
            profile,
            resumes_dir=self._settings.RESUMES_DIR,
            existing_pdf_owners=existing_owners,
        )
        pdf_path = self._settings.RESUMES_DIR / pdf_filename

        pdf_bytes = await self._pdf_renderer.render_resume_pdf_bytes(
            tailor_res.tailored_resume,
            template_settings=template_settings,
            lang=effective_lang,
        )
        _write_and_validate_pdf(pdf_path, pdf_bytes)
        _cleanup_obsolete_pdf(
            job.pdf_path,
            pdf_path,
            self._settings.RESUMES_DIR,
            repository=repository,
            current_job_id=job.id,
        )

        return TailoredBuildResult(
            pdf_path=pdf_path,
            used_backend_pdf=False,
            tailored_resume_id=tailored_id,
            headline_applied=tailor_res.headline_applied,
            ats_score=ats_score,
            ats_details=ats_details,
            llm_usage=tailor_res.llm_usage,
        )

    async def reexport_job_pdf(
        self,
        job: JobPosting,
        *,
        repository: JobRepository,
    ) -> dict[str, Any]:
        """Re-exporta o PDF nativamente a partir de ``tailored_resumes`` em ``jobs.db`` (sem custo LLM)."""
        from src.resume.matcher_bridge import (
            ResumeMatcherError,
            _cleanup_obsolete_pdf,
            _write_and_validate_pdf,
            build_resume_pdf_filename,
            detect_job_language,
        )

        tailored = repository.get_tailored_resume_by_job(job.id)
        if tailored is None:
            # Tenta recuperar por tailored_resume_id legado em ats_details
            ats_details = job.ats_details if isinstance(job.ats_details, dict) else {}
            legacy_id = str(ats_details.get("tailored_resume_id") or "").strip()
            if legacy_id:
                tailored = repository.get_tailored_resume(legacy_id)
            if tailored is None:
                legacy_db = (
                    self._settings.RESUMEMATCHER_BACKEND_DIR / "data" / "resume_matcher.db"
                )
                if legacy_id and legacy_db.is_file():
                    migrate_from_resume_matcher_db(
                        source_db_path=legacy_db,
                        target_db_path=self._settings.DB_PATH,
                        preferred_pt_id=self._settings.RESUMEMATCHER_MASTER_RESUME_ID_PT,
                        preferred_en_id=self._settings.RESUMEMATCHER_MASTER_RESUME_ID_EN,
                        dry_run=False,
                        create_backup=False,
                        import_tailored=True,
                    )
                    tailored = repository.get_tailored_resume_by_job(job.id)

        if tailored is None:
            raise ValueError(
                "Esta vaga ainda não possui currículo adaptado salvo em jobs.db; "
                "execute build-cv primeiro."
            )

        structured = tailored.get("structured_data")
        if not isinstance(structured, dict) or not structured:
            raise ResumeMatcherError(
                f"Currículo adaptado '{tailored['id']}' sem dados estruturados válidos."
            )

        effective_lang = (
            "en"
            if str(
                tailored.get("language") or detect_job_language(job.title, job.raw_jd)
            )
            .lower()
            .startswith("en")
            else "pt"
        )
        template_settings = (
            tailored.get("template_settings")
            if isinstance(tailored.get("template_settings"), dict)
            else DEFAULT_TEMPLATE_SETTINGS
        )

        pdf_bytes = await self._pdf_renderer.render_resume_pdf_bytes(
            structured,
            template_settings=template_settings,
            lang=effective_lang,
        )

        self._settings.RESUMES_DIR.mkdir(parents=True, exist_ok=True)
        existing_owners = repository.get_pdf_path_owners()
        pdf_filename = build_resume_pdf_filename(
            job,
            self._get_profile(),
            resumes_dir=self._settings.RESUMES_DIR,
            existing_pdf_owners=existing_owners,
        )
        pdf_path = self._settings.RESUMES_DIR / pdf_filename
        _write_and_validate_pdf(pdf_path, pdf_bytes)

        repository.update_status(job.id, job.status, pdf_path=pdf_path)
        refreshed = repository.get_job(job.id)
        updated_at = (
            refreshed.updated_at.isoformat()
            if refreshed is not None and refreshed.updated_at is not None
            else None
        )
        _cleanup_obsolete_pdf(
            job.pdf_path,
            pdf_path,
            self._settings.RESUMES_DIR,
            repository=repository,
            current_job_id=job.id,
        )

        return {
            "ok": True,
            "job_id": job.id,
            "tailored_resume_id": tailored["id"],
            "pdf_path": str(pdf_path),
            "bytes": pdf_path.stat().st_size,
            "used_backend_pdf": False,
            "updated_at": updated_at,
        }

    async def run(
        self,
        repository: JobRepository,
        *,
        max_jobs: int | None = None,
        job_id: str | None = None,
    ) -> Any:
        """Executa o lote ``build-cv`` nativamente sobre vagas ``TRIAGED_IN``."""
        from src.resume.matcher_bridge import (
            ResumeBuildReport,
            _norm_company_key,
            _precheck_job_expired,
            detect_job_language,
            sanitize_headline_title,
        )

        started = time.perf_counter()
        report = ResumeBuildReport()
        if job_id is not None:
            job = repository.get_job(job_id)
            if job is None:
                raise ValueError(f"Vaga não encontrada para build-cv: {job_id!r}")
            if not (job.raw_jd or "").strip():
                raise ValueError(
                    f"Vaga {job_id!r} não possui descrição (raw_jd) para gerar currículo."
                )
            jobs = [job]
        else:
            jobs = repository.list_by_status(JobStatus.TRIAGED_IN, limit=max_jobs)

        report.jobs_pending = len(jobs)
        if not jobs:
            logger.info("nenhuma vaga TRIAGED_IN pendente de geração de CV")
            return report

        existing_processed = repository.list_by_status(
            JobStatus.CV_READY,
            JobStatus.HITL_PENDING,
            JobStatus.APPLIED,
        )
        seen_title_company: set[tuple[str, str]] = set()
        for existing_job in existing_processed:
            if job_id is not None and existing_job.id == job_id:
                continue
            t_key = _norm_company_key(
                sanitize_headline_title(
                    existing_job.title,
                    company=existing_job.company,
                    exclude_patterns=(),
                )
                or existing_job.title
            )
            c_key = _norm_company_key(existing_job.company)
            if t_key and c_key:
                seen_title_company.add((t_key, c_key))

        for job in jobs:
            t_key = _norm_company_key(
                sanitize_headline_title(
                    job.title,
                    company=job.company,
                    exclude_patterns=(),
                )
                or job.title
            )
            c_key = _norm_company_key(job.company)
            if t_key and c_key and (t_key, c_key) in seen_title_company:
                report.jobs_skipped_duplicate += 1
                repository.update_status(
                    job.id,
                    JobStatus.TRIAGED_OUT,
                    error=(
                        f"duplicate_build_cv: vaga equivalente já possui CV/candidatura "
                        f"({job.title} | {job.company})"
                    )[:500],
                )
                continue

            if getattr(self._settings, "BUILD_CV_PRECHECK_EXPIRED", True):
                expired_reason = await _precheck_job_expired(job)
                if expired_reason is not None:
                    report.jobs_skipped_expired += 1
                    repository.update_status(
                        job.id,
                        JobStatus.EXPIRED,
                        error=f"precheck_build_cv: {expired_reason}"[:500],
                    )
                    continue

            job_lang = detect_job_language(job.title, job.raw_jd)
            try:
                res = await self.build_tailored_resume(
                    job, repository=repository, lang=job_lang
                )
            except Exception as exc:
                report.jobs_failed += 1
                repository.update_status(
                    job.id, JobStatus.ERROR, error=f"build-cv: {exc}"[:500]
                )
                logger.error(
                    "falha ao gerar CV adaptado (motor nativo)",
                    extra={
                        "job_id": job.id,
                        "title": job.title,
                        "company": job.company,
                        "error": str(exc)[:300],
                    },
                )
                continue

            repository.update_status(
                job.id,
                JobStatus.CV_READY,
                pdf_path=res.pdf_path,
                ats_score=res.ats_score,
                ats_details=res.ats_details,
            )
            if t_key and c_key:
                seen_title_company.add((t_key, c_key))
            report.cvs_built += 1
            report.rendered_locally_pdf += 1

            sub_scores = (res.ats_details or {}).get("sub_scores") or {}
            missing_kw = (res.ats_details or {}).get("missing_keywords") or []
            recommendations = (res.ats_details or {}).get("recommendations") or []
            if res.ats_score is not None:
                report.ats_scores.append(
                    {
                        "job_id": job.id,
                        "title": job.title,
                        "headline_applied": res.headline_applied,
                        "ats_score": res.ats_score,
                        "sub_scores": sub_scores,
                        "missing_keywords": missing_kw,
                        "recommendations": recommendations,
                    }
                )

            logger.info(
                "CV adaptado gerado com sucesso (motor nativo)",
                extra={
                    "job_id": job.id,
                    "title": job.title,
                    "company": job.company,
                    "headline_applied": res.headline_applied,
                    "ats_score": res.ats_score,
                    "pdf_path": str(res.pdf_path),
                    "bytes": res.pdf_path.stat().st_size,
                    "renderer": "native_playwright",
                },
            )

        report.duration_s = round(time.perf_counter() - started, 3)
        return report
