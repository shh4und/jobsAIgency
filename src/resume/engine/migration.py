# Copyright 2026 job-agent Contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Migração idempotente de Master CVs e Tailored CVs de ``resume_matcher.db`` para ``jobs.db``."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.db import JobRepository
from src.resume.engine.schemas import ResumeData, normalize_resume_data

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class MigrationReport:
    dry_run: bool = False
    source_db: str = ""
    target_db: str = ""
    backup_path: str | None = None
    masters_found: dict[str, str] = field(default_factory=dict)
    masters_imported: list[str] = field(default_factory=list)
    tailored_matched_jobs: int = 0
    tailored_imported: int = 0
    tailored_skipped_missing_source: int = 0
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _infer_master_slot(row: dict[str, Any]) -> str:
    title = str(row.get("title") or "").strip().lower()
    filename = str(row.get("filename") or "").strip().lower()
    marker = f"{title} {filename}"
    if (
        title.startswith("en_")
        or title.startswith("en-")
        or "_en" in marker
        or " en " in marker
        or filename.startswith("en_")
    ):
        return "en"
    if (
        title.startswith("pt_")
        or title.startswith("pt-")
        or "_pt" in marker
        or "-pt" in marker
        or "pt-br" in marker
        or "pt_br" in marker
    ):
        return "pt"

    processed = row.get("processed_data")
    if isinstance(processed, dict):
        summary = str(processed.get("summary") or "").lower()
        pt_hits = sum(
            1
            for tok in (
                "desenvolvedor",
                "engenheiro",
                "experiência",
                "sistemas",
                "formação",
                "habilidades",
                "atuando",
                "desenvolvendo",
                "anos",
            )
            if tok in summary
        )
        en_hits = sum(
            1
            for tok in (
                "engineer",
                "developer",
                "experience",
                "building",
                "scalable",
                "years",
                "software",
            )
            if tok in summary
        )
        if en_hits > pt_hits and pt_hits == 0:
            return "en"
    return "pt"


