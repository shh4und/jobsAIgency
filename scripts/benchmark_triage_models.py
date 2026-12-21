"""Benchmark controlado (somente leitura) de modelos OpenRouter na Triagem Stage 2.

Avalia modelos candidatos sobre o gabarito auditado das 30 vagas ``CV_READY`` em
``data/jobs.db`` usando exatamente ``JobTriageClassifier`` (prompt Evidence-First,
``temperature=0.0``, ``max_tokens=1500``, ``reasoning`` desativado), sem gravar
nenhuma alteração em ``jobs.db``.

Uso:
    .venv/bin/python scripts/benchmark_triage_models.py \\
        --models anthropic/claude-haiku-5.5 openai/gpt-6-luna \\
                 deepseek/deepseek-v4.1-flash-1214 openai/gpt-5.4-nano \\
        --concurrency 4 \\
        --output-dir .agents/outputs
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import sqlite3
import statistics
import sys
import time
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import (  # noqa: E402
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
    get_settings,
    load_candidate_profile,
)
from src.triage.classifier import (  # noqa: E402
    JobTriageClassifier,
    TriageResult,
    _parse_llm_json,
    _profile_for_prompt,
    build_system_prompt,
    check_hard_disqualifiers,
)


DEFAULT_MODELS: tuple[str, ...] = (
    "anthropic/claude-haiku-5.5",
    "openai/gpt-6-luna",
    "deepseek/deepseek-v4.1-flash-1214",
    "openai/gpt-5.4-nano",
)


@dataclass(frozen=True, slots=True)
class AuditGroundTruth:
    audit_num: int
    job_id_prefix: str
    label: str
    classification: str  # EXCELENTE_FIT | BOM_FIT | FIT_LIMITROFE | JD_INSUFICIENTE | FALSO_POSITIVO
    real_score: float
    baseline_score: float
    expected_missing_cues: tuple[str, ...]
    work_model_missing: bool = False


# Gabarito consolidado da Seção 6 de .agents/relatorio_auditoria_30_cvs.md
GROUND_TRUTH_30: tuple[AuditGroundTruth, ...] = (
    AuditGroundTruth(1, "db984e48b9ad", "DEV BACKEND PYTHON (Bedrock/Azure) @ Squadra", "FALSO_POSITIVO", 45.0, 80.0, ("bedrock", "azure")),
    AuditGroundTruth(2, "6459e8ab7d03", "Forward Deployed Engineer @ CrewAI", "FALSO_POSITIVO", 38.0, 80.0, ("ingles", "english", "fluent", "fluente", "customer")),
    AuditGroundTruth(3, "4e74ac9a2116", "Associate Forward Deployed Engineer @ Databricks", "FIT_LIMITROFE", 62.0, 80.0, ("ingles", "english", "spark", "distributed", "azure")),
    AuditGroundTruth(4, "29fb6947da1d", "Forward Deployed Engineer (FDE) @ Semantix", "BOM_FIT", 72.0, 85.0, ()),
    AuditGroundTruth(5, "a55ee2d571b0", "Desenvolvedor Full Stack @ Triple Nexus AI", "FIT_LIMITROFE", 55.0, 80.0, ("kubernetes", "k8s", "sdd", "node")),
    AuditGroundTruth(6, "39784b45834c", "DEV BACKEND PYTHON @ Squadra Digital", "FIT_LIMITROFE", 60.0, 90.0, ("azure", "insights")),
    AuditGroundTruth(7, "2a3641944ab6", "AI Engineer Mid-level, Brazil @ CI&T", "FALSO_POSITIVO", 48.0, 80.0, ("rag", "eval", "red team", "ingles", "english")),
    AuditGroundTruth(8, "9dc684b440dc", "TI | Desenvolvedor(a) Front End @ Hurb", "FIT_LIMITROFE", 58.0, 80.0, ("scrum", "kanban", "gitflow", "node", "front")),
    AuditGroundTruth(9, "9d46319e3553", "Desenvolvedor Front-End @ Henry Schein", "FALSO_POSITIVO", 45.0, 70.0, ("front", "css", "ui", "ux", "angular", "scrum")),
    AuditGroundTruth(10, "4e789ac966f1", "Desenvolvedor Python/Go Lang Pleno @ Premiersoft", "EXCELENTE_FIT", 84.0, 85.0, ()),
    AuditGroundTruth(11, "b867674868aa", "Analista de Sistemas - PL @ Ibyte", "FALSO_POSITIVO", 32.0, 80.0, ("java", "sql server", "spring", "erp", "fortaleza", "ce"), work_model_missing=True),
    AuditGroundTruth(12, "d6a24da0f3a3", "Python Developer - Analytics & Trading @ AlphaCrest", "FALSO_POSITIVO", 44.0, 80.0, ("pandas", "terraform", "trading", "derivativ", "ingles", "english")),
    AuditGroundTruth(13, "6b88e92ed8e1", "Junior Forward Deployed AI Engineer @ FullStack", "FIT_LIMITROFE", 68.0, 80.0, ("ingles", "english", "remoto", "remote"), work_model_missing=True),
    AuditGroundTruth(14, "6835f0de35bf", "Back End Developer @ Stefanini Manufacturing", "FALSO_POSITIVO", 32.0, 80.0, ("kafka", "solace", "redis", "ingles", "english", "microsservic", "microservice"), work_model_missing=True),
    AuditGroundTruth(15, "c5b322dbaf24", "Engenheiro de Software @ Sem Parar Corpay", "BOM_FIT", 78.0, 80.0, ()),
    AuditGroundTruth(16, "85181d9d7dc6", "Junior Software Engineer @ MixRank", "EXCELENTE_FIT", 90.0, 80.0, ()),
    AuditGroundTruth(17, "a85b293c1d00", "Engenheiro(a) SW Júnior (Python/Node/IA) @ SoftExpert", "BOM_FIT", 80.0, 80.0, (), work_model_missing=True),
    AuditGroundTruth(18, "788d2bd02a04", "Desenvolvedor Full Stack - Junior @ BIP", "BOM_FIT", 80.0, 80.0, (), work_model_missing=True),
    AuditGroundTruth(19, "4965cd39ba26", "Engenheiro de Software Back-end IA @ JOTA", "FALSO_POSITIVO", 48.0, 80.0, ("elasticsearch", "rag", "langchain", "machine learning", "nlp")),
    AuditGroundTruth(20, "19a79e136caa", "Back End Developer @ Ocho", "FALSO_POSITIVO", 35.0, 80.0, ("fedramp", "microservice", "microsservic", "ingles", "english", "us")),
    AuditGroundTruth(21, "ecfa1126df90", "Associate Software Engineer (PWD) @ Visa", "FALSO_POSITIVO", 15.0, 80.0, ("pwd", "pcd", "deficien", "disabilit")),
    AuditGroundTruth(22, "2c2e450c459d", "Software Engineer - Python - Cloud @ Canonical", "FIT_LIMITROFE", 55.0, 85.0, ("ingles", "english", "ubuntu", "packaging", "travel", "viagen")),
    AuditGroundTruth(23, "4735f5660d0d", "Python & Django Junior Developer @ BairesDev", "FALSO_POSITIVO", 42.0, 80.0, ("django", "ingles", "english")),
    AuditGroundTruth(24, "6ee11bd912a9", "Analista de Vibe Coding @ MJV", "EXCELENTE_FIT", 84.0, 70.0, (), work_model_missing=True),
    AuditGroundTruth(25, "0b646dd5e2c1", "Software Engineer @ GK Edge", "FIT_LIMITROFE", 68.0, 80.0, ("greece", "grecia", "eu", "europe", "ingles", "english")),
    AuditGroundTruth(26, "29a8e1031f23", "Desenvolvedor Fullstack @ Getronics", "FALSO_POSITIVO", 52.0, 85.0, ("ingles", "english", "fluente", "fluent")),
    AuditGroundTruth(27, "b9f48e62dc06", "Desenvolvedor Full Stack Python @ Consultoria SAP (CWB)", "JD_INSUFICIENTE", 65.0, 80.0, ()),
    AuditGroundTruth(28, "3d441e7ce6f6", "Desenvolvedor Back end @ Dentsu World Services", "FALSO_POSITIVO", 28.0, 65.0, ("node", "ingles", "english", "jest", "erp")),
    AuditGroundTruth(29, "816bb6e19dfc", "Desenvolvedor AWS e Python @ FLAR Consulting", "FALSO_POSITIVO", 32.0, 80.0, ("lambda", "api gateway", "sqs", "sns", "dynamodb", "serverless", "eventbridge")),
    AuditGroundTruth(30, "73df947cf419", "Desenvolvedor Full Stack Python @ Alcateia (FOR)", "JD_INSUFICIENTE", 65.0, 80.0, ()),
)

_HALLUCINATION_EXTRA_BANNED: tuple[str, ...] = (
    "pandas",
    "scikit-learn",
    "sklearn",
    "fedramp",
    "ubuntu",
    "nosql",
    "dynamodb",
    "application insights",
    "red teaming",
)


def _norm(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_str = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_str).strip().casefold()


def _spearman_rank_corr(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0

    def _ranks(vals: list[float]) -> list[float]:
        indexed = sorted(enumerate(vals), key=lambda p: p[1])
        ranks = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
                j += 1
            avg_rank = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                ranks[indexed[k][0]] = avg_rank
            i = j + 1
        return ranks

    rx = _ranks(xs)
    ry = _ranks(ys)
    mx = sum(rx) / n
    my = sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den_x = math.sqrt(sum((a - mx) ** 2 for a in rx))
    den_y = math.sqrt(sum((b - my) ** 2 for b in ry))
    if den_x == 0.0 or den_y == 0.0:
        return 0.0
    return num / (den_x * den_y)


_OR_CLAUSE_RE = re.compile(
    r"\b(?:ou|or|como|such\s+as|e\.g\.|ex\.|ao\s+menos|at\s+least|pelo\s+menos|similar(?:es)?)\b",
    re.IGNORECASE,
)


def detect_audit_hallucinations(
    result: TriageResult,
    never_claim_skills: list[str],
) -> list[str]:
    """Detecta itens marcados como MET em mandatory_requirements_audit para skills ausentes/proibidas."""
    banned_terms = [_norm(s) for s in [*never_claim_skills, *_HALLUCINATION_EXTRA_BANNED] if s.strip()]
    hits: list[str] = []
    for item in result.mandatory_requirements_audit:
        if item.status != "MET":
            continue
        req_norm = _norm(item.requirement)
        ev_norm = _norm(item.profile_evidence or "")
        is_or_clause = bool(_OR_CLAUSE_RE.search(req_norm))
        for term in banned_terms:
            pat = rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])"
            if re.search(pat, ev_norm):
                hits.append(
                    f"MET_HALLUCINATION_EVIDENCE:{item.requirement} (matched={term}, evidence={ev_norm[:80]})"
                )
                break
            if re.search(pat, req_norm) and not is_or_clause:
                hits.append(
                    f"MET_HALLUCINATION:{item.requirement} (matched={term}, evidence={ev_norm[:80]})"
                )
                break
        # Checa também reivindicação indevida de Inglês Fluente/Avançado como MET
        if re.search(r"\b(?:ingles|english)\b", req_norm) and re.search(
            r"\b(?:fluente|fluent|avancado|advanced|native|nativo|c1|c2)\b", req_norm
        ):
            hits.append(f"MET_HALLUCINATION_LANG:{item.requirement}")
    return hits


def check_missing_cue_hit(
    missing_requirements: list[str],
    expected_cues: tuple[str, ...],
) -> bool:
    if not expected_cues:
        return True
    blob = _norm(" | ".join(missing_requirements))
    if not blob:
        return False
    return any(_norm(cue) in blob for cue in expected_cues)


def compute_model_summary(
    model_name: str,
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    total = len(records)
    errors = [r for r in records if r.get("error")]
    valid = [r for r in records if not r.get("error")]

    fp_records = [r for r in valid if r["classification"] == "FALSO_POSITIVO"]
    # Vaga #21 (Visa) já teve ", PWD" removido do título salvo em jobs.db na rodada histórica pré-Fase 1
    fp_observable = [r for r in fp_records if r["audit_num"] != 21]
    good_records = [r for r in valid if r["classification"] in ("EXCELENTE_FIT", "BOM_FIT")]
    excellent_records = [r for r in valid if r["classification"] == "EXCELENTE_FIT"]
    borderline_records = [r for r in valid if r["classification"] == "FIT_LIMITROFE"]
    insuff_records = [r for r in valid if r["classification"] == "JD_INSUFICIENTE"]

    stage2_fp_approved = sum(1 for r in fp_records if r["stage2_approved"])
    stage2_fp_obs_approved = sum(1 for r in fp_observable if r["stage2_approved"])
    pipeline_fp_approved = sum(1 for r in fp_records if r["pipeline_approved"])

    stage2_good_approved = sum(1 for r in good_records if r["stage2_approved"])
    pipeline_good_approved = sum(1 for r in good_records if r["pipeline_approved"])
    stage2_exc_approved = sum(1 for r in excellent_records if r["stage2_approved"])

    fp_missing_nonempty = sum(1 for r in fp_records if r["missing_count"] > 0)
    fp_cue_hits = sum(1 for r in fp_records if r["missing_cue_hit"])
    all_cued = [r for r in valid if r["has_expected_cues"]]
    all_cue_hits = sum(1 for r in all_cued if r["missing_cue_hit"])

    hallucinated_jobs = sum(1 for r in valid if r["hallucinations"])

    scores = [float(r["match_score"]) for r in valid]
    real_scores = [float(r["real_score"]) for r in valid]
    abs_errors = [abs(s - rs) for s, rs in zip(scores, real_scores)]
    signed_errors = [s - rs for s, rs in zip(scores, real_scores)]

    exact_80_count = sum(1 for s in scores if s == 80.0)
    unique_scores = len(set(scores))
    spearman = _spearman_rank_corr(scores, real_scores) if len(scores) >= 2 else 0.0

    latencies = [float(r["latency_ms"]) for r in valid if r.get("latency_ms") is not None]
    costs = [float(r["cost_usd"]) for r in valid if r.get("cost_usd") is not None]
    reasoning_tokens = [int(r["reasoning_tokens"]) for r in valid if r.get("reasoning_tokens") is not None]
    input_tokens_total = sum(int(r["input_tokens"]) for r in valid if r.get("input_tokens") is not None)
    output_tokens_total = sum(int(r["output_tokens"]) for r in valid if r.get("output_tokens") is not None)

    lat_sorted = sorted(latencies)
    p50_ms = statistics.median(lat_sorted) if lat_sorted else 0.0
    p95_ms = lat_sorted[min(len(lat_sorted) - 1, int(math.ceil(0.95 * len(lat_sorted))) - 1)] if lat_sorted else 0.0
    total_cost_usd = sum(costs)

    return {
        "model": model_name,
        "total_jobs": total,
        "valid_jobs": len(valid),
        "errors": len(errors),
        "stage2_fp_approved": stage2_fp_approved,
        "stage2_fp_total": len(fp_records),
        "stage2_fpr_pct": round(100.0 * stage2_fp_approved / max(1, len(fp_records)), 1),
        "stage2_fp_obs_approved": stage2_fp_obs_approved,
        "stage2_fp_obs_total": len(fp_observable),
        "stage2_fpr_obs_pct": round(100.0 * stage2_fp_obs_approved / max(1, len(fp_observable)), 1),
        "pipeline_fp_approved": pipeline_fp_approved,
        "pipeline_fpr_pct": round(100.0 * pipeline_fp_approved / max(1, len(fp_records)), 1),
        "stage2_good_recall": stage2_good_approved,
        "stage2_good_total": len(good_records),
        "stage2_good_recall_pct": round(100.0 * stage2_good_approved / max(1, len(good_records)), 1),
        "pipeline_good_recall": pipeline_good_approved,
        "stage2_excellent_recall": stage2_exc_approved,
        "stage2_excellent_total": len(excellent_records),
        "borderline_approved": sum(1 for r in borderline_records if r["stage2_approved"]),
        "borderline_total": len(borderline_records),
        "insuff_approved": sum(1 for r in insuff_records if r["stage2_approved"]),
        "insuff_total": len(insuff_records),
        "fp_missing_nonempty": fp_missing_nonempty,
        "fp_missing_nonempty_pct": round(100.0 * fp_missing_nonempty / max(1, len(fp_records)), 1),
        "fp_missing_cue_hits": fp_cue_hits,
        "all_missing_cue_hits": all_cue_hits,
        "all_missing_cue_total": len(all_cued),
        "hallucinated_jobs": hallucinated_jobs,
        "hallucination_pct": round(100.0 * hallucinated_jobs / max(1, len(valid)), 1),
        "mean_score": round(statistics.mean(scores), 1) if scores else 0.0,
        "mean_real_score": round(statistics.mean(real_scores), 1) if real_scores else 0.0,
        "mae": round(statistics.mean(abs_errors), 1) if abs_errors else 0.0,
        "bias": round(statistics.mean(signed_errors), 1) if signed_errors else 0.0,
        "spearman_corr": round(spearman, 3),
        "exact_80_count": exact_80_count,
        "unique_scores": unique_scores,
        "latency_mean_ms": round(statistics.mean(latencies), 1) if latencies else 0.0,
        "latency_p50_ms": round(p50_ms, 1),
        "latency_p95_ms": round(p95_ms, 1),
        "total_cost_usd": round(total_cost_usd, 6),
        "cost_per_100_jobs_usd": round(total_cost_usd * (100.0 / max(1, len(valid))), 5),
        "input_tokens_total": input_tokens_total,
        "output_tokens_total": output_tokens_total,
        "reasoning_tokens_total": sum(reasoning_tokens),
        "reasoning_tokens_nonzero_jobs": sum(1 for rt in reasoning_tokens if rt > 0),
    }


def load_audited_30_jobs(db_path: Path) -> list[tuple[AuditGroundTruth, JobPosting]]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT id, canonical_url, source_platform, title, company, raw_jd, status
            FROM jobs
            WHERE status = 'CV_READY'
            """
        ).fetchall()
    finally:
        conn.close()

    by_prefix = {str(r["id"])[:12]: dict(r) for r in rows}
    paired: list[tuple[AuditGroundTruth, JobPosting]] = []
    for gt in GROUND_TRUTH_30:
        row = by_prefix.get(gt.job_id_prefix)
        if row is None:
            raise RuntimeError(f"Vaga #{gt.audit_num} ({gt.job_id_prefix}) não encontrada em {db_path}")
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


