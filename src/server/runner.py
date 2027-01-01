"""Executor assíncrono em background das etapas do pipeline com eventos ao vivo."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from src.agent.applicator import apply_for_ready_jobs
from src.config import JobStatus, Settings, get_settings
from src.db import JobRepository
from src.ingestion.gmail_client import ingest_job_alerts
from src.llm.transports import is_agent_mode
from src.logging_utils import close_session_logging, start_session_logging
from src.resume.matcher_bridge import build_resumes_for_triaged_jobs
from src.scraper.jd_extractor import fetch_pending_jds
from src.server.events import EventHub, capture_logs_to_hub
from src.server.services import list_expiring_jobs
from src.triage.classifier import triage_fetched_jobs

logger = logging.getLogger("job_agent.server.runner")

ATOMIC_STEPS: tuple[str, ...] = ("ingest", "fetch-jd", "triage", "build-cv", "apply")
PIPELINE_STEPS: tuple[str, ...] = ("ingest", "fetch-jd", "triage", "build-cv")
AI_PIPELINE_STEPS: frozenset[str] = frozenset({"triage", "build-cv", "apply"})
JOB_ID_SUPPORTED_STEPS = frozenset({"fetch-jd", "triage", "build-cv", "apply"})
VALID_STEPS = frozenset((*ATOMIC_STEPS, "pipeline"))
_REPORT_KEY_MAP: dict[str, str] = {
    "ingest": "ingest",
    "fetch-jd": "fetch_jd",
    "triage": "triage",
    "build-cv": "build_cv",
    "apply": "apply",
}


class PipelineConflictError(RuntimeError):
    """Levantada ao tentar iniciar uma etapa enquanto outra está em execução."""


def _resolve_steps_sequence(raw_steps: list[str]) -> tuple[str, list[str]]:
    """Valida e normaliza uma lista de etapas em ``(display_step, atomic_steps)``."""
    if not raw_steps:
        raise ValueError("Informe ao menos uma etapa para execução.")

    normalized_inputs = [str(s).strip().lower() for s in raw_steps]
    for item in normalized_inputs:
        if item not in VALID_STEPS:
            valid = ", ".join(sorted(VALID_STEPS))
            raise ValueError(f"Etapa inválida: {item!r}. Valores aceitos: {valid}")

    if normalized_inputs == ["pipeline"]:
        return "pipeline", list(PIPELINE_STEPS)

    resolved: list[str] = []
    seen: set[str] = set()
    for item in normalized_inputs:
        expanded = PIPELINE_STEPS if item == "pipeline" else (item,)
        for atomic in expanded:
            if atomic in seen:
                raise ValueError(
                    f"Etapa duplicada na sequência: {atomic!r}."
                )
            seen.add(atomic)
            resolved.append(atomic)

    if len(resolved) == 1:
        return resolved[0], resolved
    return " → ".join(resolved), resolved


@dataclass
class TaskRunState:
    """Estado serializável de uma execução disparada via API."""

    task_id: str
    step: str
    steps: list[str] = field(default_factory=list)
    status: str = "running"  # running | completed | failed | cancelled
    started_at: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat(timespec="milliseconds")
    )
    finished_at: str | None = None
    session_id: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    report: dict[str, Any] | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PipelineRunner:
    """Coordena execuções em background do pipeline e transmite progresso via :class:`EventHub`."""

    def __init__(
        self,
        hub: EventHub,
        *,
        settings_provider: Callable[[], Settings] = get_settings,
    ) -> None:
        self._hub = hub
        self._settings_provider = settings_provider
        self._active_task: asyncio.Task[None] | None = None
        self._active_state: TaskRunState | None = None
        self._history: list[TaskRunState] = []
        self._lock = asyncio.Lock()

    @property
    def is_running(self) -> bool:
        return self._active_task is not None and not self._active_task.done()

    def get_status(self) -> dict[str, Any]:
        """Retorna estado da execução ativa e histórico recente."""
        return {
            "running": self.is_running,
            "active": self._active_state.to_dict() if self._active_state else None,
            "recent": [item.to_dict() for item in self._history[-10:]][::-1],
        }

    async def start_step(
        self,
        step: str,
        params: dict[str, Any] | None = None,
    ) -> TaskRunState:
        """Inicia uma etapa em background se nenhuma outra estiver ativa."""
        return await self.start_steps([step], params)

    async def start_steps(
        self,
        steps: list[str],
        params: dict[str, Any] | None = None,
    ) -> TaskRunState:
        """Inicia uma ou mais etapas em sequência em background."""
        display_step, atomic_steps = _resolve_steps_sequence(steps)
        clean_params = _normalize_step_params(params or {})

        settings = self._settings_provider()
        if is_agent_mode(settings):
            ai_steps = [s for s in atomic_steps if s in AI_PIPELINE_STEPS]
            if ai_steps:
                joined = ", ".join(ai_steps)
                raise PipelineConflictError(
                    f"Modo Coding Agent ativo (LLM_PROVIDER=agent): a(s) etapa(s) de IA "
                    f"({joined}) devem ser executadas pelo seu agente de código "
                    "(Claude Code, Codex, Antigravity, Cursor) via job-agent-tool ou MCP. "
                    "As etapas determinísticas 'ingest' e 'fetch-jd' podem rodar normalmente."
                )

        job_id = clean_params.get("job_id")
        if job_id is not None:
            unsupported = [s for s in atomic_steps if s not in JOB_ID_SUPPORTED_STEPS]
            if unsupported:
                raise ValueError(
                    f"O parâmetro job_id não é suportado na(s) etapa(s): {', '.join(unsupported)}."
                )
            with JobRepository(settings.DB_PATH) as repo:
                existing = repo.get_job(job_id)
            if existing is None:
                raise ValueError(f"Vaga não encontrada para job_id: {job_id!r}")

        async with self._lock:
            if self.is_running:
                active_step = self._active_state.step if self._active_state else "desconhecida"
                raise PipelineConflictError(
                    f"Já existe uma execução ativa ({active_step}). Aguarde ou cancele antes."
                )

            state = TaskRunState(
                task_id=uuid.uuid4().hex[:12],
                step=display_step,
                steps=atomic_steps,
                params=clean_params,
            )
            self._active_state = state
            task_label = (
                display_step
                if display_step == "pipeline" or len(atomic_steps) == 1
                else "seq-" + "-".join(atomic_steps)
            )
            self._active_task = asyncio.create_task(
                self._run_task(state),
                name=f"job-agent-{task_label}-{state.task_id}",
            )
            return state

    async def cancel(self) -> dict[str, Any]:
        """Solicita cancelamento da tarefa ativa."""
        async with self._lock:
            if not self.is_running or self._active_task is None:
                return {"cancelled": False, "reason": "Nenhuma execução ativa"}
            self._active_task.cancel()
            task = self._active_task

        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
        except (asyncio.CancelledError, TimeoutError):
            pass
        return {
            "cancelled": True,
            "active": self._active_state.to_dict() if self._active_state else None,
        }

    async def shutdown(self) -> None:
        """Cancela eventual tarefa em curso durante o desligamento do servidor."""
        if self.is_running and self._active_task is not None:
            self._active_task.cancel()
            try:
                await self._active_task
            except (asyncio.CancelledError, Exception):
                pass

    async def _run_task(self, state: TaskRunState) -> None:
        settings = self._settings_provider()
        session_ctx = None
        hitl_before: set[str] = set()
        pending_q_before: set[str] = set()
        applied_before = 0
        started_monotonic = datetime.now(UTC)
        report_persisted = False

        with JobRepository(settings.DB_PATH) as repo:
            hitl_before = {j.id for j in repo.list_by_status(JobStatus.HITL_PENDING)}
            pending_q_before = {
                str(q["id"])
                for q in repo.list_form_questions(status="PENDING", limit=500)["items"]
            }
            applied_before = repo.count_applied_today()

        if settings.SESSION_LOGS_ENABLED:
            session_cmd = (
                f"ui_{state.step}"
                if state.step == "pipeline" or len(state.steps) <= 1
                else f"ui_seq_{'_'.join(state.steps)}"
            )
            session_ctx = start_session_logging(
                session_cmd,
                settings.SESSION_LOGS_DIR,
                stderr_level="INFO",
                file_level="DEBUG",
            )
            state.session_id = session_ctx.session_id

        self._hub.publish("task_started", state.to_dict())

        try:
            with capture_logs_to_hub(self._hub, level=logging.INFO):
                logger.info(
                    "etapa iniciada pela interface",
                    extra={
                        "task_id": state.task_id,
                        "step": state.step,
                        "steps": state.steps,
                        "params": state.params,
                    },
                )
                report_dict = await self._execute_steps(
                    settings,
                    state.step,
                    state.steps or ([state.step] if state.step != "pipeline" else list(PIPELINE_STEPS)),
                    state.params,
                )
                state.report = json.loads(json.dumps(report_dict, default=str))
                state.status = "completed"
                state.finished_at = datetime.now(UTC).isoformat(timespec="milliseconds")
                logger.info(
                    "etapa concluída pela interface",
                    extra={"task_id": state.task_id, "step": state.step, "steps": state.steps},
                )
        except asyncio.CancelledError:
            state.status = "cancelled"
            state.finished_at = datetime.now(UTC).isoformat(timespec="milliseconds")
            state.error = "Execução cancelada pelo usuário."
            duration_s = round(max(0.0, (datetime.now(UTC) - started_monotonic).total_seconds()), 2)
            _persist_session_report(
                state,
                settings=settings,
                session_dir=session_ctx.session_dir if session_ctx is not None else None,
                duration_seconds=duration_s,
            )
            report_persisted = True
            self._hub.publish("task_cancelled", state.to_dict())
            raise
        except Exception as exc:
            state.status = "failed"
            state.finished_at = datetime.now(UTC).isoformat(timespec="milliseconds")
            state.error = str(exc)
            duration_s = round(max(0.0, (datetime.now(UTC) - started_monotonic).total_seconds()), 2)
            logger.exception("falha ao executar etapa", extra={"step": state.step, "steps": state.steps})
            _persist_session_report(
                state,
                settings=settings,
                session_dir=session_ctx.session_dir if session_ctx is not None else None,
                duration_seconds=duration_s,
            )
            report_persisted = True
            self._hub.publish(
                "task_failed",
                {
                    **state.to_dict(),
                    "duration_seconds": duration_s,
                },
            )
        finally:
            duration_s = round(max(0.0, (datetime.now(UTC) - started_monotonic).total_seconds()), 2)
            if not report_persisted:
                _persist_session_report(
                    state,
                    settings=settings,
                    session_dir=session_ctx.session_dir if session_ctx is not None else None,
                    duration_seconds=duration_s,
                )
            with JobRepository(settings.DB_PATH) as repo:
                hitl_after = repo.list_by_status(JobStatus.HITL_PENDING)
                new_hitl = [job for job in hitl_after if job.id not in hitl_before]
                pending_q_after = repo.list_form_questions(status="PENDING", limit=500)["items"]
                new_questions = [
                    q for q in pending_q_after if str(q["id"]) not in pending_q_before
                ]
                applied_after = repo.count_applied_today()
                expiring_jobs = list_expiring_jobs(repo, within_hours=48)
                summary = repo.get_pipeline_summary()

            for job in new_hitl:
                self._hub.publish(
                    "hitl_pending",
                    {
                        "job_id": job.id,
                        "title": job.title,
                        "company": job.company,
                        "source_platform": str(job.source_platform),
                        "hitl_reason": job.hitl_reason,
                        "hitl_url": job.hitl_url or job.canonical_url,
                    },
                )

            if new_questions:
                latest = new_questions[0]
                self._hub.publish(
                    "question_pending",
                    {
                        "count": len(new_questions),
                        "question_ids": [str(q["id"]) for q in new_questions],
                        "latest_question": latest.get("question_text"),
                        "last_company": latest.get("last_company"),
                        "job_id": latest.get("last_job_id"),
                    },
                )

            max_daily = int(settings.MAX_DAILY_APPLICATIONS)
            if (
                max_daily > 0
                and applied_after >= max_daily
                and (applied_before < max_daily or "apply" in state.steps)
            ):
                self._hub.publish(
                    "daily_limit_reached",
                    {
                        "applied_today": applied_after,
                        "max_daily_applications": max_daily,
                    },
                )

            if state.status == "completed" and expiring_jobs:
                self._hub.publish(
                    "expiring_jobs_alert",
                    {
                        "count": len(expiring_jobs),
                        "within_hours": 48,
                        "jobs": expiring_jobs[:10],
                    },
                )

            if state.status == "completed":
                self._hub.publish(
                    "task_finished",
                    {
                        **state.to_dict(),
                        "duration_seconds": duration_s,
                        "new_hitl_count": len(new_hitl),
                        "new_questions_count": len(new_questions),
                        "summary": summary,
                    },
                )
            else:
                self._hub.publish("db_updated", {"summary": summary})

            self._history.append(state)
            if len(self._history) > 30:
                self._history = self._history[-30:]

            if session_ctx is not None:
                close_session_logging()

    async def _execute_atomic_step(
        self,
        settings: Settings,
        repo: JobRepository,
        step: str,
        params: dict[str, Any],
    ) -> Any:
        max_emails = _opt_positive_int(params.get("max_emails"))
        max_jobs = _opt_positive_int(params.get("max_jobs"))
        concurrency = _opt_positive_int(params.get("concurrency"))
        mark_as_read = _opt_bool(params.get("mark_as_read"), default=True)
        headless = _opt_nullable_bool(params.get("headless"))
        dry_run = _opt_bool(params.get("dry_run"), default=False)
        auto_submit = _opt_bool(params.get("auto_submit"), default=False)
        retry_hitl = _opt_bool(params.get("retry_hitl"), default=False)
        retry_errors = _opt_bool(params.get("retry_errors"), default=False)
        job_id = _opt_str(params.get("job_id"))

        if step == "ingest":
            return await ingest_job_alerts(
                settings=settings,
                repository=repo,
                max_emails=max_emails,
                mark_as_read=mark_as_read,
            )
        if step == "fetch-jd":
            return await fetch_pending_jds(
                settings=settings,
                repository=repo,
                max_jobs=max_jobs,
                headless=headless,
                job_id=job_id,
            )
        if step == "triage":
            return await triage_fetched_jobs(
                settings=settings,
                repository=repo,
                max_jobs=max_jobs,
                concurrency=concurrency,
                job_id=job_id,
            )
        if step == "build-cv":
            return await build_resumes_for_triaged_jobs(
                settings=settings,
                repository=repo,
                max_jobs=max_jobs,
                job_id=job_id,
            )
        if step == "apply":
            return await apply_for_ready_jobs(
                settings=settings,
                repository=repo,
                max_jobs=max_jobs,
                job_id=job_id,
                dry_run=dry_run,
                auto_submit=auto_submit,
                interactive=False,
                retry_hitl=retry_hitl,
                retry_errors=retry_errors,
            )
        raise ValueError(f"Etapa atômica não suportada: {step!r}")

    async def _execute_steps(
        self,
        settings: Settings,
        display_step: str,
        steps: list[str],
        params: dict[str, Any],
    ) -> dict[str, Any]:
        with JobRepository(settings.DB_PATH) as repo:
            if display_step != "pipeline" and len(steps) == 1:
                rep = await self._execute_atomic_step(settings, repo, steps[0], params)
                return rep.as_dict()

            combined: dict[str, Any] = {}
            total = len(steps)
            for idx, atomic_step in enumerate(steps, start=1):
                logger.info(
                    "executando etapa da sequência",
                    extra={
                        "step": atomic_step,
                        "step_index": idx,
                        "step_total": total,
                        "job_id": params.get("job_id"),
                    },
                )
                rep = await self._execute_atomic_step(settings, repo, atomic_step, params)
                combined[_REPORT_KEY_MAP[atomic_step]] = rep.as_dict()

                if atomic_step == "fetch-jd" and getattr(rep, "aborted_by_auth_block", False):
                    combined["aborted_by_auth_block"] = True
                    combined["auth_block_reason"] = getattr(rep, "auth_block_reason", None)
                    break

            return combined


def _opt_positive_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("Parâmetro numérico deve ser um inteiro > 0")
    parsed = int(value)
    if parsed <= 0:
        raise ValueError("Parâmetro numérico deve ser > 0")
    return parsed


def _opt_bool(value: Any, *, default: bool) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "sim", "on"):
            return True
        if low in ("false", "0", "no", "nao", "não", "off"):
            return False
        raise ValueError(f"Parâmetro booleano inválido: {value!r}")
    return bool(value)


def _opt_nullable_bool(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    return _opt_bool(value, default=False)


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _normalize_step_params(raw: dict[str, Any]) -> dict[str, Any]:
    """Valida e normaliza parâmetros suportados antes de disparar a tarefa."""
    cleaned: dict[str, Any] = {}
    for int_key in ("max_emails", "max_jobs", "concurrency"):
        if int_key in raw:
            val = _opt_positive_int(raw.get(int_key))
            if val is not None:
                cleaned[int_key] = val
    if "mark_as_read" in raw and raw.get("mark_as_read") is not None:
        cleaned["mark_as_read"] = _opt_bool(raw.get("mark_as_read"), default=True)
    if "headless" in raw:
        headless_val = _opt_nullable_bool(raw.get("headless"))
        if headless_val is not None:
            cleaned["headless"] = headless_val
    for bool_key in ("dry_run", "auto_submit", "retry_hitl", "retry_errors"):
        if bool_key in raw and raw.get(bool_key) is not None:
            cleaned[bool_key] = _opt_bool(raw.get(bool_key), default=False)
    if "job_id" in raw:
        job_id = _opt_str(raw.get("job_id"))
        if job_id is not None:
            cleaned["job_id"] = job_id
    return cleaned


def _resolve_report_steps(state: TaskRunState) -> list[str]:
    """Resolve a lista canônica de etapas executadas para persistir em ``report.json``."""
    if state.steps:
        return [str(s) for s in state.steps]
    raw_param_steps = state.params.get("steps")
    if isinstance(raw_param_steps, list) and raw_param_steps:
        return [str(s) for s in raw_param_steps]
    step = (state.step or "").strip()
    if step in ("pipeline", "all"):
        return list(PIPELINE_STEPS)
    return [step] if step else []


def _persist_session_report(
    state: TaskRunState,
    *,
    settings: Settings,
    session_dir: Path | None,
    duration_seconds: float,
) -> Path | None:
    """Grava ``report.json`` atomicamente no diretório da sessão sem derrubar o pipeline."""
    target_dir = session_dir
    if target_dir is None and state.session_id:
        target_dir = settings.SESSION_LOGS_DIR / state.session_id
    if target_dir is None:
        return None

    report_status = "finished" if state.status == "completed" else state.status
    payload: dict[str, Any] = {
        "task_id": state.task_id,
        "session_id": state.session_id or target_dir.name,
        "step": state.step,
        "steps": _resolve_report_steps(state),
        "status": report_status,
        "started_at": state.started_at,
        "finished_at": state.finished_at or datetime.now(UTC).isoformat(timespec="milliseconds"),
        "duration_seconds": duration_seconds,
        "params": state.params,
        "report": state.report if state.report is not None else {},
        "error": state.error,
    }
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n"
        report_path = target_dir / "report.json"
        fd, tmp_name = tempfile.mkstemp(
            prefix=".report.",
            suffix=".json.tmp",
            dir=str(target_dir),
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
                fh.flush()
            os.replace(tmp_path, report_path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return report_path
    except Exception:
        logger.warning(
            "falha ao persistir report.json da sessão",
            extra={"session_id": state.session_id, "task_id": state.task_id},
            exc_info=True,
        )
        return None
