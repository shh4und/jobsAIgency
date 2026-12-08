"""Camada de persistência SQLite (``data/jobs.db``) sem ORM.

A chave primária ``id`` é o SHA-256 da ``canonical_url``; inserções usam
``INSERT OR IGNORE`` para deduplicar vagas repetidas entre alertas de LinkedIn,
Glassdoor, Indeed e agregadores.

Inclui migração automática idempotente para atualizar a constraint ``CHECK (status IN (...))``
e novas colunas em bancos ``jobs.db`` criados na Fase 1.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from src.config import JobPosting, JobStatus, SourcePlatform, utcnow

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
    last_error           TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
)"""

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS jobs {_TABLE_BODY};
CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs (status, created_at);
"""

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


class JobRepository:
    """Repositório de vagas sobre ``sqlite3`` nativo.

    Uso::

        with JobRepository(settings.DB_PATH) as repo:
            repo.insert_job(job)
    """

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn: sqlite3.Connection | None = None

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
        """Insere a vaga; retorna ``False`` se já existir (duplicata ignorada)."""
        with self._transaction() as conn:
            cur = conn.execute(
                f"INSERT OR IGNORE INTO jobs ({_COLUMNS}) VALUES ({_PLACEHOLDERS})",
                _job_to_row(job),
            )
            return cur.rowcount == 1

    def insert_jobs(self, jobs: Iterable[JobPosting]) -> list[JobPosting]:
        """Insere várias vagas em uma transação; retorna apenas as efetivamente novas."""
        inserted: list[JobPosting] = []
        with self._transaction() as conn:
            for job in jobs:
                cur = conn.execute(
                    f"INSERT OR IGNORE INTO jobs ({_COLUMNS}) VALUES ({_PLACEHOLDERS})",
                    _job_to_row(job),
                )
                if cur.rowcount == 1:
                    inserted.append(job)
        return inserted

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
        clear_hitl = status in (JobStatus.CV_READY, JobStatus.EXPIRED, JobStatus.APPLIED)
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
    ) -> bool:
        """Preenche metadados extraídos da página da vaga."""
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
                (_clean_opt(title), _clean_opt(company), _clean_opt(raw_jd), utcnow().isoformat(), job_id),
            )
        return cur.rowcount == 1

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
    ) -> bool:
        """Salva ``raw_jd``, ``title`` e ``company`` e atualiza o status (padrão ``JD_FETCHED``)."""
        cleaned_jd = raw_jd.strip()
        if not cleaned_jd:
            raise ValueError("raw_jd não pode ser vazio")
        target_status = JobStatus(status)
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
                    utcnow().isoformat(),
                    job_id,
                ),
            )
        return cur.rowcount == 1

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
                           WHEN instr(triage_reasoning, ?) > 0 THEN triage_reasoning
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
                    note,
                    now_iso,
                    job_id,
                ),
            )
        updated = cur.rowcount == 1
        if not updated:
            logger.warning("mark_already_applied: vaga inexistente", extra={"job_id": job_id})
        return updated

    # ------------------------------------------------------------------ #
    # Leitura
    # ------------------------------------------------------------------ #
    def get_job(self, job_id: str) -> JobPosting | None:
        row = self.conn.execute(f"SELECT {_COLUMNS} FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _row_to_job(row) if row else None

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
        return {
            "counts": counts,
            "total_jobs": int(row["total"]) if row else 0,
            "applied_today": self.count_applied_today(),
            "avg_match_score": avg_match,
            "avg_ats_score": avg_ats,
        }


# ---------------------------------------------------------------------- #
# Mapeamento linha <-> modelo
# ---------------------------------------------------------------------- #
def _clean_opt(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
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
        job.source_platform.value,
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
        source_platform=SourcePlatform(row["source_platform"]),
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
        last_error=row["last_error"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )
