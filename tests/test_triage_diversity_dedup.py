"""Testes unitários para Stage 0 (experiência vs idade da empresa, diversidade/PcD),
Stage 2 logging/persistência de custos LLM e deduplicação por JD exata."""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from src.config import CandidateProfile, JobPosting, JobStatus, Settings, SourcePlatform
from src.db import JobRepository
from src.scraper.jd_extractor import (
    ExtractedJobPage,
    ExtractionReport,
    JDExtractor,
    compute_jd_hash,
    find_exact_jd_duplicate,
)
from src.triage.classifier import (
    JobTriageClassifier,
    check_hard_disqualifiers,
    detect_diversity_exclusivity_violation,
    detect_jd_experience_or_seniority_violation,
)


def _make_profile(*, diversity: dict[str, Any] | None = None) -> CandidateProfile:
    payload: dict[str, Any] = {
        "target_seniority": ["Junior", "Pleno", "Mid-Level"],
        "personal": {
            "full_name": "Candidato Teste",
            "email": "teste@example.com",
            "phone": "+5579999999999",
            "city": "Itabaiana",
            "state": "SE",
            "country": "Brasil",
            "zip_code": "49500-000",
        },
        "links": {
            "github": "https://github.com/candidato",
            "linkedin": "https://linkedin.com/in/candidato",
        },
        "tech_stack": {
            "primary_role": "Backend Software Engineer",
            "seniority": "junior",
            "total_years_of_experience": 2,
            "skills": [
                {"name": "Python", "years_of_experience": 2, "level": "advanced"},
            ],
        },
        "languages": [{"language": "Português", "proficiency": "native"}],
        "salary": {"currency": "BRL", "period": "monthly", "minimum": 3000, "target": 5000},
        "location": {
            "current_location": "Itabaiana, SE, Brasil",
            "work_models": ["remote", "hybrid", "onsite"],
            "hybrid_cities": ["Aracaju, SE", "Itabaiana, SE"],
            "onsite_cities": ["Aracaju, SE", "Itabaiana, SE"],
            "willing_to_relocate": False,
        },
        "summary": "Desenvolvedor Backend Python.",
    }
    if diversity is not None:
        payload["diversity"] = diversity
    return CandidateProfile.model_validate(payload)


def _make_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        _env_file=None,
        OPENROUTER_API_KEY="sk-or-test-key",
        BROWSER_AGENT_MODEL="google/gemini-2.5-flash",
        CHROMIUM_USER_DATA_DIR=tmp_path / "chrome-profile",
        DATA_DIR=data_dir,
        DB_PATH=data_dir / "jobs.db",
        PROFILE_PATH=data_dir / "perfil.json",
        BASE_CV_PATH=data_dir / "base_cv.md",
        TRIAGE_MIN_JD_CHARS_HITL=0,
        RESUMES_DIR=data_dir / "resumes",
        SCRAPER_MIN_DELAY_SECONDS=0.0,
        SCRAPER_MAX_DELAY_SECONDS=0.0,
    )


