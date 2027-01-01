"""Testes do Modo Coding Agent (LLM_PROVIDER=agent), MCP Server e CLI job-agent-tool."""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from starlette.testclient import TestClient

from src.config import JobStatus, Settings
from src.db import JobRepository
from src.llm.transports import (
    LLMAgentModeError,
    create_llm_transport,
    is_agent_mode,
    normalize_provider,
    validate_stage_provider_ready,
)
from src.mcp_server import (
    build_server,
    configure_mcp_settings,
    extract_document_text,
    get_agent_status,
    get_candidate_profile,
    get_job,
    get_master_resume,
    get_profile_schema,
    get_resume_schema,
    get_tailored_resume,
    list_form_questions,
    list_jobs,
    list_master_resumes,
    save_candidate_profile,
    save_cover_letter,
    save_form_question_answer,
    save_interview_prep,
    save_master_resume,
    save_tailored_resume,
    save_triage_result,
    trigger_pipeline_step,
    validate_tailored_resume,
    verify_tailored_resume,
)
from src.server.app import create_app
from src.server.runner import PipelineConflictError, PipelineRunner
from src.server.events import EventHub
from src.tool_cli import UsageError, parse_arguments, run as run_tool_cli


def _make_settings(tmp: Path, *, llm_provider: str = "agent") -> Settings:
    data_dir = tmp / "data"
    resumes_dir = data_dir / "resumes"
    data_dir.mkdir(parents=True, exist_ok=True)
    resumes_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        _env_file=None,  # type: ignore[arg-type]
        OPENROUTER_API_KEY="",  # type: ignore[arg-type]
        LLM_PROVIDER=llm_provider,  # type: ignore[arg-type]
        CHROMIUM_USER_DATA_DIR=tmp / "chromium",
        DATA_DIR=data_dir,
        DB_PATH=data_dir / "jobs.db",
        PROFILE_PATH=data_dir / "perfil.json",
        RESUMES_DIR=resumes_dir,
        SESSION_LOGS_DIR=data_dir / "logs" / "sessions",
        SESSION_LOGS_ENABLED=False,
        TRIAGE_MIN_SCORE=65.0,
    )


def _sample_profile() -> dict:
    return {
        "schema_version": "2.0",
        "personal": {
            "full_name": "Ana Silva",
            "email": "ana@example.com",
            "phone": "+5511999990000",
            "city": "São Paulo",
            "state": "SP",
            "country": "Brasil",
            "zip_code": "01000-000",
        },
        "links": {
            "github": "https://github.com/anasilva",
            "linkedin": "https://linkedin.com/in/anasilva",
        },
        "tech_stack": {
            "primary_role": "Backend Engineer",
            "seniority": "mid",
            "total_years_of_experience": 3.0,
            "skills": [
                {"name": "Python", "years_of_experience": 3.0, "level": "advanced"},
                {"name": "FastAPI", "years_of_experience": 2.0, "level": "intermediate"},
                {"name": "PostgreSQL", "years_of_experience": 2.5, "level": "intermediate"},
            ],
        },
        "experience": [
            {
                "role": "Desenvolvedora Backend",
                "company": "Tech Corp",
                "start_date": "2023-01",
                "current": True,
                "highlights": ["Desenvolveu APIs REST em Python e FastAPI."],
            }
        ],
        "education": [
            {
                "institution": "USP",
                "degree": "Bacharelado",
                "field_of_study": "Ciência da Computação",
                "start_date": "2019-01",
                "end_date": "2022-12",
            }
        ],
        "languages": [
            {"language": "Português", "proficiency": "native"},
            {"language": "Inglês", "proficiency": "advanced"},
        ],
        "salary": {
            "currency": "BRL",
            "period": "monthly",
            "contract_types": ["CLT"],
            "minimum": 7000,
            "target": 9000,
        },
        "location": {
            "current_location": "São Paulo, SP, Brasil",
            "work_models": ["remote"],
        },
        "strict_constraints": {
            "never_claim_skills": ["Kubernetes", "Rust"],
        },
    }


