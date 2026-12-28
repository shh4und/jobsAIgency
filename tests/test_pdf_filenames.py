"""Testes unitários para F1 — nomes humanizados de PDF e migração."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import httpx

from src.config import (
    CandidateProfile,
    JobPosting,
    JobStatus,
    LocationPreferences,
    PersonalInfo,
    ProfessionalLinks,
    SalaryExpectation,
    Settings,
    TechStack,
)
from src.db import JobRepository
from src.resume.matcher_bridge import (
    ResumeMatcherBridge,
    build_resume_pdf_filename,
    migrate_resume_pdf_names,
)


def _make_profile(
    *,
    full_name: str = "Alexander de Oliveira Souza",
    preferred_name: str | None = "Alexander Souza",
) -> CandidateProfile:
    return CandidateProfile(
        personal=PersonalInfo(
            full_name=full_name,
            preferred_name=preferred_name,
            email="alex@example.test",
            phone="+5511999990000",
            city="São Paulo",
            state="SP",
            zip_code="01001-000",
        ),
        links=ProfessionalLinks(),
        tech_stack=TechStack(
            primary_role="Backend Engineer",
            seniority="mid",
            total_years_of_experience=3.0,
        ),
        salary=SalaryExpectation(),
        location=LocationPreferences(current_location="São Paulo, SP, Brasil"),
    )


def _make_settings(tmp: Path) -> Settings:
    data_dir = tmp / "data"
    resumes_dir = data_dir / "resumes"
    resumes_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        OPENROUTER_API_KEY="sk-or-test",
        CHROMIUM_USER_DATA_DIR=tmp / "chromium",
        DATA_DIR=data_dir,
        DB_PATH=data_dir / "jobs.db",
        PROFILE_PATH=data_dir / "perfil.json",
        BASE_CV_PATH=data_dir / "base_cv.md",
        RESUMES_DIR=resumes_dir,
        SESSION_LOGS_ENABLED=False,
        RESUMEMATCHER_AUTOSTART_FRONTEND=False,
        OPENROUTER_PROXY_AUTOSTART=False,
    )


class BuildResumePdfFilenameTests(unittest.TestCase):
    def test_standard_title_with_stack_subtitle(self) -> None:
        job = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/111001",
            title="Desenvolvedor Backend Pleno - NodeJS/Java/Python",
            company="Acme Tech",
        )
        profile = _make_profile()
        name = build_resume_pdf_filename(job, profile)
        self.assertEqual(
            name,
            f"Alexander_Souza-Desenvolvedor_Backend_Pleno-{job.id[:8]}.pdf",
        )
        self.assertLessEqual(len(name), 100)

    def test_accents_modality_and_company_suffix_are_cleaned(self) -> None:
        job = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/111002",
            title="[100% Remoto] Engenheiro de Software Sênior (Híbrido) - Acme Corp",
            company="Acme Corp",
        )
        profile = _make_profile(
            full_name="João Vítor da Conceição",
            preferred_name=None,
        )
        name = build_resume_pdf_filename(job, profile)
        self.assertEqual(
            name,
            f"Joao_Conceicao-Engenheiro_de_Software_Senior-{job.id[:8]}.pdf",
        )

    def test_gendered_titles_and_leading_codes_are_preserved_cleanly(self) -> None:
        profile = _make_profile()
        j1 = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/111006",
            title="Engenheiro(a) de Software Backend Pleno - Node/Python",
        )
        j2 = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/111007",
            title="3805 - Desenvolvedor(a) Fullstack Pleno",
        )
        j3 = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/111008",
            title="Tecnologia - Desenvolvedor Backend",
        )
        self.assertEqual(
            build_resume_pdf_filename(j1, profile),
            f"Alexander_Souza-Engenheiro_de_Software_Backend_Pleno-{j1.id[:8]}.pdf",
        )
        self.assertEqual(
            build_resume_pdf_filename(j2, profile),
            f"Alexander_Souza-Desenvolvedor_Fullstack_Pleno-{j2.id[:8]}.pdf",
        )
        self.assertEqual(
            build_resume_pdf_filename(j3, profile),
            f"Alexander_Souza-Desenvolvedor_Backend-{j3.id[:8]}.pdf",
        )

    def test_long_title_respects_word_and_char_limits(self) -> None:
        job = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/111003",
            title=(
                "Especialista Arquitetura Distribuida Microservicos "
                "Cloud Observabilidade Alta Escalabilidade Global"
            ),
        )
        profile = _make_profile()
        name = build_resume_pdf_filename(job, profile)
        self.assertLessEqual(len(name), 100)
        parts = name.removesuffix(".pdf").split("-")
        self.assertEqual(parts[0], "Alexander_Souza")
        self.assertEqual(parts[-1], job.id[:8])
        self.assertLessEqual(len(parts[1]), 42)
        self.assertLessEqual(len(parts[1].split("_")), 5)

    def test_missing_title_and_missing_profile_fallbacks(self) -> None:
        job = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/111004",
            title=None,
        )
        name = build_resume_pdf_filename(job, None)
        self.assertEqual(name, f"Curriculo-Vaga-{job.id[:8]}.pdf")

    def test_short_hash_collision_extends_to_12_chars(self) -> None:
        job = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/111005",
            title="Backend Engineer",
        )
        profile = _make_profile()
        first_name = f"Alexander_Souza-Backend_Engineer-{job.id[:8]}.pdf"
        with tempfile.TemporaryDirectory() as tmp:
            resumes_dir = Path(tmp)
            (resumes_dir / first_name).write_bytes(b"%PDF-1.4\n" + b"x" * 600)
            owners = {first_name.lower(): "0" * 64}
            resolved = build_resume_pdf_filename(
                job,
                profile,
                resumes_dir=resumes_dir,
                existing_pdf_owners=owners,
            )
            self.assertEqual(
                resolved,
                f"Alexander_Souza-Backend_Engineer-{job.id[:12]}.pdf",
            )


class PdfReexportAndMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_reexport_uses_humanized_name_and_cleans_obsolete_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            profile = _make_profile()
            cfg.PROFILE_PATH.write_text(
                json.dumps(profile.model_dump(mode="json")), encoding="utf-8"
            )
            pdf_payload = b"%PDF-1.4\n" + (b"0" * 1024) + b"\n%%EOF\n"

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/900555",
                    title="Desenvolvedor Python Pleno - API/Cloud",
                    company="BetaLabs",
                    raw_jd="Python FastAPI PostgreSQL",
                    status=JobStatus.CV_READY,
                    ats_details={"tailored_resume_id": "tailored-xyz"},
                )
                old_pdf = cfg.RESUMES_DIR / f"{job.id}.pdf"
                old_pdf.write_bytes(pdf_payload)
                job.pdf_path = old_pdf
                repo.insert_job(job)

                def handler(request: httpx.Request) -> httpx.Response:
                    if request.url.path == "/api/v1/health":
                        return httpx.Response(200, json={"status": "healthy"})
                    if request.url.path == "/api/v1/resumes":
                        return httpx.Response(
                            200,
                            json={"data": {"resume_id": "tailored-xyz", "template_settings": {}}},
                        )
                    if request.url.path == "/api/v1/resumes/tailored-xyz/pdf":
                        return httpx.Response(
                            200,
                            content=pdf_payload,
                            headers={"content-type": "application/pdf"},
                        )
                    return httpx.Response(404)

                client = httpx.AsyncClient(
                    base_url="http://127.0.0.1:8000",
                    transport=httpx.MockTransport(handler),
                )
                bridge = ResumeMatcherBridge(cfg, http_client=client)
                try:
                    res = await bridge.reexport_job_pdf(job, repository=repo)
                finally:
                    await bridge.aclose()
                    await client.aclose()

                new_pdf = Path(res["pdf_path"])
                self.assertEqual(
                    new_pdf.name,
                    f"Alexander_Souza-Desenvolvedor_Python_Pleno-{job.id[:8]}.pdf",
                )
                self.assertTrue(new_pdf.is_file())
                self.assertFalse(old_pdf.exists(), "PDF antigo obsoleto deve ser removido")
                refreshed = repo.get_job(job.id)
                assert refreshed is not None
                self.assertEqual(refreshed.pdf_path, new_pdf)

    def test_migrate_pdf_names_dry_run_and_apply_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            profile = _make_profile()
            cfg.PROFILE_PATH.write_text(
                json.dumps(profile.model_dump(mode="json")), encoding="utf-8"
            )
            pdf_payload = b"%PDF-1.4\n" + (b"0" * 1024) + b"\n%%EOF\n"
            # Arquivo solto não referenciado no banco deve permanecer intocado
            orphan_pdf = cfg.RESUMES_DIR / "orphan_backup_old.pdf"
            orphan_pdf.write_bytes(pdf_payload)

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/900777",
                    title="Engenheiro Backend Pleno | Go",
                    company="Gamma",
                    status=JobStatus.CV_READY,
                )
                old_pdf = cfg.RESUMES_DIR / f"{job.id}.pdf"
                old_pdf.write_bytes(pdf_payload)
                job.pdf_path = old_pdf
                repo.insert_job(job)

                dry = migrate_resume_pdf_names(cfg, repo, apply=False)
                self.assertEqual(dry.planned, 1)
                self.assertEqual(dry.renamed, 0)
                self.assertTrue(old_pdf.is_file())

                applied = migrate_resume_pdf_names(cfg, repo, apply=True)
                self.assertEqual(applied.renamed, 1)
                self.assertEqual(applied.errors, 0)
                self.assertFalse(old_pdf.exists())
                self.assertTrue(orphan_pdf.is_file())

                refreshed = repo.get_job(job.id)
                assert refreshed is not None and refreshed.pdf_path is not None
                self.assertEqual(
                    refreshed.pdf_path.name,
                    f"Alexander_Souza-Engenheiro_Backend_Pleno-{job.id[:8]}.pdf",
                )
                self.assertTrue(refreshed.pdf_path.is_file())

                # 2ª execução deve ser idempotente
                second = migrate_resume_pdf_names(cfg, repo, apply=True)
                self.assertEqual(second.renamed, 0)
                self.assertEqual(second.already_migrated, 1)


if __name__ == "__main__":
    unittest.main()