class TestStage0ExperienceVsCompanyAge(unittest.TestCase):
    def test_autbank_company_age_does_not_trigger_false_rejection(self) -> None:
        autbank_jd = (
            "Sobre a empresa: A AUTBANK possui mais de 35 anos de experiência, "
            "somos pioneiros em tecnologia bancária e referência em inovação financeira.\n"
            "Requisitos: 2+ anos de experiência com Python, SQL e APIs REST."
        )
        self.assertIsNone(detect_jd_experience_or_seniority_violation(autbank_jd, max_years=4))
        self.assertIsNone(
            check_hard_disqualifiers(
                "Desenvolvedor Backend Python Pleno",
                _make_profile(),
                raw_jd=autbank_jd,
            )
        )

    def test_company_bio_keywords_and_25_year_sanity_cap(self) -> None:
        bio_cases = (
            "A FinanceTech possui mais de 18 anos de experiência no setor bancário.",
            "Somos pioneiros com mais de 20 anos de experiência em pagamentos digitais.",
            "Somos referência nacional com mais de 12 anos de atuação em cloud.",
            "Fundada há mais de 15 anos de atuação em engenharia de software.",
            "Nossa marca atua há mais de 10 anos de experiência em varejo digital.",
            "Com uma história de mais de 22 anos de experiência em sistemas corporativos.",
            # Mesmo sem keyword de bio, > 25 anos é filtrado pelo teto de sanidade (<= 25)
            "Com mais de 30 anos de experiência entregando plataformas escaláveis.",
        )
        for jd in bio_cases:
            with self.subTest(jd=jd):
                self.assertIsNone(detect_jd_experience_or_seniority_violation(jd, max_years=4))

    def test_genuine_candidate_experience_requirements_still_rejected(self) -> None:
        bad_cases = (
            "Requisitos obrigatórios: mais de 4 anos de experiência com Python e FastAPI.",
            "Buscamos profissional com mais de 5 anos de experiência em arquitetura backend.",
            "Requirements: more than 5 years of software engineering experience.",
            "Experiência mínima de 6 anos em desenvolvimento de APIs.",
        )
        for jd in bad_cases:
            with self.subTest(jd=jd):
                self.assertIsNotNone(
                    detect_jd_experience_or_seniority_violation(jd, max_years=4)
                )