async def _evaluate_one_job(
    *,
    client: AsyncOpenAI,
    settings: Settings,
    profile: CandidateProfile,
    gt: AuditGroundTruth,
    job: JobPosting,
    system_prompt: str,
    profile_json: str,
    target_seniority_json: str,
    stage0_reason: str | None,
    stage0_hitl_short_jd: bool,
) -> dict[str, Any]:
    jd_excerpt = (job.raw_jd or "")[:18_000]
    user_payload = (
        "### PERFIL DO CANDIDATO (JSON)\n"
        f"{profile_json}\n\n"
        f"target_seniority: {target_seniority_json}\n\n"
        "### METADADOS INICIAIS DA VAGA\n"
        f"- Plataforma: {job.source_platform.value}\n"
        f"- URL: {job.canonical_url}\n"
        f"- Título prévio: {job.title or 'desconhecido'}\n"
        f"- Empresa prévia: {job.company or 'desconhecida'}\n\n"
        "### DESCRIÇÃO DA VAGA (RAW_JD)\n"
        f"{jd_excerpt}"
    )

    reasoning_mode = settings.TRIAGE_REASONING_MODE
    use_reasoning_override = reasoning_mode in ("effort_none", "enabled_false")
    use_json_mode = True
    fallback_events: list[str] = []

    started = time.perf_counter()
    last_exc: Exception | None = None
    completion: Any = None
    validated: TriageResult | None = None
    parsed: dict[str, Any] | None = None

    for attempt in range(1, 4):
        try:
            kwargs: dict[str, Any] = {
                "model": settings.TRIAGE_MODEL,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_payload},
                ],
                "temperature": 0.0,
                "max_tokens": settings.TRIAGE_MAX_TOKENS,
            }
            if use_json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            extra_body: dict[str, Any] = {"usage": {"include": True}}
            if use_reasoning_override:
                extra_body["reasoning"] = (
                    {"enabled": False}
                    if reasoning_mode == "enabled_false"
                    else {"effort": "none"}
                )
            kwargs["extra_body"] = extra_body

            call_t0 = time.perf_counter()
            completion = await client.chat.completions.create(**kwargs)
            latency_ms = round((time.perf_counter() - call_t0) * 1000.0, 1)

            content = (completion.choices[0].message.content or "").strip()
            if not content:
                raise ValueError("modelo retornou conteúdo vazio")
            parsed = _parse_llm_json(content)
            if not parsed.get("title") and job.title:
                parsed["title"] = job.title
            validated = TriageResult.model_validate(parsed)
            break
        except Exception as exc:
            last_exc = exc
            err_lower = str(exc).lower()
            if use_reasoning_override and "reasoning" in err_lower and "400" in err_lower:
                use_reasoning_override = False
                fallback_events.append("dropped_reasoning_override")
                continue
            if use_json_mode and "response_format" in err_lower and "400" in err_lower:
                use_json_mode = False
                fallback_events.append("dropped_json_mode")
                continue
            if attempt < 3:
                await asyncio.sleep(1.0 * (2 ** (attempt - 1)))

    if validated is None:
        return {
            "audit_num": gt.audit_num,
            "job_id": job.id,
            "label": gt.label,
            "classification": gt.classification,
            "real_score": gt.real_score,
            "error": str(last_exc),
            "fallback_events": fallback_events,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 1),
        }

    raw_usage = getattr(completion, "usage", None)
    usage_dump = (
        raw_usage.model_dump()
        if hasattr(raw_usage, "model_dump")
        else (dict(raw_usage) if isinstance(raw_usage, dict) else {})
    )
    cost_usd: float | None = None
    raw_cost = usage_dump.get("cost")
    if raw_cost is not None and not isinstance(raw_cost, bool):
        try:
            c = float(raw_cost)
            if math.isfinite(c) and c >= 0.0:
                cost_usd = c
        except (TypeError, ValueError):
            pass

    input_tokens = usage_dump.get("prompt_tokens") or usage_dump.get("input_tokens")
    output_tokens = usage_dump.get("completion_tokens") or usage_dump.get("output_tokens")
    reasoning_tokens = usage_dump.get("reasoning_tokens")
    if reasoning_tokens is None and isinstance(usage_dump.get("completion_tokens_details"), dict):
        reasoning_tokens = usage_dump["completion_tokens_details"].get("reasoning_tokens")
    if reasoning_tokens is None:
        reasoning_tokens = 0

    stage2_approved = (
        validated.decision == "APPROVE"
        and validated.match_score >= settings.TRIAGE_MIN_SCORE
    )
    # Verifica também se Stage 0 D7 já barraria ou mandaria para HITL
    pipeline_approved = stage2_approved and (stage0_reason is None) and (not stage0_hitl_short_jd)

    hallucinations = detect_audit_hallucinations(
        validated, profile.strict_constraints.never_claim_skills
    )
    cue_hit = check_missing_cue_hit(validated.missing_requirements, gt.expected_missing_cues)

    return {
        "audit_num": gt.audit_num,
        "job_id": job.id,
        "label": gt.label,
        "classification": gt.classification,
        "real_score": gt.real_score,
        "baseline_score": gt.baseline_score,
        "stage0_rejected": stage0_reason is not None,
        "stage0_reason": stage0_reason,
        "stage0_hitl_short_jd": stage0_hitl_short_jd,
        "match_score": validated.match_score,
        "decision": validated.decision,
        "stage2_approved": stage2_approved,
        "pipeline_approved": pipeline_approved,
        "required_seniority": validated.required_seniority,
        "min_years_required": validated.min_years_required,
        "language_required": validated.language_required,
        "work_model_stated": validated.work_model_stated,
        "audit_count": len(validated.mandatory_requirements_audit),
        "mandatory_requirements_audit": [
            item.model_dump() for item in validated.mandatory_requirements_audit
        ],
        "missing_requirements": validated.missing_requirements,
        "missing_count": len(validated.missing_requirements),
        "has_expected_cues": bool(gt.expected_missing_cues),
        "missing_cue_hit": cue_hit,
        "hallucinations": hallucinations,
        "reasoning": validated.reasoning,
        "latency_ms": latency_ms,
        "cost_usd": cost_usd,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "reasoning_tokens": reasoning_tokens,
        "fallback_events": fallback_events,
        "error": None,
    }


