from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from src.agent.applicator import build_application_prompt
from src.config import CandidateProfile, JobPosting, JobStatus, Settings, SourcePlatform
from src.db import JobRepository, compute_question_id, normalize_question_text
from src.server.app import create_app


class TestFormQuestionsRepositoryAndApi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "jobs.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_normalization_and_deterministic_dedup(self) -> None:
        q1 = "Por que você quer trabalhar aqui?"
        q2 = "  por que voce quer trabalhar aqui!!! "
        self.assertEqual(normalize_question_text(q1), "por que voce quer trabalhar aqui")
        self.assertEqual(compute_question_id(q1), compute_question_id(q2))

        with JobRepository(self.db_path) as repo:
            first = repo.record_form_question(
                q1,
                category="motivacao",
                language="pt-BR",
                job_id="a" * 64,
                company="Empresa A",
            )
            self.assertTrue(first["is_new"])
            self.assertEqual(first["status"], "PENDING")
            self.assertEqual(first["times_seen"], 1)
            self.assertEqual(first["last_company"], "Empresa A")

            second = repo.record_form_question(
                q2,
                job_id="b" * 64,
                company="Empresa B",
            )
            self.assertFalse(second["is_new"])
            self.assertEqual(second["id"], first["id"])
            self.assertEqual(second["times_seen"], 2)
            self.assertEqual(second["last_company"], "Empresa B")
            self.assertEqual(second["category"], "motivacao")

    def test_fts5_search_and_summary_pending_count(self) -> None:
        with JobRepository(self.db_path) as repo:
            q_pending = repo.record_form_question(
                "Qual sua experiência com Docker e Kubernetes?",
                category="tecnico",
                language="pt-BR",
            )
            q_answered = repo.create_form_question(
                "Why do you want to work remotely?",
                answer="Gosto de autonomia, foco profundo e colaboração assíncrona.",
                category="remoto",
                language="en",
            )
            self.assertEqual(q_answered["status"], "ANSWERED")

            summary = repo.get_pipeline_summary()
            self.assertEqual(summary["pending_questions"], 1)

            matches = repo.search_answered_questions("remotely autonomia")
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["id"], q_answered["id"])

            # Responder a pergunta pendente reduz pending_questions para 0
            updated = repo.update_form_question(
                q_pending["id"],
                answer="Uso Docker no dia a dia para ambientes locais e CI.",
                update_answer=True,
            )
            self.assertIsNotNone(updated)
            self.assertEqual(updated["status"], "ANSWERED")
            self.assertEqual(repo.get_pipeline_summary()["pending_questions"], 0)

    def test_prompt_injects_saved_answers(self) -> None:
        import hashlib

        pdf = Path(self._tmp.name) / "cv.pdf"
        pdf.write_bytes(b"%PDF-1.4 test")
        url = "https://example.com/jobs/1"
        job = JobPosting(
            id=hashlib.sha256(url.encode("utf-8")).hexdigest(),
            canonical_url=url,
            source_platform=SourcePlatform.LINKEDIN,
            title="Dev Python Jr",
            company="Acme",
            status=JobStatus.CV_READY,
            pdf_path=pdf,
        )
        profile = CandidateProfile(
            personal={
                "full_name": "Teste",
                "email": "t@example.com",
                "phone": "+5579999999999",
                "city": "Itabaiana",
                "state": "SE",
                "zip_code": "49500-000",
            },
            links={"linkedin": "https://linkedin.com/in/teste"},
            summary="Dev Python",
            tech_stack={
                "primary_role": "Backend Python",
                "seniority": "junior",
                "total_years_of_experience": 1,
            },
            salary={"minimum": 2500, "target": 3500},
            location={"current_location": "Itabaiana, SE, Brasil", "work_models": ["remote"]},
        )
        prompt = build_application_prompt(
            job,
            profile,
            saved_answers=[
                {
                    "question_text": "Why do you want this role?",
                    "answer": "Alinhamento direto com Python e backend.",
                    "category": "motivacao",
                }
            ],
        )
        self.assertIn("MEMÓRIA DE RESPOSTAS APROVADAS PELO CANDIDATO", prompt)
        self.assertIn("Alinhamento direto com Python e backend.", prompt)
        self.assertIn("record_open_question", prompt)
        self.assertIn("unanswered_questions", prompt)

    def test_rest_api_questions_crud(self) -> None:
        settings = Settings(DB_PATH=self.db_path)
        app = create_app(settings_provider=lambda: settings)
        with TestClient(app) as client:
            # Create pending
            resp = client.post(
                "/api/questions",
                json={
                    "question_text": "Conte sobre um desafio técnico recente",
                    "category": "tecnico",
                    "language": "pt-BR",
                },
            )
            self.assertEqual(resp.status_code, 201)
            created = resp.json()
            qid = created["id"]
            self.assertEqual(created["status"], "PENDING")

            # Summary reflects pending_questions
            summary_resp = client.get("/api/summary")
            self.assertEqual(summary_resp.status_code, 200)
            self.assertEqual(summary_resp.json()["pending_questions"], 1)

            # List & search
            list_resp = client.get("/api/questions", params={"status": "PENDING", "q": "desafio"})
            self.assertEqual(list_resp.status_code, 200)
            payload = list_resp.json()
            self.assertEqual(payload["total"], 1)
            self.assertEqual(payload["items"][0]["id"], qid)

            # Patch answer -> auto ANSWERED
            patch_resp = client.patch(
                f"/api/questions/{qid}",
                json={"answer": "Otimizei um pipeline de extração de vagas com SQLite WAL."},
            )
            self.assertEqual(patch_resp.status_code, 200)
            patched = patch_resp.json()
            self.assertEqual(patched["status"], "ANSWERED")
            self.assertIsNotNone(patched["answered_at"])

            # Delete
            del_resp = client.delete(f"/api/questions/{qid}")
            self.assertEqual(del_resp.status_code, 200)
            self.assertTrue(del_resp.json()["deleted"])

            missing = client.delete(f"/api/questions/{qid}")
            self.assertEqual(missing.status_code, 404)

    def test_list_answered_questions_prioritizes_company(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with JobRepository(Path(tmp) / "jobs.db") as repo:
                q_global_1 = repo.record_form_question("Global Q1?", company="Acme")
                repo.record_form_question("Global Q1?", company="Acme")
                repo.record_form_question("Global Q1?", company="Acme")
                repo.update_form_question(q_global_1["id"], answer="Ans1", update_answer=True, status="ANSWERED")

                q_global_2 = repo.record_form_question("Global Q2?", company="Acme")
                repo.record_form_question("Global Q2?", company="Acme")
                repo.update_form_question(q_global_2["id"], answer="Ans2", update_answer=True, status="ANSWERED")

                q_neo = repo.record_form_question("BrightHire consent?", company="Neo4j")
                repo.update_form_question(q_neo["id"], answer="Yes", update_answer=True, status="ANSWERED")

                without_company = repo.list_answered_questions(limit=2)
                self.assertEqual([q["id"] for q in without_company], [q_global_1["id"], q_global_2["id"]])

                with_company = repo.list_answered_questions(limit=2, company="neo4j")
                self.assertEqual(with_company[0]["id"], q_neo["id"])
                self.assertEqual(with_company[1]["id"], q_global_1["id"])


if __name__ == "__main__":
    unittest.main()