class TestStage0DiversityFilters(unittest.TestCase):
    def test_pcd_exclusive_rejected_when_is_pcd_false(self) -> None:
        profile = _make_profile(diversity={"is_pcd": False})
        exclusive_cases = (
            ("Desenvolvedor Python (PcD)", "Atuação remota com Python e FastAPI."),
            ("Desenvolvedor Backend - PcD", "Atuação remota com Python e FastAPI."),
            ("Desenvolvedor Backend | PCD", "Atuação remota com Python e FastAPI."),
            ("Desenvolvedor Python Pleno", "Vaga exclusiva PcD para atuar em squad backend."),
            ("Desenvolvedor Python Pleno", "Oportunidade exclusiva para PcD em engenharia."),
            (
                "Desenvolvedor Python Pleno",
                "Esta é uma vaga exclusiva para pessoas com deficiência.",
            ),
            ("Desenvolvedor Python Pleno", "Vaga afirmativa para PcD (100% remota)."),
            ("Desenvolvedor Python Pleno", "Requisitos: somente PcD com laudo caracterizador."),
            ("Desenvolvedor Python Pleno", "Candidaturas apenas PcD."),
        )
        for title, jd in exclusive_cases:
            with self.subTest(title=title, jd=jd):
                reason = detect_diversity_exclusivity_violation(title, jd, profile)
                self.assertIsNotNone(reason)
                self.assertIn("PcD", reason or "")
                self.assertIsNotNone(check_hard_disqualifiers(title, profile, raw_jd=jd))

    def test_pcd_generic_inclusion_footer_never_rejected_including_cerc_real_sentence(self) -> None:
        profile = _make_profile(diversity={"is_pcd": False})
        safe_cases = (
            (
                "Desenvolvedor Backend Python Pleno",
                "Responsabilidades em Python e APIs REST.\n"
                "Valorizamos a diversidade e incentivamos a candidatura de pessoas com deficiência (PCD).",
            ),
            (
                "Engenheiro de Software",
                "Todas as nossas vagas são elegíveis para pessoas com deficiência (PcD).",
            ),
            (
                "Desenvolvedor Python (também para PcD)",
                "Vaga aberta para todos os perfis, também para PcD.",
            ),
            (
                "Desenvolvedor Python",
                "Observação: vaga não exclusiva para PcD, aberta à ampla concorrência.",
            ),
        )
        for title, jd in safe_cases:
            with self.subTest(title=title, jd=jd):
                self.assertIsNone(detect_diversity_exclusivity_violation(title, jd, profile))
                self.assertIsNone(check_hard_disqualifiers(title, profile, raw_jd=jd))

    def test_pcd_candidate_passes_pcd_exclusive_jobs(self) -> None:
        pcd_profile = _make_profile(diversity={"is_pcd": True, "pcd_types": ["fisica"]})
        self.assertIsNone(
            detect_diversity_exclusivity_violation(
                "Desenvolvedor Python (PcD)",
                "Vaga exclusiva para pessoas com deficiência.",
                pcd_profile,
            )
        )

    def test_gender_exclusive_filters(self) -> None:
        women_jds = (
            "Vaga exclusiva para mulheres em tecnologia.",
            "Vaga afirmativa para mulheres na engenharia.",
            "Oportunidade exclusiva para mulheres com Python.",
            "Processo seletivo apenas mulheres.",
            "Women only engineering cohort.",
        )
        trans_jds = (
            "Vaga afirmativa para pessoas trans em desenvolvimento backend.",
            "Oportunidade exclusiva para pessoas trans.",
        )

        # Homem cis e homem trans rejeitados em vagas exclusivas para mulheres
        for gid in ("homem_cis", "homem_trans"):
            prof = _make_profile(diversity={"gender_identity": gid})
            for jd in women_jds:
                with self.subTest(gid=gid, jd=jd):
                    self.assertIsNotNone(
                        detect_diversity_exclusivity_violation("Dev Python", jd, prof)
                    )

        # Mulher cis, mulher trans, None e prefer_not_to_say passam em vagas para mulheres
        for gid in ("mulher_cis", "mulher_trans", None, "prefer_not_to_say"):
            prof = _make_profile(diversity={"gender_identity": gid})
            for jd in women_jds:
                with self.subTest(gid=gid, jd=jd):
                    self.assertIsNone(
                        detect_diversity_exclusivity_violation("Dev Python", jd, prof)
                    )

        # Pessoas cis rejeitadas em vagas exclusivas para pessoas trans
        for gid in ("homem_cis", "mulher_cis"):
            prof = _make_profile(diversity={"gender_identity": gid})
            for jd in trans_jds:
                with self.subTest(gid=gid, jd=jd):
                    self.assertIsNotNone(
                        detect_diversity_exclusivity_violation("Dev Python", jd, prof)
                    )

        # Pessoas trans, não-binárias, None e prefer_not_to_say passam em vagas para pessoas trans
        for gid in ("mulher_trans", "homem_trans", "nao_binario", None, "prefer_not_to_say"):
            prof = _make_profile(diversity={"gender_identity": gid})
            for jd in trans_jds:
                with self.subTest(gid=gid, jd=jd):
                    self.assertIsNone(
                        detect_diversity_exclusivity_violation("Dev Python", jd, prof)
                    )

        # Rodapé inclusivo genérico nunca rejeita
        prof_homem = _make_profile(diversity={"gender_identity": "homem_cis"})
        self.assertIsNone(
            detect_diversity_exclusivity_violation(
                "Dev Python",
                "Incentivamos fortemente a candidatura de mulheres e pessoas trans.",
                prof_homem,
            )
        )

    def test_race_ethnicity_exclusive_filters(self) -> None:
        black_jds = (
            "Vaga exclusiva para pessoas negras em engenharia.",
            "Vaga afirmativa para pessoas negras com Python.",
            "Oportunidade exclusiva para pessoas pretas.",
        )
        indigenous_jds = (
            "Vaga afirmativa para indígenas na área de dados.",
            "Oportunidade exclusiva para indígenas.",
        )

        # Branca e amarela rejeitadas para vagas exclusivas de pessoas negras
        for race in ("branca", "amarela"):
            prof = _make_profile(diversity={"race_ethnicity": race})
            for jd in black_jds:
                with self.subTest(race=race, jd=jd):
                    self.assertIsNotNone(
                        detect_diversity_exclusivity_violation("Dev Python", jd, prof)
                    )

        # Preta, parda, None e prefer_not_to_say passam em vagas para pessoas negras
        for race in ("preta", "parda", None, "prefer_not_to_say"):
            prof = _make_profile(diversity={"race_ethnicity": race})
            for jd in black_jds:
                with self.subTest(race=race, jd=jd):
                    self.assertIsNone(
                        detect_diversity_exclusivity_violation("Dev Python", jd, prof)
                    )

        # Não-indígenas explícitos rejeitados em vagas exclusivas para indígenas
        for race in ("branca", "preta", "parda", "amarela"):
            prof = _make_profile(diversity={"race_ethnicity": race})
            for jd in indigenous_jds:
                with self.subTest(race=race, jd=jd):
                    self.assertIsNotNone(
                        detect_diversity_exclusivity_violation("Dev Python", jd, prof)
                    )

        # Indígena, None e prefer_not_to_say passam
        for race in ("indigena", None, "prefer_not_to_say"):
            prof = _make_profile(diversity={"race_ethnicity": race})
            for jd in indigenous_jds:
                with self.subTest(race=race, jd=jd):
                    self.assertIsNone(
                        detect_diversity_exclusivity_violation("Dev Python", jd, prof)
                    )

        # Vaga afirmativa combinada ("pessoas negras e indígenas") aceita preta, parda e indígena
        combined_jd = "Vaga afirmativa para pessoas negras e indígenas em engenharia."
        for race in ("preta", "parda", "indigena"):
            self.assertIsNone(
                detect_diversity_exclusivity_violation(
                    "Dev Python", combined_jd, _make_profile(diversity={"race_ethnicity": race})
                )
            )
        self.assertIsNotNone(
            detect_diversity_exclusivity_violation(
                "Dev Python", combined_jd, _make_profile(diversity={"race_ethnicity": "branca"})
            )
        )