def _sample_master_resume() -> dict:
    return {
        "personalInfo": {
            "name": "Ana Silva",
            "title": "Desenvolvedora Backend",
            "email": "ana@example.com",
            "phone": "+55 11 99999-0000",
            "location": "São Paulo, SP",
            "linkedin": "https://linkedin.com/in/anasilva",
            "github": "https://github.com/anasilva",
            "website": "",
        },
        "summary": "Desenvolvedora Backend com 3 anos de experiência em Python, FastAPI e PostgreSQL.",
        "workExperience": [
            {
                "id": 1,
                "title": "Desenvolvedora Backend",
                "company": "Tech Corp",
                "location": "Remoto",
                "years": "Jan 2023 - Presente",
                "description": [
                    "Desenvolveu APIs REST em Python e FastAPI atendendo 50 mil requisições diárias.",
                    "Otimizou consultas em PostgreSQL reduzindo latência média em 35%.",
                ],
            }
        ],
        "education": [
            {
                "id": 1,
                "institution": "USP",
                "degree": "Bacharelado em Ciência da Computação",
                "years": "2019 - 2022",
            }
        ],
        "personalProjects": [],
        "additional": {
            "technicalSkills": ["Python", "FastAPI", "PostgreSQL", "Docker"],
            "languages": ["Português (Nativo)", "Inglês (Avançado)"],
            "certificationsTraining": [],
            "awards": [],
        },
    }


class TestAgentModeConfigAndServer(unittest.TestCase):
    def test_provider_normalization_and_guards(self) -> None:
        self.assertEqual(normalize_provider("agent"), "agent")
        self.assertEqual(normalize_provider("coding-agent"), "agent")
        self.assertEqual(normalize_provider("coding_agent"), "agent")
        self.assertEqual(normalize_provider("openrouter"), "openrouter")

        with tempfile.TemporaryDirectory() as td:
            cfg = _make_settings(Path(td), llm_provider="agent")
            self.assertTrue(is_agent_mode(cfg))
            with self.assertRaises(LLMAgentModeError):
                validate_stage_provider_ready(cfg, "triage")
            with self.assertRaises(LLMAgentModeError):
                create_llm_transport(cfg, stage="build-cv")

    def test_server_settings_accounts_and_runner_in_agent_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            env_file = tmp / ".env"
            env_file.write_text(
                f"LLM_PROVIDER=openrouter\nCHROMIUM_USER_DATA_DIR={tmp / 'chromium'}\n",
                encoding="utf-8",
            )
            cfg = _make_settings(tmp, llm_provider="agent")
            app = create_app(settings_provider=lambda: cfg)
            app.state.env_path = env_file

            with TestClient(app) as client:
                settings_resp = client.get("/api/config/settings")
                self.assertEqual(settings_resp.status_code, 200)
                sdata = settings_resp.json()
                self.assertEqual(sdata["LLM_PROVIDER"], "agent")
                self.assertTrue(sdata["agent_mode"])

                accounts_resp = client.get("/api/accounts/status")
                self.assertEqual(accounts_resp.status_code, 200)
                adata = accounts_resp.json()
                self.assertEqual(adata["llm_provider"], "agent")
                self.assertTrue(adata["agent_mode"])

                # Switching via PATCH .env to agent persists and validates
                patch_resp = client.patch(
                    "/api/config/settings",
                    json={"LLM_PROVIDER": "agent"},
                )
                self.assertEqual(patch_resp.status_code, 200)
                self.assertEqual(patch_resp.json()["LLM_PROVIDER"], "agent")
                self.assertTrue(patch_resp.json()["agent_mode"])

                # Pipeline AI step blocked with 409 in agent mode
                run_resp = client.post("/api/pipeline/run", json={"step": "triage"})
                self.assertEqual(run_resp.status_code, 409)
                self.assertIn("Modo Coding Agent", run_resp.json()["error"])

    def test_runner_allows_deterministic_steps_in_agent_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_settings(Path(td), llm_provider="agent")
            runner = PipelineRunner(EventHub(), settings_provider=lambda: cfg)

            async def _check() -> None:
                with self.assertRaises(PipelineConflictError):
                    await runner.start_steps(["ingest", "triage"])
                with patch(
                    "src.server.runner.ingest_job_alerts",
                    new=AsyncMock(
                        return_value=SimpleNamespace(as_dict=lambda: {"emails_processed": 0})
                    ),
                ):
                    state = await runner.start_step("ingest", {"max_emails": 1})
                    self.assertEqual(state.step, "ingest")
                    await asyncio.sleep(0.05)
                await runner.shutdown()

            asyncio.run(_check())


