"""Testes da Fase FUT-2 (Fluxo 1 — Entrada de Master CVs: upload, colagem e tradução)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from docx import Document as DocxDocument
from pypdf import PdfWriter
from starlette.testclient import TestClient

from src.config import Settings
from src.db import JobRepository
from src.resume.engine.ingestion import (
    MAX_RESUME_UPLOAD_BYTES,
    ResumeIngestionError,
    detect_resume_language,
    parse_resume_pasted_text,
    parse_resume_upload,
    resume_data_to_raw_text,
)
from src.resume.engine.service import NativeResumeEngine
from src.resume.engine.translator import preserve_translated_facts
from src.server.app import create_app


def _build_minimal_pdf_bytes(lines: list[str]) -> bytes:
    """Cria um PDF válido com texto selecionável sem depender de fontes externas."""
    escaped = [
        line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        for line in lines
    ]
    ops = ["BT", "/F1 12 Tf", "50 750 Td"]
    for idx, line in enumerate(escaped):
        if idx > 0:
            ops.append("0 -18 Td")
        ops.append(f"({line}) Tj")
    ops.append("ET")
    stream_bytes = "\n".join(ops).encode("latin-1")

    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        ),
        (
            f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


def _build_blank_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _build_encrypted_pdf_bytes(password: str = "secret123") -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt(password)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _build_sample_docx_bytes() -> bytes:
    doc = DocxDocument()
    header = doc.sections[0].header
    header.paragraphs[0].text = "Maria Silva | Engenheira de Software"
    doc.add_paragraph("Resumo Profissional")
    doc.add_paragraph(
        "Desenvolvedora Full Stack com experiência em Python, TypeScript e React."
    )
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Experiência"
    table.cell(0, 1).text = "2022 - Atual"
    merged = table.cell(1, 0).merge(table.cell(1, 1))
    merged.text = "Acme Corp — APIs escaláveis com FastAPI e PostgreSQL"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _sample_pt_resume_data() -> dict[str, Any]:
    return {
        "personalInfo": {
            "name": "Maria Silva",
            "title": "Engenheira de Software Pleno",
            "email": "maria@example.com",
            "phone": "+55 11 99999-0000",
            "location": "São Paulo, Brasil",
            "website": "https://maria.dev",
            "linkedin": "https://linkedin.com/in/mariasilva",
            "github": "https://github.com/mariasilva",
        },
        "summary": "Engenheira de software com foco em backend Python e sistemas distribuídos.",
        "workExperience": [
            {
                "id": 1,
                "title": "Engenheira de Software",
                "company": "Acme Tecnologia",
                "location": "São Paulo, Brasil",
                "years": "Jan 2022 - Atual",
                "description": [
                    "Desenvolveu APIs REST em Python atendendo 50k requisições por dia.",
                    "Reduziu latência p95 em 35% com otimização de consultas PostgreSQL.",
                ],
                "descriptionStyles": ["bullet", "bullet"],
                "condensed": False,
            }
        ],
        "education": [
            {
                "id": 1,
                "institution": "Universidade de São Paulo",
                "degree": "Bacharelado em Ciência da Computação",
                "years": "2017 - 2021",
                "description": "Ênfase em engenharia de software.",
            }
        ],
        "personalProjects": [
            {
                "id": 1,
                "name": "OpenMonitor",
                "role": "Criadora e mantenedora",
                "years": "2023 - 2024",
                "github": "https://github.com/mariasilva/openmonitor",
                "website": None,
                "description": [
                    "Criou painel de observabilidade em TypeScript e Go.",
                ],
                "descriptionStyles": ["bullet"],
            }
        ],
        "additional": {
            "technicalSkills": [
                "Linguagens: Python, TypeScript, Go",
                "---",
                "Dados: PostgreSQL, Redis",
            ],
            "languages": ["Português (Nativo)", "Inglês (Avançado)"],
            "certificationsTraining": ["AWS Certified Developer"],
            "awards": [],
        },
        "sectionMeta": [
            {
                "id": "personalInfo",
                "key": "personalInfo",
                "displayName": "Informações Pessoais",
                "sectionType": "personalInfo",
                "isDefault": True,
                "isVisible": True,
                "order": 0,
            },
            {
                "id": "summary",
                "key": "summary",
                "displayName": "Resumo",
                "sectionType": "text",
                "isDefault": True,
                "isVisible": True,
                "order": 1,
            },
            {
                "id": "workExperience",
                "key": "workExperience",
                "displayName": "Experiência",
                "sectionType": "itemList",
                "isDefault": True,
                "isVisible": True,
                "order": 2,
            },
        ],
        "customSections": {},
    }


class _FakeAsyncOpenAI:
    def __init__(self, response_payload: dict[str, Any]) -> None:
        self._response_payload = response_payload
        self.calls: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create)
        )

    async def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        content = json.dumps(self._response_payload, ensure_ascii=False)
        return SimpleNamespace(
            id="gen-translate-001",
            model=kwargs.get("model", "mock/translator"),
            provider="openrouter",
            usage={
                "prompt_tokens": 420,
                "completion_tokens": 380,
                "cost": 0.0012,
            },
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        )

    async def close(self) -> None:
        return None


class TestResumeIngestionUnit(unittest.TestCase):
    def test_parse_pdf_upload_extracts_text_and_detects_language(self) -> None:
        pdf_bytes = _build_minimal_pdf_bytes(
            [
                "Maria Silva - Software Engineer",
                "Professional Summary: Built distributed Python services.",
                "Work Experience: Acme Corp 2022 - Present",
                "Technical Skills: Python, TypeScript, PostgreSQL",
            ]
        )
        parsed = parse_resume_upload("cv_en.pdf", pdf_bytes, target_slot="en")
        self.assertEqual(parsed.source_type, "upload")
        self.assertEqual(parsed.source_filename, "cv_en.pdf")
        self.assertEqual(parsed.file_extension, ".pdf")
        self.assertEqual(parsed.page_count, 1)
        self.assertEqual(parsed.detected_language, "en")
        self.assertIn("Maria Silva", parsed.raw_text)
        self.assertIn("PostgreSQL", parsed.raw_text)

    def test_parse_pdf_errors_blank_corrupted_encrypted(self) -> None:
        with self.assertRaises(ResumeIngestionError) as ctx_blank:
            parse_resume_upload("scan.pdf", _build_blank_pdf_bytes())
        self.assertEqual(ctx_blank.exception.code, "empty_text")

        with self.assertRaises(ResumeIngestionError) as ctx_corrupt:
            parse_resume_upload("broken.pdf", b"not-a-pdf-file")
        self.assertEqual(ctx_corrupt.exception.code, "corrupted_file")

        with self.assertRaises(ResumeIngestionError) as ctx_enc:
            parse_resume_upload("locked.pdf", _build_encrypted_pdf_bytes())
        self.assertEqual(ctx_enc.exception.code, "encrypted_pdf")

    def test_parse_docx_upload_extracts_header_paragraphs_and_deduplicates_merged_cells(
        self,
    ) -> None:
        docx_bytes = _build_sample_docx_bytes()
        parsed = parse_resume_upload("nested/path/cv_pt.docx", docx_bytes, target_slot="pt")
        self.assertEqual(parsed.source_filename, "cv_pt.docx")
        self.assertEqual(parsed.detected_language, "pt")
        self.assertIn("Maria Silva", parsed.raw_text)
        self.assertIn("FastAPI e PostgreSQL", parsed.raw_text)
        self.assertEqual(parsed.raw_text.count("Acme Corp"), 1)

    def test_parse_plain_cp1252_fallback_and_validation_guards(self) -> None:
        cp1252_bytes = (
            "Experiência Profissional\n"
            "Desenvolvedor Sênior em São Paulo — atuação com Python e automação."
        ).encode("cp1252")
        parsed = parse_resume_upload("curriculo.txt", cp1252_bytes, target_slot="pt")
        self.assertIn("Experiência", parsed.raw_text)
        self.assertTrue(any("Windows-1252" in w for w in parsed.warnings))

        with self.assertRaises(ResumeIngestionError) as ctx_ext:
            parse_resume_upload("photo.png", b"\x89PNG\r\n\x1a\n1234567890")
        self.assertEqual(ctx_ext.exception.code, "unsupported_format")

        with self.assertRaises(ResumeIngestionError) as ctx_size:
            parse_resume_upload("huge.txt", b"a" * (MAX_RESUME_UPLOAD_BYTES + 1))
        self.assertEqual(ctx_size.exception.code, "file_too_large")

    def test_parse_paste_warns_on_language_mismatch(self) -> None:
        en_text = (
            "John Doe - Senior Software Engineer\n"
            "Work Experience: Built scalable backend applications with Python and Go "
            "for enterprise teams from 2020 to Present. Education: Bachelor in CS."
        )
        parsed = parse_resume_pasted_text(en_text, target_slot="pt")
        self.assertEqual(detect_resume_language(en_text), "en")
        self.assertTrue(any("Português (PT-BR)" in w for w in parsed.warnings))

    def test_resume_data_to_raw_text_produces_markdown(self) -> None:
        raw = resume_data_to_raw_text(_sample_pt_resume_data())
        self.assertIn("# Maria Silva", raw)
        self.assertIn("Acme Tecnologia", raw)
        self.assertIn("OpenMonitor", raw)


class TestMasterResumeTranslatorUnit(unittest.TestCase):
    def test_preserve_translated_facts_guards_contacts_companies_dates_and_bullets(self) -> None:
        source = _sample_pt_resume_data()
        # Simula LLM tentando alterar empresa, e-mail, ano e omitindo 1 bullet
        hallucinated = {
            "personalInfo": {
                "name": "Maria Hallucinated",
                "title": "Mid-Level Software Engineer",
                "email": "fake@evil.com",
                "phone": "+1 555 0000",
                "location": "Sao Paulo, Brazil",
                "website": "https://evil.dev",
                "linkedin": "https://linkedin.com/in/fake",
                "github": "https://github.com/fake",
            },
            "summary": "Software engineer focused on Python backend and distributed systems.",
            "workExperience": [
                {
                    "id": 1,
                    "title": "Software Engineer",
                    "company": "Invented Corp",
                    "location": "Sao Paulo, Brazil",
                    "years": "Jan 2019 - Present",  # ano alterado!
                    "description": [
                        "Built Python REST APIs serving 50k requests per day.",
                    ],  # faltou 1 bullet!
                }
            ],
            "education": [
                {
                    "id": 1,
                    "institution": "Fake University",
                    "degree": "B.S. in Computer Science",
                    "years": "2017 - 2021",
                    "description": "Focus on software engineering.",
                }
            ],
            "personalProjects": [
                {
                    "id": 1,
                    "name": "RenamedProject",
                    "role": "Creator and maintainer",
                    "years": "2023 - 2024",
                    "github": "https://github.com/other/repo",
                    "description": ["Built observability dashboard in TypeScript and Go."],
                }
            ],
            "additional": {
                "technicalSkills": [
                    "Languages: Python, TypeScript, Go, Rust",  # tentou injetar Rust
                    "---",
                    "Data: PostgreSQL, Redis",
                ],
                "languages": ["Portuguese (Native)", "English (Advanced)"],
                "certificationsTraining": ["AWS Certified Developer"],
                "awards": [],
            },
        }

        final, warnings = preserve_translated_facts(source, hallucinated, target_slot="en")
        self.assertEqual(final["personalInfo"]["name"], "Maria Silva")
        self.assertEqual(final["personalInfo"]["email"], "maria@example.com")
        self.assertEqual(final["personalInfo"]["title"], "Mid-Level Software Engineer")
        self.assertEqual(final["workExperience"][0]["company"], "Acme Tecnologia")
        self.assertEqual(final["workExperience"][0]["years"], "Jan 2022 - Atual")
        self.assertEqual(len(final["workExperience"][0]["description"]), 2)
        self.assertEqual(final["education"][0]["institution"], "Universidade de São Paulo")
        self.assertEqual(final["education"][0]["degree"], "B.S. in Computer Science")
        self.assertEqual(final["personalProjects"][0]["name"], "OpenMonitor")
        self.assertEqual(
            final["personalProjects"][0]["github"],
            "https://github.com/mariasilva/openmonitor",
        )
        # Technical skills traduz label mas preserva stack original sem Rust
        self.assertEqual(
            final["additional"]["technicalSkills"][0],
            "Languages: Python, TypeScript, Go",
        )
        self.assertEqual(final["additional"]["technicalSkills"][1], "---")
        # SectionMeta localizada para EN
        meta_names = {m["key"]: m["displayName"] for m in final["sectionMeta"]}
        self.assertEqual(meta_names["workExperience"], "Experience")
        self.assertGreaterEqual(len(warnings), 2)


class TestMasterResumesApi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self._db_path = root / "jobs.db"
        self._settings = Settings(
            _env_file=None,
            DATA_DIR=root,
            DB_PATH=self._db_path,
            CHROMIUM_USER_DATA_DIR=root / "chromium_profile",
            OPENROUTER_API_KEY="sk-or-test-key",
            RESUMEMATCHER_BACKEND_DIR=root / "nonexistent_rm_backend",
        )
        with JobRepository(self._db_path):
            pass

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_client(self, openai_client: Any = None) -> TestClient:
        app = create_app(settings_provider=lambda: self._settings)
        app.state.master_resume_openai_client = openai_client
        return TestClient(app)

    def test_list_upload_paste_and_clear_master_slots(self) -> None:
        client = self._make_client()

        resp = client.get("/api/master-resumes")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["ready_count"], 0)
        self.assertEqual([s["slot"] for s in body["slots"]], ["pt", "en"])
        self.assertTrue(all(s["status"] == "empty" for s in body["slots"]))
        self.assertTrue(all(not s["can_translate_from_other"] for s in body["slots"]))

        # Upload DOCX para slot PT
        docx_bytes = _build_sample_docx_bytes()
        up = client.post(
            "/api/master-resumes/pt/upload",
            files={
                "file": (
                    "curriculo_maria.docx",
                    docx_bytes,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"title": "Master PT Principal"},
        )
        self.assertEqual(up.status_code, 200)
        up_data = up.json()
        self.assertEqual(up_data["slot"]["status"], "raw_only")
        self.assertEqual(up_data["slot"]["title"], "Master PT Principal")
        self.assertEqual(up_data["slot"]["source_filename"], "curriculo_maria.docx")
        self.assertEqual(up_data["ingestion"]["detected_language"], "pt")

        # GET detalhe retorna raw_text completo
        det = client.get("/api/master-resumes/pt")
        self.assertEqual(det.status_code, 200)
        self.assertIn("FastAPI e PostgreSQL", det.json()["raw_text"])

        # Paste para slot EN
        paste = client.post(
            "/api/master-resumes/en/paste",
            json={
                "text": (
                    "# Maria Silva\nSoftware Engineer\n"
                    "Work Experience: Built distributed Python services from 2022 to Present."
                ),
                "title": "Master EN Draft",
            },
        )
        self.assertEqual(paste.status_code, 200)
        self.assertEqual(paste.json()["slot"]["status"], "raw_only")
        self.assertEqual(paste.json()["ingestion"]["detected_language"], "en")

        # Upload formato inválido -> 400
        bad = client.post(
            "/api/master-resumes/pt/upload",
            files={"file": ("avatar.jpg", b"1234567890", "image/jpeg")},
        )
        self.assertEqual(bad.status_code, 400)

        # Upload >5MB -> 413
        big = client.post(
            "/api/master-resumes/pt/upload",
            files={"file": ("big.txt", b"a" * (MAX_RESUME_UPLOAD_BYTES + 10), "text/plain")},
        )
        self.assertEqual(big.status_code, 413)

        # Limpar slot EN
        deleted = client.delete("/api/master-resumes/en")
        self.assertEqual(deleted.status_code, 200)
        self.assertTrue(deleted.json()["deleted"])
        self.assertEqual(deleted.json()["slot"]["status"], "empty")

    def test_translate_slot_requires_ready_source_and_preserves_facts(self) -> None:
        translated_payload = {
            "personalInfo": {
                "name": "Maria Silva",
                "title": "Mid-Level Software Engineer",
                "email": "maria@example.com",
                "phone": "+55 11 99999-0000",
                "location": "Sao Paulo, Brazil",
                "website": "https://maria.dev",
                "linkedin": "https://linkedin.com/in/mariasilva",
                "github": "https://github.com/mariasilva",
            },
            "summary": "Software engineer focused on Python backend and distributed systems.",
            "workExperience": [
                {
                    "id": 1,
                    "title": "Software Engineer",
                    "company": "Acme Tecnologia",
                    "location": "Sao Paulo, Brazil",
                    "years": "Jan 2022 - Present",
                    "description": [
                        "Developed Python REST APIs serving 50k requests per day.",
                        "Reduced p95 latency by 35% through PostgreSQL query optimization.",
                    ],
                    "descriptionStyles": ["bullet", "bullet"],
                    "condensed": False,
                }
            ],
            "education": [
                {
                    "id": 1,
                    "institution": "Universidade de São Paulo",
                    "degree": "B.S. in Computer Science",
                    "years": "2017 - 2021",
                    "description": "Focus on software engineering.",
                }
            ],
            "personalProjects": [
                {
                    "id": 1,
                    "name": "OpenMonitor",
                    "role": "Creator and maintainer",
                    "years": "2023 - 2024",
                    "github": "https://github.com/mariasilva/openmonitor",
                    "website": None,
                    "description": [
                        "Built an observability dashboard in TypeScript and Go.",
                    ],
                    "descriptionStyles": ["bullet"],
                }
            ],
            "additional": {
                "technicalSkills": [
                    "Languages: Python, TypeScript, Go",
                    "---",
                    "Data: PostgreSQL, Redis",
                ],
                "languages": ["Portuguese (Native)", "English (Advanced)"],
                "certificationsTraining": ["AWS Certified Developer"],
                "awards": [],
            },
        }
        fake_llm = _FakeAsyncOpenAI(translated_payload)
        client = self._make_client(openai_client=fake_llm)

        # Sem PT pronto -> 409
        conflict = client.post("/api/master-resumes/en/translate", json={})
        self.assertEqual(conflict.status_code, 409)

        # Grava PT estruturado pronto
        with JobRepository(self._db_path) as repo:
            repo.upsert_master_resume(
                "pt",
                language="pt-BR",
                title="Master PT",
                structured_data=_sample_pt_resume_data(),
                template_settings={"compactMode": True},
            )

        # Lista agora indica que EN pode traduzir do PT
        listing = client.get("/api/master-resumes").json()
        slots_by_id = {s["slot"]: s for s in listing["slots"]}
        self.assertEqual(slots_by_id["pt"]["status"], "ready")
        self.assertTrue(slots_by_id["en"]["can_translate_from_other"])

        # Traduz PT -> EN
        tr = client.post(
            "/api/master-resumes/en/translate",
            json={"model": "google/gemini-2.5-flash"},
        )
        self.assertEqual(tr.status_code, 200)
        tr_body = tr.json()
        self.assertEqual(tr_body["slot"]["status"], "needs_review")
        self.assertFalse(tr_body["slot"]["is_reviewed"])
        self.assertEqual(tr_body["slot"]["source_filename"], "translated_from_pt.json")
        self.assertTrue(tr_body["slot"]["template_settings"]["compactMode"])
        self.assertEqual(
            tr_body["slot"]["structured_data"]["personalInfo"]["title"],
            "Mid-Level Software Engineer",
        )
        self.assertEqual(tr_body["translation"]["source_slot"], "pt")
        self.assertEqual(tr_body["translation"]["target_slot"], "en")
        self.assertEqual(len(fake_llm.calls), 1)

        # Verifica registro de custo em llm_usage_events
        with JobRepository(self._db_path) as repo:
            rows = repo.conn.execute(
                "SELECT stage, event_name, cost_usd FROM llm_usage_events"
            ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["stage"], "master-cv")
            self.assertEqual(rows[0]["event_name"], "native_cv:translate_master_pt_to_en")

    def test_native_engine_skips_raw_only_slot_and_falls_back_to_ready_slot(self) -> None:
        with JobRepository(self._db_path) as repo:
            repo.upsert_master_resume(
                "pt",
                language="pt-BR",
                structured_data=_sample_pt_resume_data(),
            )
            repo.upsert_master_resume(
                "en",
                language="en",
                raw_text="Raw text uploaded without LLM extraction yet.",
                structured_data={},
            )
            engine = NativeResumeEngine(self._settings)
            resolved = engine._resolve_master_resume(repo, "en")
            self.assertEqual(resolved["slot"], "pt")


if __name__ == "__main__":
    unittest.main()
