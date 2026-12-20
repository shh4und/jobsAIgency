"""Cliente Gmail (OAuth2) e orquestração do pipeline de ingestão da Fase 1.

Fluxo de ``ingest_job_alerts``:
    Gmail (label:vagas, não lidos) -> HTML MIME -> LinkResolver -> SQLite -> marcar como lido

A biblioteca ``google-api-python-client`` é síncrona (httplib2); as chamadas são
executadas via ``asyncio.to_thread`` para não bloquear o event loop durante a
resolução assíncrona de links. As chamadas ao Gmail são feitas sequencialmente
(``httplib2.Http`` não é thread-safe), então não há concorrência sobre o mesmo
objeto ``service``.
"""

from __future__ import annotations

import asyncio
import base64
import html as html_lib
import logging
import os
import re
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Self

from google.auth.exceptions import GoogleAuthError, RefreshError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from pydantic import ValidationError

from src.config import JobPosting, Settings
from src.db import JobRepository
from src.ingestion.link_resolver import LinkResolver

logger = logging.getLogger(__name__)

GMAIL_SCOPES: list[str] = ["https://www.googleapis.com/auth/gmail.modify"]
_API_RETRIES = 3
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"')\]]+")


class GmailAuthError(RuntimeError):
    """Falha irrecuperável de autenticação OAuth2."""


# --------------------------------------------------------------------------- #
# Autenticação
# --------------------------------------------------------------------------- #
def load_credentials(
    credentials_path: Path,
    token_path: Path,
    scopes: list[str] = GMAIL_SCOPES,
) -> Credentials:
    """Carrega/renova ``token.json`` ou executa o fluxo OAuth2 local (navegador)."""
    creds: Credentials | None = None

    if token_path.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_path), scopes)
        except (ValueError, OSError) as exc:
            logger.warning("token.json inválido; reautenticando", extra={"error": str(exc)})
            creds = None
        if creds is not None and not creds.has_scopes(scopes):
            logger.warning("token.json com escopos diferentes; reautenticando")
            creds = None

    if creds is not None and creds.valid:
        return creds

    if creds is not None and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_token(creds, token_path)
            logger.info("token OAuth2 renovado")
            return creds
        except RefreshError as exc:
            logger.warning("refresh token revogado/expirado; reautenticando",
                           extra={"error": str(exc)})
        except TransportError as exc:
            raise GmailAuthError(f"falha de rede ao renovar token: {exc}") from exc

    if not credentials_path.exists():
        raise GmailAuthError(
            f"credentials.json não encontrado em {credentials_path}. "
            "Baixe o OAuth Client ID (Desktop app) no Google Cloud Console."
        )

    try:
        flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), scopes)
        creds = flow.run_local_server(port=0, open_browser=True)
    except (ValueError, GoogleAuthError) as exc:
        raise GmailAuthError(f"falha no fluxo OAuth2: {exc}") from exc

    _save_token(creds, token_path)
    logger.info("token OAuth2 criado", extra={"token_path": str(token_path)})
    return creds


