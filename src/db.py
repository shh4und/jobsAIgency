"""Camada de persistência SQLite (``data/jobs.db``) sem ORM.

A chave primária ``id`` é o SHA-256 da ``canonical_url``; inserções usam
``INSERT OR IGNORE`` para deduplicar vagas repetidas entre alertas de LinkedIn,
Glassdoor, Indeed e agregadores.

Inclui migração automática idempotente para atualizar a constraint ``CHECK (status IN (...))``
e novas colunas em bancos ``jobs.db`` criados na Fase 1.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from src.config import (
    JobPosting,
    JobStatus,
    SourcePlatform,
    format_platform_label,
    normalize_platform,
    utcnow,
)

logger = logging.getLogger(__name__)

_STATUS_VALUES = ", ".join(f"'{s.value}'" for s in JobStatus)

_TABLE_BODY = f"""(
    id                   TEXT PRIMARY KEY CHECK (length(id) = 64),  -- sha256(canonical_url)
    canonical_url        TEXT NOT NULL UNIQUE,
    source_platform      TEXT NOT NULL,
    title                TEXT,
    company              TEXT,
    raw_jd               TEXT,
    status               TEXT NOT NULL DEFAULT 'NEW' CHECK (status IN ({_STATUS_VALUES})),
    match_score          REAL CHECK (match_score IS NULL OR match_score BETWEEN 0 AND 100),
    ats_score            REAL CHECK (ats_score IS NULL OR ats_score BETWEEN 0 AND 100),
    ats_details          TEXT,
    missing_requirements TEXT,
    triage_reasoning     TEXT,
    pdf_path             TEXT,
    hitl_reason          TEXT,
    hitl_url             TEXT,
    applied_at           TEXT,
    posted_at            TEXT,
    posted_at_source     TEXT,
    expires_at           TEXT,
    duplicate_dismissed  INTEGER NOT NULL DEFAULT 0,
    last_error           TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
)"""

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS jobs {_TABLE_BODY};
CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs (status, created_at);
"""

FORM_QUESTION_STATUSES: tuple[str, ...] = ("PENDING", "ANSWERED", "IGNORED")

_FORM_QUESTIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS form_questions (
    id                  TEXT PRIMARY KEY CHECK (length(id) = 64),
    normalized_question TEXT NOT NULL UNIQUE,
    question_text       TEXT NOT NULL,
    answer              TEXT,
    category            TEXT,
    language            TEXT,
    status              TEXT NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN ('PENDING', 'ANSWERED', 'IGNORED')),
    times_seen          INTEGER NOT NULL DEFAULT 1,
    last_job_id         TEXT,
    last_company        TEXT,
    first_seen_at       TEXT NOT NULL,
    last_seen_at        TEXT NOT NULL,
    answered_at         TEXT,
    updated_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_form_questions_status_seen
    ON form_questions (status, times_seen DESC, last_seen_at DESC);
"""

_FORM_QUESTIONS_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS form_questions_fts USING fts5(
    question_text,
    answer,
    category,
    content='form_questions',
    content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS form_questions_ai AFTER INSERT ON form_questions BEGIN
    INSERT INTO form_questions_fts(rowid, question_text, answer, category)
    VALUES (new.rowid, new.question_text, COALESCE(new.answer, ''), COALESCE(new.category, ''));
END;
CREATE TRIGGER IF NOT EXISTS form_questions_ad AFTER DELETE ON form_questions BEGIN
    INSERT INTO form_questions_fts(form_questions_fts, rowid, question_text, answer, category)
    VALUES ('delete', old.rowid, old.question_text, COALESCE(old.answer, ''), COALESCE(old.category, ''));
END;
CREATE TRIGGER IF NOT EXISTS form_questions_au AFTER UPDATE ON form_questions BEGIN
    INSERT INTO form_questions_fts(form_questions_fts, rowid, question_text, answer, category)
    VALUES ('delete', old.rowid, old.question_text, COALESCE(old.answer, ''), COALESCE(old.category, ''));
    INSERT INTO form_questions_fts(rowid, question_text, answer, category)
    VALUES (new.rowid, new.question_text, COALESCE(new.answer, ''), COALESCE(new.category, ''));
END;
"""

_FORM_QUESTION_COLUMNS = (
    "id, normalized_question, question_text, answer, category, language, "
    "status, times_seen, last_job_id, last_company, first_seen_at, "
    "last_seen_at, answered_at, updated_at"
)

_LLM_USAGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_usage_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT NOT NULL,
    session_id     TEXT,
    stage          TEXT NOT NULL,
    event_name     TEXT NOT NULL,
    job_id         TEXT,
    model          TEXT,
    provider       TEXT,
    input_tokens   INTEGER,
    output_tokens  INTEGER,
    cached_tokens  INTEGER,
    cost_usd       REAL NOT NULL,
    latency_ms     REAL,
    source_key     TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_llm_usage_ts ON llm_usage_events (ts);