def _parse_json_field(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None
    return None


def _select_best_masters(
    rows: list[dict[str, Any]],
    *,
    preferred_pt_id: str | None = None,
    preferred_en_id: str | None = None,
) -> dict[str, dict[str, Any]]:
    by_id = {str(r["resume_id"]): r for r in rows if r.get("resume_id")}
    selected: dict[str, dict[str, Any]] = {}

    if preferred_pt_id and preferred_pt_id in by_id:
        selected["pt"] = by_id[preferred_pt_id]
    if preferred_en_id and preferred_en_id in by_id:
        selected["en"] = by_id[preferred_en_id]

    # Ordena do mais recente (updated_at / v2) para o mais antigo
    ordered = sorted(
        rows,
        key=lambda r: (
            "v2" in str(r.get("title") or "").lower()
            or "v2" in str(r.get("filename") or "").lower(),
            bool(r.get("is_default_master")),
            str(r.get("updated_at") or ""),
            str(r.get("created_at") or ""),
        ),
        reverse=True,
    )
    for row in ordered:
        slot = _infer_master_slot(row)
        if slot not in selected:
            selected[slot] = row

    return selected


def migrate_from_resume_matcher_db(
    *,
    source_db_path: Path,
    target_db_path: Path,
    preferred_pt_id: str | None = None,
    preferred_en_id: str | None = None,
    dry_run: bool = False,
    create_backup: bool = True,
    import_tailored: bool = True,
) -> MigrationReport:
    """Importa Master CVs (PT/EN) e Tailored CVs vinculados do ``resume_matcher.db`` para ``jobs.db``."""
    report = MigrationReport(
        dry_run=dry_run,
        source_db=str(source_db_path),
        target_db=str(target_db_path),
    )
    if not source_db_path.is_file():
        report.warnings.append(f"Banco legado não encontrado: {source_db_path}")
        return report

    src_conn = sqlite3.connect(f"file:{source_db_path}?mode=ro", uri=True)
    src_conn.row_factory = sqlite3.Row
    try:
        raw_masters = src_conn.execute(
            """
            SELECT resume_id, content, filename, title, is_master, is_default_master,
                   processed_data, template_settings, processing_status, created_at, updated_at
            FROM resumes
            WHERE is_master = 1 AND processing_status = 'ready'
            """
        ).fetchall()

        parsed_masters: list[dict[str, Any]] = []
        for r in raw_masters:
            pdata = _parse_json_field(r["processed_data"])
            if not isinstance(pdata, dict):
                continue
            parsed_masters.append(
                {
                    "resume_id": str(r["resume_id"]),
                    "content": str(r["content"] or ""),
                    "filename": r["filename"],
                    "title": r["title"],
                    "is_default_master": bool(r["is_default_master"]),
                    "processed_data": pdata,
                    "template_settings": _parse_json_field(r["template_settings"]),
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
            )

        selected_masters = _select_best_masters(
            parsed_masters,
            preferred_pt_id=preferred_pt_id,
            preferred_en_id=preferred_en_id,
        )
        for slot, m in selected_masters.items():
            report.masters_found[slot] = m["resume_id"]

        if not dry_run and create_backup and target_db_path.is_file():
            stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
            backup_path = target_db_path.with_name(
                f"{target_db_path.name}.bak_fut1_{stamp}"
            )
            shutil.copy2(target_db_path, backup_path)
            report.backup_path = str(backup_path)

        # Inspeciona jobs existentes no target DB (para vincular tailored_resumes)
        tailored_candidates: list[tuple[str, str, str, float | None, dict[str, Any]]] = []
        if target_db_path.is_file():
            tgt_ro = sqlite3.connect(f"file:{target_db_path}?mode=ro", uri=True)
            tgt_ro.row_factory = sqlite3.Row
            try:
                rows = tgt_ro.execute(
                    "SELECT id, title, ats_score, ats_details FROM jobs WHERE ats_details IS NOT NULL"
                ).fetchall()
                for row in rows:
                    details = _parse_json_field(row["ats_details"])
                    if not isinstance(details, dict):
                        continue
                    tr_id = str(details.get("tailored_resume_id") or "").strip()
                    if tr_id:
                        tailored_candidates.append(
                            (
                                str(row["id"]),
                                tr_id,
                                str(row["title"] or ""),
                                float(row["ats_score"]) if row["ats_score"] is not None else None,
                                details,
                            )
                        )
            finally:
                tgt_ro.close()

        report.tailored_matched_jobs = len(tailored_candidates)

        # Carrega tailored rows correspondentes do banco legado
        tailored_payloads: list[dict[str, Any]] = []
        if import_tailored and tailored_candidates:
            id_to_slot = {m["resume_id"]: slot for slot, m in selected_masters.items()}
            for job_id, tr_id, _title, ats_score, details in tailored_candidates:
                tr_row = src_conn.execute(
                    """
                    SELECT resume_id, parent_id, processed_data, template_settings,
                           created_at, updated_at
                    FROM resumes
                    WHERE resume_id = ?
                    """,
                    (tr_id,),
                ).fetchone()
                if tr_row is None:
                    report.tailored_skipped_missing_source += 1
                    continue
                pdata = _parse_json_field(tr_row["processed_data"])
                if not isinstance(pdata, dict):
                    report.tailored_skipped_missing_source += 1
                    continue
                parent_id = str(tr_row["parent_id"] or "")
                slot = id_to_slot.get(parent_id) or _infer_master_slot(
                    {"title": "", "filename": "", "processed_data": pdata}
                )
                tailored_payloads.append(
                    {
                        "id": tr_id,
                        "job_id": job_id,
                        "master_slot": slot,
                        "language": "en" if slot == "en" else "pt",
                        "headline_applied": details.get("headline_applied"),
                        "structured_data": ResumeData.model_validate(
                            normalize_resume_data(pdata)
                        ).model_dump(),
                        "template_settings": _parse_json_field(tr_row["template_settings"]),
                        "ats_score": ats_score,
                        "ats_details": details,
                    }
                )

        if dry_run:
            report.masters_imported = sorted(selected_masters.keys())
            report.tailored_imported = len(tailored_payloads)
            return report

        with JobRepository(target_db_path) as repo:
            for slot, m in selected_masters.items():
                structured = ResumeData.model_validate(
                    normalize_resume_data(m["processed_data"])
                ).model_dump()
                content_hash = hashlib.sha256(
                    json.dumps(structured, sort_keys=True, ensure_ascii=False).encode("utf-8")
                ).hexdigest()
                repo.upsert_master_resume(
                    slot=slot,
                    language="en" if slot == "en" else "pt",
                    title=m["title"],
                    source_filename=m["filename"],
                    raw_text=m["content"],
                    structured_data=structured,
                    template_settings=m["template_settings"],
                    content_hash=content_hash,
                    legacy_resume_id=m["resume_id"],
                )
                report.masters_imported.append(slot)

            for item in tailored_payloads:
                repo.upsert_tailored_resume(
                    job_id=item["job_id"],
                    master_slot=item["master_slot"],
                    language=item["language"],
                    structured_data=item["structured_data"],
                    resume_id=item["id"],
                    headline_applied=item["headline_applied"],
                    template_settings=item["template_settings"],
                    ats_score=item["ats_score"],
                    ats_details=item["ats_details"],
                )
                report.tailored_imported += 1

        report.masters_imported.sort()
        return report
    finally:
        src_conn.close()