class TestExactJdDeduplication(unittest.IsolatedAsyncioTestCase):
    LONG_JD = (
        "Buscamos Desenvolvedor Backend Python Pleno para projetar, implementar e manter "
        "microsserviços de alta disponibilidade com FastAPI, PostgreSQL, Redis, Docker, "
        "mensageria assíncrona, observabilidade e cobertura de testes automatizados em equipe ágil."
    )

    def test_compute_jd_hash_requires_200_chars(self) -> None:
        self.assertGreaterEqual(len(self.LONG_JD), 200)
        self.assertIsNotNone(compute_jd_hash(self.LONG_JD))
        self.assertIsNone(compute_jd_hash("Descrição curta com menos de 200 caracteres."))
        # Normalização de whitespace e maiúsculas gera o mesmo hash
        spaced = "  " + self.LONG_JD.upper().replace(" ", "\n   ") + "  "
        self.assertEqual(compute_jd_hash(self.LONG_JD), compute_jd_hash(spaced))

    async def test_duplicate_marks_new_job_triaged_out_without_touching_existing_applied_job(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            with JobRepository(settings.DB_PATH) as repo:
                existing = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/900001",
                    source_platform=SourcePlatform.LINKEDIN,
                    title="Desenvolvedor Python Pleno",
                    company="Acme Tech",
                )
                dup_new = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/900002",
                    source_platform=SourcePlatform.LINKEDIN,
                )
                diff_jd_same_company_title = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/900003",
                    source_platform=SourcePlatform.LINKEDIN,
                )
                short_jd_job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/900004",
                    source_platform=SourcePlatform.LINKEDIN,
                )
                repo.insert_jobs([existing, dup_new, diff_jd_same_company_title, short_jd_job])
                repo.save_extracted_jd(
                    existing.id,
                    raw_jd=self.LONG_JD,
                    title="Desenvolvedor Python Pleno",
                    company="Acme Tech",
                )
                repo.mark_applied(existing.id)
                existing_before = repo.get_job(existing.id)
                assert existing_before is not None

                # Verifica helper diretamente
                found = find_exact_jd_duplicate(
                    repo,
                    job_id=dup_new.id,
                    company="ACME TECH",
                    raw_jd=self.LONG_JD.replace(" ", "  \n "),
                )
                self.assertIsNotNone(found)
                assert found is not None
                self.assertEqual(found.id, existing.id)

                extractor = JDExtractor(settings)
                fake_page = SimpleNamespace(url="about:blank")
                fake_context = SimpleNamespace(pages=[fake_page])
                short_jd = "Vaga Python com FastAPI e PostgreSQL em time remoto de engenharia de software." * 1
                self.assertLess(len(short_jd), 200)

                async def _fake_scrape(_page: Any, job: JobPosting) -> ExtractedJobPage:
                    if job.id == dup_new.id:
                        return ExtractedJobPage(
                            raw_jd=self.LONG_JD.replace(" ", "  "),
                            title="Desenvolvedor Python Pleno",
                            company="Acme Tech",
                            posted_at="2026-12-18",
                            posted_at_source="dom_relative",
                        )
                    if job.id == diff_jd_same_company_title.id:
                        return ExtractedJobPage(
                            raw_jd=self.LONG_JD + " Requisito adicional: experiência com Kafka.",
                            title="Desenvolvedor Python Pleno",
                            company="Acme Tech",
                        )
                    return ExtractedJobPage(
                        raw_jd=short_jd,
                        title="Desenvolvedor Python Pleno",
                        company="Acme Tech",
                    )

                report = ExtractionReport(jobs_pending=3)
                with patch.object(extractor, "_scrape_job_page", side_effect=_fake_scrape):
                    await extractor._process_batch(
                        fake_context,  # type: ignore[arg-type]
                        [dup_new, diff_jd_same_company_title, short_jd_job],
                        repo,
                        report,
                    )

                self.assertEqual(report.jobs_deduplicated, 1)
                self.assertEqual(report.jobs_fetched, 2)

                # Duplicata exata marcada como TRIAGED_OUT com reasoning esperado
                dup_after = repo.get_job(dup_new.id)
                assert dup_after is not None
                self.assertEqual(dup_after.status, JobStatus.TRIAGED_OUT)
                self.assertEqual(
                    dup_after.triage_reasoning,
                    f"Duplicata exata da vaga {existing.id[:12]} (APPLIED)",
                )
                self.assertEqual(dup_after.posted_at, "2026-12-18")

                # Vaga existente APPLIED intacta
                existing_after = repo.get_job(existing.id)
                assert existing_after is not None
                self.assertEqual(existing_after.status, JobStatus.APPLIED)
                self.assertEqual(existing_after.applied_at, existing_before.applied_at)

                # Mesma empresa + mesmo título mas JD diferente NÃO é descartada
                diff_after = repo.get_job(diff_jd_same_company_title.id)
                assert diff_after is not None
                self.assertEqual(diff_after.status, JobStatus.JD_FETCHED)

                # JD < 200 chars NÃO é deduplicada
                short_after = repo.get_job(short_jd_job.id)
                assert short_after is not None
                self.assertEqual(short_after.status, JobStatus.JD_FETCHED)

    def test_does_not_dedup_against_triaged_out_or_expired_or_different_company(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            with JobRepository(settings.DB_PATH) as repo:
                old_rejected = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/910001",
                    source_platform=SourcePlatform.LINKEDIN,
                )
                other_company = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/910002",
                    source_platform=SourcePlatform.LINKEDIN,
                )
                candidate = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/910003",
                    source_platform=SourcePlatform.LINKEDIN,
                )
                repo.insert_jobs([old_rejected, other_company, candidate])
                repo.save_extracted_jd(
                    old_rejected.id,
                    raw_jd=self.LONG_JD,
                    title="Dev Python",
                    company="Acme Tech",
                    status=JobStatus.TRIAGED_OUT,
                )
                repo.save_extracted_jd(
                    other_company.id,
                    raw_jd=self.LONG_JD,
                    title="Dev Python",
                    company="Outra Empresa",
                    status=JobStatus.CV_READY,
                )

                self.assertIsNone(
                    find_exact_jd_duplicate(
                        repo,
                        job_id=candidate.id,
                        company="Acme Tech",
                        raw_jd=self.LONG_JD,
                    )
                )


