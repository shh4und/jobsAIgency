"""Ponte com o backend FastAPI do Resume-Matcher e renderização de currículos PDF.

Endpoints reais mapeados em ``Resume-Matcher/apps/backend/app/routers``:
- ``GET  /api/v1/health``                     -> ``{"status": "healthy"}``
- ``GET  /api/v1/status``                     -> ``llm_configured``, ``has_master_resume``
- ``POST /api/v1/config/api-keys``            -> ``{"openrouter": "<key>"}``
- ``PUT  /api/v1/config/llm-api-key``         -> ``{"provider": "openrouter", "model": "..."}``
- ``GET  /api/v1/config/prompts``             -> ``{"default_prompt_id": "...", ...}``
- ``PUT  /api/v1/config/prompts``             -> ``{"default_prompt_id": "nudge"}``
- ``GET  /api/v1/resumes/list?include_master=true`` -> lista currículos (masters e adaptados)
- ``POST /api/v1/resumes/upload``             -> multipart ``.docx``/``.pdf`` -> ``ResumeData``
- ``POST /api/v1/jobs/upload``                -> ``{"job_descriptions": [...], "resume_id": ...}``
- ``POST /api/v1/resumes/improve``            -> adapta CV à vaga e retorna ``ImproveResumeResponse``
                                                 (``data.resume_id`` e ``data.resume_preview``)
- ``GET  /api/v1/resumes/{resume_id}/pdf``    -> exporta PDF (requer frontend Next.js ativo;
                                                 retorna 503 se apenas o backend estiver rodando)

Quando ``GET /api/v1/resumes/{id}/pdf`` não está disponível (ex.: backend iniciado sem
o Next.js na porta 3000) ou quando a API retorna apenas JSON/Markdown, o módulo renderiza
``data.resume_preview`` localmente em HTML ATS-clean e gera ``data/resumes/<job_id>.pdf``
via Chromium headless (Playwright).
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import html
import io
import json
import logging
import os
import re
import subprocess
import sys
import time
import zipfile
import unicodedata
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

import httpx
from playwright.async_api import Browser, Playwright, async_playwright
from playwright.async_api import Error as PlaywrightError

from src.config import (
    DEFAULT_TITLE_EXCLUDE_PATTERNS,
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    load_profile,
    match_excluded_title,
)
from src.db import JobRepository, record_usage_best_effort
from src.logging_utils import get_active_session

logger = logging.getLogger(__name__)

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_MAX_RM_JOB_CHARS = 80_000  # abaixo do limite MAX_JOB_CHARACTERS=100_000 do Resume-Matcher
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_MD_BULLET_RE = re.compile(r"^\s*[-*•]\s+(.*)$")
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_MD_ITALIC_RE = re.compile(r"(?<!\*)\*([^*]+)\*(?!\*)")

_HEADLINE_PREFIX_RE = re.compile(
    r"^(?:\[[^\]]+\]\s*|"
    r"(?:vaga|oportunidade|cargo|role|position|ti|it|tech|tecnologia|engenharia)"
    r"\s*[:\-–—|]\s*)+",
    re.IGNORECASE,
)
_HEADLINE_PAREN_META_RE = re.compile(
    r"\s*[\(\[]"
    r"(?:100%\s*)?(?:remoto|remote(?:\s+work)?|trabalho\s+remoto|work\s+from\s+home|wfh|"
    r"h[íi]brido|hibrido|hybrid|presencial|onsite|on-site|"
    r"home\s*office|pj|clt|pcd|afirmativ[ao][^)\]]*|vaga\s+afirmativa[^)\]]*)"
    r"[\)\]]",
    re.IGNORECASE,
)
_HEADLINE_TRAILING_LOC_RE = re.compile(
    r",\s*(?:brasil|brazil|s[ãa]o\s+paulo|rio\s+de\s+janeiro|belo\s+horizonte|"
    r"curitiba|porto\s+alegre|recife|campinas|florian[óo]polis|bras[íi]lia|"
    r"salvador|fortaleza|[A-Z]{2})\s*$",
    re.IGNORECASE,
)
_HEADLINE_META_SEGMENT_RE = re.compile(
    r"^(?:"
    r"(?:100%\s*)?(?:remoto|remote(?:\s+work)?|full(?:y)?\s+remote|trabalho\s+remoto|"
    r"work\s+from\s+home|wfh|h[íi]brido|hibrido|hybrid|presencial|onsite|on-site|"
    r"home\s*office|anywhere)"
    r"|pj|clt|clt/pj|pj/clt|freelancer|contractor|b2b|tempor[áa]rio"
    r"|brasil|brazil|latam|am[ée]rica\s+latina"
    r"|s[ãa]o\s+paulo|rio\s+de\s+janeiro|belo\s+horizonte|curitiba|porto\s+alegre|campinas"
    r"|[A-Za-zÀ-ÿ\s]{2,30}/[A-Z]{2}|[A-Z]{2}"
    r"|(?:r\$|usd|brl|sal[áa]rio|a\s+combinar).*"
    r"|https?://.*|www\..*"
    r"|vaga\s+urgente|urgente|in[íi]cio\s+imediato"
    r")$",
    re.IGNORECASE,
)
_HEADLINE_NON_COMPANY_TOKENS: frozenset[str] = frozenset(
    {
        "python", "go", "golang", "java", "node", "nodejs", "react", "typescript",
        "javascript", "aws", "gcp", "azure", "sql", "postgres", "postgresql",
        "mysql", "docker", "kubernetes", "k8s", "linux", "php", "ruby", "rails",
        "rust", "c#", "dotnet", "angular", "vue", "django", "fastapi", "flask",
        "spring", "backend", "back-end", "frontend", "front-end", "fullstack",
        "full-stack", "devops", "sre", "cloud", "data", "dados", "ai", "ia", "ml",
        "qa", "mobile", "web", "api", "erp", "sap", "crm", "agro",
        "junior", "júnior", "jr", "pleno", "pl", "mid", "senior", "sênior", "sr",
        "staff", "lead", "principal", "intern", "estágio", "estagio", "trainee",
        "dev", "developer", "engineer", "engenheiro", "engenheira", "desenvolvedor",
        "desenvolvedora", "analista", "arquiteto", "software", "systems", "sistemas",
        "remoto", "remote", "híbrido", "hibrido", "hybrid", "presencial",
    }
)


def _norm_company_key(value: str | None) -> str:
    if not value:
        return ""
    cleaned = re.sub(r"[^a-z0-9à-ÿ\s]+", " ", value.casefold())
    return re.sub(r"\s+", " ", cleaned).strip()


def _is_company_suffix_segment(
    segment: str,
    *,
    company: str | None = None,
    from_pipe: bool = False,
) -> bool:
    seg_norm = _norm_company_key(segment)
    if not seg_norm:
        return False
    comp_norm = _norm_company_key(company)
    if comp_norm and len(seg_norm) >= 2:
        if seg_norm == comp_norm:
            return True
        if len(seg_norm) >= 3 and (comp_norm.startswith(seg_norm) or seg_norm.startswith(comp_norm)):
            return True
    if from_pipe:
        words = seg_norm.split()
        if 1 <= len(words) <= 4 and not any(w in _HEADLINE_NON_COMPANY_TOKENS for w in words):
            return True
    return False
_HEADLINE_INVALID_CONTENT_RE = re.compile(
    r"(?:https?://|www\.|@|r\$|\$|€|[!?]|\d{4,})",
    re.IGNORECASE,
)
_SKILL_LABELED_LINE_RE = re.compile(
    r"^([^,:：，、]{1,40})(?::(?:\s+(.*))?|：\s*(.*))$"
)
_JD_HASHTAG_LINE_RE = re.compile(r"^\s*(?:#[A-Za-z0-9_-]+\s*)+$")
_JD_URL_ONLY_LINE_RE = re.compile(
    r"^\s*(?:mais\s+detalhes[^:]*:\s*)?https?://\S+\s*$",
    re.IGNORECASE,
)
_JD_TAIL_CUTOFF_RE = re.compile(
    r"^\s*(?:[#*\-•]+\s*)?(?:"
    r"(?:nossos\s+)?benef[íi]cios(?:\s+e\s+vantagens)?"
    r"|o\s+que\s+(?:oferecemos|voc[êe]\s+encontra(?:\s+por\s+aqui)?|a\s+empresa\s+oferece)"
    r"|what\s+we\s+offer|our\s+benefits|benefits\s*(?:&|and)\s*perks|perks"
    r"|remunera[çc][ãa]o\s+e\s+benef[íi]cios"
    r"|diversidade\s*(?:e|&)\s*inclus[ãa]o|inclus[ãa]o\s+e\s+diversidade"
    r"|equal\s+(?:employment\s+)?opportunity(?:\s+employer)?"
    r"|etapas\s+do\s+processo(?:\s+seletivo)?|processo\s+seletivo"
    r"|como\s+se\s+candidatar|how\s+to\s+apply"
    r")\s*[:\-–—]?\s*$",
    re.IGNORECASE,
)
_JD_TAIL_INLINE_CUTOFF_RE = re.compile(
    r"^\s*(?:"
    r"na\s+[\w&.\-]+,?\s+a\s+inclus[ãa]o\s+come[çc]a"
    r"|se\s+voc[êe]\s+[ée]\s+pessoa\s+com\s+defici[êe]ncia"
    r"|todas\s+as\s+nossas\s+vagas\s+s[ãa]o\s+(?:abertas\s+para|eleg[íi]veis\s+a)\s+(?:pcd|pessoas\s+com\s+defici[êe]ncia)"
    r"|we\s+are\s+an\s+equal\s+opportunity\s+employer"
    r")\b",
    re.IGNORECASE,
)
_JD_ROLE_START_RE = re.compile(
    r"(?:"
    r"^\s*(?:[#*\-•]+\s*)?(?:sobre\s+a\s+vaga|a\s+vaga|descri[çc][ãa]o\s+da\s+vaga|"
    r"o\s+que\s+voc[êe]\s+vai\s+fazer|responsabilidades|requisitos|qualifica[çc][õo]es|"
    r"about\s+the\s+role|the\s+role|job\s+description|responsibilities|requirements|"
    r"what\s+you(?:'ll|\s+will)\s+do)\s*(?:[:\-–—]|$)"
    r"|\b(?:busca(?:mos)?\s+(?:um|uma|por)\s+(?:pessoa\s+)?"
    r"(?:desenvolvedor(?:a|es)?|engenheir[oa]s?|programador(?:a|es)?|analista(?:s)?|profissional|profissionais)"
    r"|estamos\s+(?:buscando|contratando|procurando)|procuramos\s+(?:um|uma)"
    r"|vaga\s+(?:para|de)\s+|oportunidade\s+(?:para|de)\s+"
    r"|we\s+are\s+(?:looking\s+for|hiring|seeking)\s+(?:a|an)\s+"
    r"|atuar\s+(?:na|no|como|com)\s+(?:squad|time|equipe|desenvolvimento|backend|frontend|fullstack))\b"
    r")",
    re.IGNORECASE,
)
_JD_INSTITUTIONAL_PREAMBLE_RE = re.compile(
    r"^(?:"
    r"na\s+[\w&.\-]+(?:\s+[\w&.\-]+){0,2}\s*,?\s+(?:ajudamos|somos|atuamos|acreditamos|transformamos|conectamos|desenvolvemos)"
    r"|sobre\s+(?:a\s+empresa|n[óo]s)|quem\s+somos|about\s+(?:us|the\s+company)"
    r"|somos\s+(?:uma\s+empresa|[\d.,]+\s+|o\s+maior|l[íi]der)"
    r"|com\s+(?:mais\s+de\s+)?\d+\s+anos\s+de\s+(?:experi[êe]ncia|hist[óo]ria|mercado|atua[çc][ãa]o)"
    r"|fundada\s+em\s+\d{4}|founded\s+in\s+\d{4}"
    r"|we\s+(?:are|help)\s+(?:a\s+|an\s+|companies|enterprises)"
    r"|importante\b"
    r"|:\s*se\s+voc[êe]\s+reside"
    r"|observa[çc][ãa]o\s*[:\-]"
    r")",
    re.IGNORECASE,
)


def clean_jd_for_tailoring(raw_jd: str, *, max_chars: int = _MAX_RM_JOB_CHARS) -> str:
    """Remove trechos institucionais, benefícios e políticas de diversidade da JD.

    Preserva o ``raw_jd`` intacto no ``jobs.db`` e envia ao Resume-Matcher apenas
    o escopo da vaga, responsabilidades, requisitos e diferenciais. Se a limpeza
    reduzir demais o texto, devolve a JD original sem corte estrutural.
    """
    raw = raw_jd.strip()
    if not raw:
        return ""

    # 1) Remove linhas de ruído isolado (hashtags de recrutamento, links de carreira)
    # e corta seções finais de benefícios / diversidade após já haver conteúdo da vaga.
    kept_lines: list[str] = []
    seen_role_or_req = False
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            if kept_lines and kept_lines[-1] != "":
                kept_lines.append("")
            continue
        if _JD_HASHTAG_LINE_RE.match(stripped) or _JD_URL_ONLY_LINE_RE.match(stripped):
            continue
        if _JD_ROLE_START_RE.search(stripped):
            seen_role_or_req = True
        if (seen_role_or_req or len(kept_lines) >= 3) and (
            _JD_TAIL_CUTOFF_RE.match(stripped) or _JD_TAIL_INLINE_CUTOFF_RE.match(stripped)
        ):
            break
        kept_lines.append(stripped)

    # 2) Remove preâmbulo institucional inicial se houver transição explícita para a vaga.
    first_role_idx: int | None = None
    for idx, line in enumerate(kept_lines[:15]):
        if line and _JD_ROLE_START_RE.search(line):
            first_role_idx = idx
            break

    if first_role_idx is not None and first_role_idx > 0:
        preamble = [ln for ln in kept_lines[:first_role_idx] if ln]
        if preamble and all(_JD_INSTITUTIONAL_PREAMBLE_RE.match(ln) for ln in preamble):
            kept_lines = kept_lines[first_role_idx:]

    cleaned = "\n".join(kept_lines).strip()
    if len(cleaned) < 120:
        return raw[:max_chars]
    return cleaned[:max_chars]


class ResumeMatcherError(RuntimeError):
    """Erro de comunicação, inicialização ou geração de CV no Resume-Matcher."""


_PDF_MAX_FILENAME_LEN = 100
_PDF_MAX_CANDIDATE_LEN = 32
_PDF_MAX_TITLE_WORDS = 5
_PDF_MAX_TITLE_LEN = 42

_PDF_SUBTITLE_SPLIT_RE = re.compile(
    r"\s+(?:-|–|—|\||/)\s+|\s*[\(\[:,]"
)
_PDF_NOISE_PHRASES_RE = re.compile(
    r"\b(?:"
    r"100%\s*remot[oa]|"
    r"trabalho\s+remoto|"
    r"home\s*office|"
    r"tempo\s+integral|"
    r"full\s*time|"
    r"on\s*site|"
    r"remot[oa]|remote|hibrid[oa]|hybrid|presencial|onsite|"
    r"clt|pj|vaga|efetiv[oa]|afirmativ[ao]|pcd"
    r")\b",
    re.IGNORECASE,
)
_PDF_LEADING_PREFIX_RE = re.compile(
    r"^(?:"
    r"(?:vaga|oportunidade|cargo|role|position)\s+(?:de\s+|para\s+)?|"
    r"(?:(?:req|id|cod|c[oó]d(?:igo)?)\s*[-#:]?\s*)?#?\d{2,8}\s*[-–—|:/]\s*|"
    r"(?:ti|it|tech|tecnologia|engenharia)\s*[-–—|:]\s*"
    r")+",
    re.IGNORECASE,
)
_PDF_GENDER_PAREN_RE = re.compile(
    r"\(\s*(?:a|o|as|os|a/o|o/a|es|s|x)\s*\)",
    re.IGNORECASE,
)
_PDF_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")


def _strip_accents_ascii(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _ascii_tokens(text: str) -> list[str]:
    return _PDF_TOKEN_RE.findall(_strip_accents_ascii(text))


def _format_candidate_pdf_part(profile: CandidateProfile | None) -> str:
    if profile is None:
        return "Curriculo"
    preferred = (profile.personal.preferred_name or "").strip()
    preferred_tokens = _ascii_tokens(preferred)
    if len(preferred_tokens) >= 2:
        chosen = preferred_tokens[:2]
    else:
        full_tokens = _ascii_tokens(profile.personal.full_name or "")
        if len(full_tokens) >= 2:
            chosen = [full_tokens[0], full_tokens[-1]]
        elif full_tokens:
            chosen = [full_tokens[0]]
        elif preferred_tokens:
            chosen = [preferred_tokens[0]]
        else:
            return "Curriculo"

    joined = "_".join(chosen)
    if len(joined) <= _PDF_MAX_CANDIDATE_LEN:
        return joined
    if len(chosen) >= 2:
        first, last = chosen[0], chosen[-1]
        budget = _PDF_MAX_CANDIDATE_LEN - len(first) - 1
        if budget >= 2:
            return f"{first}_{last[:budget]}"
    return joined[:_PDF_MAX_CANDIDATE_LEN]


def _strip_company_suffix(title: str, company: str | None) -> str:
    if not company or not company.strip():
        return title
    comp_escaped = re.escape(company.strip())
    # Remove sufixos do tipo " - Empresa", " @ Empresa", " na Empresa", " at Empresa"
    cleaned = re.sub(
        rf"\s*(?:[-–—|@]|(?:na|no|em|at|by)\s+)\s*{comp_escaped}\s*$",
        "",
        title,
        flags=re.IGNORECASE,
    )
    return cleaned.strip() or title


def _format_title_pdf_part(
    title: str | None,
    *,
    company: str | None = None,
    max_len: int = _PDF_MAX_TITLE_LEN,
) -> str:
    raw = (title or "").strip()
    if not raw:
        return "Vaga"

    cleaned = _strip_company_suffix(raw, company)
    # Normaliza marcadores de gênero inline (ex.: "Desenvolvedor(a) Backend", "Engenheiro(a) de Software")
    cleaned = _PDF_GENDER_PAREN_RE.sub("", cleaned)
    # Remove colchetes/parênteses no início (ex.: "[Remoto] Desenvolvedor Backend")
    cleaned = re.sub(r"^(?:\[[^\]]*\]|\([^)]*\))\s*", "", cleaned).strip()
    cleaned = _PDF_LEADING_PREFIX_RE.sub("", cleaned).strip()

    # Corta no primeiro separador de subtítulo/stack (preservando o cargo principal)
    segments = [seg.strip() for seg in _PDF_SUBTITLE_SPLIT_RE.split(cleaned) if seg.strip()]
    head = ""
    for seg in segments:
        seg_ascii = _PDF_NOISE_PHRASES_RE.sub(" ", _strip_accents_ascii(seg))
        seg_tokens = _PDF_TOKEN_RE.findall(seg_ascii)
        if seg_tokens and not all(tok.isdigit() for tok in seg_tokens):
            head = seg
            break
    if not head:
        head = cleaned

    # Remove marcadores de modalidade/ruído (após strip de acentos para capturar híbrid[oa], etc.)
    ascii_head = _strip_accents_ascii(head)
    ascii_head = _PDF_NOISE_PHRASES_RE.sub(" ", ascii_head)

    tokens = _PDF_TOKEN_RE.findall(ascii_head)
    if not tokens:
        # Fallback: tenta tokens da string inteira sem remover ruído
        tokens = _ascii_tokens(cleaned)
    if not tokens:
        return "Vaga"

    selected: list[str] = []
    cur_len = 0
    for tok in tokens[:_PDF_MAX_TITLE_WORDS]:
        added_len = len(tok) if not selected else len(tok) + 1
        if selected and cur_len + added_len > max_len:
            break
        if not selected and len(tok) > max_len:
            selected.append(tok[:max_len])
            break
        selected.append(tok)
        cur_len += added_len

    return "_".join(selected) if selected else "Vaga"


def build_resume_pdf_filename(
    job: JobPosting,
    profile: CandidateProfile | None = None,
    resumes_dir: Path | None = None,
    *,
    existing_pdf_owners: dict[str, str] | None = None,
) -> str:
    """Gera nome humanizado de PDF no formato ``Nome_Sobrenome-Titulo_Curto-hash8.pdf``.

    Garante comprimento total ``<= 100`` caracteres e estende o hash curto em caso
    de colisão com outro ``job.id`` no diretório de saída.
    """
    candidate_part = _format_candidate_pdf_part(profile)
    own_existing_name = job.pdf_path.name.lower() if job.pdf_path else None

    for hash_len in (8, 12, 16, len(job.id)):
        short_hash = job.id[:hash_len]
        # Reserva espaço para "<candidate>-<title>-<hash>.pdf" <= 100 chars
        overhead = len(candidate_part) + 1 + 1 + len(short_hash) + 4
        title_budget = max(8, min(_PDF_MAX_TITLE_LEN, _PDF_MAX_FILENAME_LEN - overhead))
        title_part = _format_title_pdf_part(
            job.title,
            company=job.company,
            max_len=title_budget,
        )
        filename = f"{candidate_part}-{title_part}-{short_hash}.pdf"
        if len(filename) > _PDF_MAX_FILENAME_LEN:
            overflow = len(filename) - _PDF_MAX_FILENAME_LEN
            trimmed_title = title_part[:-overflow].rstrip("_") or "Vaga"
            filename = f"{candidate_part}-{trimmed_title}-{short_hash}.pdf"

        lower_name = filename.lower()
        collides = False
        if existing_pdf_owners is not None:
            owner_id = existing_pdf_owners.get(lower_name)
            if owner_id is not None and owner_id != job.id:
                collides = True
        if not collides and resumes_dir is not None:
            candidate_file = resumes_dir / filename
            if candidate_file.exists():
                if existing_pdf_owners is not None:
                    owner_id = existing_pdf_owners.get(lower_name)
                    # Arquivo já existe em disco sem pertencer a este job
                    if owner_id != job.id and own_existing_name != lower_name:
                        collides = True
                elif own_existing_name != lower_name:
                    collides = True

        if not collides or hash_len == len(job.id):
            return filename

    return f"{candidate_part}-Vaga-{job.id[:8]}.pdf"


def _cleanup_obsolete_pdf(
    old_path: Path | None,
    new_path: Path,
    resumes_dir: Path,
    *,
    repository: JobRepository | None = None,
    current_job_id: str | None = None,
) -> bool:
    """Remove um PDF antigo obsoleto dentro de ``resumes_dir`` se não for referenciado por outra vaga."""
    if old_path is None:
        return False
    try:
        old_resolved = old_path.expanduser().resolve()
        new_resolved = new_path.expanduser().resolve()
        resumes_resolved = resumes_dir.expanduser().resolve()
    except OSError:
        return False

    if old_resolved == new_resolved:
        return False
    if not old_resolved.is_relative_to(resumes_resolved):
        return False
    if not old_resolved.is_file():
        return False
    if repository is not None and repository.is_pdf_path_referenced_by_other(
        old_resolved, current_job_id
    ):
        return False

    try:
        old_resolved.unlink(missing_ok=True)
        logger.debug(
            "PDF antigo obsoleto removido",
            extra={
                "job_id": current_job_id,
                "old_pdf": str(old_resolved),
                "new_pdf": str(new_resolved),
            },
        )
        return True
    except OSError as exc:
        logger.warning(
            "falha ao remover PDF antigo obsoleto",
            extra={"old_pdf": str(old_resolved), "error": str(exc)},
        )
        return False


@dataclass(slots=True)
class PdfMigrationItem:
    job_id: str
    old_path: str
    new_path: str
    status: Literal["planned", "renamed", "already_migrated", "skipped_missing", "skipped_outside", "error"]
    error: str | None = None


@dataclass(slots=True)
class PdfMigrationReport:
    apply: bool
    total_with_pdf: int = 0
    planned: int = 0
    renamed: int = 0
    already_migrated: int = 0
    skipped_missing: int = 0
    skipped_outside: int = 0
    errors: int = 0
    items: list[PdfMigrationItem] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "apply": self.apply,
            "total_with_pdf": self.total_with_pdf,
            "planned": self.planned,
            "renamed": self.renamed,
            "already_migrated": self.already_migrated,
            "skipped_missing": self.skipped_missing,
            "skipped_outside": self.skipped_outside,
            "errors": self.errors,
        }


def migrate_resume_pdf_names(
    settings: Settings,
    repository: JobRepository,
    *,
    apply: bool = False,
) -> PdfMigrationReport:
    """Migra PDFs existentes em ``RESUMES_DIR`` para o padrão humanizado e atualiza ``jobs.pdf_path``."""
    report = PdfMigrationReport(apply=apply)
    profile: CandidateProfile | None = None
    if settings.PROFILE_PATH.is_file():
        try:
            profile = load_profile(settings.PROFILE_PATH)
        except Exception as exc:
            logger.warning(
                "falha ao carregar perfil para migração de PDFs; usando fallback 'Curriculo'",
                extra={"error": str(exc)},
            )

    resumes_dir = settings.RESUMES_DIR.expanduser().resolve()
    jobs = repository.list_jobs_with_pdf()
    report.total_with_pdf = len(jobs)
    owners = repository.get_pdf_path_owners()

    for job in jobs:
        if job.pdf_path is None:
            continue
        old_path = job.pdf_path.expanduser().resolve()
        if not old_path.is_relative_to(resumes_dir):
            report.skipped_outside += 1
            report.items.append(
                PdfMigrationItem(
                    job_id=job.id,
                    old_path=str(old_path),
                    new_path=str(old_path),
                    status="skipped_outside",
                )
            )
            continue
        if not old_path.is_file():
            report.skipped_missing += 1
            report.items.append(
                PdfMigrationItem(
                    job_id=job.id,
                    old_path=str(old_path),
                    new_path=str(old_path),
                    status="skipped_missing",
                )
            )
            continue

        target_name = build_resume_pdf_filename(
            job,
            profile,
            resumes_dir=resumes_dir,
            existing_pdf_owners=owners,
        )
        new_path = resumes_dir / target_name
        if old_path == new_path:
            report.already_migrated += 1
            report.items.append(
                PdfMigrationItem(
                    job_id=job.id,
                    old_path=str(old_path),
                    new_path=str(new_path),
                    status="already_migrated",
                )
            )
            continue

        # Atualiza mapa de donos para evitar colisões entre vagas no mesmo lote
        old_key = old_path.name.lower()
        if owners.get(old_key) == job.id:
            owners.pop(old_key, None)
        owners[target_name.lower()] = job.id

        if not apply:
            report.planned += 1
            report.items.append(
                PdfMigrationItem(
                    job_id=job.id,
                    old_path=str(old_path),
                    new_path=str(new_path),
                    status="planned",
                )
            )
            continue

        try:
            old_path.rename(new_path)
            try:
                ok = repository.update_pdf_path(job.id, new_path, touch_updated_at=False)
                if not ok:
                    raise RuntimeError(f"vaga não encontrada ao atualizar pdf_path: {job.id}")
            except Exception:
                # Reverte renomeação no disco caso o SQLite falhe
                if new_path.exists() and not old_path.exists():
                    new_path.rename(old_path)
                raise
            report.renamed += 1
            report.items.append(
                PdfMigrationItem(
                    job_id=job.id,
                    old_path=str(old_path),
                    new_path=str(new_path),
                    status="renamed",
                )
            )
        except Exception as exc:
            report.errors += 1
            report.items.append(
                PdfMigrationItem(
                    job_id=job.id,
                    old_path=str(old_path),
                    new_path=str(new_path),
                    status="error",
                    error=str(exc),
                )
            )

    return report


@dataclass(slots=True)
class TailoredBuildResult:
    pdf_path: Path
    used_backend_pdf: bool
    tailored_resume_id: str | None = None
    headline_applied: str | None = None
    ats_score: float | None = None
    ats_details: dict[str, Any] | None = None
    llm_usage: list[dict[str, Any]] = field(default_factory=list)


_EXPIRED_PRECHECK_MARKERS: tuple[str, ...] = (
    "não aceita candidaturas agora",
    "não aceita mais candidaturas",
    "no longer accepting applications",
    "o anúncio de vaga foi removido",
    "esta vaga foi encerrada",
    "this job is no longer available",
    "job has expired",
)

_ANTIBOT_OR_AUTHWALL_MARKERS: tuple[str, ...] = (
    "cf-browser-verification",
    "__cf_chl_rt_tk",
    "just a moment",
    "humans only",
    "authwall",
    "sign in to view",
)


async def _precheck_job_expired(job: JobPosting, *, timeout: float = 5.0) -> str | None:
    """Sondagem leve e estritamente fail-open para evitar build-cv em vagas já encerradas."""
    raw_low = (job.raw_jd or "").casefold()
    for marker in _EXPIRED_PRECHECK_MARKERS:
        if marker in raw_low:
            return f"marcador de vaga encerrada em raw_jd ({marker!r})"

    url = (job.canonical_url or "").strip()
    if not url.startswith(("http://", "https://")):
        return None

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=True,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
            },
        ) as client:
            resp = await client.get(url)
    except Exception:
        return None

    if resp.status_code in (404, 410):
        return f"HTTP {resp.status_code} ao sondar URL da vaga"
    if resp.status_code != 200:
        return None

    body_low = (resp.text or "")[:80_000].casefold()
    if any(ab in body_low for ab in _ANTIBOT_OR_AUTHWALL_MARKERS):
        return None
    for marker in _EXPIRED_PRECHECK_MARKERS:
        if marker in body_low:
            return f"marcador de vaga encerrada na página ({marker!r})"
    return None


@dataclass(slots=True)
class ResumeBuildReport:
    jobs_pending: int = 0
    cvs_built: int = 0
    jobs_failed: int = 0
    jobs_skipped_expired: int = 0
    jobs_skipped_duplicate: int = 0
    proxy_spawned: bool = False
    backend_spawned: bool = False
    frontend_spawned: bool = False
    exported_via_backend_pdf: int = 0
    rendered_locally_pdf: int = 0
    ats_scores: list[dict[str, Any]] = field(default_factory=list)
    duration_s: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_pdf_query_params(
    template_settings: dict[str, Any] | None = None,
    *,
    lang: str = "pt",
    content_lang: str | None = None,
) -> dict[str, str]:
    """Converte ``template_settings`` do Resume-Matcher na query de ``GET /pdf``."""
    ts = template_settings if isinstance(template_settings, dict) else {}
    margins = ts.get("margins") if isinstance(ts.get("margins"), dict) else {}
    spacing = ts.get("spacing") if isinstance(ts.get("spacing"), dict) else {}
    font_size = ts.get("fontSize") if isinstance(ts.get("fontSize"), dict) else {}
    list_style = ts.get("listStyle") if isinstance(ts.get("listStyle"), dict) else {}

    def _int_str(raw: Any, default: int, min_v: int, max_v: int) -> str:
        try:
            val = int(raw)
        except (TypeError, ValueError):
            val = default
        return str(max(min_v, min(max_v, val)))

    def _bool_str(raw: Any, default: bool) -> str:
        val = default if raw is None else bool(raw)
        return "true" if val else "false"

    def _choice_str(raw: Any, default: str, allowed: tuple[str, ...]) -> str:
        val = str(raw).strip() if raw is not None else ""
        return val if val in allowed else default

    resolved_content_lang = (content_lang or lang).strip() or lang

    return {
        "template": str(ts.get("template") or "swiss-single"),
        "pageSize": str(ts.get("pageSize") or "A4"),
        "marginTop": _int_str(margins.get("top"), 8, 5, 25),
        "marginBottom": _int_str(margins.get("bottom"), 8, 5, 25),
        "marginLeft": _int_str(margins.get("left"), 8, 5, 25),
        "marginRight": _int_str(margins.get("right"), 8, 5, 25),
        "sectionSpacing": _int_str(spacing.get("section"), 3, 1, 5),
        "itemSpacing": _int_str(spacing.get("item"), 2, 1, 5),
        "lineHeight": _int_str(spacing.get("lineHeight"), 3, 1, 5),
        "fontSize": _int_str(font_size.get("base"), 2, 1, 5),
        "headerScale": _int_str(font_size.get("headerScale"), 3, 1, 5),
        "headerFont": str(font_size.get("headerFont") or "serif"),
        "bodyFont": str(font_size.get("bodyFont") or "sans-serif"),
        "compactMode": _bool_str(ts.get("compactMode"), True),
        "showContactIcons": _bool_str(ts.get("showContactIcons"), True),
        "accentColor": str(ts.get("accentColor") or "blue"),
        "linkStyle": _choice_str(ts.get("linkStyle"), "chip", ("chip", "url", "text")),
        "listSkills": _choice_str(
            list_style.get("skills", ts.get("listSkills")), "comma", ("pills", "comma")
        ),
        "listLanguages": _choice_str(
            list_style.get("languages", ts.get("listLanguages")),
            "comma",
            ("pills", "comma"),
        ),
        "listCertifications": _choice_str(
            list_style.get("certifications", ts.get("listCertifications")),
            "pills",
            ("pills", "comma"),
        ),
        "listAwards": _choice_str(
            list_style.get("awards", ts.get("listAwards")), "pills", ("pills", "comma")
        ),
        "photoSide": _choice_str(ts.get("photoSide"), "right", ("left", "right")),
        "lang": lang,
        "contentLang": resolved_content_lang,
    }


_PT_LANG_TOKENS: frozenset[str] = frozenset(
    {
        "para",
        "com",
        "você",
        "voce",
        "nosso",
        "nossa",
        "nossos",
        "nossas",
        "sobre",
        "vaga",
        "requisitos",
        "responsabilidades",
        "experiência",
        "experiencia",
        "conhecimento",
        "conhecimentos",
        "benefícios",
        "beneficios",
        "atuação",
        "atuacao",
        "desenvolvimento",
        "desenvolvedor",
        "desenvolvedora",
        "engenheiro",
        "engenheira",
        "equipe",
        "empresa",
        "trabalho",
        "remoto",
        "híbrido",
        "hibrido",
        "presencial",
        "candidatura",
        "diferenciais",
        "desejável",
        "desejavel",
        "obrigatório",
        "obrigatorio",
        "formação",
        "formacao",
        "sistemas",
        "soluções",
        "solucoes",
        "dados",
        "projetos",
        "atuar",
        "buscamos",
        "procuramos",
        "oferecemos",
        "como",
        "pelo",
        "pela",
        "pelos",
        "pelas",
        "entre",
        "mais",
        "seus",
        "suas",
        "estamos",
        "será",
        "sera",
        "fazer",
        "parte",
        "técnica",
        "tecnica",
        "técnico",
        "tecnico",
        "pleno",
        "júnior",
        "sênior",
        "uma",
        "não",
        "nao",
        "também",
        "tambem",
        "dos",
        "das",
        "nos",
        "nas",
        "aos",
        "que",
    }
)
_EN_LANG_TOKENS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "with",
        "you",
        "your",
        "our",
        "about",
        "role",
        "position",
        "requirements",
        "responsibilities",
        "qualifications",
        "experience",
        "knowledge",
        "benefits",
        "working",
        "work",
        "team",
        "company",
        "remote",
        "hybrid",
        "onsite",
        "skills",
        "looking",
        "seeking",
        "we",
        "are",
        "will",
        "have",
        "has",
        "that",
        "this",
        "from",
        "for",
        "into",
        "their",
        "they",
        "who",
        "what",
        "years",
        "strong",
        "build",
        "building",
        "design",
        "develop",
        "developing",
        "join",
        "apply",
        "candidate",
        "ability",
        "must",
        "preferred",
        "should",
        "would",
        "can",
        "not",
        "all",
        "more",
        "other",
        "across",
        "using",
        "within",
        "through",
    }
)
_WORD_RE = re.compile(r"[a-zà-ÿ]+", re.IGNORECASE)
_PT_DIACRITIC_RE = re.compile(r"[ãõçáéíóúâêôà]")


def detect_job_language(title: str | None, raw_jd: str | None) -> Literal["pt", "en"]:
    """Infere se a vaga está em português (``"pt"``) ou inglês (``"en"``)."""
    text = f"{title or ''} {raw_jd or ''}".lower()
    tokens = _WORD_RE.findall(text)
    if not tokens:
        return "pt"

    pt_score = sum(1 for tok in tokens if tok in _PT_LANG_TOKENS)
    en_score = sum(1 for tok in tokens if tok in _EN_LANG_TOKENS)
    diacritic_words = sum(1 for tok in tokens if _PT_DIACRITIC_RE.search(tok))
    pt_score += min(diacritic_words, 5)

    if en_score > pt_score and (en_score >= 3 or (en_score >= 2 and pt_score == 0)):
        return "en"
    return "pt"


_HEADLINE_ACRONYM_CASE: dict[str, str] = {
    "ai": "AI",
    "ia": "IA",
    "ml": "ML",
    "llm": "LLM",
    "llms": "LLMs",
    "api": "API",
    "apis": "APIs",
    "aws": "AWS",
    "gcp": "GCP",
    "sql": "SQL",
    "nosql": "NoSQL",
    "html": "HTML",
    "css": "CSS",
    "ui": "UI",
    "ux": "UX",
    "qa": "QA",
    "sre": "SRE",
    "ci": "CI",
    "cd": "CD",
    "fde": "FDE",
    "mcp": "MCP",
    "rest": "REST",
    "http": "HTTP",
    "php": "PHP",
    "c#": "C#",
    "c++": "C++",
    "ios": "iOS",
    "go": "Go",
    "sw": "SW",
    "bi": "BI",
    "etl": "ETL",
    "erp": "ERP",
    "crm": "CRM",
    "sdk": "SDK",
    "cli": "CLI",
    "pl": "PL",
    "jr": "Jr",
    "sr": "Sr",
    "devops": "DevOps",
    "fullstack": "Full Stack",
    "backend": "Backend",
    "frontend": "Frontend",
    "node.js": "Node.js",
    "nodejs": "Node.js",
    "next.js": "Next.js",
    "nextjs": "Next.js",
    "nest.js": "Nest.js",
    "nestjs": "NestJS",
    "vue.js": "Vue.js",
    "fastapi": "FastAPI",
    "postgresql": "PostgreSQL",
    "mysql": "MySQL",
    "sqlite": "SQLite",
    "typescript": "TypeScript",
    "javascript": "JavaScript",
    "graphql": "GraphQL",
    "pytorch": "PyTorch",
    "tensorflow": "TensorFlow",
    "mongodb": "MongoDB",
    "github": "GitHub",
    "dotnet": ".NET",
    ".net": ".NET",
}
_HEADLINE_LOWER_CONNECTORS: frozenset[str] = frozenset(
    {"de", "da", "do", "das", "dos", "e", "em", "para", "com", "of", "and", "for", "in", "with", "to"}
)
_KNOWN_HEADLINE_TECH_ALIASES: dict[str, tuple[str, ...]] = {
    "python": ("python",),
    "go": ("go", "golang"),
    "golang": ("go", "golang"),
    "java": ("java",),
    "rust": ("rust",),
    "typescript": ("typescript", "ts"),
    "javascript": ("javascript", "js"),
    "node": ("node.js", "nodejs", "node"),
    "node.js": ("node.js", "nodejs", "node"),
    "nodejs": ("node.js", "nodejs", "node"),
    "react": ("react", "react.js", "reactjs"),
    "next.js": ("next.js", "nextjs"),
    "nextjs": ("next.js", "nextjs"),
    "vue": ("vue", "vue.js", "vuejs", "vue 3"),
    "vue.js": ("vue", "vue.js", "vuejs", "vue 3"),
    "nest.js": ("nest.js", "nestjs"),
    "nestjs": ("nest.js", "nestjs"),
    "fastapi": ("fastapi",),
    "flask": ("flask",),
    "django": ("django",),
    "spring": ("spring", "spring boot"),
    "ruby": ("ruby",),
    "rails": ("rails", "ruby on rails"),
    "angular": ("angular",),
    "kotlin": ("kotlin",),
    "swift": ("swift",),
    "flutter": ("flutter",),
    "dart": ("dart",),
    "c#": ("c#", "csharp"),
    ".net": (".net", "dotnet"),
    "dotnet": (".net", "dotnet"),
    "c++": ("c++", "cpp"),
    "elixir": ("elixir",),
    "scala": ("scala",),
    "php": ("php",),
    "laravel": ("laravel",),
    "symfony": ("symfony",),
    "wordpress": ("wordpress",),
    "drupal": ("drupal",),
    "docker": ("docker",),
    "kubernetes": ("kubernetes", "k8s"),
    "k8s": ("kubernetes", "k8s"),
    "aws": ("aws", "amazon web services"),
    "aws bedrock": ("aws bedrock", "bedrock"),
    "gcp": ("gcp", "google cloud", "google cloud platform"),
    "azure": ("azure", "microsoft azure"),
    "terraform": ("terraform",),
    "bicep": ("bicep",),
    "ansible": ("ansible",),
    "postgresql": ("postgresql", "postgres"),
    "postgres": ("postgresql", "postgres"),
    "mysql": ("mysql",),
    "sqlite": ("sqlite",),
    "sql server": ("sql server", "mssql"),
    "oracle": ("oracle",),
    "mongodb": ("mongodb", "mongo"),
    "redis": ("redis",),
    "elasticsearch": ("elasticsearch",),
    "kafka": ("kafka",),
    "rabbitmq": ("rabbitmq",),
    "graphql": ("graphql",),
    "spark": ("spark", "pyspark", "apache spark"),
    "airflow": ("airflow",),
    "snowflake": ("snowflake",),
    "databricks": ("databricks",),
    "sap": ("sap",),
    "abap": ("abap",),
    "salesforce": ("salesforce",),
    "mulesoft": ("mulesoft",),
    "boomi": ("boomi",),
    "langchain": ("langchain",),
    "langgraph": ("langgraph",),
    "crewai": ("crewai",),
    "pytorch": ("pytorch",),
    "tensorflow": ("tensorflow",),
    "pandas": ("pandas",),
    "solidity": ("solidity",),
    "cobol": ("cobol",),
    "delphi": ("delphi",),
    "jquery": ("jquery",),
    "rag": ("rag",),
}


def _strip_accents_lower(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    ).casefold()


def _contains_tech_term(text: str, term: str) -> bool:
    cleaned = term.strip()
    if not cleaned:
        return False
    haystack = _strip_accents_lower(text)
    needle = _strip_accents_lower(cleaned)
    pattern = rf"(?<![a-z0-9_+#.]){re.escape(needle)}(?![a-z0-9_+#])"
    return re.search(pattern, haystack) is not None


def _resolve_gender_markers(text: str, gender_identity: str | None) -> str:
    if not gender_identity:
        return text
    g = gender_identity.strip().casefold()
    if g in {"homem_cis", "homem_trans"}:
        out = re.sub(r"([A-Za-zÀ-ÿ]+?)[aA]\s*\(\s*o\s*\)", r"\1o", text)
        out = re.sub(r"\s*\(\s*(?:a|o|a/o|o/a)\s*\)", "", out, flags=re.IGNORECASE)
        return " ".join(out.split())
    if g in {"mulher_cis", "mulher_trans"}:
        out = re.sub(r"([A-Za-zÀ-ÿ]+?)[oO]\s*\(\s*a\s*\)", r"\1a", text)
        out = re.sub(
            r"([A-Za-zÀ-ÿ]+?)(?<![aA])\s*\(\s*a\s*\)",
            r"\1a",
            out,
            flags=re.IGNORECASE,
        )
        out = re.sub(r"\s*\(\s*(?:a|o|a/o|o/a)\s*\)", "", out, flags=re.IGNORECASE)
        return " ".join(out.split())
    out = re.sub(r"\s*\(\s*(?:a|o|a/o|o/a)\s*\)", "", text, flags=re.IGNORECASE)
    return " ".join(out.split())


def _normalize_all_caps_headline(text: str) -> str:
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) < 4:
        return text
    upper_count = sum(1 for ch in letters if ch.isupper())
    if upper_count / len(letters) < 0.85:
        return text

    def _cap_piece(piece: str, *, is_first: bool) -> str:
        low = piece.casefold()
        if low in _HEADLINE_ACRONYM_CASE:
            return _HEADLINE_ACRONYM_CASE[low]
        if not is_first and low in _HEADLINE_LOWER_CONNECTORS:
            return low
        return piece[:1].upper() + piece[1:].lower() if piece else piece

    tokens = text.split()
    out_tokens: list[str] = []
    for idx, tok in enumerate(tokens):
        low_tok = tok.casefold()
        if low_tok in _HEADLINE_ACRONYM_CASE:
            out_tokens.append(_HEADLINE_ACRONYM_CASE[low_tok])
            continue
        subparts = re.split(r"([/\-()])", tok)
        rebuilt = "".join(
            part
            if part in {"/", "-", "(", ")"} or not part
            else _cap_piece(part, is_first=(idx == 0 and sub_idx == 0))
            for sub_idx, part in enumerate(subparts)
        )
        out_tokens.append(rebuilt)
    return " ".join(out_tokens)


def _headline_has_disallowed_tech(
    candidate: str,
    *,
    never_claim_skills: Sequence[str] = (),
    allowed_skills: Sequence[str] = (),
) -> bool:
    for forbidden in never_claim_skills:
        if isinstance(forbidden, str) and forbidden.strip():
            if _contains_tech_term(candidate, forbidden):
                return True

    if not allowed_skills:
        return False

    allowed_corpus = " | ".join(
        s.strip() for s in allowed_skills if isinstance(s, str) and s.strip()
    )
    if not allowed_corpus:
        return False

    for tech_token, aliases in _KNOWN_HEADLINE_TECH_ALIASES.items():
        if not _contains_tech_term(candidate, tech_token):
            continue
        if not any(_contains_tech_term(allowed_corpus, alias) for alias in aliases):
            return True
    return False


def sanitize_headline_title(
    raw_title: str | None,
    *,
    company: str | None = None,
    exclude_patterns: Sequence[str] = DEFAULT_TITLE_EXCLUDE_PATTERNS,
    gender_identity: str | None = None,
    never_claim_skills: Sequence[str] = (),
    allowed_skills: Sequence[str] = (),
) -> str | None:
    """Higieniza um título de vaga para uso seguro como ``personalInfo.title``.

    Remove metadados de modalidade/localidade/salário/prefixos de portal/departamento/empresa,
    resolve flexão de gênero ``(a)/(o)`` conforme ``gender_identity``, normaliza CAPS LOCK
    e rejeita títulos sujos, longos demais, de senioridade/área excluída ou contendo
    tecnologias proibidas (``never_claim_skills``) ou ausentes de ``allowed_skills``.
    """
    if not raw_title or not raw_title.strip():
        return None

    candidate = " ".join(raw_title.split())
    candidate = _HEADLINE_PREFIX_RE.sub("", candidate).strip()
    candidate = _HEADLINE_PAREN_META_RE.sub("", candidate).strip()

    # Remove sufixos separados por ' | ', ' - ', ' – ', ' — ' que sejam metadados ou empresa.
    tokens = re.split(r"(\s+(?:\||[-–—])\s+)", candidate)
    parts: list[str] = [tokens[0]]
    seps: list[str] = []
    for idx in range(1, len(tokens), 2):
        seps.append(tokens[idx])
        parts.append(tokens[idx + 1] if idx + 1 < len(tokens) else "")

    while len(parts) > 1:
        tail = parts[-1].strip()
        from_pipe = "|" in seps[-1]
        if _HEADLINE_META_SEGMENT_RE.match(tail) or _is_company_suffix_segment(
            tail, company=company, from_pipe=from_pipe
        ):
            parts.pop()
            seps.pop()
            continue
        break
    candidate = " - ".join(p.strip() for p in parts if p.strip()).strip()

    # Remove localização final após vírgula (ex.: ", Brazil", ", SP").
    while True:
        updated = _HEADLINE_TRAILING_LOC_RE.sub("", candidate).strip()
        if updated == candidate:
            break
        candidate = updated

    candidate = _resolve_gender_markers(candidate, gender_identity)
    candidate = candidate.strip(" \t-–—|/,:")
    candidate = " ".join(candidate.split())
    candidate = _normalize_all_caps_headline(candidate)

    if len(candidate) < 3 or len(candidate) > 65:
        return None
    if len(candidate.split()) > 8:
        return None
    if not any(ch.isalpha() for ch in candidate):
        return None
    if _HEADLINE_INVALID_CONTENT_RE.search(candidate):
        return None
    if match_excluded_title(candidate, exclude_patterns) is not None:
        return None
    if _headline_has_disallowed_tech(
        candidate,
        never_claim_skills=never_claim_skills,
        allowed_skills=allowed_skills,
    ):
        return None
    return candidate


def _extract_ats_summary(
    ats_payload: Any,
    *,
    tailored_resume_id: str | None = None,
    headline_applied: str | None = None,
) -> tuple[float | None, dict[str, Any] | None]:
    """Normaliza ``ATSScore`` ou ``ATSScoreRecord`` para ``(overall_score, details)``."""
    if not isinstance(ats_payload, dict) or not ats_payload:
        return None, None

    calculated_at = ats_payload.get("calculated_at")
    score_obj = (
        ats_payload["score"]
        if isinstance(ats_payload.get("score"), dict)
        else ats_payload
    )
    raw_overall = score_obj.get("overall_score")
    if raw_overall is None:
        return None, None
    try:
        overall = max(0.0, min(100.0, round(float(raw_overall), 1)))
    except (TypeError, ValueError):
        return None, None

    details: dict[str, Any] = {
        "overall_score": overall,
        "sub_scores": score_obj.get("sub_scores") or {},
        "missing_keywords": list(score_obj.get("missing_keywords") or []),
        "injectable_keywords": list(score_obj.get("injectable_keywords") or []),
        "recommendations": list(score_obj.get("recommendations") or []),
    }
    if calculated_at:
        details["calculated_at"] = calculated_at
    if tailored_resume_id:
        details["tailored_resume_id"] = tailored_resume_id
    if headline_applied:
        details["headline_applied"] = headline_applied
    return overall, details


# --------------------------------------------------------------------------- #
# Conversão Markdown -> .docx mínimo em memória (stdlib pura)
# --------------------------------------------------------------------------- #
_CONTENT_TYPES_XML = """\
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml"
            ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml"
            ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>