class TestDeterministicMcpTools(unittest.TestCase):
    def test_end_to_end_coding_agent_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_settings(tmp, llm_provider="agent")
            configure_mcp_settings(cfg)
            try:
                # 1. Agent status before setup
                st = get_agent_status()
                self.assertTrue(st["agent_mode"])
                self.assertFalse(st["profile"]["exists"])
                self.assertEqual(st["master_resumes"]["ready_count"], 0)

                # 2. Schemas
                p_schema = get_profile_schema()
                self.assertIn("properties", p_schema["schema"])
                r_schema = get_resume_schema()
                self.assertIn("minimal_example", r_schema)

                # 3. Document extraction (txt/md)
                sample_doc = tmp / "cv.md"
                sample_doc.write_text("# Ana Silva\nBackend Python FastAPI PostgreSQL\n", encoding="utf-8")
                extracted = extract_document_text(str(sample_doc))
                self.assertIn("Ana Silva", extracted["raw_text"])

                # 4. Save & get CandidateProfile
                saved_prof = save_candidate_profile(_sample_profile())
                self.assertTrue(saved_prof["saved"])
                loaded_prof = get_candidate_profile()
                self.assertTrue(loaded_prof["exists"])
                self.assertEqual(loaded_prof["profile"]["personal"]["full_name"], "Ana Silva")

                # 5. Save, list & get Master Resume
                master_saved = save_master_resume(
                    "pt",
                    _sample_master_resume(),
                    title="Master PT-BR Ana",
                    is_reviewed=True,
                )
                self.assertTrue(master_saved["saved"])
                self.assertEqual(list_master_resumes()["ready_count"], 1)
                self.assertEqual(
                    get_master_resume("pt")["structured_data"]["personalInfo"]["name"],
                    "Ana Silva",
                )

                # 6. Add job via MCP & list/get
                with JobRepository(cfg.DB_PATH) as repo:
                    from src.mcp_server import add_job

                    added = add_job(
                        url="https://example.com/jobs/backend-python-123",
                        title="Desenvolvedora Backend Python",
                        company="Acme Labs",
                        raw_jd=(
                            "Buscamos pessoa desenvolvedora Backend com Python, FastAPI, "
                            "PostgreSQL e Docker para construir APIs escaláveis."
                        ),
                    )
                    self.assertTrue(added["created"])
                    job_id = added["job"]["id"]

                listed = list_jobs(status="JD_FETCHED")
                self.assertEqual(listed["total"], 1)
                detail = get_job(job_id)
                self.assertEqual(detail["company"], "Acme Labs")
                self.assertEqual(detail["detected_language"], "pt")

                # 7. Triage guard: APPROVE below TRIAGE_MIN_SCORE -> TRIAGED_OUT
                low = save_triage_result(
                    job_id,
                    decision="APPROVE",
                    match_score=50.0,
                    reasoning="Aderência parcial",
                )
                self.assertEqual(low["status"], JobStatus.TRIAGED_OUT.value)

                # Triage APPROVE above threshold -> TRIAGED_IN
                ok_triage = save_triage_result(
                    job_id,
                    decision="APPROVE",
                    match_score=88.0,
                    reasoning="Excelente aderência em Python, FastAPI e PostgreSQL.",
                    missing_requirements=["GraphQL"],
                )
                self.assertEqual(ok_triage["status"], JobStatus.TRIAGED_IN.value)
                self.assertEqual(ok_triage["missing_requirements"], ["GraphQL"])

                # 8. Validate tailored resume — catches forbidden skill from profile
                bad_resume = _sample_master_resume()
                bad_resume["summary"] += " Experiência avançada com Kubernetes."
                bad_val = validate_tailored_resume(
                    job_id,
                    bad_resume,
                    job_keywords={
                        "required_skills": ["Python", "FastAPI", "PostgreSQL"],
                        "preferred_skills": ["Docker"],
                        "keywords": ["APIs REST"],
                    },
                )
                self.assertFalse(bad_val["valid"])
                self.assertTrue(
                    any(v.get("code") == "FORBIDDEN_SKILL" for v in bad_val["violations"])
                )

                # Save rejected when forbidden skill present
                bad_save = asyncio.run(
                    save_tailored_resume(
                        job_id,
                        bad_resume,
                        render_pdf=False,
                    )
                )
                self.assertFalse(bad_save["saved"])

                # 9. Save valid tailored resume + mock PDF render -> CV_READY
                good_resume = _sample_master_resume()
                fake_pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
                with patch(
                    "src.mcp_server.NativePdfRenderer.render_resume_pdf_bytes",
                    new=AsyncMock(return_value=fake_pdf),
                ), patch(
                    "src.mcp_server.NativePdfRenderer.aclose",
                    new=AsyncMock(return_value=None),
                ):
                    saved_cv = asyncio.run(
                        save_tailored_resume(
                            job_id,
                            good_resume,
                            job_keywords={
                                "required_skills": ["Python", "FastAPI", "PostgreSQL"],
                                "preferred_skills": ["Docker"],
                                "keywords": ["APIs REST"],
                            },
                            render_pdf=True,
                            mark_cv_ready=True,
                        )
                    )
                self.assertTrue(saved_cv["saved"])
                self.assertEqual(saved_cv["status"], JobStatus.CV_READY.value)
                self.assertIsNotNone(saved_cv["pdf_path"])
                self.assertTrue(Path(saved_cv["pdf_path"]).is_file())
                self.assertGreater(saved_cv["ats_score"], 70.0)

                # 10. Verify & get tailored resume
                verified = verify_tailored_resume(job_id)
                self.assertTrue(verified["valid"])
                self.assertTrue(verified["has_pdf"])
                got_tr = get_tailored_resume(job_id)
                self.assertTrue(got_tr["exists"])
                self.assertEqual(got_tr["tailored_resume"]["model"], "coding-agent")

                # 11. Save Cover Letter & Interview Prep
                cl = asyncio.run(
                    save_cover_letter(
                        job_id,
                        "Prezada equipe da Acme Labs,\n\nEscrevo com interesse na vaga de Backend Python.",
                    )
                )
                self.assertTrue(cl["saved"])
                self.assertEqual(cl["cover_letter_model"], "coding-agent")

                ip = save_interview_prep(
                    job_id,
                    {
                        "role_fit_analysis": ["Forte alinhamento com Python e FastAPI."],
                        "resume_questions": [
                            {
                                "question": "Como otimizou PostgreSQL em 35%?",
                                "focus_area": "PostgreSQL",
                                "suggested_answer_points": ["Explicar índices e plano de execução."],
                            }
                        ],
                        "project_follow_ups": [],
                        "skill_gaps": [
                            {
                                "skill": "GraphQL",
                                "why_it_matters": "Citado como desejável.",
                                "preparation_suggestion": "Revisar conceitos de schemas e resolvers.",
                            }
                        ],
                        "talking_points": ["Experiência com 50k req/dia em FastAPI."],
                    },
                )
                self.assertTrue(ip["saved"])
                self.assertEqual(ip["counts"]["resume_questions"], 1)

                # 12. Form questions (Q&A)
                q_created = save_form_question_answer(
                    question_text="Qual sua pretensão salarial CLT?",
                    answer="R$ 9.000 mensais, negociável.",
                    category="salary",
                    language="pt",
                    status="ANSWERED",
                )
                self.assertTrue(q_created["saved"])
                self.assertTrue(q_created["created"])
                q_list = list_form_questions(status="ANSWERED")
                self.assertEqual(q_list["counts"]["ANSWERED"], 1)

                # 13. trigger_pipeline_step blocks triage in agent mode
                with self.assertRaises(ValueError):
                    asyncio.run(trigger_pipeline_step("triage", limit=2))
            finally:
                configure_mcp_settings(None)


