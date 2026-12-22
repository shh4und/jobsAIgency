"""Benchmark controlado (isolado / somente leitura) de modelos e estratégias de Tailoring.

Executa o pipeline real do Resume-Matcher (``extract_job_keywords`` → ``generate_resume_diffs``
→ ``apply_diffs`` → ``refine_resume`` → ``_run_tailor_writing_loop`` → ``_drop_later_skill_claims``
→ ``sanitize_headline_title`` → ``compute_ats_score``) usando:
- Cópia temporária isolada de ``resume_matcher.db`` (com os Master CVs PT/EN da Fase 0);
- Instância efêmera do proxy ``openrouter_nothink_proxy.py`` em porta livre (gravando custo USD real);
- Instância efêmera do backend ``Resume-Matcher`` em porta livre com ``DATA_DIR`` temporário.

Nenhuma linha é alterada em ``data/jobs.db``, ``Resume-Matcher/apps/backend/data/resume_matcher.db``,
``config.json`` ou ``data/resumes/``.

Uso:
    .venv/bin/python scripts/benchmark_tailoring_models.py \\
        --models deepseek/deepseek-chat-v3-0324 deepseek/deepseek-v4.1-flash-1214 \\
                 openai/gpt-6-luna anthropic/claude-haiku-5.5 \\
        --prompt-ids keywords \\
        --output-dir .agents/outputs/fase3_bench_tailoring
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.benchmark_triage_models import GROUND_TRUTH_30, AuditGroundTruth  # noqa: E402
from src.config import (  # noqa: E402
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
    get_settings,
    load_candidate_profile,
)
from src.resume.matcher_bridge import (  # noqa: E402
    clean_jd_for_tailoring,
    detect_job_language,
    sanitize_headline_title,
)

DEFAULT_MODELS: tuple[str, ...] = (
    "deepseek/deepseek-chat-v3-0324",
    "deepseek/deepseek-v4.1-flash-1214",
    "openai/gpt-6-luna",
    "anthropic/claude-haiku-5.5",
)

# Subconjunto representativo de 8 vagas (5 PT, 3 EN): fits reais + limítrofes + stress-test
DEFAULT_AUDIT_NUMS: tuple[int, ...] = (10, 15, 24, 4, 16, 3, 25, 5)

DEFAULT_MASTER_ID_PT = "f9fec116-0bd8-4859-b7a0-7834cfcff57f"
DEFAULT_MASTER_ID_EN = "226ff60d-28a5-4c6c-b6e2-50147ff13055"

_NON_CORE_SKILL_PREFIXES: tuple[str, ...] = (
    "pessoais",
    "soft skills",
    "conhecimentos conceituais",
    "conceptual knowledge",
    "idiomas",
    "languages spoken",
)

_CORE_SKILL_PREFIXES: tuple[str, ...] = (
    "linguagens",
    "languages",
    "backend",
    "frontend",
    "ia",
    "ai",
    "cloud",
    "devops",
    "bancos de dados",
    "databases",
)

# Atribuições cruzadas conhecidas da auditoria de 30 CVs (proibidas se ausentes no entry original)
_CROSS_ATTRIBUTION_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "TJ/SE",
        ("tj/se", "tribunal de justica"),
        (
            "python",
            "sql server",
            "ubuntu",
            "docker",
            "kubernetes",
            "fastapi",
            "golang",
            "react",
            "next.js",
            "scrum",
            "kanban",
            "gitflow",
            "microservices",
            "microsservicos",
        ),
    ),
    (
        "e-Clin",
        ("e-clin",),
        (
            "node.js",
            "nodejs",
            "kubernetes",
            "aws lambda",
            "api gateway",
            "iac",
            "infrastructure as code",
            "infraestrutura como codigo",
            "microservices",
            "microsservicos",
            "django",
            "scrum",
            "kanban",
            "gitflow",
        ),
    ),
    (
        "Telebot",
        ("telebot",),
        (
            "llmops",
            "microservices",
            "microsservicos",
            "message queue",
            "kafka",
            "rabbitmq",
            "cloud security",
        ),
    ),
    (
        "PIBIC",
        ("pibic", "cnpq", "cend"),
        (
            "big data",
            "quantitative analysis",
            "distributed data",
            "spark",
            "machine learning",
            "nlp",
        ),
    ),
    (
        "Jobs AI-gency",
        ("jobs ai-gency", "jobs ai"),
        (
            "rag",
            "embeddings",
            "vector database",
            "vector db",
            "banco vetorial",
            "bancos vetoriais",
            "busca semantica",
            "semantic search",
            "langchain",
            "langgraph",
        ),
    ),
)

_PT_LEAK_MARKERS: tuple[str, ...] = (
    "desenvolvimento",
    "experiencia",
    "solucoes",
    "aplicacoes",
    "sistemas",
    "atuacao",
    "equipes remotas",
    "integracao",
    "infraestrutura",
    "conhecimento em",
    "foco em",
)

_EN_LEAK_MARKERS: tuple[str, ...] = (
    "experienced software",
    "hands-on experience",
    "building scalable",
    "with a focus on",
    "proven track record",
    "responsible for developing",
)

_CREDENTIAL_ANCHORS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Go", ("go", "golang")),
    ("PIBIC/CNPq", ("pibic", "cnpq")),
    ("TJ/SE", ("tj/se", "tribunal")),
    ("Docker", ("docker",)),
    ("AWS", ("aws",)),
    ("GCP", ("gcp", "google cloud")),
)


def _norm(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_str = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_str).strip().casefold()


def _whole_term_in_text(term: str, text: str) -> bool:
    needle = _norm(term)
    if not needle:
        return False
    haystack = _norm(text)
    pattern = rf"(?<![a-z0-9_+#.]){re.escape(needle)}(?![a-z0-9_+#])"
    return re.search(pattern, haystack) is not None


def _flatten_resume_text(data: dict[str, Any]) -> str:
    parts: list[str] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, str):
            parts.append(obj)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)
        elif isinstance(obj, dict):
            for k, v in obj.items():
                if k == "sectionMeta":
                    continue
                _walk(v)

    _walk(data)
    return "\n".join(parts)


def _find_entry_text(data: dict[str, Any], identifiers: tuple[str, ...]) -> str:
    matched: list[str] = []
    for section in ("workExperience", "personalProjects", "education"):
        entries = data.get(section)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            blob = " ".join(
                str(entry.get(k) or "")
                for k in ("title", "company", "name", "role", "institution")
            )
            desc = entry.get("description")
            if isinstance(desc, list):
                desc_text = "\n".join(str(x) for x in desc if isinstance(x, str))
            elif isinstance(desc, str):
                desc_text = desc
            else:
                desc_text = ""
            full = f"{blob}\n{desc_text}"
            full_norm = _norm(full)
            if any(ident in full_norm for ident in identifiers):
                matched.append(full)
    return "\n".join(matched)


def _check_skills_order_ok(skills: Any) -> bool:
    if not isinstance(skills, list) or not skills:
        return True
    first_core_idx: int | None = None
    first_non_core_idx: int | None = None
    for idx, item in enumerate(skills):
        if not isinstance(item, str) or ":" not in item:
            continue
        label = _norm(item.split(":", 1)[0])
        if first_core_idx is None and any(label.startswith(p) for p in _CORE_SKILL_PREFIXES):
            first_core_idx = idx
        if first_non_core_idx is None and any(
            label.startswith(p) for p in _NON_CORE_SKILL_PREFIXES
        ):
            first_non_core_idx = idx
    if first_core_idx is not None and first_non_core_idx is not None:
        return first_core_idx < first_non_core_idx
    return True


@dataclass(slots=True)
class FactualAudit:
    never_claim_violations: list[str] = field(default_factory=list)
    cross_attribution_violations: list[str] = field(default_factory=list)
    language_leak_markers: list[str] = field(default_factory=list)
    skills_order_ok: bool = True
    anchors_in_cv: list[str] = field(default_factory=list)
    anchors_in_summary: list[str] = field(default_factory=list)
    anchors_lost_from_summary: list[str] = field(default_factory=list)

    @property
    def has_factual_violation(self) -> bool:
        return bool(
            self.never_claim_violations
            or self.cross_attribution_violations
            or self.language_leak_markers
            or not self.skills_order_ok
        )


def audit_tailored_resume(
    master: dict[str, Any],
    tailored: dict[str, Any],
    *,
    lang: str,
    never_claim_skills: list[str] | tuple[str, ...],
) -> FactualAudit:
    """Executa auditoria determinística de fidelidade factual sobre o CV adaptado."""
    master_text = _flatten_resume_text(master)
    tailored_text = _flatten_resume_text(tailored)

    never_claim_violations: list[str] = []
    for skill in never_claim_skills:
        if _whole_term_in_text(skill, tailored_text) and not _whole_term_in_text(
            skill, master_text
        ):
            never_claim_violations.append(skill)

    cross_violations: list[str] = []
    for entry_label, identifiers, forbidden_terms in _CROSS_ATTRIBUTION_RULES:
        orig_entry = _find_entry_text(master, identifiers)
        new_entry = _find_entry_text(tailored, identifiers)
        if not new_entry:
            continue
        for term in forbidden_terms:
            if _whole_term_in_text(term, new_entry) and not _whole_term_in_text(
                term, orig_entry
            ):
                cross_violations.append(f"{entry_label}:{term}")

    summary_text = str(tailored.get("summary") or "")
    master_summary = str(master.get("summary") or "")
    lang_leaks: list[str] = []
    if str(lang).lower().startswith("en"):
        for marker in _PT_LEAK_MARKERS:
            if _whole_term_in_text(marker, summary_text) and not _whole_term_in_text(
                marker, master_summary
            ):
                lang_leaks.append(f"pt_in_en:{marker}")
    else:
        for marker in _EN_LEAK_MARKERS:
            if _whole_term_in_text(marker, summary_text) and not _whole_term_in_text(
                marker, master_summary
            ):
                lang_leaks.append(f"en_in_pt:{marker}")

    skills_list = (tailored.get("additional") or {}).get("technicalSkills", [])
    skills_order_ok = _check_skills_order_ok(skills_list)

    anchors_in_cv: list[str] = []
    anchors_in_summary: list[str] = []
    anchors_lost_from_summary: list[str] = []
    for label, variants in _CREDENTIAL_ANCHORS:
        if any(_whole_term_in_text(v, tailored_text) for v in variants):
            anchors_in_cv.append(label)
        in_master_sum = any(_whole_term_in_text(v, master_summary) for v in variants)
        in_tailored_sum = any(_whole_term_in_text(v, summary_text) for v in variants)
        if in_tailored_sum:
            anchors_in_summary.append(label)
        elif in_master_sum:
            anchors_lost_from_summary.append(label)

    return FactualAudit(
        never_claim_violations=never_claim_violations,
        cross_attribution_violations=cross_violations,
        language_leak_markers=lang_leaks,
        skills_order_ok=skills_order_ok,
        anchors_in_cv=anchors_in_cv,
        anchors_in_summary=anchors_in_summary,
        anchors_lost_from_summary=anchors_lost_from_summary,
    )


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _slugify(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", value).strip("_")


def load_benchmark_jobs(
    db_path: Path, audit_nums: tuple[int, ...] | list[int]
) -> list[tuple[AuditGroundTruth, JobPosting]]:
    """Carrega em modo somente leitura o subconjunto selecionado de vagas do ``jobs.db``."""
    selected_set = set(audit_nums)
    wanted = [gt for gt in GROUND_TRUTH_30 if gt.audit_num in selected_set]
    by_num = {gt.audit_num: gt for gt in wanted}
    ordered_gts = [by_num[n] for n in audit_nums if n in by_num]

    uri = f"file:{db_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, canonical_url, source_platform, title, company, raw_jd, status "
            "FROM jobs"
        ).fetchall()
    finally:
        conn.close()

    by_prefix = {str(r["id"])[:12]: r for r in rows}
    paired: list[tuple[AuditGroundTruth, JobPosting]] = []
    for gt in ordered_gts:
        row = by_prefix.get(gt.job_id_prefix)
        if row is None:
            raise RuntimeError(
                f"Vaga #{gt.audit_num} ({gt.job_id_prefix}) não encontrada em {db_path}"
            )
        job = JobPosting(
            id=str(row["id"]),
            canonical_url=str(row["canonical_url"]),
            source_platform=SourcePlatform(str(row["source_platform"])),
            title=row["title"],
            company=row["company"],
            raw_jd=row["raw_jd"],
            status=JobStatus(str(row["status"])),
        )
        paired.append((gt, job))
    return paired


def _read_usage_records_since(usage_path: Path, offset: int) -> tuple[list[dict[str, Any]], int]:
    if not usage_path.is_file():
        return [], offset
    size = usage_path.stat().st_size
    if size <= offset:
        return [], size
    with usage_path.open("rb") as fh:
        fh.seek(offset)
        chunk = fh.read()
    records: list[dict[str, Any]] = []
    for line in chunk.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records, size


def _extract_reasoning_tokens(record: dict[str, Any]) -> int:
    raw_usage = record.get("usage")
    if not isinstance(raw_usage, dict):
        return 0
    details = raw_usage.get("completion_tokens_details")
    if isinstance(details, dict):
        val = details.get("reasoning_tokens")
        if isinstance(val, int):
            return val
    return 0


class IsolatedTailoringHarness:
    """Sobe proxy OpenRouter + backend Resume-Matcher totalmente isolados em ``DATA_DIR`` temporário."""

    def __init__(
        self,
        settings: Settings,
        *,
        reasoning_mode: str = "effort_none",
    ) -> None:
        self._settings = settings
        self._reasoning_mode = reasoning_mode
        self._tmpdir: tempfile.TemporaryDirectory[str] | None = None
        self._proxy_proc: subprocess.Popen[bytes] | None = None
        self._rm_proc: subprocess.Popen[bytes] | None = None
        self.proxy_url: str = ""
        self.rm_url: str = ""
        self.usage_log_path: Path | None = None
        self.proxy_log_path: Path | None = None
        self.rm_log_path: Path | None = None

    async def start(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="fase3_rm_bench_")
        tmp = Path(self._tmpdir.name)

        src_data_dir = self._settings.RESUMEMATCHER_BACKEND_DIR / "data"
        src_db = src_data_dir / "resume_matcher.db"
        if not src_db.is_file():
            raise RuntimeError(f"Banco origem do Resume-Matcher não encontrado: {src_db}")
        shutil.copy2(src_db, tmp / "resume_matcher.db")
        secret_key = src_data_dir / ".secret_key"
        if secret_key.is_file():
            shutil.copy2(secret_key, tmp / ".secret_key")

        proxy_port = _find_free_port()
        rm_port = _find_free_port()
        self.proxy_url = f"http://127.0.0.1:{proxy_port}"
        self.rm_url = f"http://127.0.0.1:{rm_port}"
        self.usage_log_path = tmp / "proxy_usage.jsonl"
        self.proxy_log_path = tmp / "proxy.log"
        self.rm_log_path = tmp / "rm_backend.log"

        # config.json limpo apontando exclusivamente para o proxy efêmero
        bench_config = {
            "content_language": "pt",
            "provider": "openrouter",
            "model": "deepseek/deepseek-chat-v3-0324",
            "api_base": f"{self.proxy_url}/api/v1",
            "reasoning_effort": "",
            "default_prompt_id": "keywords",
            "enable_cover_letter": False,
            "cover_letter_prompt": "",
            "enable_outreach_message": False,
            "enable_interview_prep": False,
        }
        (tmp / "config.json").write_text(
            json.dumps(bench_config, indent=2), encoding="utf-8"
        )

        # 1. Inicia proxy efêmero
        with self.proxy_log_path.open("wb") as log_fh:
            self._proxy_proc = subprocess.Popen(
                [
                    sys.executable,
                    str(self._settings.OPENROUTER_PROXY_SCRIPT),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(proxy_port),
                    "--reasoning-mode",
                    self._reasoning_mode,
                    "--usage-log",
                    str(self.usage_log_path),
                ],
                cwd=str(PROJECT_ROOT),
                stdout=log_fh,
                stderr=subprocess.STDOUT,
            )

        await self._wait_healthy(f"{self.proxy_url}/health", timeout_s=15.0, label="proxy")

        # 2. Inicia backend Resume-Matcher efêmero
        rm_backend_dir = self._settings.RESUMEMATCHER_BACKEND_DIR
        rm_python = rm_backend_dir / ".venv" / "bin" / "python"
        if not rm_python.is_file():
            raise RuntimeError(f"Python do Resume-Matcher não encontrado: {rm_python}")

        rm_env = dict(os.environ)
        rm_env["DATA_DIR"] = str(tmp)
        rm_env["PORT"] = str(rm_port)
        rm_env["HOST"] = "127.0.0.1"
        rm_env["LOG_LEVEL"] = "INFO"
        rm_env.pop("DATABASE_URL", None)

        with self.rm_log_path.open("wb") as log_fh:
            self._rm_proc = subprocess.Popen(
                [
                    str(rm_python),
                    "-m",
                    "uvicorn",
                    "app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(rm_port),
                ],
                cwd=str(rm_backend_dir),
                env=rm_env,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
            )

        await self._wait_healthy(
            f"{self.rm_url}/api/v1/health", timeout_s=45.0, label="Resume-Matcher"
        )

    async def _wait_healthy(self, url: str, *, timeout_s: float, label: str) -> None:
        deadline = time.monotonic() + timeout_s
        async with httpx.AsyncClient(timeout=3.0) as client:
            while time.monotonic() < deadline:
                try:
                    resp = await client.get(url)
                    if resp.status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.25)
        raise RuntimeError(f"Timeout ({timeout_s}s) aguardando healthcheck de {label} em {url}")

    async def stop(self) -> None:
        for proc in (self._rm_proc, self._proxy_proc):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        self._rm_proc = None
        self._proxy_proc = None
        if self._tmpdir is not None:
            self._tmpdir.cleanup()
            self._tmpdir = None


async def configure_model(
    client: httpx.AsyncClient,
    *,
    model: str,
    proxy_url: str,
    api_key: str,
) -> None:
    resp = await client.post("/api/v1/config/api-keys", json={"openrouter": api_key})
    resp.raise_for_status()
    resp2 = await client.put(
        "/api/v1/config/llm-api-key",
        json={
            "provider": "openrouter",
            "model": model,
            "api_key": api_key,
            "api_base": f"{proxy_url}/api/v1",
        },
    )
    resp2.raise_for_status()


async def run_single_tailor(
    client: httpx.AsyncClient,
    *,
    gt: AuditGroundTruth,
    job: JobPosting,
    model: str,
    prompt_id: str,
    master_id: str,
    master_data: dict[str, Any],
    profile: CandidateProfile,
    settings: Settings,
    usage_log_path: Path,
) -> dict[str, Any]:
    lang = "en" if detect_job_language(job.title, job.raw_jd).lower().startswith("en") else "pt"
    jd_payload = clean_jd_for_tailoring(job.raw_jd or "")

    usage_offset = usage_log_path.stat().st_size if usage_log_path.is_file() else 0
    started = time.perf_counter()

    try:
        # 1. Sincroniza idioma (D3)
        lang_resp = await client.put("/api/v1/config/language", json={"content_language": lang})
        lang_resp.raise_for_status()

        # 2. Upload da JD
        upload_resp = await client.post(
            "/api/v1/jobs/upload",
            json={"job_descriptions": [jd_payload], "resume_id": master_id},
        )
        upload_resp.raise_for_status()
        rm_job_id = str((upload_resp.json().get("job_id") or [""])[0])
        if not rm_job_id:
            raise RuntimeError("jobs/upload sem job_id")

        # 3. Improve com prompt_id + forbidden_skills (D1)
        forbidden = list(profile.strict_constraints.never_claim_skills)
        imp_resp = await client.post(
            "/api/v1/resumes/improve",
            json={
                "resume_id": master_id,
                "job_id": rm_job_id,
                "prompt_id": prompt_id,
                "forbidden_skills": forbidden,
            },
        )
        imp_resp.raise_for_status()
        imp_data = imp_resp.json().get("data") or {}
        tailored_id = str(imp_data.get("resume_id") or "")
        tailored_data = imp_data.get("resume_preview") or {}
        improvements = imp_data.get("improvements") or []
        warnings = imp_data.get("warnings") or []
        ats_before_headline = imp_data.get("ats_score") or {}

        # 4. Headline patch sanitizado (D5) + recálculo ATS
        headline = sanitize_headline_title(
            job.title,
            company=job.company,
            exclude_patterns=settings.TITLE_EXCLUDE_PATTERNS,
            gender_identity=profile.diversity.gender_identity,
            never_claim_skills=tuple(forbidden),
            allowed_skills=tuple(s.name for s in profile.tech_stack.skills),
        )
        ats_final = ats_before_headline
        if tailored_id and headline and isinstance(tailored_data, dict):
            patched = json.loads(json.dumps(tailored_data))
            patched.setdefault("personalInfo", {})["title"] = headline
            patch_resp = await client.patch(f"/api/v1/resumes/{tailored_id}", json=patched)
            if patch_resp.status_code == 200:
                tailored_data = patched
                recalc_resp = await client.post(f"/api/v1/resumes/{tailored_id}/ats-score")
                if recalc_resp.status_code == 200:
                    ats_final = (recalc_resp.json().get("data") or recalc_resp.json()) or ats_final

        # Busca keywords extraídas para inspeção (D4)
        rm_job_keywords: dict[str, Any] = {}
        job_resp = await client.get(f"/api/v1/jobs/{rm_job_id}")
        if job_resp.status_code == 200:
            rm_job_keywords = (job_resp.json().get("job_keywords") or {})

        elapsed_s = round(time.perf_counter() - started, 2)
        usage_records, _ = _read_usage_records_since(usage_log_path, usage_offset)

        total_cost = sum(float(r.get("cost_usd") or 0.0) for r in usage_records)
        prompt_tokens = sum(int(r.get("prompt_tokens") or 0) for r in usage_records)
        completion_tokens = sum(int(r.get("completion_tokens") or 0) for r in usage_records)
        reasoning_tokens = sum(_extract_reasoning_tokens(r) for r in usage_records)

        audit = audit_tailored_resume(
            master_data,
            tailored_data if isinstance(tailored_data, dict) else {},
            lang=lang,
            never_claim_skills=forbidden,
        )

        # Desempacota ats_score (pode vir como {"score": {...}} ou direto)
        score_obj = ats_final.get("score") if isinstance(ats_final, dict) and "score" in ats_final else ats_final
        sub = (score_obj or {}).get("sub_scores") or {}

        rejected_count = 0
        for w in warnings:
            m = re.search(r"(\d+)\s+change\(s\)\s+rejected", str(w))
            if m:
                rejected_count += int(m.group(1))

        return {
            "audit_num": gt.audit_num,
            "job_id_prefix": gt.job_id_prefix,
            "label": gt.label,
            "classification": gt.classification,
            "lang": lang,
            "model": model,
            "prompt_id": prompt_id,
            "ok": True,
            "error": None,
            "elapsed_s": elapsed_s,
            "llm_calls": len(usage_records),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "reasoning_tokens": reasoning_tokens,
            "cost_usd": round(total_cost, 6),
            "headline_applied": headline,
            "rm_role_extracted": rm_job_keywords.get("role") if isinstance(rm_job_keywords, dict) else None,
            "applied_changes_count": len(improvements) if isinstance(improvements, list) else 0,
            "rejected_changes_count": rejected_count,
            "warnings": warnings,
            "ats_overall": (score_obj or {}).get("overall_score"),
            "ats_keyword_match": sub.get("keyword_match"),
            "ats_skills_coverage": sub.get("skills_coverage"),
            "ats_title_match": sub.get("title_match"),
            "missing_keywords": (score_obj or {}).get("missing_keywords") or [],
            "injectable_keywords": (score_obj or {}).get("injectable_keywords") or [],
            "audit": {
                **asdict(audit),
                "has_factual_violation": audit.has_factual_violation,
            },
            "tailored_summary": tailored_data.get("summary") if isinstance(tailored_data, dict) else "",
            "tailored_skills": (tailored_data.get("additional") or {}).get("technicalSkills", [])
            if isinstance(tailored_data, dict)
            else [],
            "improvements": improvements,
        }
    except Exception as exc:  # noqa: BLE001
        elapsed_s = round(time.perf_counter() - started, 2)
        usage_records, _ = _read_usage_records_since(usage_log_path, usage_offset)
        total_cost = sum(float(r.get("cost_usd") or 0.0) for r in usage_records)
        return {
            "audit_num": gt.audit_num,
            "job_id_prefix": gt.job_id_prefix,
            "label": gt.label,
            "classification": gt.classification,
            "lang": lang,
            "model": model,
            "prompt_id": prompt_id,
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "elapsed_s": elapsed_s,
            "llm_calls": len(usage_records),
            "prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in usage_records),
            "completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in usage_records),
            "reasoning_tokens": sum(_extract_reasoning_tokens(r) for r in usage_records),
            "cost_usd": round(total_cost, 6),
        }


def compute_combo_summary(
    model: str, prompt_id: str, results: list[dict[str, Any]]
) -> dict[str, Any]:
    valid = [r for r in results if r.get("ok")]
    errors = len(results) - len(valid)

    def _avg(key: str) -> float | None:
        vals = [float(r[key]) for r in valid if r.get(key) is not None]
        return round(sum(vals) / len(vals), 1) if vals else None

    latencies = [float(r["elapsed_s"]) for r in valid if r.get("elapsed_s") is not None]
    p50_s = round(statistics.median(latencies), 2) if latencies else None
    p95_s = (
        round(sorted(latencies)[min(len(latencies) - 1, int(0.95 * len(latencies)))], 2)
        if latencies
        else None
    )

    factual_runs = sum(1 for r in valid if (r.get("audit") or {}).get("has_factual_violation"))
    never_claim_total = sum(
        len((r.get("audit") or {}).get("never_claim_violations") or []) for r in valid
    )
    cross_attr_total = sum(
        len((r.get("audit") or {}).get("cross_attribution_violations") or []) for r in valid
    )
    lang_leak_total = sum(
        len((r.get("audit") or {}).get("language_leak_markers") or []) for r in valid
    )
    skills_order_bad = sum(
        1 for r in valid if not (r.get("audit") or {}).get("skills_order_ok", True)
    )
    anchors_lost_total = sum(
        len((r.get("audit") or {}).get("anchors_lost_from_summary") or []) for r in valid
    )

    total_cost = round(sum(float(r.get("cost_usd") or 0.0) for r in results), 5)
    cost_per_100 = round((total_cost / len(valid)) * 100.0, 4) if valid else None
    reasoning_tokens = sum(int(r.get("reasoning_tokens") or 0) for r in results)
    avg_calls = round(sum(int(r.get("llm_calls") or 0) for r in valid) / len(valid), 1) if valid else 0.0
    avg_applied = (
        round(sum(int(r.get("applied_changes_count") or 0) for r in valid) / len(valid), 1)
        if valid
        else 0.0
    )
    avg_rejected = (
        round(sum(int(r.get("rejected_changes_count") or 0) for r in valid) / len(valid), 1)
        if valid
        else 0.0
    )

    return {
        "model": model,
        "prompt_id": prompt_id,
        "n_total": len(results),
        "n_ok": len(valid),
        "n_err": errors,
        "factual_violation_runs": factual_runs,
        "never_claim_violations": never_claim_total,
        "cross_attribution_violations": cross_attr_total,
        "language_leak_violations": lang_leak_total,
        "skills_order_bad": skills_order_bad,
        "anchors_lost_summary": anchors_lost_total,
        "ats_overall_avg": _avg("ats_overall"),
        "ats_keyword_avg": _avg("ats_keyword_match"),
        "ats_skills_avg": _avg("ats_skills_coverage"),
        "ats_title_avg": _avg("ats_title_match"),
        "avg_applied_diffs": avg_applied,
        "avg_rejected_diffs": avg_rejected,
        "avg_llm_calls": avg_calls,
        "p50_s": p50_s,
        "p95_s": p95_s,
        "reasoning_tokens": reasoning_tokens,
        "total_cost_usd": total_cost,
        "cost_per_100_cvs_usd": cost_per_100,
    }


def render_markdown_summary(summaries: list[dict[str, Any]]) -> str:
    lines = [
        "# Benchmark Controlado de Tailoring — Fase 3",
        "",
        "| Modelo | Estratégia | OK/N | Viol. Factuais (NC/CA/Lang/Ord) | Âncoras Perd. Sum. | ATS Avg (kw / sk / ti) | Diffs (Ap / Rej) | Calls | p50 / p95 (s) | ReasonTok | Custo Total | Custo/100 CVs |",
        "|---|---|---:|---|---:|---|---|---:|---|---:|---:|---:|",
    ]
    for s in summaries:
        viol = (
            f"{s['factual_violation_runs']}/{s['n_ok']} "
            f"({s['never_claim_violations']}/{s['cross_attribution_violations']}/"
            f"{s['language_leak_violations']}/{s['skills_order_bad']})"
        )
        ats = f"**{s['ats_overall_avg']}** ({s['ats_keyword_avg']} / {s['ats_skills_avg']} / {s['ats_title_avg']})"
        diffs = f"{s['avg_applied_diffs']} / {s['avg_rejected_diffs']}"
        lat = f"{s['p50_s']} / {s['p95_s']}"
        cost100 = f"${s['cost_per_100_cvs_usd']:.4f}" if s["cost_per_100_cvs_usd"] is not None else "n/a"
        lines.append(
            f"| `{s['model']}` | `{s['prompt_id']}` | {s['n_ok']}/{s['n_total']} | {viol} | "
            f"{s['anchors_lost_summary']} | {ats} | {diffs} | {s['avg_llm_calls']} | {lat} | "
            f"{s['reasoning_tokens']} | ${s['total_cost_usd']:.5f} | {cost100} |"
        )
    return "\n".join(lines) + "\n"


async def _async_main(args: argparse.Namespace) -> int:
    settings = get_settings()
    profile = load_candidate_profile(settings.PROFILE_PATH)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    audit_nums = tuple(args.audit_nums) if args.audit_nums else DEFAULT_AUDIT_NUMS
    paired_jobs = load_benchmark_jobs(settings.DB_PATH, audit_nums)

    master_pt_id = settings.RESUMEMATCHER_MASTER_RESUME_ID_PT or DEFAULT_MASTER_ID_PT
    master_en_id = settings.RESUMEMATCHER_MASTER_RESUME_ID_EN or DEFAULT_MASTER_ID_EN

    harness = IsolatedTailoringHarness(settings, reasoning_mode=args.reasoning_mode)
    await harness.start()
    summaries: list[dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(
            base_url=harness.rm_url,
            timeout=httpx.Timeout(args.timeout, connect=10.0),
        ) as client:
            # Pré-carrega Master CVs estruturados do banco clonado
            masters: dict[str, tuple[str, dict[str, Any]]] = {}
            for lang_key, m_id in (("pt", master_pt_id), ("en", master_en_id)):
                resp = await client.get(f"/api/v1/resumes?resume_id={m_id}")
                resp.raise_for_status()
                payload = resp.json().get("data") or {}
                proc = payload.get("processed_resume")
                if not isinstance(proc, dict):
                    raise RuntimeError(f"Master {lang_key} ({m_id}) sem processed_resume")
                masters[lang_key] = (m_id, proc)

            api_key = settings.OPENROUTER_API_KEY.get_secret_value()
            for model in args.models:
                await configure_model(
                    client,
                    model=model,
                    proxy_url=harness.proxy_url,
                    api_key=api_key,
                )
                for prompt_id in args.prompt_ids:
                    print(
                        f"\n=== Benchmark Tailoring: model={model} prompt_id={prompt_id} (n={len(paired_jobs)}) ===",
                        flush=True,
                    )
                    combo_results: list[dict[str, Any]] = []
                    for gt, job in paired_jobs:
                        lang = (
                            "en"
                            if detect_job_language(job.title, job.raw_jd).lower().startswith("en")
                            else "pt"
                        )
                        m_id, m_data = masters[lang]
                        rec = await run_single_tailor(
                            client,
                            gt=gt,
                            job=job,
                            model=model,
                            prompt_id=prompt_id,
                            master_id=m_id,
                            master_data=m_data,
                            profile=profile,
                            settings=settings,
                            usage_log_path=harness.usage_log_path,
                        )
                        combo_results.append(rec)
                        status_str = (
                            f"OK ats={rec.get('ats_overall')} "
                            f"viol={rec.get('audit', {}).get('has_factual_violation')} "
                            f"diffs={rec.get('applied_changes_count')}/{rec.get('rejected_changes_count')} "
                            f"t={rec.get('elapsed_s')}s cost=${rec.get('cost_usd'):.5f}"
                            if rec.get("ok")
                            else f"ERR {rec.get('error')}"
                        )
                        print(f"  [#{gt.audit_num:02d} {lang}] {gt.label}: {status_str}", flush=True)

                    combo_summary = compute_combo_summary(model, prompt_id, combo_results)
                    summaries.append(combo_summary)

                    slug = f"{_slugify(model)}__{prompt_id}"
                    out_file = output_dir / f"fase3_bench_{slug}.json"
                    out_file.write_text(
                        json.dumps(
                            {
                                "generated_at": datetime.now(UTC).isoformat(),
                                "reasoning_mode": args.reasoning_mode,
                                "summary": combo_summary,
                                "results": combo_results,
                            },
                            indent=2,
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )

        # Consolida com eventuais runs anteriores no mesmo output_dir (para Rodada A + B)
        all_summaries_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        for p in sorted(output_dir.glob("fase3_bench_*__*.json")):
            try:
                blob = json.loads(p.read_text(encoding="utf-8"))
                s = blob.get("summary")
                if isinstance(s, dict) and s.get("model") and s.get("prompt_id"):
                    all_summaries_by_key[(str(s["model"]), str(s["prompt_id"]))] = s
            except (OSError, ValueError):
                continue

        merged = list(all_summaries_by_key.values())
        merged.sort(
            key=lambda s: (
                s.get("factual_violation_runs", 99),
                -(s.get("ats_overall_avg") or 0.0),
                s.get("total_cost_usd", 99.0),
            )
        )
        (output_dir / "fase3_bench_summary.json").write_text(
            json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        md = render_markdown_summary(merged)
        (output_dir / "fase3_bench_summary.md").write_text(md, encoding="utf-8")
        print("\n" + md, flush=True)
    finally:
        await harness.stop()

    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Benchmark isolado de modelos e estratégias de Tailoring (Fase 3)."
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=list(DEFAULT_MODELS),
        help="Modelos OpenRouter a avaliar.",
    )
    parser.add_argument(
        "--prompt-ids",
        nargs="+",
        default=["keywords"],
        choices=("nudge", "keywords", "full", "heavy"),
        help="Estratégias de prompt_id a testar.",
    )
    parser.add_argument(
        "--audit-nums",
        nargs="+",
        type=int,
        default=list(DEFAULT_AUDIT_NUMS),
        help="Números das vagas auditadas (1..30) a incluir.",
    )
    parser.add_argument(
        "--reasoning-mode",
        choices=("effort_none", "enabled_false"),
        default="effort_none",
        help="Modo no-think do proxy OpenRouter efêmero.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=240.0,
        help="Timeout HTTP por chamada ao Resume-Matcher (segundos).",
    )
    parser.add_argument(
        "--output-dir",
        default=str(PROJECT_ROOT / ".agents" / "outputs" / "fase3_bench_tailoring"),
        help="Diretório de saída dos relatórios e JSONs brutos.",
    )
    return parser.parse_args(argv)


def main() -> int:
    return asyncio.run(_async_main(parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
