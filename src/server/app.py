"""Aplicação ASGI Starlette (REST + WebSocket) para a UI Tauri do job-agent."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import Any, Callable

import uvicorn
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from src.config import Settings, get_settings
from src.db import JobRepository
from src.llm.transports import (
    LLMProviderNotConfiguredError,
    LLMQuotaExhaustedError,
    LLMSubprocessTimeoutError,
)
from src.onboarding.profile_extractor import MAX_CONTEXT_DOCUMENTS
from src.resume.engine.ingestion import MAX_RESUME_UPLOAD_BYTES, ResumeIngestionError
from src.resume.matcher_bridge import ResumeMatcherError
from src.server.career_kit import (
    CareerKitConflictError,
    generate_job_cover_letter,
    generate_job_interview_prep,
    get_job_career_kit,
    render_job_cover_letter_pdf,
    save_job_cover_letter,
)
from src.server.events import EventHub
from src.server.fx import get_usd_brl_rate
from src.server.master_resumes import (
    MasterResumeConflictError,
    clear_master_resume_slot,
    extract_master_resume_slot,
    get_master_resume_slot,
    get_onboarding_recommended_models,
    ingest_master_resume_paste,
    ingest_master_resume_upload,
    list_master_resume_slots,
    render_master_resume_preview_html,
    render_master_resume_preview_pdf,
    translate_master_resume_slot,
    update_master_resume_slot,
)
from src.server.onboarding import (
    OnboardingConflictError,
    extract_onboarding_profile,
)
from src.server.runner import PipelineConflictError, PipelineRunner
from src.server.services import (
    DuplicateJobError,
    bulk_update_job_status,
    check_services_health,
    create_manual_job,
    dismiss_job_duplicate,
    fetch_openrouter_credits,
    find_possible_duplicate,
    get_accounts_status,
    launch_browser_session,
    list_expiring_jobs,
    list_jobs_filtered,
    list_sessions,
    normalize_manual_auto_run_steps,
    patch_env_settings,
    read_candidate_profile,
    read_public_settings,
    read_session_artifact,
    read_session_detail,
    read_session_logs,
    reexport_job_pdf_service,
    resolve_job_pdf_path,
    resolve_manual_job_url,
    restart_local_service,
    save_candidate_profile,
    serialize_job,
    start_local_service,
    stop_local_service,
    update_job_metadata,
    update_job_status,
)

logger = logging.getLogger("job_agent.server")


def _json_error(message: str, *, status_code: int = 400, details: Any = None) -> JSONResponse:
    body: dict[str, Any] = {"error": message}
    if details is not None:
        body["details"] = details
    return JSONResponse(body, status_code=status_code)


async def _read_json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw.strip():
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Payload JSON deve ser um objeto.")
    return parsed


def create_app(
    *,
    settings_provider: Callable[[], Settings] = get_settings,
    hub: EventHub | None = None,
    runner: PipelineRunner | None = None,
) -> Starlette:
    """Cria a aplicação Starlette configurada para uso local pelo Tauri."""
    event_hub = hub or EventHub()
    task_runner = runner or PipelineRunner(event_hub, settings_provider=settings_provider)

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        event_hub.bind_loop(asyncio.get_running_loop())
        try:
            yield
        finally:
            await task_runner.shutdown()

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "job-agent-server"})

    async def summary(_request: Request) -> JSONResponse:
        settings = settings_provider()
        with JobRepository(settings.DB_PATH) as repo:
            data = repo.get_pipeline_summary()
        data["max_daily_applications"] = settings.MAX_DAILY_APPLICATIONS
        return JSONResponse(data)

    async def list_platforms(_request: Request) -> JSONResponse:
        settings = settings_provider()
        with JobRepository(settings.DB_PATH) as repo:
            items = repo.list_platforms()
        return JSONResponse({"items": items})

    async def list_jobs(request: Request) -> JSONResponse:
        settings = settings_provider()
        qp = request.query_params
        try:
            limit = int(qp.get("limit", "50"))
            offset = int(qp.get("offset", "0"))
            with JobRepository(settings.DB_PATH) as repo:
                result = list_jobs_filtered(
                    repo,
                    status=qp.get("status"),
                    platform=qp.get("platform"),
                    query=qp.get("q"),
                    has_pdf=qp.get("has_pdf"),
                    tag=qp.get("tag"),
                    sort_by=qp.get("sort_by"),
                    sort_dir=qp.get("sort_dir"),
                    limit=limit,
                    offset=offset,
                )
            return JSONResponse(result)
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)

    async def post_create_job(request: Request) -> JSONResponse:
        settings = settings_provider()
        try:
            body = await _read_json_body(request)
            raw_url = body.get("url")
            resolve_redirects = bool(body.get("resolve_redirects", False))
            overwrite_existing = bool(body.get("overwrite_existing", False))
            auto_run_steps = normalize_manual_auto_run_steps(body.get("auto_run_steps"))

            target_url = (
                await resolve_manual_job_url(str(raw_url or ""), settings)
                if resolve_redirects
                else str(raw_url or "")
            )

            with JobRepository(settings.DB_PATH) as repo:
                result = create_manual_job(
                    repo,
                    url=target_url,
                    raw_jd=body.get("raw_jd"),
                    title=body.get("title"),
                    company=body.get("company"),
                    initial_status=body.get("initial_status"),
                    expires_at=body.get("expires_at"),
                    overwrite_existing=overwrite_existing,
                )
                db_summary = repo.get_pipeline_summary()
        except DuplicateJobError as exc:
            return JSONResponse(
                {
                    "error": str(exc),
                    "existing_job": exc.existing_job,
                },
                status_code=409,
            )
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

        job_id = str(result["job"]["id"])
        event_hub.publish(
            "db_updated",
            {
                "job_id": job_id,
                "action": "manual_created" if result["created"] else "manual_overwritten",
                "status": result["job"]["status"],
                "summary": db_summary,
            },
        )

        if auto_run_steps:
            try:
                task_state = await task_runner.start_steps(
                    auto_run_steps,
                    {"job_id": job_id},
                )
                result["task"] = task_state.to_dict()
            except PipelineConflictError as exc:
                result["task"] = None
                result["pipeline_warning"] = str(exc)

        status_code = 201 if result["created"] else 200
        return JSONResponse(result, status_code=status_code)

    async def get_job_detail(request: Request) -> JSONResponse:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        with JobRepository(settings.DB_PATH) as repo:
            job = repo.get_job(job_id)
            if job is None:
                return _json_error(f"Vaga não encontrada: {job_id}", status_code=404)
            dup_ref = find_possible_duplicate(repo, job)
        return JSONResponse(
            serialize_job(job, include_raw_jd=True, possible_duplicate_of=dup_ref)
        )

    async def patch_job_detail(request: Request) -> JSONResponse:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        try:
            body = await _read_json_body(request)
            with JobRepository(settings.DB_PATH) as repo:
                result = update_job_metadata(
                    repo,
                    job_id,
                    title=body.get("title"),
                    company=body.get("company"),
                    update_title="title" in body,
                    update_company="company" in body,
                )
                db_summary = repo.get_pipeline_summary()
        except KeyError:
            return _json_error(f"Vaga não encontrada: {job_id}", status_code=404)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

        event_hub.publish(
            "db_updated",
            {"job_id": job_id, "summary": db_summary},
        )
        return JSONResponse(result)

    async def post_job_status(request: Request) -> JSONResponse:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        try:
            body = await _read_json_body(request)
            status = str(body.get("status", "")).strip()
            if not status:
                return _json_error("Campo 'status' é obrigatório.", status_code=400)
            notes = str(body.get("notes", ""))
            with JobRepository(settings.DB_PATH) as repo:
                result = update_job_status(repo, job_id, status, notes=notes)
                db_summary = repo.get_pipeline_summary()
        except KeyError:
            return _json_error(f"Vaga não encontrada: {job_id}", status_code=404)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

        event_hub.publish(
            "db_updated",
            {"job_id": job_id, "status": status.upper(), "summary": db_summary},
        )
        return JSONResponse(result)

    async def post_bulk_job_status(request: Request) -> JSONResponse:
        settings = settings_provider()
        try:
            body = await _read_json_body(request)
            status = str(body.get("status", "")).strip()
            if not status:
                return _json_error("Campo 'status' é obrigatório.", status_code=400)
            notes = str(body.get("notes", ""))
            select_all_matching = bool(body.get("select_all_matching", False))
            with JobRepository(settings.DB_PATH) as repo:
                result = bulk_update_job_status(
                    repo,
                    status=status,
                    job_ids=body.get("job_ids"),
                    select_all_matching=select_all_matching,
                    filters=body.get("filters"),
                    exclude_ids=body.get("exclude_ids"),
                    notes=notes,
                )
                db_summary = repo.get_pipeline_summary()
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

        event_hub.publish(
            "db_updated",
            {
                "action": "bulk_status",
                "status": result["status"],
                "updated_count": result["updated_count"],
                "failed_count": result["failed_count"],
                "summary": db_summary,
            },
        )
        return JSONResponse(result)

    async def post_dismiss_duplicate(request: Request) -> JSONResponse:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        try:
            body = await _read_json_body(request)
            raw_dismissed = body.get("dismissed", True)
            if not isinstance(raw_dismissed, bool):
                raise ValueError("Campo 'dismissed' deve ser booleano.")
            with JobRepository(settings.DB_PATH) as repo:
                result = dismiss_job_duplicate(repo, job_id, dismissed=raw_dismissed)
                db_summary = repo.get_pipeline_summary()
        except KeyError:
            return _json_error(f"Vaga não encontrada: {job_id}", status_code=404)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

        event_hub.publish(
            "db_updated",
            {
                "job_id": job_id,
                "action": "duplicate_dismissed",
                "dismissed": raw_dismissed,
                "cleared_job_ids": result["cleared_job_ids"],
                "summary": db_summary,
            },
        )
        return JSONResponse(result)

    async def get_job_pdf(request: Request) -> Response:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        with JobRepository(settings.DB_PATH) as repo:
            job = repo.get_job(job_id)
        if job is None:
            return _json_error(f"Vaga não encontrada: {job_id}", status_code=404)
        pdf_path = resolve_job_pdf_path(settings, job)
        if pdf_path is None:
            return _json_error("PDF não encontrado ou fora do diretório permitido.", status_code=404)
        return FileResponse(
            pdf_path,
            media_type="application/pdf",
            filename=pdf_path.name,
            content_disposition_type="inline",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )

    async def reexport_job_pdf(request: Request) -> JSONResponse:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        try:
            body = await _read_json_body(request)
            allow_local_fallback = bool(body.get("allow_local_fallback", False))
            result = await reexport_job_pdf_service(
                settings,
                job_id,
                allow_local_fallback=allow_local_fallback,
            )
        except FileNotFoundError as exc:
            return _json_error(str(exc), status_code=404)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)
        except ResumeMatcherError as exc:
            return _json_error(str(exc), status_code=503)

        db_summary = result.pop("summary", None)
        event_hub.publish(
            "db_updated",
            {"job_id": job_id, "action": "pdf_reexported", "summary": db_summary},
        )
        return JSONResponse(result)

    async def job_career_kit_get(request: Request) -> JSONResponse:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        try:
            payload = get_job_career_kit(settings, job_id)
            return JSONResponse(payload)
        except FileNotFoundError as exc:
            return _json_error(str(exc), status_code=404)

    async def job_cover_letter_generate(request: Request) -> JSONResponse:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        try:
            body = await _read_json_body(request)
            model = body.get("model")
            provider = body.get("provider")
            language = body.get("language")
            custom_instructions = body.get("custom_instructions")
            injected_client = getattr(request.app.state, "career_kit_openai_client", None)
            injected_transport = getattr(request.app.state, "career_kit_llm_transport", None)
            payload = await generate_job_cover_letter(
                settings,
                job_id,
                model=str(model) if model is not None else None,
                provider=str(provider) if provider is not None else None,
                language=str(language) if language is not None else None,
                custom_instructions=(
                    str(custom_instructions) if custom_instructions is not None else None
                ),
                openai_client=injected_client,
                llm_transport=injected_transport,
            )
            with JobRepository(settings.DB_PATH) as repo:
                db_summary = repo.get_pipeline_summary()
            event_hub.publish(
                "db_updated",
                {
                    "job_id": job_id,
                    "action": "cover_letter_generated",
                    "summary": db_summary,
                },
            )
            return JSONResponse(payload)
        except FileNotFoundError as exc:
            return _json_error(str(exc), status_code=404)
        except (CareerKitConflictError, LLMProviderNotConfiguredError) as exc:
            return _json_error(str(exc), status_code=409)
        except LLMQuotaExhaustedError as exc:
            return _json_error(str(exc), status_code=429)
        except LLMSubprocessTimeoutError as exc:
            return _json_error(str(exc), status_code=504)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)
        except Exception as exc:
            logger.exception("Falha ao gerar cover letter para job_id=%s", job_id)
            return _json_error(
                f"Falha ao gerar carta de apresentação: {exc}", status_code=502
            )

    async def job_cover_letter_save(request: Request) -> JSONResponse:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        try:
            body = await _read_json_body(request)
            if "cover_letter" not in body:
                return _json_error("Campo 'cover_letter' é obrigatório.", status_code=400)
            payload = save_job_cover_letter(
                settings,
                job_id,
                cover_letter=str(body.get("cover_letter") or ""),
            )
            with JobRepository(settings.DB_PATH) as repo:
                db_summary = repo.get_pipeline_summary()
            event_hub.publish(
                "db_updated",
                {
                    "job_id": job_id,
                    "action": "cover_letter_saved",
                    "summary": db_summary,
                },
            )
            return JSONResponse(payload)
        except FileNotFoundError as exc:
            return _json_error(str(exc), status_code=404)
        except CareerKitConflictError as exc:
            return _json_error(str(exc), status_code=409)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    async def job_cover_letter_pdf(request: Request) -> Response:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        try:
            body = await _read_json_body(request)
            raw_cl = body.get("cover_letter")
            injected_renderer = getattr(request.app.state, "career_kit_pdf_renderer", None)
            pdf_bytes, filename = await render_job_cover_letter_pdf(
                settings,
                job_id,
                cover_letter=str(raw_cl) if raw_cl is not None else None,
                pdf_renderer=injected_renderer,
            )
            return Response(
                content=pdf_bytes,
                media_type="application/pdf",
                headers={
                    "Content-Disposition": f'inline; filename="{filename}"',
                    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                },
            )
        except FileNotFoundError as exc:
            return _json_error(str(exc), status_code=404)
        except CareerKitConflictError as exc:
            return _json_error(str(exc), status_code=409)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)
        except Exception as exc:
            logger.exception("Falha ao renderizar PDF de cover letter para job_id=%s", job_id)
            return _json_error(
                f"Falha ao renderizar PDF da carta de apresentação: {exc}",
                status_code=503,
            )

    async def job_interview_prep_generate(request: Request) -> JSONResponse:
        settings = settings_provider()
        job_id = request.path_params["job_id"]
        try:
            body = await _read_json_body(request)
            model = body.get("model")
            provider = body.get("provider")
            language = body.get("language")
            injected_client = getattr(request.app.state, "career_kit_openai_client", None)
            injected_transport = getattr(request.app.state, "career_kit_llm_transport", None)
            payload = await generate_job_interview_prep(
                settings,
                job_id,
                model=str(model) if model is not None else None,
                provider=str(provider) if provider is not None else None,
                language=str(language) if language is not None else None,
                openai_client=injected_client,
                llm_transport=injected_transport,
            )
            with JobRepository(settings.DB_PATH) as repo:
                db_summary = repo.get_pipeline_summary()
            event_hub.publish(
                "db_updated",
                {
                    "job_id": job_id,
                    "action": "interview_prep_generated",
                    "summary": db_summary,
                },
            )
            return JSONResponse(payload)
        except FileNotFoundError as exc:
            return _json_error(str(exc), status_code=404)
        except (CareerKitConflictError, LLMProviderNotConfiguredError) as exc:
            return _json_error(str(exc), status_code=409)
        except LLMQuotaExhaustedError as exc:
            return _json_error(str(exc), status_code=429)
        except LLMSubprocessTimeoutError as exc:
            return _json_error(str(exc), status_code=504)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)
        except Exception as exc:
            logger.exception("Falha ao gerar interview prep para job_id=%s", job_id)
            return _json_error(
                f"Falha ao gerar preparação para entrevista: {exc}", status_code=502
            )

    async def pipeline_status(_request: Request) -> JSONResponse:
        return JSONResponse(task_runner.get_status())

    async def pipeline_run(request: Request) -> JSONResponse:
        try:
            body = await _read_json_body(request)
            raw_steps = body.get("steps")
            params = {k: v for k, v in body.items() if k not in ("step", "steps")}
            if raw_steps is not None:
                if not isinstance(raw_steps, list) or not raw_steps:
                    return _json_error(
                        "Campo 'steps' deve ser uma lista não vazia.", status_code=400
                    )
                state = await task_runner.start_steps([str(s) for s in raw_steps], params)
            else:
                step = str(body.get("step", "")).strip()
                if not step:
                    return _json_error("Campo 'step' é obrigatório.", status_code=400)
                state = await task_runner.start_step(step, params)
            return JSONResponse(state.to_dict(), status_code=202)
        except PipelineConflictError as exc:
            return _json_error(str(exc), status_code=409)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    async def pipeline_cancel(_request: Request) -> JSONResponse:
        result = await task_runner.cancel()
        return JSONResponse(result)

    async def sessions_list(request: Request) -> JSONResponse:
        settings = settings_provider()
        try:
            limit = int(request.query_params.get("limit", "30"))
        except ValueError:
            return _json_error("Parâmetro 'limit' inválido.", status_code=400)
        return JSONResponse({"items": list_sessions(settings, limit=limit)})

    def _parse_bool_qp(raw: str | None, *, default: bool = False) -> bool:
        if raw is None or not raw.strip():
            return default
        low = raw.strip().lower()
        if low in ("true", "1", "yes", "sim", "on"):
            return True
        if low in ("false", "0", "no", "nao", "não", "off"):
            return False
        raise ValueError(f"Parâmetro booleano inválido: {raw!r}")

    async def session_detail(request: Request) -> JSONResponse:
        settings = settings_provider()
        session_id = request.path_params["session_id"]
        qp = request.query_params
        try:
            limit = int(qp.get("limit", "400"))
            offset = int(qp.get("offset", "0"))
            hide_noise = _parse_bool_qp(qp.get("hide_transport_noise"), default=False)
            data = read_session_detail(
                settings,
                session_id,
                limit=limit,
                offset=offset,
                level=qp.get("level"),
                q=qp.get("q"),
                hide_transport_noise=hide_noise,
            )
            return JSONResponse(data)
        except FileNotFoundError:
            return _json_error(f"Sessão não encontrada: {session_id}", status_code=404)
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)

    async def session_logs(request: Request) -> JSONResponse:
        settings = settings_provider()
        session_id = request.path_params["session_id"]
        qp = request.query_params
        try:
            limit = int(qp.get("limit", "400"))
            offset = int(qp.get("offset", "0"))
            hide_noise = _parse_bool_qp(qp.get("hide_transport_noise"), default=False)
            data = read_session_logs(
                settings,
                session_id,
                limit=limit,
                offset=offset,
                level=qp.get("level"),
                q=qp.get("q"),
                hide_transport_noise=hide_noise,
            )
            return JSONResponse(data)
        except FileNotFoundError:
            return _json_error(f"Sessão não encontrada: {session_id}", status_code=404)
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)

    async def session_artifact(request: Request) -> JSONResponse:
        settings = settings_provider()
        session_id = request.path_params["session_id"]
        artifact_name = request.path_params["artifact_name"]
        try:
            payload = read_session_artifact(settings, session_id, artifact_name)
            return JSONResponse(payload)
        except FileNotFoundError:
            return _json_error(f"Artefato não encontrado: {artifact_name}", status_code=404)
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)

    async def get_profile(_request: Request) -> JSONResponse:
        settings = settings_provider()
        try:
            return JSONResponse(read_candidate_profile(settings))
        except FileNotFoundError:
            return _json_error("Arquivo de perfil (perfil.json) não encontrado.", status_code=404)
        except ValidationError as exc:
            return _json_error(
                "Perfil inválido.", status_code=422, details=exc.errors(include_url=False)
            )

    async def put_profile(request: Request) -> JSONResponse:
        settings = settings_provider()
        try:
            body = await _read_json_body(request)
            saved = save_candidate_profile(settings, body)
            return JSONResponse(saved)
        except ValidationError as exc:
            return _json_error(
                "Erro de validação do CandidateProfile.",
                status_code=422,
                details=exc.errors(include_url=False),
            )
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    async def get_settings_endpoint(_request: Request) -> JSONResponse:
        settings = settings_provider()
        return JSONResponse(read_public_settings(settings))

    async def patch_settings_endpoint(request: Request) -> JSONResponse:
        try:
            body = await _read_json_body(request)
            env_path = getattr(request.app.state, "env_path", None)
            updated = patch_env_settings(body, env_path=env_path)
            return JSONResponse(updated)
        except ValidationError as exc:
            return _json_error(
                "Configuração inválida.", status_code=422, details=exc.errors(include_url=False)
            )
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    async def accounts_status(_request: Request) -> JSONResponse:
        settings = settings_provider()
        return JSONResponse(get_accounts_status(settings))

    async def services_status(_request: Request) -> JSONResponse:
        settings = settings_provider()
        return JSONResponse(await check_services_health(settings))

    async def services_start(request: Request) -> JSONResponse:
        settings = settings_provider()
        try:
            body = await _read_json_body(request)
            service = str(body.get("service", "")).strip()
            if not service:
                return _json_error("Campo 'service' é obrigatório.", status_code=400)
            result = await start_local_service(settings, service)
            return JSONResponse(result)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    async def services_stop(request: Request) -> JSONResponse:
        settings = settings_provider()
        try:
            body = await _read_json_body(request)
            service = str(body.get("service", "")).strip()
            if not service:
                return _json_error("Campo 'service' é obrigatório.", status_code=400)
            force = bool(body.get("force", False))
            result = await stop_local_service(settings, service, force=force)
            return JSONResponse(result)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    async def services_restart(request: Request) -> JSONResponse:
        settings = settings_provider()
        try:
            body = await _read_json_body(request)
            service = str(body.get("service", "")).strip()
            if not service:
                return _json_error("Campo 'service' é obrigatório.", status_code=400)
            force = bool(body.get("force", False))
            result = await restart_local_service(settings, service, force=force)
            return JSONResponse(result)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    async def list_questions(request: Request) -> JSONResponse:
        settings = settings_provider()
        qp = request.query_params
        try:
            limit = int(qp.get("limit", "100"))
            offset = int(qp.get("offset", "0"))
            with JobRepository(settings.DB_PATH) as repo:
                result = repo.list_form_questions(
                    status=qp.get("status"),
                    query=qp.get("q"),
                    category=qp.get("category"),
                    limit=limit,
                    offset=offset,
                )
            return JSONResponse(result)
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)

    async def create_question(request: Request) -> JSONResponse:
        settings = settings_provider()
        try:
            body = await _read_json_body(request)
            question_text = str(body.get("question_text", "")).strip()
            if not question_text:
                return _json_error("Campo 'question_text' é obrigatório.", status_code=400)
            with JobRepository(settings.DB_PATH) as repo:
                created = repo.create_form_question(
                    question_text,
                    answer=body.get("answer"),
                    category=body.get("category"),
                    language=body.get("language"),
                    status=body.get("status"),
                )
                db_summary = repo.get_pipeline_summary()
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

        event_hub.publish(
            "db_updated",
            {"question_id": created["id"], "summary": db_summary},
        )
        return JSONResponse(created, status_code=201)

    async def patch_question(request: Request) -> JSONResponse:
        settings = settings_provider()
        question_id = request.path_params["question_id"]
        try:
            body = await _read_json_body(request)
            with JobRepository(settings.DB_PATH) as repo:
                updated = repo.update_form_question(
                    question_id,
                    question_text=body["question_text"] if "question_text" in body else None,
                    answer=body.get("answer"),
                    category=body.get("category"),
                    language=body.get("language"),
                    status=body.get("status"),
                    update_answer="answer" in body,
                    update_category="category" in body,
                    update_language="language" in body,
                )
                if updated is None:
                    return _json_error(f"Pergunta não encontrada: {question_id}", status_code=404)
                db_summary = repo.get_pipeline_summary()
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

        event_hub.publish(
            "db_updated",
            {"question_id": question_id, "summary": db_summary},
        )
        return JSONResponse(updated)

    async def delete_question(request: Request) -> JSONResponse:
        settings = settings_provider()
        question_id = request.path_params["question_id"]
        with JobRepository(settings.DB_PATH) as repo:
            deleted = repo.delete_form_question(question_id)
            if not deleted:
                return _json_error(f"Pergunta não encontrada: {question_id}", status_code=404)
            db_summary = repo.get_pipeline_summary()

        event_hub.publish(
            "db_updated",
            {"question_id": question_id, "deleted": True, "summary": db_summary},
        )
        return JSONResponse({"deleted": True, "id": question_id})

    async def costs_summary(request: Request) -> JSONResponse:
        settings = settings_provider()
        qp = request.query_params
        try:
            with JobRepository(settings.DB_PATH) as repo:
                data = repo.get_costs_summary(
                    date_from=qp.get("date_from"),
                    date_to=qp.get("date_to"),
                    model=qp.get("model"),
                    stage=qp.get("stage"),
                    group_by=qp.get("group_by") or "day",
                )
            return JSONResponse(data)
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)

    async def costs_events(request: Request) -> JSONResponse:
        settings = settings_provider()
        qp = request.query_params
        try:
            limit = int(qp.get("limit", "100"))
            offset = int(qp.get("offset", "0"))
            with JobRepository(settings.DB_PATH) as repo:
                data = repo.list_llm_usage_events(
                    date_from=qp.get("date_from"),
                    date_to=qp.get("date_to"),
                    model=qp.get("model"),
                    stage=qp.get("stage"),
                    session_id=qp.get("session_id"),
                    limit=limit,
                    offset=offset,
                )
            return JSONResponse(data)
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)

    async def costs_backfill(_request: Request) -> JSONResponse:
        settings = settings_provider()
        sessions_dir = (
            settings.SESSION_LOGS_DIR
            if settings.SESSION_LOGS_DIR.exists()
            else settings.DATA_DIR / "logs" / "sessions"
        )
        with JobRepository(settings.DB_PATH) as repo:
            stats = repo.backfill_llm_usage_from_sessions(sessions_dir)
        return JSONResponse(stats)

    async def costs_openrouter_credits(_request: Request) -> JSONResponse:
        settings = settings_provider()
        data = await fetch_openrouter_credits(settings)
        return JSONResponse(data)

    async def costs_fx_rate(_request: Request) -> JSONResponse:
        settings = settings_provider()
        data = await get_usd_brl_rate(settings)
        return JSONResponse(data)

    async def browser_launch(request: Request) -> JSONResponse:
        settings = settings_provider()
        try:
            body = await _read_json_body(request)
            result = launch_browser_session(
                settings,
                url=str(body.get("url") or "https://www.linkedin.com/jobs/"),
                cdp_port=body.get("cdp_port"),
            )
            return JSONResponse(result)
        except FileNotFoundError as exc:
            return _json_error(str(exc), status_code=400)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    # ------------------------------------------------------------------ #
    # Master CVs (FUT-2 — Slots PT-BR e EN)
    # ------------------------------------------------------------------ #
    async def master_resumes_list(_request: Request) -> JSONResponse:
        settings = settings_provider()
        with JobRepository(settings.DB_PATH) as repo:
            payload = list_master_resume_slots(repo, settings)
        return JSONResponse(payload)

    async def master_resume_detail(request: Request) -> JSONResponse:
        settings = settings_provider()
        slot = request.path_params["slot"]
        try:
            with JobRepository(settings.DB_PATH) as repo:
                payload = get_master_resume_slot(repo, slot)
            return JSONResponse(payload)
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)

    async def master_resume_upload(request: Request) -> JSONResponse:
        settings = settings_provider()
        slot = request.path_params["slot"]
        try:
            form = await request.form()
        except Exception as exc:
            return _json_error(
                f"Falha ao processar formulário multipart: {exc}",
                status_code=400,
            )

        try:
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                return _json_error(
                    "Campo 'file' obrigatório no upload multipart.",
                    status_code=400,
                )
            filename = str(getattr(upload, "filename", "") or "")
            raw_title = form.get("title")
            title = (
                str(raw_title).strip()
                if isinstance(raw_title, str) and raw_title.strip()
                else None
            )

            data = await upload.read(MAX_RESUME_UPLOAD_BYTES + 1)
            if len(data) > MAX_RESUME_UPLOAD_BYTES:
                max_mb = MAX_RESUME_UPLOAD_BYTES // (1024 * 1024)
                return _json_error(
                    f"O arquivo excede o tamanho máximo permitido de {max_mb} MB.",
                    status_code=413,
                    details={"code": "file_too_large"},
                )
            with JobRepository(settings.DB_PATH) as repo:
                result = ingest_master_resume_upload(
                    repo,
                    slot=slot,
                    filename=filename,
                    data=data,
                    title=title,
                )
            return JSONResponse(result, status_code=200)
        except ResumeIngestionError as exc:
            status = 413 if exc.code == "file_too_large" else 400
            return _json_error(str(exc), status_code=status, details={"code": exc.code})
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)
        finally:
            await form.close()

    async def master_resume_paste(request: Request) -> JSONResponse:
        settings = settings_provider()
        slot = request.path_params["slot"]
        try:
            body = await _read_json_body(request)
            text = body.get("text")
            if not isinstance(text, str):
                return _json_error("Campo 'text' (string) é obrigatório.", status_code=400)
            raw_title = body.get("title")
            title = str(raw_title).strip() if isinstance(raw_title, str) and raw_title.strip() else None
            raw_fname = body.get("source_filename")
            source_filename = (
                str(raw_fname).strip() if isinstance(raw_fname, str) and raw_fname.strip() else None
            )
            with JobRepository(settings.DB_PATH) as repo:
                result = ingest_master_resume_paste(
                    repo,
                    slot=slot,
                    text=text,
                    title=title,
                    source_filename=source_filename,
                )
            return JSONResponse(result, status_code=200)
        except ResumeIngestionError as exc:
            return _json_error(str(exc), status_code=400, details={"code": exc.code})
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    async def onboarding_recommended_models(request: Request) -> JSONResponse:
        settings = settings_provider()
        task = request.query_params.get("task", "resume_extraction")
        try:
            payload = get_onboarding_recommended_models(settings, task=task)
            return JSONResponse(payload, status_code=200)
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)

    async def onboarding_extract_profile(request: Request) -> JSONResponse:
        settings = settings_provider()
        content_type = (request.headers.get("content-type") or "").lower()
        master_slot: str | None = None
        resume_upload: tuple[str, bytes] | None = None
        resume_text: str | None = None
        context_uploads: list[tuple[str, bytes]] = []
        context_text: str | None = None
        model: str | None = None
        provider: str | None = None
        reasoning_mode: str | None = None

        form = None
        try:
            if "multipart/form-data" in content_type:
                try:
                    form = await request.form()
                except Exception as exc:
                    return _json_error(
                        f"Falha ao processar formulário multipart: {exc}",
                        status_code=400,
                    )

                def _form_str(key: str) -> str | None:
                    val = form.get(key)
                    if isinstance(val, str):
                        cleaned = val.strip()
                        return cleaned or None
                    return None

                master_slot = _form_str("master_slot")
                raw_resume_text = form.get("resume_text")
                if isinstance(raw_resume_text, str) and raw_resume_text.strip():
                    resume_text = raw_resume_text
                raw_context_text = form.get("context_text")
                if isinstance(raw_context_text, str) and raw_context_text.strip():
                    context_text = raw_context_text
                model = _form_str("model")
                provider = _form_str("provider")
                reasoning_mode = _form_str("reasoning_mode")

                resume_file = form.get("resume_file")
                if resume_file is not None and hasattr(resume_file, "read"):
                    fname = str(getattr(resume_file, "filename", "") or "")
                    data = await resume_file.read(MAX_RESUME_UPLOAD_BYTES + 1)
                    if len(data) > MAX_RESUME_UPLOAD_BYTES:
                        max_mb = MAX_RESUME_UPLOAD_BYTES // (1024 * 1024)
                        return _json_error(
                            f"O currículo avulso excede o tamanho máximo permitido de {max_mb} MB.",
                            status_code=413,
                            details={"code": "file_too_large"},
                        )
                    resume_upload = (fname, data)

                raw_context_files = [
                    item
                    for item in form.getlist("context_files")
                    if item is not None and hasattr(item, "read")
                ]
                if len(raw_context_files) > MAX_CONTEXT_DOCUMENTS:
                    return _json_error(
                        f"É permitido anexar no máximo {MAX_CONTEXT_DOCUMENTS} documentos complementares.",
                        status_code=400,
                        details={"code": "too_many_context_documents"},
                    )
                for ctx_file in raw_context_files:
                    fname = str(getattr(ctx_file, "filename", "") or "")
                    data = await ctx_file.read(MAX_RESUME_UPLOAD_BYTES + 1)
                    if len(data) > MAX_RESUME_UPLOAD_BYTES:
                        max_mb = MAX_RESUME_UPLOAD_BYTES // (1024 * 1024)
                        return _json_error(
                            f"O documento '{fname or 'anexo'}' excede o tamanho máximo permitido de {max_mb} MB.",
                            status_code=413,
                            details={"code": "file_too_large"},
                        )
                    context_uploads.append((fname, data))
            else:
                body = await _read_json_body(request)
                raw_slot = body.get("master_slot")
                if isinstance(raw_slot, str) and raw_slot.strip():
                    master_slot = raw_slot.strip()
                raw_rt = body.get("resume_text")
                if isinstance(raw_rt, str) and raw_rt.strip():
                    resume_text = raw_rt
                raw_ct = body.get("context_text")
                if isinstance(raw_ct, str) and raw_ct.strip():
                    context_text = raw_ct
                raw_model = body.get("model")
                if isinstance(raw_model, str) and raw_model.strip():
                    model = raw_model.strip()
                raw_provider = body.get("provider")
                if isinstance(raw_provider, str) and raw_provider.strip():
                    provider = raw_provider.strip()
                raw_reasoning = body.get("reasoning_mode")
                if isinstance(raw_reasoning, str) and raw_reasoning.strip():
                    reasoning_mode = raw_reasoning.strip()

            injected_client = getattr(
                request.app.state, "onboarding_openai_client", None
            ) or getattr(request.app.state, "master_resume_openai_client", None)
            injected_transport = getattr(
                request.app.state, "onboarding_llm_transport", None
            ) or getattr(request.app.state, "master_resume_llm_transport", None)
            with JobRepository(settings.DB_PATH) as repo:
                result = await extract_onboarding_profile(
                    repo,
                    settings,
                    master_slot=master_slot,
                    resume_upload=resume_upload,
                    resume_text=resume_text,
                    context_uploads=context_uploads,
                    context_text=context_text,
                    model=model,
                    provider=provider,
                    reasoning_mode=reasoning_mode,
                    openai_client=injected_client,
                    llm_transport=injected_transport,
                )
            return JSONResponse(result, status_code=200)
        except ResumeIngestionError as exc:
            status = 413 if exc.code == "file_too_large" else 400
            return _json_error(str(exc), status_code=status, details={"code": exc.code})
        except (OnboardingConflictError, LLMProviderNotConfiguredError) as exc:
            return _json_error(str(exc), status_code=409)
        except LLMQuotaExhaustedError as exc:
            return _json_error(str(exc), status_code=429)
        except LLMSubprocessTimeoutError as exc:
            return _json_error(str(exc), status_code=504)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)
        except Exception as exc:
            logger.exception("falha ao extrair perfil de onboarding")
            return _json_error(
                f"Falha ao extrair perfil de candidato: {exc}",
                status_code=502,
            )
        finally:
            if form is not None:
                await form.close()

    async def master_resume_extract(request: Request) -> JSONResponse:
        settings = settings_provider()
        slot = request.path_params["slot"]
        try:
            body = await _read_json_body(request)
            raw_model = body.get("model")
            model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
            raw_provider = body.get("provider")
            provider = (
                str(raw_provider).strip()
                if isinstance(raw_provider, str) and raw_provider.strip()
                else None
            )
            raw_reasoning = body.get("reasoning_mode")
            reasoning_mode = (
                str(raw_reasoning).strip()
                if isinstance(raw_reasoning, str) and raw_reasoning.strip()
                else None
            )
            injected_client = getattr(request.app.state, "master_resume_openai_client", None)
            injected_transport = getattr(request.app.state, "master_resume_llm_transport", None)
            with JobRepository(settings.DB_PATH) as repo:
                result = await extract_master_resume_slot(
                    repo,
                    settings,
                    slot=slot,
                    model=model,
                    provider=provider,
                    reasoning_mode=reasoning_mode,
                    openai_client=injected_client,
                    llm_transport=injected_transport,
                )
            return JSONResponse(result, status_code=200)
        except (MasterResumeConflictError, LLMProviderNotConfiguredError) as exc:
            return _json_error(str(exc), status_code=409)
        except LLMQuotaExhaustedError as exc:
            return _json_error(str(exc), status_code=429)
        except LLMSubprocessTimeoutError as exc:
            return _json_error(str(exc), status_code=504)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)
        except Exception as exc:
            logger.exception("falha ao extrair Master CV estruturado para slot=%s", slot)
            return _json_error(
                f"Falha ao extrair Master CV estruturado: {exc}",
                status_code=502,
            )

    async def master_resume_translate(request: Request) -> JSONResponse:
        settings = settings_provider()
        slot = request.path_params["slot"]
        try:
            body = await _read_json_body(request)
            raw_model = body.get("model")
            model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
            raw_provider = body.get("provider")
            provider = (
                str(raw_provider).strip()
                if isinstance(raw_provider, str) and raw_provider.strip()
                else None
            )
            raw_reasoning = body.get("reasoning_mode")
            reasoning_mode = (
                str(raw_reasoning).strip()
                if isinstance(raw_reasoning, str) and raw_reasoning.strip()
                else None
            )
            injected_client = getattr(request.app.state, "master_resume_openai_client", None)
            injected_transport = getattr(request.app.state, "master_resume_llm_transport", None)
            with JobRepository(settings.DB_PATH) as repo:
                result = await translate_master_resume_slot(
                    repo,
                    settings,
                    target_slot=slot,
                    model=model,
                    provider=provider,
                    reasoning_mode=reasoning_mode,
                    openai_client=injected_client,
                    llm_transport=injected_transport,
                )
            return JSONResponse(result, status_code=200)
        except (MasterResumeConflictError, LLMProviderNotConfiguredError) as exc:
            return _json_error(str(exc), status_code=409)
        except LLMQuotaExhaustedError as exc:
            return _json_error(str(exc), status_code=429)
        except LLMSubprocessTimeoutError as exc:
            return _json_error(str(exc), status_code=504)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)
        except Exception as exc:
            logger.exception("falha ao traduzir Master CV para slot=%s", slot)
            return _json_error(
                f"Falha ao traduzir Master CV: {exc}",
                status_code=502,
            )

    async def llm_providers_status(_request: Request) -> JSONResponse:
        from src.llm.transports import probe_cli_providers

        settings = settings_provider()
        return JSONResponse(probe_cli_providers(settings), status_code=200)

    async def master_resume_update(request: Request) -> JSONResponse:
        settings = settings_provider()
        slot = request.path_params["slot"]
        try:
            body = await _read_json_body(request)
            structured_data = body.get("structured_data")
            template_settings = body.get("template_settings")
            raw_title = body.get("title")
            title = (
                str(raw_title).strip()
                if isinstance(raw_title, str) and raw_title.strip()
                else None
            )
            raw_mark_ready = body.get("mark_ready")
            if raw_mark_ready is not None and not isinstance(raw_mark_ready, bool):
                return _json_error(
                    "Campo 'mark_ready' deve ser booleano (true/false).",
                    status_code=400,
                )
            with JobRepository(settings.DB_PATH) as repo:
                result = update_master_resume_slot(
                    repo,
                    slot=slot,
                    structured_data=structured_data,
                    template_settings=template_settings,
                    title=title,
                    mark_ready=raw_mark_ready,
                )
            return JSONResponse(result, status_code=200)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    async def master_resume_preview_html(request: Request) -> JSONResponse:
        settings = settings_provider()
        slot = request.path_params["slot"]
        try:
            body = await _read_json_body(request)
            with JobRepository(settings.DB_PATH) as repo:
                result = render_master_resume_preview_html(
                    repo,
                    slot=slot,
                    structured_data=body.get("structured_data"),
                    template_settings=body.get("template_settings"),
                )
            return JSONResponse(result, status_code=200)
        except MasterResumeConflictError as exc:
            return _json_error(str(exc), status_code=409)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)

    async def master_resume_preview_pdf(request: Request) -> Response:
        settings = settings_provider()
        slot = request.path_params["slot"]
        try:
            body = await _read_json_body(request) if request.method == "POST" else {}
            injected_renderer = getattr(request.app.state, "master_resume_pdf_renderer", None)
            with JobRepository(settings.DB_PATH) as repo:
                pdf_bytes = await render_master_resume_preview_pdf(
                    repo,
                    settings,
                    slot=slot,
                    structured_data=body.get("structured_data"),
                    template_settings=body.get("template_settings"),
                    pdf_renderer=injected_renderer,
                )
            return Response(
                content=pdf_bytes,
                media_type="application/pdf",
                headers={
                    "Cache-Control": "no-store, no-cache, must-revalidate",
                    "Pragma": "no-cache",
                    "Content-Disposition": f'inline; filename="master_{slot.lower()}.pdf"',
                },
            )
        except MasterResumeConflictError as exc:
            return _json_error(str(exc), status_code=409)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_error(str(exc), status_code=400)
        except Exception as exc:
            logger.exception("falha ao gerar preview PDF do Master CV para slot=%s", slot)
            return _json_error(
                f"Falha ao renderizar preview PDF do Master CV: {exc}",
                status_code=502,
            )

    async def master_resume_delete(request: Request) -> JSONResponse:
        settings = settings_provider()
        slot = request.path_params["slot"]
        try:
            with JobRepository(settings.DB_PATH) as repo:
                result = clear_master_resume_slot(repo, slot)
            return JSONResponse(result, status_code=200)
        except ValueError as exc:
            return _json_error(str(exc), status_code=400)

    async def ws_events(websocket: WebSocket) -> None:
        await websocket.accept()
        queue = event_hub.subscribe()
        try:
            history_raw = websocket.query_params.get("history", "50")
            try:
                history_limit = max(0, min(int(history_raw), 250))
            except ValueError:
                history_limit = 50

            settings = settings_provider()
            with JobRepository(settings.DB_PATH) as repo:
                db_summary = repo.get_pipeline_summary()
                expiring_jobs = list_expiring_jobs(repo, within_hours=48)

            await websocket.send_json(
                {
                    "type": "hello",
                    "payload": {
                        "summary": db_summary,
                        "pipeline": task_runner.get_status(),
                        "recent_events": event_hub.recent_events(history_limit),
                        "expiring_jobs": expiring_jobs[:10],
                    },
                }
            )

            async def _drain_incoming() -> None:
                while True:
                    msg = await websocket.receive_text()
                    if msg.strip().lower() == "ping":
                        await websocket.send_json({"type": "pong"})

            receiver = asyncio.create_task(_drain_incoming())
            try:
                while True:
                    get_event = asyncio.create_task(queue.get())
                    done, _ = await asyncio.wait(
                        {get_event, receiver},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if receiver in done:
                        get_event.cancel()
                        break
                    event = get_event.result()
                    await websocket.send_json(event)
            finally:
                receiver.cancel()
                try:
                    await receiver
                except (asyncio.CancelledError, WebSocketDisconnect, Exception):
                    pass
        except WebSocketDisconnect:
            pass
        finally:
            event_hub.unsubscribe(queue)

    routes = [
        Route("/api/health", health, methods=["GET"]),
        Route("/api/summary", summary, methods=["GET"]),
        Route("/api/platforms", list_platforms, methods=["GET"]),
        Route("/api/jobs", list_jobs, methods=["GET"]),
        Route("/api/jobs", post_create_job, methods=["POST"]),
        Route("/api/jobs/bulk-status", post_bulk_job_status, methods=["POST"]),
        Route("/api/jobs/{job_id:str}", get_job_detail, methods=["GET"]),
        Route("/api/jobs/{job_id:str}", patch_job_detail, methods=["PATCH"]),
        Route("/api/jobs/{job_id:str}/status", post_job_status, methods=["POST"]),
        Route(
            "/api/jobs/{job_id:str}/dismiss-duplicate",
            post_dismiss_duplicate,
            methods=["POST"],
        ),
        Route("/api/jobs/{job_id:str}/pdf", get_job_pdf, methods=["GET"]),
        Route("/api/jobs/{job_id:str}/pdf/reexport", reexport_job_pdf, methods=["POST"]),
        Route("/api/jobs/{job_id:str}/career-kit", job_career_kit_get, methods=["GET"]),
        Route(
            "/api/jobs/{job_id:str}/cover-letter/generate",
            job_cover_letter_generate,
            methods=["POST"],
        ),
        Route(
            "/api/jobs/{job_id:str}/cover-letter",
            job_cover_letter_save,
            methods=["PUT"],
        ),
        Route(
            "/api/jobs/{job_id:str}/cover-letter/pdf",
            job_cover_letter_pdf,
            methods=["POST"],
        ),
        Route(
            "/api/jobs/{job_id:str}/interview-prep/generate",
            job_interview_prep_generate,
            methods=["POST"],
        ),
        Route("/api/pipeline/status", pipeline_status, methods=["GET"]),
        Route("/api/pipeline/run", pipeline_run, methods=["POST"]),
        Route("/api/pipeline/cancel", pipeline_cancel, methods=["POST"]),
        Route("/api/sessions", sessions_list, methods=["GET"]),
        Route("/api/sessions/{session_id:str}", session_detail, methods=["GET"]),
        Route("/api/sessions/{session_id:str}/logs", session_logs, methods=["GET"]),
        Route(
            "/api/sessions/{session_id:str}/artifacts/{artifact_name:str}",
            session_artifact,
            methods=["GET"],
        ),
        Route("/api/config/profile", get_profile, methods=["GET"]),
        Route("/api/config/profile", put_profile, methods=["PUT"]),
        Route(
            "/api/onboarding/recommended-models",
            onboarding_recommended_models,
            methods=["GET"],
        ),
        Route(
            "/api/onboarding/extract-profile",
            onboarding_extract_profile,
            methods=["POST"],
        ),
        Route("/api/master-resumes", master_resumes_list, methods=["GET"]),
        Route("/api/master-resumes/{slot:str}", master_resume_detail, methods=["GET"]),
        Route("/api/master-resumes/{slot:str}", master_resume_update, methods=["PUT"]),
        Route("/api/master-resumes/{slot:str}", master_resume_delete, methods=["DELETE"]),
        Route("/api/master-resumes/{slot:str}/upload", master_resume_upload, methods=["POST"]),
        Route("/api/master-resumes/{slot:str}/paste", master_resume_paste, methods=["POST"]),
        Route("/api/master-resumes/{slot:str}/extract", master_resume_extract, methods=["POST"]),
        Route("/api/master-resumes/{slot:str}/translate", master_resume_translate, methods=["POST"]),
        Route(
            "/api/master-resumes/{slot:str}/preview-html",
            master_resume_preview_html,
            methods=["POST"],
        ),
        Route(
            "/api/master-resumes/{slot:str}/preview-pdf",
            master_resume_preview_pdf,
            methods=["POST"],
        ),
        Route(
            "/api/master-resumes/{slot:str}/pdf",
            master_resume_preview_pdf,
            methods=["GET"],
        ),
        Route("/api/config/settings", get_settings_endpoint, methods=["GET"]),
        Route("/api/config/settings", patch_settings_endpoint, methods=["PATCH"]),
        Route("/api/llm/providers", llm_providers_status, methods=["GET"]),
        Route("/api/accounts/status", accounts_status, methods=["GET"]),
        Route("/api/services/status", services_status, methods=["GET"]),
        Route("/api/services/start", services_start, methods=["POST"]),
        Route("/api/services/stop", services_stop, methods=["POST"]),
        Route("/api/services/restart", services_restart, methods=["POST"]),
        Route("/api/questions", list_questions, methods=["GET"]),
        Route("/api/questions", create_question, methods=["POST"]),
        Route("/api/questions/{question_id:str}", patch_question, methods=["PATCH"]),
        Route("/api/questions/{question_id:str}", delete_question, methods=["DELETE"]),
        Route("/api/costs/summary", costs_summary, methods=["GET"]),
        Route("/api/costs/events", costs_events, methods=["GET"]),
        Route("/api/costs/backfill", costs_backfill, methods=["POST"]),
        Route("/api/costs/openrouter-credits", costs_openrouter_credits, methods=["GET"]),
        Route("/api/costs/fx-rate", costs_fx_rate, methods=["GET"]),
        Route("/api/browser/launch", browser_launch, methods=["POST"]),
        WebSocketRoute("/ws/events", ws_events),
    ]

    middleware = [
        Middleware(
            CORSMiddleware,
            allow_origin_regex=r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|tauri://localhost|https://tauri\.localhost)$",
            allow_methods=["*"],
            allow_headers=["*"],
        )
    ]

    _app = Starlette(routes=routes, middleware=middleware, lifespan=lifespan)
    _app.state.hub = event_hub
    _app.state.runner = task_runner
    _app.state.settings_provider = settings_provider
    _app.state.env_path = None
    return _app


def run_server(*, host: str = "127.0.0.1", port: int = 8788, log_level: str = "info") -> None:
    """Inicia o servidor ASGI local via Uvicorn."""
    app = create_app()
    uvicorn.run(app, host=host, port=port, log_level=log_level.lower())
