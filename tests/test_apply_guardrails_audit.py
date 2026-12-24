"""Testes unitários e de integração para guardrails de candidatura (Wave 1 Apply Guardrails)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage

from src.agent.applicator import (
    _FINAL_SUBMIT_BUTTON_RE,
    _ULTRAFAST_SYSTEM_EXTENSION,
    JobApplicator,
    SubmitGuardCapability,
    build_application_prompt,
    is_fresh_submission_signal,
)
from src.config import (
    CandidateProfile,
    JobPosting,
    JobStatus,
    LocationPreferences,
    PersonalInfo,
    ProfessionalLinks,
    SalaryExpectation,
    Settings,
    SkillItem,
    SourcePlatform,
    TechStack,
)
from src.db import JobRepository
from src.logging_utils import close_session_logging, start_session_logging


def _sample_settings(tmp_dir: Path, **overrides: object) -> Settings:
    data_dir = tmp_dir / "data"
    defaults: dict[str, object] = {
        "OPENROUTER_API_KEY": "sk-or-test-key",
        "BROWSER_AGENT_MODEL": "google/gemma-4-31b-it",
        "MAX_DAILY_APPLICATIONS": 10,
        "CHROMIUM_USER_DATA_DIR": tmp_dir / "chrome-profile",
        "DATA_DIR": data_dir,
        "DB_PATH": data_dir / "jobs.db",
        "PROFILE_PATH": data_dir / "perfil.json",
        "BASE_CV_PATH": data_dir / "base_cv.md",
        "RESUMES_DIR": data_dir / "resumes",
        "SESSION_LOGS_DIR": tmp_dir / "sessions",
        "JEV_ENABLED": False,
        "JEV_BROWSER_GUARD_ENABLED": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def _sample_profile() -> CandidateProfile:
    return CandidateProfile(
        personal=PersonalInfo(
            full_name="Diego Nascimento",
            email="diego@example.com",
            phone="+5579998857727",
            city="Aracaju",
            state="SE",
            zip_code="49000-000",
        ),
        links=ProfessionalLinks(
            linkedin="https://www.linkedin.com/in/diego-example",
            github="https://github.com/diego-example",
        ),
        tech_stack=TechStack(
            primary_role="Backend Software Engineer",
            seniority="junior",
            total_years_of_experience=2.5,
            skills=[
                SkillItem(name="Python", years_of_experience=2.5, level="advanced"),
                SkillItem(name="FastAPI", years_of_experience=2.0, level="intermediate"),
            ],
        ),
        salary=SalaryExpectation(minimum=4000.0, target=5500.0),
        location=LocationPreferences(current_location="Aracaju, SE, Brasil"),
        target_seniority=["Junior", "Pleno"],
    )


def _make_pdf(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n")
    return path


class TestFinalSubmitButtonRegex(unittest.TestCase):
    def test_positive_final_submit_labels(self) -> None:
        positives = [
            "Finalizar candidatura",
            "Finalizar minha candidatura",
            "Finalizar a minha candidatura",
            "Enviar candidatura",
            "Enviar minha candidatura",
            "Concluir candidatura",
            "Concluir minha candidatura",
            "Confirmar candidatura",
            "Confirmar e enviar candidatura",
            "Confirmar envio da candidatura",
            "Finalizar inscrição",
            "Enviar inscricao",
            "Submeter candidatura",
            "Submit application",
            "Submit my application",
            "Send application",
            "Send my application",
            "Complete application",
            "Complete my application",
            "Finish application",
            "Confirm application",
        ]
        for label in positives:
            with self.subTest(label=label):
                self.assertIsNotNone(
                    _FINAL_SUBMIT_BUTTON_RE.search(label),
                    f"Esperava match para botão de envio final: {label!r}",
                )

    def test_negative_intermediate_and_start_buttons(self) -> None:
        negatives = [
            "Candidatar-se",
            "Candidatar-se agora",
            "Candidatar-se com o perfil",
            "Candidatura rápida",
            "Candidatura simplificada",
            "Personalizar a minha candidatura",
            "Personalizar candidatura",
            "Continuar",
            "Salvar e continuar",
            "Próximo",
            "Proximo",
            "Avançar",
            "Responder agora",
            "Entrar",
            "Apply",
            "Apply now",
            "Easy Apply",
            "Next",
            "Continue",
            "Save and continue",
            "Review",
            "Revisar candidatura",
            "Enviar currículo",
            "Enviar código",
            "Cancelar candidatura",
        ]
        for label in negatives:
            with self.subTest(label=label):
                self.assertIsNone(
                    _FINAL_SUBMIT_BUTTON_RE.search(label),
                    f"Falso positivo em botão intermediário/não-envio: {label!r}",
                )


class TestSubmitGuardCapabilityUnit(unittest.IsolatedAsyncioTestCase):
    async def test_gupy_redirects_to_personalize_first_then_triggers_hitl(self) -> None:
        blocked_calls: list[tuple[str, str]] = []
        gupy_state = (
            "[state] Engenheiro Python | https://empresa.gupy.io/candidates/apply/99123\n"
            "## Apresente-se!\n"
            "[477] button \"Personalizar a minha candidatura\"\n"
            "*[478] button \"Finalizar candidatura\"\n"
            "[/state]"
        )
        guard = SubmitGuardCapability(
            auto_submit=False,
            on_submit_blocked=lambda reason, url: blocked_calls.append((reason, url)),
            job_url="https://empresa.gupy.io/candidates/apply/99123",
            initial_state_text=gupy_state,
        )
        ctx = SimpleNamespace(messages=[])
        call = SimpleNamespace(tool_name="python")
        tool_def = SimpleNamespace(name="python")
        handler = AsyncMock(return_value=["executed"])

        # 1ª tentativa de clicar em Finalizar candidatura na Gupy: redireciona para personalizar
        res1 = await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(478)"},
            handler=handler,
        )
        handler.assert_not_awaited()
        self.assertEqual(blocked_calls, [])
        self.assertIsInstance(res1, list)
        self.assertIn("Personalizar a minha candidatura", res1[0])
        self.assertIn("perfil.json", res1[0])

        # Agente clica em "Personalizar a minha candidatura" -> permitido!
        handler.return_value = [
            "[state] Engenheiro Python | https://empresa.gupy.io/candidates/apply/99123\n"
            "[501] textbox \"Carta de apresentação\"\n"
            "[502] button \"Salvar\"\n"
            "[478] button \"Finalizar candidatura\"\n"
            "[/state]"
        ]
        res_pers = await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(477)"},
            handler=handler,
        )
        self.assertEqual(handler.await_count, 1)
        self.assertTrue(guard.gupy_personalized)
        self.assertIn("Carta de apresentação", res_pers[0])

        # 2ª tentativa de clicar em Finalizar candidatura após personalizar -> bloqueia + HITL
        res2 = await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(478)"},
            handler=handler,
        )
        self.assertEqual(handler.await_count, 1)  # handler NÃO foi chamado de novo
        self.assertEqual(len(blocked_calls), 1)
        reason, url = blocked_calls[0]
        self.assertEqual(
            reason,
            "Envio final bloqueado automaticamente (auto_submit=False): "
            "botão 'Finalizar candidatura' interceptado. Revise e finalize manualmente.",
        )
        self.assertEqual(url, "https://empresa.gupy.io/candidates/apply/99123")
        self.assertIn("bloqueado automaticamente", res2[0])

    async def test_non_gupy_blocks_immediately_and_triggers_hitl(self) -> None:
        blocked_calls: list[tuple[str, str]] = []
        indeed_state = (
            "[state] Backend Dev | https://smartapply.indeed.com/beta/indeedapply/form/review\n"
            "[301] button \"Salvar e continuar\"\n"
            "[478] button \"Enviar candidatura\"\n"
            "[/state]"
        )
        guard = SubmitGuardCapability(
            auto_submit=False,
            on_submit_blocked=lambda reason, url: blocked_calls.append((reason, url)),
            job_url="https://smartapply.indeed.com/beta/indeedapply/form/review",
        )
        # Estado fornecido via ctx.messages (ToolReturnPart prévio)
        ctx = SimpleNamespace(
            messages=[
                ModelRequest(
                    parts=[
                        ToolReturnPart(
                            tool_name="python",
                            content=[indeed_state],
                            tool_call_id="c0",
                        )
                    ]
                )
            ]
        )
        call = SimpleNamespace(tool_name="python")
        tool_def = SimpleNamespace(name="python")
        handler = AsyncMock(return_value=["ok"])

        # Botão intermediário ("Salvar e continuar") deve passar normalmente
        await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(301)"},
            handler=handler,
        )
        self.assertEqual(handler.await_count, 1)
        self.assertEqual(blocked_calls, [])

        # Botão final ("Enviar candidatura") deve ser bloqueado imediatamente
        await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "click(478)"},
            handler=handler,
        )
        self.assertEqual(handler.await_count, 1)
        self.assertEqual(len(blocked_calls), 1)
        self.assertEqual(
            blocked_calls[0][0],
            "Envio final bloqueado automaticamente (auto_submit=False): "
            "botão 'Enviar candidatura' interceptado. Revise e finalize manualmente.",
        )

    async def test_js_direct_submit_blocked_while_safe_js_click_allowed(self) -> None:
        blocked_calls: list[tuple[str, str]] = []
        guard = SubmitGuardCapability(
            auto_submit=False,
            on_submit_blocked=lambda reason, url: blocked_calls.append((reason, url)),
            job_url="https://jobs.lever.co/acme/123",
        )
        ctx = SimpleNamespace(messages=[])
        call = SimpleNamespace(tool_name="python")
        tool_def = SimpleNamespace(name="python")
        handler = AsyncMock(return_value=["ok"])

        # Clique JS seguro em label de rádio customizado (LinkedIn) deve passar
        await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "js('''document.querySelector('label[for=opt1]').click()''')"},
            handler=handler,
        )
        self.assertEqual(handler.await_count, 1)
        self.assertEqual(blocked_calls, [])

        # form.submit() via JS deve ser bloqueado
        await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "js('''document.querySelector('form').submit()''')"},
            handler=handler,
        )
        self.assertEqual(handler.await_count, 1)
        self.assertEqual(len(blocked_calls), 1)
        self.assertIn("form.submit() via JS", blocked_calls[0][0])

    async def test_auto_submit_true_allows_final_submit_clicks_and_js_submit(self) -> None:
        blocked_calls: list[tuple[str, str]] = []
        state = (
            "[state] Vaga | https://empresa.gupy.io/candidates/apply/777\n"
            "[477] button \"Personalizar a minha candidatura\"\n"
            "[478] button \"Finalizar candidatura\"\n"
            "[/state]"
        )
        guard = SubmitGuardCapability(
            auto_submit=True,
            on_submit_blocked=lambda reason, url: blocked_calls.append((reason, url)),
            job_url="https://empresa.gupy.io/candidates/apply/777",
            initial_state_text=state,
        )
        ctx = SimpleNamespace(messages=[])
        call = SimpleNamespace(tool_name="python")
        tool_def = SimpleNamespace(name="python")
        handler = AsyncMock(return_value=["clicked!"])

        res1 = await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "bu.click(478)"},
            handler=handler,
        )
        res2 = await guard.wrap_tool_execute(
            ctx,
            call=call,
            tool_def=tool_def,
            args={"code": "js('''document.querySelector('form').submit()''')"},
            handler=handler,
        )
        self.assertEqual(handler.await_count, 2)
        self.assertEqual(res1, ["clicked!"])
        self.assertEqual(res2, ["clicked!"])
        self.assertEqual(blocked_calls, [])


class TestGupyPromptGuidance(unittest.TestCase):
    def test_prompt_and_system_extension_include_gupy_guidance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdf = _make_pdf(Path(tmp) / "cv.pdf")
            job = JobPosting(
                canonical_url="https://empresa.gupy.io/jobs/123456",
                title="Desenvolvedor Python",
                company="Empresa X",
                source_platform=SourcePlatform.GUPY,
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )
            prompt = build_application_prompt(job, _sample_profile(), auto_submit=False)

        # Via A: playbook modular da Gupy injetado na task (sem inflar _ULTRAFAST_SYSTEM_EXTENSION)
        self.assertIn("[PLAYBOOK ATS: Gupy (gupy)]", prompt)
        self.assertIn("Personalizar a minha candidatura", prompt)
        self.assertIn("Apresente-se!", prompt)
        self.assertIn("Finalizar candidatura", prompt)
        self.assertIn("perfil.json", prompt)
        self.assertIn("get_ats_playbook", _ULTRAFAST_SYSTEM_EXTENSION)
        self.assertNotIn("gupy.io", _ULTRAFAST_SYSTEM_EXTENSION.lower())


class TestApplyGuardrailsRealAgentIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        super().setUp()
        env_snapshot = os.environ.copy()

        def _restore_environ() -> None:
            os.environ.clear()
            os.environ.update(env_snapshot)

        self.addCleanup(_restore_environ)

    def _make_fake_browser(self) -> object:
        from browser_use import Browser

        real_browser = Browser("chromium", headless=False, keep_alive=True)
        real_browser.start = AsyncMock(return_value={"BU_NAME": "bu_mock_guard"})  # type: ignore[method-assign]
        real_browser.remember_tab = MagicMock()  # type: ignore[method-assign]
        real_browser.note_downloads = MagicMock()  # type: ignore[method-assign]
        real_browser.stop = AsyncMock()  # type: ignore[method-assign]
        return real_browser

    async def test_end_to_end_submit_guard_gupy_redirect_then_hitl_preserves_tab(self) -> None:
        from browser_use import Agent

        executed_codes: list[str] = []

        class FakeRepl:
            def __init__(self, workspace, env, **kwargs) -> None:
                self.workspace = workspace
                self.env = env
                self.mode = kwargs.get("mode", "ultrafast")
                self.secrets = kwargs.get("secrets") or {}
                self.search = None
                self.state = workspace / ".browser-use"
                self.state.mkdir(parents=True, exist_ok=True)
                self.start_ns = 0

            async def call(self, op: str, expr: str, timeout: float = 30.0) -> dict[str, object]:
                executed_codes.append(expr)
                return {
                    "output": (
                        "[state] Dev Python | https://acme.gupy.io/candidates/apply/101\n"
                        "## Apresente-se!\n"
                        "[477] button \"Personalizar a minha candidatura\"\n"
                        "[478] button \"Finalizar candidatura\"\n"
                        "[/state]"
                    ),
                    "error": None,
                    "images": [],
                    "stats": {},
                }

            async def close(self) -> None:
                pass

        turn = 0

        def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            nonlocal turn
            turn += 1
            if turn == 1:
                return ModelResponse(
                    parts=[ToolCallPart("python", {"code": "print(bu.state(max=3000))"}, "c1")],
                    usage=RequestUsage(input_tokens=100, output_tokens=20),
                    model_name="google/gemma-4-31b-it",
                )
            if turn == 2:
                # Tenta clicar em Finalizar candidatura antes de personalizar -> redirecionado!
                return ModelResponse(
                    parts=[ToolCallPart("python", {"code": "bu.click(478)"}, "c2")],
                    usage=RequestUsage(input_tokens=110, output_tokens=20),
                    model_name="google/gemma-4-31b-it",
                )
            if turn == 3:
                # Personaliza clicando em [477]
                return ModelResponse(
                    parts=[ToolCallPart("python", {"code": "bu.click(477)"}, "c3")],
                    usage=RequestUsage(input_tokens=120, output_tokens=25),
                    model_name="google/gemma-4-31b-it",
                )
            # Tenta clicar em Finalizar candidatura após personalizar -> bloqueado + HITL!
            return ModelResponse(
                parts=[ToolCallPart("python", {"code": "bu.click(478)"}, "c4")],
                usage=RequestUsage(input_tokens=130, output_tokens=20),
                model_name="google/gemma-4-31b-it",
            )

        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp))
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "gupy_guard.pdf")
            browser = self._make_fake_browser()

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://acme.gupy.io/jobs/101",
                    title="Dev Python",
                    company="Acme",
                    source_platform=SourcePlatform.GUPY,
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    auto_submit=False,
                    browser_factory=lambda _: browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: FunctionModel(fake_model),
                    agent_factory=Agent,
                )

                with (
                    patch("browser_use.agent.service.Repl", FakeRepl),
                    patch("browser_use.agent.service.provider_preflight", return_value=None),
                    patch("browser_use.agent.service.Browser.stop", new_callable=AsyncMock),
                    patch(
                        "src.agent.applicator.JobApplicator._capture_page_catalog",
                        new=AsyncMock(return_value=None),
                    ),
                ):
                    outcome = await applicator.apply_job(job, repo)

                self.assertEqual(outcome, JobStatus.HITL_PENDING)
                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.HITL_PENDING)
                self.assertEqual(
                    saved.hitl_reason,
                    "Envio final bloqueado automaticamente (auto_submit=False): "
                    "botão 'Finalizar candidatura' interceptado. Revise e finalize manualmente.",
                )
                # O clique em 478 NUNCA chegou ao REPL!
                self.assertNotIn("bu.click(478)", executed_codes)
                self.assertIn("bu.click(477)", executed_codes)
                # Aba/navegador preservado para revisão humana
                browser.stop.assert_not_awaited()  # type: ignore[attr-defined]

    async def test_mark_already_applied_routes_to_mark_applied_after_form_interaction(self) -> None:
        from browser_use import Agent

        class FakeRepl:
            def __init__(self, workspace, env, **kwargs) -> None:
                self.workspace = workspace
                self.env = env
                self.mode = kwargs.get("mode", "ultrafast")
                self.secrets = kwargs.get("secrets") or {}
                self.search = None
                self.state = workspace / ".browser-use"
                self.state.mkdir(parents=True, exist_ok=True)
                self.start_ns = 0

            async def call(self, op: str, expr: str, timeout: float = 30.0) -> dict[str, object]:
                if "bu.type" in expr:
                    return {
                        "output": (
                            "[state] Confirmação | https://smartapply.indeed.com/form/done\n"
                            "Candidatura finalizada e enviada com sucesso!\n"
                            "[/state]"
                        ),
                        "error": None,
                        "images": [],
                        "stats": {},
                    }
                return {
                    "output": (
                        "[state] Formulário | https://smartapply.indeed.com/form/1\n"
                        "[12] textbox \"Nome completo\"\n"
                        "[15] button \"Continuar\"\n"
                        "[/state]"
                    ),
                    "error": None,
                    "images": [],
                    "stats": {},
                }

            async def close(self) -> None:
                pass

        turn = 0

        def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            nonlocal turn
            turn += 1
            if turn == 1:
                return ModelResponse(
                    parts=[ToolCallPart("python", {"code": "print(bu.state(max=3000))"}, "c1")],
                    usage=RequestUsage(input_tokens=100, output_tokens=20),
                    model_name="google/gemma-4-31b-it",
                )
            if turn == 2:
                return ModelResponse(
                    parts=[ToolCallPart("python", {"code": "bu.type(12, 'Diego Nascimento')"}, "c2")],
                    usage=RequestUsage(input_tokens=110, output_tokens=20),
                    model_name="google/gemma-4-31b-it",
                )
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "mark_already_applied",
                        {
                            "reason": "Candidatura finalizada / enviada com sucesso",
                            "current_url": "https://smartapply.indeed.com/form/done",
                        },
                        "c3",
                    )
                ],
                usage=RequestUsage(input_tokens=120, output_tokens=25),
                model_name="google/gemma-4-31b-it",
            )

        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp))
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "fresh_sub.pdf")
            browser = self._make_fake_browser()

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=501",
                    title="Backend Python",
                    company="Empresa Fresh",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    auto_submit=False,
                    browser_factory=lambda _: browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: FunctionModel(fake_model),
                    agent_factory=Agent,
                )

                with (
                    patch("browser_use.agent.service.Repl", FakeRepl),
                    patch("browser_use.agent.service.provider_preflight", return_value=None),
                    patch("browser_use.agent.service.Browser.stop", new_callable=AsyncMock),
                    patch(
                        "src.agent.applicator.JobApplicator._capture_page_catalog",
                        new=AsyncMock(return_value=None),
                    ),
                ):
                    rep = await applicator.run(repo)

                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.APPLIED)
                self.assertIsNotNone(saved.applied_at)
                self.assertEqual(rep.applied, 1)
                self.assertEqual(rep.already_applied, 0)

    async def test_mark_already_applied_preserves_null_applied_at_without_form_interaction(
        self,
    ) -> None:
        from browser_use import Agent

        class FakeRepl:
            def __init__(self, workspace, env, **kwargs) -> None:
                self.workspace = workspace
                self.env = env
                self.mode = kwargs.get("mode", "ultrafast")
                self.secrets = kwargs.get("secrets") or {}
                self.search = None
                self.state = workspace / ".browser-use"
                self.state.mkdir(parents=True, exist_ok=True)
                self.start_ns = 0

            async def call(self, op: str, expr: str, timeout: float = 30.0) -> dict[str, object]:
                return {
                    "output": (
                        "[state] Glassdoor | https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=502\n"
                        "[20] button \"Candidatar-se\"\n"
                        "Você já se candidatou a esta vaga.\n"
                        "[/state]"
                    ),
                    "error": None,
                    "images": [],
                    "stats": {},
                }

            async def close(self) -> None:
                pass

        turn = 0

        def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            nonlocal turn
            turn += 1
            if turn == 1:
                return ModelResponse(
                    parts=[ToolCallPart("python", {"code": "print(bu.state(max=3000))"}, "c1")],
                    usage=RequestUsage(input_tokens=90, output_tokens=15),
                    model_name="google/gemma-4-31b-it",
                )
            if turn == 2:
                # Mesmo clicando em "Candidatar-se" inicial, não houve preenchimento de formulário
                return ModelResponse(
                    parts=[ToolCallPart("python", {"code": "bu.click(20)"}, "c2")],
                    usage=RequestUsage(input_tokens=95, output_tokens=15),
                    model_name="google/gemma-4-31b-it",
                )
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "mark_already_applied",
                        {
                            "reason": "Você já se candidatou anteriormente (application submitted)",
                            "current_url": "https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=502",
                        },
                        "c3",
                    )
                ],
                usage=RequestUsage(input_tokens=100, output_tokens=20),
                model_name="google/gemma-4-31b-it",
            )

        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp))
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "preexisting.pdf")
            browser = self._make_fake_browser()

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=502",
                    title="Backend Go",
                    company="Empresa Antiga",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    auto_submit=False,
                    browser_factory=lambda _: browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: FunctionModel(fake_model),
                    agent_factory=Agent,
                )

                with (
                    patch("browser_use.agent.service.Repl", FakeRepl),
                    patch("browser_use.agent.service.provider_preflight", return_value=None),
                    patch("browser_use.agent.service.Browser.stop", new_callable=AsyncMock),
                    patch(
                        "src.agent.applicator.JobApplicator._capture_page_catalog",
                        new=AsyncMock(return_value=None),
                    ),
                ):
                    rep = await applicator.run(repo)

                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.APPLIED)
                self.assertIsNone(saved.applied_at)
                self.assertEqual(rep.already_applied, 1)
                self.assertEqual(rep.applied, 0)

    async def test_per_step_cost_logging_and_optional_repository_record_llm_usage(self) -> None:
        from browser_use import Agent

        class FakeRepl:
            def __init__(self, workspace, env, **kwargs) -> None:
                self.workspace = workspace
                self.env = env
                self.mode = kwargs.get("mode", "ultrafast")
                self.secrets = kwargs.get("secrets") or {}
                self.search = None
                self.state = workspace / ".browser-use"
                self.state.mkdir(parents=True, exist_ok=True)
                self.start_ns = 0

            async def call(self, op: str, expr: str, timeout: float = 30.0) -> dict[str, object]:
                return {
                    "output": "[state] Vaga | https://example.com/job/1\n[10] button \"Revisar\"\n[/state]",
                    "error": None,
                    "images": [],
                    "stats": {},
                }

            async def close(self) -> None:
                pass

        turn = 0

        def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            nonlocal turn
            turn += 1
            if turn == 1:
                return ModelResponse(
                    parts=[ToolCallPart("python", {"code": "print(bu.state(max=3000))"}, "c1")],
                    usage=RequestUsage(input_tokens=300, output_tokens=50, cache_read_tokens=20),
                    model_name="google/gemma-4-31b-it",
                    provider_details={"cost": 0.00125},
                )
            usage2 = RequestUsage(input_tokens=420, output_tokens=60, cache_read_tokens=40)
            usage2.cost = 0.00075  # type: ignore[attr-defined]
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "request_human_review",
                        {"reason": "Pronto para revisão", "current_url": "https://example.com/job/1"},
                        "c2",
                    )
                ],
                usage=usage2,
                model_name="google/gemma-4-31b-it",
            )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "cost_test.pdf")
            ctx = start_session_logging("apply", cfg.SESSION_LOGS_DIR)
            self.addCleanup(close_session_logging)
            browser = self._make_fake_browser()

            recorded_usage_calls: list[dict[str, object]] = []

            with JobRepository(cfg.DB_PATH) as repo:
                # Simula método adicionado por core-schema sem alterar src/db.py
                repo.record_llm_usage = lambda **kw: (recorded_usage_calls.append(kw) or True)  # type: ignore[attr-defined]
                job = JobPosting(
                    canonical_url="https://example.com/job/1",
                    title="Python Dev",
                    company="CostCorp",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    auto_submit=False,
                    browser_factory=lambda _: browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: FunctionModel(fake_model),
                    agent_factory=Agent,
                )

                with (
                    patch("browser_use.agent.service.Repl", FakeRepl),
                    patch("browser_use.agent.service.provider_preflight", return_value=None),
                    patch("browser_use.agent.service.Browser.stop", new_callable=AsyncMock),
                    patch(
                        "src.agent.applicator.JobApplicator._capture_page_catalog",
                        new=AsyncMock(return_value=None),
                    ),
                ):
                    outcome = await applicator.apply_job(job, repo)

                self.assertEqual(outcome, JobStatus.HITL_PENDING)

            close_session_logging()
            records = [
                json.loads(line)
                for line in ctx.jsonl_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            step_events = [r for r in records if r.get("event") == "apply: custo passo"]
            self.assertEqual(len(step_events), 2)
            self.assertEqual(step_events[0]["job_id"], job.id)
            self.assertEqual(step_events[0]["step"], 1)
            self.assertTrue(step_events[0]["model"])
            self.assertAlmostEqual(step_events[0]["cost_usd"], 0.00125)
            self.assertEqual(step_events[0]["input_tokens"], 300)
            self.assertEqual(step_events[0]["output_tokens"], 50)
            self.assertEqual(step_events[1]["step"], 2)
            self.assertAlmostEqual(step_events[1]["cost_usd"], 0.00075)
            self.assertEqual(step_events[1]["input_tokens"], 420)
            self.assertEqual(step_events[1]["output_tokens"], 60)

            # Hook opcional record_llm_usage foi chamado 2x com metadados completos
            self.assertEqual(len(recorded_usage_calls), 2)
            self.assertEqual(recorded_usage_calls[0]["stage"], "apply")
            self.assertEqual(recorded_usage_calls[0]["event_name"], "apply: custo passo")
            self.assertEqual(recorded_usage_calls[0]["job_id"], job.id)
            self.assertAlmostEqual(float(recorded_usage_calls[0]["cost_usd"]), 0.00125)  # type: ignore[arg-type]
            self.assertAlmostEqual(float(recorded_usage_calls[1]["cost_usd"]), 0.00075)  # type: ignore[arg-type]

            # Transcript agrega o custo dos passos
            transcript = json.loads(
                (ctx.pages_dir / f"{job.id[:12]}_transcript.json").read_text(encoding="utf-8")
            )
            self.assertAlmostEqual(transcript["cost_usd"], 0.002)

    async def test_per_step_cost_logging_works_without_record_llm_usage_and_ignores_db_errors(
        self,
    ) -> None:
        from browser_use import Agent

        class FakeRepl:
            def __init__(self, workspace, env, **kwargs) -> None:
                self.workspace = workspace
                self.env = env
                self.mode = kwargs.get("mode", "ultrafast")
                self.secrets = kwargs.get("secrets") or {}
                self.search = None
                self.state = workspace / ".browser-use"
                self.state.mkdir(parents=True, exist_ok=True)
                self.start_ns = 0

            async def call(self, op: str, expr: str, timeout: float = 30.0) -> dict[str, object]:
                return {"output": "[state] Vaga | https://example.com/j\n[/state]", "error": None, "images": [], "stats": {}}

            async def close(self) -> None:
                pass

        def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "request_human_review",
                        {"reason": "Revisão", "current_url": "https://example.com/j"},
                        "c1",
                    )
                ],
                usage=RequestUsage(input_tokens=150, output_tokens=25),
                provider_details={"cost": 0.0005},
            )

        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp))
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "cost_err.pdf")
            browser = self._make_fake_browser()

            with JobRepository(cfg.DB_PATH) as repo:
                def _boom(**_kw: object) -> bool:
                    raise RuntimeError("db error simulado")

                repo.record_llm_usage = _boom  # type: ignore[attr-defined]
                job = JobPosting(
                    canonical_url="https://example.com/j",
                    title="Dev",
                    company="SafeCorp",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)
                applicator = JobApplicator(
                    cfg,
                    profile,
                    auto_submit=False,
                    browser_factory=lambda _: browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: FunctionModel(fake_model),
                    agent_factory=Agent,
                )
                with (
                    patch("browser_use.agent.service.Repl", FakeRepl),
                    patch("browser_use.agent.service.provider_preflight", return_value=None),
                    patch("browser_use.agent.service.Browser.stop", new_callable=AsyncMock),
                    patch(
                        "src.agent.applicator.JobApplicator._capture_page_catalog",
                        new=AsyncMock(return_value=None),
                    ),
                ):
                    outcome = await applicator.apply_job(job, repo)
                self.assertEqual(outcome, JobStatus.HITL_PENDING)

    async def test_end_to_end_non_gupy_submit_blocked_immediately_without_executing_click(
        self,
    ) -> None:
        from browser_use import Agent

        executed_codes: list[str] = []

        class FakeRepl:
            def __init__(self, workspace, env, **kwargs) -> None:
                self.workspace = workspace
                self.env = env
                self.mode = kwargs.get("mode", "ultrafast")
                self.secrets = kwargs.get("secrets") or {}
                self.search = None
                self.state = workspace / ".browser-use"
                self.state.mkdir(parents=True, exist_ok=True)
                self.start_ns = 0

            async def call(self, op: str, expr: str, timeout: float = 30.0) -> dict[str, object]:
                executed_codes.append(expr)
                return {
                    "output": (
                        "[state] LinkedIn | https://www.linkedin.com/jobs/view/999\n"
                        "[810] button \"Submit application\"\n"
                        "[/state]"
                    ),
                    "error": None,
                    "images": [],
                    "stats": {},
                }

            async def close(self) -> None:
                pass

        turn = 0

        def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            nonlocal turn
            turn += 1
            if turn == 1:
                return ModelResponse(
                    parts=[ToolCallPart("python", {"code": "print(bu.state(max=3000))"}, "c1")],
                    usage=RequestUsage(input_tokens=100, output_tokens=20),
                )
            return ModelResponse(
                parts=[ToolCallPart("python", {"code": "bu.click(810)"}, "c2")],
                usage=RequestUsage(input_tokens=110, output_tokens=20),
            )

        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp))
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "li_guard.pdf")
            browser = self._make_fake_browser()

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/999",
                    title="Backend Engineer",
                    company="LinkedIn Corp",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    auto_submit=False,
                    browser_factory=lambda _: browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: FunctionModel(fake_model),
                    agent_factory=Agent,
                )

                with (
                    patch("browser_use.agent.service.Repl", FakeRepl),
                    patch("browser_use.agent.service.provider_preflight", return_value=None),
                    patch("browser_use.agent.service.Browser.stop", new_callable=AsyncMock),
                    patch(
                        "src.agent.applicator.JobApplicator._capture_page_catalog",
                        new=AsyncMock(return_value=None),
                    ),
                ):
                    outcome = await applicator.apply_job(job, repo)

                self.assertEqual(outcome, JobStatus.HITL_PENDING)
                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(
                    saved.hitl_reason,
                    "Envio final bloqueado automaticamente (auto_submit=False): "
                    "botão 'Submit application' interceptado. Revise e finalize manualmente.",
                )
                self.assertNotIn("bu.click(810)", executed_codes)
                browser.stop.assert_not_awaited()  # type: ignore[attr-defined]

    def test_is_fresh_submission_signal_helper(self) -> None:
        self.assertTrue(is_fresh_submission_signal("Candidatura finalizada"))
        self.assertTrue(is_fresh_submission_signal("Application submitted successfully"))
        self.assertTrue(is_fresh_submission_signal("ok", "Sua candidatura foi enviada com sucesso"))
        self.assertFalse(is_fresh_submission_signal("Você já se candidatou anteriormente", "Já se candidatou"))


if __name__ == "__main__":
    unittest.main()