CREATE INDEX IF NOT EXISTS idx_llm_usage_stage_ts ON llm_usage_events (stage, ts);
CREATE INDEX IF NOT EXISTS idx_llm_usage_model_ts ON llm_usage_events (model, ts);
CREATE INDEX IF NOT EXISTS idx_llm_usage_session ON llm_usage_events (session_id);
"""

_LLM_USAGE_COLUMNS = (
    "id, ts, session_id, stage, event_name, job_id, model, provider, "
    "input_tokens, output_tokens, cached_tokens, cost_usd, latency_ms, source_key"
)

MASTER_RESUME_SLOTS: tuple[str, ...] = ("pt", "en")

_RESUME_ENGINE_SCHEMA = """
CREATE TABLE IF NOT EXISTS master_resumes (
    slot              TEXT PRIMARY KEY CHECK (slot IN ('pt', 'en')),
    language          TEXT NOT NULL,
    title             TEXT,
    source_filename   TEXT,
    raw_text          TEXT NOT NULL DEFAULT '',
    structured_json   TEXT NOT NULL,
    template_settings TEXT,
    content_hash      TEXT,
    legacy_resume_id  TEXT,
    is_reviewed       INTEGER NOT NULL DEFAULT 1,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tailored_resumes (
    id                        TEXT PRIMARY KEY,
    job_id                    TEXT NOT NULL UNIQUE,
    master_slot               TEXT NOT NULL CHECK (master_slot IN ('pt', 'en')),
    language                  TEXT NOT NULL,
    prompt_id                 TEXT,
    model                     TEXT,
    headline_applied          TEXT,
    structured_json           TEXT NOT NULL,
    template_settings         TEXT,
    job_keywords_json         TEXT,
    ats_score                 REAL,
    ats_details_json          TEXT,
    warnings_json             TEXT,
    cover_letter              TEXT,
    cover_letter_model        TEXT,
    cover_letter_updated_at   TEXT,
    interview_prep_json       TEXT,
    interview_prep_model      TEXT,
    interview_prep_updated_at TEXT,
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tailored_resumes_job_id ON tailored_resumes (job_id);
"""


def _ensure_resume_engine_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_RESUME_ENGINE_SCHEMA)
    existing_master_cols = {
        info["name"] for info in conn.execute("PRAGMA table_info(master_resumes)").fetchall()
    }
    if "is_reviewed" not in existing_master_cols:
        conn.execute(
            "ALTER TABLE master_resumes ADD COLUMN is_reviewed INTEGER NOT NULL DEFAULT 1"
        )
    existing_tailored_cols = {
        info["name"] for info in conn.execute("PRAGMA table_info(tailored_resumes)").fetchall()
    }
    for col_name, col_ddl in (
        ("cover_letter", "TEXT"),
        ("cover_letter_model", "TEXT"),
        ("cover_letter_updated_at", "TEXT"),
        ("interview_prep_json", "TEXT"),
        ("interview_prep_model", "TEXT"),
        ("interview_prep_updated_at", "TEXT"),
    ):
        if col_name not in existing_tailored_cols:
            conn.execute(f"ALTER TABLE tailored_resumes ADD COLUMN {col_name} {col_ddl}")


# Cache de câmbio (UX-5A): cotações cacheadas por dia civil local + controle de
# tentativas externas (no máximo 1 requisição HTTP por par e por dia civil).
_FX_RATES_SCHEMA = """
CREATE TABLE IF NOT EXISTS fx_rates (
    pair        TEXT NOT NULL,
    rate_date   TEXT NOT NULL,
    rate        REAL NOT NULL,
    source      TEXT NOT NULL,
    fetched_at  TEXT NOT NULL,
    PRIMARY KEY (pair, rate_date)
);

CREATE TABLE IF NOT EXISTS fx_fetch_attempts (
    pair          TEXT NOT NULL,
    attempt_date  TEXT NOT NULL,
    attempted_at  TEXT NOT NULL,
    success       INTEGER NOT NULL DEFAULT 0,
    error         TEXT,
    PRIMARY KEY (pair, attempt_date)
);
"""


def _ensure_fx_rates_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_FX_RATES_SCHEMA)

POSTED_AT_SOURCE_PRIORITY: dict[str, int] = {
    "json_ld": 100,
    "dom_exact": 90,
    "meta": 80,
    "api": 80,
    "dom": 75,
    "dom_relative": 60,
    "relative": 60,
    "jd_text": 50,
    "text": 50,
    "email_date": 20,
}

_SESSION_ID_STAGE_RE = re.compile(r"^\d{8}_\d{6}_(.+?)_\d+$")
_BACKFILL_SUPPORTED_EVENTS = frozenset(
    {
        "jev decision response",
        "triagem Stage 2 LLM resposta",
        "apply: resumo da execução do agente",
        "apply: custo passo",
        "Resume-Matcher LLM custo",
    }
)


def _posted_at_source_priority(source: str | None) -> int:
    cleaned = _clean_opt(source)
    if not cleaned:
        return 0
    return POSTED_AT_SOURCE_PRIORITY.get(cleaned.lower(), 40)


def _should_replace_posted_at(
    existing_posted_at: str | None,
    existing_source: str | None,
    new_posted_at: str | None,
    new_source: str | None,
) -> bool:
    if not _clean_opt(new_posted_at):
        return False
    if not _clean_opt(existing_posted_at):
        return True
    return _posted_at_source_priority(new_source) >= _posted_at_source_priority(existing_source)


def _normalize_stage_name(raw_stage: str | None) -> str:
    cleaned = (raw_stage or "").strip().lower().replace("_", "-")
    if not cleaned:
        return "other"
    if "build-cv" in cleaned or "buildcv" in cleaned or "resume" in cleaned:
        return "build-cv"
    if "fetch-jd" in cleaned or "fetchjd" in cleaned:
        return "fetch-jd"
    if "triage" in cleaned or "triagem" in cleaned:
        return "triage"
    if "apply" in cleaned:
        return "apply"
    if "ingest" in cleaned:
        return "ingest"
    if "pipeline" in cleaned:
        return "pipeline"
    return cleaned


def _infer_stage_from_session_id(session_id: str | None, event_name: str = "") -> str:
    if event_name == "triagem Stage 2 LLM resposta":
        return "triage"
    if event_name == "Resume-Matcher LLM custo":
        return "build-cv"
    if event_name in ("apply: resumo da execução do agente", "apply: custo passo"):
        return "apply"

    if session_id:
        match = _SESSION_ID_STAGE_RE.match(session_id.strip())
        if match:
            inferred = _normalize_stage_name(match.group(1))
            if inferred != "other":
                return inferred
        low = session_id.strip().lower()
        for needle, stage in (
            ("build-cv", "build-cv"),
            ("build_cv", "build-cv"),
            ("fetch-jd", "fetch-jd"),
            ("fetch_jd", "fetch-jd"),
            ("triage", "triage"),
            ("apply", "apply"),
            ("ingest", "ingest"),
            ("pipeline", "pipeline"),
        ):
            if needle in low:
                return stage
    if event_name == "jev decision response":
        return "jev"
    return "other"


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _safe_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _extract_tokens_and_cost(
    entry: dict[str, Any],
) -> tuple[float | None, int | None, int | None, int | None]:
    usage = entry.get("usage") if isinstance(entry.get("usage"), dict) else {}

    cost = _safe_float(entry.get("cost_usd"))
    if cost is None:
        for key in ("cost", "total_cost", "cost_usd"):
            cost = _safe_float(usage.get(key))
            if cost is not None:
                break

    input_tokens = _safe_int(entry.get("input_tokens"))
    if input_tokens is None:
        for key in (
            "prompt_tokens",
            "input_tokens",
            "total_prompt_tokens",
            "total_input_tokens",
        ):
            input_tokens = _safe_int(usage.get(key))
            if input_tokens is not None:
                break

    output_tokens = _safe_int(entry.get("output_tokens"))
    if output_tokens is None:
        for key in (
            "completion_tokens",
            "output_tokens",
            "total_completion_tokens",
            "total_output_tokens",
        ):
            output_tokens = _safe_int(usage.get(key))
            if output_tokens is not None:
                break

    cached_tokens = _safe_int(entry.get("cached_tokens"))
    if cached_tokens is None:
        for key in (
            "cached_tokens",
            "prompt_cached_tokens",
            "total_prompt_cached_tokens",
            "cache_read_input_tokens",
        ):
            cached_tokens = _safe_int(usage.get(key))
            if cached_tokens is not None:
                break
    if cached_tokens is None:
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict):
            cached_tokens = _safe_int(details.get("cached_tokens"))

    return cost, input_tokens, output_tokens, cached_tokens


def _ensure_llm_usage_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_LLM_USAGE_SCHEMA)


def normalize_question_text(question: str) -> str:
    """Normaliza uma pergunta aberta para deduplicação determinística."""
    cleaned = unicodedata.normalize("NFKD", (question or "").strip())
    without_accents = "".join(ch for ch in cleaned if not unicodedata.combining(ch))
    lowered = without_accents.casefold()
    alnum = re.sub(r"[^a-z0-9\s]+", " ", lowered)
    return re.sub(r"\s+", " ", alnum).strip()


def compute_question_id(question: str) -> str:
    """Retorna SHA-256 hex (64 chars) da pergunta normalizada."""
    normalized = normalize_question_text(question)
    if not normalized:
        raise ValueError("Pergunta não pode ser vazia.")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _build_fts_query(raw_query: str) -> str:
    """Constrói expressão FTS5 segura (OR entre tokens com prefixo)."""
    normalized = normalize_question_text(raw_query)
    tokens = [tok for tok in normalized.split() if len(tok) >= 2]
    if not tokens:
        tokens = [tok for tok in normalized.split() if tok]
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"*' for tok in tokens[:12])


def _ensure_form_questions_schema(conn: sqlite3.Connection) -> bool:
    """Cria tabela ``form_questions`` e índice FTS5 (com fallback gracioso)."""
    conn.executescript(_FORM_QUESTIONS_SCHEMA)
    try:
        conn.executescript(_FORM_QUESTIONS_FTS_SCHEMA)
        return True
    except sqlite3.OperationalError as exc:
        logger.debug("SQLite FTS5 indisponível para form_questions; usando LIKE", extra={"error": str(exc)})
        return False

_COLUMN_LIST: tuple[str, ...] = (
    "id",
    "canonical_url",
    "source_platform",
    "title",
    "company",
    "raw_jd",
    "status",
    "match_score",
    "ats_score",
    "ats_details",
    "missing_requirements",
    "triage_reasoning",
    "pdf_path",
    "hitl_reason",
    "hitl_url",
    "applied_at",
    "posted_at",
    "posted_at_source",
    "expires_at",
    "duplicate_dismissed",
    "last_error",
    "created_at",
    "updated_at",
)
_COLUMNS = ", ".join(_COLUMN_LIST)
_PLACEHOLDERS = ", ".join("?" for _ in _COLUMN_LIST)


def _needs_table_migration(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'jobs'"
    ).fetchone()
    if row is None or not row["sql"]:
        return False
    ddl: str = row["sql"]
    existing_cols = {
        info["name"] for info in conn.execute("PRAGMA table_info(jobs)").fetchall()
    }
    if not set(_COLUMN_LIST).issubset(existing_cols):
        return True
    return any(f"'{status.value}'" not in ddl for status in JobStatus)


def _migrate_jobs_table(conn: sqlite3.Connection) -> None:
    """Reconstrói a tabela ``jobs`` preservando dados para atualizar CHECK/colunas."""
    existing_cols = {
        info["name"] for info in conn.execute("PRAGMA table_info(jobs)").fetchall()
    }
    shared = [col for col in _COLUMN_LIST if col in existing_cols]
    cols_csv = ", ".join(shared)
    logger.info("migrando schema SQLite da tabela jobs", extra={"preserved_columns": shared})
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DROP TABLE IF EXISTS jobs__migration_new")
        conn.execute(f"CREATE TABLE jobs__migration_new {_TABLE_BODY}")
        conn.execute(
            f"INSERT INTO jobs__migration_new ({cols_csv}) SELECT {cols_csv} FROM jobs"
        )
        conn.execute("DROP TABLE jobs")
        conn.execute("ALTER TABLE jobs__migration_new RENAME TO jobs")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs (status, created_at)"
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _backfill_other_platforms(conn: sqlite3.Connection) -> int:
    """Recalcula ``source_platform`` para vagas marcadas como ``'other'`` usando a URL canônica."""
    rows = conn.execute(
        "SELECT id, canonical_url FROM jobs "
        "WHERE source_platform IS NULL OR trim(source_platform) = '' OR lower(source_platform) = 'other'"
    ).fetchall()
    if not rows:
        return 0

    from src.ingestion.link_resolver import detect_platform

    updates: list[tuple[str, str]] = []
    for row in rows:
        detected = str(detect_platform(str(row["canonical_url"] or "")))
        if detected and detected != SourcePlatform.OTHER.value:
            updates.append((detected, str(row["id"])))

    if not updates:
        return 0

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            "UPDATE jobs SET source_platform = ? WHERE id = ?",
            updates,
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise

    logger.info(
        "backfill de source_platform concluído",
        extra={"updated_count": len(updates), "checked_other_count": len(rows)},
    )
    return len(updates)


class JobRepository:
    """Repositório de vagas sobre ``sqlite3`` nativo.

    Uso::

        with JobRepository(settings.DB_PATH) as repo:
            repo.insert_job(job)
    """

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn: sqlite3.Connection | None = None
        self._fts5_enabled: bool = False

    # ------------------------------------------------------------------ #
    # Ciclo de vida
    # ------------------------------------------------------------------ #
    def open(self) -> Self:
        if self._conn is not None:
            return self
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        if _needs_table_migration(conn):
            _migrate_jobs_table(conn)
        else:
            conn.executescript(_SCHEMA)
        _backfill_other_platforms(conn)
        self._fts5_enabled = _ensure_form_questions_schema(conn)
        _ensure_llm_usage_schema(conn)
        _ensure_resume_engine_schema(conn)
        _ensure_fx_rates_schema(conn)
        self._conn = conn
        logger.debug("sqlite aberto", extra={"db_path": str(self._db_path)})
        return self

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> Self:
        return self.open()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("JobRepository não está aberto; use open() ou 'with'.")
        return self._conn

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """Commit em sucesso, rollback em exceção."""
        with self.conn as conn:  # sqlite3.Connection como context manager = transação
            yield conn

    # ------------------------------------------------------------------ #
    # Escrita
    # ------------------------------------------------------------------ #
    def insert_job(self, job: JobPosting) -> bool:
        """Insere a vaga; retorna ``False`` se já existir (duplicata ignorada).

        Se a vaga já existir e o novo objeto trouxer datas (``posted_at``/``expires_at``),
        atualiza as datas apenas respeitando a prioridade de ``posted_at_source``.
        """
        with self._transaction() as conn:
            cur = conn.execute(
                f"INSERT OR IGNORE INTO jobs ({_COLUMNS}) VALUES ({_PLACEHOLDERS})",
                _job_to_row(job),
            )
            if cur.rowcount == 1:
                return True
            if _clean_opt(job.posted_at) or _clean_opt(job.expires_at):
                self._apply_job_dates(
                    conn,
                    job.id,
                    posted_at=job.posted_at,
                    posted_at_source=job.posted_at_source,
                    expires_at=job.expires_at,
                    now_iso=utcnow().isoformat(),
                )
            return False

    def insert_jobs(self, jobs: Iterable[JobPosting]) -> list[JobPosting]:
        """Insere várias vagas em uma transação; retorna apenas as efetivamente novas."""
        inserted: list[JobPosting] = []
        now_iso = utcnow().isoformat()
        with self._transaction() as conn:
            for job in jobs:
                cur = conn.execute(
                    f"INSERT OR IGNORE INTO jobs ({_COLUMNS}) VALUES ({_PLACEHOLDERS})",
                    _job_to_row(job),
                )
                if cur.rowcount == 1:
                    inserted.append(job)
                elif _clean_opt(job.posted_at) or _clean_opt(job.expires_at):
                    self._apply_job_dates(
                        conn,
                        job.id,
                        posted_at=job.posted_at,
                        posted_at_source=job.posted_at_source,
                        expires_at=job.expires_at,
                        now_iso=now_iso,
                    )
        return inserted

    def upsert_job(self, job: JobPosting) -> bool:
        """Insere a vaga ou atualiza metadados/datas respeitando prioridade de origem.

        Retorna ``True`` se a vaga foi inserida como nova e ``False`` se já existia.
        """
        now_iso = utcnow().isoformat()
        with self._transaction() as conn:
            cur = conn.execute(
                f"INSERT OR IGNORE INTO jobs ({_COLUMNS}) VALUES ({_PLACEHOLDERS})",
                _job_to_row(job),
            )
            if cur.rowcount == 1:
                return True
            conn.execute(
                """
                UPDATE jobs
                   SET title      = COALESCE(title, ?),
                       company    = COALESCE(company, ?),
                       updated_at = ?
                 WHERE id = ?
                """,
                (_clean_opt(job.title), _clean_opt(job.company), now_iso, job.id),
            )
            if _clean_opt(job.posted_at) or _clean_opt(job.expires_at):
                self._apply_job_dates(
                    conn,
                    job.id,
                    posted_at=job.posted_at,
                    posted_at_source=job.posted_at_source,
                    expires_at=job.expires_at,
                    now_iso=now_iso,
                )
            return False

    def _apply_job_dates(
        self,
        conn: sqlite3.Connection,
        job_id: str,
        *,
        posted_at: str | None = None,
        posted_at_source: str | None = None,
        expires_at: str | None = None,
        now_iso: str | None = None,
    ) -> bool:
        row = conn.execute(
            "SELECT posted_at, posted_at_source, expires_at FROM jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            return False

        clean_posted = _clean_opt(posted_at)
        clean_source = _clean_opt(posted_at_source)
        clean_expires = _clean_opt(expires_at)

        next_posted = row["posted_at"]
        next_source = row["posted_at_source"]
        changed = False

        if _should_replace_posted_at(
            row["posted_at"],
            row["posted_at_source"],
            clean_posted,
            clean_source,
        ):
            next_posted = clean_posted
            next_source = clean_source
            changed = True

        next_expires = row["expires_at"]
        if clean_expires is not None and clean_expires != row["expires_at"]:
            next_expires = clean_expires
            changed = True

        if changed:
            conn.execute(
                """
                UPDATE jobs
                   SET posted_at        = ?,
                       posted_at_source = ?,
                       expires_at       = ?,
                       updated_at       = ?
                 WHERE id = ?
                """,
                (
                    next_posted,
                    next_source,
                    next_expires,
                    now_iso or utcnow().isoformat(),
                    job_id,
                ),
            )
        return True

    def update_job_dates(
        self,
        job_id: str,
        *,
        posted_at: str | None = None,
        posted_at_source: str | None = None,
        expires_at: str | None = None,
    ) -> bool:
        """Atualiza ``posted_at``/``posted_at_source``/``expires_at`` respeitando prioridade."""
        with self._transaction() as conn:
            return self._apply_job_dates(
                conn,
                job_id,
                posted_at=posted_at,
                posted_at_source=posted_at_source,
                expires_at=expires_at,
            )

    def update_status(
        self,
        job_id: str,
        status: JobStatus,
        *,
        match_score: float | None = None,
        ats_score: float | None = None,
        ats_details: dict[str, Any] | None = None,
        pdf_path: Path | None = None,
        error: str | None = None,
    ) -> bool:
        """Atualiza o status da vaga.

        ``match_score``, ``ats_score``, ``ats_details`` e ``pdf_path`` só sobrescrevem
        quando informados. ``last_error`` recebe ``error`` (``None`` limpa o erro anterior).
        Retorna ``False`` se a vaga não existir.
        """
        status = JobStatus(status)
        if match_score is not None and not 0 <= match_score <= 100:
            raise ValueError("match_score deve estar entre 0 e 100")
        if ats_score is not None and not 0 <= ats_score <= 100:
            raise ValueError("ats_score deve estar entre 0 e 100")
        ats_details_json = (
            json.dumps(ats_details, ensure_ascii=False)
            if ats_details is not None
            else None
        )
        clear_hitl = status in (
            JobStatus.TRIAGED_IN,
            JobStatus.CV_READY,
            JobStatus.EXPIRED,
            JobStatus.APPLIED,
        )
        hitl_sql = ", hitl_reason = NULL, hitl_url = NULL" if clear_hitl else ""
        with self._transaction() as conn:
            cur = conn.execute(
                f"""
                UPDATE jobs
                   SET status      = ?,
                       match_score = COALESCE(?, match_score),
                       ats_score   = COALESCE(?, ats_score),
                       ats_details = COALESCE(?, ats_details),
                       pdf_path    = COALESCE(?, pdf_path),
                       last_error  = ?,
                       updated_at  = ?
                       {hitl_sql}
                 WHERE id = ?
                """,
                (
                    status.value,
                    match_score,
                    ats_score,
                    ats_details_json,
                    str(pdf_path) if pdf_path is not None else None,
                    error,
                    utcnow().isoformat(),
                    job_id,
                ),
            )
        updated = cur.rowcount == 1
        if not updated:
            logger.warning("update_status: vaga inexistente", extra={"job_id": job_id})
        return updated

    def update_details(
        self,
        job_id: str,
        *,
        title: str | None = None,
        company: str | None = None,
        raw_jd: str | None = None,
        posted_at: str | None = None,
        posted_at_source: str | None = None,
        expires_at: str | None = None,
    ) -> bool:
        """Preenche metadados extraídos da página da vaga."""
        now_iso = utcnow().isoformat()
        with self._transaction() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                   SET title      = COALESCE(?, title),
                       company    = COALESCE(?, company),
                       raw_jd     = COALESCE(?, raw_jd),
                       updated_at = ?
                 WHERE id = ?
                """,
                (_clean_opt(title), _clean_opt(company), _clean_opt(raw_jd), now_iso, job_id),
            )
            if cur.rowcount != 1:
                return False
            if _clean_opt(posted_at) or _clean_opt(expires_at):
                self._apply_job_dates(
                    conn,
                    job_id,
                    posted_at=posted_at,
                    posted_at_source=posted_at_source,
                    expires_at=expires_at,
                    now_iso=now_iso,
                )
        return True

    def save_extracted_jd(
        self,
        job_id: str,
        *,
        raw_jd: str,
        title: str | None = None,
        company: str | None = None,
        status: JobStatus = JobStatus.JD_FETCHED,
        match_score: float | None = None,
        triage_reasoning: str | None = None,
        posted_at: str | None = None,
        posted_at_source: str | None = None,
        expires_at: str | None = None,
    ) -> bool:
        """Salva ``raw_jd``, ``title``, ``company`` e datas opcionais, atualizando o status."""
        cleaned_jd = raw_jd.strip()
        if not cleaned_jd:
            raise ValueError("raw_jd não pode ser vazio")
        target_status = JobStatus(status)
        now_iso = utcnow().isoformat()
        with self._transaction() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                   SET raw_jd           = ?,
                       title            = COALESCE(?, title),
                       company          = COALESCE(?, company),
                       status           = ?,
                       match_score      = COALESCE(?, match_score),
                       triage_reasoning = COALESCE(?, triage_reasoning),
                       last_error       = NULL,
                       updated_at       = ?
                 WHERE id = ?
                """,
                (
                    cleaned_jd,
                    _clean_opt(title),
                    _clean_opt(company),
                    target_status.value,
                    match_score,
                    _clean_opt(triage_reasoning),
                    now_iso,
                    job_id,
                ),
            )
            if cur.rowcount != 1:
                return False
            if _clean_opt(posted_at) or _clean_opt(expires_at):
                self._apply_job_dates(
                    conn,
                    job_id,
                    posted_at=posted_at,
                    posted_at_source=posted_at_source,
                    expires_at=expires_at,
                    now_iso=now_iso,
                )
        return True

    # Alias amigável
    save_jd = save_extracted_jd

    def save_triage_result(
        self,
        job_id: str,
        *,
        status: JobStatus,
        match_score: float,
        title: str | None = None,
        company: str | None = None,
        missing_requirements: list[str] | None = None,
        reasoning: str | None = None,
        hitl_reason: str | None = None,
        hitl_url: str | None = None,
    ) -> bool:
        """Persiste o resultado da triagem LLM de forma atômica."""
        status = JobStatus(status)
        if not 0 <= match_score <= 100:
            raise ValueError("match_score deve estar entre 0 e 100")
        missing_json = (
            json.dumps(missing_requirements, ensure_ascii=False)
            if missing_requirements is not None
            else None
        )
        with self._transaction() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                   SET status               = ?,
                       match_score          = ?,
                       title                = COALESCE(?, title),
                       company              = COALESCE(?, company),
                       missing_requirements = COALESCE(?, missing_requirements),
                       triage_reasoning     = COALESCE(?, triage_reasoning),
                       hitl_reason          = COALESCE(?, hitl_reason),
                       hitl_url             = COALESCE(?, hitl_url),
                       last_error           = NULL,
                       updated_at           = ?
                 WHERE id = ?
                """,
                (
                    status.value,
                    match_score,
                    _clean_opt(title),
                    _clean_opt(company),
                    missing_json,
                    _clean_opt(reasoning),
                    _clean_opt(hitl_reason),
                    _clean_opt(hitl_url),
                    utcnow().isoformat(),
                    job_id,
                ),
            )
        return cur.rowcount == 1

    def mark_hitl_pending(self, job_id: str, reason: str, current_url: str) -> bool:
        """Marca a vaga como ``HITL_PENDING`` registrando motivo e URL atual."""
        cleaned_reason = reason.strip() or "Revisão humana solicitada"
        cleaned_url = current_url.strip()
        with self._transaction() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                   SET status      = ?,
                       hitl_reason = ?,
                       hitl_url    = ?,
                       last_error  = NULL,
                       updated_at  = ?
                 WHERE id = ?
                """,
                (
                    JobStatus.HITL_PENDING.value,
                    cleaned_reason,
                    cleaned_url or None,
                    utcnow().isoformat(),
                    job_id,
                ),
            )
        updated = cur.rowcount == 1
        if not updated:
            logger.warning("mark_hitl_pending: vaga inexistente", extra={"job_id": job_id})
        return updated

    def mark_applied(self, job_id: str) -> bool:
        """Marca a vaga como ``APPLIED`` e registra ``applied_at`` em UTC."""
        now_iso = utcnow().isoformat()
        with self._transaction() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                   SET status      = ?,
                       applied_at  = ?,
                       hitl_reason = NULL,
                       hitl_url    = NULL,
                       last_error  = NULL,
                       updated_at  = ?
                 WHERE id = ?
                """,
                (
                    JobStatus.APPLIED.value,
                    now_iso,
                    now_iso,
                    job_id,
                ),
            )
        updated = cur.rowcount == 1
        if not updated:
            logger.warning("mark_applied: vaga inexistente", extra={"job_id": job_id})
        return updated

    def mark_already_applied(
        self,
        job_id: str,
        reason: str = "",
        current_url: str = "",
    ) -> bool:
        """Marca vaga já candidatada anteriormente como ``APPLIED`` sem consumir cota diária.

        Mantém ``applied_at = NULL`` para que ``count_applied_today()`` não contabilize
        candidaturas prévias e limpa eventuais pendências de HITL/erro.
        """
        now_iso = utcnow().isoformat()
        cleaned_reason = (reason or "").strip()
        cleaned_url = (current_url or "").strip()
        note: str | None = None
        if cleaned_reason or cleaned_url:
            parts = ["[already_applied]"]
            if cleaned_reason:
                parts.append(cleaned_reason)
            if cleaned_url:
                parts.append(f"({cleaned_url})")
            note = " ".join(parts)[:500]
        with self._transaction() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                   SET status           = ?,
                       applied_at       = NULL,
                       hitl_reason      = NULL,
                       hitl_url         = NULL,
                       last_error       = NULL,
                       triage_reasoning = CASE
                           WHEN ? IS NULL THEN triage_reasoning
                           WHEN triage_reasoning IS NULL OR trim(triage_reasoning) = '' THEN ?
                           WHEN instr(triage_reasoning, '[already_applied]') > 0 THEN triage_reasoning
                           ELSE triage_reasoning || ' | ' || ?
                       END,
                       updated_at       = ?
                 WHERE id = ?
                """,
                (
                    JobStatus.APPLIED.value,
                    note,
                    note,
                    note,
                    now_iso,
                    job_id,
                ),
            )
        updated = cur.rowcount == 1
        if not updated:
            logger.warning("mark_already_applied: vaga inexistente", extra={"job_id": job_id})
        return updated

    def update_pdf_path(
        self,
        job_id: str,
        pdf_path: Path | None,
        *,
        touch_updated_at: bool = True,
    ) -> bool:
        """Atualiza ``pdf_path`` da vaga sem alterar status ou pendências HITL."""
        path_val = str(pdf_path) if pdf_path is not None else None
        with self._transaction() as conn:
            if touch_updated_at:
                cur = conn.execute(
                    "UPDATE jobs SET pdf_path = ?, updated_at = ? WHERE id = ?",
                    (path_val, utcnow().isoformat(), job_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE jobs SET pdf_path = ? WHERE id = ?",
                    (path_val, job_id),
                )
        return cur.rowcount == 1

    def set_duplicate_dismissed(self, job_id: str, dismissed: bool = True) -> bool:
        """Persiste se o alerta de possível duplicata foi dispensado para a vaga."""
        with self._transaction() as conn:
            cur = conn.execute(
                "UPDATE jobs SET duplicate_dismissed = ?, updated_at = ? WHERE id = ?",
                (1 if dismissed else 0, utcnow().isoformat(), job_id),
            )
        return cur.rowcount == 1

    # ------------------------------------------------------------------ #
    # Leitura
    # ------------------------------------------------------------------ #
    def get_job(self, job_id: str) -> JobPosting | None:
        row = self.conn.execute(f"SELECT {_COLUMNS} FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _row_to_job(row) if row else None

    def list_jobs_with_pdf(self) -> list[JobPosting]:
        """Retorna todas as vagas que possuem ``pdf_path`` preenchido."""
        rows = self.conn.execute(
            f"SELECT {_COLUMNS} FROM jobs "
            "WHERE pdf_path IS NOT NULL AND trim(pdf_path) != '' "
            "ORDER BY created_at ASC"
        ).fetchall()
        return [_row_to_job(r) for r in rows]

    def get_pdf_path_owners(self) -> dict[str, str]:
        """Mapa ``filename.lower() -> job_id`` para PDFs atualmente referenciados no banco."""
        rows = self.conn.execute(
            "SELECT id, pdf_path FROM jobs "
            "WHERE pdf_path IS NOT NULL AND trim(pdf_path) != ''"
        ).fetchall()
        owners: dict[str, str] = {}
        for row in rows:
            name = Path(str(row["pdf_path"])).name.lower()
            if name:
                owners[name] = str(row["id"])
        return owners

    def is_pdf_path_referenced_by_other(self, pdf_path: Path, exclude_job_id: str | None) -> bool:
        """Indica se outra vaga diferente de ``exclude_job_id`` aponta para ``pdf_path``."""
        target_resolved = pdf_path.expanduser().resolve()
        rows = self.conn.execute(
            "SELECT id, pdf_path FROM jobs "
            "WHERE pdf_path IS NOT NULL AND trim(pdf_path) != ''"
        ).fetchall()
        for row in rows:
            if exclude_job_id and str(row["id"]) == exclude_job_id:
                continue
            try:
                other_resolved = Path(str(row["pdf_path"])).expanduser().resolve()
            except OSError:
                continue
            if other_resolved == target_resolved:
                return True
        return False

    def get_by_url(self, canonical_url: str) -> JobPosting | None:
        row = self.conn.execute(
            f"SELECT {_COLUMNS} FROM jobs WHERE canonical_url = ?", (canonical_url,)
        ).fetchone()
        return _row_to_job(row) if row else None

    def list_pending_jd_extraction(self, limit: int | None = None) -> list[JobPosting]:
        """Vagas com ``status = 'NEW'`` e ``raw_jd`` vazio/nulo."""
        sql = (
            f"SELECT {_COLUMNS} FROM jobs "
            "WHERE status = ? AND (raw_jd IS NULL OR trim(raw_jd) = '') "
            "ORDER BY created_at ASC"
        )
        params: list[object] = [JobStatus.NEW.value]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [_row_to_job(r) for r in self.conn.execute(sql, params).fetchall()]

    def list_by_status(
        self, *statuses: JobStatus, limit: int | None = None
    ) -> list[JobPosting]:
        """Lista vagas nos status informados (padrão: ``NEW``), mais antigas primeiro."""
        wanted = [JobStatus(s).value for s in (statuses or (JobStatus.NEW,))]
        placeholders = ", ".join("?" for _ in wanted)
        sql = (
            f"SELECT {_COLUMNS} FROM jobs WHERE status IN ({placeholders}) "
            "ORDER BY created_at ASC"
        )
        params: list[object] = list(wanted)
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [_row_to_job(r) for r in self.conn.execute(sql, params).fetchall()]

    def count_by_status(self) -> dict[JobStatus, int]:
        counts = {s: 0 for s in JobStatus}
        for row in self.conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"):
            counts[JobStatus(row["status"])] = row["n"]
        return counts

    def count_applied_today(self) -> int:
        """Conta vagas marcadas como ``APPLIED`` na data UTC atual."""
        today_utc = utcnow().date().isoformat()
        row = self.conn.execute(
            """
            SELECT COUNT(*) AS n
              FROM jobs
             WHERE status = ?
               AND applied_at IS NOT NULL
               AND substr(applied_at, 1, 10) = ?
            """,
            (JobStatus.APPLIED.value, today_utc),
        ).fetchone()
        return int(row["n"]) if row else 0

    def list_ready_to_apply(
        self,
        limit: int | None = None,
        job_id: str | None = None,
        *,
        include_hitl: bool = False,
        include_errors: bool = False,
    ) -> list[JobPosting]:
        """Lista vagas elegíveis para candidatura (``CV_READY``, e opcionalmente ``HITL_PENDING``/``ERROR``)."""
        allowed_statuses = [JobStatus.CV_READY.value]
        if include_hitl:
            allowed_statuses.append(JobStatus.HITL_PENDING.value)
        if include_errors:
            allowed_statuses.append(JobStatus.ERROR.value)

        placeholders = ", ".join("?" for _ in allowed_statuses)
        base_where = (
            f"status IN ({placeholders}) "
            "AND (status = ? OR (pdf_path IS NOT NULL AND trim(pdf_path) != ''))"
        )
        params: list[object] = [*allowed_statuses, JobStatus.CV_READY.value]

        if job_id is not None:
            row = self.conn.execute(
                f"SELECT {_COLUMNS} FROM jobs WHERE id = ? AND {base_where}",
                (job_id, *params),
            ).fetchone()
            return [_row_to_job(row)] if row else []

        sql = (
            f"SELECT {_COLUMNS} FROM jobs WHERE {base_where} "
            "ORDER BY CASE status WHEN 'CV_READY' THEN 0 WHEN 'HITL_PENDING' THEN 1 ELSE 2 END, "
            "created_at ASC"
        )
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [_row_to_job(r) for r in self.conn.execute(sql, params).fetchall()]

    def list_recent_jobs(self, limit: int = 10) -> list[JobPosting]:
        """Lista as vagas atualizadas mais recentemente."""
        sql = (
            f"SELECT {_COLUMNS} FROM jobs "
            "ORDER BY updated_at DESC, created_at DESC LIMIT ?"
        )
        return [_row_to_job(r) for r in self.conn.execute(sql, (int(limit),)).fetchall()]

    def get_pipeline_summary(self) -> dict[str, Any]:
        """Retorna contagem por status, total, aplicadas hoje e médias de scores."""
        counts = {status.value: count for status, count in self.count_by_status().items()}
        row = self.conn.execute(
            """
            SELECT COUNT(*) AS total,
                   AVG(match_score) AS avg_match,
                   AVG(ats_score) AS avg_ats
              FROM jobs
            """
        ).fetchone()
        avg_match = round(float(row["avg_match"]), 2) if row and row["avg_match"] is not None else None
        avg_ats = round(float(row["avg_ats"]), 2) if row and row["avg_ats"] is not None else None
        q_counts = self.count_form_questions_by_status()
        return {
            "counts": counts,
            "total_jobs": int(row["total"]) if row else 0,
            "applied_today": self.count_applied_today(),
            "avg_match_score": avg_match,
            "avg_ats_score": avg_ats,
            "pending_questions": q_counts.get("PENDING", 0),
            "platforms": self.list_platforms(),
        }

    def list_platforms(self) -> list[dict[str, Any]]:
        """Retorna plataformas presentes no banco com contagem decrescente e rótulo amigável."""
        rows = self.conn.execute(
            """
            SELECT source_platform, COUNT(*) AS n
              FROM jobs
             GROUP BY source_platform
             ORDER BY n DESC, source_platform ASC
            """
        ).fetchall()
        merged: dict[str, int] = {}
        for row in rows:
            slug = str(normalize_platform(row["source_platform"]))
            merged[slug] = merged.get(slug, 0) + int(row["n"])
        items = [
            {
                "id": slug,
                "label": format_platform_label(slug),
                "count": count,
            }
            for slug, count in sorted(merged.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        return items

    # ------------------------------------------------------------------ #
    # Memória de perguntas abertas (form_questions)
    # ------------------------------------------------------------------ #
    def count_form_questions_by_status(self) -> dict[str, int]:
        counts = {status: 0 for status in FORM_QUESTION_STATUSES}
        for row in self.conn.execute(
            "SELECT status, COUNT(*) AS n FROM form_questions GROUP BY status"
        ):
            status_val = str(row["status"])
            if status_val in counts:
                counts[status_val] = int(row["n"])
        return counts

    def get_form_question(self, question_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"SELECT {_FORM_QUESTION_COLUMNS} FROM form_questions WHERE id = ?",
            (question_id,),
        ).fetchone()
        return _row_to_form_question(row) if row else None

    def record_form_question(
        self,
        question_text: str,
        *,
        category: str | None = None,
        language: str | None = None,
        job_id: str | None = None,
        company: str | None = None,
    ) -> dict[str, Any]:
        """Registra uma pergunta aberta encontrada em formulário.

        Deduplica via ``sha256(normalize_question_text(question_text))``:
        se já existir, incrementa ``times_seen`` e atualiza metadados de última ocorrência;
        se for nova, grava como ``PENDING`` com ``times_seen = 1``.
        """
        cleaned_text = (question_text or "").strip()
        normalized = normalize_question_text(cleaned_text)
        if not normalized:
            raise ValueError("Pergunta não pode ser vazia.")
        qid = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        now_iso = utcnow().isoformat()
        clean_cat = _clean_opt(category)
        clean_lang = _clean_opt(language)
        clean_job_id = _clean_opt(job_id)
        clean_company = _clean_opt(company)

        with self._transaction() as conn:
            existing = conn.execute(
                f"SELECT {_FORM_QUESTION_COLUMNS} FROM form_questions WHERE id = ?",
                (qid,),
            ).fetchone()
            if existing is not None:
                conn.execute(
                    """
                    UPDATE form_questions
                       SET times_seen   = times_seen + 1,
                           last_seen_at = ?,
                           updated_at   = ?,
                           last_job_id  = COALESCE(?, last_job_id),
                           last_company = COALESCE(?, last_company),
                           category     = COALESCE(category, ?),
                           language     = COALESCE(language, ?)
                     WHERE id = ?
                    """,
                    (
                        now_iso,
                        now_iso,
                        clean_job_id,
                        clean_company,
                        clean_cat,
                        clean_lang,
                        qid,
                    ),
                )
                is_new = False
            else:
                conn.execute(
                    """
                    INSERT INTO form_questions (
                        id, normalized_question, question_text, answer, category,
                        language, status, times_seen, last_job_id, last_company,
                        first_seen_at, last_seen_at, answered_at, updated_at
                    ) VALUES (?, ?, ?, NULL, ?, ?, 'PENDING', 1, ?, ?, ?, ?, NULL, ?)
                    """,
                    (
                        qid,
                        normalized,
                        cleaned_text,
                        clean_cat,
                        clean_lang,
                        clean_job_id,
                        clean_company,
                        now_iso,
                        now_iso,
                        now_iso,
                    ),
                )
                is_new = True
            updated = conn.execute(
                f"SELECT {_FORM_QUESTION_COLUMNS} FROM form_questions WHERE id = ?",
                (qid,),
            ).fetchone()
        result = _row_to_form_question(updated)
        result["is_new"] = is_new
        return result

    def create_form_question(
        self,
        question_text: str,
        *,
        answer: str | None = None,
        category: str | None = None,
        language: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Cria (ou atualiza se duplicada) uma pergunta manualmente pela UI/API."""
        cleaned_text = (question_text or "").strip()
        normalized = normalize_question_text(cleaned_text)
        if not normalized:
            raise ValueError("Pergunta não pode ser vazia.")
        qid = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        clean_answer = _clean_opt(answer)
        clean_cat = _clean_opt(category)
        clean_lang = _clean_opt(language)

        if status is not None:
            target_status = status.strip().upper()
            if target_status not in FORM_QUESTION_STATUSES:
                raise ValueError(f"Status inválido: {status}")
        else:
            target_status = "ANSWERED" if clean_answer else "PENDING"

        now_iso = utcnow().isoformat()
        answered_at = now_iso if target_status == "ANSWERED" and clean_answer else None

        with self._transaction() as conn:
            existing = conn.execute(
                f"SELECT {_FORM_QUESTION_COLUMNS} FROM form_questions WHERE id = ?",
                (qid,),
            ).fetchone()
            if existing is not None:
                conn.execute(
                    """
                    UPDATE form_questions
                       SET question_text = ?,
                           answer        = COALESCE(?, answer),
                           category      = COALESCE(?, category),
                           language      = COALESCE(?, language),
                           status        = ?,
                           answered_at   = COALESCE(?, answered_at),
                           updated_at    = ?
                     WHERE id = ?
                    """,
                    (
                        cleaned_text,
                        clean_answer,
                        clean_cat,
                        clean_lang,
                        target_status,
                        answered_at,
                        now_iso,
                        qid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO form_questions (
                        id, normalized_question, question_text, answer, category,
                        language, status, times_seen, last_job_id, last_company,
                        first_seen_at, last_seen_at, answered_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, NULL, NULL, ?, ?, ?, ?)
                    """,
                    (
                        qid,
                        normalized,
                        cleaned_text,
                        clean_answer,
                        clean_cat,
                        clean_lang,
                        target_status,
                        now_iso,
                        now_iso,
                        answered_at,
                        now_iso,
                    ),
                )
            row = conn.execute(
                f"SELECT {_FORM_QUESTION_COLUMNS} FROM form_questions WHERE id = ?",
                (qid,),
            ).fetchone()
        return _row_to_form_question(row)

    def update_form_question(
        self,
        question_id: str,
        *,
        question_text: str | None = None,
        answer: str | None = None,
        category: str | None = None,
        language: str | None = None,
        status: str | None = None,
        update_answer: bool = False,
        update_category: bool = False,
        update_language: bool = False,
    ) -> dict[str, Any] | None:
        """Atualiza resposta, status ou metadados de uma pergunta."""
        existing = self.get_form_question(question_id)
        if existing is None:
            return None

        next_text = existing["question_text"]
        next_normalized = existing["normalized_question"]
        if question_text is not None:
            cleaned = question_text.strip()
            norm = normalize_question_text(cleaned)
            if not norm:
                raise ValueError("Pergunta não pode ser vazia.")
            next_text = cleaned
            next_normalized = norm

        next_answer = _clean_opt(answer) if update_answer else existing["answer"]
        next_category = _clean_opt(category) if update_category else existing["category"]
        next_language = _clean_opt(language) if update_language else existing["language"]

        if status is not None:
            next_status = status.strip().upper()
            if next_status not in FORM_QUESTION_STATUSES:
                raise ValueError(f"Status inválido: {status}")
        elif update_answer:
            next_status = "ANSWERED" if next_answer else "PENDING"
        else:
            next_status = existing["status"]

        now_iso = utcnow().isoformat()
        if next_status == "ANSWERED" and next_answer:
            next_answered_at = now_iso if update_answer or not existing["answered_at"] else existing["answered_at"]
        elif next_status != "ANSWERED":
            next_answered_at = existing["answered_at"] if next_answer else None
        else:
            next_answered_at = existing["answered_at"]

        with self._transaction() as conn:
            try:
                conn.execute(
                    """
                    UPDATE form_questions
                       SET question_text       = ?,
                           normalized_question = ?,
                           answer              = ?,
                           category            = ?,
                           language            = ?,
                           status              = ?,
                           answered_at         = ?,
                           updated_at          = ?
                     WHERE id = ?
                    """,
                    (
                        next_text,
                        next_normalized,
                        next_answer,
                        next_category,
                        next_language,
                        next_status,
                        next_answered_at,
                        now_iso,
                        question_id,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("Já existe outra pergunta com esse mesmo texto normalizado.") from exc
            row = conn.execute(
                f"SELECT {_FORM_QUESTION_COLUMNS} FROM form_questions WHERE id = ?",
                (question_id,),
            ).fetchone()
        return _row_to_form_question(row) if row else None

    def delete_form_question(self, question_id: str) -> bool:
        with self._transaction() as conn:
            cur = conn.execute("DELETE FROM form_questions WHERE id = ?", (question_id,))
            return cur.rowcount == 1

    def list_form_questions(
        self,
        *,
        status: str | None = None,
        query: str | None = None,
        category: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Lista perguntas com filtros de status, categoria e busca textual (FTS5 + fallback)."""
        clauses: list[str] = []
        params: list[Any] = []
        from_clause = "FROM form_questions fq"

        if status and status.strip().upper() != "ALL":
            parsed_status = status.strip().upper()
            if parsed_status not in FORM_QUESTION_STATUSES:
                raise ValueError(f"Status inválido: {status}")
            clauses.append("fq.status = ?")
            params.append(parsed_status)

        if category and category.strip().lower() != "all":
            clauses.append("LOWER(COALESCE(fq.category, '')) = ?")
            params.append(category.strip().lower())

        cleaned_q = (query or "").strip()
        if cleaned_q:
            fts_expr = _build_fts_query(cleaned_q) if self._fts5_enabled else ""
            if fts_expr:
                from_clause = (
                    "FROM form_questions fq "
                    "JOIN form_questions_fts fts ON fq.rowid = fts.rowid"
                )
                clauses.append("form_questions_fts MATCH ?")
                params.append(fts_expr)
            else:
                like_term = f"%{cleaned_q}%"
                clauses.append(
                    "(fq.question_text LIKE ? OR COALESCE(fq.answer, '') LIKE ? OR COALESCE(fq.last_company, '') LIKE ?)"
                )
                params.extend([like_term, like_term, like_term])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, min(int(limit), 500))
        safe_offset = max(0, int(offset))

        total_row = self.conn.execute(
            f"SELECT COUNT(*) AS n {from_clause} {where_sql}",
            params,
        ).fetchone()
        total = int(total_row["n"]) if total_row else 0

        fq_cols = ", ".join(f"fq.{col.strip()}" for col in _FORM_QUESTION_COLUMNS.split(","))
        rows = self.conn.execute(
            f"SELECT {fq_cols} {from_clause} {where_sql} "
            "ORDER BY fq.times_seen DESC, fq.last_seen_at DESC LIMIT ? OFFSET ?",
            [*params, safe_limit, safe_offset],
        ).fetchall()

        return {
            "items": [_row_to_form_question(r) for r in rows],
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "counts": self.count_form_questions_by_status(),
        }

    def list_answered_questions(
        self,
        *,
        limit: int = 20,
        company: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retorna as perguntas respondidas mais recorrentes para injeção no prompt.

        Quando ``company`` é informado, prioriza respostas previamente aprovadas
        para a mesma empresa antes das mais recorrentes globais.
        """
        safe_limit = max(1, int(limit))
        clean_company = (company or "").strip()
        if clean_company:
            rows = self.conn.execute(
                f"SELECT {_FORM_QUESTION_COLUMNS} FROM form_questions "
                "WHERE status = 'ANSWERED' AND answer IS NOT NULL AND trim(answer) != '' "
                "ORDER BY CASE WHEN lower(COALESCE(last_company, '')) = lower(?) THEN 0 ELSE 1 END, "
                "times_seen DESC, updated_at DESC LIMIT ?",
                (clean_company, safe_limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                f"SELECT {_FORM_QUESTION_COLUMNS} FROM form_questions "
                "WHERE status = 'ANSWERED' AND answer IS NOT NULL AND trim(answer) != '' "
                "ORDER BY times_seen DESC, updated_at DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        return [_row_to_form_question(r) for r in rows]

    def search_answered_questions(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        """Busca perguntas respondidas relevantes via FTS5 (com fallback LIKE)."""
        cleaned = (query or "").strip()
        if not cleaned:
            return self.list_answered_questions(limit=limit)
        safe_limit = max(1, min(int(limit), 25))
        fq_cols = ", ".join(f"fq.{col.strip()}" for col in _FORM_QUESTION_COLUMNS.split(","))

        fts_expr = _build_fts_query(cleaned) if self._fts5_enabled else ""
        if fts_expr:
            try:
                rows = self.conn.execute(
                    f"SELECT {fq_cols} FROM form_questions fq "
                    "JOIN form_questions_fts fts ON fq.rowid = fts.rowid "
                    "WHERE form_questions_fts MATCH ? "
                    "AND fq.status = 'ANSWERED' AND fq.answer IS NOT NULL AND trim(fq.answer) != '' "
                    "ORDER BY bm25(form_questions_fts), fq.times_seen DESC LIMIT ?",
                    (fts_expr, safe_limit),
                ).fetchall()
                if rows:
                    return [_row_to_form_question(r) for r in rows]
            except sqlite3.OperationalError:
                pass

        like_term = f"%{cleaned}%"
        rows = self.conn.execute(
            f"SELECT {_FORM_QUESTION_COLUMNS} FROM form_questions "
            "WHERE status = 'ANSWERED' AND answer IS NOT NULL AND trim(answer) != '' "
            "AND (question_text LIKE ? OR answer LIKE ? OR COALESCE(category, '') LIKE ?) "
            "ORDER BY times_seen DESC, updated_at DESC LIMIT ?",
            (like_term, like_term, like_term, safe_limit),
        ).fetchall()
        return [_row_to_form_question(r) for r in rows]

    # ------------------------------------------------------------------ #
    # Rastreamento de custos e uso LLM (llm_usage_events)
    # ------------------------------------------------------------------ #
    def record_llm_usage(
        self,
        *,
        ts: str | datetime | None = None,
        session_id: str | None = None,
        stage: str,
        event_name: str,
        job_id: str | None = None,
        model: str | None = None,
        provider: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cached_tokens: int | None = None,
        cost_usd: float,
        latency_ms: float | None = None,
        source_key: str | None = None,
    ) -> bool:
        """Persiste um evento de uso/custo LLM (idempotente quando ``source_key`` é informado)."""
        if isinstance(ts, datetime):
            ts_iso = ts.isoformat()
        elif isinstance(ts, str) and ts.strip():
            ts_iso = ts.strip()
        else:
            ts_iso = utcnow().isoformat()

        parsed_cost = _safe_float(cost_usd)
        if parsed_cost is None:
            raise ValueError("cost_usd deve ser um número finito")
        safe_cost = max(0.0, parsed_cost)

        clean_stage = _normalize_stage_name(stage)
        clean_event = _clean_opt(event_name) or "llm_call"
        clean_source_key = _clean_opt(source_key)

        with self._transaction() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO llm_usage_events (
                    ts, session_id, stage, event_name, job_id, model, provider,
                    input_tokens, output_tokens, cached_tokens, cost_usd,
                    latency_ms, source_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts_iso,
                    _clean_opt(session_id),
                    clean_stage,
                    clean_event,
                    _clean_opt(job_id),
                    _clean_opt(model),
                    _clean_opt(provider),
                    _safe_int(input_tokens),
                    _safe_int(output_tokens),
                    _safe_int(cached_tokens),
                    safe_cost,
                    _safe_float(latency_ms),
                    clean_source_key,
                ),
            )
            return cur.rowcount == 1

    # ------------------------------------------------------------------ #
    # Câmbio (fx_rates / fx_fetch_attempts) — UX-5A
    # ------------------------------------------------------------------ #
    def get_fx_rate(self, pair: str, rate_date: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT pair, rate_date, rate, source, fetched_at FROM fx_rates "
            "WHERE pair = ? AND rate_date = ?",
            (pair, rate_date),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_latest_fx_rate(self, pair: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT pair, rate_date, rate, source, fetched_at FROM fx_rates "
            "WHERE pair = ? ORDER BY rate_date DESC, fetched_at DESC LIMIT 1",
            (pair,),
        ).fetchone()
        return dict(row) if row is not None else None

    def upsert_fx_rate(
        self,
        *,
        pair: str,
        rate_date: str,
        rate: float,
        source: str,
        fetched_at: str,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO fx_rates (pair, rate_date, rate, source, fetched_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(pair, rate_date) DO UPDATE SET
                    rate = excluded.rate,
                    source = excluded.source,
                    fetched_at = excluded.fetched_at
                """,
                (pair, rate_date, float(rate), source, fetched_at),
            )

    def get_fx_attempt(self, pair: str, attempt_date: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT pair, attempt_date, attempted_at, success, error "
            "FROM fx_fetch_attempts WHERE pair = ? AND attempt_date = ?",
            (pair, attempt_date),
        ).fetchone()
        return dict(row) if row is not None else None

    def claim_fx_attempt(self, pair: str, attempt_date: str, attempted_at: str) -> bool:
        """Reserva atomicamente a única tentativa externa do dia.

        Retorna ``True`` somente para o primeiro chamador do dia civil; os demais
        (mesmo em outros processos) recebem ``False`` e NÃO devem fazer HTTP.
        """
        with self.conn:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO fx_fetch_attempts "
                "(pair, attempt_date, attempted_at, success, error) VALUES (?, ?, ?, 0, NULL)",
                (pair, attempt_date, attempted_at),
            )
            return cur.rowcount == 1

    def finish_fx_attempt(
        self,
        pair: str,
        attempt_date: str,
        *,
        success: bool,
        error: str | None = None,
    ) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE fx_fetch_attempts SET success = ?, error = ? "
                "WHERE pair = ? AND attempt_date = ?",
                (1 if success else 0, error, pair, attempt_date),
            )

    def get_costs_summary(
        self,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        model: str | None = None,
        stage: str | None = None,
        group_by: str = "day",
    ) -> dict[str, Any]:
        """Retorna agregação de custos LLM (totais, janelas, quebras e série temporal)."""
        clean_group = (group_by or "day").strip().lower()
        if clean_group not in ("day", "week", "month"):
            raise ValueError(f"group_by inválido: {group_by!r} (use 'day', 'week' ou 'month')")

        where_sql, params = _build_usage_where(
            date_from=date_from,
            date_to=date_to,
            model=model,
            stage=stage,
        )

        totals_row = self.conn.execute(
            f"""
            SELECT COALESCE(SUM(cost_usd), 0.0)       AS total_usd,
                   COUNT(*)                            AS total_calls,
                   COALESCE(SUM(input_tokens), 0)      AS total_input_tokens,
                   COALESCE(SUM(output_tokens), 0)     AS total_output_tokens
              FROM llm_usage_events
              {where_sql}
            """,
            params,
        ).fetchone()

        # Janelas relativas (hoje / últimos 7 dias / últimos 30 dias) respeitando model/stage.
        window_where, window_params = _build_usage_where(model=model, stage=stage)
        today_date = utcnow().date()
        today_iso = today_date.isoformat()
        week_start_iso = (today_date - timedelta(days=6)).isoformat()
        month_start_iso = (today_date - timedelta(days=29)).isoformat()

        windows_row = self.conn.execute(
            f"""
            SELECT COALESCE(SUM(CASE WHEN substr(ts, 1, 10) = ? THEN cost_usd ELSE 0.0 END), 0.0) AS today_usd,
                   COALESCE(SUM(CASE WHEN substr(ts, 1, 10) >= ? THEN cost_usd ELSE 0.0 END), 0.0) AS week_usd,
                   COALESCE(SUM(CASE WHEN substr(ts, 1, 10) >= ? THEN cost_usd ELSE 0.0 END), 0.0) AS month_usd
              FROM llm_usage_events
              {window_where}
            """,
            [today_iso, week_start_iso, month_start_iso, *window_params],
        ).fetchone()

        stage_rows = self.conn.execute(
            f"""
            SELECT stage,
                   COALESCE(SUM(cost_usd), 0.0)   AS cost_usd,
                   COUNT(*)                        AS calls,
                   COALESCE(SUM(input_tokens), 0)  AS input_tokens,
                   COALESCE(SUM(output_tokens), 0) AS output_tokens
              FROM llm_usage_events
              {where_sql}
             GROUP BY stage
             ORDER BY cost_usd DESC, calls DESC, stage ASC
            """,
            params,
        ).fetchall()

        model_rows = self.conn.execute(
            f"""
            SELECT COALESCE(NULLIF(trim(model), ''), 'unknown') AS model_name,
                   COALESCE(SUM(cost_usd), 0.0)                 AS cost_usd,
                   COUNT(*)                                      AS calls,
                   COALESCE(SUM(input_tokens), 0)                AS input_tokens,
                   COALESCE(SUM(output_tokens), 0)               AS output_tokens
              FROM llm_usage_events
              {where_sql}
             GROUP BY model_name
             ORDER BY cost_usd DESC, calls DESC, model_name ASC
            """,
            params,
        ).fetchall()

        series_buckets: dict[str, dict[str, Any]] = {}
        for row in self.conn.execute(
            f"SELECT ts, cost_usd FROM llm_usage_events {where_sql} ORDER BY ts ASC",
            params,
        ):
            bucket = _bucket_for_ts(str(row["ts"]), clean_group)
            entry = series_buckets.get(bucket)
            if entry is None:
                series_buckets[bucket] = {"bucket": bucket, "cost_usd": float(row["cost_usd"]), "calls": 1}
            else:
                entry["cost_usd"] += float(row["cost_usd"])
                entry["calls"] += 1

        series = [
            {
                "bucket": bucket,
                "cost_usd": round(float(val["cost_usd"]), 8),
                "calls": int(val["calls"]),
            }
            for bucket, val in sorted(series_buckets.items())
        ]

        avail_models = [
            str(r["model"])
            for r in self.conn.execute(
                "SELECT DISTINCT model FROM llm_usage_events "
                "WHERE model IS NOT NULL AND trim(model) != '' ORDER BY model ASC"
            )
        ]
        avail_stages = [
            str(r["stage"])
            for r in self.conn.execute(
                "SELECT DISTINCT stage FROM llm_usage_events "
                "WHERE stage IS NOT NULL AND trim(stage) != '' ORDER BY stage ASC"
            )
        ]

        return {
            "total_usd": round(float(totals_row["total_usd"]), 8) if totals_row else 0.0,
            "today_usd": round(float(windows_row["today_usd"]), 8) if windows_row else 0.0,
            "week_usd": round(float(windows_row["week_usd"]), 8) if windows_row else 0.0,
            "month_usd": round(float(windows_row["month_usd"]), 8) if windows_row else 0.0,
            "total_calls": int(totals_row["total_calls"]) if totals_row else 0,
            "total_input_tokens": int(totals_row["total_input_tokens"]) if totals_row else 0,
            "total_output_tokens": int(totals_row["total_output_tokens"]) if totals_row else 0,
            "by_stage": [
                {
                    "stage": str(r["stage"]),
                    "cost_usd": round(float(r["cost_usd"]), 8),
                    "calls": int(r["calls"]),
                    "input_tokens": int(r["input_tokens"]),
                    "output_tokens": int(r["output_tokens"]),
                }
                for r in stage_rows
            ],
            "by_model": [
                {
                    "model": str(r["model_name"]),
                    "cost_usd": round(float(r["cost_usd"]), 8),
                    "calls": int(r["calls"]),
                    "input_tokens": int(r["input_tokens"]),
                    "output_tokens": int(r["output_tokens"]),
                }
                for r in model_rows
            ],
            "series": series,
            "available_models": avail_models,
            "available_stages": avail_stages,
        }

    def list_llm_usage_events(
        self,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        model: str | None = None,
        stage: str | None = None,
        session_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Lista eventos individuais de uso LLM paginados (mais recentes primeiro)."""
        where_sql, params = _build_usage_where(
            date_from=date_from,
            date_to=date_to,
            model=model,
            stage=stage,
            session_id=session_id,
        )
        safe_limit = max(1, min(int(limit), 1000))
        safe_offset = max(0, int(offset))

        total_row = self.conn.execute(
            f"SELECT COUNT(*) AS n FROM llm_usage_events {where_sql}",
            params,
        ).fetchone()
        total = int(total_row["n"]) if total_row else 0

        rows = self.conn.execute(
            f"SELECT {_LLM_USAGE_COLUMNS} FROM llm_usage_events {where_sql} "
            "ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
            [*params, safe_limit, safe_offset],
        ).fetchall()

        return {
            "items": [_row_to_llm_usage_event(r) for r in rows],
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
        }

    def get_session_cost(self, session_id: str) -> float:
        """Retorna o custo total em USD associado a uma ``session_id``."""
        clean_id = _clean_opt(session_id)
        if not clean_id:
            return 0.0
        row = self.conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0.0) AS total FROM llm_usage_events WHERE session_id = ?",
            (clean_id,),
        ).fetchone()
        return round(float(row["total"]), 8) if row else 0.0

    def get_sessions_costs(self, session_ids: list[str]) -> dict[str, float]:
        """Retorna mapa ``{session_id: cost_usd}`` para uma lista de sessões."""
        cleaned = [sid for sid in (_clean_opt(s) for s in session_ids) if sid]
        if not cleaned:
            return {}
        found: dict[str, float] = {}
        chunk_size = 500
        for idx in range(0, len(cleaned), chunk_size):
            chunk = cleaned[idx : idx + chunk_size]
            placeholders = ", ".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"SELECT session_id, COALESCE(SUM(cost_usd), 0.0) AS total "
                f"FROM llm_usage_events WHERE session_id IN ({placeholders}) "
                "GROUP BY session_id",
                chunk,
            ).fetchall()
            for row in rows:
                found[str(row["session_id"])] = round(float(row["total"]), 8)
        return {sid: found.get(sid, 0.0) for sid in cleaned}

    def backfill_llm_usage_from_sessions(self, sessions_dir: Path) -> dict[str, int]:
        """Importa eventos de custo/uso LLM a partir de ``sessions_dir/*/session.jsonl``.

        A importação é estritamente idempotente (usa ``source_key = f"{session_id}:{line_no}"``
        e ignora eventos já registrados ao vivo via ``jev:<id>`` ou ``proxy:<id>``).
        """
        stats = {
            "sessions_scanned": 0,
            "events_found": 0,
            "inserted": 0,
            "skipped": 0,
        }
        if not sessions_dir.exists() or not sessions_dir.is_dir():
            return stats

        session_dirs = sorted(p for p in sessions_dir.iterdir() if p.is_dir())
        with self._transaction() as conn:
            for session_dir in session_dirs:
                jsonl_path = session_dir / "session.jsonl"
                if not jsonl_path.is_file():
                    continue
                stats["sessions_scanned"] += 1
                session_id = session_dir.name

                parsed_lines: list[tuple[int, dict[str, Any]]] = []
                step_cost_job_keys: set[str] = set()
                try:
                    with jsonl_path.open("r", encoding="utf-8", errors="replace") as fh:
                        for line_no, raw_line in enumerate(fh, start=1):
                            line = raw_line.strip()
                            if not line:
                                continue
                            try:
                                entry = json.loads(line)
                            except ValueError:
                                continue
                            if not isinstance(entry, dict):
                                continue
                            event_name = str(entry.get("event") or entry.get("message") or "").strip()
                            if event_name not in _BACKFILL_SUPPORTED_EVENTS:
                                continue
                            parsed_lines.append((line_no, entry))
                            if event_name == "apply: custo passo":
                                step_cost_job_keys.add(str(entry.get("job_id") or "__session__"))
                except OSError as exc:
                    logger.warning(
                        "falha ao ler session.jsonl durante backfill de custos",
                        extra={"path": str(jsonl_path), "error": str(exc)},
                    )
                    continue

                for line_no, entry in parsed_lines:
                    event_name = str(entry.get("event") or entry.get("message") or "").strip()
                    if event_name == "apply: resumo da execução do agente":
                        job_key = str(entry.get("job_id") or "__session__")
                        if job_key in step_cost_job_keys:
                            continue

                    cost_usd, input_tokens, output_tokens, cached_tokens = _extract_tokens_and_cost(entry)
                    if cost_usd is None and input_tokens is None and output_tokens is None:
                        continue

                    stats["events_found"] += 1

                    # Evita duplicar eventos já gravados ao vivo por JevClient ou MatcherBridge.
                    live_keys: list[str] = []
                    explicit_key = _clean_opt(entry.get("source_key"))
                    if explicit_key:
                        live_keys.append(explicit_key)
                    if event_name == "jev decision response" and entry.get("response_id"):
                        live_keys.append(f"jev:{str(entry['response_id']).strip()}")
                    if event_name == "Resume-Matcher LLM custo" and entry.get("generation_id"):
                        live_keys.append(f"proxy:{str(entry['generation_id']).strip()}")

                    already_live = False
                    for live_key in live_keys:
                        existing = conn.execute(
                            "SELECT 1 FROM llm_usage_events WHERE source_key = ? LIMIT 1",
                            (live_key,),
                        ).fetchone()
                        if existing is not None:
                            already_live = True
                            break
                    if already_live:
                        stats["skipped"] += 1
                        continue

                    ts_raw = _clean_opt(entry.get("ts"))
                    if not ts_raw:
                        ts_raw = datetime.fromtimestamp(jsonl_path.stat().st_mtime, UTC).isoformat()

                    latency_ms = _safe_float(entry.get("latency_ms"))
                    if latency_ms is None:
                        dur_s = _safe_float(entry.get("duration_s"))
                        if dur_s is not None:
                            latency_ms = round(dur_s * 1000.0, 1)

                    explicit_stage = _clean_opt(entry.get("stage"))
                    stage = (
                        _normalize_stage_name(explicit_stage)
                        if explicit_stage
                        else _infer_stage_from_session_id(session_id, event_name)
                    )
                    source_key = f"{session_id}:{line_no}"

                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO llm_usage_events (
                            ts, session_id, stage, event_name, job_id, model, provider,
                            input_tokens, output_tokens, cached_tokens, cost_usd,
                            latency_ms, source_key
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ts_raw,
                            session_id,
                            stage,
                            event_name,
                            _clean_opt(entry.get("job_id")),
                            _clean_opt(entry.get("model")),
                            _clean_opt(entry.get("provider")),
                            input_tokens,
                            output_tokens,
                            cached_tokens,
                            max(0.0, cost_usd if cost_usd is not None else 0.0),
                            latency_ms,
                            source_key,
                        ),
                    )
                    if cur.rowcount == 1:
                        stats["inserted"] += 1
                    else:
                        stats["skipped"] += 1

        return stats

    # ------------------------------------------------------------------ #
    # Motor Nativo de Currículos (master_resumes & tailored_resumes)
    # ------------------------------------------------------------------ #
    def upsert_master_resume(
        self,
        slot: str,
        *,
        language: str,
        structured_data: dict[str, Any],
        title: str | None = None,
        source_filename: str | None = None,
        raw_text: str = "",
        template_settings: dict[str, Any] | None = None,
        content_hash: str | None = None,
        legacy_resume_id: str | None = None,
        is_reviewed: bool | None = None,
    ) -> dict[str, Any]:
        normalized_slot = slot.strip().lower()
        if normalized_slot not in MASTER_RESUME_SLOTS:
            raise ValueError(f"slot inválido para master_resumes: {slot!r} (use 'pt' ou 'en')")
        now = utcnow().isoformat()
        structured_json = json.dumps(structured_data, ensure_ascii=False)
        template_json = (
            json.dumps(template_settings, ensure_ascii=False)
            if template_settings is not None
            else None
        )
        effective_hash = content_hash or hashlib.sha256(
            structured_json.encode("utf-8")
        ).hexdigest()
        insert_reviewed = 1 if is_reviewed is None else (1 if is_reviewed else 0)
        update_reviewed = None if is_reviewed is None else (1 if is_reviewed else 0)
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO master_resumes (
                    slot, language, title, source_filename, raw_text,
                    structured_json, template_settings, content_hash,
                    legacy_resume_id, is_reviewed, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slot) DO UPDATE SET
                    language          = excluded.language,
                    title             = COALESCE(excluded.title, master_resumes.title),
                    source_filename   = COALESCE(excluded.source_filename, master_resumes.source_filename),
                    raw_text          = excluded.raw_text,
                    structured_json   = excluded.structured_json,
                    template_settings = COALESCE(excluded.template_settings, master_resumes.template_settings),
                    content_hash      = excluded.content_hash,
                    legacy_resume_id  = COALESCE(excluded.legacy_resume_id, master_resumes.legacy_resume_id),
                    is_reviewed       = COALESCE(?, master_resumes.is_reviewed),
                    updated_at        = excluded.updated_at
                """,
                (
                    normalized_slot,
                    language.strip().lower() or normalized_slot,
                    _clean_opt(title),
                    _clean_opt(source_filename),
                    raw_text or "",
                    structured_json,
                    template_json,
                    effective_hash,
                    _clean_opt(legacy_resume_id),
                    insert_reviewed,
                    now,
                    now,
                    update_reviewed,
                ),
            )
        rec = self.get_master_resume(normalized_slot)
        assert rec is not None
        return rec

    def get_master_resume(self, slot: str) -> dict[str, Any] | None:
        normalized_slot = slot.strip().lower()
        row = self.conn.execute(
            "SELECT * FROM master_resumes WHERE slot = ?",
            (normalized_slot,),
        ).fetchone()
        return _row_to_master_resume(row) if row is not None else None

    def list_master_resumes(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM master_resumes ORDER BY CASE slot WHEN 'pt' THEN 0 ELSE 1 END"
        ).fetchall()
        return [_row_to_master_resume(r) for r in rows]

    def delete_master_resume(self, slot: str) -> bool:
        normalized_slot = slot.strip().lower()
        with self._transaction() as conn:
            cur = conn.execute(
                "DELETE FROM master_resumes WHERE slot = ?",
                (normalized_slot,),
            )
            return cur.rowcount > 0

    def upsert_tailored_resume(
        self,
        *,
        job_id: str,
        master_slot: str,
        language: str,
        structured_data: dict[str, Any],
        resume_id: str | None = None,
        prompt_id: str | None = None,
        model: str | None = None,
        headline_applied: str | None = None,
        template_settings: dict[str, Any] | None = None,
        job_keywords: dict[str, Any] | None = None,
        ats_score: float | None = None,
        ats_details: dict[str, Any] | None = None,
        warnings: list[str] | None = None,
    ) -> dict[str, Any]:
        normalized_slot = master_slot.strip().lower()
        if normalized_slot not in MASTER_RESUME_SLOTS:
            raise ValueError(f"master_slot inválido: {master_slot!r}")
        now = utcnow().isoformat()
        existing = self.get_tailored_resume_by_job(job_id)
        eff_id = _clean_opt(resume_id) or (existing["id"] if existing else hashlib.sha256(f"{job_id}:{now}".encode("utf-8")).hexdigest()[:32])
        structured_json = json.dumps(structured_data, ensure_ascii=False)
        template_json = (
            json.dumps(template_settings, ensure_ascii=False)
            if template_settings is not None
            else None
        )
        keywords_json = (
            json.dumps(job_keywords, ensure_ascii=False)
            if job_keywords is not None
            else None
        )
        ats_details_json = (
            json.dumps(ats_details, ensure_ascii=False)
            if ats_details is not None
            else None
        )
        warnings_json = (
            json.dumps(list(warnings), ensure_ascii=False)
            if warnings is not None
            else None
        )
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO tailored_resumes (
                    id, job_id, master_slot, language, prompt_id, model,
                    headline_applied, structured_json, template_settings,
                    job_keywords_json, ats_score, ats_details_json, warnings_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    id                = excluded.id,
                    master_slot       = excluded.master_slot,
                    language          = excluded.language,
                    prompt_id         = COALESCE(excluded.prompt_id, tailored_resumes.prompt_id),
                    model             = COALESCE(excluded.model, tailored_resumes.model),
                    headline_applied  = excluded.headline_applied,
                    structured_json   = excluded.structured_json,
                    template_settings = COALESCE(excluded.template_settings, tailored_resumes.template_settings),
                    job_keywords_json = COALESCE(excluded.job_keywords_json, tailored_resumes.job_keywords_json),
                    ats_score         = COALESCE(excluded.ats_score, tailored_resumes.ats_score),
                    ats_details_json  = COALESCE(excluded.ats_details_json, tailored_resumes.ats_details_json),
                    warnings_json     = COALESCE(excluded.warnings_json, tailored_resumes.warnings_json),
                    updated_at        = excluded.updated_at
                """,
                (
                    eff_id,
                    job_id,
                    normalized_slot,
                    language.strip().lower() or normalized_slot,
                    _clean_opt(prompt_id),
                    _clean_opt(model),
                    _clean_opt(headline_applied),
                    structured_json,
                    template_json,
                    keywords_json,
                    ats_score_or_none(ats_score),
                    ats_details_json,
                    warnings_json,
                    now,
                    now,
                ),
            )
        rec = self.get_tailored_resume_by_job(job_id)
        assert rec is not None
        return rec

    def get_tailored_resume_by_job(self, job_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM tailored_resumes WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        return _row_to_tailored_resume(row) if row is not None else None

    def get_tailored_resume(self, resume_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM tailored_resumes WHERE id = ?",
            (resume_id,),
        ).fetchone()
        return _row_to_tailored_resume(row) if row is not None else None

    def list_tailored_resumes(self, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM tailored_resumes ORDER BY updated_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [_row_to_tailored_resume(r) for r in rows]

    def save_tailored_cover_letter(
        self,
        job_id: str,
        cover_letter: str | None,
        *,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Persiste ou atualiza a cover letter vinculada ao currículo adaptado de ``job_id``."""
        existing = self.get_tailored_resume_by_job(job_id)
        if existing is None:
            raise KeyError(f"Currículo adaptado não encontrado para job_id={job_id!r}")
        now = utcnow().isoformat()
        cleaned = (cover_letter or "").strip() or None
        effective_model = _clean_opt(model) if cleaned is not None else None
        effective_updated = now if cleaned is not None else None
        with self._transaction() as conn:
            conn.execute(
                """
                UPDATE tailored_resumes
                SET cover_letter = ?,
                    cover_letter_model = COALESCE(?, cover_letter_model),
                    cover_letter_updated_at = ?,
                    updated_at = ?
                WHERE job_id = ?
                """,
                (
                    cleaned,
                    effective_model,
                    effective_updated,
                    now,
                    job_id,
                ),
            )
            if cleaned is None:
                conn.execute(
                    "UPDATE tailored_resumes SET cover_letter_model = NULL WHERE job_id = ?",
                    (job_id,),
                )
        updated = self.get_tailored_resume_by_job(job_id)
        assert updated is not None
        return updated

    def save_tailored_interview_prep(
        self,
        job_id: str,
        interview_prep: dict[str, Any] | None,
        *,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Persiste ou atualiza o Interview Prep estruturado vinculado a ``job_id``."""
        existing = self.get_tailored_resume_by_job(job_id)
        if existing is None:
            raise KeyError(f"Currículo adaptado não encontrado para job_id={job_id!r}")
        now = utcnow().isoformat()
        prep_json = (
            json.dumps(interview_prep, ensure_ascii=False)
            if interview_prep is not None
            else None
        )
        effective_model = _clean_opt(model) if prep_json is not None else None
        effective_updated = now if prep_json is not None else None
        with self._transaction() as conn:
            conn.execute(
                """
                UPDATE tailored_resumes
                SET interview_prep_json = ?,
                    interview_prep_model = ?,
                    interview_prep_updated_at = ?,
                    updated_at = ?
                WHERE job_id = ?
                """,
                (
                    prep_json,
                    effective_model,
                    effective_updated,
                    now,
                    job_id,
                ),
            )
        updated = self.get_tailored_resume_by_job(job_id)
        assert updated is not None
        return updated


def record_usage_best_effort(
    db_path: Path | None,
    *,
    ts: str | datetime | None = None,
    session_id: str | None = None,
    stage: str | None = None,
    event_name: str,
    job_id: str | None = None,
    model: str | None = None,
    provider: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cached_tokens: int | None = None,
    cost_usd: float,
    latency_ms: float | None = None,
    source_key: str | None = None,
) -> bool:
    """Registra uso/custo LLM diretamente no SQLite sem nunca propagar exceções ao chamador."""
    if db_path is None:
        return False
    parsed_cost = _safe_float(cost_usd)
    if parsed_cost is None:
        return False

    resolved_session_id = _clean_opt(session_id)
    resolved_stage = _clean_opt(stage)
    if resolved_session_id is None or resolved_stage is None:
        try:
            from src.logging_utils import get_active_session

            active = get_active_session()
            if active is not None:
                if resolved_session_id is None:
                    resolved_session_id = active.session_id
                if resolved_stage is None:
                    resolved_stage = _normalize_stage_name(active.command)
        except Exception:
            pass

    final_stage = (
        _normalize_stage_name(resolved_stage)
        if resolved_stage
        else _infer_stage_from_session_id(resolved_session_id, event_name)
    )
    if isinstance(ts, datetime):
        ts_iso = ts.isoformat()
    elif isinstance(ts, str) and ts.strip():
        ts_iso = ts.strip()
    else:
        ts_iso = utcnow().isoformat()

    conn: sqlite3.Connection | None = None
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path, timeout=2.0)
        conn.execute("PRAGMA journal_mode=WAL")
        _ensure_llm_usage_schema(conn)
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO llm_usage_events (
                ts, session_id, stage, event_name, job_id, model, provider,
                input_tokens, output_tokens, cached_tokens, cost_usd,
                latency_ms, source_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts_iso,
                resolved_session_id,
                final_stage,
                _clean_opt(event_name) or "llm_call",
                _clean_opt(job_id),
                _clean_opt(model),
                _clean_opt(provider),
                _safe_int(input_tokens),
                _safe_int(output_tokens),
                _safe_int(cached_tokens),
                max(0.0, parsed_cost),
                _safe_float(latency_ms),
                _clean_opt(source_key),
            ),
        )
        conn.commit()
        return cur.rowcount == 1
    except Exception as exc:
        logger.debug("record_usage_best_effort ignorou erro", extra={"error": str(exc)})
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _build_usage_where(
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    model: str | None = None,
    stage: str | None = None,
    session_id: str | None = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    clean_from = _clean_opt(date_from)
    if clean_from:
        if len(clean_from) == 10:
            clauses.append("substr(ts, 1, 10) >= ?")
        else:
            clauses.append("ts >= ?")
        params.append(clean_from)

    clean_to = _clean_opt(date_to)
    if clean_to:
        if len(clean_to) == 10:
            clauses.append("substr(ts, 1, 10) <= ?")
        else:
            clauses.append("ts <= ?")
        params.append(clean_to)

    clean_model = _clean_opt(model)
    if clean_model and clean_model.lower() != "all":
        clauses.append("model = ?")
        params.append(clean_model)

    clean_stage = _clean_opt(stage)
    if clean_stage and clean_stage.lower() != "all":
        clauses.append("stage = ?")
        params.append(_normalize_stage_name(clean_stage))

    clean_session = _clean_opt(session_id)
    if clean_session:
        clauses.append("session_id = ?")
        params.append(clean_session)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def _bucket_for_ts(ts: str, group_by: str) -> str:
    raw = (ts or "").strip()
    dt: datetime | None = None
    if raw:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            try:
                dt = datetime.fromisoformat(raw[:10])
            except ValueError:
                dt = None
    if dt is None:
        return raw[:10] if len(raw) >= 10 else (raw or "unknown")
    if group_by == "month":
        return f"{dt.year:04d}-{dt.month:02d}"
    if group_by == "week":
        iso = dt.isocalendar()
        return f"{iso.year:04d}-W{iso.week:02d}"
    return f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d}"


# ---------------------------------------------------------------------- #
# Mapeamento linha <-> modelo
# ---------------------------------------------------------------------- #
def _clean_opt(value: Any) -> str | None:
    if value is None:
        return None
    stripped = str(value).strip()
    return stripped or None


def ats_score_or_none(value: float | None) -> float | None:
    return float(value) if value is not None else None


def _job_to_row(job: JobPosting) -> tuple[object, ...]:
    updated_at = job.updated_at or job.created_at
    missing_json = (
        json.dumps(job.missing_requirements, ensure_ascii=False)
        if job.missing_requirements
        else None
    )
    ats_details_json = (
        json.dumps(job.ats_details, ensure_ascii=False)
        if job.ats_details is not None
        else None
    )
    return (
        job.id,
        job.canonical_url,
        str(normalize_platform(job.source_platform)),
        job.title,
        job.company,
        job.raw_jd,
        job.status.value,
        job.match_score,
        ats_score_or_none(job.ats_score),
        ats_details_json,
        missing_json,
        job.triage_reasoning,
        str(job.pdf_path) if job.pdf_path else None,
        job.hitl_reason,
        job.hitl_url,
        job.applied_at.isoformat() if job.applied_at else None,
        _clean_opt(job.posted_at),
        _clean_opt(job.posted_at_source),
        _clean_opt(job.expires_at),
        1 if job.duplicate_dismissed else 0,
        job.last_error,
        job.created_at.isoformat(),
        updated_at.isoformat(),
    )


def _row_to_job(row: sqlite3.Row) -> JobPosting:
    raw_missing = row["missing_requirements"]
    missing: list[str] = []
    if raw_missing:
        try:
            parsed = json.loads(raw_missing)
            if isinstance(parsed, list):
                missing = [str(item) for item in parsed]
        except json.JSONDecodeError:
            missing = []
    raw_ats_details = row["ats_details"]
    ats_details: dict[str, Any] | None = None
    if raw_ats_details:
        try:
            parsed_ats = json.loads(raw_ats_details)
            if isinstance(parsed_ats, dict):
                ats_details = parsed_ats
        except json.JSONDecodeError:
            ats_details = None
    return JobPosting(
        id=row["id"],
        canonical_url=row["canonical_url"],
        source_platform=normalize_platform(row["source_platform"]),
        title=row["title"],
        company=row["company"],
        raw_jd=row["raw_jd"],
        status=JobStatus(row["status"]),
        match_score=row["match_score"],
        ats_score=row["ats_score"],
        ats_details=ats_details,
        missing_requirements=missing,
        triage_reasoning=row["triage_reasoning"],
        pdf_path=Path(row["pdf_path"]) if row["pdf_path"] else None,
        hitl_reason=row["hitl_reason"],
        hitl_url=row["hitl_url"],
        applied_at=datetime.fromisoformat(row["applied_at"]) if row["applied_at"] else None,
        posted_at=row["posted_at"] if "posted_at" in row.keys() else None,
        posted_at_source=row["posted_at_source"] if "posted_at_source" in row.keys() else None,
        expires_at=row["expires_at"] if "expires_at" in row.keys() else None,
        duplicate_dismissed=bool(row["duplicate_dismissed"])
        if "duplicate_dismissed" in row.keys() and row["duplicate_dismissed"] is not None
        else False,
        last_error=row["last_error"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _row_to_llm_usage_event(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "ts": row["ts"],
        "session_id": row["session_id"],
        "stage": row["stage"],
        "event_name": row["event_name"],
        "job_id": row["job_id"],
        "model": row["model"],
        "provider": row["provider"],
        "input_tokens": int(row["input_tokens"]) if row["input_tokens"] is not None else None,
        "output_tokens": int(row["output_tokens"]) if row["output_tokens"] is not None else None,
        "cached_tokens": int(row["cached_tokens"]) if row["cached_tokens"] is not None else None,
        "cost_usd": round(float(row["cost_usd"]), 8),
        "latency_ms": float(row["latency_ms"]) if row["latency_ms"] is not None else None,
        "source_key": row["source_key"],
    }


def _row_to_form_question(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "normalized_question": row["normalized_question"],
        "question_text": row["question_text"],
        "answer": row["answer"],
        "category": row["category"],
        "language": row["language"],
        "status": row["status"],
        "times_seen": int(row["times_seen"]),
        "last_job_id": row["last_job_id"],
        "last_company": row["last_company"],
        "first_seen_at": row["first_seen_at"],
        "last_seen_at": row["last_seen_at"],
        "answered_at": row["answered_at"],
        "updated_at": row["updated_at"],
    }


def _parse_json_or_none(raw: Any) -> Any:
    if raw is None or not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _row_to_master_resume(row: sqlite3.Row) -> dict[str, Any]:
    structured = _parse_json_or_none(row["structured_json"])
    keys = row.keys()
    raw_reviewed = row["is_reviewed"] if "is_reviewed" in keys else 1
    return {
        "slot": row["slot"],
        "language": row["language"],
        "title": row["title"],
        "source_filename": row["source_filename"],
        "raw_text": row["raw_text"] or "",
        "structured_data": structured if isinstance(structured, dict) else {},
        "template_settings": _parse_json_or_none(row["template_settings"]),
        "content_hash": row["content_hash"],
        "legacy_resume_id": row["legacy_resume_id"],
        "is_reviewed": bool(raw_reviewed),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_tailored_resume(row: sqlite3.Row) -> dict[str, Any]:
    structured = _parse_json_or_none(row["structured_json"])
    keys = set(row.keys())
    cover_letter = row["cover_letter"] if "cover_letter" in keys else None
    cover_letter_model = row["cover_letter_model"] if "cover_letter_model" in keys else None
    cover_letter_updated_at = (
        row["cover_letter_updated_at"] if "cover_letter_updated_at" in keys else None
    )
    raw_interview_prep = (
        _parse_json_or_none(row["interview_prep_json"])
        if "interview_prep_json" in keys
        else None
    )
    interview_prep_model = (
        row["interview_prep_model"] if "interview_prep_model" in keys else None
    )
    interview_prep_updated_at = (
        row["interview_prep_updated_at"] if "interview_prep_updated_at" in keys else None
    )
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "master_slot": row["master_slot"],
        "language": row["language"],
        "prompt_id": row["prompt_id"],
        "model": row["model"],
        "headline_applied": row["headline_applied"],
        "structured_data": structured if isinstance(structured, dict) else {},
        "template_settings": _parse_json_or_none(row["template_settings"]),
        "job_keywords": _parse_json_or_none(row["job_keywords_json"]),
        "ats_score": float(row["ats_score"]) if row["ats_score"] is not None else None,
        "ats_details": _parse_json_or_none(row["ats_details_json"]),
        "warnings": _parse_json_or_none(row["warnings_json"]) or [],
        "cover_letter": cover_letter,
        "cover_letter_model": cover_letter_model,
        "cover_letter_updated_at": cover_letter_updated_at,
        "interview_prep": raw_interview_prep if isinstance(raw_interview_prep, dict) else None,
        "interview_prep_model": interview_prep_model,
        "interview_prep_updated_at": interview_prep_updated_at,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