def _save_token(creds: Credentials, token_path: Path) -> None:
    token_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = token_path.with_suffix(".tmp")
    tmp.write_text(creds.to_json(), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(token_path)  # escrita atômica


# --------------------------------------------------------------------------- #
# Cliente Gmail
# --------------------------------------------------------------------------- #
class GmailClient:
    """Wrapper assíncrono mínimo sobre a Gmail API v1."""

    def __init__(self, service: Any, user_id: str = "me") -> None:
        self._service = service
        self._user_id = user_id

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        creds = load_credentials(settings.GMAIL_CREDENTIALS_PATH, settings.GMAIL_TOKEN_PATH)
        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        return cls(service)

    @property
    def _messages(self) -> Any:
        return self._service.users().messages()

    async def _execute(self, request: Any) -> dict[str, Any]:
        # num_retries aplica backoff exponencial em 429/5xx dentro da própria lib.
        return await asyncio.to_thread(request.execute, num_retries=_API_RETRIES)

    async def list_message_ids(self, query: str, max_results: int | None = None) -> list[str]:
        """IDs das mensagens que casam com ``query`` (com paginação)."""
        ids: list[str] = []
        page_token: str | None = None
        while True:
            page_size = 100 if max_results is None else min(100, max_results - len(ids))
            response = await self._execute(
                self._messages.list(
                    userId=self._user_id, q=query, maxResults=page_size, pageToken=page_token
                )
            )
            ids.extend(m["id"] for m in response.get("messages", []))
            page_token = response.get("nextPageToken")
            if not page_token or (max_results is not None and len(ids) >= max_results):
                return ids[:max_results] if max_results is not None else ids

    async def get_message(self, message_id: str) -> dict[str, Any]:
        return await self._execute(
            self._messages.get(userId=self._user_id, id=message_id, format="full")
        )

    async def mark_as_read(self, message_id: str) -> None:
        await self._execute(
            self._messages.modify(
                userId=self._user_id, id=message_id, body={"removeLabelIds": ["UNREAD"]}
            )
        )

    async def extract_html(self, message: dict[str, Any]) -> str | None:
        """Retorna o HTML do e-mail; se só houver text/plain, gera HTML com os links."""
        payload = message.get("payload") or {}
        html_parts: list[str] = []
        text_parts: list[str] = []
        for part in _iter_parts(payload):
            mime = (part.get("mimeType") or "").lower()
            if mime not in {"text/html", "text/plain"}:
                continue
            if part.get("filename"):  # anexos .html/.txt não são o corpo do e-mail
                continue
            raw = await self._part_bytes(message["id"], part)
            if raw is None:
                continue
            decoded = raw.decode(_part_charset(part), errors="replace")
            (html_parts if mime == "text/html" else text_parts).append(decoded)

        if html_parts:
            return "\n".join(html_parts)
        if text_parts:
            return _text_to_html("\n".join(text_parts))
        return None

    async def _part_bytes(self, message_id: str, part: dict[str, Any]) -> bytes | None:
        body = part.get("body") or {}
        data = body.get("data")
        if data is None and body.get("attachmentId"):
            # Corpos grandes vêm como "attachment" mesmo sendo a parte principal.
            attachment = await self._execute(
                self._messages.attachments().get(
                    userId=self._user_id, messageId=message_id, id=body["attachmentId"]
                )
            )
            data = attachment.get("data")
        if not data:
            return None
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _iter_parts(part: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield part
    for child in part.get("parts") or []:
        yield from _iter_parts(child)


def _part_charset(part: dict[str, Any]) -> str:
    for header in part.get("headers") or []:
        if header.get("name", "").lower() == "content-type":
            msg = Message()
            msg["content-type"] = header.get("value", "")
            charset = msg.get_content_charset()
            if charset:
                try:
                    "".encode(charset)
                    return charset
                except LookupError:
                    break
    return "utf-8"


def _text_to_html(text: str) -> str:
    links = (f'<a href="{html_lib.escape(u)}">{html_lib.escape(u)}</a>'
             for u in _URL_IN_TEXT_RE.findall(text))
    return "<html><body>" + "\n".join(links) + "</body></html>"


def get_header(message: dict[str, Any], name: str) -> str | None:
    for header in (message.get("payload") or {}).get("headers") or []:
        if header.get("name", "").lower() == name.lower():
            return header.get("value")
    return None


def parse_email_date(raw_date: str | None) -> str | None:
    """Converte o cabeçalho RFC 2822 ``Date`` do e-mail para data ISO ``YYYY-MM-DD``."""
    if not raw_date or not raw_date.strip():
        return None
    try:
        dt = parsedate_to_datetime(raw_date.strip())
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if dt is None:
        return None
    return dt.date().isoformat()


# --------------------------------------------------------------------------- #
# Pipeline de ingestão
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class IngestionReport:
    emails_found: int = 0
    emails_processed: int = 0
    emails_marked_read: int = 0
    emails_failed: int = 0
    emails_without_body: int = 0
    links_extracted: int = 0
    links_accepted: int = 0
    links_rejected: int = 0
    links_failed: int = 0
    jobs_inserted: int = 0
    jobs_duplicated: int = 0
    duration_s: float = 0.0
    inserted_by_platform: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


async def ingest_job_alerts(
    *,
    settings: Settings,
    repository: JobRepository,
    gmail: GmailClient | None = None,
    resolver: LinkResolver | None = None,
    max_emails: int | None = None,
    mark_as_read: bool = True,
) -> IngestionReport:
    """Executa a Fase 1: e-mails não lidos de ``label:vagas`` -> vagas únicas no SQLite.

    Um e-mail só é marcado como lido se o processamento terminar sem erro e
    não for o caso de *todos* os links terem falhado na resolução (indício de
    falha transitória de rede — o e-mail fica não lido para a próxima execução).
    """
    started = time.perf_counter()
    report = IngestionReport()
    gmail = gmail or await asyncio.to_thread(GmailClient.from_settings, settings)
    resolver = resolver or LinkResolver.from_settings(settings)

    message_ids = await gmail.list_message_ids(settings.GMAIL_QUERY, max_results=max_emails)
    report.emails_found = len(message_ids)
    logger.info("e-mails encontrados", extra={"query": settings.GMAIL_QUERY,
                                              "count": len(message_ids)})

    async with resolver:
        for message_id in message_ids:
            await _process_message(
                message_id, gmail=gmail, resolver=resolver, repository=repository,
                report=report, mark_as_read=mark_as_read,
            )

    report.duration_s = round(time.perf_counter() - started, 3)
    return report


async def _process_message(
    message_id: str,
    *,
    gmail: GmailClient,
    resolver: LinkResolver,
    repository: JobRepository,
    report: IngestionReport,
    mark_as_read: bool,
) -> None:
    log_ctx: dict[str, Any] = {"message_id": message_id}
    try:
        message = await gmail.get_message(message_id)
        log_ctx["subject"] = get_header(message, "Subject")
        html = await gmail.extract_html(message)

        if html is None:
            report.emails_without_body += 1
            logger.warning("e-mail sem corpo text/html ou text/plain", extra=log_ctx)
            inserted: list[JobPosting] = []
            should_mark = True
        else:
            result = await resolver.resolve_html(html)
            report.links_extracted += result.extracted
            report.links_accepted += len(result.accepted)
            report.links_rejected += len(result.rejected)
            report.links_failed += len(result.failed)

            email_posted_at = parse_email_date(get_header(message, "Date"))
            email_posted_source = "email_date" if email_posted_at else None

            jobs = [
                JobPosting(
                    canonical_url=link.canonical_url,
                    source_platform=link.platform,
                    posted_at=email_posted_at,
                    posted_at_source=email_posted_source,
                )
                for link in result.accepted
                if link.canonical_url
            ]
            inserted = repository.insert_jobs(jobs)
            report.jobs_inserted += len(inserted)
            report.jobs_duplicated += len(jobs) - len(inserted)
            for job in inserted:
                key = job.source_platform.value
                report.inserted_by_platform[key] = report.inserted_by_platform.get(key, 0) + 1

            should_mark = not result.all_failed
            log_ctx |= {
                "links_extracted": result.extracted, "accepted": len(result.accepted),
                "rejected": len(result.rejected), "failed": len(result.failed),
                "inserted": len(inserted),
            }

        report.emails_processed += 1
        if not should_mark:
            logger.warning("todos os links falharam; e-mail mantido como não lido", extra=log_ctx)
            report.emails_failed += 1
            return

        if mark_as_read:
            await gmail.mark_as_read(message_id)
            report.emails_marked_read += 1
        logger.info("e-mail processado", extra=log_ctx)

    except HttpError as exc:
        report.emails_failed += 1
        status = getattr(exc.resp, "status", None)
        logger.error("erro na Gmail API", extra={**log_ctx, "status": status, "error": str(exc)})
    except (TransportError, OSError, TimeoutError) as exc:
        report.emails_failed += 1
        logger.error("erro de rede ao acessar Gmail", extra={**log_ctx, "error": repr(exc)})
    except sqlite3.Error as exc:
        report.emails_failed += 1
        logger.error("erro no SQLite; e-mail mantido como não lido",
                     extra={**log_ctx, "error": repr(exc)})
    except (ValidationError, UnicodeError, ValueError) as exc:
        report.emails_failed += 1
        logger.error("erro ao processar conteúdo do e-mail",
                     extra={**log_ctx, "error": repr(exc)})