class TestJobAgentToolCli(unittest.TestCase):
    def test_parse_arguments_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            txt = tmp / "jd.md"
            txt.write_text("Vaga Python", encoding="utf-8")
            js = tmp / "args.json"
            js.write_text('{"job_id": "abc", "limit": 3}', encoding="utf-8")
            lst = tmp / "skills.json"
            lst.write_text('["Python", "FastAPI"]', encoding="utf-8")

            self.assertEqual(
                parse_arguments(['{"a": 1}'], io.StringIO("")),
                {"a": 1},
            )
            self.assertEqual(
                parse_arguments([f"@{js}"], io.StringIO("")),
                {"job_id": "abc", "limit": 3},
            )
            self.assertEqual(
                parse_arguments(["-"], io.StringIO('{"ok": true}')),
                {"ok": True},
            )
            self.assertEqual(
                parse_arguments(
                    [f"raw_jd=@{txt}", f"skills:=@{lst}", "score:=85.5", "title=Backend"],
                    io.StringIO(""),
                ),
                {
                    "raw_jd": "Vaga Python",
                    "skills": ["Python", "FastAPI"],
                    "score": 85.5,
                    "title": "Backend",
                },
            )
            with self.assertRaises(UsageError):
                parse_arguments(["bad_token"], io.StringIO(""))
            with self.assertRaises(UsageError):
                parse_arguments(["a=1", "a=2"], io.StringIO(""))

    def test_cli_help_and_tool_execution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_settings(Path(td), llm_provider="agent")
            configure_mcp_settings(cfg)
            try:
                out = io.StringIO()
                err = io.StringIO()
                rc = asyncio.run(run_tool_cli(["--help"], io.StringIO(""), out, err))
                self.assertEqual(rc, 0)
                self.assertIn("get_agent_status", out.getvalue())
                self.assertIn("save_tailored_resume", out.getvalue())

                # Tool help with hyphen normalization
                out2 = io.StringIO()
                rc2 = asyncio.run(
                    run_tool_cli(["get-agent-status", "--help"], io.StringIO(""), out2, io.StringIO())
                )
                self.assertEqual(rc2, 0)
                self.assertIn("JSON Schema", out2.getvalue())

                # Real call via in-memory MCP Client
                out3 = io.StringIO()
                err3 = io.StringIO()
                rc3 = asyncio.run(run_tool_cli(["get_agent_status"], io.StringIO(""), out3, err3))
                self.assertEqual(rc3, 0, err3.getvalue())
                payload = json.loads(out3.getvalue())
                self.assertTrue(payload["agent_mode"])

                # Unknown tool -> exit 2
                err4 = io.StringIO()
                rc4 = asyncio.run(run_tool_cli(["nao_existe"], io.StringIO(""), io.StringIO(), err4))
                self.assertEqual(rc4, 2)
                self.assertIn("ferramenta desconhecida", err4.getvalue())

                # Tool runtime error -> exit 1
                err5 = io.StringIO()
                rc5 = asyncio.run(
                    run_tool_cli(["get_job", "job_id=missing"], io.StringIO(""), io.StringIO(), err5)
                )
                self.assertEqual(rc5, 1)
                self.assertIn("Vaga não encontrada", err5.getvalue())
            finally:
                configure_mcp_settings(None)


if __name__ == "__main__":
    unittest.main()
