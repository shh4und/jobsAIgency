"""Executor de candidaturas autônomas via ``browser-use`` 1.x com controle HITL."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

os.environ.setdefault("BROWSER_USE_SETUP_LOGGING", "false")

from src.config import CandidateProfile, JobPosting, JobStatus, Settings, load_candidate_profile
from src.db import JobRepository

if TYPE_CHECKING:
    from browser_use import Browser, ChatOpenAI

logger = logging.getLogger(__name__)

_DEFAULT_MAX_STEPS = 35
_INTERACTIVE_BLOCKER_HINTS: tuple[str, ...] = (
    "captcha",
    "cloudflare",
    "turnstile",
    "recaptcha",
    "hcaptcha",
    "anti-bot",
    "antibot",
    "verify you are human",
    "verify human",
    "somente humanos",
    "verificação humana",
    "login",
    "autentic",
    "sign in",
    "log in",
    "sessão expirada",
    "session expired",
    "challenge",
    "bloqueio",
)


def is_interactive_blocker_reason(reason: str) -> bool:
    """Identifica bloqueios temporários (CAPTCHA/Cloudflare/login) que podem ser resolvidos ao vivo."""
    lowered = (reason or "").casefold()
    return any(hint in lowered for hint in _INTERACTIVE_BLOCKER_HINTS)


def _prompt_terminal_human_resolution(job: JobPosting, reason: str, current_url: str) -> bool:
    """Pausa em terminal interativo para o usuário resolver CAPTCHA/login no Chromium aberto."""
    print(
        "\n"
        + "=" * 72
        + f"\n[HITL INTERATIVO] Vaga: {job.title or job.id} ({job.company or 'Empresa não informada'})"
        + f"\nMotivo: {reason}"
        + f"\nURL: {current_url}"
        + "\nResolva o CAPTCHA / login na janela aberta do Chromium."
        + "\nPressione [Enter] para o agente continuar ou digite 'h' + [Enter] para parar em HITL_PENDING: ",
        end="",
        file=sys.stderr,
        flush=True,
    )
    try:
        answer = input().strip().casefold()
    except EOFError:
        return False
    return answer not in {"h", "hitl", "p", "parar", "skip", "sair", "q", "quit", "n", "nao", "não"}


class ApplicationError(RuntimeError):
    """Erro operacional ou de pré-condição ao executar candidatura."""


@dataclass(slots=True)
class ApplicationReport:
    jobs_ready: int = 0
    applied: int = 0
    hitl_pending: int = 0
    expired: int = 0
    jobs_failed: int = 0
    dry_run_count: int = 0
    skipped_daily_limit: int = 0
    daily_limit_reached: bool = False
    applied_today_start: int = 0
    dry_run_plans: list[dict[str, Any]] = field(default_factory=list)
    duration_s: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_application_prompt(
    job: JobPosting,
    profile: CandidateProfile,
    *,
    auto_submit: bool = False,
) -> str:
    """Monta a instrução completa da candidatura com ``perfil.json`` v2 e PDF absoluto."""
    if job.pdf_path is None:
        raise ApplicationError(f"vaga {job.id} sem pdf_path definido")

    abs_pdf = str(job.pdf_path.expanduser().resolve())
    profile_payload = profile.model_dump(mode="json")
    profile_json = json.dumps(profile_payload, ensure_ascii=False, indent=2)

    submit_rule = (
        "Como `auto_submit=True` está ativo, se você preencheu todo o formulário com "
        "dados verificados do perfil e não há nenhuma pendência ou restrição, você pode "
        "clicar no botão final de envio/submissão e encerrar com `finish`."
        if auto_submit
        else "Como `auto_submit=False` (modo padrão seguro), ao alcançar a tela final de "
        "revisão ou antes de clicar no botão definitivo de envio/submissão da candidatura, "
        "NÃO envie: acione OBRIGATORIAMENTE `request_human_review(reason, current_url)`."
    )

    return (
        f"Objetivo: preencher a candidatura da vaga abaixo usando exclusivamente os dados "
        f"verídicos do candidato.\n\n"
        f"VAGA:\n"
        f"- ID: {job.id}\n"
        f"- Título: {job.title or '(não informado)'}\n"
        f"- Empresa: {job.company or '(não informada)'}\n"
        f"- Plataforma: {job.source_platform.value}\n"
        f"- URL de candidatura: {job.canonical_url}\n"
        f"- Caminho absoluto do currículo PDF adaptado (para upload): {abs_pdf}\n\n"
        f"REGRAS OBRIGATÓRIAS DE SEGURANÇA E HUMAN-IN-THE-LOOP (HITL):\n"
        f"1. Nunca invente experiências, datas, salários, tecnologias ou respostas que não "
        f"estejam no perfil.\n"
        f"2. Respeite integralmente `strict_constraints` (especialmente `never_claim_skills`, "
        f"`forbidden_actions`, `fixed_answers` e `require_human_review_for`).\n"
        f"3. Acione OBRIGATORIAMENTE a action `request_human_review(reason, current_url)` e "
        f"pare imediatamente sempre que encontrar qualquer uma destas situações:\n"
        f"   (a) {submit_rule}\n"
        f"   (b) CAPTCHA, desafio anti-bot ('verify you are human', Turnstile, reCAPTCHA) "
        f"ou tela de login/autenticação expirada ou ausente.\n"
        f"   (c) Testes técnicos, desafios de código, testes lógicos ou questionários "
        f"comportamentais/psicométricos.\n"
        f"   (d) Perguntas dissertativas abertas ou perguntas eliminatórias sem resposta "
        f"direta no `perfil.json`.\n"
        f"4. Se a página informar explicitamente que a vaga foi encerrada, expirada ou "
        f"não aceita mais candidaturas (e NÃO for CAPTCHA/Cloudflare/login), acione "
        f"`mark_job_expired(reason, current_url)`.\n\n"
        f"PASSO A PASSO (REPL Python / browser-harness):\n"
        f"- Os helpers já estão pré-importados no REPL: NUNCA execute `import browser_harness`, "
        f"`from browser_harness import ...` nem `goto(...)`.\n"
        f"- Para strings JS em `js(...)` ou `cdp(...)`, use aspas triplas `'''...'''` para não "
        f"causar `SyntaxError` com aspas aninhadas.\n"
        f"1. Abra a vaga com `new_tab({json.dumps(job.canonical_url)})`, seguido de `wait_for_load()` e `page_info()`.\n"
        f"2. Localize o fluxo de candidatura (ex.: 'Candidatar-se', 'Apply', 'Easy Apply') usando "
        f"`cdp('Accessibility.getFullAXTree')['nodes']`, `click_at_xy(x, y)` ou `js(...)`.\n"
        f"3. Preencha os campos com `fill_input(selector, text)` / `type_text(text)` usando apenas os "
        f"dados abaixo e faça upload do PDF com `upload_file(selector, {json.dumps(abs_pdf)})`.\n"
        f"4. Aplique as regras de HITL acima antes de qualquer envio final.\n\n"
        f"PERFIL DO CANDIDATO (data/perfil.json v2):\n"
        f"```json\n{profile_json}\n```"
    )


def _validate_pdf_file(pdf_path: Path | None) -> Path:
    if pdf_path is None:
        raise ApplicationError("vaga sem pdf_path registrado")
    resolved = pdf_path.expanduser().resolve()
    if not resolved.is_file():
        raise ApplicationError(f"PDF não encontrado em disco: {resolved}")
    if resolved.stat().st_size <= 0:
        raise ApplicationError(f"PDF vazio (0 bytes): {resolved}")
    return resolved


def _create_chromium_browser(settings: Settings) -> Browser:
    """Instancia ``browser_use.Browser`` para Chromium nativo persistente.

    Nota: no ``browser-use`` 1.x, ``BrowserProfile``, ``args`` e
    ``ignore_default_args`` foram removidos de ``Browser(...)``; o modo
    ``'chromium'`` já inicia o binário nativamente via CDP sem ``--enable-automation``.
    """
    from browser_use import Browser

    exec_path = settings.CHROMIUM_EXECUTABLE_PATH
    executable = str(exec_path) if exec_path and exec_path.exists() else None
    return Browser(
        "chromium",
        executable_path=executable,
        user_data_dir=settings.CHROMIUM_USER_DATA_DIR,
        headless=False,
        keep_alive=True,
    )


def _create_openrouter_llm(settings: Settings) -> ChatOpenAI:
    """Wrapper LLM compatível com OpenRouter para ``browser-use`` 1.x."""
    from browser_use import ChatOpenAI

    return ChatOpenAI(
        model=settings.BROWSER_AGENT_MODEL,
        base_url=settings.OPENROUTER_BASE_URL,
        api_key=settings.OPENROUTER_API_KEY.get_secret_value(),
    )


class JobApplicator:
    """Orquestra candidaturas para vagas ``CV_READY`` com limite diário e HITL."""

    def __init__(
        self,
        settings: Settings,
        profile: CandidateProfile | None = None,
        *,
        dry_run: bool = False,
        auto_submit: bool = False,
        interactive: bool = False,
        max_steps: int = _DEFAULT_MAX_STEPS,
        browser_factory: Callable[[Settings], Browser] | None = None,
        llm_factory: Callable[[Settings], Any] | None = None,
        agent_factory: Callable[..., Any] | None = None,
        human_pause_handler: Callable[[JobPosting, str, str], bool] | None = None,
    ) -> None:
        self._settings = settings
        self._profile = profile or load_candidate_profile(settings.PROFILE_PATH)
        self._dry_run = dry_run
        self._auto_submit = auto_submit
        self._interactive = interactive
        self._max_steps = max_steps
        self._browser_factory = browser_factory or _create_chromium_browser
        self._llm_factory = llm_factory or _create_openrouter_llm
        self._agent_factory = agent_factory
        self._human_pause_handler = human_pause_handler

    async def apply_job(
        self,
        job: JobPosting,
        repository: JobRepository,
        *,
        browser: Any = None,
        browser_provider: Callable[[], Any] | None = None,
    ) -> JobStatus:
        """Executa (ou simula em ``dry_run``) a candidatura de uma vaga ``CV_READY``."""
        validated_pdf = _validate_pdf_file(job.pdf_path)
        job_with_abs_pdf = job.model_copy(update={"pdf_path": validated_pdf})
        prompt = build_application_prompt(
            job_with_abs_pdf,
            self._profile,
            auto_submit=self._auto_submit,
        )

        if self._dry_run:
            logger.info(
                "dry-run: plano de candidatura pronto (sem navegador ou chamada LLM)",
                extra={
                    "job_id": job.id,
                    "title": job.title,
                    "company": job.company,
                    "canonical_url": job.canonical_url,
                    "pdf_path": str(validated_pdf),
                    "pdf_bytes": validated_pdf.stat().st_size,
                    "auto_submit": self._auto_submit,
                    "prompt_chars": len(prompt),
                },
            )
            return job.status

        from browser_use import ActionResult, Agent, Tools

        owns_browser = browser is None and browser_provider is None
        if browser is None:
            browser = (
                browser_provider()
                if browser_provider is not None
                else self._browser_factory(self._settings)
            )
        llm = self._llm_factory(self._settings)
        tools = Tools()
        main_loop = asyncio.get_running_loop()

        hitl_state: dict[str, Any] = {
            "triggered": False,
            "reason": None,
            "current_url": None,
        }
        expired_state: dict[str, Any] = {
            "triggered": False,
            "reason": None,
        }
        agent_task: asyncio.Task[Any] | None = None

        @tools.action(
            "Marca a vaga como EXPIRED no SQLite quando a página informar explicitamente "
            "que a vaga expirou ou foi encerrada (nunca usar em CAPTCHA/Cloudflare/login)."
        )
        def mark_job_expired(reason: str, current_url: str) -> Any:
            expired_state["triggered"] = True
            expired_state["reason"] = reason

            def _mark_expired_and_cancel_on_main_loop() -> None:
                repository.update_status(
                    job.id,
                    JobStatus.EXPIRED,
                    error=f"expired: {reason}"[:500],
                )
                if agent_task is not None and not agent_task.done():
                    agent_task.cancel()

            main_loop.call_soon_threadsafe(_mark_expired_and_cancel_on_main_loop)
            logger.info(
                "vaga encerrada/expirada detectada durante candidatura",
                extra={"job_id": job.id, "title": job.title, "reason": reason, "current_url": current_url},
            )
            return ActionResult(
                extracted_content=f"Vaga marcada como EXPIRED ({reason})."
            )

        @tools.action(
            "Aciona revisão humana obrigatória (HITL), registra HITL_PENDING no SQLite "
            "e encerra o agente mantendo o navegador aberto para intervenção manual."
        )
        def request_human_review(reason: str, current_url: str) -> Any:
            if (
                self._interactive or self._human_pause_handler is not None
            ) and is_interactive_blocker_reason(reason):
                pause_fn = self._human_pause_handler or _prompt_terminal_human_resolution
                logger.warning(
                    "bloqueio interativo detectado; aguardando confirmação humana",
                    extra={
                        "job_id": job.id,
                        "title": job.title,
                        "reason": reason,
                        "current_url": current_url,
                    },
                )
                resolved = bool(pause_fn(job, reason, current_url))

                if resolved:
                    logger.info(
                        "usuário confirmou resolução manual de CAPTCHA/login; retomando agente",
                        extra={"job_id": job.id, "title": job.title, "current_url": current_url},
                    )
                    return ActionResult(
                        extracted_content=(
                            "O usuário confirmou que resolveu o CAPTCHA/login manualmente no navegador. "
                            "Inspecione ou recarregue a página atual e continue o preenchimento da "
                            "candidatura normalmente."
                        )
                    )

            hitl_state["triggered"] = True
            hitl_state["reason"] = reason
            hitl_state["current_url"] = current_url

            def _persist_and_cancel_on_main_loop() -> None:
                # pydantic_ai/browser-use pode executar tools síncronas em thread separada;
                # sqlite3.Connection pertence à thread do event loop principal.
                repository.mark_hitl_pending(job.id, reason, current_url)
                if agent_task is not None and not agent_task.done():
                    agent_task.cancel()

            main_loop.call_soon_threadsafe(_persist_and_cancel_on_main_loop)
            logger.warning(
                "HITL acionado pelo agente de candidatura",
                extra={
                    "job_id": job.id,
                    "title": job.title,
                    "reason": reason,
                    "current_url": current_url,
                },
            )
            return ActionResult(
                extracted_content=(
                    f"HITL_PENDING gravado para {current_url}. "
                    "Agente encerrado para revisão manual."
                )
            )

        if self._agent_factory is not None:
            agent = self._agent_factory(
                task=prompt,
                llm=llm,
                browser=browser,
                tools=tools,
                judge=False,
            )
        else:
            agent = Agent(
                task=prompt,
                llm=llm,
                browser=browser,
                tools=tools,
                judge=False,
            )

        result: Any = None
        agent_task = asyncio.create_task(agent.run(max_steps=self._max_steps))
        try:
            result = await agent_task
        except asyncio.CancelledError:
            if not hitl_state["triggered"] and not expired_state["triggered"]:
                if owns_browser:
                    await self._safe_stop_browser(browser)
                raise

        if expired_state["triggered"]:
            repository.update_status(
                job.id,
                JobStatus.EXPIRED,
                error=f"expired: {expired_state['reason'] or 'Vaga encerrada'}"[:500],
            )
            if owns_browser:
                await self._safe_stop_browser(browser)
            return JobStatus.EXPIRED

        if hitl_state["triggered"]:
            # Garante persistência mesmo em mocks/factories customizados.
            repository.mark_hitl_pending(
                job.id,
                str(hitl_state["reason"] or "Revisão humana solicitada"),
                str(hitl_state["current_url"] or job.canonical_url),
            )
            return JobStatus.HITL_PENDING

        err_msg = self._extract_agent_error(result)
        agent_status = getattr(result, "status", None)
        if result is None or err_msg or agent_status in {"error", "timeout"}:
            if owns_browser:
                await self._safe_stop_browser(browser)
            raise ApplicationError(
                err_msg or f"agente encerrou com falha (status={agent_status})"
            )

        if self._auto_submit and self._is_agent_completed(result):
            repository.mark_applied(job.id)
            if owns_browser:
                await self._safe_stop_browser(browser)
            logger.info(
                "candidatura enviada e marcada como APPLIED",
                extra={"job_id": job.id, "title": job.title, "company": job.company},
            )
            return JobStatus.APPLIED

        if not self._auto_submit:
            # Trava defensiva: sem auto_submit e sem erro do agente, exige revisão manual.
            reason = "Execução encerrada sem envio automático (auto_submit=False); revise manualmente."
            repository.mark_hitl_pending(job.id, reason, job.canonical_url)
            return JobStatus.HITL_PENDING

        if owns_browser:
            await self._safe_stop_browser(browser)
        raise ApplicationError("agente encerrou sem concluir a candidatura")

    @staticmethod
    def _is_agent_completed(result: Any) -> bool:
        if result is None:
            return False
        if hasattr(result, "is_done"):
            done = bool(result.is_done())
            if not done:
                return False
            if hasattr(result, "is_successful"):
                return result.is_successful() is not False
            return True
        return getattr(result, "status", None) == "completed"

    @staticmethod
    def _extract_agent_error(result: Any) -> str | None:
        if result is None:
            return None
        if hasattr(result, "errors"):
            errs = result.errors()
            if errs:
                return "; ".join(str(e) for e in errs)
        return getattr(result, "error", None)

    @staticmethod
    async def _safe_stop_browser(browser: Any) -> None:
        stop_fn = getattr(browser, "stop", None)
        if callable(stop_fn):
            try:
                res = stop_fn()
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                logger.debug("falha não-crítica ao encerrar browser", exc_info=True)

    async def run(
        self,
        repository: JobRepository,
        *,
        max_jobs: int | None = None,
        job_id: str | None = None,
        retry_hitl: bool = False,
        retry_errors: bool = False,
    ) -> ApplicationReport:
        started = time.perf_counter()
        report = ApplicationReport(applied_today_start=repository.count_applied_today())
        jobs = repository.list_ready_to_apply(
            limit=max_jobs,
            job_id=job_id,
            include_hitl=retry_hitl,
            include_errors=retry_errors,
        )
        report.jobs_ready = len(jobs)
        if not jobs:
            logger.info("nenhuma vaga CV_READY elegível para candidatura")
            report.duration_s = round(time.perf_counter() - started, 3)
            return report

        shared_browser: Any = None

        def _get_shared_browser() -> Any:
            nonlocal shared_browser
            if shared_browser is None:
                shared_browser = self._browser_factory(self._settings)
            return shared_browser

        try:
            for idx, job in enumerate(jobs):
                applied_today = repository.count_applied_today()
                if applied_today >= self._settings.MAX_DAILY_APPLICATIONS:
                    report.daily_limit_reached = True
                    report.skipped_daily_limit = len(jobs) - idx
                    logger.warning(
                        "limite diário de candidaturas atingido; interrompendo fila",
                        extra={
                            "applied_today": applied_today,
                            "max_daily_applications": self._settings.MAX_DAILY_APPLICATIONS,
                            "remaining_jobs": report.skipped_daily_limit,
                        },
                    )
                    break

                try:
                    outcome = await self.apply_job(
                        job,
                        repository,
                        browser_provider=None if self._dry_run else _get_shared_browser,
                    )
                except Exception as exc:
                    report.jobs_failed += 1
                    repository.update_status(
                        job.id, JobStatus.ERROR, error=f"apply: {exc}"[:500]
                    )
                    logger.error(
                        "falha ao executar candidatura",
                        extra={"job_id": job.id, "title": job.title, "error": str(exc)[:300]},
                    )
                    continue

                if self._dry_run:
                    report.dry_run_count += 1
                    abs_pdf = str(job.pdf_path.expanduser().resolve()) if job.pdf_path else None
                    prompt = build_application_prompt(
                        job.model_copy(update={"pdf_path": Path(abs_pdf)}) if abs_pdf else job,
                        self._profile,
                        auto_submit=self._auto_submit,
                    )
                    report.dry_run_plans.append(
                        {
                            "job_id": job.id,
                            "title": job.title,
                            "company": job.company,
                            "canonical_url": job.canonical_url,
                            "pdf_path": abs_pdf,
                            "auto_submit": self._auto_submit,
                            "prompt": prompt,
                        }
                    )
                elif outcome == JobStatus.APPLIED:
                    report.applied += 1
                elif outcome == JobStatus.HITL_PENDING:
                    report.hitl_pending += 1
                elif outcome == JobStatus.EXPIRED:
                    report.expired += 1
        finally:
            if shared_browser is not None and report.hitl_pending == 0:
                await self._safe_stop_browser(shared_browser)

        report.duration_s = round(time.perf_counter() - started, 3)
        return report


async def apply_for_ready_jobs(
    *,
    settings: Settings,
    repository: JobRepository,
    profile: CandidateProfile | None = None,
    max_jobs: int | None = None,
    job_id: str | None = None,
    dry_run: bool = False,
    auto_submit: bool = False,
    interactive: bool = False,
    retry_hitl: bool = False,
    retry_errors: bool = False,
) -> ApplicationReport:
    """Entry-point funcional da Fase 3."""
    applicator = JobApplicator(
        settings,
        profile,
        dry_run=dry_run,
        auto_submit=auto_submit,
        interactive=interactive,
    )
    return await applicator.run(
        repository,
        max_jobs=max_jobs,
        job_id=job_id,
        retry_hitl=retry_hitl,
        retry_errors=retry_errors,
    )
