"""CLI do job-agent (Fases 1 e 2).

Subcomandos disponíveis:
    uv run main.py ingest    [--max-emails N] [--no-mark-read]
    uv run main.py fetch-jd  [--max-jobs N] [--headless | --no-headless]
    uv run main.py triage    [--max-jobs N]
    uv run main.py build-cv  [--max-jobs N]
    uv run main.py pipeline  [--max-emails N] [--max-jobs N] [--no-mark-read] [--headless | --no-headless]
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from pydantic import ValidationError

from src.config import Settings, get_settings
from src.db import JobRepository
from src.ingestion.gmail_client import GmailAuthError, IngestionReport, ingest_job_alerts
from src.logging_utils import configure_logging
from src.resume.matcher_bridge import (
    ResumeBuildReport,
    ResumeMatcherError,
    build_resumes_for_triaged_jobs,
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
    print(
        f"\n[triage] Avaliadas: {report.jobs_evaluated} | Aprovadas (TRIAGED_IN): "
        f"{report.jobs_approved} | Rejeitadas (TRIAGED_OUT): {report.jobs_rejected} "
        f"(regras diretas: {report.auto_rejected_rules}) | Erros: {report.jobs_failed}",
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
        )
        totals = _format_db_totals(repo)

    logger.info("geração de CVs concluída", extra={**report.as_dict(), "db_totals": totals})
    _print_build_cv_summary(report)
    return EXIT_PARTIAL if report.jobs_failed else EXIT_OK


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
    args = build_parser().parse_args(argv)
    configure_logging(args.log_level, args.log_format)
    try:
        settings = get_settings()
        match args.command:
            case "ingest":
                return asyncio.run(_cmd_ingest(settings, args))
            case "fetch-jd":
                return asyncio.run(_cmd_fetch_jd(settings, args))
            case "triage":
                return asyncio.run(_cmd_triage(settings, args))
            case "build-cv":
                return asyncio.run(_cmd_build_cv(settings, args))
            case "pipeline":
                return asyncio.run(_cmd_pipeline(settings, args))
    except ValidationError as exc:
        logger.error("configuração inválida (.env)", extra={"errors": exc.errors(include_url=False)})
        return EXIT_CONFIG
    except (GmailAuthError, ResumeMatcherError, FileNotFoundError) as exc:
        logger.error("erro de execução/configuração", extra={"error": str(exc)})
        return EXIT_CONFIG
    except KeyboardInterrupt:
        logger.warning("interrompido pelo usuário")
        return 130
    return EXIT_CONFIG


if __name__ == "__main__":
    sys.exit(main())
