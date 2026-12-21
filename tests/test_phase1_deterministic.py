"""Testes determinísticos da Fase 1 (D3, D5, D1-bridge e D7)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from typing import Any

import httpx

from src.config import (
    CandidateProfile,
    DiversityInfo,
    JobPosting,
    JobStatus,
    LanguageSkill,
    LocationPreferences,
    PersonalInfo,
    SalaryExpectation,
    Settings,
    SkillItem,
    SourcePlatform,
    StrictConstraints,
    TechStack,
)
from src.db import JobRepository
from src.resume.matcher_bridge import ResumeMatcherBridge, sanitize_headline_title
from src.triage.classifier import (
    JobTriageClassifier,
    check_hard_disqualifiers,
    compute_cross_city_jd_similarity,
    detect_language_requirement_violation,
    detect_missing_work_model_hitl_reason,
    detect_salary_outlier_hitl_reason,
)


def _make_profile(
    *,
    gender_identity: str | None = "homem_cis",
    is_pcd: bool = False,
    english_level: str = "intermediate",
    never_claim_skills: list[str] | None = None,
    skills: list[str] | None = None,
    require_explicit_work_model_for_remote: bool = True,
    max_salary_multiplier_hitl: float | None = 2.5,
    salary_target: int | None = 3500,
    usd_target: int | None = 550,
    usd_brl_rate: float = 5.5,
) -> CandidateProfile:
    skill_names = skills if skills is not None else [
        "Python",
        "Go (Golang)",
        "FastAPI",
        "TypeScript",
        "React",
        "Next.js",
        "Nest.js",
        "Node.js",
        "Docker",
        "AWS (EC2)",
        "GCP (Compute Engine)",
        "PostgreSQL",
        "MySQL",
    ]
    return CandidateProfile(
        schema_version=2,
        target_seniority=["Junior", "Pleno", "Mid-Level"],
        personal=PersonalInfo(
            full_name="Candidato Teste",
            email="teste@example.com",
            phone="+5579999999999",
            city="Aracaju",
            state="SE",
            country="Brasil",
            zip_code="49000-000",
        ),
        links={},
        tech_stack=TechStack(
            primary_role="Backend / AI Software Engineer",
            seniority="mid",
            total_years_of_experience=3,
            skills=[
                SkillItem(name=s, years_of_experience=2, level="advanced")
                for s in skill_names
            ],
            familiar_concepts=["AWS Lambda", "API Gateway", "Terraform"],
        ),
        languages=[
            LanguageSkill(language="Português", proficiency="native"),
            LanguageSkill(language="Inglês", proficiency=english_level),
        ],
        salary=SalaryExpectation(
            currency="BRL",
            period="monthly",
            minimum=2000,
            target=salary_target,
            usd_minimum=450,
            usd_target=usd_target,
            usd_period="monthly",
            usd_brl_rate=usd_brl_rate,
            max_salary_multiplier_hitl=max_salary_multiplier_hitl,
        ),
        location=LocationPreferences(
            current_location="Aracaju, SE",
            work_models=["remote", "hybrid", "onsite"],
            hybrid_cities=["Aracaju, SE", "Itabaiana, SE"],
            onsite_cities=["Aracaju, SE", "Itabaiana, SE"],
            willing_to_relocate=False,
            require_explicit_work_model_for_remote=require_explicit_work_model_for_remote,
        ),
        diversity=DiversityInfo(
            is_pcd=is_pcd,
            gender_identity=gender_identity,
        ),
        strict_constraints=StrictConstraints(
            never_claim_skills=(
                never_claim_skills
                if never_claim_skills is not None
                else ["Azure", "AWS Bedrock", "Kubernetes", "Django", "Redis", "Kafka", "SAP"]
            ),
        ),
    )


class TestPhase1HeadlineSanitizationD5(unittest.TestCase):
    def test_gender_inflection_department_prefix_and_all_caps(self) -> None:
        self.assertEqual(
            sanitize_headline_title(
                "TI | Desenvolvedor(a) Front End",
                company="Hurb",
                gender_identity="homem_cis",
            ),
            "Desenvolvedor Front End",
        )
        self.assertEqual(
            sanitize_headline_title(
                "TI - Engenheiro(a) de Software Júnior",
                gender_identity="homem_cis",
            ),
            "Engenheiro de Software Júnior",
        )
        self.assertEqual(
            sanitize_headline_title(
                "Engenheiro(a) de Software Júnior",
                gender_identity="mulher_cis",
            ),
            "Engenheira de Software Júnior",
        )
        self.assertEqual(
            sanitize_headline_title(
                "Desenvolvedor(a) Python",
                gender_identity="mulher_cis",
            ),
            "Desenvolvedora Python",
        )
        self.assertEqual(
            sanitize_headline_title("DEV BACKEND PYTHON", gender_identity="homem_cis"),
            "Dev Backend Python",
        )
        self.assertEqual(
            sanitize_headline_title(
                "ENGENHEIRO DE SOFTWARE AWS / PYTHON / AI",
                gender_identity="homem_cis",
            ),
            "Engenheiro de Software AWS / Python / AI",
        )

    def test_blocks_never_claim_and_unlisted_technologies_in_headline(self) -> None:
        profile = _make_profile()
        allowed = [s.name for s in profile.tech_stack.skills]
        forbidden = profile.strict_constraints.never_claim_skills

        # #23 BairesDev: Django is in never_claim_skills -> blocked
        self.assertIsNone(
            sanitize_headline_title(
                "Python & Django Junior Developer",
                gender_identity=profile.diversity.gender_identity,
                never_claim_skills=forbidden,
                allowed_skills=allowed,
            )
        )
        # #1 Squadra: AWS Bedrock / Azure -> blocked
        self.assertIsNone(
            sanitize_headline_title(
                "DEV BACKEND PYTHON (AWS Bedrock/Azure)",
                gender_identity=profile.diversity.gender_identity,
                never_claim_skills=forbidden,
                allowed_skills=allowed,
            )
        )
        # Ruby on Rails not in allowed_skills -> blocked even if not in never_claim
        self.assertIsNone(
            sanitize_headline_title(
                "Ruby on Rails Developer",
                gender_identity=profile.diversity.gender_identity,
                never_claim_skills=forbidden,
                allowed_skills=allowed,
            )
        )
        # Valid profile technologies pass cleanly
        self.assertEqual(
            sanitize_headline_title(
                "Desenvolvedor(a) Python/Go Lang Pleno",
                gender_identity=profile.diversity.gender_identity,
                never_claim_skills=forbidden,
                allowed_skills=allowed,
            ),
            "Desenvolvedor Python/Go Lang Pleno",
        )
        self.assertEqual(
            sanitize_headline_title(
                "Engenheiro(a) SW Júnior (Python/Node/IA)",
                gender_identity=profile.diversity.gender_identity,
                never_claim_skills=forbidden,
                allowed_skills=allowed,
            ),
            "Engenheiro SW Júnior (Python/Node/IA)",
        )


class TestPhase1BridgeLanguageAndForbiddenSkills(unittest.TestCase):
    def test_syncs_content_language_per_job_and_sends_forbidden_skills(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                settings = Settings(
                    DATA_DIR=tmp_path,
                    DB_PATH=tmp_path / "jobs.db",
                    PROFILE_PATH=tmp_path / "missing_perfil.json",
                    BASE_CV_PATH=tmp_path / "missing_base_cv.md",
                    OPENROUTER_API_KEY="sk-or-test",
                    RESUMEMATCHER_URL="http://127.0.0.1:8000",
                    RESUMEMATCHER_FRONTEND_URL="http://127.0.0.1:3000",
                    RESUMEMATCHER_PROMPT_ID="nudge",
                )
                profile = _make_profile()
                state: dict[str, Any] = {
                    "content_language": "pt",
                    "lang_puts": [],
                    "improve_payloads": [],
                    "patch_titles": [],
                }

                def handler(req: httpx.Request) -> httpx.Response:
                    path = req.url.path
                    if path == "/api/v1/config/language":
                        if req.method == "GET":
                            return httpx.Response(
                                200,
                                json={
                                    "ui_language": "pt",
                                    "content_language": state["content_language"],
                                    "supported_languages": ["en", "pt"],
                                },
                            )
                        body = json.loads(req.content.decode("utf-8"))
                        state["lang_puts"].append(body)
                        state["content_language"] = body["content_language"]
                        return httpx.Response(
                            200,
                            json={
                                "ui_language": "pt",
                                "content_language": state["content_language"],
                                "supported_languages": ["en", "pt"],
                            },
                        )
                    if path == "/api/v1/jobs/upload":
                        return httpx.Response(200, json={"job_id": ["rm-j1"]})
                    if path == "/api/v1/resumes/improve":
                        body = json.loads(req.content.decode("utf-8"))
                        state["improve_payloads"].append(
                            (state["content_language"], body)
                        )
                        return httpx.Response(
                            200,
                            json={
                                "request_id": "req-1",
                                "data": {
                                    "resume_id": "tailored-1",
                                    "resume_preview": {
                                        "personalInfo": {"name": "Teste", "title": "Software Engineer"},
                                        "summary": "Summary",
                                    },
                                    "ats_score": {"overall_score": 80.0},
                                },
                            },
                        )
                    if path == "/api/v1/resumes":
                        return httpx.Response(
                            200,
                            json={
                                "data": {
                                    "processed_resume": {
                                        "personalInfo": {"name": "Teste", "title": "Software Engineer"},
                                        "summary": "Summary",
                                    },
                                    "template_settings": {},
                                }
                            },
                        )
                    if path == "/api/v1/resumes/tailored-1" and req.method == "PATCH":
                        body = json.loads(req.content.decode("utf-8"))
                        state["patch_titles"].append(body["personalInfo"]["title"])
                        return httpx.Response(200, json={"ok": True})
                    if path == "/api/v1/resumes/tailored-1/ats-score":
                        return httpx.Response(200, json={"overall_score": 82.0})
                    if path == "/api/v1/resumes/tailored-1/pdf":
                        return httpx.Response(200, content=b"%PDF-1.4\n%test\n%%EOF\n")
                    if path.startswith("/api/v1/jobs/"):
                        return httpx.Response(200, json={"role": ""})
                    return httpx.Response(404, json={"detail": f"unhandled {path}"})

                client = httpx.AsyncClient(
                    base_url="http://127.0.0.1:8000",
                    transport=httpx.MockTransport(handler),
                )
                bridge = ResumeMatcherBridge(
                    settings, profile=profile, http_client=client
                )
                try:
                    en_job = JobPosting(
                        canonical_url="https://example.com/en-1",
                        source_platform=SourcePlatform.LINKEDIN,
                        title="Python & Django Junior Developer",
                        company="BairesDev",
                        raw_jd=(
                            "We are looking for a Junior Software Engineer to build Python APIs "
                            "and work with our engineering team remotely across distributed services."
                        ),
                    )
                    res_en = await bridge.build_tailored_resume(
                        en_job, master_resume_id="master-en"
                    )
                    # D3: switched content_language from pt -> en BEFORE /improve
                    self.assertEqual(state["lang_puts"], [{"content_language": "en"}])
                    self.assertEqual(state["improve_payloads"][0][0], "en")
                    # D1: forbidden_skills sent from profile.strict_constraints.never_claim_skills
                    self.assertEqual(
                        state["improve_payloads"][0][1]["forbidden_skills"],
                        profile.strict_constraints.never_claim_skills,
                    )
                    # D5: headline with Django blocked -> no PATCH applied
                    self.assertIsNone(res_en.headline_applied)
                    self.assertEqual(state["patch_titles"], [])

                    # Second job in PT switches content_language back to pt and patches clean title
                    pt_job = JobPosting(
                        canonical_url="https://example.com/pt-1",
                        source_platform=SourcePlatform.GLASSDOOR,
                        title="TI | Desenvolvedor(a) Backend Python",
                        company="Empresa X",
                        raw_jd=(
                            "Buscamos pessoa desenvolvedora para atuar com Python, FastAPI, "
                            "Docker e bancos de dados relacionais em ambiente remoto."
                        ),
                    )
                    res_pt = await bridge.build_tailored_resume(
                        pt_job, master_resume_id="master-pt"
                    )
                    self.assertEqual(
                        state["lang_puts"],
                        [{"content_language": "en"}, {"content_language": "pt"}],
                    )
                    self.assertEqual(state["improve_payloads"][1][0], "pt")
                    self.assertEqual(res_pt.headline_applied, "Desenvolvedor Backend Python")
                    self.assertEqual(state["patch_titles"], ["Desenvolvedor Backend Python"])
                finally:
                    await bridge.aclose()
                    await client.aclose()

        asyncio.run(_run())


class TestPhase1TriageGuardsAndHitlD7(unittest.TestCase):
    def test_pwd_exclusive_title_and_text_rejected_stage0(self) -> None:
        profile = _make_profile(is_pcd=False)
        # #21 Visa literal title format before any sanitization
        for title in (
            "Associate Software Engineer (, PWD)",
            "Software Engineer (PWD)",
            "Backend Developer [PWD]",
            "Desenvolvedor Python - PWD",
        ):
            reason = check_hard_disqualifiers(
                title, profile, raw_jd="Remote Python developer role with FastAPI and Docker."
            )
            self.assertIsNotNone(reason, msg=f"Esperava rejeição para {title!r}")

        # Text-only affirmative PWD role
        reason_text = check_hard_disqualifiers(
            "Software Engineer",
            profile,
            raw_jd="This is an affirmative position for PWD candidates working remotely with Python.",
        )
        self.assertIsNotNone(reason_text)

        # Inclusive EEO statement must NOT reject
        inclusive = check_hard_disqualifiers(
            "Software Engineer",
            profile,
            raw_jd="Remote Python role. All our vacancies are open to PWD / PcD candidates.",
        )
        self.assertIsNone(inclusive)

        # Candidate with is_pcd=True is allowed
        pcd_profile = _make_profile(is_pcd=True)
        self.assertIsNone(
            check_hard_disqualifiers(
                "Associate Software Engineer (, PWD)",
                pcd_profile,
                raw_jd="Remote Python role.",
            )
        )

    def test_english_proficiency_guard_respects_mandatory_vs_optional(self) -> None:
        profile_inter = _make_profile(english_level="intermediate")

        # Mandatory fluent/advanced English rejected (#2, #14, #23, #26, #28)
        for title, jd in (
            ("Desenvolvedor Fullstack - Remoto - Inglês Fluente", "Vaga remota com Python e React."),
            ("Back End Developer", "Requisitos obrigatórios:\n- Python\n- Inglês avançado\n- Docker"),
            ("Python Junior Developer", "Requirements: Python, SQL, and Advanced English communication."),
            ("Forward Deployed Engineer", "Must have Fluent English and strong Python skills."),
        ):
            reason = detect_language_requirement_violation(title, jd, profile_inter)
            self.assertIsNotNone(reason, msg=f"Esperava rejeição para {title!r} / {jd!r}")

        # Optional / differential / intermediate-to-advanced NOT rejected
        for jd in (
            "Requisitos:\n- Python\n- FastAPI\nDiferenciais:\n- Inglês fluente ou avançado",
            "Requisitos: Python, Docker. Inglês avançado será um diferencial.",
            "Requisitos: Python, SQL, Inglês intermediário a avançado.",
            "Requirements: Python, FastAPI. Nice to have: fluent English.",
        ):
            self.assertIsNone(
                detect_language_requirement_violation("Desenvolvedor Python", jd, profile_inter),
                msg=f"Não deveria rejeitar opcional: {jd!r}",
            )

        # Candidate with advanced English is NOT rejected
        profile_adv = _make_profile(english_level="advanced")
        self.assertIsNone(
            detect_language_requirement_violation(
                "Software Engineer",
                "Requirements: Python and Advanced English.",
                profile_adv,
            )
        )

    def test_salary_outlier_and_missing_work_model_hitl_helpers(self) -> None:
        profile = _make_profile(
            salary_target=3500,
            max_salary_multiplier_hitl=2.5,  # limit = R$ 8.750/mês
            usd_brl_rate=5.5,
            require_explicit_work_model_for_remote=True,
        )

        # #12 AlphaCrest annual USD salary -> outlier HITL
        self.assertIsNotNone(
            detect_salary_outlier_hitl_reason(
                "Python Developer",
                "Compensation: $150,000 - $200,000 per year plus benefits.",
                profile,
            )
        )
        # Monthly BRL outlier
        self.assertIsNotNone(
            detect_salary_outlier_hitl_reason(
                "Desenvolvedor Python",
                "Faixa salarial: R$ 15.000,00 - R$ 18.000,00 mensal CLT.",
                profile,
            )
        )
        # Normal BRL salary -> OK
        self.assertIsNone(
            detect_salary_outlier_hitl_reason(
                "Desenvolvedor Python",
                "Salário: R$ 4.500,00 a R$ 6.000,00/mês CLT.",
                profile,
            )
        )
        # Company funding / valuation must NOT trigger salary outlier
        self.assertIsNone(
            detect_salary_outlier_hitl_reason(
                "Software Engineer",
                "We raised $120 million in Series C funding with $1B valuation.",
                profile,
            )
        )

        # Missing work model (#17, #18, #24) -> HITL
        self.assertIsNotNone(
            detect_missing_work_model_hitl_reason(
                "Analista de Vibe Coding",
                "Buscamos profissional com Python, IA generativa e automação de workflows.",
                profile,
            )
        )
        # Explicit remote -> OK
        self.assertIsNone(
            detect_missing_work_model_hitl_reason(
                "Desenvolvedor Python",
                "Vaga 100% remota para atuar com Python e FastAPI.",
                profile,
            )
        )
        # Allowed city (Aracaju) -> OK
        self.assertIsNone(
            detect_missing_work_model_hitl_reason(
                "Desenvolvedor Python",
                "Atuação em Aracaju, SE com Python e PostgreSQL.",
                profile,
            )
        )

    def test_cross_city_clone_and_short_jd_and_post_approval_hitl_in_classifier(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                settings = Settings(
                    DATA_DIR=tmp_path,
                    DB_PATH=tmp_path / "jobs.db",
                    OPENROUTER_API_KEY="sk-or-test",
                    JEV_ENABLED=False,
                    TRIAGE_MIN_JD_CHARS_HITL=1000,
                    TRIAGE_CROSS_CITY_DEDUP_SIMILARITY=0.85,
                )
                profile = _make_profile()

                base_long_body = (
                    "Buscamos pessoa desenvolvedora backend e full stack para atuar na construção "
                    "de sistemas escaláveis em Python, FastAPI, Docker, PostgreSQL, APIs RESTful, "
                    "automação de pipelines de dados, integração contínua com GitHub Actions, "
                    "revisão de código, modelagem relacional e documentação técnica. "
                    "Responsabilidades incluem projetar microsserviços e serviços modulares, "
                    "garantir qualidade de entrega, monitorar desempenho em nuvem AWS e GCP, "
                    "colaborar com produto e design em entregas quinzenais e manter boas práticas "
                    "de engenharia de software, testes automatizados e segurança de aplicações. "
                ) * 3
                jd_cwb = f"Vaga 100% remota. Base operacional Curitiba, PR. Empresa Alpha. {base_long_body}"
                jd_for = f"Vaga 100% remota. Base operacional Fortaleza, CE. Empresa Beta. {base_long_body}"
                self.assertGreaterEqual(len(jd_cwb), 1000)
                self.assertGreaterEqual(
                    compute_cross_city_jd_similarity(
                        jd_cwb, jd_for, company_a="Empresa Alpha", company_b="Empresa Beta"
                    ),
                    0.85,
                )

                jd_missing_work_model = (
                    "Oportunidade para atuar com desenvolvimento de software em Python, FastAPI, "
                    "TypeScript, React, Docker, PostgreSQL e integração com LLMs em projetos de "
                    "engenharia de IA, automação de processos internos, modelagem de dados e "
                    "construção de interfaces web modernas com foco em qualidade e manutenção. "
                ) * 4
                self.assertGreaterEqual(len(jd_missing_work_model), 1000)

                jd_short = "Vaga remota Python FastAPI Docker PostgreSQL para time ágil."  # <1000 chars

                llm_calls: list[str] = []

                class _FakeCompletions:
                    async def create(self, **kwargs: Any) -> Any:
                        llm_calls.append("called")
                        payload = {
                            "title": "Desenvolvedor Python",
                            "company": "Empresa",
                            "match_score": 82.0,
                            "decision": "APPROVE",
                            "missing_requirements": [],
                            "reasoning": "Bom alinhamento técnico.",
                        }
                        return SimpleNamespace(
                            id=f"gen-{len(llm_calls)}",
                            choices=[
                                SimpleNamespace(
                                    message=SimpleNamespace(content=json.dumps(payload))
                                )
                            ],
                            usage=None,
                        )

                fake_client = SimpleNamespace(
                    chat=SimpleNamespace(completions=_FakeCompletions()),
                    close=lambda: asyncio.sleep(0),
                )

                with JobRepository(settings.DB_PATH) as repo:
                    j_short = JobPosting(canonical_url="https://example.com/short-1")
                    j_cwb = JobPosting(canonical_url="https://example.com/clone-cwb")
                    j_for = JobPosting(canonical_url="https://example.com/clone-for")
                    j_nomodel = JobPosting(canonical_url="https://example.com/nomodel-1")
                    repo.insert_jobs([j_short, j_cwb, j_for, j_nomodel])
                    repo.save_extracted_jd(j_short.id, raw_jd=jd_short, title="Dev Python", company="ShortCo")
                    repo.save_extracted_jd(j_cwb.id, raw_jd=jd_cwb, title="Dev Python", company="Empresa Alpha")
                    repo.save_extracted_jd(j_for.id, raw_jd=jd_for, title="Dev Python", company="Empresa Beta")
                    repo.save_extracted_jd(
                        j_nomodel.id,
                        raw_jd=jd_missing_work_model,
                        title="Engenheiro de Software",
                        company="SemModalidade",
                    )

                    clf = JobTriageClassifier(
                        settings, profile, client=fake_client  # type: ignore[arg-type]
                    )
                    report = await clf.run(repo, concurrency=1)

                    # Only j_cwb and j_nomodel reach Stage 2 LLM (short & cross-city clone stopped in Stage 0)
                    self.assertEqual(len(llm_calls), 2)
                    self.assertEqual(report.jobs_approved, 1)
                    self.assertEqual(report.jobs_hitl, 3)

                    row_short = repo.get_job(j_short.id)
                    row_cwb = repo.get_job(j_cwb.id)
                    row_for = repo.get_job(j_for.id)
                    row_nomodel = repo.get_job(j_nomodel.id)
                    assert row_short and row_cwb and row_for and row_nomodel

                    self.assertEqual(row_short.status, JobStatus.HITL_PENDING)
                    self.assertIn("JD insuficiente", row_short.hitl_reason or "")

                    self.assertEqual(row_cwb.status, JobStatus.TRIAGED_IN)

                    self.assertEqual(row_for.status, JobStatus.HITL_PENDING)
                    self.assertIn("clone cross-city", row_for.hitl_reason or "")

                    self.assertEqual(row_nomodel.status, JobStatus.HITL_PENDING)
                    self.assertIn("Modalidade de trabalho", row_nomodel.hitl_reason or "")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