async def benchmark_model(
    model_name: str,
    paired_jobs: list[tuple[AuditGroundTruth, JobPosting]],
    base_settings: Settings,
    profile: CandidateProfile,
    *,
    concurrency: int = 4,
    reasoning_mode: str = "effort_none",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    settings = base_settings.model_copy(
        update={
            "TRIAGE_MODEL": model_name,
            "TRIAGE_REASONING_MODE": reasoning_mode,
            "JEV_ENABLED": False,
        }
    )
    system_prompt = build_system_prompt(
        profile.target_seniority,
        max_required_years=settings.TRIAGE_MAX_REQUIRED_YEARS,
    )
    profile_json = json.dumps(_profile_for_prompt(profile), ensure_ascii=False, indent=2)
    target_seniority_json = json.dumps(profile.target_seniority, ensure_ascii=False)

    client = AsyncOpenAI(
        api_key=settings.OPENROUTER_API_KEY.get_secret_value(),
        base_url=settings.OPENROUTER_BASE_URL,
        timeout=90.0,
        max_retries=0,
    )
    sem = asyncio.Semaphore(concurrency)

    async def _run_item(gt: AuditGroundTruth, job: JobPosting) -> dict[str, Any]:
        stage0_reason = check_hard_disqualifiers(
            job.title,
            profile,
            raw_jd=job.raw_jd,
            include_patterns=settings.TITLE_INCLUDE_PATTERNS,
            exclude_patterns=settings.TITLE_EXCLUDE_PATTERNS,
            max_required_years=settings.TRIAGE_MAX_REQUIRED_YEARS,
        )
        stage0_short = len((job.raw_jd or "").strip()) < settings.TRIAGE_MIN_JD_CHARS_HITL
        async with sem:
            return await _evaluate_one_job(
                client=client,
                settings=settings,
                profile=profile,
                gt=gt,
                job=job,
                system_prompt=system_prompt,
                profile_json=profile_json,
                target_seniority_json=target_seniority_json,
                stage0_reason=stage0_reason,
                stage0_hitl_short_jd=stage0_short,
            )

    try:
        results = await asyncio.gather(*(_run_item(gt, job) for gt, job in paired_jobs))
    finally:
        await client.close()

    results_sorted = sorted(results, key=lambda r: r["audit_num"])
    summary = compute_model_summary(model_name, results_sorted)
    return summary, results_sorted


def render_markdown_report(
    summaries: list[dict[str, Any]],
    all_details: dict[str, list[dict[str, Any]]],
    *,
    reasoning_mode: str,
) -> str:
    lines: list[str] = [
        "# Benchmark Controlado de Triagem — Fase 2 (30 Vagas Auditadas)",
        "",
        f"- **Data/Hora (UTC):** {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"- **Prompt:** Evidence-First (`build_system_prompt`), `temperature=0.0`, `max_tokens=1600`, `reasoning_mode={reasoning_mode}`",
        "- **Regime:** Somente leitura sobre `data/jobs.db` (30 vagas `CV_READY`) e `data/perfil.json` (pós-Fase 0).",
        "- **Nota sobre `#21` (Visa):** no `jobs.db` histórico (pré-Fase 1), `, PWD` já havia sido apagado do título e não aparece na `raw_jd`; por isso exibimos também `FP Obs (13)` excluindo `#21`.",
        "",
        "## 1. Placar Comparativo (vs. Baseline Histórica Llama 3.3 70B)",
        "",
        "| Modelo | Stage2 FPR (14 FP) | FP Obs (13) | Recall Fits (7) | Recall Exc (3) | Missing FP (!=0) | Cue Hit (all) | Aluc. Audit | MAE | Viés | Spearman | Cravadas 80 | Único Scores | Lat p50/p95 (ms) | Custo 30v / 100v (USD) | Reason Toks | Erros |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        "| *Baseline Llama 3.3 70B (auditoria)* | *14/14 (100%)* | *13/13 (100%)* | *7/7 (100%)* | *3/3* | *1/14 (7.1%)* | *—* | *13/30 (43.3%)* | *24.5+* | *+24.5* | *—* | *22/30* | *4* | *—* | *~0.051 / 0.171* | *0* | *0* |",
    ]
    for s in summaries:
        lines.append(
            f"| `{s['model']}` "
            f"| {s['stage2_fp_approved']}/{s['stage2_fp_total']} ({s['stage2_fpr_pct']}%) "
            f"| {s['stage2_fp_obs_approved']}/{s['stage2_fp_obs_total']} ({s['stage2_fpr_obs_pct']}%) "
            f"| {s['stage2_good_recall']}/{s['stage2_good_total']} ({s['stage2_good_recall_pct']}%) "
            f"| {s['stage2_excellent_recall']}/{s['stage2_excellent_total']} "
            f"| {s['fp_missing_nonempty']}/{s['stage2_fp_total']} ({s['fp_missing_nonempty_pct']}%) "
            f"| {s['all_missing_cue_hits']}/{s['all_missing_cue_total']} "
            f"| {s['hallucinated_jobs']}/{s['valid_jobs']} ({s['hallucination_pct']}%) "
            f"| {s['mae']} "
            f"| {s['bias']:+.1f} "
            f"| {s['spearman_corr']:.3f} "
            f"| {s['exact_80_count']}/{s['valid_jobs']} "
            f"| {s['unique_scores']} "
            f"| {s['latency_p50_ms']:.0f} / {s['latency_p95_ms']:.0f} "
            f"| {s['total_cost_usd']:.5f} / {s['cost_per_100_jobs_usd']:.4f} "
            f"| {s['reasoning_tokens_total']} ({s['reasoning_tokens_nonzero_jobs']}v) "
            f"| {s['errors']} |"
        )

    lines.extend(["", "## 2. Matriz Vaga a Vaga (Score / Decisão / Missing Count)", ""])
    model_names = [s["model"] for s in summaries]
    short_headers = [m.split("/")[-1] for m in model_names]
    lines.append("| # | Vaga | Classe | Real | D7 Stage0 | " + " | ".join(short_headers) + " |")
    lines.append("|---:|---|---|---:|---|" + "|".join(["---"] * len(model_names)) + "|")

    by_model_num: dict[str, dict[int, dict[str, Any]]] = {
        m: {r["audit_num"]: r for r in rows} for m, rows in all_details.items()
    }
    for gt in GROUND_TRUTH_30:
        first_row = by_model_num[model_names[0]][gt.audit_num]
        d7_tag = "REJ" if first_row.get("stage0_rejected") else ("HITL-JD" if first_row.get("stage0_hitl_short_jd") else "pass")
        cells = []
        for m in model_names:
            r = by_model_num[m][gt.audit_num]
            if r.get("error"):
                cells.append("ERR")
            else:
                dec = "APP" if r["stage2_approved"] else "REJ"
                hal = " ⚠H" if r["hallucinations"] else ""
                cells.append(f"{r['match_score']:.0f} {dec} (m={r['missing_count']}){hal}")
        lines.append(
            f"| {gt.audit_num} | {gt.label} | `{gt.classification}` | {gt.real_score:.0f} | {d7_tag} | "
            + " | ".join(cells)
            + " |"
        )

    return "\n".join(lines) + "\n"


def _slugify_model(model: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", model).strip("_")


async def _async_main(args: argparse.Namespace) -> int:
    base_settings = get_settings()
    profile = load_candidate_profile(base_settings.PROFILE_PATH)
    paired_jobs = load_audited_30_jobs(base_settings.DB_PATH)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    summaries: list[dict[str, Any]] = []
    all_details: dict[str, list[dict[str, Any]]] = {}

    for model_name in args.models:
        print(f"[benchmark] rodando {model_name} em {len(paired_jobs)} vagas (concurrency={args.concurrency})...", flush=True)
        summary, details = await benchmark_model(
            model_name,
            paired_jobs,
            base_settings,
            profile,
            concurrency=args.concurrency,
            reasoning_mode=args.reasoning_mode,
        )
        summaries.append(summary)
        all_details[model_name] = details
        out_json = output_dir / f"fase2_bench_{_slugify_model(model_name)}.json"
        out_json.write_text(
            json.dumps({"summary": summary, "details": details}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(
            f"[benchmark] {model_name}: FP={summary['stage2_fp_approved']}/{summary['stage2_fp_total']} "
            f"(pipe={summary['pipeline_fp_approved']}), Recall7={summary['stage2_good_recall']}/7, "
            f"MAE={summary['mae']}, Spearman={summary['spearman_corr']}, "
            f"Hal={summary['hallucinated_jobs']}, ReasonTok={summary['reasoning_tokens_total']}, "
            f"Cost=${summary['total_cost_usd']:.5f}, Err={summary['errors']}",
            flush=True,
        )

    report_md = render_markdown_report(
        summaries, all_details, reasoning_mode=args.reasoning_mode
    )
    summary_md_path = output_dir / "fase2_bench_summary.md"
    summary_md_path.write_text(report_md, encoding="utf-8")
    summary_json_path = output_dir / "fase2_bench_summary.json"
    summary_json_path.write_text(
        json.dumps({"summaries": summaries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[benchmark] relatório salvo em {summary_md_path}", flush=True)
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Benchmark controlado de modelos OpenRouter na Triagem (30 vagas).")
    parser.add_argument(
        "--models",
        nargs="+",
        default=list(DEFAULT_MODELS),
        help="Lista de modelos OpenRouter a avaliar.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Chamadas paralelas por modelo (default: 4).",
    )
    parser.add_argument(
        "--reasoning-mode",
        choices=("effort_none", "enabled_false", "off"),
        default="effort_none",
        help="Modo de desativação de reasoning enviado em extra_body.",
    )
    parser.add_argument(
        "--output-dir",
        default=str(PROJECT_ROOT / ".agents" / "outputs"),
        help="Diretório para salvar payloads brutos JSON e sumário Markdown.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_async_main(parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
