"""Executor de candidaturas autônomas via ``browser-use`` 1.x com controle HITL."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import os
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

os.environ.setdefault("BROWSER_USE_SETUP_LOGGING", "false")

from src.config import CandidateProfile, JobPosting, JobStatus, Settings, load_candidate_profile
from src.db import JobRepository
from src.logging_utils import (
    attach_session_file_handler,
    get_active_session,
    save_session_artifact,
)

if TYPE_CHECKING:
    from browser_use import Browser, ChatOpenAI

logger = logging.getLogger(__name__)

_DEFAULT_MAX_STEPS = 35
_DEFAULT_GUARD_MIN_CONFIDENCE = 0.70
_BROWSER_GUARD_OPTIONS: dict[str, str] = {
    "job_open": (
        "Active job listing page with an available Apply / Candidatar-se / "
        "Candidatura rápida button, or company career page ready to start applying."
    ),
    "already_applied": (
        "Page explicitly shows the candidate already applied to this job "
        "('Você se candidatou', 'Você já se candidatou', 'Candidatou-se', "
        "'Já se candidatou', 'Already applied', 'Application submitted')."
    ),
    "expired": (
        "Job posting is explicitly closed, expired, removed, or no longer accepting "
        "applications ('Vaga encerrada', 'Esta vaga expirou', 'No longer accepting "
        "applications', 'Job not found'), and is NOT a CAPTCHA, login wall, or "
        "already-applied notice."
    ),
    "captcha_cloudflare": (
        "Page is blocked by an anti-bot challenge, CAPTCHA, Cloudflare Turnstile, "
        "reCAPTCHA, hCaptcha, or 'Verify you are human' / 'Um momento...' verification."
    ),
    "login_required": (
        "Page requires signing in / authentication / creating an account before "
        "viewing or applying ('Sign in', 'Entrar', 'Fazer login', 'Log in', "
        "expired session)."
    ),
    "form_in_progress": (
        "An active job application form with input fields, file upload, or "
        "multi-step questions is currently visible and ready to fill."
    ),
    "final_review": (
        "Application form is already filled and on the final review or submit "
        "confirmation step."
    ),
}
_BROWSER_GUARD_QUERY = (
    "Classify the current browser page state for this job application URL before "
    "the browser automation agent acts."
)
_GUARD_PROBE_JS = r"""(() => {
  const bodyText = (document.body && document.body.innerText) ? document.body.innerText : '';
  return JSON.stringify({
    url: location.href || '',
    title: document.title || '',
    ready: document.readyState || '',
    text: bodyText.replace(/\s+/g, ' ').trim().slice(0, 3500)
  });
})()"""
_PAGE_CATALOG_JS = r"""(() => {
  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  const findLabel = (el) => {
    try {
      if (el.labels && el.labels.length > 0) {
        return clean(Array.from(el.labels).map((l) => l.innerText || l.textContent).join(' ')).slice(0, 140);
      }
    } catch (_) {}
    const fs = el.closest && el.closest('fieldset');
    if (fs) {
      const lg = fs.querySelector('legend');
      if (lg) return clean(lg.innerText || lg.textContent).slice(0, 140);
    }
    return '';
  };
  const sel = 'input, textarea, select, button, a[href], [role="button"], [role="radio"], [role="checkbox"], fieldset';
  const controls = Array.from(document.querySelectorAll(sel)).slice(0, 120).map((el) => {
    const tag = (el.tagName || '').toLowerCase();
    const item = { tag };
    const type = el.getAttribute && el.getAttribute('type');
    if (type) item.type = type;
    if (el.id) item.id = el.id;
    const name = el.getAttribute && el.getAttribute('name');
    if (name) item.name = name;
    const role = el.getAttribute && el.getAttribute('role');
    if (role) item.role = role;
    const aria = el.getAttribute && el.getAttribute('aria-label');
    if (aria) item.aria_label = clean(aria).slice(0, 140);
    const ph = el.getAttribute && el.getAttribute('placeholder');
    if (ph) item.placeholder = clean(ph).slice(0, 120);
    const lbl = findLabel(el);
    if (lbl) item.label = lbl;
    if (tag === 'select') {
      const opts = Array.from(el.options || []).slice(0, 8).map((o) => clean(o.text || o.label)).filter(Boolean);
      item.options_count = (el.options || []).length;
      if (opts.length) item.sample_options = opts;
    } else if (tag === 'button' || tag === 'a' || role === 'button') {
      const txt = clean(el.innerText || el.textContent).slice(0, 120);
      if (txt) item.text = txt;
    } else if (tag === 'fieldset') {
      const lg = el.querySelector('legend');
      if (lg) item.legend = clean(lg.innerText || lg.textContent).slice(0, 140);
    }
    if (el.disabled) item.disabled = true;
    if (el.required) item.required = true;
    return item;
  });
  const bodyText = (document.body && document.body.innerText) ? document.body.innerText : '';
  return JSON.stringify({
    url: location.href || '',
    title: document.title || '',
    ready: document.readyState || '',
    visible_text: bodyText.replace(/\s+/g, ' ').trim().slice(0, 4000),
    controls
  });
})()"""


def _host_slug(url: str) -> str:
    host = (urlsplit(url).hostname or "unknown").strip().lower()
    return host.replace(":", "_") or "unknown"


def _serialize_agent_history(result: Any, agent: Any) -> dict[str, Any]:
    """Serializa ``AgentHistoryList`` (ou ``agent._history`` parcial) sem blobs base64."""
    raw_messages = getattr(result, "messages", None)
    if raw_messages is None and agent is not None:
        raw_messages = getattr(agent, "_history", None)

    serialized_messages: list[Any] = []
    if isinstance(raw_messages, list):
        for msg in raw_messages:
            if hasattr(msg, "model_dump"):
                serialized_messages.append(msg.model_dump(mode="json"))
            elif isinstance(msg, dict):
                serialized_messages.append(msg)
            else:
                serialized_messages.append(repr(msg))

    usage_val = getattr(result, "usage", None)
    usage_dict = dict(usage_val) if isinstance(usage_val, dict) else (dict(vars(usage_val)) if usage_val is not None and hasattr(usage_val, "__dict__") else None)
    if usage_val is not None and hasattr(usage_val, "items") and usage_dict is None:
        try:
            usage_dict = dict(usage_val.items())
        except Exception:
            usage_dict = None

    return {
        "status": getattr(result, "status", None),
        "success": getattr(result, "success", None),
        "steps": getattr(result, "steps", None),
        "duration_s": getattr(result, "duration_s", None),
        "cost_usd": getattr(result, "cost_usd", None),
        "usage": usage_dict,
        "text": getattr(result, "text", None),
        "partial": getattr(result, "partial", None),
        "error": getattr(result, "error", None),
        "messages": serialized_messages,
    }
_ULTRAFAST_SYSTEM_EXTENSION = (
    "Regras operacionais obrigatórias para candidaturas:\n"
    "1. No REPL Python em mode='ultrafast', use sempre `bu.state(max=3000)`, `bu.click(id)` "
    "e `bu.type(id, text, enter=...)` (e `cdp('DOM.setFileInputFiles', backendNodeId=id, files=[...])` "
    "para upload). NUNCA execute `import browser_harness`, `from browser_harness import ...`, "
    "`goto(...)`, seletores CSS inválidos como `span[textContent*=...]` nem loops de `screenshot()`.\n"
    "2. É TERMINANTEMENTE PROIBIDO usar Python (`open`, `os`, `glob`, `pathlib`, `subprocess`, `sqlite3`) "
    "para ler, listar ou inspecionar arquivos locais do workspace ou do sistema "
    "(`/home/dnxx/...`, `src/`, `data/jobs.db`, `data/perfil.json`, `.env`). Toda informação necessária "
    "já foi fornecida na tarefa.\n"
    "3. `request_human_review`, `mark_already_applied` e `mark_job_expired` são tools do agente "
    "(tool calls): NUNCA as chame como funções Python dentro do bloco `python`.\n"
    "4. Playbook Glassdoor -> `smartapply.indeed.com`: diferencie 'Candidatura rápida' / "
    "'Candidatar-se agora' de 'Salvar vaga'; após clicar no botão de candidatura, chame `list_tabs()` "
    "e troque para a nova aba do ATS (`switch_tab(target_id)`) se aberta; se a página exibir "
    "'Você se candidatou', 'Você já se candidatou' ou 'Candidatou-se', chame imediatamente a tool "
    "`mark_already_applied` (NUNCA `mark_job_expired`)."
)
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
    already_applied: int = 0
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
        f"4. **Já candidatada vs Expirada (NUNCA confundir):**\n"
        f"   (a) Se a página exibir aviso de que você já se candidatou — ex.: 'Você se candidatou', "
        f"'Você já se candidatou', 'Candidatou-se', 'Já se candidatou', 'Already applied' ou "
        f"'Application submitted' (no Glassdoor, `smartapply.indeed.com` ou qualquer ATS) — isso NÃO é "
        f"vaga expirada! NUNCA acione `mark_job_expired` nem `request_human_review`: acione imediatamente "
        f"a tool `mark_already_applied(reason, current_url)`.\n"
        f"   (b) Acione `mark_job_expired(reason, current_url)` SOMENTE quando a página informar "
        f"explicitamente que a vaga foi encerrada, expirada ou não aceita mais candidaturas "
        f"(e NÃO for CAPTCHA/Cloudflare/login nem candidatura já realizada).\n"
        f"5. **Proibição de leitura local (segurança de escopo):** é TERMINANTEMENTE PROIBIDO usar "
        f"o REPL Python (`open`, `os`, `glob`, `pathlib`, `subprocess`, `sqlite3`, etc.) para ler, "
        f"listar ou conectar a arquivos locais do workspace ou do sistema (`/home/dnxx/...`, `src/`, "
        f"`data/jobs.db`, `data/perfil.json`, `.env`). O único caminho local permitido é "
        f"`{abs_pdf}` exclusivamente para upload do currículo no formulário.\n"
        f"6. `request_human_review`, `mark_already_applied` e `mark_job_expired` são tools do agente: "
        f"invoque-as via tool call, NUNCA como função Python dentro do REPL.\n\n"
        f"PASSO A PASSO (REPL Python / browser-use mode=\"ultrafast\"):\n"
        f"- Os helpers (`bu`, `new_tab`, `goto_url`, `list_tabs`, `switch_tab`, `current_tab`, "
        f"`wait_for_load`, `upload_file`, `cdp`, `js`) já estão pré-importados no REPL: NUNCA execute "
        f"`import browser_harness`, `from browser_harness import ...` nem `goto(...)`.\n"
        f"- Use sempre os helpers `bu.*` sobre os IDs numéricos exibidos por `bu.state(max=3000)`: "
        f"NUNCA invente seletores CSS inválidos como `span[textContent*=...]` ou "
        f"`:has(span[textContent*=...])`, e evite loops de `screenshot()`.\n"
        f"- Para strings JS pontuais em `js(...)`, use aspas triplas `'''...'''`.\n"
        f"1. Abra a vaga com `new_tab({json.dumps(job.canonical_url)})`; `wait_for_load()`; e leia os "
        f"elementos com `bu.state(max=3000)` (use `bu.state(max=30000)` só se vier truncado).\n"
        f"2. Playbook Glassdoor -> `smartapply.indeed.com` / ATS externo:\n"
        f"   - Diferencie o botão de candidatura ('Candidatura rápida', 'Candidatar-se agora', "
        f"'Candidatar-se', 'Easy Apply', 'Apply Now') de 'Salvar vaga' / 'Salvar' — NUNCA clique em "
        f"'Salvar vaga' por engano.\n"
        f"   - Se `bu.state(max=3000)` já mostrar 'Você se candidatou' ou 'Candidatou-se', acione "
        f"a tool `mark_already_applied(reason, current_url)` imediatamente.\n"
        f"   - Após clicar no botão de candidatura com `bu.click(id)`, chame `list_tabs()` para verificar "
        f"se uma nova aba de ATS foi aberta (ex.: `smartapply.indeed.com`, `indeed.com`, `gupy.io`); "
        f"se existir, troque com `switch_tab(target_id)` e rode `bu.state(max=3000)`.\n"
        f"3. Preencha os campos com `bu.type(id, 'texto', enter=False)` (para inputs e `<select>` "
        f"nativos — nunca clique em `<select>` — e `enter=True` apenas quando precisar confirmar), "
        f"clique em botões/radios/checkboxes com `bu.click(id)` e faça upload do PDF usando o `id` "
        f"do input `file` listado em `bu.state(...)` com "
        f"`cdp('DOM.setFileInputFiles', backendNodeId=id, files=[{json.dumps(abs_pdf)}])` "
        f"(ou `upload_file('input[type=\"file\"]', {json.dumps(abs_pdf)})`).\n"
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
        jev_client: Any | None = None,
        jev_client_factory: Callable[[Settings], Any] | None = None,
        guard_snapshot_fn: Callable[..., Any] | None = None,
        guard_min_confidence: float = _DEFAULT_GUARD_MIN_CONFIDENCE,
    ) -> None:
        if not 0.0 <= guard_min_confidence <= 1.0:
            raise ValueError("guard_min_confidence deve estar entre 0.0 e 1.0")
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
        self._jev_client = jev_client
        self._jev_client_factory = jev_client_factory
        self._guard_snapshot_fn = guard_snapshot_fn
        self._guard_min_confidence = guard_min_confidence

    async def apply_job(
        self,
        job: JobPosting,
        repository: JobRepository,
        *,
        browser: Any = None,
        browser_provider: Callable[[], Any] | None = None,
        jev_client_provider: Callable[[], Any] | None = None,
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

        from browser_use import ActionResult, Tools
        attach_session_file_handler("browser_use")

        owns_browser = browser is None and browser_provider is None
        if browser is None:
            browser = (
                browser_provider()
                if browser_provider is not None
                else self._browser_factory(self._settings)
            )

        hitl_state: dict[str, Any] = {
            "triggered": False,
            "reason": None,
            "current_url": None,
        }
        expired_state: dict[str, Any] = {
            "triggered": False,
            "reason": None,
        }
        already_applied_state: dict[str, Any] = {
            "triggered": False,
            "reason": None,
            "current_url": None,
        }
        preserve_hitl_tabs = False
        agent: Any = None
        agent_task: asyncio.Task[Any] | None = None
        result: Any = None
        main_loop = asyncio.get_running_loop()

        try:
            guard_status, guard_navigated = await self._run_browser_guardrail(
                job=job_with_abs_pdf,
                repository=repository,
                browser=browser,
                owns_browser=owns_browser,
                jev_client_provider=jev_client_provider,
            )
            if guard_status is not None:
                if guard_status == JobStatus.HITL_PENDING:
                    preserve_hitl_tabs = True
                return guard_status

            llm = self._llm_factory(self._settings)
            tools = Tools()

            @tools.action(
                "Marca a vaga como já candidatada anteriormente no site (status APPLIED sem "
                "consumir cota diária) quando a página exibir 'Você se candidatou', "
                "'Você já se candidatou', 'Candidatou-se' ou 'Already applied'. NUNCA usar "
                "mark_job_expired nesses casos."
            )
            def mark_already_applied(reason: str, current_url: str = "") -> Any:
                effective_url = (current_url or "").strip() or job.canonical_url
                already_applied_state["triggered"] = True
                already_applied_state["reason"] = reason
                already_applied_state["current_url"] = effective_url

                def _mark_already_applied_and_cancel_on_main_loop() -> None:
                    repository.mark_already_applied(job.id, reason, effective_url)
                    if agent_task is not None and not agent_task.done():
                        agent_task.cancel()

                main_loop.call_soon_threadsafe(_mark_already_applied_and_cancel_on_main_loop)
                logger.info(
                    "vaga já candidatada anteriormente detectada durante candidatura",
                    extra={
                        "job_id": job.id,
                        "title": job.title,
                        "reason": reason,
                        "current_url": effective_url,
                    },
                )
                return ActionResult(
                    extracted_content=(
                        f"Vaga marcada como APPLIED sem consumir cota diária ({reason})."
                    )
                )

            @tools.action(
                "Marca a vaga como EXPIRED no SQLite quando a página informar explicitamente "
                "que a vaga expirou ou foi encerrada (nunca usar em CAPTCHA/Cloudflare/login "
                "nem quando a página informar que você já se candidatou)."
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

            agent_prompt = prompt
            if guard_navigated:
                agent_prompt = (
                    f"{prompt}\n\n"
                    "[OBSERVAÇÃO DA SESSÃO]: A aba atual do navegador já foi pré-aberta na vaga "
                    "pelo guardrail inicial; verifique `current_tab()` / `bu.state(max=3000)` "
                    "antes de chamar `new_tab(...)` para não duplicar abas ou perder login/CAPTCHA "
                    "recém-resolvido."
                )

            agent = self._build_agent(
                task=agent_prompt,
                llm=llm,
                browser=browser,
                tools=tools,
            )

            logger.debug(
                "apply: iniciando agente",
                extra={
                    "job_id": job.id,
                    "title": job.title,
                    "company": job.company,
                    "model": getattr(self._settings, "BROWSER_AGENT_MODEL", None),
                    "mode": getattr(self._settings, "BROWSER_AGENT_MODE", "ultrafast"),
                    "auto_submit": self._auto_submit,
                    "max_steps": self._max_steps,
                    "guard_navigated": guard_navigated,
                    "prompt_chars": len(agent_prompt),
                },
            )
            agent_task = asyncio.create_task(agent.run(max_steps=self._max_steps))
            try:
                result = await agent_task
            except asyncio.CancelledError:
                if (
                    not hitl_state["triggered"]
                    and not expired_state["triggered"]
                    and not already_applied_state["triggered"]
                ):
                    if owns_browser:
                        await self._safe_stop_browser(browser)
                    raise
            finally:
                # Em Browser(keep_alive=True), Agent.run() deixa o subprocesso REPL (e o thread
                # daemon AxHelpers._watch drenando BU_NAME) vivos; fechar o REPL aqui evita
                # múltiplos agentes competindo pelo mesmo buffer de eventos na próxima vaga.
                await self._close_agent_repl(agent, browser)

            if already_applied_state["triggered"]:
                repository.mark_already_applied(
                    job.id,
                    str(already_applied_state["reason"] or "Candidatura já realizada anteriormente"),
                    str(already_applied_state["current_url"] or job.canonical_url),
                )
                if owns_browser:
                    await self._safe_stop_browser(browser)
                return JobStatus.APPLIED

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
                preserve_hitl_tabs = True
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
                preserve_hitl_tabs = True
                # Trava defensiva: sem auto_submit e sem erro do agente, exige revisão manual.
                reason = "Execução encerrada sem envio automático (auto_submit=False); revise manualmente."
                repository.mark_hitl_pending(job.id, reason, job.canonical_url)
                return JobStatus.HITL_PENDING

            if owns_browser:
                await self._safe_stop_browser(browser)
            raise ApplicationError("agente encerrou sem concluir a candidatura")
        finally:
            if agent is not None and get_active_session() is not None:
                history_payload = _serialize_agent_history(result, agent)
                transcript_path = save_session_artifact(
                    f"{job.id[:12]}_transcript.json",
                    {
                        "job_id": job.id,
                        "title": job.title,
                        "company": job.company,
                        "canonical_url": job.canonical_url,
                        "model": getattr(self._settings, "BROWSER_AGENT_MODEL", None),
                        "mode": getattr(self._settings, "BROWSER_AGENT_MODE", "ultrafast"),
                        "hitl_state": hitl_state,
                        "expired_state": expired_state,
                        "already_applied_state": already_applied_state,
                        **history_payload,
                    },
                )
                post_catalog = await self._capture_page_catalog(browser, job.canonical_url)
                post_page_path: Path | None = None
                if post_catalog is not None:
                    post_url = str(post_catalog.get("url") or job.canonical_url)
                    post_page_path = save_session_artifact(
                        f"{job.id[:12]}_post_{_host_slug(post_url)}.json",
                        {
                            "job_id": job.id,
                            "canonical_url": job.canonical_url,
                            **post_catalog,
                        },
                    )
                logger.debug(
                    "apply: resumo da execução do agente",
                    extra={
                        "job_id": job.id,
                        "model": getattr(self._settings, "BROWSER_AGENT_MODEL", None),
                        "agent_status": history_payload.get("status"),
                        "steps": history_payload.get("steps"),
                        "duration_s": history_payload.get("duration_s"),
                        "usage": history_payload.get("usage"),
                        "cost_usd": history_payload.get("cost_usd"),
                        "transcript_file": str(transcript_path) if transcript_path else None,
                        "post_page_file": str(post_page_path) if post_page_path else None,
                    },
                )
            if not owns_browser:
                await self._reset_shared_browser_between_jobs(
                    browser,
                    preserve_tabs=preserve_hitl_tabs,
                )

    def _create_jev_client(self) -> Any:
        if self._jev_client_factory is not None:
            return self._jev_client_factory(self._settings)
        from src.llm import JevClient

        return JevClient(self._settings)

    async def _capture_guard_snapshot(
        self,
        browser: Any,
        job: JobPosting,
        *,
        navigate: bool = True,
    ) -> dict[str, Any] | None:
        if self._guard_snapshot_fn is not None:
            try:
                try:
                    res = self._guard_snapshot_fn(browser, job, navigate=navigate)
                except TypeError:
                    res = self._guard_snapshot_fn(browser, job)
                return await res if inspect.isawaitable(res) else res
            except Exception:
                logger.warning(
                    "guardrail Jev: falha ao capturar snapshot customizado; seguindo fail-open",
                    exc_info=True,
                )
                return None

        start_fn = getattr(browser, "start", None)
        if not callable(start_fn):
            return None
        try:
            start_res = start_fn()
            if inspect.isawaitable(start_res):
                await start_res
        except Exception:
            logger.warning(
                "guardrail Jev: falha ao iniciar browser compartilhado; seguindo fail-open",
                exc_info=True,
            )
            return None

        daemon_name = getattr(browser, "name", None)
        browser_env = getattr(browser, "_env", None)
        if not isinstance(daemon_name, str) or not daemon_name or browser_env is None:
            return None

        target_url = job.canonical_url

        def _probe_sync() -> dict[str, Any] | None:
            from browser_use.browser.browser import _daemon_cdp, _daemon_request

            if navigate:
                cur = _daemon_request(daemon_name, {"meta": "current_tab"}, timeout=3.0)
                cur_url = str(cur.get("url") or "")
                is_blank = (
                    cur_url in ("", "about:blank", "data:text/html,")
                    or cur_url.startswith(
                        ("about:blank#", "chrome://newtab", "chrome://new-tab-page")
                    )
                )
                if not is_blank:
                    created = _daemon_cdp(
                        daemon_name,
                        "Target.createTarget",
                        url="about:blank",
                        background=True,
                    )
                    new_tid = created.get("targetId")
                    if new_tid:
                        sid = _daemon_cdp(
                            daemon_name,
                            "Target.attachToTarget",
                            targetId=new_tid,
                            flatten=True,
                        ).get("sessionId")
                        if sid:
                            _daemon_request(
                                daemon_name,
                                {
                                    "meta": "set_session",
                                    "session_id": sid,
                                    "target_id": new_tid,
                                },
                                timeout=5.0,
                            )
                _daemon_cdp(daemon_name, "Page.navigate", url=target_url)

            deadline = time.monotonic() + 6.0
            complete_since: float | None = None
            probe_data: dict[str, Any] | None = None
            pending_dialog: dict[str, Any] | None = None

            while time.monotonic() < deadline:
                with contextlib.suppress(Exception):
                    pending_dialog = _daemon_request(
                        daemon_name, {"meta": "pending_dialog"}, timeout=2.0
                    ).get("dialog")
                if pending_dialog:
                    break
                try:
                    eval_res = _daemon_cdp(
                        daemon_name,
                        "Runtime.evaluate",
                        expression=_GUARD_PROBE_JS,
                        returnByValue=True,
                    )
                    raw_val = (eval_res.get("result") or {}).get("value")
                    if isinstance(raw_val, str) and raw_val:
                        parsed = json.loads(raw_val)
                        if isinstance(parsed, dict):
                            probe_data = parsed
                            ready = str(parsed.get("ready") or "")
                            text = str(parsed.get("text") or "")
                            if ready == "complete":
                                if complete_since is None:
                                    complete_since = time.monotonic()
                                if len(text) >= 40 or (time.monotonic() - complete_since) >= 1.5:
                                    break
                except Exception:
                    pass
                time.sleep(0.3)

            if not probe_data and not pending_dialog:
                return None

            screenshot_bytes: bytes | None = None
            if not pending_dialog:
                shot_fn = getattr(browser, "_screenshot", None)
                if callable(shot_fn):
                    with contextlib.suppress(Exception):
                        raw_shot = shot_fn(5.0)
                        if isinstance(raw_shot, (bytes, bytearray)) and raw_shot:
                            screenshot_bytes = bytes(raw_shot)

            cur_tab: dict[str, Any] = {}
            with contextlib.suppress(Exception):
                cur_tab = _daemon_request(daemon_name, {"meta": "current_tab"}, timeout=2.0)

            return {
                "url": str((probe_data or {}).get("url") or cur_tab.get("url") or target_url),
                "title": str((probe_data or {}).get("title") or cur_tab.get("title") or ""),
                "visible_text": str((probe_data or {}).get("text") or ""),
                "dialog": pending_dialog,
                "screenshot": screenshot_bytes,
            }

        try:
            return await asyncio.to_thread(_probe_sync)
        except Exception:
            logger.warning(
                "guardrail Jev: falha ao inspecionar página no browser; seguindo fail-open",
                exc_info=True,
            )
            return None

    async def _classify_guard_snapshot(
        self,
        jev_client: Any,
        job: JobPosting,
        snapshot: dict[str, Any],
    ) -> Any | None:
        dialog_info = snapshot.get("dialog")
        dialog_line = f"\nDialog Open: {json.dumps(dialog_info, ensure_ascii=False)}" if dialog_info else ""
        state_text = (
            f"Job Title: {job.title or ''}\n"
            f"Company: {job.company or ''}\n"
            f"Platform: {job.source_platform.value}\n"
            f"Target URL: {job.canonical_url}\n"
            f"Current URL: {snapshot.get('url') or job.canonical_url}\n"
            f"Page Title: {snapshot.get('title') or ''}"
            f"{dialog_line}\n"
            f"Visible Text:\n{str(snapshot.get('visible_text') or '')[:3500]}"
        )
        try:
            return await jev_client.choice(
                state_text,
                _BROWSER_GUARD_OPTIONS,
                _BROWSER_GUARD_QUERY,
                image_b64=snapshot.get("screenshot"),
            )
        except Exception as exc:
            logger.warning(
                "guardrail Jev falhou (fail-open para o agente principal)",
                extra={"job_id": job.id, "error": str(exc)[:300]},
            )
            return None

    async def _run_browser_guardrail(
        self,
        *,
        job: JobPosting,
        repository: JobRepository,
        browser: Any,
        owns_browser: bool,
        jev_client_provider: Callable[[], Any] | None = None,
    ) -> tuple[JobStatus | None, bool]:
        if not getattr(self._settings, "JEV_ENABLED", False) or not getattr(
            self._settings, "JEV_BROWSER_GUARD_ENABLED", False
        ):
            return None, False

        snapshot = await self._capture_guard_snapshot(browser, job, navigate=True)
        if snapshot is None:
            return None, False

        navigated = self._guard_snapshot_fn is None
        local_client: Any = None
        owns_local_client = False
        try:
            if jev_client_provider is not None:
                client = jev_client_provider()
            elif self._jev_client is not None:
                client = self._jev_client
            else:
                local_client = self._create_jev_client()
                owns_local_client = True
                client = local_client
        except Exception as exc:
            logger.warning(
                "guardrail Jev: falha ao inicializar JevClient (fail-open)",
                extra={"job_id": job.id, "error": str(exc)[:300]},
            )
            return None, navigated

        try:
            choice_res = await self._classify_guard_snapshot(client, job, snapshot)
            if choice_res is None:
                return None, navigated

            label = str(getattr(choice_res, "choice", "") or "").strip()
            confidence = float(getattr(choice_res, "confidence", 0.0) or 0.0)
            probabilities = getattr(choice_res, "probabilities", None)
            current_url = str(snapshot.get("url") or job.canonical_url)

            guard_page_path: Path | None = None
            if get_active_session() is not None:
                guard_page_path = save_session_artifact(
                    f"{job.id[:12]}_guard_{_host_slug(current_url)}.json",
                    {
                        "job_id": job.id,
                        "canonical_url": job.canonical_url,
                        "current_url": current_url,
                        "title": snapshot.get("title"),
                        "dialog": snapshot.get("dialog"),
                        "visible_text": snapshot.get("visible_text"),
                        "guard_choice": label,
                        "guard_confidence": confidence,
                        "guard_probabilities": probabilities,
                    },
                )

            logger.debug(
                "guardrail Jev decisão",
                extra={
                    "job_id": job.id,
                    "url": current_url,
                    "page_title": snapshot.get("title"),
                    "choice": label,
                    "confidence": confidence,
                    "probabilities": probabilities,
                    "guard_page_file": str(guard_page_path) if guard_page_path else None,
                },
            )

            if confidence < self._guard_min_confidence:
                logger.info(
                    "guardrail Jev abaixo do limiar de confiança; prosseguindo fail-open",
                    extra={
                        "job_id": job.id,
                        "choice": label,
                        "confidence": confidence,
                        "min_confidence": self._guard_min_confidence,
                    },
                )
                return None, navigated

            async def _handle_terminal_choice(chosen: str, url: str, conf: float) -> JobStatus | None:
                if chosen == "expired":
                    reason = f"Vaga encerrada/expirada detectada pelo guardrail Jev (conf={conf:.2f})"
                    repository.update_status(
                        job.id,
                        JobStatus.EXPIRED,
                        error=f"expired: {reason}"[:500],
                    )
                    if owns_browser:
                        await self._safe_stop_browser(browser)
                    logger.info(
                        "guardrail Jev interceptou vaga EXPIRED",
                        extra={"job_id": job.id, "confidence": conf, "url": url},
                    )
                    return JobStatus.EXPIRED

                if chosen == "already_applied":
                    reason = (
                        f"Candidatura já realizada detectada pelo guardrail Jev (conf={conf:.2f})"
                    )
                    repository.mark_already_applied(job.id, reason, url)
                    if owns_browser:
                        await self._safe_stop_browser(browser)
                    logger.info(
                        "guardrail Jev interceptou vaga já candidatada (APPLIED sem cota)",
                        extra={"job_id": job.id, "confidence": conf, "url": url},
                    )
                    return JobStatus.APPLIED
                return None

            terminal = await _handle_terminal_choice(label, current_url, confidence)
            if terminal is not None:
                return terminal, navigated

            if label in {"captcha_cloudflare", "login_required"}:
                reason = f"Bloqueio '{label}' detectado pelo guardrail Jev (conf={confidence:.2f})"
                if self._interactive or self._human_pause_handler is not None:
                    pause_fn = self._human_pause_handler or _prompt_terminal_human_resolution
                    logger.warning(
                        "guardrail Jev detectou bloqueio interativo; aguardando resolução humana",
                        extra={"job_id": job.id, "choice": label, "confidence": confidence, "url": current_url},
                    )
                    resolved = bool(pause_fn(job, reason, current_url))
                    if resolved:
                        refreshed = await self._capture_guard_snapshot(
                            browser, job, navigate=False
                        )
                        if refreshed is not None:
                            refreshed_res = await self._classify_guard_snapshot(
                                client, job, refreshed
                            )
                            if refreshed_res is not None:
                                ref_label = str(getattr(refreshed_res, "choice", "") or "").strip()
                                ref_conf = float(getattr(refreshed_res, "confidence", 0.0) or 0.0)
                                ref_url = str(refreshed.get("url") or current_url)
                                if ref_conf >= self._guard_min_confidence:
                                    ref_terminal = await _handle_terminal_choice(
                                        ref_label, ref_url, ref_conf
                                    )
                                    if ref_terminal is not None:
                                        return ref_terminal, navigated
                        return None, navigated

                repository.mark_hitl_pending(job.id, reason, current_url)
                logger.warning(
                    "guardrail Jev encaminhou vaga para HITL_PENDING sem gastar passos do agente",
                    extra={"job_id": job.id, "choice": label, "confidence": confidence, "url": current_url},
                )
                return JobStatus.HITL_PENDING, navigated

            return None, navigated
        finally:
            if owns_local_client and local_client is not None:
                aclose_fn = getattr(local_client, "aclose", None)
                if callable(aclose_fn):
                    with contextlib.suppress(Exception):
                        res = aclose_fn()
                        if asyncio.iscoroutine(res):
                            await res

    def _build_agent(
        self,
        *,
        task: str,
        llm: Any,
        browser: Any,
        tools: Any,
    ) -> Any:
        from browser_use import Agent
        attach_session_file_handler("browser_use")

        factory = self._agent_factory if self._agent_factory is not None else Agent
        kwargs: dict[str, Any] = {
            "task": task,
            "llm": llm,
            "browser": browser,
            "tools": tools,
            "judge": False,
        }
        browser_mode = getattr(self._settings, "BROWSER_AGENT_MODE", None) or "ultrafast"
        optional: dict[str, Any] = {
            "mode": browser_mode,
            "extend_system_message": _ULTRAFAST_SYSTEM_EXTENSION,
        }

        try:
            sig = inspect.signature(factory)
        except (TypeError, ValueError):
            if factory is Agent:
                kwargs.update(optional)
            return factory(**kwargs)

        params = sig.parameters
        accepts_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
        for key, value in optional.items():
            if accepts_var_kw or key in params:
                kwargs[key] = value
        return factory(**kwargs)

    async def _capture_page_catalog(
        self,
        browser: Any,
        fallback_url: str,
    ) -> dict[str, Any] | None:
        """Captura URL, título, abas abertas e esquema estrutural dos controles da página atual."""
        daemon_name = getattr(browser, "name", None)
        browser_env = getattr(browser, "_env", None)
        if not isinstance(daemon_name, str) or not daemon_name or browser_env is None:
            return None

        def _catalog_sync() -> dict[str, Any] | None:
            from browser_use.browser.browser import _daemon_cdp, _daemon_request

            open_tabs: list[dict[str, str]] = []
            with contextlib.suppress(Exception):
                targets = _daemon_cdp(daemon_name, "Target.getTargets").get(
                    "targetInfos", []
                )
                for target in targets:
                    if target.get("type") == "page":
                        open_tabs.append(
                            {
                                "target_id": str(target.get("targetId") or ""),
                                "url": str(target.get("url") or ""),
                                "title": str(target.get("title") or ""),
                            }
                        )

            cur_tab: dict[str, Any] = {}
            with contextlib.suppress(Exception):
                cur_tab = _daemon_request(daemon_name, {"meta": "current_tab"}, timeout=2.0)

            dom_data: dict[str, Any] = {}
            with contextlib.suppress(Exception):
                eval_res = _daemon_cdp(
                    daemon_name,
                    "Runtime.evaluate",
                    expression=_PAGE_CATALOG_JS,
                    returnByValue=True,
                )
                raw_val = (eval_res.get("result") or {}).get("value")
                if isinstance(raw_val, str) and raw_val:
                    parsed = json.loads(raw_val)
                    if isinstance(parsed, dict):
                        dom_data = parsed

            if not dom_data and not open_tabs and not cur_tab:
                return None

            return {
                "url": str(dom_data.get("url") or cur_tab.get("url") or fallback_url),
                "title": str(dom_data.get("title") or cur_tab.get("title") or ""),
                "ready": str(dom_data.get("ready") or ""),
                "open_tabs": open_tabs,
                "visible_text": str(dom_data.get("visible_text") or ""),
                "controls": dom_data.get("controls") or [],
            }

        try:
            return await asyncio.to_thread(_catalog_sync)
        except Exception:
            logger.debug("falha não-crítica ao catalogar página pós-execução", exc_info=True)
            return None

    @staticmethod
    async def _close_agent_repl(agent: Any, browser: Any) -> None:
        """Encerra o worker REPL (e o thread `AxHelpers._watch`) sem parar o browser."""
        keep_alive = bool(getattr(browser, "keep_alive", False))
        try:
            if keep_alive and callable(getattr(agent, "close", None)):
                res = agent.close()
                if asyncio.iscoroutine(res):
                    await res
                return
            repl = getattr(agent, "_repl", None)
            if repl is not None and callable(getattr(repl, "close", None)):
                res = repl.close()
                if asyncio.iscoroutine(res):
                    await res
                with contextlib.suppress(Exception):
                    agent._repl = None
        except Exception:
            logger.debug("falha não-crítica ao encerrar REPL do agente", exc_info=True)

    @staticmethod
    async def _reset_shared_browser_between_jobs(
        browser: Any,
        *,
        preserve_tabs: bool,
    ) -> None:
        """Limpa abas residuais e drena o buffer de eventos do daemon entre vagas sequenciais."""
        daemon_name = getattr(browser, "name", None)
        browser_env = getattr(browser, "_env", None)
        if not isinstance(daemon_name, str) or not daemon_name or browser_env is None:
            return

        def _cleanup_sync() -> None:
            from browser_use.browser.browser import _daemon_cdp, _daemon_request

            with contextlib.suppress(Exception):
                pending = _daemon_request(
                    daemon_name, {"meta": "pending_dialog"}, timeout=2.0
                ).get("dialog")
                if pending:
                    _daemon_cdp(daemon_name, "Page.handleJavaScriptDialog", accept=False)

            blank_id: str | None = None
            with contextlib.suppress(Exception):
                created = _daemon_cdp(
                    daemon_name,
                    "Target.createTarget",
                    url="about:blank",
                    background=True,
                )
                blank_id = created.get("targetId")
                if blank_id:
                    sid = _daemon_cdp(
                        daemon_name,
                        "Target.attachToTarget",
                        targetId=blank_id,
                        flatten=True,
                    ).get("sessionId")
                    if sid:
                        _daemon_request(
                            daemon_name,
                            {
                                "meta": "set_session",
                                "session_id": sid,
                                "target_id": blank_id,
                            },
                            timeout=5.0,
                        )

            if not preserve_tabs and blank_id:
                with contextlib.suppress(Exception):
                    targets = _daemon_cdp(daemon_name, "Target.getTargets").get(
                        "targetInfos", []
                    )
                    for target in targets:
                        tid = target.get("targetId")
                        if target.get("type") == "page" and tid and tid != blank_id:
                            with contextlib.suppress(Exception):
                                _daemon_cdp(daemon_name, "Target.closeTarget", targetId=tid)

            with contextlib.suppress(Exception):
                _daemon_request(daemon_name, {"meta": "drain_events"}, timeout=2.0)

            remember_fn = getattr(browser, "remember_tab", None)
            if callable(remember_fn):
                with contextlib.suppress(Exception):
                    remember_fn()

        try:
            await asyncio.to_thread(_cleanup_sync)
        except Exception:
            logger.debug("falha não-crítica ao resetar estado do browser compartilhado", exc_info=True)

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
        shared_jev_client: Any = self._jev_client
        owns_shared_jev_client = False

        def _get_shared_browser() -> Any:
            nonlocal shared_browser
            if shared_browser is None:
                shared_browser = self._browser_factory(self._settings)
            return shared_browser

        def _get_shared_jev_client() -> Any:
            nonlocal shared_jev_client, owns_shared_jev_client
            if shared_jev_client is None:
                shared_jev_client = self._create_jev_client()
                owns_shared_jev_client = True
            return shared_jev_client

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
                        jev_client_provider=None if self._dry_run else _get_shared_jev_client,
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
                    saved_job = repository.get_job(job.id)
                    if saved_job is not None and saved_job.applied_at is None:
                        report.already_applied += 1
                    else:
                        report.applied += 1
                elif outcome == JobStatus.HITL_PENDING:
                    report.hitl_pending += 1
                elif outcome == JobStatus.EXPIRED:
                    report.expired += 1
        finally:
            if shared_browser is not None and report.hitl_pending == 0:
                await self._safe_stop_browser(shared_browser)
            if owns_shared_jev_client and shared_jev_client is not None:
                aclose_fn = getattr(shared_jev_client, "aclose", None)
                if callable(aclose_fn):
                    with contextlib.suppress(Exception):
                        res = aclose_fn()
                        if asyncio.iscoroutine(res):
                            await res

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
