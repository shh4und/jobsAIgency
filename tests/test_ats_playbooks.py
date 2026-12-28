"""Testes unitários sem Chromium para o catálogo modular de playbooks ATS e _ATSPlaybookGuard."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from src.agent.applicator import (
    _ATSPlaybookGuard,
    _ULTRAFAST_SYSTEM_EXTENSION,
    JobApplicator,
    build_application_prompt,
    detect_submission_confirmation,
    is_fresh_submission_signal,
)
from src.agent.ats_playbooks import (
    ATS_PLAYBOOKS,
    format_ats_playbook_block,
    get_ats_playbook,
    match_ats_family,
    normalize_ats_url,
)
from src.config import (
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
)
from src.db import JobRepository


def _sample_profile() -> CandidateProfile:
    return CandidateProfile.model_validate(
        {
            "personal": {
                "full_name": "Pessoa Teste",
                "email": "teste@example.com",
                "phone": "+55 11 99999-0000",
                "city": "São Paulo",
                "state": "SP",
                "country": "Brasil",
                "zip_code": "01000-000",
            },
            "links": {
                "github": "https://github.com/example",
                "linkedin": "https://linkedin.com/in/example",
            },
            "tech_stack": {
                "primary_role": "Backend Engineer",
                "seniority": "junior",
                "total_years_of_experience": 2,
                "skills": [
                    {"name": "Python", "years_of_experience": 2, "level": "advanced"},
                ],
            },
            "languages": [{"language": "Português", "proficiency": "native"}],
            "salary": {
                "currency": "BRL",
                "period": "monthly",
                "contract_types": ["CLT", "PJ"],
                "minimum": 3500,
                "target": 5000,
            },
            "location": {
                "current_location": "São Paulo, SP, Brasil",
                "work_models": ["remote"],
            },
            "strict_constraints": {
                "never_claim_skills": [],
                "forbidden_actions": [],
                "require_human_review_for": [],
            },
        }
    )


def _sample_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        OPENROUTER_API_KEY="sk-or-test-key",
        DB_PATH=tmp_path / "jobs.db",
        PROFILE_PATH=tmp_path / "perfil.json",
        RESUMES_DIR=tmp_path / "resumes",
        CHROMIUM_USER_DATA_DIR=tmp_path / "chromium-profile",
        BROWSER_CDP_URL=None,
        JEV_ENABLED=False,
        JEV_BROWSER_GUARD_ENABLED=False,
    )  # type: ignore[call-arg]


class TestATSPlaybooksCatalogAndMatching(unittest.TestCase):
    def test_catalog_contains_all_expected_families_and_compact_budget(self) -> None:
        expected = {
            "greenhouse",
            "workable",
            "linkedin",
            "glassdoor",
            "smartapply",
            "inhire",
            "gupy",
            "solides",
            "jobbol",
            "geekhunter",
            "infojobs",
            "workatastartup",
            "catho",
            "ashby",
        }
        self.assertEqual(set(ATS_PLAYBOOKS.keys()), expected)

        # System extension deve ficar enxuta (~800 tokens < 3600 chars) e livre de bloat por ATS
        self.assertLess(len(_ULTRAFAST_SYSTEM_EXTENSION), 3600)
        for ats_specific in ("gupy.io", "catho.com.br", "solides.com.br", "jobbol.com.br", "geekhunter.com"):
            self.assertNotIn(ats_specific, _ULTRAFAST_SYSTEM_EXTENSION.lower())

        # Cada playbook individual deve ser compacto
        for family, pb in ATS_PLAYBOOKS.items():
            block = format_ats_playbook_block(pb, auto_submit=False)
            self.assertLess(len(block), 1300, f"Playbook {family} muito longo ({len(block)} chars)")
            self.assertIn(f"[PLAYBOOK ATS: {pb.display_name} ({family})]", block)

        # Risco 1-click marcado apenas em Catho e InfoJobs
        one_click_families = {f for f, pb in ATS_PLAYBOOKS.items() if pb.one_click_submit_risk}
        self.assertEqual(one_click_families, {"catho", "infojobs"})

    def test_match_ats_family_urls_embeds_aliases_and_no_false_positives(self) -> None:
        cases = [
            ("https://job-boards.greenhouse.io/acme/jobs/1234", "greenhouse"),
            ("https://company.example.com/careers?gh_jid=98765", "greenhouse"),
            ("https://apply.workable.com/acme/j/ABC123/", "workable"),
            ("https://www.linkedin.com/jobs/view/123456/", "linkedin"),
            ("https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=1", "glassdoor"),
            ("https://smartapply.indeed.com/beta/indeedapply/form/questions", "smartapply"),
            ("https://acme.inhire.app/vagas/abc", "inhire"),
            ("https://form-app.inhire.app/embed/xyz", "inhire"),
            ("https://acme.gupy.io/job/eyJqb2JJZCI6MX0", "gupy"),
            ("https://acme.vagas.solides.com.br/vaga/959429", "solides"),
            ("https://www.jobbol.com.br/vaga/230618-dev", "jobbol"),
            ("https://www.geekhunter.com/pt/acme/jobs/dev-python?view=true", "geekhunter"),
            ("https://www.infojobs.com.br/vaga-python__12345.aspx", "infojobs"),
            ("https://www.workatastartup.com/jobs/30657", "workatastartup"),
            ("https://www.catho.com.br/vagas/dev/39124389/", "catho"),
            ("https://jobs.ashbyhq.com/livekit/1757f49e/application", "ashby"),
            ("yc", "workatastartup"),
            ("sólides", "solides"),
            ("greenhouse", "greenhouse"),
        ]
        for raw, expected in cases:
            self.assertEqual(match_ats_family(raw), expected, f"Falhou para {raw}")

        # Não deve dar falso positivo em URLs arbitrárias ou mocks locais
        for unknown in (
            "http://127.0.0.1:8765/s1",
            "https://example.com/gh/yc/jobs/1",
            "https://careers.acme.test/apply",
            "",
            None,
        ):
            self.assertIsNone(match_ats_family(unknown), f"Falso positivo para {unknown}")

    def test_normalize_geekhunter_removes_view_true_preserving_other_params(self) -> None:
        self.assertEqual(
            normalize_ats_url("https://www.geekhunter.com/pt/acme/jobs/dev-python?view=true"),
            "https://www.geekhunter.com/pt/acme/jobs/dev-python",
        )
        self.assertEqual(
            normalize_ats_url("https://www.geekhunter.com/pt/acme/jobs/dev-python?view=true&utm=alert"),
            "https://www.geekhunter.com/pt/acme/jobs/dev-python?utm=alert",
        )
        # Não altera outros domínios
        other = "https://example.com/jobs/1?view=true"
        self.assertEqual(normalize_ats_url(other), other)

    def test_build_application_prompt_via_a_injects_only_matched_playbook_and_normalizes_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "cv.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            profile = _sample_profile()

            gh_job = JobPosting(
                canonical_url="https://www.geekhunter.com/pt/acme/jobs/python-dev?view=true",
                source_platform=SourcePlatform.OTHER,
                title="Python Dev",
                company="Acme",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )
            gh_prompt = build_application_prompt(gh_job, profile, auto_submit=False)
            self.assertIn("[PLAYBOOK ATS: GeekHunter (geekhunter)]", gh_prompt)
            self.assertNotIn("?view=true", gh_prompt.split("[PLAYBOOK ATS:")[0])
            self.assertNotIn("[PLAYBOOK ATS: Gupy", gh_prompt)
            self.assertNotIn("[PLAYBOOK ATS: Catho", gh_prompt)

            mock_job = JobPosting(
                canonical_url="http://127.0.0.1:8765/s1",
                source_platform=SourcePlatform.OTHER,
                title="Mock Job",
                company="Mock Co",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )
            mock_prompt = build_application_prompt(mock_job, profile, auto_submit=False)
            self.assertNotIn("[PLAYBOOK ATS:", mock_prompt)

    def test_unified_markers_detect_new_ats_confirmations_without_linkedin_false_positive(self) -> None:
        self.assertIsNotNone(
            detect_submission_confirmation({"visible_text": "Currículo enviado com sucesso!"})
        )
        self.assertIsNotNone(
            detect_submission_confirmation({"visible_text": "Candidatura finalizada!"})
        )
        self.assertIsNotNone(
            detect_submission_confirmation({"visible_text": "Thank you for applying to Acme."})
        )
        self.assertIsNotNone(
            detect_submission_confirmation({"visible_text": "Candidatura realizada com sucesso."})
        )
        self.assertIsNotNone(
            detect_submission_confirmation(
                {"visible_text": "Overview Application Success Your application was successfully submitted."}
            )
        )
        self.assertIsNotNone(
            detect_submission_confirmation(
                {
                    "dialog_text": "Obrigado pela sua candidatura! Você acabou de se candidatar à vaga.",
                    "url": "https://www.geekhunter.com/pt/ntt-data/jobs/dev",
                }
            )
        )
        self.assertIsNotNone(
            detect_submission_confirmation(
                {
                    "url": "https://deliverit.gupy.io/candidates/applications/1/steps/2/curriculum/reproved",
                    "visible_text": "A empresa Deliver IT já tem uma atualização para a sua candidatura.",
                }
            )
        )
        # Confirmação no final de página longa (> 6000 chars, ex.: InHire com JD acima do formulário)
        long_jd_prefix = "Descrição longa da vaga. " * 260
        self.assertIsNotNone(
            detect_submission_confirmation(
                {
                    "visible_text": f"{long_jd_prefix} Inscrição feita com sucesso! Você se inscreveu na vaga.",
                    "url": "https://dock.inhire.app/vagas/abc/dev",
                }
            )
        )
        # Badge histórico "Candidatura enviada há 3 dias" NÃO deve disparar detect_submission_confirmation
        self.assertIsNone(
            detect_submission_confirmation({"visible_text": "Candidatura enviada há 3 dias"})
        )
        self.assertTrue(is_fresh_submission_signal("Candidatura finalizada!"))
        self.assertTrue(is_fresh_submission_signal("Currículo enviado com sucesso"))

    def test_prompt_includes_clt_pj_eur_diversity_cnpj_and_auto_submit_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "cv.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            base = _sample_profile()
            profile = base.model_copy(
                update={
                    "salary": base.salary.model_copy(
                        update={
                            "minimum": 2000.0,
                            "target": 3200.0,
                            "pj_minimum": 3000.0,
                            "pj_target": 4500.0,
                            "has_active_cnpj": False,
                            "has_pj_experience": False,
                            "eur_minimum": 450.0,
                            "eur_target": 550.0,
                            "eur_period": "monthly",
                            "eur_brl_rate": 6.2,
                            "accept_min_offer_above": 3500.0,
                            "last_remuneration": 1300.0,
                            "last_benefits": "200 Vale-Transporte",
                            "prefer_not_disclose_last_salary": True,
                        }
                    ),
                    "diversity": base.diversity.model_copy(update={"race_ethnicity": "parda"}),
                }
            )
            job = JobPosting(
                canonical_url="https://apply.workable.com/acme/j/123/",
                source_platform=SourcePlatform.LINKEDIN,
                title="Full-Stack Engineer",
                company="Acme",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )
            prompt = build_application_prompt(job, profile, auto_submit=True)
            self.assertIn("Salário BRL CLT", prompt)
            self.assertIn("Salário BRL PJ", prompt)
            self.assertIn("Salário EUR", prompt)
            self.assertIn("anual=5400.0..6600.0", prompt)
            self.assertIn("has_active_cnpj=false", prompt)
            self.assertIn("Experiência prévia como PJ: Não", prompt)
            self.assertIn("Mixed race", prompt)
            self.assertIn("3500", prompt)
            self.assertIn("1300", prompt)
            self.assertIn("200 Vale-Transporte", prompt)
            self.assertIn("use only my own words", prompt)
            self.assertIn("Consigo aplicar de forma autônoma", prompt)
            self.assertIn("personal.cpf=null", prompt)

            profile_with_cpf = profile.model_copy(
                update={
                    "personal": profile.personal.model_copy(
                        update={"cpf": "123.456.789-00", "national_id": "RG 998877"}
                    )
                }
            )
            prompt_with_cpf = build_application_prompt(job, profile_with_cpf, auto_submit=True)
            self.assertIn("123.456.789-00", prompt_with_cpf)
            self.assertIn("apenas dígitos: 12345678900", prompt_with_cpf)
            self.assertIn("RG 998877", prompt_with_cpf)

            # Fallback automático de BRL -> EUR quando eur_target não é informado
            profile_auto_eur = profile.model_copy(
                update={
                    "salary": profile.salary.model_copy(
                        update={"eur_minimum": None, "eur_target": None, "eur_brl_rate": 6.2}
                    )
                }
            )
            prompt_auto = build_application_prompt(job, profile_auto_eur, auto_submit=True)
            self.assertIn("convertido de BRL/6.20", prompt_auto)


class TestATSPlaybookGuardAndTool(unittest.IsolatedAsyncioTestCase):
    async def test_append_only_injection_on_redirect_and_oopif_once_per_family(self) -> None:
        guard = _ATSPlaybookGuard(
            auto_submit=True,
            job_url="https://www.linkedin.com/jobs/view/123",
            initial_playbook_families={"linkedin"},
        )
        ctx = SimpleNamespace(messages=[])
        call = SimpleNamespace(tool_name="python")
        tool_def = SimpleNamespace(name="python")

        # 1º passo: ainda no LinkedIn -> NÃO re-injeta LinkedIn (já veio na Via A)
        res_li = await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.state(max=3000)"},
            handler=AsyncMock(return_value="[state] LinkedIn | https://www.linkedin.com/jobs/view/123"),
        )
        self.assertNotIn("[PLAYBOOK ATS:", res_li)

        # 2º passo: redirect para Greenhouse -> injeta Greenhouse 1 única vez (append-only)
        res_gh1 = await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "switch_tab('t2'); bu.state(max=30000)"},
            handler=AsyncMock(
                return_value=["[state] Acme | https://job-boards.greenhouse.io/acme/jobs/99"]
            ),
        )
        self.assertIsInstance(res_gh1, list)
        self.assertEqual(len(res_gh1), 2)
        self.assertIn("[PLAYBOOK ATS: Greenhouse (greenhouse)]", res_gh1[1])

        # 3º passo: ainda em Greenhouse -> NÃO duplica injeção
        res_gh2 = await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.type(10, 'Pessoa Teste')"},
            handler=AsyncMock(
                return_value="[state] Acme | https://job-boards.greenhouse.io/acme/jobs/99"
            ),
        )
        self.assertNotIn("[PLAYBOOK ATS:", res_gh2)

        # 4º passo: OOPIF InHire detectado em header --- frame https://form-app.inhire.app/... ---
        res_oopif = await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.state(max=30000)"},
            handler=AsyncMock(
                return_value=(
                    "[state] Empresa | https://carreiras.empresa.example/vaga\n"
                    "--- frame https://form-app.inhire.app/embed/abc ---\n"
                    "[10] button \"Continuar inscrição\""
                )
            ),
        )
        self.assertIn("[PLAYBOOK ATS: InHire (inhire)]", res_oopif)
        self.assertEqual([item["family"] for item in guard.injected_playbooks], ["greenhouse", "inhire"])

    async def test_catho_one_click_submit_blocked_with_auto_submit_false_and_allowed_on_solides(self) -> None:
        hitl_calls: list[tuple[str, str]] = []
        catho_state = (
            "[state] Vaga Python | https://www.catho.com.br/vagas/dev/39124389/\n"
            "[12] button \"Quero me candidatar\""
        )
        guard = _ATSPlaybookGuard(
            auto_submit=False,
            on_submit_blocked=lambda r, u: hitl_calls.append((r, u)),
            job_url="https://www.catho.com.br/vagas/dev/39124389/",
            initial_state_text=catho_state,
            initial_playbook_families={"catho"},
        )
        ctx = SimpleNamespace(messages=[])
        call = SimpleNamespace(tool_name="python")
        tool_def = SimpleNamespace(name="python")
        handler = AsyncMock(return_value="[ok] clicked")

        blocked = await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(12)"},
            handler=handler,
        )
        self.assertEqual(handler.call_count, 0)
        self.assertEqual(len(hitl_calls), 1)
        self.assertIn("1-click", hitl_calls[0][0])
        self.assertIn("[SUBMIT GUARD]", blocked[0])
        self.assertEqual(guard.blocked_events[0]["action"], "one_click_submit_blocked")
        self.assertEqual(guard.blocked_events[0]["platform"], "catho")

        # JS direto em form#form-apply-simple também é bloqueado
        hitl_calls_js: list[tuple[str, str]] = []
        guard_js = _ATSPlaybookGuard(
            auto_submit=False,
            on_submit_blocked=lambda r, u: hitl_calls_js.append((r, u)),
            job_url="https://www.catho.com.br/vagas/dev/39124389/",
            initial_state_text=catho_state,
            initial_playbook_families={"catho"},
        )
        handler_js = AsyncMock(return_value="[ok]")
        await guard_js.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "js(\"document.querySelector('form#form-apply-simple button[data-apply=normal]').click()\")"},
            handler=handler_js,
        )
        self.assertEqual(handler_js.call_count, 0)
        self.assertEqual(len(hitl_calls_js), 1)

        # Na Sólides, "Quero me candidatar" abre modal "Revisar" (NÃO é 1-click) -> liberado
        solides_state = (
            "[state] Vaga Sólides | https://acme.vagas.solides.com.br/vaga/959429\n"
            "[12] button \"Quero me candidatar\""
        )
        solides_guard = _ATSPlaybookGuard(
            auto_submit=False,
            on_submit_blocked=lambda r, u: self.fail(f"Não deveria bloquear Sólides: {r}"),
            job_url="https://acme.vagas.solides.com.br/vaga/959429",
            initial_state_text=solides_state,
            initial_playbook_families={"solides"},
        )
        solides_handler = AsyncMock(return_value="[ok] modal Revisar aberto")
        await solides_guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(12)"},
            handler=solides_handler,
        )
        self.assertEqual(solides_handler.call_count, 1)

    async def test_infojobs_decoy_and_one_click_killer_questions_guard(self) -> None:
        infojobs_initial_state = (
            "[state] Vaga InfoJobs | https://www.infojobs.com.br/vaga-python__123.aspx\n"
            "[20] link \"CANDIDATAR-ME\""
        )
        infojobs_expanded_state = (
            "[state] Vaga InfoJobs | https://www.infojobs.com.br/vaga-python__123.aspx\n"
            "Para concluir a candidatura responda as seguintes perguntas:\n"
            "[30] button \"CONCLUIR CANDIDATURA\""
        )
        ctx = SimpleNamespace(messages=[])
        call = SimpleNamespace(tool_name="python")
        tool_def = SimpleNamespace(name="python")

        # Caso A: botão isca a.js_btnApplySimilar sempre bloqueado sem encerrar HITL
        hitl_a: list[tuple[str, str]] = []
        guard_a = _ATSPlaybookGuard(
            auto_submit=False,
            on_submit_blocked=lambda r, u: hitl_a.append((r, u)),
            job_url="https://www.infojobs.com.br/vaga-python__123.aspx",
            initial_state_text=infojobs_initial_state,
            initial_playbook_families={"infojobs"},
        )
        decoy_handler = AsyncMock(return_value="[ok]")
        decoy_res = await guard_a.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "js(\"document.querySelector('a.js_btnApplySimilar').click()\")"},
            handler=decoy_handler,
        )
        self.assertEqual(decoy_handler.call_count, 0)
        self.assertEqual(len(hitl_a), 0)
        self.assertIn("js_btnApplySimilar", decoy_res[0])

        # Caso B: clicar CANDIDATAR-ME antes de checar data-haskillerquestions pausa 1x
        pause_handler = AsyncMock(return_value="[ok]")
        pause_res = await guard_a.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(20)"},
            handler=pause_handler,
        )
        self.assertEqual(pause_handler.call_count, 0)
        self.assertEqual(len(hitl_a), 0)
        self.assertIn("data-haskillerquestions", pause_res[0])

        # Depois de inspecionar e ver 'False' -> bloqueia 1-click com HITL
        await guard_a.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "js(\"document.querySelector('a.js_btApplyVacancy')?.getAttribute('data-haskillerquestions')\")"},
            handler=AsyncMock(return_value="'False'"),
        )
        self.assertIs(guard_a.form_state["infojobs_has_killer_questions"], False)

        click_false_handler = AsyncMock(return_value="[ok]")
        await guard_a.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(20)"},
            handler=click_false_handler,
        )
        self.assertEqual(click_false_handler.call_count, 0)
        self.assertEqual(len(hitl_a), 1)
        self.assertIn("1-click", hitl_a[0][0])

        # Caso C: quando data-haskillerquestions='True', libera CANDIDATAR-ME mas bloqueia CONCLUIR CANDIDATURA
        hitl_c: list[tuple[str, str]] = []
        guard_c = _ATSPlaybookGuard(
            auto_submit=False,
            on_submit_blocked=lambda r, u: hitl_c.append((r, u)),
            job_url="https://www.infojobs.com.br/vaga-python__123.aspx",
            initial_state_text=infojobs_initial_state,
            initial_playbook_families={"infojobs"},
        )
        await guard_c.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "js(\"document.querySelector('a.js_btApplyVacancy')?.getAttribute('data-haskillerquestions')\")"},
            handler=AsyncMock(return_value="'True'"),
        )
        self.assertIs(guard_c.form_state["infojobs_has_killer_questions"], True)

        expand_handler = AsyncMock(return_value=infojobs_expanded_state)
        await guard_c.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(20)"},
            handler=expand_handler,
        )
        self.assertEqual(expand_handler.call_count, 1)
        self.assertEqual(len(hitl_c), 0)

        final_handler = AsyncMock(return_value="[ok]")
        await guard_c.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(30)"},
            handler=final_handler,
        )
        self.assertEqual(final_handler.call_count, 0)
        self.assertEqual(len(hitl_c), 1)

    async def test_apply_job_registers_get_ats_playbook_tool_and_marks_injected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = cfg.RESUMES_DIR / "cv.pdf"
            pdf.parent.mkdir(parents=True, exist_ok=True)
            pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

            captured: dict[str, Any] = {}

            class FakeAgent:
                def __init__(self, *, task: str, llm: Any, browser: Any, tools: Any, **_kw: Any) -> None:
                    captured["task"] = task
                    captured["tools"] = tools
                    self._agent = None
                    self._build = lambda *a, **k: None

                async def run(self, **_kw: Any) -> Any:
                    captured["guard"] = getattr(self, "_playbook_guard", None)
                    # Invoca diretamente a tool get_ats_playbook registrada em Tools.functions
                    fns = {tool.name: tool.function for tool in captured["tools"].functions}
                    self.assertIn("get_ats_playbook", fns)
                    fn = fns["get_ats_playbook"]
                    captured["gh_res"] = fn(host="job-boards.greenhouse.io")
                    captured["unknown_res"] = fn(host="unknown.example.test")
                    return SimpleNamespace(is_done=lambda: True, final_result=lambda: "ok")

                def assertIn(self, member: Any, container: Any) -> None:
                    assert member in container

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.geekhunter.com/pt/acme/jobs/dev?view=true",
                    source_platform=SourcePlatform.OTHER,
                    title="Dev Python",
                    company="Acme",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.upsert_job(job)

                fake_browser = MagicMock()
                fake_browser.stop = AsyncMock()
                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=False,
                    browser_factory=lambda _s: fake_browser,
                    llm_factory=lambda _s: MagicMock(),
                    agent_factory=FakeAgent,
                )
                await applicator.apply_job(job, repo)

            self.assertIn("[PLAYBOOK ATS: GeekHunter (geekhunter)]", captured["task"])
            self.assertIn("https://www.geekhunter.com/pt/acme/jobs/dev\"", captured["task"])
            self.assertIn("[PLAYBOOK ATS: Greenhouse (greenhouse)]", captured["gh_res"].extracted_content)
            self.assertIn("Nenhum playbook específico", captured["unknown_res"].extracted_content)
            guard = captured["guard"]
            self.assertIsNotNone(guard)
            self.assertIn("geekhunter", guard.injected_families)
            self.assertIn("greenhouse", guard.injected_families)


if __name__ == "__main__":
    unittest.main()