"""

_ROOT_RELS_XML = """\
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1"
                Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
                Target="word/document.xml"/>
</Relationships>
"""

_DOC_RELS_XML = """\
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1"
                Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"
                Target="styles.xml"/>
</Relationships>
"""

_STYLES_XML = """\
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>
  <w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>
  <w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/></w:style>
  <w:style w:type="paragraph" w:styleId="ListBullet"><w:name w:val="List Bullet"/></w:style>
</w:styles>
"""


def strip_markdown_comments(markdown_text: str) -> str:
    """Remove comentários HTML ``<!-- ... -->`` e espaços excedentes."""
    return _HTML_COMMENT_RE.sub("", markdown_text).strip()


def markdown_to_docx_bytes(markdown_text: str) -> bytes:
    """Empacota Markdown em um ``.docx`` OOXML válido aceito por ``/api/v1/resumes/upload``."""
    paragraphs: list[str] = []
    for raw_line in markdown_text.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        if heading := _MD_HEADING_RE.match(line):
            level = min(len(heading.group(1)), 3)
            text = xml_escape(heading.group(2).strip())
            paragraphs.append(
                f'<w:p><w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr>'
                f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'
            )
        elif bullet := _MD_BULLET_RE.match(line):
            text = xml_escape(bullet.group(1).strip())
            paragraphs.append(
                '<w:p><w:pPr><w:pStyle w:val="ListBullet"/></w:pPr>'
                f'<w:r><w:t xml:space="preserve">- {text}</w:t></w:r></w:p>'
            )
        else:
            text = xml_escape(line)
            paragraphs.append(
                f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'
            )

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(paragraphs)}</w:body></w:document>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _ROOT_RELS_XML)
        zf.writestr("word/_rels/document.xml.rels", _DOC_RELS_XML)
        zf.writestr("word/styles.xml", _STYLES_XML)
        zf.writestr("word/document.xml", document_xml)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# Renderização HTML ATS-clean para ResumeData / Markdown (fallback PDF local)
# --------------------------------------------------------------------------- #
_RESUME_CSS = """\
@page { size: A4; margin: 12mm 14mm; }
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue",
               "Liberation Sans", Arial, sans-serif;
  font-size: 10pt;
  line-height: 1.42;
  color: #111827;
  background: #ffffff;
}
header.cv-header {
  border-bottom: 1.5px solid #1f2937;
  padding-bottom: 8px;
  margin-bottom: 12px;
}
h1.cv-name {
  font-size: 19pt;
  font-weight: 700;
  letter-spacing: -0.2px;
  color: #0f172a;
}
.cv-role {
  font-size: 11pt;
  font-weight: 600;
  color: #334155;
  margin-top: 2px;
}
.cv-contact {
  font-size: 9pt;
  color: #475569;
  margin-top: 5px;
}
.cv-contact span + span::before {
  content: " • ";
  color: #94a3b8;
}
.cv-contact a { color: #1d4ed8; text-decoration: none; }
section.cv-section { margin-top: 11px; }
h2.cv-section-title {
  font-size: 10.5pt;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.6px;
  color: #0f172a;
  border-bottom: 1px solid #cbd5e1;
  padding-bottom: 2px;
  margin-bottom: 6px;
  break-after: avoid;
}
p.cv-summary { text-align: justify; color: #1f2937; }
.cv-entry { margin-bottom: 8px; break-inside: avoid; }
.cv-entry-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 8px;
}
.cv-entry-title { font-weight: 700; font-size: 10pt; color: #0f172a; }
.cv-entry-sub { font-weight: 600; font-size: 9.5pt; color: #334155; }
.cv-entry-meta { font-size: 9pt; color: #475569; white-space: nowrap; }
ul.cv-bullets { margin-top: 3px; padding-left: 16px; }
ul.cv-bullets li { margin-bottom: 2px; }
.cv-kv { margin-bottom: 3px; }
.cv-kv strong { color: #0f172a; }
"""


def render_resume_data_to_html(resume_data: dict[str, Any], *, lang: str = "pt") -> str:
    """Converte o schema ``ResumeData`` do Resume-Matcher em HTML pronto para impressão A4."""
    labels = (
        {
            "summary": "Resumo Profissional",
            "workExperience": "Experiência Profissional",
            "education": "Formação Acadêmica",
            "personalProjects": "Projetos",
            "additional": "Competências e Idiomas",
            "skills": "Habilidades Técnicas",
            "certs": "Certificações",
            "languages": "Idiomas",
            "awards": "Premiações",
        }
        if lang.startswith("pt")
        else {
            "summary": "Professional Summary",
            "workExperience": "Experience",
            "education": "Education",
            "personalProjects": "Projects",
            "additional": "Skills & Additional",
            "skills": "Technical Skills",
            "certs": "Certifications",
            "languages": "Languages",
            "awards": "Awards",
        }
    )

    info = resume_data.get("personalInfo") or {}
    name = html.escape(str(info.get("name") or "Currículo"))
    role = html.escape(str(info.get("title") or ""))
    contacts: list[str] = []
    for key in ("location", "email", "phone", "linkedin", "github", "website"):
        val = str(info.get(key) or "").strip()
        if not val:
            continue
        esc = html.escape(val)
        if key == "email" and "@" in val:
            contacts.append(f'<span><a href="mailto:{esc}">{esc}</a></span>')
        elif val.startswith(("http://", "https://")):
            short = html.escape(re.sub(r"^https?://(www\.)?", "", val).rstrip("/"))
            contacts.append(f'<span><a href="{esc}">{short}</a></span>')
        elif key in {"linkedin", "github", "website"} and "." in val:
            contacts.append(f'<span><a href="https://{esc}">{esc}</a></span>')
        else:
            contacts.append(f"<span>{esc}</span>")

    parts = [
        f'<!DOCTYPE html><html lang="{html.escape(lang)}"><head><meta charset="utf-8">',
        f"<title>{name}</title><style>{_RESUME_CSS}</style></head><body>",
        '<header class="cv-header">',
        f'<h1 class="cv-name">{name}</h1>',
    ]
    if role:
        parts.append(f'<div class="cv-role">{role}</div>')
    if contacts:
        parts.append(f'<div class="cv-contact">{"".join(contacts)}</div>')
    parts.append("</header>")

    # Respeita a ordem e visibilidade de sectionMeta quando presente.
    section_meta = resume_data.get("sectionMeta") or []
    ordered_keys: list[tuple[str, str]] = []
    if isinstance(section_meta, list) and section_meta:
        visible = [
            s for s in section_meta
            if isinstance(s, dict) and s.get("isVisible", True) and s.get("key") != "personalInfo"
        ]
        visible.sort(key=lambda s: int(s.get("order", 0)))
        for s in visible:
            key = str(s.get("key") or "")
            disp = str(s.get("displayName") or labels.get(key, key))
            if key:
                ordered_keys.append((key, disp))
    else:
        for key in ("summary", "workExperience", "personalProjects", "education", "additional"):
            ordered_keys.append((key, labels[key]))

    custom_sections = resume_data.get("customSections") or {}
    for key, display_name in ordered_keys:
        # Usa rótulos traduzidos para as seções padrão se vierem com o nome default em inglês.
        heading = labels.get(key, display_name)
        if key == "summary":
            summary = str(resume_data.get("summary") or "").strip()
            if summary:
                parts.append(
                    f'<section class="cv-section"><h2 class="cv-section-title">{html.escape(heading)}</h2>'
                    f'<p class="cv-summary">{html.escape(summary)}</p></section>'
                )
        elif key == "workExperience":
            items = [e for e in (resume_data.get("workExperience") or []) if isinstance(e, dict)]
            if items:
                parts.append(
                    f'<section class="cv-section"><h2 class="cv-section-title">{html.escape(heading)}</h2>'
                )
                for exp in items:
                    parts.append(_render_experience_entry(exp))
                parts.append("</section>")
        elif key == "education":
            items = [e for e in (resume_data.get("education") or []) if isinstance(e, dict)]
            if items:
                parts.append(
                    f'<section class="cv-section"><h2 class="cv-section-title">{html.escape(heading)}</h2>'
                )
                for edu in items:
                    inst = html.escape(str(edu.get("institution") or ""))
                    deg = html.escape(str(edu.get("degree") or ""))
                    yrs = html.escape(str(edu.get("years") or ""))
                    desc = str(edu.get("description") or "").strip()
                    parts.append('<div class="cv-entry"><div class="cv-entry-head">')
                    left = " — ".join(x for x in (deg, inst) if x)
                    parts.append(f'<div class="cv-entry-title">{left}</div>')
                    if yrs:
                        parts.append(f'<div class="cv-entry-meta">{yrs}</div>')
                    parts.append("</div>")
                    if desc:
                        parts.append(f"<p>{html.escape(desc)}</p>")
                    parts.append("</div>")
                parts.append("</section>")
        elif key == "personalProjects":
            items = [p for p in (resume_data.get("personalProjects") or []) if isinstance(p, dict)]
            if items:
                parts.append(
                    f'<section class="cv-section"><h2 class="cv-section-title">{html.escape(heading)}</h2>'
                )
                for proj in items:
                    pname = html.escape(str(proj.get("name") or ""))
                    prole = html.escape(str(proj.get("role") or ""))
                    pyears = html.escape(str(proj.get("years") or ""))
                    link = str(proj.get("github") or proj.get("website") or "").strip()
                    title_bits = " — ".join(x for x in (pname, prole) if x)
                    if link:
                        esc_link = html.escape(link)
                        title_bits += f' (<a href="{esc_link}">{esc_link}</a>)'
                    parts.append('<div class="cv-entry"><div class="cv-entry-head">')
                    parts.append(f'<div class="cv-entry-title">{title_bits}</div>')
                    if pyears:
                        parts.append(f'<div class="cv-entry-meta">{pyears}</div>')
                    parts.append("</div>")
                    parts.append(_render_bullets(proj.get("description") or []))
                    parts.append("</div>")
                parts.append("</section>")
        elif key == "additional":
            add = resume_data.get("additional") or {}
            if isinstance(add, dict):
                rows = _render_additional(add, labels)
                if rows:
                    parts.append(
                        f'<section class="cv-section"><h2 class="cv-section-title">{html.escape(heading)}</h2>'
                        f"{rows}</section>"
                    )
        elif key in custom_sections and isinstance(custom_sections[key], dict):
            rendered = _render_custom_section(custom_sections[key], display_name)
            if rendered:
                parts.append(rendered)

    parts.append("</body></html>")
    return "".join(parts)


def _render_experience_entry(exp: dict[str, Any]) -> str:
    title = html.escape(str(exp.get("title") or ""))
    company = html.escape(str(exp.get("company") or ""))
    loc = html.escape(str(exp.get("location") or ""))
    years = html.escape(str(exp.get("years") or ""))
    if exp.get("condensed"):
        summary_line = ", ".join(x for x in (title, company, years) if x)
        return f'<div class="cv-entry"><div class="cv-entry-sub">{summary_line}</div></div>'

    meta = " | ".join(x for x in (loc, years) if x)
    head_left = " — ".join(x for x in (title, company) if x)
    bullets = _render_bullets(exp.get("description") or [])
    return (
        '<div class="cv-entry"><div class="cv-entry-head">'
        f'<div class="cv-entry-title">{head_left}</div>'
        f'<div class="cv-entry-meta">{meta}</div>'
        f"</div>{bullets}</div>"
    )


def _render_bullets(items: Any) -> str:
    if not isinstance(items, list):
        return ""
    clean = [html.escape(str(b).strip()) for b in items if str(b).strip()]
    if not clean:
        return ""
    lis = "".join(f"<li>{line}</li>" for line in clean)
    return f'<ul class="cv-bullets">{lis}</ul>'


def _render_additional(add: dict[str, Any], labels: dict[str, str]) -> str:
    rows: list[str] = []
    raw_skills = [str(s).strip() for s in (add.get("technicalSkills") or []) if str(s).strip()]
    unlabeled: list[str] = []
    open_label: str | None = None

    def _flush_unlabeled() -> None:
        if unlabeled:
            rows.append(
                f'<div class="cv-kv"><strong>{html.escape(labels["skills"])}:</strong> '
                f"{html.escape(', '.join(unlabeled))}</div>"
            )
            unlabeled.clear()

    for item in raw_skills:
        if item == "---":
            open_label = None
            continue
        match = _SKILL_LABELED_LINE_RE.match(item)
        if match and match.group(1).strip():
            _flush_unlabeled()
            cat = match.group(1).strip()
            rest = (match.group(2) or match.group(3) or "").strip()
            if rest:
                rows.append(
                    f'<div class="cv-kv"><strong>{html.escape(cat)}:</strong> '
                    f"{html.escape(rest)}</div>"
                )
                open_label = None
            else:
                open_label = cat
        elif open_label is not None:
            rows.append(
                f'<div class="cv-kv"><strong>{html.escape(open_label)}:</strong> '
                f"{html.escape(item)}</div>"
            )
            open_label = None
        else:
            unlabeled.append(item)

    _flush_unlabeled()
    for field_key, label_key in (
        ("certificationsTraining", "certs"),
        ("languages", "languages"),
        ("awards", "awards"),
    ):
        vals = [str(v).strip() for v in (add.get(field_key) or []) if str(v).strip()]
        if vals:
            rows.append(
                f'<div class="cv-kv"><strong>{html.escape(labels[label_key])}:</strong> '
                f"{html.escape(', '.join(vals))}</div>"
            )
    return "".join(rows)


def _render_custom_section(section: dict[str, Any], display_name: str) -> str:
    stype = str(section.get("sectionType") or "")
    heading = html.escape(display_name)
    if stype == "text":
        txt = str(section.get("text") or "").strip()
        if not txt:
            return ""
        return (
            f'<section class="cv-section"><h2 class="cv-section-title">{heading}</h2>'
            f"<p>{html.escape(txt)}</p></section>"
        )
    if stype == "stringList":
        vals = [str(s).strip() for s in (section.get("strings") or []) if str(s).strip()]
        if not vals:
            return ""
        return (
            f'<section class="cv-section"><h2 class="cv-section-title">{heading}</h2>'
            f"<p>{html.escape(', '.join(vals))}</p></section>"
        )
    if stype == "itemList":
        items = [i for i in (section.get("items") or []) if isinstance(i, dict)]
        if not items:
            return ""
        entries: list[str] = []
        for item in items:
            t = html.escape(str(item.get("title") or ""))
            sub = html.escape(str(item.get("subtitle") or ""))
            yrs = html.escape(str(item.get("years") or ""))
            left = " — ".join(x for x in (t, sub) if x)
            entries.append(
                '<div class="cv-entry"><div class="cv-entry-head">'
                f'<div class="cv-entry-title">{left}</div>'
                f'<div class="cv-entry-meta">{yrs}</div></div>'
                f"{_render_bullets(item.get('description') or [])}</div>"
            )
        return (
            f'<section class="cv-section"><h2 class="cv-section-title">{heading}</h2>'
            f"{''.join(entries)}</section>"
        )
    return ""


def render_markdown_to_html(markdown_text: str) -> str:
    """Converte um CV em Markdown puro para HTML A4 quando não há JSON estruturado."""
    body: list[str] = []
    in_list = False
    for raw in markdown_text.splitlines():
        line = raw.strip()
        if not line:
            if in_list:
                body.append("</ul>")
                in_list = False
            continue
        if heading := _MD_HEADING_RE.match(line):
            if in_list:
                body.append("</ul>")
                in_list = False
            lvl = len(heading.group(1))
            text = _inline_md(heading.group(2).strip())
            if lvl == 1:
                body.append(f'<header class="cv-header"><h1 class="cv-name">{text}</h1></header>')
            elif lvl == 2:
                body.append(f'<section class="cv-section"><h2 class="cv-section-title">{text}</h2></section>')
            else:
                body.append(f'<div class="cv-entry-title">{text}</div>')
        elif bullet := _MD_BULLET_RE.match(line):
            if not in_list:
                body.append('<ul class="cv-bullets">')
                in_list = True
            body.append(f"<li>{_inline_md(bullet.group(1).strip())}</li>")
        else:
            if in_list:
                body.append("</ul>")
                in_list = False
            body.append(f"<p>{_inline_md(line)}</p>")
    if in_list:
        body.append("</ul>")

    return (
        '<!DOCTYPE html><html lang="pt"><head><meta charset="utf-8">'
        f"<style>{_RESUME_CSS}</style></head><body>{''.join(body)}</body></html>"
    )


def _inline_md(text: str) -> str:
    escaped = html.escape(text)
    escaped = _MD_BOLD_RE.sub(r"<strong>\1</strong>", escaped)
    return _MD_ITALIC_RE.sub(r"<em>\1</em>", escaped)


# --------------------------------------------------------------------------- #
# Cliente / Ponte com Resume-Matcher
# --------------------------------------------------------------------------- #
class ResumeMatcherBridge:
    """Gerencia o ciclo de vida, chamadas HTTP e exportação PDF do Resume-Matcher."""

    def __init__(
        self,
        settings: Settings,
        *,
        profile: CandidateProfile | None = None,
        http_client: httpx.AsyncClient | None = None,
        frontend_http_client: httpx.AsyncClient | None = None,
        proxy_http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._profile: CandidateProfile | None = profile
        self._profile_loaded: bool = profile is not None
        self._synced_content_language: str | None = None
        self._base_url = settings.RESUMEMATCHER_URL.rstrip("/")
        self._frontend_url = settings.RESUMEMATCHER_FRONTEND_URL.rstrip("/")
        proxy_parts = urlsplit(settings.OPENROUTER_PROXY_URL.strip())
        self._proxy_base_url = (
            f"{proxy_parts.scheme}://{proxy_parts.netloc}"
            if proxy_parts.scheme and proxy_parts.netloc
            else settings.OPENROUTER_PROXY_URL.rstrip("/")
        )
        self._external_http = http_client is not None
        self._external_frontend_http = frontend_http_client is not None
        self._external_proxy_http = proxy_http_client is not None
        self._http = http_client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(
                settings.RESUMEMATCHER_REQUEST_TIMEOUT_SECONDS, connect=10.0
            ),
        )
        self._frontend_http = frontend_http_client or httpx.AsyncClient(
            base_url=self._frontend_url,
            timeout=httpx.Timeout(5.0, connect=3.0),
        )
        self._proxy_http = proxy_http_client or httpx.AsyncClient(
            base_url=self._proxy_base_url,
            timeout=httpx.Timeout(5.0, connect=3.0),
        )
        self._master_template_settings: dict[str, Any] | None = None
        self._master_resume_ids: dict[str, str] = {}
        self._master_template_settings_by_id: dict[str, dict[str, Any] | None] = {}
        self._playwright: Playwright | None = None
        self._pdf_browser: Browser | None = None
        self._seen_usage_gen_ids: set[str] = set()

    def _get_profile(self) -> CandidateProfile | None:
        if not self._profile_loaded:
            self._profile_loaded = True
            profile_path = getattr(self._settings, "PROFILE_PATH", None)
            if profile_path is not None and profile_path.exists():
                try:
                    self._profile = load_profile(profile_path)
                except Exception as exc:
                    logger.debug(
                        "perfil indisponível para guardrails da ponte Resume-Matcher",
                        extra={"profile_path": str(profile_path), "error": str(exc)[:200]},
                    )
        return self._profile

    def _headline_guard_kwargs(self) -> dict[str, Any]:
        profile = self._get_profile()
        if profile is None:
            return {}
        return {
            "gender_identity": profile.diversity.gender_identity,
            "never_claim_skills": tuple(profile.strict_constraints.never_claim_skills),
            "allowed_skills": tuple(s.name for s in profile.tech_stack.skills),
        }

    def _proxy_usage_log_path(self) -> Path:
        return self._settings.DATA_DIR / "openrouter_proxy_usage.jsonl"

    def _usage_log_offset(self) -> int:
        usage_path = self._proxy_usage_log_path()
        try:
            return usage_path.stat().st_size if usage_path.is_file() else 0
        except OSError:
            return 0

    def _collect_and_record_proxy_usage(
        self,
        *,
        job_id: str,
        start_offset: int,
        repository: JobRepository | None = None,
    ) -> list[dict[str, Any]]:
        """Lê novas linhas de custo gravadas pelo proxy OpenRouter e persiste em ``jobs.db``."""
        usage_path = self._proxy_usage_log_path()
        if not usage_path.is_file():
            return []
        try:
            file_size = usage_path.stat().st_size
            read_from = start_offset if 0 <= start_offset <= file_size else 0
            if file_size <= read_from:
                return []
            with usage_path.open("rb") as fh:
                fh.seek(read_from)
                raw_chunk = fh.read()
        except OSError as exc:
            logger.debug("falha ao ler usage log do proxy", extra={"error": str(exc)})
            return []

        captured: list[dict[str, Any]] = []
        active_session = get_active_session()
        session_id = active_session.session_id if active_session is not None else None

        for raw_line in raw_chunk.decode("utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue

            gen_id = str(rec.get("generation_id") or "").strip() or None
            if gen_id:
                if gen_id in self._seen_usage_gen_ids:
                    continue
                self._seen_usage_gen_ids.add(gen_id)

            usage_dict = rec.get("usage") if isinstance(rec.get("usage"), dict) else {}
            cost_val = rec.get("cost_usd")
            if cost_val is None and isinstance(usage_dict, dict):
                cost_val = usage_dict.get("cost")
            try:
                cost_usd = float(cost_val) if cost_val is not None else None
            except (TypeError, ValueError):
                cost_usd = None

            input_tokens = rec.get("prompt_tokens")
            if input_tokens is None:
                input_tokens = rec.get("input_tokens")
            output_tokens = rec.get("completion_tokens")
            if output_tokens is None:
                output_tokens = rec.get("output_tokens")
            cached_tokens = rec.get("cached_tokens")
            latency_ms = rec.get("latency_ms")
            model = str(rec.get("model") or "").strip() or None
            provider = str(rec.get("provider") or "").strip() or None
            ts_val = str(rec.get("ts") or "").strip() or None
            source_key = f"proxy:{gen_id}" if gen_id else None

            if cost_usd is None and input_tokens is None and output_tokens is None:
                continue

            captured.append(rec)
            logger.info(
                "Resume-Matcher LLM custo",
                extra={
                    "job_id": job_id,
                    "model": model,
                    "provider": provider,
                    "cost_usd": cost_usd,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cached_tokens": cached_tokens,
                    "latency_ms": latency_ms,
                    "generation_id": gen_id,
                    "source_key": source_key,
                    "usage": usage_dict,
                },
            )

            persisted_cost = max(0.0, cost_usd) if cost_usd is not None else 0.0
            try:
                if repository is not None:
                    repository.record_llm_usage(
                        ts=ts_val,
                        session_id=session_id,
                        stage="build-cv",
                        event_name="Resume-Matcher LLM custo",
                        job_id=job_id,
                        model=model,
                        provider=provider,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        cached_tokens=cached_tokens,
                        cost_usd=persisted_cost,
                        latency_ms=latency_ms,
                        source_key=source_key,
                    )
                elif self._settings.DB_PATH.exists():
                    record_usage_best_effort(
                        self._settings.DB_PATH,
                        ts=ts_val,
                        session_id=session_id,
                        stage="build-cv",
                        event_name="Resume-Matcher LLM custo",
                        job_id=job_id,
                        model=model,
                        provider=provider,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        cached_tokens=cached_tokens,
                        cost_usd=persisted_cost,
                        latency_ms=latency_ms,
                        source_key=source_key,
                    )
            except Exception as exc:
                logger.debug(
                    "falha ao persistir custo do Resume-Matcher em jobs.db",
                    extra={"job_id": job_id, "error": str(exc)},
                )

        return captured

    async def aclose(self) -> None:
        if self._pdf_browser is not None:
            try:
                await self._pdf_browser.close()
            except PlaywrightError:
                pass
            self._pdf_browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except PlaywrightError:
                pass
            self._playwright = None
        if not self._external_http:
            await self._http.aclose()
        if not self._external_frontend_http:
            await self._frontend_http.aclose()
        if not self._external_proxy_http:
            await self._proxy_http.aclose()

    # ------------------------------------------------------------------ #
    # Healthcheck e autostart do backend FastAPI e frontend Next.js
    # ------------------------------------------------------------------ #
    async def is_healthy(self) -> bool:
        try:
            resp = await self._http.get("/api/v1/health", timeout=3.0)
            return resp.status_code == 200 and resp.json().get("status") == "healthy"
        except (httpx.HTTPError, ValueError):
            return False

    async def is_proxy_healthy(self) -> bool:
        try:
            resp = await self._proxy_http.get("/health", timeout=3.0)
            return resp.status_code == 200 and resp.json().get("status") == "ok"
        except (httpx.HTTPError, ValueError):
            return False

    async def ensure_proxy_running(self) -> bool:
        """Garante que o proxy OpenRouter no-think esteja ativo antes do Resume-Matcher."""
        if self._external_http and not self._external_proxy_http:
            return False
        if not self._settings.OPENROUTER_PROXY_AUTOSTART:
            return False
        if await self.is_proxy_healthy():
            return False

        script_path = self._settings.OPENROUTER_PROXY_SCRIPT
        if not script_path.exists():
            raise ResumeMatcherError(
                f"OPENROUTER_PROXY_URL ({self._proxy_base_url}) inacessível e script "
                f"OPENROUTER_PROXY_SCRIPT não existe: {script_path}"
            )

        parsed = urlsplit(self._proxy_base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        reasoning_mode = self._settings.OPENROUTER_PROXY_REASONING_MODE

        self._settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
        log_path = self._settings.DATA_DIR / "openrouter_proxy.log"
        usage_log_path = self._proxy_usage_log_path()
        logger.info(
            "proxy OpenRouter no-think offline; iniciando em background",
            extra={
                "script": str(script_path),
                "url": self._proxy_base_url,
                "reasoning_mode": reasoning_mode,
                "log_path": str(log_path),
                "usage_log_path": str(usage_log_path),
            },
        )

        with log_path.open("ab") as log_fh:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                str(script_path),
                "--host",
                host,
                "--port",
                str(port),
                "--reasoning-mode",
                reasoning_mode,
                "--usage-log",
                str(usage_log_path),
                cwd=str(script_path.parent.parent),
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

        deadline = (
            time.monotonic() + self._settings.OPENROUTER_PROXY_STARTUP_TIMEOUT_SECONDS
        )
        while time.monotonic() < deadline:
            if proc.returncode is not None:
                tail = _tail_file(log_path)
                raise ResumeMatcherError(
                    f"proxy OpenRouter encerrou prematuramente (code={proc.returncode}). Log:\n{tail}"
                )
            if await self.is_proxy_healthy():
                logger.info(
                    "proxy OpenRouter no-think online após healthcheck",
                    extra={
                        "pid": proc.pid,
                        "url": self._proxy_base_url,
                        "reasoning_mode": reasoning_mode,
                    },
                )
                return True
            await asyncio.sleep(0.25)

        tail = _tail_file(log_path)
        raise ResumeMatcherError(
            f"timeout ({self._settings.OPENROUTER_PROXY_STARTUP_TIMEOUT_SECONDS}s) aguardando "
            f"healthcheck do proxy OpenRouter em {self._proxy_base_url}/health. Log:\n{tail}"
        )

    async def is_frontend_healthy(self) -> bool:
        try:
            resp = await self._frontend_http.get("/", timeout=3.0)
            return resp.status_code < 500
        except httpx.HTTPError:
            return False

    async def ensure_frontend_running(self) -> bool:
        """Garante que o frontend Next.js do Resume-Matcher esteja acessível."""
        if self._external_http and not self._external_frontend_http:
            return False
        if not self._settings.RESUMEMATCHER_AUTOSTART_FRONTEND:
            return False
        if await self.is_frontend_healthy():
            return False

        frontend_dir = self._settings.RESUMEMATCHER_FRONTEND_DIR
        if not frontend_dir.exists():
            logger.warning(
                "frontend Next.js offline e diretório RESUMEMATCHER_FRONTEND_DIR ausente; "
                "usando fallback local se /pdf falhar",
                extra={"frontend_dir": str(frontend_dir)},
            )
            return False

        use_prod_start = (frontend_dir / ".next" / "BUILD_ID").exists()
        npm_script = "start" if use_prod_start else "dev"
        parsed = urlsplit(self._frontend_url)
        env = dict(os.environ)
        if parsed.port is not None:
            env["PORT"] = str(parsed.port)

        self._settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
        log_path = self._settings.DATA_DIR / "resumematcher_frontend.log"
        logger.info(
            "Resume-Matcher frontend offline; iniciando Next.js em background",
            extra={
                "cwd": str(frontend_dir),
                "script": npm_script,
                "url": self._frontend_url,
                "log_path": str(log_path),
            },
        )

        with log_path.open("ab") as log_fh:
            proc = await asyncio.create_subprocess_exec(
                "npm",
                "run",
                npm_script,
                cwd=str(frontend_dir),
                env=env,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

        deadline = time.monotonic() + self._settings.RESUMEMATCHER_STARTUP_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if proc.returncode is not None:
                tail = _tail_file(log_path)
                raise ResumeMatcherError(
                    f"'npm run {npm_script}' encerrou prematuramente (code={proc.returncode}). Log:\n{tail}"
                )
            if await self.is_frontend_healthy():
                logger.info("Resume-Matcher frontend online", extra={"pid": proc.pid})
                return True
            await asyncio.sleep(1.0)

        tail = _tail_file(log_path)
        raise ResumeMatcherError(
            f"timeout ({self._settings.RESUMEMATCHER_STARTUP_TIMEOUT_SECONDS}s) aguardando "
            f"frontend em {self._frontend_url}. Log:\n{tail}"
        )

    async def ensure_backend_running(self) -> bool:
        """Garante que o Resume-Matcher esteja acessível; retorna ``True`` se iniciou processo."""
        if await self.is_healthy():
            return False

        backend_dir = self._settings.RESUMEMATCHER_BACKEND_DIR
        if not backend_dir.exists():
            raise ResumeMatcherError(
                f"RESUMEMATCHER_URL ({self._base_url}) inacessível e diretório "
                f"RESUMEMATCHER_BACKEND_DIR não existe: {backend_dir}"
            )

        self._settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
        log_path = self._settings.DATA_DIR / "resumematcher_backend.log"
        logger.info(
            "Resume-Matcher offline; iniciando 'uv run app' em background",
            extra={"cwd": str(backend_dir), "log_path": str(log_path)},
        )

        with log_path.open("ab") as log_fh:
            proc = await asyncio.create_subprocess_exec(
                "uv",
                "run",
                "app",
                cwd=str(backend_dir),
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

        deadline = time.monotonic() + self._settings.RESUMEMATCHER_STARTUP_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if proc.returncode is not None:
                tail = _tail_file(log_path)
                raise ResumeMatcherError(
                    f"'uv run app' encerrou prematuramente (code={proc.returncode}). Log:\n{tail}"
                )
            if await self.is_healthy():
                logger.info("Resume-Matcher online após healthcheck", extra={"pid": proc.pid})
                return True
            await asyncio.sleep(1.0)

        tail = _tail_file(log_path)
        raise ResumeMatcherError(
            f"timeout ({self._settings.RESUMEMATCHER_STARTUP_TIMEOUT_SECONDS}s) aguardando "
            f"healthcheck em {self._base_url}/api/v1/health. Log:\n{tail}"
        )

    async def ensure_llm_configured(self) -> None:
        """Configura OpenRouter, ``RESUMEMATCHER_MODEL``, features e prompt no Resume-Matcher."""
        status = await self._request_json("GET", "/api/v1/status")
        if status.get("agent_mode"):
            return

        desired_model = (
            (self._settings.RESUMEMATCHER_MODEL or "").strip()
            or self._settings.TRIAGE_MODEL
        )
        if not status.get("llm_configured"):
            logger.info(
                "configurando provedor OpenRouter no Resume-Matcher",
                extra={"model": desired_model},
            )
            await self._request_json(
                "POST",
                "/api/v1/config/api-keys",
                json={"openrouter": self._settings.OPENROUTER_API_KEY.get_secret_value()},
            )
            await self._request_json(
                "PUT",
                "/api/v1/config/llm-api-key",
                json={"provider": "openrouter", "model": desired_model},
            )
            await self._sync_feature_flags()
            await self._sync_prompt_config()
            return

        explicit_model = (self._settings.RESUMEMATCHER_MODEL or "").strip()
        if explicit_model:
            await self._sync_llm_model(explicit_model)
        await self._sync_feature_flags()
        await self._sync_prompt_config()

    async def _sync_llm_model(self, explicit_model: str) -> None:
        try:
            resp = await self._http.get("/api/v1/config/llm-api-key", timeout=5.0)
        except httpx.HTTPError:
            return
        if resp.status_code != 200:
            return
        try:
            current = resp.json()
        except ValueError:
            return
        if not isinstance(current, dict):
            return

        current_provider = str(current.get("provider") or "").strip().lower()
        current_model = str(current.get("model") or "").strip()
        if current_provider == "openrouter" and current_model == explicit_model:
            return

        logger.info(
            "atualizando modelo LLM do Resume-Matcher",
            extra={
                "previous_provider": current_provider,
                "previous_model": current_model,
                "new_model": explicit_model,
            },
        )
        if current_provider != "openrouter":
            await self._request_json(
                "POST",
                "/api/v1/config/api-keys",
                json={"openrouter": self._settings.OPENROUTER_API_KEY.get_secret_value()},
            )
        await self._request_json(
            "PUT",
            "/api/v1/config/llm-api-key",
            json={"provider": "openrouter", "model": explicit_model},
        )

    async def _sync_feature_flags(self) -> None:
        desired = self._settings.RESUMEMATCHER_ENABLE_INTERVIEW_PREP
        try:
            resp = await self._http.get("/api/v1/config/features", timeout=5.0)
        except httpx.HTTPError:
            return
        if resp.status_code != 200:
            return
        try:
            current = resp.json()
        except ValueError:
            return
        if not isinstance(current, dict):
            return
        if bool(current.get("enable_interview_prep")) == desired:
            return

        logger.info(
            "atualizando feature flags do Resume-Matcher",
            extra={"enable_interview_prep": desired},
        )
        await self._request_json(
            "PUT",
            "/api/v1/config/features",
            json={"enable_interview_prep": desired},
        )

    async def _sync_prompt_config(self) -> None:
        desired = self._settings.RESUMEMATCHER_PROMPT_ID
        try:
            resp = await self._http.get("/api/v1/config/prompts", timeout=5.0)
        except httpx.HTTPError:
            return
        if resp.status_code != 200:
            return
        try:
            current = resp.json()
        except ValueError:
            return
        if not isinstance(current, dict):
            return
        if str(current.get("default_prompt_id") or "").strip() == desired:
            return

        logger.info(
            "atualizando prompt padrão do Resume-Matcher",
            extra={
                "previous_prompt_id": current.get("default_prompt_id"),
                "default_prompt_id": desired,
            },
        )
        await self._request_json(
            "PUT",
            "/api/v1/config/prompts",
            json={"default_prompt_id": desired},
        )

    async def _sync_content_language(self, lang: Literal["pt", "en"]) -> None:
        """Sincroniza ``content_language`` no Resume-Matcher conforme o idioma da vaga (D3)."""
        desired = "en" if str(lang).lower().startswith("en") else "pt"
        if self._synced_content_language == desired:
            return
        try:
            resp = await self._http.get("/api/v1/config/language", timeout=5.0)
        except httpx.HTTPError:
            return
        if resp.status_code != 200:
            return
        try:
            current = resp.json()
        except ValueError:
            return
        if not isinstance(current, dict):
            return
        if str(current.get("content_language") or "").strip().lower() == desired:
            self._synced_content_language = desired
            return

        logger.info(
            "atualizando content_language do Resume-Matcher",
            extra={
                "previous_content_language": current.get("content_language"),
                "content_language": desired,
            },
        )
        await self._request_json(
            "PUT",
            "/api/v1/config/language",
            json={"content_language": desired},
        )
        self._synced_content_language = desired

    # ------------------------------------------------------------------ #
    # Sincronização do currículo base (data/base_cv.md)
    # ------------------------------------------------------------------ #
    async def resolve_master_resume_id(self) -> str:
        """Sincroniza ``data/base_cv.md`` (ou reutiliza por hash) e devolve ``resume_id``."""
        listing = await self._request_json("GET", "/api/v1/resumes/list?include_master=true")
        resumes: list[dict[str, Any]] = listing.get("data") or []
        masters = [r for r in resumes if r.get("is_master")]

        base_cv_path = self._settings.BASE_CV_PATH
        md_content = (
            strip_markdown_comments(base_cv_path.read_text(encoding="utf-8"))
            if base_cv_path.exists()
            else ""
        )

        if not md_content:
            ready_masters = [m for m in masters if m.get("processing_status") == "ready"]
            ready_by_id = {
                str(m["resume_id"]): m for m in ready_masters if m.get("resume_id")
            }
            for rid, master in ready_by_id.items():
                ts = master.get("template_settings")
                self._master_template_settings_by_id[rid] = ts if isinstance(ts, dict) else None

            configured_pt = (self._settings.RESUMEMATCHER_MASTER_RESUME_ID_PT or "").strip()
            pt_master = ready_by_id.get(configured_pt) if configured_pt else None
            if configured_pt and pt_master is None and ready_masters:
                logger.warning(
                    "RESUMEMATCHER_MASTER_RESUME_ID_PT não encontrado nos masters prontos; usando fallback",
                    extra={"configured_id": configured_pt},
                )
            if pt_master is None:
                pt_master = next(
                    (m for m in ready_masters if m.get("is_default_master")),
                    ready_masters[0] if ready_masters else None,
                )

            configured_en = (self._settings.RESUMEMATCHER_MASTER_RESUME_ID_EN or "").strip()
            en_master = ready_by_id.get(configured_en) if configured_en else None
            if configured_en and en_master is None and ready_masters:
                logger.warning(
                    "RESUMEMATCHER_MASTER_RESUME_ID_EN não encontrado nos masters prontos; tentando autodetecção",
                    extra={"configured_id": configured_en},
                )
            if en_master is None:
                en_candidates = [
                    m
                    for m in ready_masters
                    if re.search(
                        r"(^en[_-]|[_-]en\b)",
                        f"{m.get('title') or ''} {m.get('filename') or ''}",
                        re.IGNORECASE,
                    )
                ]
                if en_candidates:
                    en_candidates.sort(key=lambda m: str(m.get("updated_at") or ""), reverse=True)
                    en_master = en_candidates[0]

            if pt_master:
                pt_id = str(pt_master["resume_id"])
                self._master_resume_ids["pt"] = pt_id
                self._master_template_settings = self._master_template_settings_by_id.get(pt_id)
                if en_master:
                    en_id = str(en_master["resume_id"])
                    self._master_resume_ids["en"] = en_id
                logger.info(
                    "data/base_cv.md vazio/template; reutilizando Master Resume do Resume-Matcher",
                    extra={
                        "resume_id": pt_id,
                        "title": pt_master.get("title"),
                        "en_resume_id": self._master_resume_ids.get("en"),
                    },
                )
                return pt_id
            raise ResumeMatcherError(
                f"Currículo base vazio em {base_cv_path} e nenhum Master Resume pronto no "
                "Resume-Matcher. Preencha data/base_cv.md antes de rodar build-cv."
            )

        sha12 = hashlib.sha256(md_content.encode("utf-8")).hexdigest()[:12]
        target_filename = f"base_cv_{sha12}.docx"

        for master in masters:
            if (
                master.get("filename") == target_filename
                and master.get("processing_status") == "ready"
            ):
                ts = master.get("template_settings")
                self._master_template_settings = ts if isinstance(ts, dict) else None
                logger.debug(
                    "Master Resume base_cv já sincronizado",
                    extra={"resume_id": master["resume_id"], "cv_filename": target_filename},
                )
                return str(master["resume_id"])

        # Resume-Matcher impõe limite de 5 master resumes: remove apenas base_cv_* antigos.
        if len(masters) >= 5:
            managed_old = [
                m for m in masters if str(m.get("filename") or "").startswith("base_cv_")
            ]
            managed_old.sort(key=lambda m: str(m.get("updated_at") or ""))
            while len(masters) >= 5 and managed_old:
                victim = managed_old.pop(0)
                await self._request_json("DELETE", f"/api/v1/resumes/{victim['resume_id']}")
                masters.remove(victim)

        docx_bytes = markdown_to_docx_bytes(md_content)
        uploaded = await self._request_json(
            "POST",
            "/api/v1/resumes/upload",
            files={"file": (target_filename, docx_bytes, _DOCX_MIME)},
        )
        resume_id = str(uploaded["resume_id"])
        if uploaded.get("processing_status") != "ready":
            retried = await self._request_json(
                "POST", f"/api/v1/resumes/{resume_id}/retry-processing"
            )
            if retried.get("processing_status") != "ready":
                raise ResumeMatcherError(
                    f"Resume-Matcher falhou ao estruturar {target_filename} "
                    f"(status={retried.get('processing_status')})"
                )

        logger.info(
            "data/base_cv.md enviado e estruturado no Resume-Matcher",
            extra={"resume_id": resume_id, "cv_filename": target_filename},
        )
        return resume_id

    # ------------------------------------------------------------------ #
    # Adaptação + exportação PDF por vaga
    # ------------------------------------------------------------------ #
    async def build_tailored_pdf(
        self,
        job: JobPosting,
        *,
        master_resume_id: str,
        lang: str | None = None,
    ) -> tuple[Path, bool]:
        """Adapta o CV para ``job`` e salva em ``data/resumes/<job.id>.pdf``.

        Retorna ``(pdf_path, used_backend_pdf_endpoint)``.
        """
        result = await self.build_tailored_resume(
            job, master_resume_id=master_resume_id, lang=lang
        )
        return result.pdf_path, result.used_backend_pdf

    async def build_tailored_resume(
        self,
        job: JobPosting,
        *,
        master_resume_id: str,
        lang: str | None = None,
        repository: JobRepository | None = None,
    ) -> TailoredBuildResult:
        """Adapta o CV, ajusta headline se seguro, captura ATS e exporta o PDF."""
        if not job.raw_jd or not job.raw_jd.strip():
            raise ResumeMatcherError("vaga sem raw_jd para enviar ao Resume-Matcher")

        effective_lang = (
            "en"
            if (lang or detect_job_language(job.title, job.raw_jd)).lower().startswith("en")
            else "pt"
        )

        usage_start_offset = self._usage_log_offset()
        usage_collected = False
        captured_usage: list[dict[str, Any]] = []
        try:
            jd_payload = clean_jd_for_tailoring(job.raw_jd, max_chars=_MAX_RM_JOB_CHARS)
            job_upload = await self._request_json(
                "POST",
                "/api/v1/jobs/upload",
                json={"job_descriptions": [jd_payload], "resume_id": master_resume_id},
            )
            rm_job_ids = job_upload.get("job_id") or []
            if not rm_job_ids:
                raise ResumeMatcherError("resposta de /api/v1/jobs/upload sem job_id")
            rm_job_id = str(rm_job_ids[0])

            await self._sync_content_language(effective_lang)

            prompt_id = self._settings.RESUMEMATCHER_PROMPT_ID
            improve_payload: dict[str, Any] = {
                "resume_id": master_resume_id,
                "job_id": rm_job_id,
                "prompt_id": prompt_id,
            }
            profile = self._get_profile()
            if profile is not None and profile.strict_constraints.never_claim_skills:
                improve_payload["forbidden_skills"] = list(
                    profile.strict_constraints.never_claim_skills
                )
            improved = await self._request_json(
                "POST",
                "/api/v1/resumes/improve",
                json=improve_payload,
            )
            data = improved.get("data") or {}
            tailored_resume_id = data.get("resume_id")
            resume_preview = data.get("resume_preview")
            markdown_improved = data.get("markdownImproved")
            raw_ats: Any = data.get("ats_score")

            template_settings = self._master_template_settings_by_id.get(
                master_resume_id, self._master_template_settings
            )
            stored_resume: dict[str, Any] | None = None
            if tailored_resume_id:
                fetched = await self._try_fetch_resume(str(tailored_resume_id))
                if fetched is not None:
                    if isinstance(fetched.get("template_settings"), dict):
                        template_settings = fetched["template_settings"]
                    if isinstance(fetched.get("processed_resume"), dict):
                        stored_resume = fetched["processed_resume"]

            extracted_role: str | None = None
            headline_guards = self._headline_guard_kwargs()
            if not sanitize_headline_title(
                job.title,
                company=job.company,
                exclude_patterns=self._settings.TITLE_EXCLUDE_PATTERNS,
                **headline_guards,
            ):
                extracted_role = await self._try_fetch_job_role(rm_job_id)
            headline_applied = await self._try_update_headline(
                tailored_resume_id=str(tailored_resume_id) if tailored_resume_id else None,
                resume_payload=stored_resume if stored_resume is not None else resume_preview,
                resume_preview=resume_preview,
                extracted_role=extracted_role,
                fallback_title=job.title,
                company=job.company,
            )

            if tailored_resume_id and (headline_applied is not None or raw_ats is None):
                recalculated = await self._try_recalculate_ats_score(str(tailored_resume_id))
                if recalculated is not None:
                    raw_ats = recalculated

            ats_score, ats_details = _extract_ats_summary(
                raw_ats,
                tailored_resume_id=str(tailored_resume_id) if tailored_resume_id else None,
                headline_applied=headline_applied,
            )

            self._settings.RESUMES_DIR.mkdir(parents=True, exist_ok=True)
            existing_owners = (
                repository.get_pdf_path_owners() if repository is not None else None
            )
            pdf_filename = build_resume_pdf_filename(
                job,
                profile,
                resumes_dir=self._settings.RESUMES_DIR,
                existing_pdf_owners=existing_owners,
            )
            pdf_path = self._settings.RESUMES_DIR / pdf_filename

            pdf_bytes: bytes | None = None
            used_backend_pdf = False
            if tailored_resume_id:
                pdf_bytes = await self._try_backend_pdf_export(
                    str(tailored_resume_id),
                    template_settings=template_settings,
                    lang=effective_lang,
                )
                used_backend_pdf = pdf_bytes is not None

            if pdf_bytes is None:
                html_doc = self._build_fallback_html(
                    resume_preview, markdown_improved, lang=effective_lang
                )
                pdf_bytes = await self._render_html_to_pdf_bytes(html_doc)

            _write_and_validate_pdf(pdf_path, pdf_bytes)
            _cleanup_obsolete_pdf(
                job.pdf_path,
                pdf_path,
                self._settings.RESUMES_DIR,
                repository=repository,
                current_job_id=job.id,
            )
            captured_usage = self._collect_and_record_proxy_usage(
                job_id=job.id,
                start_offset=usage_start_offset,
                repository=repository,
            )
            usage_collected = True
        finally:
            if not usage_collected:
                self._collect_and_record_proxy_usage(
                    job_id=job.id,
                    start_offset=usage_start_offset,
                    repository=repository,
                )

        logger.debug(
            "Resume-Matcher CV gerado",
            extra={
                "job_id": job.id,
                "rm_job_id": rm_job_id,
                "tailored_resume_id": tailored_resume_id,
                "prompt_id": prompt_id,
                "headline_applied": headline_applied,
                "ats_score": ats_score,
                "used_backend_pdf": used_backend_pdf,
                "ats_details": ats_details,
                "pdf_path": str(pdf_path),
            },
        )
        return TailoredBuildResult(
            pdf_path=pdf_path,
            used_backend_pdf=used_backend_pdf,
            tailored_resume_id=str(tailored_resume_id) if tailored_resume_id else None,
            headline_applied=headline_applied,
            ats_score=ats_score,
            ats_details=ats_details,
            llm_usage=captured_usage,
        )

    async def reexport_job_pdf(
        self,
        job: JobPosting,
        *,
        repository: JobRepository | None = None,
        allow_local_fallback: bool = False,
    ) -> dict[str, Any]:
        """Re-exporta o PDF de um currículo já adaptado no Resume-Matcher (sem custo LLM).

        Usa o ``tailored_resume_id`` persistido em ``job.ats_details`` para baixar
        novamente o PDF oficial pelo endpoint ``/api/v1/resumes/{id}/pdf`` do
        Resume-Matcher e sobrescrever ``data/resumes/<job.id>.pdf``.
        """
        ats_details = job.ats_details if isinstance(job.ats_details, dict) else {}
        tailored_resume_id = str(ats_details.get("tailored_resume_id") or "").strip()
        if not tailored_resume_id:
            raise ValueError(
                "Esta vaga não possui tailored_resume_id vinculado no Resume-Matcher; "
                "execute build-cv primeiro."
            )

        await self.ensure_backend_running()
        if self._settings.RESUMEMATCHER_AUTOSTART_FRONTEND:
            await self.ensure_frontend_running()

        effective_lang = (
            "en"
            if detect_job_language(job.title, job.raw_jd).lower().startswith("en")
            else "pt"
        )
        fetched = await self._try_fetch_resume(tailored_resume_id)
        if fetched is None:
            raise ResumeMatcherError(
                f"Currículo adaptado '{tailored_resume_id}' não encontrado no Resume-Matcher."
            )

        template_settings = (
            fetched.get("template_settings")
            if isinstance(fetched.get("template_settings"), dict)
            else self._master_template_settings
        )
        pdf_bytes = await self._try_backend_pdf_export(
            tailored_resume_id,
            template_settings=template_settings,
            lang=effective_lang,
        )
        used_backend_pdf = pdf_bytes is not None

        if pdf_bytes is None:
            if not allow_local_fallback:
                raise ResumeMatcherError(
                    "O Resume-Matcher não conseguiu exportar o PDF oficial "
                    "(verifique se o Resume-Matcher Frontend está saudável na porta configurada)."
                )
            processed = fetched.get("processed_resume")
            raw_content = fetched.get("content")
            html_doc = self._build_fallback_html(
                processed if isinstance(processed, dict) else None,
                raw_content if isinstance(raw_content, str) else None,
                lang=effective_lang,
            )
            pdf_bytes = await self._render_html_to_pdf_bytes(html_doc)

        self._settings.RESUMES_DIR.mkdir(parents=True, exist_ok=True)
        existing_owners = (
            repository.get_pdf_path_owners() if repository is not None else None
        )
        pdf_filename = build_resume_pdf_filename(
            job,
            self._get_profile(),
            resumes_dir=self._settings.RESUMES_DIR,
            existing_pdf_owners=existing_owners,
        )
        pdf_path = self._settings.RESUMES_DIR / pdf_filename
        _write_and_validate_pdf(pdf_path, pdf_bytes)

        updated_at: str | None = None
        if repository is not None:
            repository.update_status(
                job.id,
                job.status,
                pdf_path=pdf_path,
            )
            refreshed = repository.get_job(job.id)
            if refreshed is not None and refreshed.updated_at is not None:
                updated_at = refreshed.updated_at.isoformat()

        _cleanup_obsolete_pdf(
            job.pdf_path,
            pdf_path,
            self._settings.RESUMES_DIR,
            repository=repository,
            current_job_id=job.id,
        )

        return {
            "ok": True,
            "job_id": job.id,
            "tailored_resume_id": tailored_resume_id,
            "pdf_path": str(pdf_path),
            "bytes": pdf_path.stat().st_size,
            "used_backend_pdf": used_backend_pdf,
            "updated_at": updated_at,
        }

    async def _try_fetch_resume(self, resume_id: str) -> dict[str, Any] | None:
        try:
            resp = await self._http.get("/api/v1/resumes", params={"resume_id": resume_id}, timeout=10.0)
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            return None
        try:
            payload = resp.json()
        except ValueError:
            return None
        data = payload.get("data") if isinstance(payload, dict) else None
        return data if isinstance(data, dict) else None

    async def _try_fetch_job_role(self, rm_job_id: str) -> str | None:
        try:
            resp = await self._http.get(f"/api/v1/jobs/{rm_job_id}", timeout=10.0)
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            return None
        try:
            payload = resp.json()
        except ValueError:
            return None
        if not isinstance(payload, dict):
            return None
        keywords = payload.get("job_keywords")
        if isinstance(keywords, dict) and isinstance(keywords.get("role"), str):
            role = keywords["role"].strip()
            if role:
                return role
        raw_role = payload.get("role")
        return raw_role.strip() if isinstance(raw_role, str) and raw_role.strip() else None

    async def _try_update_headline(
        self,
        *,
        tailored_resume_id: str | None,
        resume_payload: Any,
        resume_preview: Any,
        extracted_role: str | None,
        fallback_title: str | None,
        company: str | None = None,
    ) -> str | None:
        if not tailored_resume_id or not isinstance(resume_payload, dict):
            return None

        target_headline: str | None = None
        headline_guards = self._headline_guard_kwargs()
        for candidate in (fallback_title, extracted_role):
            cleaned = sanitize_headline_title(
                candidate,
                company=company,
                exclude_patterns=self._settings.TITLE_EXCLUDE_PATTERNS,
                **headline_guards,
            )
            if cleaned:
                target_headline = cleaned
                break
        if not target_headline:
            return None

        personal_info = resume_payload.get("personalInfo")
        if not isinstance(personal_info, dict):
            return None
        current_title = str(personal_info.get("title") or "").strip()
        if current_title.casefold() == target_headline.casefold():
            return current_title

        patched_payload = copy.deepcopy(resume_payload)
        patched_payload["personalInfo"]["title"] = target_headline

        try:
            resp = await self._http.patch(
                f"/api/v1/resumes/{tailored_resume_id}",
                json=patched_payload,
                timeout=15.0,
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "falha ao atualizar headline via PATCH no Resume-Matcher",
                extra={"tailored_resume_id": tailored_resume_id, "error": str(exc)},
            )
            return None

        if resp.status_code != 200:
            logger.warning(
                "PATCH /api/v1/resumes/{id} retornou status inesperado ao ajustar headline",
                extra={"tailored_resume_id": tailored_resume_id, "status_code": resp.status_code},
            )
            return None

        if isinstance(resume_preview, dict):
            preview_info = resume_preview.setdefault("personalInfo", {})
            if isinstance(preview_info, dict):
                preview_info["title"] = target_headline
        return target_headline

    async def _try_recalculate_ats_score(self, tailored_resume_id: str) -> dict[str, Any] | None:
        try:
            resp = await self._http.post(
                f"/api/v1/resumes/{tailored_resume_id}/ats-score",
                timeout=15.0,
            )
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            return None
        try:
            payload = resp.json()
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None

    async def _try_backend_pdf_export(
        self,
        tailored_resume_id: str,
        *,
        template_settings: dict[str, Any] | None = None,
        lang: str = "pt",
    ) -> bytes | None:
        """Tenta baixar ``GET /api/v1/resumes/{id}/pdf``.

        Retorna ``None`` se o endpoint responder 503/404 (ex.: frontend Next.js não iniciado).
        """
        params = build_pdf_query_params(template_settings, lang=lang)
        try:
            resp = await self._http.get(
                f"/api/v1/resumes/{tailored_resume_id}/pdf",
                params=params,
                timeout=90.0,
            )
        except httpx.HTTPError as exc:
            logger.info(
                "exportação PDF via backend indisponível; usando renderizador local",
                extra={"tailored_resume_id": tailored_resume_id, "reason": str(exc)},
            )
            return None

        if resp.status_code == 200 and resp.content.startswith(b"%PDF-"):
            return resp.content

        logger.info(
            "endpoint /pdf retornou status não-200 (provável frontend Next.js desligado); "
            "renderizando HTML/PDF localmente",
            extra={"tailored_resume_id": tailored_resume_id, "status_code": resp.status_code},
        )
        return None

    @staticmethod
    def _build_fallback_html(
        resume_preview: Any,
        markdown_improved: Any,
        *,
        lang: str = "pt",
    ) -> str:
        if isinstance(resume_preview, dict) and resume_preview:
            return render_resume_data_to_html(resume_preview, lang=lang)
        if isinstance(markdown_improved, str) and markdown_improved.strip():
            # markdownImproved em versões atuais do Resume-Matcher é JSON serializado.
            try:
                parsed = json.loads(markdown_improved)
                if isinstance(parsed, dict):
                    return render_resume_data_to_html(parsed, lang=lang)
            except json.JSONDecodeError:
                pass
            return render_markdown_to_html(markdown_improved)
        raise ResumeMatcherError(
            "Resume-Matcher não retornou PDF nem payload estruturado/Markdown para renderização"
        )

    async def _render_html_to_pdf_bytes(self, html_doc: str) -> bytes:
        browser = await self._get_pdf_browser()
        page = await browser.new_page()
        try:
            await page.set_content(html_doc, wait_until="load", timeout=30_000)
            return await page.pdf(
                format="A4",
                print_background=True,
                margin={"top": "12mm", "right": "14mm", "bottom": "12mm", "left": "14mm"},
            )
        finally:
            await page.close()

    async def _get_pdf_browser(self) -> Browser:
        if self._pdf_browser is not None and self._pdf_browser.is_connected():
            return self._pdf_browser
        if self._playwright is None:
            self._playwright = await async_playwright().start()
        exec_path = self._settings.CHROMIUM_EXECUTABLE_PATH
        executable = str(exec_path) if exec_path and exec_path.exists() else None
        self._pdf_browser = await self._playwright.chromium.launch(
            executable_path=executable,
            headless=True,
        )
        return self._pdf_browser

    # ------------------------------------------------------------------ #
    # HTTP helper com retry para DatabaseBusyError (503)
    # ------------------------------------------------------------------ #
    async def _request_json(
        self,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        for attempt in range(1, 4):
            try:
                resp = await self._http.request(method, path, **kwargs)
            except httpx.HTTPError as exc:
                if attempt < 3:
                    await asyncio.sleep(1.0 * attempt)
                    continue
                raise ResumeMatcherError(f"erro HTTP em {method} {path}: {exc}") from exc

            if resp.status_code == 503 and attempt < 3 and "busy" in resp.text.lower():
                retry_after = float(resp.headers.get("Retry-After", "1"))
                await asyncio.sleep(min(retry_after, 5.0))
                continue

            if resp.status_code >= 400:
                raise ResumeMatcherError(
                    f"{method} {path} falhou com HTTP {resp.status_code}: {resp.text[:400]}"
                )

            data = resp.json()
            if not isinstance(data, dict):
                raise ResumeMatcherError(f"resposta inesperada em {method} {path}: {type(data)}")
            return data

        raise ResumeMatcherError(f"excedeu tentativas em {method} {path}")

    # ------------------------------------------------------------------ #
    # Execução em lote sobre vagas TRIAGED_IN
    # ------------------------------------------------------------------ #
    async def run(
        self,
        repository: JobRepository,
        *,
        max_jobs: int | None = None,
        job_id: str | None = None,
    ) -> ResumeBuildReport:
        started = time.perf_counter()
        report = ResumeBuildReport()
        if job_id is not None:
            job = repository.get_job(job_id)
            if job is None:
                raise ValueError(f"Vaga não encontrada para build-cv: {job_id!r}")
            if not (job.raw_jd or "").strip():
                raise ValueError(
                    f"Vaga {job_id!r} não possui descrição (raw_jd) para gerar currículo."
                )
            jobs = [job]
        else:
            jobs = repository.list_by_status(JobStatus.TRIAGED_IN, limit=max_jobs)
        report.jobs_pending = len(jobs)
        if not jobs:
            logger.info("nenhuma vaga TRIAGED_IN pendente de geração de CV")
            return report

        report.proxy_spawned = await self.ensure_proxy_running()
        report.backend_spawned = await self.ensure_backend_running()
        report.frontend_spawned = await self.ensure_frontend_running()
        await self.ensure_llm_configured()
        master_resume_id = await self.resolve_master_resume_id()

        existing_processed = repository.list_by_status(
            JobStatus.CV_READY,
            JobStatus.HITL_PENDING,
            JobStatus.APPLIED,
        )
        seen_title_company: set[tuple[str, str]] = set()
        for existing_job in existing_processed:
            if job_id is not None and existing_job.id == job_id:
                continue
            t_key = _norm_company_key(
                sanitize_headline_title(
                    existing_job.title,
                    company=existing_job.company,
                    exclude_patterns=(),
                )
                or existing_job.title
            )
            c_key = _norm_company_key(existing_job.company)
            if t_key and c_key:
                seen_title_company.add((t_key, c_key))

        for job in jobs:
            t_key = _norm_company_key(
                sanitize_headline_title(
                    job.title,
                    company=job.company,
                    exclude_patterns=(),
                )
                or job.title
            )
            c_key = _norm_company_key(job.company)
            if t_key and c_key and (t_key, c_key) in seen_title_company:
                report.jobs_skipped_duplicate += 1
                repository.update_status(
                    job.id,
                    JobStatus.TRIAGED_OUT,
                    error=f"duplicate_build_cv: vaga equivalente já possui CV/candidatura ({job.title} | {job.company})"[:500],
                )
                logger.info(
                    "build-cv pulado: vaga duplicada por título+empresa",
                    extra={
                        "job_id": job.id,
                        "title": job.title,
                        "company": job.company,
                    },
                )
                continue

            if getattr(self._settings, "BUILD_CV_PRECHECK_EXPIRED", True):
                expired_reason = await _precheck_job_expired(job)
                if expired_reason is not None:
                    report.jobs_skipped_expired += 1
                    repository.update_status(
                        job.id,
                        JobStatus.EXPIRED,
                        error=f"precheck_build_cv: {expired_reason}"[:500],
                    )
                    logger.info(
                        "build-cv pulado: vaga já expirada",
                        extra={
                            "job_id": job.id,
                            "title": job.title,
                            "company": job.company,
                            "reason": expired_reason,
                        },
                    )
                    continue

            job_lang = detect_job_language(job.title, job.raw_jd)
            selected_master_id = self._master_resume_ids.get(job_lang, master_resume_id)
            try:
                res = await self.build_tailored_resume(
                    job,
                    master_resume_id=selected_master_id,
                    lang=job_lang,
                    repository=repository,
                )
            except Exception as exc:
                report.jobs_failed += 1
                repository.update_status(
                    job.id, JobStatus.ERROR, error=f"build-cv: {exc}"[:500]
                )
                logger.error(
                    "falha ao gerar CV adaptado",
                    extra={
                        "job_id": job.id,
                        "title": job.title,
                        "company": job.company,
                        "error": str(exc)[:300],
                    },
                )
                continue

            repository.update_status(
                job.id,
                JobStatus.CV_READY,
                pdf_path=res.pdf_path,
                ats_score=res.ats_score,
                ats_details=res.ats_details,
            )
            if t_key and c_key:
                seen_title_company.add((t_key, c_key))
            report.cvs_built += 1
            if res.used_backend_pdf:
                report.exported_via_backend_pdf += 1
            else:
                report.rendered_locally_pdf += 1

            sub_scores = (res.ats_details or {}).get("sub_scores") or {}
            missing_kw = (res.ats_details or {}).get("missing_keywords") or []
            recommendations = (res.ats_details or {}).get("recommendations") or []
            if res.ats_score is not None:
                report.ats_scores.append(
                    {
                        "job_id": job.id,
                        "title": job.title,
                        "headline_applied": res.headline_applied,
                        "ats_score": res.ats_score,
                        "sub_scores": sub_scores,
                        "missing_keywords": missing_kw,
                        "recommendations": recommendations,
                    }
                )

            logger.info(
                "CV adaptado gerado com sucesso",
                extra={
                    "job_id": job.id,
                    "title": job.title,
                    "company": job.company,
                    "headline_applied": res.headline_applied,
                    "ats_score": res.ats_score,
                    "ats_sub_scores": sub_scores,
                    "ats_missing_keywords": missing_kw,
                    "ats_recommendations": recommendations,
                    "pdf_path": str(res.pdf_path),
                    "bytes": res.pdf_path.stat().st_size,
                    "renderer": "backend" if res.used_backend_pdf else "local_playwright",
                },
            )

        report.duration_s = round(time.perf_counter() - started, 3)
        return report


def _write_and_validate_pdf(pdf_path: Path, pdf_bytes: bytes) -> None:
    """Grava ``pdf_bytes`` de forma atômica e valida existência, tamanho > 0 e header PDF."""
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF-"):
        raise ResumeMatcherError("conteúdo gerado não é um arquivo PDF válido (%PDF- ausente)")

    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = pdf_path.with_suffix(".pdf.tmp")
    tmp_path.write_bytes(pdf_bytes)
    tmp_path.replace(pdf_path)

    if not pdf_path.exists() or pdf_path.stat().st_size <= 0:
        raise ResumeMatcherError(f"validação do PDF falhou (arquivo vazio ou ausente): {pdf_path}")


def _tail_file(path: Path, max_bytes: int = 2048) -> str:
    if not path.exists():
        return "<sem log>"
    data = path.read_bytes()
    return data[-max_bytes:].decode("utf-8", errors="replace").strip()


async def build_resumes_for_triaged_jobs(
    *,
    settings: Settings,
    repository: JobRepository,
    profile: CandidateProfile | None = None,
    max_jobs: int | None = None,
    job_id: str | None = None,
) -> ResumeBuildReport:
    """Entry-point funcional da geração de currículos (motor nativo FUT-1)."""
    from src.resume.engine.service import NativeResumeEngine

    engine = NativeResumeEngine(settings, profile=profile)
    try:
        return await engine.run(repository, max_jobs=max_jobs, job_id=job_id)
    finally:
        await engine.aclose()