class TestStage2CostLoggingAndPersistence(unittest.IsolatedAsyncioTestCase):
    async def test_stage2_logs_top_level_cost_usd_and_persists_to_repository(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            profile = _make_profile()

            class FakeCompletions:
                def __init__(self, responses: list[Any]) -> None:
                    self._responses = list(responses)

                async def create(self, **kwargs: Any) -> Any:
                    return self._responses.pop(0)

            payload_ok = {
                "title": "Desenvolvedor Python Pleno",
                "company": "BetaCo",
                "match_score": 84,
                "decision": "APPROVE",
                "missing_requirements": [],
                "reasoning": "Bom alinhamento técnico.",
                "required_seniority": "Pleno",
                "min_years_required": 2,
            }
            resp_with_cost = SimpleNamespace(
                id="gen-triage-001",
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content=json.dumps(payload_ok, ensure_ascii=False))
                    )
                ],
                usage=SimpleNamespace(
                    model_dump=lambda: {
                        "prompt_tokens": 1450,
                        "completion_tokens": 190,
                        "total_tokens": 1640,
                        "cost": 0.00048,
                        "prompt_tokens_details": {"cached_tokens": 320},
                    }
                ),
            )
            resp_zero_cost = SimpleNamespace(
                id="gen-triage-002",
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content=json.dumps(payload_ok, ensure_ascii=False))
                    )
                ],
                usage={"prompt_tokens": 500, "completion_tokens": 100, "cost": 0.0},
            )
            fake_client = SimpleNamespace(
                chat=SimpleNamespace(
                    completions=FakeCompletions([resp_with_cost, resp_zero_cost])
                ),
                close=lambda: asyncio.sleep(0),
            )

            records: list[logging.LogRecord] = []

            class _CaptureHandler(logging.Handler):
                def emit(self, record: logging.LogRecord) -> None:
                    records.append(record)

            triage_logger = logging.getLogger("src.triage.classifier")
            prev_level = triage_logger.level
            handler = _CaptureHandler(level=logging.DEBUG)
            triage_logger.addHandler(handler)
            triage_logger.setLevel(logging.DEBUG)

            try:
                with JobRepository(settings.DB_PATH) as repo:
                    j1 = JobPosting(canonical_url="https://www.linkedin.com/jobs/view/800001")
                    j2 = JobPosting(canonical_url="https://www.linkedin.com/jobs/view/800002")
                    repo.insert_jobs([j1, j2])
                    repo.save_extracted_jd(
                        j1.id,
                        raw_jd="Vaga remota de Desenvolvedor Backend Python com FastAPI e SQL. " * 4,
                        title="Desenvolvedor Python Pleno",
                        company="BetaCo",
                    )
                    repo.save_extracted_jd(
                        j2.id,
                        raw_jd="Vaga remota de Desenvolvedor Backend Python com Django e SQL. " * 4,
                        title="Desenvolvedor Python Pleno",
                        company="BetaCo",
                    )

                    clf = JobTriageClassifier(
                        settings, profile, client=fake_client  # type: ignore[arg-type]
                    )
                    report = await clf.run(repo, concurrency=1)
                    self.assertEqual(report.stage2_llm_evaluated, 2)
                    self.assertEqual(report.jobs_approved, 2)

                    stage2_logs = [
                        r for r in records if r.getMessage() == "triagem Stage 2 LLM resposta"
                    ]
                    self.assertEqual(len(stage2_logs), 2)
                    self.assertAlmostEqual(getattr(stage2_logs[0], "cost_usd"), 0.00048)
                    self.assertFalse(hasattr(stage2_logs[1], "cost_usd"))

                    events = repo.list_llm_usage_events(stage="triage")["items"]
                    self.assertEqual(len(events), 1)
                    ev = events[0]
                    self.assertEqual(ev["stage"], "triage")
                    self.assertEqual(ev["event_name"], "triage_llm")
                    self.assertEqual(ev["job_id"], j1.id)
                    self.assertEqual(ev["model"], settings.TRIAGE_MODEL)
                    self.assertEqual(ev["input_tokens"], 1450)
                    self.assertEqual(ev["output_tokens"], 190)
                    self.assertEqual(ev["cached_tokens"], 320)
                    self.assertAlmostEqual(ev["cost_usd"], 0.00048)
            finally:
                triage_logger.removeHandler(handler)
                triage_logger.setLevel(prev_level)


if __name__ == "__main__":
    unittest.main()
