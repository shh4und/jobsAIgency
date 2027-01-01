#!/usr/bin/env python3
"""Migra Master CVs (PT/EN) e Tailored CVs de resume_matcher.db para data/jobs.db.

Uso:
    .venv/bin/python scripts/migrate_resume_matcher_db.py --dry-run
    .venv/bin/python scripts/migrate_resume_matcher_db.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import get_settings
from src.resume.engine.migration import migrate_from_resume_matcher_db


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Importa Master CVs e currículos adaptados de resume_matcher.db para jobs.db."
    )
    parser.add_argument(
        "--source-db",
        type=Path,
        default=None,
        help="Caminho para resume_matcher.db (padrão: ../Resume-Matcher/apps/backend/data/resume_matcher.db).",
    )
    parser.add_argument(
        "--target-db",
        type=Path,
        default=None,
        help="Caminho para jobs.db (padrão: Settings.DB_PATH).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Apenas inspeciona e exibe o que seria migrado, sem alterar jobs.db.",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Não cria backup timestamped de jobs.db antes da migração.",
    )
    parser.add_argument(
        "--masters-only",
        action="store_true",
        help="Importa apenas os Master CVs (PT/EN), ignorando tailored_resumes.",
    )
    parser.add_argument(
        "--pt-id",
        type=str,
        default=None,
        help="UUID explícito do Master CV em PT-BR no banco legado (opcional).",
    )
    parser.add_argument(
        "--en-id",
        type=str,
        default=None,
        help="UUID explícito do Master CV em EN no banco legado (opcional).",
    )
    args = parser.parse_args()

    settings = get_settings()
    source_db = args.source_db or (
        settings.RESUMEMATCHER_BACKEND_DIR / "data" / "resume_matcher.db"
    )
    target_db = args.target_db or settings.DB_PATH
    preferred_pt_id = args.pt_id or os.getenv("RESUMEMATCHER_MASTER_RESUME_ID_PT") or None
    preferred_en_id = args.en_id or os.getenv("RESUMEMATCHER_MASTER_RESUME_ID_EN") or None

    report = migrate_from_resume_matcher_db(
        source_db_path=source_db,
        target_db_path=target_db,
        preferred_pt_id=preferred_pt_id,
        preferred_en_id=preferred_en_id,
        dry_run=args.dry_run,
        create_backup=not args.no_backup,
        import_tailored=not args.masters_only,
    )
    print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
