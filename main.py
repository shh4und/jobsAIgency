"""CLI do job-agent (Fases 1 e 2).

Subcomandos disponíveis:
    uv run main.py ingest    [--max-emails N] [--no-mark-read]
    uv run main.py fetch-jd  [--max-jobs N] [--headless | --no-headless]
    uv run main.py triage    [--max-jobs N] [--concurrency N]
    uv run main.py build-cv  [--max-jobs N]
    uv run main.py pipeline  [--max-emails N] [--max-jobs N] [--concurrency N] [--no-mark-read] [--headless | --no-headless]
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from pydantic import ValidationError

from src.agent.applicator import ApplicationError, ApplicationReport, apply_for_ready_jobs
from src.config import Settings, get_settings
from src.db import JobRepository
from src.ingestion.gmail_client import GmailAuthError, IngestionReport, ingest_job_alerts
from src.logging_utils import (
    SessionRunContext,
    close_session_logging,
    configure_logging,
    start_session_logging,
)
from src.mcp_server import run_mcp_stdio
from src.server.app import run_server
from src.resume.matcher_bridge import (
    PdfMigrationReport,
    ResumeBuildReport,
    ResumeMatcherError,
    build_resumes_for_triaged_jobs,
    migrate_resume_pdf_names,
)
from src.scraper.jd_extractor import ExtractionReport, fetch_pending_jds
from src.triage.classifier import TriageReport, triage_fetched_jobs

logger = logging.getLogger("job_agent.cli")

EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_CONFIG = 2


def _positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("deve ser um inteiro positivo")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="job-agent", description="Automação de candidaturas")
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    parser.add_argument("--log-format", default="text", choices=["text", "json"])
    parser.add_argument(
        "--no-session-log",
        action="store_true",
        help="Desativa a gravação do log DEBUG da sessão em data/logs/sessions/",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="Fase 1: Gmail (GMAIL_QUERY) -> SQLite")
    ingest.add_argument(
        "--max-emails",
        type=_positive_int,
        default=None,
        help="Limita a quantidade de e-mails processados",
    )
    ingest.add_argument(
        "--no-mark-read",
        action="store_true",
        help="Não marca e-mails como lidos (útil para testes)",
    )

    fetch_jd = sub.add_parser("fetch-jd", help="Fase 2.1: Playwright extrai raw_jd das vagas NEW")
    fetch_jd.add_argument(
        "--max-jobs",
        type=_positive_int,
        default=None,
        help="Limita a quantidade de vagas extraídas",
    )
    fetch_jd.add_argument(
        "--job-id",
        type=str,
        default=None,
        help="Processa apenas a vaga existente com este ID",
    )
    fetch_jd.add_argument(
        "--headless",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Sobrescreve HEADLESS do .env (ex.: --no-headless para depuração visual)",
    )

    triage = sub.add_parser("triage", help="Fase 2.2: Classifica vagas JD_FETCHED via OpenRouter")
    triage.add_argument(
        "--max-jobs",
        type=_positive_int,
        default=None,
        help="Limita a quantidade de vagas avaliadas",
    )
    triage.add_argument(
        "--job-id",
        type=str,
        default=None,
        help="Processa apenas a vaga existente com este ID",
    )
    triage.add_argument(
        "--concurrency",
        type=_positive_int,
        default=None,
        help="Limita a concorrência máxima do Estágio 2 (padrão: TRIAGE_CONCURRENCY)",
    )

    build_cv = sub.add_parser(
        "build-cv",
        help="Fase 2.3: Gera currículos PDF adaptados via Resume-Matcher para vagas TRIAGED_IN",
    )
    build_cv.add_argument(
        "--max-jobs",
        type=_positive_int,
        default=None,
        help="Limita a quantidade de currículos gerados",
    )
    build_cv.add_argument(
        "--job-id",
        type=str,
        default=None,
        help="Processa apenas a vaga existente com este ID",
    )

    pipeline = sub.add_parser(
        "pipeline",
        help="Executa o fluxo completo: ingest -> fetch-jd -> triage -> build-cv",
    )
    pipeline.add_argument(
        "--max-emails",
        type=_positive_int,
        default=None,
        help="Limita e-mails na etapa ingest",
    )
    pipeline.add_argument(
        "--max-jobs",
        type=_positive_int,
        default=None,
        help="Limita vagas por etapa subsequente",
    )
    pipeline.add_argument(
        "--concurrency",
        type=_positive_int,
        default=None,
        help="Limita a concorrência máxima na etapa triage (padrão: TRIAGE_CONCURRENCY)",
    )
    pipeline.add_argument(
        "--no-mark-read",
        action="store_true",
        help="Não marca e-mails como lidos na etapa ingest",
    )
    pipeline.add_argument(
        "--headless",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Sobrescreve HEADLESS do .env na etapa fetch-jd",
    )

    apply_cmd = sub.add_parser(
        "apply",
        help="Fase 3: Executa candidaturas (browser-use) para vagas CV_READY",
    )
    apply_cmd.add_argument(
        "--max-jobs",
        type=_positive_int,
        default=None,
        help="Limita a quantidade de vagas processadas",
    )
    apply_cmd.add_argument(
        "--auto-submit",
        action="store_true",
        help="Permite envio automático na tela final (padrão: HITL antes do envio)",
    )
    apply_cmd.add_argument(
        "--job-id",
        type=str,
        default=None,
        help="Processa apenas a vaga CV_READY com este ID",
    )
    apply_cmd.add_argument(
        "--dry-run",
        action="store_true",
        help="Monta o plano e o prompt completo sem abrir Chromium ou chamar OpenRouter",
    )
    apply_cmd.add_argument(
        "--retry-hitl",
        action="store_true",
        help="Inclui vagas em HITL_PENDING na fila do apply",
    )
    apply_cmd.add_argument(
        "--retry-errors",
        action="store_true",
        help="Inclui vagas em ERROR (com PDF gerado) na fila do apply",
    )
    apply_cmd.add_argument(
        "--no-interactive",
        action="store_true",
        help="Não pausa no terminal para resolver CAPTCHA/login; envia direto para HITL_PENDING",
    )

    sub.add_parser(
        "mcp",
        help="Inicia o servidor MCP determinístico em transporte stdio (job-agent-mcp)",
    )

    tool_cmd = sub.add_parser(
        "tool",
        add_help=False,
        help="Executa uma ferramenta determinística do Modo Coding Agent (job-agent-tool)",
    )
    tool_cmd.add_argument("tool_args", nargs=argparse.REMAINDER)

    serve_cmd = sub.add_parser(
        "serve",
        help="Inicia o servidor REST + WebSocket local para a interface desktop Tauri",
    )
    serve_cmd.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
        help="Endereço de escuta (padrão: 127.0.0.1)",
    )
    serve_cmd.add_argument(
        "--port",
        type=_positive_int,
        default=8788,
        help="Porta HTTP/WebSocket (padrão: 8788)",
    )

    status_cmd = sub.add_parser(
        "status",
        help="Fase 3: Exibe tabela resumida do banco e últimas vagas processadas",
    )
    status_cmd.add_argument(
        "--limit",
        type=_positive_int,
        default=10,
        help="Quantidade de vagas recentes listadas na auditoria (padrão: 10)",
    )

    migrate_pdf = sub.add_parser(
        "migrate-pdf-names",
        help="Renomeia PDFs existentes em data/resumes/ para o padrão humanizado e atualiza jobs.pdf_path",
    )
    migrate_mode = migrate_pdf.add_mutually_exclusive_group()
    migrate_mode.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Simula a renomeação sem modificar arquivos ou banco (padrão)",
    )
    migrate_mode.add_argument(
        "--apply",
        action="store_true",
        default=False,
        help="Aplica a renomeação no disco e atualiza jobs.pdf_path atomicamente",
    )

    return parser


def _format_db_totals(repo: JobRepository) -> dict[str, int]:
    return {status.value: count for status, count in repo.count_by_status().items()}


def _print_ingest_summary(report: IngestionReport) -> None:
    print(
        f"\n[ingest] E-mails lidos: {report.emails_processed}/{report.emails_found} "
        f"(marcados como lidos: {report.emails_marked_read}, falhas: {report.emails_failed})\n"
        f"[ingest] Links: {report.links_extracted} extraídos, {report.links_accepted} vagas, "
        f"{report.links_rejected} descartados, {report.links_failed} com erro\n"
        f"[ingest] Vagas únicas novas no SQLite: {report.jobs_inserted} "
        f"(duplicadas ignoradas: {report.jobs_duplicated})",
        file=sys.stderr,
    )


def _print_fetch_summary(report: ExtractionReport) -> None:
    extra = (
        f" | ABORTADO POR LOGIN/CAPTCHA: {report.auth_block_reason}"
        if report.aborted_by_auth_block
        else ""
    )
    print(
        f"\n[fetch-jd] Pendentes: {report.jobs_pending} | Extraídas (JD_FETCHED): "
        f"{report.jobs_fetched} | Descartadas por título (TRIAGED_OUT): "
        f"{report.jobs_triaged_out_title} | Encerradas (EXPIRED): {report.jobs_expired} | "
        f"Erros: {report.jobs_failed}{extra}",
        file=sys.stderr,
    )


def _print_triage_summary(report: TriageReport) -> None:
    post_llm_rules = max(0, report.auto_rejected_rules - report.stage0_rejected_rules)
    post_note = f", +{post_llm_rules} pós-LLM" if post_llm_rules else ""
    fail_open_note = (
        f", fail-open: {report.stage1_jev_fail_open}"
        if report.stage1_jev_fail_open
        else ""
    )
    print(
        f"\n[triage] Avaliadas: {report.jobs_evaluated} | Aprovadas (TRIAGED_IN): "
        f"{report.jobs_approved} | Rejeitadas (TRIAGED_OUT): {report.jobs_rejected} "
        f"(Stage 0 regras: {report.stage0_rejected_rules}{post_note} | "
        f"Stage 1 Jev: {report.stage1_jev_rejected}{fail_open_note}) | "
        f"Stage 2 TRIAGE_MODEL: {report.stage2_llm_evaluated} | "
        f"Erros: {report.jobs_failed}",
        file=sys.stderr,
    )


def _print_build_cv_summary(report: ResumeBuildReport) -> None:
    lines = [
        f"\n[build-cv] Pendentes: {report.jobs_pending} | PDFs prontos (CV_READY): "
        f"{report.cvs_built} (backend={report.exported_via_backend_pdf}, "
        f"local={report.rendered_locally_pdf}) | Erros: {report.jobs_failed}"
    ]
    for item in report.ats_scores:
        title = item.get("title") or item.get("job_id")
        score = item.get("ats_score")
        headline = item.get("headline_applied")
        missing = item.get("missing_keywords") or []
        sub = item.get("sub_scores") or {}
        parts = [f"  - {title}: ATS {score}/100"]
        if headline:
            parts.append(f"headline='{headline}'")
        if sub.get("title_match") is not None:
            parts.append(f"cargo={sub['title_match']}%")
        if sub.get("keyword_match") is not None:
            parts.append(f"keywords={sub['keyword_match']}%")
        if missing:
            parts.append(f"ausentes={', '.join(missing[:5])}")
        lines.append(" | ".join(parts))
    print("\n".join(lines), file=sys.stderr)


def _print_apply_summary(report: ApplicationReport, *, dry_run: bool) -> None:
    mode = "DRY-RUN" if dry_run else "LIVE"
    limit_note = " | LIMITE DIÁRIO ATINGIDO" if report.daily_limit_reached else ""
    already_note = (
        f" | Já candidatadas: {report.already_applied}"
        if report.already_applied
        else ""
    )
    expired_note = f" | Expiradas: {report.expired}" if report.expired else ""
    lines = [
        f"\n[apply:{mode}] Elegíveis: {report.jobs_ready} | "
        f"Enviadas (APPLIED): {report.applied}{already_note} | HITL: {report.hitl_pending}"
        f"{expired_note} | Dry-run: {report.dry_run_count} | Erros: {report.jobs_failed} | "
        f"Puladas (limite): {report.skipped_daily_limit}{limit_note}"
    ]
    for warning in report.session_health_warnings:
        lines.append(f"  - [aviso sessão ATS] {warning}")
    for plan in report.dry_run_plans:
        lines.append(
            f"  - [dry-run] {plan.get('title') or plan.get('job_id')} | "
            f"empresa={plan.get('company')} | pdf={plan.get('pdf_path')}"
        )
    print("\n".join(lines), file=sys.stderr)


def format_status_table(settings: Settings, repository: JobRepository, *, limit: int = 10) -> str:
    """Formata tabela resumida do banco e das últimas vagas processadas."""
    summary = repository.get_pipeline_summary()
    counts: dict[str, int] = summary["counts"]
    avg_match = f"{summary['avg_match_score']:.1f}" if summary["avg_match_score"] is not None else "-"
    avg_ats = f"{summary['avg_ats_score']:.1f}" if summary["avg_ats_score"] is not None else "-"

    lines = [
        f"=== job-agent status (total={summary['total_jobs']} | "
        f"aplicadas hoje={summary['applied_today']}/{settings.MAX_DAILY_APPLICATIONS} | "
        f"média match={avg_match} | média ATS={avg_ats}) ===",
        "Status        | Qtd",
        "--------------+-----",
    ]
    for status_name, count in counts.items():
        lines.append(f"{status_name:<13} | {count}")

    recent = repository.list_recent_jobs(limit=limit)
    if recent:
        lines.extend(
            [
                "",
                f"=== Últimas {len(recent)} vagas processadas ===",
                f"{'ID':<12} | {'Status':<12} | {'Match':>5} | {'ATS':>5} | {'Título / Empresa'}",
                f"{'-'*12}-+-{'-'*12}-+-{'-'*5}-+-{'-'*5}-+-{'-'*40}",
            ]
        )
        for job in recent:
            m_str = f"{job.match_score:.1f}" if job.match_score is not None else "-"
            a_str = f"{job.ats_score:.1f}" if job.ats_score is not None else "-"
            label = f"{job.title or '(sem título)'} @ {job.company or '(sem empresa)'}"
            lines.append(
                f"{job.id[:12]:<12} | {job.status.value:<12} | {m_str:>5} | {a_str:>5} | {label[:60]}"
            )
            if job.hitl_reason:
                lines.append(f"  -> HITL: {job.hitl_reason} ({job.hitl_url or job.canonical_url})")
    return "\n".join(lines)


async def _cmd_ingest(settings: Settings, args: argparse.Namespace) -> int:
    with JobRepository(settings.DB_PATH) as repo:
        report = await ingest_job_alerts(
            settings=settings,
            repository=repo,
            max_emails=args.max_emails,
            mark_as_read=not args.no_mark_read,
        )
        totals = _format_db_totals(repo)

    logger.info("ingestão concluída", extra={**report.as_dict(), "db_totals": totals})
    _print_ingest_summary(report)
    return EXIT_PARTIAL if report.emails_failed else EXIT_OK


async def _cmd_fetch_jd(settings: Settings, args: argparse.Namespace) -> int:
    with JobRepository(settings.DB_PATH) as repo:
        report = await fetch_pending_jds(
            settings=settings,
            repository=repo,
            max_jobs=args.max_jobs,
            headless=args.headless,
            job_id=getattr(args, "job_id", None),
        )
        totals = _format_db_totals(repo)

    logger.info("extração de JDs concluída", extra={**report.as_dict(), "db_totals": totals})
    _print_fetch_summary(report)
    if report.aborted_by_auth_block or report.jobs_failed:
        return EXIT_PARTIAL
    return EXIT_OK


async def _cmd_triage(settings: Settings, args: argparse.Namespace) -> int:
    with JobRepository(settings.DB_PATH) as repo:
        report = await triage_fetched_jobs(
            settings=settings,
            repository=repo,
            max_jobs=args.max_jobs,
            concurrency=getattr(args, "concurrency", None),
            job_id=getattr(args, "job_id", None),
        )
        totals = _format_db_totals(repo)

    logger.info("triagem concluída", extra={**report.as_dict(), "db_totals": totals})
    _print_triage_summary(report)
    return EXIT_PARTIAL if report.jobs_failed else EXIT_OK


async def _cmd_build_cv(settings: Settings, args: argparse.Namespace) -> int:
    with JobRepository(settings.DB_PATH) as repo:
        report = await build_resumes_for_triaged_jobs(
            settings=settings,
            repository=repo,
            max_jobs=args.max_jobs,
            job_id=getattr(args, "job_id", None),
        )
        totals = _format_db_totals(repo)

    logger.info("geração de CVs concluída", extra={**report.as_dict(), "db_totals": totals})
    _print_build_cv_summary(report)
    return EXIT_PARTIAL if report.jobs_failed else EXIT_OK


async def _cmd_apply(settings: Settings, args: argparse.Namespace) -> int:
    interactive = sys.stdin.isatty() and not args.no_interactive
    with JobRepository(settings.DB_PATH) as repo:
        report = await apply_for_ready_jobs(
            settings=settings,
            repository=repo,
            max_jobs=args.max_jobs,
            job_id=args.job_id,
            dry_run=args.dry_run,
            auto_submit=args.auto_submit,
            interactive=interactive,
            retry_hitl=args.retry_hitl,
            retry_errors=args.retry_errors,
        )
        totals = _format_db_totals(repo)

    logger.info("execução de candidaturas concluída", extra={**report.as_dict(), "db_totals": totals})
    _print_apply_summary(report, dry_run=args.dry_run)
    return EXIT_PARTIAL if report.jobs_failed else EXIT_OK


def _cmd_status(settings: Settings, args: argparse.Namespace) -> int:
    with JobRepository(settings.DB_PATH) as repo:
        print(format_status_table(settings, repo, limit=args.limit))
    return EXIT_OK


def _print_pdf_migration_summary(report: PdfMigrationReport) -> None:
    mode = "APPLY" if report.apply else "DRY-RUN"
    print(
        f"\n[migrate-pdf-names:{mode}] Total com PDF: {report.total_with_pdf} | "
        f"Planejados: {report.planned} | Renomeados: {report.renamed} | "
        f"Já migrados: {report.already_migrated} | Ausentes: {report.skipped_missing} | "
        f"Externos: {report.skipped_outside} | Erros: {report.errors}"
    )
    for item in report.items:
        if item.status in {"planned", "renamed", "error"}:
            old_name = item.old_path.rsplit("/", 1)[-1]
            new_name = item.new_path.rsplit("/", 1)[-1]
            suffix = f" [ERRO: {item.error}]" if item.error else ""
            print(f"  [{item.status}] {old_name} -> {new_name}{suffix}")


def _cmd_migrate_pdf_names(settings: Settings, args: argparse.Namespace) -> int:
    apply_changes = bool(getattr(args, "apply", False))
    with JobRepository(settings.DB_PATH) as repo:
        report = migrate_resume_pdf_names(settings, repo, apply=apply_changes)
    logger.info("migração de nomes de PDF concluída", extra=report.as_dict())
    _print_pdf_migration_summary(report)
    return EXIT_PARTIAL if report.errors else EXIT_OK


async def _cmd_pipeline(settings: Settings, args: argparse.Namespace) -> int:
    with JobRepository(settings.DB_PATH) as repo:
        ingest_rep = await ingest_job_alerts(
            settings=settings,
            repository=repo,
            max_emails=args.max_emails,
            mark_as_read=not args.no_mark_read,
        )
        _print_ingest_summary(ingest_rep)

        fetch_rep = await fetch_pending_jds(
            settings=settings,
            repository=repo,
            max_jobs=args.max_jobs,
            headless=args.headless,
        )
        _print_fetch_summary(fetch_rep)
        if fetch_rep.aborted_by_auth_block:
            logger.critical(
                "pipeline interrompido na etapa fetch-jd devido a bloqueio de login/CAPTCHA",
                extra={"reason": fetch_rep.auth_block_reason, "db_totals": _format_db_totals(repo)},
            )
            return EXIT_PARTIAL

        triage_rep = await triage_fetched_jobs(
            settings=settings,
            repository=repo,
            max_jobs=args.max_jobs,
            concurrency=getattr(args, "concurrency", None),
        )
        _print_triage_summary(triage_rep)

        cv_rep = await build_resumes_for_triaged_jobs(
            settings=settings,
            repository=repo,
            max_jobs=args.max_jobs,
        )
        _print_build_cv_summary(cv_rep)

        totals = _format_db_totals(repo)

    logger.info(
        "pipeline concluído",
        extra={
            "ingest": ingest_rep.as_dict(),
            "fetch_jd": fetch_rep.as_dict(),
            "triage": triage_rep.as_dict(),
            "build_cv": cv_rep.as_dict(),
            "db_totals": totals,
        },
    )
    print(f"\n[pipeline] Totais no banco: {totals}", file=sys.stderr)
    has_failures = any(
        (
            ingest_rep.emails_failed,
            fetch_rep.jobs_failed,
            triage_rep.jobs_failed,
            cv_rep.jobs_failed,
        )
    )
    return EXIT_PARTIAL if has_failures else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    import time as _time

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "tool":
        from src.tool_cli import main as run_tool_cli

        return run_tool_cli(raw_argv[1:])

    args = build_parser().parse_args(raw_argv)
    configure_logging(args.log_level, args.log_format)
    session_ctx: SessionRunContext | None = None
    started = _time.perf_counter()
    exit_code = EXIT_CONFIG
    try:
        settings = get_settings()
        if (
            settings.SESSION_LOGS_ENABLED
            and not getattr(args, "no_session_log", False)
            and args.command not in {"mcp", "status", "serve", "migrate-pdf-names"}
        ):
            session_ctx = start_session_logging(
                args.command,
                settings.SESSION_LOGS_DIR,
                stderr_level=args.log_level,
                stderr_fmt=args.log_format,
                file_level="DEBUG",
            )
            logger.info(
                "sessão iniciada",
                extra={
                    "session_id": session_ctx.session_id,
                    "command": args.command,
                    "jsonl_path": str(session_ctx.jsonl_path),
                    "cli_args": {
                        k: v
                        for k, v in vars(args).items()
                        if k not in {"log_level", "log_format", "no_session_log"}
                    },
                },
            )

        match args.command:
            case "ingest":
                exit_code = asyncio.run(_cmd_ingest(settings, args))
            case "fetch-jd":
                exit_code = asyncio.run(_cmd_fetch_jd(settings, args))
            case "triage":
                exit_code = asyncio.run(_cmd_triage(settings, args))
            case "build-cv":
                exit_code = asyncio.run(_cmd_build_cv(settings, args))
            case "pipeline":
                exit_code = asyncio.run(_cmd_pipeline(settings, args))
            case "apply":
                exit_code = asyncio.run(_cmd_apply(settings, args))
            case "mcp":
                run_mcp_stdio()
                exit_code = EXIT_OK
            case "serve":
                run_server(host=args.host, port=args.port, log_level=args.log_level)
                exit_code = EXIT_OK
            case "status":
                exit_code = _cmd_status(settings, args)
            case "migrate-pdf-names":
                exit_code = _cmd_migrate_pdf_names(settings, args)
        return exit_code
    except ValidationError as exc:
        logger.error("configuração inválida (.env)", extra={"errors": exc.errors(include_url=False)})
        return EXIT_CONFIG
    except (GmailAuthError, ResumeMatcherError, ApplicationError, FileNotFoundError) as exc:
        logger.error("erro de execução/configuração", extra={"error": str(exc)})
        return EXIT_CONFIG
    except KeyboardInterrupt:
        logger.warning("interrompido pelo usuário")
        exit_code = 130
        return 130
    finally:
        if session_ctx is not None:
            logger.info(
                "sessão finalizada",
                extra={
                    "session_id": session_ctx.session_id,
                    "command": args.command,
                    "exit_code": exit_code,
                    "duration_s": round(_time.perf_counter() - started, 3),
                },
            )
            print(f"[log] Sessão salva em: {session_ctx.jsonl_path}", file=sys.stderr)
        close_session_logging()


if __name__ == "__main__":
    sys.exit(main())
