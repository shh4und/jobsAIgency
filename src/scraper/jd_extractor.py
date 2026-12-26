"""Extração de descrições de vagas (``raw_jd``, ``title``, ``company``) com Playwright.

Usa o perfil persistente autenticado do Chromium (``CHROMIUM_USER_DATA_DIR``) com
flags anti-automação e delays aleatórios entre páginas (3s–8s por padrão).

Regras de transição de status:
- Desafio transitório Cloudflare (``"um momento"``, ``"just a moment"``,
  ``"attention required"``) -> espera ativa de até 12s (polling a cada 1.5s).
- Bloqueio persistente de login / authwall / CAPTCHA -> ``AuthBlockError``
  (log ``CRITICAL`` e aborta o lote SEM alterar o status ``NEW`` da vaga).
- Vaga encerrada / indisponível -> ``EXPIRED``.
- Título casando com ``TITLE_EXCLUDE_PATTERNS`` (sênior, estágio, suporte...) ->
  salva dados extraídos e marca diretamente ``TRIAGED_OUT`` (pula LLM).
- Caso contrário -> salva ``raw_jd``, ``title`` e ``company`` e marca ``JD_FETCHED``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import time
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from playwright.async_api import (
    BrowserContext,
    Page,
    async_playwright,
)
from playwright.async_api import (
    Error as PlaywrightError,
)
from playwright.async_api import (
    TimeoutError as PlaywrightTimeoutError,
)

from src.config import (
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
    match_excluded_title,
    matches_included_title,
    utcnow,
)
from src.db import JobRepository
from src.logging_utils import save_session_artifact

logger = logging.getLogger(__name__)

_MIN_JD_CHARS = 80
DEFAULT_CHALLENGE_TIMEOUT_SECONDS = 12.0
DEFAULT_CHALLENGE_POLL_INTERVAL_SECONDS = 1.5

# Títulos transitórios do Cloudflare Turnstile / JS Challenge que podem resolver sozinhos.
_CLOUDFLARE_TRANSIENT_TITLES: tuple[str, ...] = (
    "um momento",
    "just a moment",
    "attention required",
    "verificação adicional necessária",
    "verificacao adicional necessaria",
)

# Caminhos de URL final que indicam redirecionamento definitivo para login/checkpoint.
_HARD_AUTH_REDIRECT_PATH_RE = re.compile(
    r"(?:"
    r"^/(?:uas/)?login(?:/|$)"
    r"|^/authwall(?:/|$)"
    r"|^/checkpoint(?:/|$)"
    r"|^/challenge(?:/|$)"
    r"|^/securitycheck(?:/|$)"
    r"|/captcha(?:/|$)"
    r"|^/signin(?:/|$)"
    r")",
    re.IGNORECASE,
)

_AUTH_BLOCK_PATH_RE = re.compile(
    r"(?:"
    r"^/(?:uas/)?login(?:/|$)"
    r"|^/authwall(?:/|$)"
    r"|^/checkpoint(?:/|$)"
    r"|^/challenge(?:/|$)"
    r"|^/securitycheck(?:/|$)"
    r"|^/cdn-cgi/challenge"
    r"|/captcha(?:/|$)"
    r"|^/signin(?:/|$)"
    r")",
    re.IGNORECASE,
)

_AUTH_BLOCK_TITLES: tuple[str, ...] = (
    *_CLOUDFLARE_TRANSIENT_TITLES,
    "verify you are human",
    "confirme que você é humano",
    "security verification",
    "verificação de segurança",
    "help us protect glassdoor",
    "ajude-nos a proteger o glassdoor",
    "additional verification required",
    "acesso negado",
)

_AUTH_BLOCK_TEXT_MARKERS: tuple[str, ...] = (
    "verify you are human",
    "confirme que você é humano",
    "complete the security check",
    "help us protect glassdoor",
    "ajude-nos a proteger o glassdoor",
    "unusual activity from your network",
    "let's do a quick security check",
    "faça uma verificação rápida de segurança",
    "verificação adicional necessária",
    "verificacao adicional necessaria",
    "seu ray id desta solicitação",
    "your ray id for this request",
    "como resolver erros da cloudflare",
    "how to fix cloudflare errors",
    "esperando a resposta de",
    "checking if the site connection is secure",
)

_EXPIRED_PHRASES: tuple[str, ...] = (
    "no longer accepting applications",
    "vaga encerrada",
    "vaga expirada",
    "expired job",
    "esta vaga foi encerrada",
    "oportunidade encerrada",
    "esta vaga não está mais disponível",
    "esta vaga nao esta mais disponivel",
    "não está mais disponível para candidaturas",
    "nao esta mais disponivel para candidaturas",
    "no longer available for applications",
    "esta vaga não aceita mais candidaturas",
    "não aceita mais candidaturas",
    "candidaturas encerradas",
    "inscrições encerradas",
    "processo seletivo encerrado",
    "o anúncio de vaga foi removido",
    "o anuncio de vaga foi removido",
    "this job has expired",
    "this job is no longer available",
    "this position has been filled",
    "job is no longer available",
)

_EXPIRED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"esta\s+vaga.{0,50}?n[aã]o\s+est[aá]\s+mais\s+dispon[ií]vel",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"this\s+job.{0,50}?no\s+longer\s+available",
        re.IGNORECASE | re.DOTALL,
    ),
)

# Seletores de "Ver mais" para expandir descrições colapsadas antes da leitura.
_EXPAND_SELECTORS: tuple[str, ...] = (
    "button.jobs-description__footer-button",
    "button.show-more-less-html__button--more",
    "[data-test='show-more-cta']",
    "button[aria-label*='Ver mais' i]",
    "button[aria-label*='Show more' i]",
    "button[aria-label*='mais detalhes' i]",
)

# Containers específicos onde fica o texto principal da vaga por plataforma/ATS
# (checar antes de JSON-LD; fallbacks amplos como article/main vêm depois).
_SPECIFIC_JD_CONTAINER_SELECTORS: tuple[str, ...] = (
    "#job-details",
    ".jobs-description__content",
    ".jobs-box__html-content",
    ".show-more-less-html__markup",
    ".description__text",
    "[data-testid='expandable-text-box']",
    "[data-test='jobDescriptionContent']",
    "[class*='JobDetails_jobDescription']",
    "#JobDescriptionContainer",
    "#jobDescriptionText",
    "[data-testid='job-description']",
)

_BROAD_JD_CONTAINER_SELECTORS: tuple[str, ...] = (
    "article",
    "main",
    "[role='main']",
)

# Compatibilidade: união dos containers em ordem de especificidade.
_JD_CONTAINER_SELECTORS: tuple[str, ...] = (
    *_SPECIFIC_JD_CONTAINER_SELECTORS,
    *_BROAD_JD_CONTAINER_SELECTORS,
)

# Marcadores bilíngues (PT-BR + EN) usados quando o LinkedIn cai no fallback <main>.
_LINKEDIN_JD_HEADINGS: frozenset[str] = frozenset({"sobre a vaga", "about the job"})
_LINKEDIN_CONTACT_HEADINGS: tuple[str, ...] = (
    "pessoas que você pode contatar",
    "people you can contact",
    "conheça a equipe de contratação",
    "meet the hiring team",
)
_LINKEDIN_POST_JD_MARKERS: tuple[str, ...] = (
    "ative um alerta para vagas semelhantes",
    "set alert for similar jobs",
    "turn on job alerts",
    "faça sua candidatura se destacar",
    "stand out as a top applicant",
    "get a competitive edge",
    "unlock exclusive insights",
    "how your profile matches",
    "contrate um redator de currículos",
    "hire a resume writer",
    "avalie seu currículo",
    "review your resume",
    "estatísticas sobre as candidaturas",
    "applicant insights",
    "applicants for this job",
    "veja como sua candidatura se compara",
    "see how you compare",
    "estatísticas sobre a empresa",
    "company insights",
    "estatísticas exclusivas de pessoas à procura de emprego",
    "exclusive applicant insights",
    "pessoas também visualizaram",
    "people also viewed",
    "mais vagas",
    "more jobs",
    "similar jobs",
    "ver mais vagas como esta",
    "see more jobs like this",
)
_LINKEDIN_HEADER_NOISE_EXACT: frozenset[str] = frozenset(
    {
        "·",
        "...",
        "candidatar-se",
        "candidatar-se no site da empresa",
        "candidatura simplificada",
        "usar a candidatura simplificada para esta vaga",
        "apply",
        "apply now",
        "easy apply",
        "salvar",
        "salva",
        "save",
        "saved",
        "vaga verificada",
        "verified job",
        "respostas gerenciadas fora do linkedin",
        "responses managed off linkedin",
        "avaliando candidaturas",
        "actively reviewing applicants",
        "ainda não há estatísticas de resposta disponíveis",
        "no response insights available yet",
        "use a ia para avaliar a adequação do seu perfil",
        "use ai to assess your fit",
        "exibir detalhes da correspondência",
        "show match details",
        "exibir tudo",
        "show all",
        "exibir mais",
        "exibir menos",
        "ver mais",
        "ver menos",
        "show more",
        "show less",
    }
)
_LINKEDIN_HEADER_NOISE_RE = re.compile(
    r"^(?:"
    r"\d+\s+notificaç(?:ão|ões)"
    r"|\d+\s+notifications?"
    r"|compartilhada\s+há\b"
    r"|anunciada\s+há\b"
    r"|(?:re)?publicada\s+h[aá]\b"
    r"|há\s+\d+\s+(?:minuto|hora|dia|semana|mês|meses|ano)"
    r"|\d+\s+(?:minute|hour|day|week|month|year)s?\s+ago\b"
    r"|(?:re)?posted\s+(?:\d+|on)\b"
    r"|(?:mais de\s+)?\d+\s+(?:pessoas?\s+clicaram|candidaturas?|candidatos?|applicants?)"
    r"|over\s+\d+\s+applicants?"
    r"|be\s+an\s+early\s+applicant"
    r"|seja\s+um\s+dos\s+primeiros\b"
    r"|promovida\s+(?:por|pel[oa])\b"
    r"|promoted\s+by\b"
    r")",
    re.IGNORECASE,
)

_LINKEDIN_TOP_CARD_NOISE_RE = re.compile(
    r"(?:"
    r"\b(?:ex-alun\w*|alumni)\b"
    r"|\bconex(?:ão|ões)\s+trabalha"
    r"|\bconnections?\s+work"
    r"|veja\s+como\s+(?:você|sua\s+candidatura)\s+se\s+compara"
    r"|see\s+how\s+you\s+compare"
    r"|\d+\s+(?:de|of)\s+\d+\s+(?:compet[eê]ncias|skills)"
    r"|corresponde\s+ao\s+seu\s+perfil"
    r"|matches\s+your\s+profile"
    r"|use\s+(?:a\s+)?ia\s+para"
    r"|use\s+ai\s+to"
    r"|clic(?:aram|ou)\s+em\s+candidate-se"
    r"|clicked\s+apply"
    r"|pessoas?\s+da\s+sua\s+rede"
    r"|people\s+in\s+your\s+network"
    r")",
    re.IGNORECASE,
)

_LINKEDIN_TOP_CARD_SELECTORS: tuple[str, ...] = (
    ".job-details-jobs-unified-top-card__primary-description-container",
    ".job-details-jobs-unified-top-card__tertiary-description-container",
    ".job-details-jobs-unified-top-card__job-insight",
    ".job-details-fit-level-preferences",
    ".topcard__flavor--bullet",
    ".top-card-layout__first-subline",
)

_LINKEDIN_SDUI_UI_NOISE_EXACT: frozenset[str] = frozenset(
    {
        "compartilhar",
        "share",
        "denunciar",
        "report",
        "mais",
        "more",
        "seguir",
        "follow",
        "seguindo",
        "following",
        "mostrar mais",
        "exibir detalhes",
        "ver detalhes",
        "candidatar-se agora",
        "premium",
        "experimente o premium",
        "try premium",
    }
)

_LINKEDIN_SDUI_WORK_MODE_RE = re.compile(
    r"^(?:presencial|h[ií]brid[oa]|remot[oa]|trabalho\s+remoto"
    r"|on[\s-]*site|onsite|hybrid|remote(?:\s+work)?)"
    r"(?:\s*\([^)]{1,40}\))?$",
    re.IGNORECASE,
)

_LINKEDIN_SDUI_WORK_MODE_INLINE_RE = re.compile(
    r"\b(presencial|h[ií]brid[oa]|remot[oa]|trabalho\s+remoto"
    r"|on[\s-]*site|onsite|hybrid|remote(?:\s+work)?)\b",
    re.IGNORECASE,
)

_LINKEDIN_TITLE_QUALIFIER_RE = re.compile(
    r"\b(?:pcd|pessoa\s+com\s+defici[êe]ncia|exclusiv[ao]\s+para\s+pcd|vaga\s+afirmativa"
    r"|afirmativ[ao]|presencial|h[ií]brid[oa]|remot[oa]|on[\s-]*site|onsite|hybrid|remote)\b",
    re.IGNORECASE,
)

_LINKEDIN_SDUI_EMPLOYMENT_TYPE_RE = re.compile(
    r"^(?:tempo\s+integral|meio\s+per[ií]odo|contrato|tempor[aá]ri[oa]"
    r"|est[aá]gio|volunt[aá]ri[oa]|aut[oô]nom[oa]|aprendiz"
    r"|full[\s-]*time|part[\s-]*time|contract|temporary|internship|volunteer|freelance)$",
    re.IGNORECASE,
)

_LINKEDIN_SDUI_LOCATION_GEO_RE = re.compile(
    r"(?:"
    r"\b(?:brasil|brazil|estados\s+unidos|united\s+states|usa|portugal|canad[aá]|canada"
    r"|argentina|m[eé]xico|mexico|chile|col[oô]mbia|colombia|uruguai|uruguay"
    r"|espanha|spain|reino\s+unido|united\s+kingdom|uk|alemanha|germany"
    r"|fran[cç]a|france|irlanda|ireland|holanda|netherlands|europa|europe"
    r"|am[eé]rica\s+latina|latin\s+america|latam|emea|apac|worldwide)\b"
    r"|\be\s+regi[aã]o\b"
    r"|\bregi[aã]o\s+metropolitana\b"
    r"|\band\s+area\b"
    r"|\bmetropolitan\s+area\b"
    r"|\bgreater\s+[a-zà-ÿ][a-zà-ÿ\s.-]{1,40}\s+area\b"
    r")",
    re.IGNORECASE,
)

_LINKEDIN_SDUI_COMMA_LOCATION_RE = re.compile(
    r"^[A-ZÀ-Ý][^\d,;:!?]{1,45},\s*[A-ZÀ-Ý][^\d,;:!?]{1,45}(?:,\s*[A-ZÀ-Ý][^\d,;:!?]{1,45})?$"
)

_MONTH_NAME_MAP: dict[str, int] = {
    # PT-BR (sem acento e abreviações)
    "jan": 1,
    "janeiro": 1,
    "fev": 2,
    "fevereiro": 2,
    "mar": 3,
    "marco": 3,
    "abr": 4,
    "abril": 4,
    "mai": 5,
    "maio": 5,
    "jun": 6,
    "junho": 6,
    "jul": 7,
    "julho": 7,
    "ago": 8,
    "agosto": 8,
    "set": 9,
    "setembro": 9,
    "out": 10,
    "outubro": 10,
    "nov": 11,
    "novembro": 11,
    "dez": 12,
    "dezembro": 12,
    # EN (full + abbreviated)
    "january": 1,
    "feb": 2,
    "february": 2,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:$|[T\s])")
_GUPY_PUBLISHED_RE = re.compile(
    r"\bpublicad[ao]\s+em\s+(\d{1,2})\s+de\s+([a-z]+)\.?\s+de\s+(\d{4})\b",
    re.IGNORECASE,
)
_GUPY_EXPIRES_RE = re.compile(
    r"\binscricoes\s+(?:abertas\s+)?ate\s+(\d{1,2})\s+de\s+([a-z]+)\.?\s+de\s+(\d{4})\b",
    re.IGNORECASE,
)
_GLASSDOOR_EXPIRED_PT_RE = re.compile(
    r"\besta\s+vaga\s+de\s+(\d{1,2})\s+de\s+([a-z]+)\.?\s+de\s+(\d{4})\b",
    re.IGNORECASE,
)
_GLASSDOOR_EXPIRED_EN_MDY_RE = re.compile(
    r"\bthis\s+job\s+from\s+([a-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})\b",
    re.IGNORECASE,
)
_GLASSDOOR_EXPIRED_EN_DMY_RE = re.compile(
    r"\bthis\s+job\s+from\s+(\d{1,2})\s+([a-z]+)\.?\s+(\d{4})\b",
    re.IGNORECASE,
)
_RELATIVE_PT_RE = re.compile(
    r"\b(?:(?:re)?publicad[ao]\s+|compartilhad[ao]\s+|anunciad[ao]\s+|postad[ao]\s+)?"
    r"ha\s+(?:mais\s+de\s+)?(\d+)\s*\+?\s*(minutos?|horas?|dias?|semanas?|mes(?:es)?|anos?)\b",
    re.IGNORECASE,
)
_RELATIVE_EN_RE = re.compile(
    r"\b(?:(?:re)?posted\s+)?(\d+)\s*\+?\s*(minutes?|hours?|days?|weeks?|months?|years?)\s+ago\b",
    re.IGNORECASE,
)
_RELATIVE_COMPACT_AGE_RE = re.compile(
    r"^(?:(\d+)\s*\+?\s*(h|d|w|mo)\+?|(\d+)\s*(h|d|w|mo)\s*\+)$",
    re.IGNORECASE,
)
_RELATIVE_TODAY_RE = re.compile(
    r"^(?:hoje|agora(?:\s+mesmo)?|today|just\s+now)$",
    re.IGNORECASE,
)
_RELATIVE_YESTERDAY_RE = re.compile(
    r"^(?:ontem|yesterday)$",
    re.IGNORECASE,
)

_GLASSDOOR_AGE_SELECTORS: tuple[str, ...] = (
    "[data-test='job-age']",
    "[data-test='detailAge']",
    "[class*='JobDetails_jobAge']",
)
_GLASSDOOR_SIDEBAR_CARD_RE = re.compile(
    r"(?:JobsList|JobCard|RecommendedJobs|SponsoredCard)",
    re.IGNORECASE,
)

_MIN_DEDUP_JD_CHARS = 200
_DEDUP_ACTIVE_STATUSES: tuple[JobStatus, ...] = (
    JobStatus.APPLIED,
    JobStatus.HITL_PENDING,
    JobStatus.CV_READY,
    JobStatus.TRIAGED_IN,
    JobStatus.JD_FETCHED,
)
_DEDUP_STATUS_PRIORITY: dict[JobStatus, int] = {
    JobStatus.APPLIED: 5,
    JobStatus.HITL_PENDING: 4,
    JobStatus.CV_READY: 3,
    JobStatus.TRIAGED_IN: 2,
    JobStatus.JD_FETCHED: 1,
}

_GLASSDOOR_HEADER_SELECTORS: tuple[str, ...] = (
    "[class*='JobDetails_jobDetailsHeader']",
    "[data-test='job-details-header']",
)

_GLASSDOOR_PAGE_TITLE_SUFFIX_RE = re.compile(
    r"\s+[|\-–—]\s+Glassdoor(?:\.[a-z.]+)?\s*$",
    re.IGNORECASE,
)
_GLASSDOOR_PAGE_TITLE_BODY_RE = re.compile(
    r"^(?P<company>.+?)\s+(?:(?:est[aá]\s+)?contratando|(?:is\s+)?hiring)\s+(?P<rest>.+?)$",
    re.IGNORECASE,
)
_GLASSDOOR_TRAILING_PAREN_RE = re.compile(r"^(?P<title>.+?)\s+\((?P<loc>[^()]{2,})\)$")
_GLASSDOOR_NON_LOCATION_PARENS: frozenset[str] = frozenset(
    {
        "a", "o", "as", "os", "e", "es", "x", "a/o", "o/a",
        "jr", "pl", "sr", "pcd", "clt", "pj",
    }
)

_LINKEDIN_PAGE_TITLE_SUFFIX_RE = re.compile(
    r"\s+[|\-–—]\s+LinkedIn\s*$",
    re.IGNORECASE,
)
_PLATFORM_TITLE_SUFFIX_RE = re.compile(
    r"\s+[|\-–—]\s+(?:LinkedIn|Glassdoor|Indeed|Gupy)\s*$",
    re.IGNORECASE,
)
_LEADING_NOTIF_COUNT_RE = re.compile(r"^\(\d+\)\s*")

_EMPLOYMENT_TYPE_LABELS: dict[str, str] = {
    "full_time": "Tempo integral",
    "full-time": "Tempo integral",
    "part_time": "Meio período",
    "part-time": "Meio período",
    "contract": "Contrato",
    "contractor": "Contrato",
    "temporary": "Temporário",
    "intern": "Estágio",
    "internship": "Estágio",
}

_STRUCTURAL_NOISE_SELECTORS = (
    "script, style, noscript, svg, canvas, iframe, nav, footer, aside, "
    "[role='navigation'], [role='contentinfo'], "
    "[id*='cookie' i], [class*='cookie-banner' i], [class*='onetrust' i]"
)
_POST_META_NOISE_SELECTORS = "header, [role='banner'], [aria-hidden='true']"
_NOISE_SELECTORS = f"{_STRUCTURAL_NOISE_SELECTORS}, {_POST_META_NOISE_SELECTORS}"

_WHITESPACE_LINES_RE = re.compile(r"\n{3,}")
_INLINE_SPACE_RE = re.compile(r"[ \t\f\v]+")
_GLASSDOOR_RATING_SUFFIX_RE = re.compile(r"(?:\s*★)?\s+\d[,.]\d(?:\s*★)?$")


class AuthBlockError(RuntimeError):
    """Sessão expirada, redirecionamento para login ou desafio anti-bot/CAPTCHA."""

    def __init__(self, reason: str, *, url: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.url = url


@dataclass(slots=True)
class ExtractedJobPage:
    raw_jd: str
    title: str | None = None
    company: str | None = None
    expired: bool = False
    expired_reason: str | None = None
    posted_at: str | None = None
    posted_at_source: str | None = None
    expires_at: str | None = None


@dataclass(slots=True)
class ExtractionReport:
    jobs_pending: int = 0
    jobs_fetched: int = 0
    jobs_triaged_out_title: int = 0
    jobs_deduplicated: int = 0
    jobs_expired: int = 0
    jobs_failed: int = 0
    aborted_by_auth_block: bool = False
    auth_block_reason: str | None = None
    duration_s: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Heurísticas puras (testáveis offline sobre HTML + URL final)
# --------------------------------------------------------------------------- #
def is_transient_cloudflare_title(page_title: str) -> bool:
    """Indica se o ``<title>`` atual é uma tela transitória do Cloudflare."""
    lowered = page_title.casefold().strip()
    return any(marker in lowered for marker in _CLOUDFLARE_TRANSIENT_TITLES)


def is_hard_auth_redirect(url: str) -> bool:
    """Indica se a URL já redirecionou para rota explícita de login/checkpoint."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = parts.path or "/"
    if _HARD_AUTH_REDIRECT_PATH_RE.search(path):
        return True
    if host == "accounts.google.com" and "/signin" in path.lower():
        return True
    if "linkedin.com" in host and path.lower().startswith("/signup"):
        return True
    return False


def detect_auth_block(
    *,
    final_url: str,
    page_title: str = "",
    visible_text: str = "",
    has_captcha_widget: bool = False,
    has_login_form: bool = False,
    extracted_jd_len: int = 0,
) -> str | None:
    """Retorna a razão do bloqueio caso detecte login/authwall/CAPTCHA, ou ``None``."""
    parts = urlsplit(final_url)
    host = (parts.hostname or "").lower()
    path = parts.path or "/"

    if _AUTH_BLOCK_PATH_RE.search(path):
        return f"redirecionado para rota de autenticação/desafio ({final_url})"
    if host == "accounts.google.com" and "/signin" in path.lower():
        return f"redirecionado para login Google ({final_url})"
    if "linkedin.com" in host and path.lower().startswith("/signup"):
        return f"redirecionado para cadastro/login do LinkedIn ({final_url})"

    title_low = page_title.casefold().strip()
    for marker in _AUTH_BLOCK_TITLES:
        if marker in title_low:
            return f"título de desafio anti-bot persistente ({page_title!r})"

    text_low = visible_text.casefold()
    for marker in _AUTH_BLOCK_TEXT_MARKERS:
        if marker in text_low and extracted_jd_len < 600:
            return f"desafio de verificação humana detectado ({marker!r})"

    if has_captcha_widget and extracted_jd_len < 250:
        return f"widget CAPTCHA ativo sem descrição acessível ({final_url})"

    if has_login_form and extracted_jd_len < _MIN_JD_CHARS:
        return f"formulário de login bloqueando acesso à vaga ({final_url})"

    return None


def detect_expired_job(
    visible_text: str,
    *,
    http_status: int | None = None,
    banner_text: str = "",
) -> str | None:
    """Retorna a frase/motivo se a vaga estiver encerrada, ou ``None``."""
    if http_status in {404, 410}:
        return f"HTTP {http_status} (vaga removida)"

    haystack = " ".join(f"{banner_text} {visible_text[:6000]}".casefold().split())
    for phrase in _EXPIRED_PHRASES:
        if phrase in haystack:
            return phrase
    for pattern in _EXPIRED_PATTERNS:
        match = pattern.search(haystack)
        if match is not None:
            return " ".join(match.group(0).split())
    return None


def clean_linkedin_jd_text(text: str) -> str:
    """Remove widgets, estatísticas e listas de outras vagas em páginas do LinkedIn (EN + PT-BR)."""
    normalized = clean_jd_text(text)
    if not normalized:
        return ""

    lines = [ln.strip() for ln in normalized.splitlines()]
    jd_heading_idx = next(
        (i for i, ln in enumerate(lines) if ln.casefold() in _LINKEDIN_JD_HEADINGS),
        None,
    )

    body_start = jd_heading_idx if jd_heading_idx is not None else 0
    end_idx = len(lines)
    scan_from = body_start + 1 if jd_heading_idx is not None else 0

    for i in range(scan_from, len(lines)):
        low = lines[i].casefold()
        if any(marker in low for marker in _LINKEDIN_POST_JD_MARKERS):
            end_idx = i
            break
        # Após "Sobre a vaga" / "About the job", se aparecer o card lateral "Sobre a empresa"
        # / "About the company" seguido do rodapé de seguidores/funcionários, interrompe ali.
        if jd_heading_idx is not None and low in {"sobre a empresa", "about the company"}:
            end_idx = i
            break
        if jd_heading_idx is not None and any(
            low.startswith(prefix) for prefix in _LINKEDIN_CONTACT_HEADINGS
        ):
            end_idx = i
            break

    header_lines: list[str] = []
    if jd_heading_idx is not None:
        for ln in lines[:jd_heading_idx]:
            low = ln.casefold()
            if not ln:
                continue
            if any(low.startswith(prefix) for prefix in _LINKEDIN_CONTACT_HEADINGS):
                break
            if low in _LINKEDIN_HEADER_NOISE_EXACT or _LINKEDIN_HEADER_NOISE_RE.search(ln):
                continue
            header_lines.append(ln)

    body_lines = [
        ln
        for ln in lines[body_start:end_idx]
        if ln.casefold() not in {"exibir mais", "exibir menos", "ver mais", "ver menos", "show more", "show less"}
    ]

    combined = clean_jd_text("\n".join([*header_lines, "", *body_lines]))
    if len(combined) >= _MIN_JD_CHARS:
        return combined
    # Fallback seguro: preserva trecho do corpo sem descarte de cabeçalho se ficar curto.
    fallback = clean_jd_text("\n".join(lines[:end_idx]))
    return fallback if len(fallback) >= _MIN_JD_CHARS else normalized


def clean_jd_text(text: str) -> str:
    """Normaliza quebras de linha, espaços e caracteres invisíveis."""
    text = text.replace("\u200b", "").replace("\ufeff", "").replace("\xa0", " ")
    lines = [_INLINE_SPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    joined = "\n".join(lines).strip()
    return _WHITESPACE_LINES_RE.sub("\n\n", joined)


def extract_job_content_from_html(
    html: str,
    *,
    platform: SourcePlatform = SourcePlatform.OTHER,
) -> tuple[str, str | None, str | None]:
    """Extrai ``(raw_jd, title, company)`` de um documento HTML estático."""
    soup = BeautifulSoup(html, "lxml")

    raw_page_title = (
        " ".join(soup.title.string.split())
        if soup.title and soup.title.string
        else ""
    )

    ld_title, ld_company, ld_desc, ld_meta_lines = _extract_json_ld_job_details(soup)

    # Remove ruído estrutural antes da leitura de metadados, preservando <header>
    # (onde o Glassdoor exibe o título/empresa reais) e o Top Card do LinkedIn.
    for tag in soup.select(_STRUCTURAL_NOISE_SELECTORS):
        tag.decompose()

    dom_title, dom_company = _extract_title_company_dom(soup, platform)

    gd_title: str | None = None
    gd_company: str | None = None
    gd_location: str | None = None
    if platform is SourcePlatform.GLASSDOOR:
        gd_title, gd_company, gd_location = _parse_glassdoor_page_title(raw_page_title)
        if not gd_location:
            gd_location = _extract_glassdoor_header_location(soup)

    li_title: str | None = None
    li_company: str | None = None
    if platform is SourcePlatform.LINKEDIN:
        li_title, li_company = _parse_linkedin_page_title(raw_page_title)

    # Resolve título/empresa antes de descartar <header> e banners.
    if platform is SourcePlatform.GLASSDOOR:
        title, company = _resolve_glassdoor_title_company(
            dom_title=dom_title,
            dom_company=dom_company,
            ld_title=ld_title,
            ld_company=ld_company,
            gd_title=gd_title,
            gd_company=gd_company,
            fallback_title=_fallback_page_title(soup),
        )
    elif platform is SourcePlatform.LINKEDIN:
        title = dom_title or ld_title or li_title or _fallback_page_title(soup)
        company = dom_company or ld_company or li_company
    else:
        title = dom_title or ld_title or _fallback_page_title(soup)
        company = dom_company or ld_company

    linkedin_top_card_lines: list[str] = []
    if platform is SourcePlatform.LINKEDIN:
        linkedin_top_card_lines = _extract_linkedin_top_card_metadata(
            soup,
            ld_meta_lines=ld_meta_lines,
            title=title,
            company=company,
        )
        raw_full_title = dom_title or ld_title or li_title or ""
        raw_full_title_clean = _PLATFORM_TITLE_SUFFIX_RE.sub(
            "", _LEADING_NOTIF_COUNT_RE.sub("", " ".join(raw_full_title.split())).strip()
        ).strip()
        if raw_full_title_clean and _LINKEDIN_TITLE_QUALIFIER_RE.search(raw_full_title_clean):
            linkedin_top_card_lines = [f"Título da vaga: {raw_full_title_clean}", *linkedin_top_card_lines]

    # Agora remove <header>, banners e elementos ocultos antes de extrair o corpo da JD.
    for tag in soup.select(_POST_META_NOISE_SELECTORS):
        tag.decompose()

    # Procura container específico da descrição da vaga antes de JSON-LD ou fallbacks amplos.
    jd_text = ""
    if platform is SourcePlatform.GUPY:
        sections = soup.select("[data-testid='text-section']")
        if sections:
            jd_text = "\n\n".join(s.get_text("\n", strip=True) for s in sections)

    if len(clean_jd_text(jd_text)) < _MIN_JD_CHARS:
        for selector in _SPECIFIC_JD_CONTAINER_SELECTORS:
            node = soup.select_one(selector)
            if node is not None:
                candidate = clean_jd_text(node.get_text("\n", strip=True))
                if len(candidate) >= _MIN_JD_CHARS:
                    jd_text = candidate
                    break

    if len(clean_jd_text(jd_text)) < _MIN_JD_CHARS and ld_desc:
        ld_soup = BeautifulSoup(ld_desc, "lxml")
        jd_text = clean_jd_text(ld_soup.get_text("\n", strip=True))

    if len(clean_jd_text(jd_text)) < _MIN_JD_CHARS:
        for selector in _BROAD_JD_CONTAINER_SELECTORS:
            node = soup.select_one(selector)
            if node is not None:
                candidate = clean_jd_text(node.get_text("\n", strip=True))
                if len(candidate) >= _MIN_JD_CHARS:
                    jd_text = candidate
                    break

    if len(clean_jd_text(jd_text)) < _MIN_JD_CHARS:
        body = soup.body or soup
        jd_text = clean_jd_text(body.get_text("\n", strip=True))

    cleaned_jd = clean_jd_text(jd_text)
    if platform is SourcePlatform.LINKEDIN:
        cleaned_jd = clean_linkedin_jd_text(cleaned_jd)
        if cleaned_jd and linkedin_top_card_lines:
            cleaned_jd = _prepend_missing_lines(cleaned_jd, linkedin_top_card_lines)
    elif platform is SourcePlatform.GLASSDOOR and gd_location and cleaned_jd:
        loc_norm = _norm_simple(gd_location)
        if loc_norm and loc_norm not in _norm_simple(cleaned_jd):
            cleaned_jd = clean_jd_text(f"Localidade: {gd_location}\n\n{cleaned_jd}")

    cleaned_title, cleaned_company = _clean_title_and_company(title, company)
    return cleaned_jd, cleaned_title, cleaned_company


def _extract_json_ld_job(soup: BeautifulSoup) -> tuple[str | None, str | None, str | None]:
    title, company, desc, _ = _extract_json_ld_job_details(soup)
    return title, company, desc


def _extract_json_ld_job_details(
    soup: BeautifulSoup,
) -> tuple[str | None, str | None, str | None, list[str]]:
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = script.string or script.get_text()
        if not raw or not raw.strip():
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for item in _iter_ld_objects(payload):
            kind = item.get("@type")
            types = {str(t).lower() for t in (kind if isinstance(kind, list) else [kind])}
            if "jobposting" not in types:
                continue
            title = item.get("title") if isinstance(item.get("title"), str) else None
            org = item.get("hiringOrganization")
            company: str | None = None
            if isinstance(org, dict) and isinstance(org.get("name"), str):
                company = org["name"]
            elif isinstance(org, str):
                company = org
            desc = item.get("description") if isinstance(item.get("description"), str) else None
            meta_lines = _extract_json_ld_location_metadata(item)
            return title, company, desc, meta_lines
    return None, None, None, []


def _extract_json_ld_location_metadata(item: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()

    def _add(value: str | None) -> None:
        if not value:
            return
        cleaned = " ".join(value.split()).strip()
        norm = _norm_simple(cleaned)
        if cleaned and norm and norm not in seen:
            seen.add(norm)
            lines.append(cleaned)

    raw_locations = item.get("jobLocation")
    loc_items = raw_locations if isinstance(raw_locations, list) else ([raw_locations] if raw_locations else [])
    for loc in loc_items:
        if isinstance(loc, str):
            _add(loc)
            continue
        if not isinstance(loc, dict):
            continue
        address = loc.get("address")
        if isinstance(address, str):
            _add(address)
        elif isinstance(address, dict):
            parts: list[str] = []
            for key in ("addressLocality", "addressRegion", "addressCountry"):
                val = address.get(key)
                if isinstance(val, dict):
                    val = val.get("name")
                if isinstance(val, str):
                    val_clean = " ".join(val.split()).strip()
                    if val_clean and val_clean not in parts:
                        parts.append(val_clean)
            if parts:
                _add(", ".join(parts))
        elif isinstance(loc.get("name"), str):
            _add(loc["name"])

    loc_type = item.get("jobLocationType")
    loc_types = loc_type if isinstance(loc_type, list) else ([loc_type] if loc_type else [])
    for lt in loc_types:
        if not isinstance(lt, str):
            continue
        lt_clean = " ".join(lt.split()).strip()
        if lt_clean.casefold() == "telecommute":
            _add("Remoto")
        elif lt_clean:
            _add(lt_clean)

    emp_type = item.get("employmentType")
    emp_types = emp_type if isinstance(emp_type, list) else ([emp_type] if emp_type else [])
    for et in emp_types:
        if not isinstance(et, str):
            continue
        et_clean = " ".join(et.split()).strip()
        if not et_clean:
            continue
        mapped = _EMPLOYMENT_TYPE_LABELS.get(et_clean.casefold(), et_clean)
        _add(mapped)

    return lines


def _iter_ld_objects(obj: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(obj, dict):
        found.append(obj)
        if isinstance(obj.get("@graph"), list):
            for entry in obj["@graph"]:
                found.extend(_iter_ld_objects(entry))
    elif isinstance(obj, list):
        for entry in obj:
            found.extend(_iter_ld_objects(entry))
    return found


def _meta_matches(a: str | None, b: str | None) -> bool:
    na = _norm_simple(a)
    nb = _norm_simple(b)
    if not na or not nb:
        return False
    return na == nb or (len(na) >= 3 and len(nb) >= 3 and (na in nb or nb in na))


def _parse_glassdoor_page_title(
    raw_page_title: str,
) -> tuple[str | None, str | None, str | None]:
    """Extrai ``(title, company, location)`` do ``<title>`` do Glassdoor.

    Suporta padrões como:
    - ``"<Company> contratando <Title> (<Location>) | Glassdoor"``
    - ``"<Company> hiring <Title> (<Location>) | Glassdoor"``
    - ``"<Company> contratando <Title> | Glassdoor"``
    """
    cleaned = " ".join(raw_page_title.split()).strip()
    if not cleaned or not _GLASSDOOR_PAGE_TITLE_SUFFIX_RE.search(cleaned):
        return None, None, None

    core = _GLASSDOOR_PAGE_TITLE_SUFFIX_RE.sub("", cleaned).strip()
    match = _GLASSDOOR_PAGE_TITLE_BODY_RE.match(core)
    if match is None:
        return None, None, None

    company = _clean_company(match.group("company"))
    rest = match.group("rest").strip()
    if not company or not rest:
        return None, None, None

    location: str | None = None
    title = rest
    paren_match = _GLASSDOOR_TRAILING_PAREN_RE.match(rest)
    if paren_match is not None:
        candidate_loc = paren_match.group("loc").strip()
        if candidate_loc.casefold() not in _GLASSDOOR_NON_LOCATION_PARENS:
            title = paren_match.group("title").strip()
            location = candidate_loc

    return _clean_meta(title), company, _clean_meta(location)


def _extract_glassdoor_header_location(soup: BeautifulSoup) -> str | None:
    for header_sel in _GLASSDOOR_HEADER_SELECTORS:
        header = soup.select_one(header_sel)
        if header is None:
            continue
        loc = _first_text(header, ("[data-test='location']",))
        if loc:
            return loc
    return None


def _resolve_glassdoor_title_company(
    *,
    dom_title: str | None,
    dom_company: str | None,
    ld_title: str | None,
    ld_company: str | None,
    gd_title: str | None,
    gd_company: str | None,
    fallback_title: str | None,
) -> tuple[str | None, str | None]:
    dom_company_clean = _clean_company(dom_company)
    title = dom_title or ld_title or gd_title or fallback_title
    company = dom_company_clean or _clean_company(ld_company) or gd_company

    # O <title> do Glassdoor ("Empresa contratando Cargo (...) | Glassdoor") é gerado
    # pelo servidor para a vaga canônica; se o DOM divergir (ex.: card lateral), confia nele.
    if gd_company and (not company or not _meta_matches(company, gd_company)):
        company = gd_company
        if gd_title:
            title = gd_title
    elif gd_title and (not title or not _meta_matches(title, gd_title)):
        title = gd_title

    return title, company


def _parse_linkedin_page_title(raw_page_title: str) -> tuple[str | None, str | None]:
    """Extrai ``(title, company)`` do ``<title>`` do LinkedIn (``Cargo | Empresa | LinkedIn``)."""
    cleaned = _LEADING_NOTIF_COUNT_RE.sub("", " ".join(raw_page_title.split())).strip()
    if not cleaned or not _LINKEDIN_PAGE_TITLE_SUFFIX_RE.search(cleaned):
        return None, None

    core = _LINKEDIN_PAGE_TITLE_SUFFIX_RE.sub("", cleaned).strip()
    if not core:
        return None, None

    if " | " in core:
        head, tail = core.rsplit(" | ", 1)
        head_clean = head.strip()
        tail_clean = tail.strip()
        if head_clean and tail_clean and _tail_looks_like_company(tail_clean):
            return _clean_meta(head_clean), _clean_company(tail_clean)

    return _clean_meta(core), None


def _strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    )


def _extract_linkedin_sdui_pre_heading_lines(soup: BeautifulSoup) -> list[str]:
    """Retorna linhas de ``<main>`` (ou ``<body>``) anteriores a 'Sobre a vaga' / 'About the job'."""
    container = soup.find("main") or soup.select_one("[role='main']") or soup.body or soup
    raw_lines = [
        ln.strip()
        for ln in clean_jd_text(container.get_text("\n", strip=True)).splitlines()
        if ln.strip()
    ]
    if not raw_lines:
        return []

    jd_heading_idx = next(
        (i for i, ln in enumerate(raw_lines) if ln.casefold() in _LINKEDIN_JD_HEADINGS),
        None,
    )
    if jd_heading_idx is None:
        exp_box = container.select_one("[data-testid='expandable-text-box']")
        if exp_box is not None:
            exp_lines = [
                ln.strip()
                for ln in clean_jd_text(exp_box.get_text("\n", strip=True)).splitlines()
                if ln.strip()
            ]
            if exp_lines:
                first_exp = exp_lines[0]
                jd_heading_idx = next(
                    (i for i, ln in enumerate(raw_lines) if ln == first_exp),
                    None,
                )
    if jd_heading_idx is None or jd_heading_idx == 0:
        return []

    pre_lines: list[str] = []
    for ln in raw_lines[:jd_heading_idx]:
        low = ln.casefold()
        if any(low.startswith(prefix) for prefix in _LINKEDIN_CONTACT_HEADINGS):
            break
        pre_lines.append(ln)
    return pre_lines


def _looks_like_linkedin_sdui_metadata(
    cleaned: str,
    *,
    adjacent_meta_hint: bool = False,
) -> bool:
    if _LINKEDIN_SDUI_WORK_MODE_RE.match(cleaned):
        return True
    if _LINKEDIN_SDUI_EMPLOYMENT_TYPE_RE.match(cleaned):
        return True
    if len(cleaned) > 90 or any(ch in cleaned for ch in ("?", "!", ";", ":")):
        return False
    if ". " in cleaned or "..." in cleaned:
        return False
    words = cleaned.split()
    if len(words) > 10:
        return False
    if _LINKEDIN_SDUI_COMMA_LOCATION_RE.match(cleaned):
        return True
    if _LINKEDIN_SDUI_LOCATION_GEO_RE.search(cleaned):
        return True
    if (
        adjacent_meta_hint
        and 2 <= len(cleaned) <= 65
        and len(words) <= 6
        and cleaned[0].isupper()
        and not any(ch.isdigit() for ch in cleaned)
    ):
        return True
    return False


def _extract_linkedin_top_card_metadata(
    soup: BeautifulSoup,
    *,
    ld_meta_lines: list[str],
    title: str | None = None,
    company: str | None = None,
) -> list[str]:
    """Extrai cidade, modalidade e tipo de contrato do Top Card / SDUI / JSON-LD do LinkedIn."""
    collected: list[str] = []
    seen_norms: set[str] = set()
    title_norm = _norm_simple(title)
    company_norm = _norm_simple(company)

    def _try_add(segment: str) -> None:
        cleaned = " ".join(segment.split()).strip(" ·•|-–—")
        if len(cleaned) < 2:
            return
        low = cleaned.casefold()
        if (
            low in _LINKEDIN_HEADER_NOISE_EXACT
            or _LINKEDIN_HEADER_NOISE_RE.search(cleaned)
            or _LINKEDIN_TOP_CARD_NOISE_RE.search(cleaned)
            or any(marker in low for marker in _LINKEDIN_POST_JD_MARKERS)
            or any(low.startswith(prefix) for prefix in _LINKEDIN_CONTACT_HEADINGS)
        ):
            return
        norm = _norm_simple(cleaned)
        if not norm or norm in seen_norms:
            return
        if (company_norm and norm == company_norm) or (title_norm and norm == title_norm):
            return
        if any(norm in existing for existing in seen_norms):
            return
        seen_norms.add(norm)
        collected.append(cleaned)

    for selector in _LINKEDIN_TOP_CARD_SELECTORS:
        for node in soup.select(selector):
            raw_text = node.get_text("\n", strip=True)
            for raw_line in raw_text.splitlines():
                for part in re.split(r"\s*[·•|]\s*", raw_line):
                    _try_add(part)

    # Fallback para layout React/SDUI do LinkedIn logado (também executa quando o Top Card
    # clássico trouxe apenas parte dos metadados, ex.: faltando modalidade ou localidade).
    has_work_mode = any(_LINKEDIN_SDUI_WORK_MODE_RE.match(item) for item in collected)
    has_location = any(
        _LINKEDIN_SDUI_LOCATION_GEO_RE.search(item)
        or _LINKEDIN_SDUI_COMMA_LOCATION_RE.match(item)
        for item in collected
    )
    if not collected or not (has_work_mode and has_location):
        pre_lines = _extract_linkedin_sdui_pre_heading_lines(soup)
        for line_idx, raw_line in enumerate(pre_lines):
            next_line = pre_lines[line_idx + 1] if line_idx + 1 < len(pre_lines) else ""
            next_is_meta_sep = next_line in {"·", "•", "|"} or bool(
                _LINKEDIN_HEADER_NOISE_RE.search(next_line)
            )
            parts = [p for p in re.split(r"\s*[·•|]\s*", raw_line) if p.strip()]
            for part_idx, part in enumerate(parts):
                cleaned = " ".join(part.split()).strip(" ·•|-–—")
                if len(cleaned) < 2:
                    continue
                low = cleaned.casefold()
                if (
                    low in _LINKEDIN_HEADER_NOISE_EXACT
                    or low in _LINKEDIN_SDUI_UI_NOISE_EXACT
                    or _LINKEDIN_HEADER_NOISE_RE.search(cleaned)
                    or _LINKEDIN_TOP_CARD_NOISE_RE.search(cleaned)
                ):
                    continue
                later_has_meta_noise = any(
                    _LINKEDIN_HEADER_NOISE_RE.search(other.strip())
                    for other in parts[part_idx + 1 :]
                )
                adjacent_hint = later_has_meta_noise or (
                    part_idx == len(parts) - 1 and next_is_meta_sep
                )
                if _looks_like_linkedin_sdui_metadata(
                    cleaned, adjacent_meta_hint=adjacent_hint
                ):
                    _try_add(cleaned)
                elif len(cleaned.split()) <= 5 and _LINKEDIN_SDUI_WORK_MODE_INLINE_RE.search(cleaned):
                    wm_match = _LINKEDIN_SDUI_WORK_MODE_INLINE_RE.search(cleaned)
                    if wm_match:
                        _try_add(wm_match.group(1))
                        remainder = (
                            cleaned[: wm_match.start()] + " " + cleaned[wm_match.end() :]
                        ).strip(" ·•|-–—")
                        if remainder and _LINKEDIN_SDUI_EMPLOYMENT_TYPE_RE.match(remainder):
                            _try_add(remainder)

    for ld_line in ld_meta_lines:
        # Evita duplicar localidade do JSON-LD quando o Top Card já trouxe a cidade.
        first_chunk = _norm_simple(ld_line.split(",", 1)[0])
        if first_chunk and any(first_chunk in existing for existing in seen_norms):
            continue
        _try_add(ld_line)

    return collected


# --------------------------------------------------------------------------- #
# Extração de datas de publicação / expiração (posted_at, posted_at_source, expires_at)
# --------------------------------------------------------------------------- #
def _parse_iso_date(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    match = _ISO_DATE_PREFIX_RE.match(cleaned)
    if not match:
        return None
    try:
        parsed = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None
    return parsed.isoformat()


def _parse_calendar_date_parts(
    day_str: str, month_str: str, year_str: str
) -> str | None:
    month_key = _strip_accents(month_str).strip(".").casefold()
    month_num = _MONTH_NAME_MAP.get(month_key)
    if month_num is None:
        return None
    try:
        parsed = date(int(year_str), month_num, int(day_str))
    except ValueError:
        return None
    return parsed.isoformat()


def _apply_relative_delta(
    reference_dt: datetime, amount: int, unit_raw: str
) -> str | None:
    if amount < 0:
        return None
    unit = _strip_accents(unit_raw).casefold().strip()
    if unit in {"minuto", "minutos", "minute", "minutes"}:
        target = reference_dt - timedelta(minutes=amount)
    elif unit in {"hora", "horas", "hour", "hours", "h"}:
        target = reference_dt - timedelta(hours=amount)
    elif unit in {"dia", "dias", "day", "days", "d"}:
        target = reference_dt - timedelta(days=amount)
    elif unit in {"semana", "semanas", "week", "weeks", "w"}:
        target = reference_dt - timedelta(weeks=amount)
    elif unit in {"mes", "meses", "month", "months", "mo"}:
        target = reference_dt - timedelta(days=30 * amount)
    elif unit in {"ano", "anos", "year", "years"}:
        target = reference_dt - timedelta(days=365 * amount)
    else:
        return None
    return target.date().isoformat()


def parse_relative_date_to_iso(
    text: str | None,
    *,
    reference_dt: datetime | None = None,
) -> str | None:
    """Converte uma idade relativa (PT/EN/Glassdoor compacto) para data ISO ``YYYY-MM-DD``."""
    if not text or not text.strip():
        return None
    ref = reference_dt or utcnow()
    cleaned = " ".join(_strip_accents(text).split()).strip(" ·•|-–—")
    if not cleaned:
        return None

    if _RELATIVE_TODAY_RE.match(cleaned):
        return ref.date().isoformat()
    if _RELATIVE_YESTERDAY_RE.match(cleaned):
        return (ref - timedelta(days=1)).date().isoformat()

    if m := _RELATIVE_PT_RE.search(cleaned):
        return _apply_relative_delta(ref, int(m.group(1)), m.group(2))
    if m := _RELATIVE_EN_RE.search(cleaned):
        return _apply_relative_delta(ref, int(m.group(1)), m.group(2))
    if m := _RELATIVE_COMPACT_AGE_RE.match(cleaned):
        num = m.group(1) or m.group(3)
        unit = m.group(2) or m.group(4)
        if num and unit:
            return _apply_relative_delta(ref, int(num), unit)
    return None


def _extract_json_ld_dates(soup: BeautifulSoup) -> tuple[str | None, str | None]:
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = script.string or script.get_text()
        if not raw or not raw.strip():
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for item in _iter_ld_objects(payload):
            kind = item.get("@type")
            types = {str(t).lower() for t in (kind if isinstance(kind, list) else [kind])}
            if "jobposting" not in types:
                continue
            posted = _parse_iso_date(item.get("datePosted"))
            expires = _parse_iso_date(item.get("validThrough"))
            if posted or expires:
                return posted, expires
    return None, None


def _extract_gupy_dates(text: str) -> tuple[str | None, str | None]:
    normalized = " ".join(_strip_accents(text).split())
    posted: str | None = None
    expires: str | None = None
    if m := _GUPY_PUBLISHED_RE.search(normalized):
        posted = _parse_calendar_date_parts(m.group(1), m.group(2), m.group(3))
    if m := _GUPY_EXPIRES_RE.search(normalized):
        expires = _parse_calendar_date_parts(m.group(1), m.group(2), m.group(3))
    return posted, expires


def _extract_glassdoor_expired_date(text: str) -> str | None:
    normalized = " ".join(_strip_accents(text).split())
    if m := _GLASSDOOR_EXPIRED_PT_RE.search(normalized):
        return _parse_calendar_date_parts(m.group(1), m.group(2), m.group(3))
    if m := _GLASSDOOR_EXPIRED_EN_MDY_RE.search(normalized):
        return _parse_calendar_date_parts(m.group(2), m.group(1), m.group(3))
    if m := _GLASSDOOR_EXPIRED_EN_DMY_RE.search(normalized):
        return _parse_calendar_date_parts(m.group(1), m.group(2), m.group(3))
    return None


def _is_inside_glassdoor_sidebar(node: Any) -> bool:
    for parent in node.parents:
        classes = parent.get("class")
        if not classes:
            continue
        joined = " ".join(classes) if isinstance(classes, list) else str(classes)
        if _GLASSDOOR_SIDEBAR_CARD_RE.search(joined):
            return True
    return False


def _extract_glassdoor_relative_date(
    soup: BeautifulSoup, reference_dt: datetime
) -> str | None:
    scopes: list[Any] = []
    for header_sel in _GLASSDOOR_HEADER_SELECTORS:
        header = soup.select_one(header_sel)
        if header is not None:
            scopes.append(header)
    main_node = soup.find("main")
    if main_node is not None and main_node not in scopes:
        scopes.append(main_node)
    scopes.append(soup)

    for scope in scopes:
        for sel in _GLASSDOOR_AGE_SELECTORS:
            for node in scope.select(sel):
                if scope is soup and _is_inside_glassdoor_sidebar(node):
                    continue
                txt = " ".join(node.get_text(" ", strip=True).split())
                parsed = parse_relative_date_to_iso(txt, reference_dt=reference_dt)
                if parsed:
                    return parsed

    # Fallback para texto dentro do cabeçalho do Glassdoor (ex.: span com "2d" ou "há 3 dias")
    for header_sel in _GLASSDOOR_HEADER_SELECTORS:
        header = soup.select_one(header_sel)
        if header is None:
            continue
        for raw_line in header.get_text("\n", strip=True).splitlines():
            for part in re.split(r"\s*[·•|]\s*", raw_line):
                parsed = parse_relative_date_to_iso(part, reference_dt=reference_dt)
                if parsed:
                    return parsed
    return None


def _extract_linkedin_relative_date(
    soup: BeautifulSoup, reference_dt: datetime
) -> str | None:
    for selector in _LINKEDIN_TOP_CARD_SELECTORS:
        for node in soup.select(selector):
            for raw_line in node.get_text("\n", strip=True).splitlines():
                for part in re.split(r"\s*[·•|]\s*", raw_line):
                    parsed = parse_relative_date_to_iso(part, reference_dt=reference_dt)
                    if parsed:
                        return parsed

    for raw_line in _extract_linkedin_sdui_pre_heading_lines(soup):
        for part in re.split(r"\s*[·•|]\s*", raw_line):
            parsed = parse_relative_date_to_iso(part, reference_dt=reference_dt)
            if parsed:
                return parsed
    return None


def extract_job_dates_from_html(
    html: str,
    *,
    platform: SourcePlatform = SourcePlatform.OTHER,
    banner_text: str = "",
    visible_text: str = "",
    reference_dt: datetime | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Extrai ``(posted_at, posted_at_source, expires_at)`` em ISO ``YYYY-MM-DD``.

    Prioridade:
    1. JSON-LD ``JobPosting`` (``datePosted`` -> ``json_ld``, ``validThrough`` -> ``expires_at``)
    2. Gupy DOM exato (``Publicada em ...`` -> ``dom_exact``, ``Inscrições abertas até ...`` -> ``expires_at``)
    3. Glassdoor banner expirado (``dom_exact``) ou idade relativa (``dom_relative``)
    4. LinkedIn Top Card / ``<main>`` pré-'Sobre a vaga' (``dom_relative``)
    """
    ref_dt = reference_dt or utcnow()
    soup = BeautifulSoup(html, "lxml")

    posted_at: str | None = None
    posted_at_source: str | None = None
    expires_at: str | None = None

    # 1) JSON-LD (maior prioridade)
    ld_posted, ld_expires = _extract_json_ld_dates(soup)
    if ld_posted:
        posted_at = ld_posted
        posted_at_source = "json_ld"
    if ld_expires:
        expires_at = ld_expires

    for tag in soup.select(_STRUCTURAL_NOISE_SELECTORS):
        tag.decompose()

    dom_text = clean_jd_text(soup.get_text("\n", strip=True))
    combined_text = "\n".join(part for part in (banner_text, visible_text, dom_text) if part)

    # 2) Gupy (datas exatas no DOM)
    if platform is SourcePlatform.GUPY or (posted_at is None or expires_at is None):
        gupy_posted, gupy_expires = _extract_gupy_dates(combined_text)
        if posted_at is None and gupy_posted:
            posted_at = gupy_posted
            posted_at_source = "dom_exact"
        if expires_at is None and gupy_expires:
            expires_at = gupy_expires

    # 3) Glassdoor: banner de vaga expirada (dom_exact) ou idade relativa (dom_relative)
    if posted_at is None:
        gd_expired = _extract_glassdoor_expired_date(combined_text)
        if gd_expired:
            posted_at = gd_expired
            posted_at_source = "dom_exact"

    if posted_at is None and platform is SourcePlatform.GLASSDOOR:
        gd_rel = _extract_glassdoor_relative_date(soup, ref_dt)
        if gd_rel:
            posted_at = gd_rel
            posted_at_source = "dom_relative"

    # 4) LinkedIn: idade relativa no Top Card ou <main> antes de "Sobre a vaga" / "About the job"
    if posted_at is None and platform is SourcePlatform.LINKEDIN:
        li_rel = _extract_linkedin_relative_date(soup, ref_dt)
        if li_rel:
            posted_at = li_rel
            posted_at_source = "dom_relative"

    return posted_at, posted_at_source, expires_at


# --------------------------------------------------------------------------- #
# Deduplicação por JD exata (mesma empresa + SHA-256 da JD normalizada)
# --------------------------------------------------------------------------- #
def normalize_company_for_dedup(company: str | None) -> str:
    if not company:
        return ""
    stripped = _strip_accents(company)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]+", " ", stripped.casefold())).strip()


def normalize_jd_for_dedup(raw_jd: str | None) -> str:
    if not raw_jd:
        return ""
    cleaned = clean_jd_text(raw_jd)
    return re.sub(r"\s+", " ", cleaned).strip().casefold()


def compute_jd_hash(raw_jd: str | None) -> str | None:
    """Retorna SHA-256 da ``raw_jd`` normalizada quando comprimento >= 200 chars."""
    normalized = normalize_jd_for_dedup(raw_jd)
    if len(normalized) < _MIN_DEDUP_JD_CHARS:
        return None
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def find_exact_jd_duplicate(
    repository: JobRepository,
    *,
    job_id: str,
    company: str | None,
    raw_jd: str | None,
) -> JobPosting | None:
    """Procura vaga ativa/avançada distinta com mesma empresa normalizada e SHA-256 exato da JD."""
    company_norm = normalize_company_for_dedup(company)
    if not company_norm:
        return None
    jd_hash = compute_jd_hash(raw_jd)
    if jd_hash is None:
        return None
    if not hasattr(repository, "list_by_status"):
        return None

    existing_jobs = repository.list_by_status(*_DEDUP_ACTIVE_STATUSES)
    matches: list[JobPosting] = []
    for existing in existing_jobs:
        if existing.id == job_id:
            continue
        if normalize_company_for_dedup(existing.company) != company_norm:
            continue
        if compute_jd_hash(existing.raw_jd) == jd_hash:
            matches.append(existing)

    if not matches:
        return None

    matches.sort(
        key=lambda j: (_DEDUP_STATUS_PRIORITY.get(j.status, 0), j.created_at),
        reverse=True,
    )
    return matches[0]


def _prepend_missing_lines(cleaned_jd: str, extra_lines: list[str]) -> str:
    jd_norm = _norm_simple(cleaned_jd)
    missing: list[str] = []
    for line in extra_lines:
        line_norm = _norm_simple(line)
        if line_norm and line_norm not in jd_norm:
            missing.append(line)
    if not missing:
        return cleaned_jd
    return clean_jd_text("\n".join(missing) + "\n\n" + cleaned_jd)


def _extract_title_company_dom(
    soup: BeautifulSoup, platform: SourcePlatform
) -> tuple[str | None, str | None]:
    if platform is SourcePlatform.GLASSDOOR:
        gd_title_selectors: tuple[str, ...] = (
            "h1[id^='jd-job-title']",
            "h1[data-test='job-title']",
            "[data-test='job-title']",
            "h1",
        )
        gd_company_selectors: tuple[str, ...] = (
            "[data-test='employer-name']",
            "[class*='EmployerProfile_employerName__']",
            "[class*='EmployerProfile_employerName']",
            "[class*='EmployerProfile_employerNameHeading']",
        )
        for header_sel in _GLASSDOOR_HEADER_SELECTORS:
            header = soup.select_one(header_sel)
            if header is not None:
                title = _first_text(header, gd_title_selectors)
                company = _first_text(header, gd_company_selectors)
                if title or company:
                    return title, company
        title = _first_text(soup, gd_title_selectors, skip_banner=True)
        company = _first_text(soup, gd_company_selectors, skip_banner=True)
        return title, company

    title_selectors: tuple[str, ...] = (
        ".job-details-jobs-unified-top-card__job-title",
        "h1.top-card-layout__title",
        "h1[id^='jd-job-title']",
        "h1[data-test='job-title']",
        "[data-test='job-title']",
        "[data-testid='jobsearch-JobInfoHeader-title']",
        "h1[data-testid='job-name']",
        "h1",
    )
    company_selectors: tuple[str, ...] = (
        ".job-details-jobs-unified-top-card__company-name",
        "a.topcard__org-name-link",
        ".topcard__flavor",
        "[data-test='employer-name']",
        "[class*='EmployerProfile_employerName__']",
        "[class*='EmployerProfile_employerName']",
        "[data-testid='inlineHeader-companyName']",
        "[data-company-name='true']",
        "[data-testid='company-name']",
    )
    title = _first_text(soup, title_selectors, skip_banner=True)
    company = _first_text(soup, company_selectors, skip_banner=True)
    return title, company


def _first_text(
    soup: Any,
    selectors: tuple[str, ...],
    *,
    skip_banner: bool = False,
) -> str | None:
    for sel in selectors:
        nodes = soup.select(sel) if skip_banner else [soup.select_one(sel)]
        for node in nodes:
            if node is None:
                continue
            if skip_banner and node.find_parent(attrs={"role": "banner"}) is not None:
                continue
            txt = " ".join(node.get_text(" ", strip=True).split())
            if txt:
                return txt
    return None


def _fallback_page_title(soup: BeautifulSoup) -> str | None:
    if soup.title and soup.title.string:
        raw = " ".join(soup.title.string.split())
        return re.split(r"\s+[|\-–—]\s+(?:LinkedIn|Glassdoor|Indeed|Gupy).*$", raw, flags=re.I)[0]
    return None


def _clean_meta(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned[:240] if cleaned else None


_TITLE_WORK_MODE_SUFFIX_RE = re.compile(
    r"(?:\s*(?:[-–—|]\s*|\(\s*|\[\s*)"
    r"(?:100%\s*)?(?:remote\s+work|trabalho\s+remoto|work\s+from\s+home|full(?:y)?\s+remote)"
    r"\s*[\)\]]?)+$",
    re.IGNORECASE,
)

_TITLE_NON_COMPANY_TOKENS: frozenset[str] = frozenset(
    {
        "python", "go", "golang", "java", "node", "nodejs", "react", "typescript",
        "javascript", "aws", "gcp", "azure", "sql", "docker", "kubernetes", "php",
        "ruby", "rust", "angular", "vue", "django", "fastapi", "flask", "spring",
        "backend", "back-end", "frontend", "front-end", "fullstack", "full-stack",
        "devops", "sre", "cloud", "data", "dados", "ai", "ia", "ml", "qa",
        "mobile", "web", "api", "erp", "sap", "crm", "agro",
        "junior", "júnior", "jr", "pleno", "pl", "mid", "senior", "sênior", "sr",
        "staff", "lead", "intern", "estágio", "estagio", "trainee",
        "dev", "developer", "engineer", "engenheiro", "desenvolvedor", "analista",
        "software", "systems", "sistemas", "remoto", "remote", "híbrido", "hybrid",
        "presencial", "pcd", "exclusiva", "exclusivo", "afirmativa", "afirmativo",
        "deficiencia", "deficiência",
    }
)


_TITLE_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "o", "e", "ou", "de", "da", "do", "das", "dos", "em", "na", "no",
        "para", "com", "and", "or", "of", "the", "in", "for", "with",
    }
)


def _norm_simple(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9à-ÿ\s]+", " ", value.casefold())).strip()


def _tail_looks_like_company(tail_clean: str) -> bool:
    tail_norm = _norm_simple(tail_clean)
    if not tail_norm:
        return False
    words = tail_norm.split()
    if not (1 <= len(words) <= 10):
        return False
    meaningful = [w for w in words if w not in _TITLE_STOPWORDS]
    if not meaningful:
        return False
    alpha_words = [w for w in meaningful if not w.isdigit()]
    if alpha_words and all(w in _TITLE_NON_COMPANY_TOKENS for w in alpha_words):
        return False
    return True


def _clean_title_and_company(
    raw_title: str | None,
    raw_company: str | None,
) -> tuple[str | None, str | None]:
    """Higieniza título e empresa extraídos, removendo tags de modalidade e '| Empresa'."""
    title = _clean_meta(raw_title)
    company = _clean_company(raw_company)
    if not title:
        return None, company

    title = _LEADING_NOTIF_COUNT_RE.sub("", title).strip()
    title = _PLATFORM_TITLE_SUFFIX_RE.sub("", title).strip()
    title = _TITLE_WORK_MODE_SUFFIX_RE.sub("", title).strip(" \t-–—|")

    # Trata padrão "Cargo | Empresa" (comum no LinkedIn/Gupy)
    if " | " in title:
        head, tail = title.rsplit(" | ", 1)
        head_clean = head.strip()
        tail_clean = tail.strip()
        tail_norm = _norm_simple(tail_clean)
        comp_norm = _norm_simple(company)
        if head_clean and tail_norm:
            matches_company = bool(
                comp_norm
                and (
                    tail_norm == comp_norm
                    or (len(tail_norm) >= 3 and (comp_norm.startswith(tail_norm) or tail_norm.startswith(comp_norm)))
                )
            )
            looks_like_company = company is None and _tail_looks_like_company(tail_clean)
            if matches_company:
                title = head_clean
            elif looks_like_company:
                title = head_clean
                company = _clean_company(tail_clean)

    return _clean_meta(title), company


def _clean_company(value: str | None) -> str | None:
    cleaned = _clean_meta(value)
    if not cleaned:
        return None
    # Remove nota agregada do Glassdoor anexada ao nome (ex.: "Insi 4,2" -> "Insi").
    cleaned = _GLASSDOOR_RATING_SUFFIX_RE.sub("", cleaned).strip()
    return cleaned or None


# --------------------------------------------------------------------------- #
# Extrator Playwright com perfil persistente
# --------------------------------------------------------------------------- #
class JDExtractor:
    """Extrai descrições de vagas usando Chromium com sessão persistente."""

    def __init__(
        self,
        settings: Settings,
        *,
        challenge_timeout_s: float = DEFAULT_CHALLENGE_TIMEOUT_SECONDS,
        challenge_poll_interval_s: float = DEFAULT_CHALLENGE_POLL_INTERVAL_SECONDS,
    ) -> None:
        self._settings = settings
        self._challenge_timeout_s = challenge_timeout_s
        self._challenge_poll_interval_s = challenge_poll_interval_s

    async def run(
        self,
        repository: JobRepository,
        *,
        max_jobs: int | None = None,
        headless: bool | None = None,
        job_id: str | None = None,
    ) -> ExtractionReport:
        started = time.perf_counter()
        report = ExtractionReport()
        if job_id is not None:
            job = repository.get_job(job_id)
            if job is None:
                raise ValueError(f"Vaga não encontrada para fetch-jd: {job_id!r}")
            pending = [job]
        else:
            pending = repository.list_pending_jd_extraction(limit=max_jobs)
        report.jobs_pending = len(pending)
        if not pending:
            logger.info("nenhuma vaga NEW pendente de extração de JD")
            return report

        use_headless = self._settings.HEADLESS if headless is None else headless
        exec_path = self._settings.CHROMIUM_EXECUTABLE_PATH
        executable = str(exec_path) if exec_path and exec_path.exists() else None
        if exec_path and not exec_path.exists():
            logger.warning(
                "CHROMIUM_EXECUTABLE_PATH não encontrado; usando Chromium padrão do Playwright",
                extra={"configured_path": str(exec_path)},
            )

        self._settings.CHROMIUM_USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
        logger.info(
            "iniciando extração de JDs com Chromium persistente",
            extra={
                "pending": len(pending),
                "headless": use_headless,
                "user_data_dir": str(self._settings.CHROMIUM_USER_DATA_DIR),
                "executable_path": executable or "playwright-default",
            },
        )

        from src.browser_cdp import resolve_active_cdp_url

        cdp_url = resolve_active_cdp_url(self._settings)
        async with async_playwright() as pw:
            if cdp_url:
                logger.info(
                    "conectando extração de JDs via CDP externo",
                    extra={"pending": len(pending), "cdp_url": cdp_url},
                )
                browser = await pw.chromium.connect_over_cdp(cdp_url)
                context = (
                    browser.contexts[0]
                    if browser.contexts
                    else await browser.new_context(
                        viewport={"width": 1366, "height": 900},
                        locale="pt-BR",
                        timezone_id="America/Sao_Paulo",
                    )
                )
                try:
                    await self._process_batch(
                        context, pending, repository, report, cdp_mode=True
                    )
                finally:
                    await browser.close()
            else:
                try:
                    context = await pw.chromium.launch_persistent_context(
                        user_data_dir=str(self._settings.CHROMIUM_USER_DATA_DIR),
                        executable_path=executable,
                        headless=use_headless,
                        viewport={"width": 1366, "height": 900},
                        locale="pt-BR",
                        timezone_id="America/Sao_Paulo",
                        ignore_default_args=["--enable-automation"],
                        args=["--disable-blink-features=AutomationControlled"],
                    )
                except PlaywrightError as exc:
                    logger.critical(
                        "falha ao abrir perfil persistente do Chromium "
                        "(verifique se outra janela já usa CHROMIUM_USER_DATA_DIR)",
                        extra={
                            "user_data_dir": str(self._settings.CHROMIUM_USER_DATA_DIR),
                            "error": str(exc),
                        },
                    )
                    raise

                try:
                    await self._process_batch(
                        context, pending, repository, report, cdp_mode=False
                    )
                finally:
                    await context.close()

        report.duration_s = round(time.perf_counter() - started, 3)
        return report

    async def _process_batch(
        self,
        context: BrowserContext,
        jobs: list[JobPosting],
        repository: JobRepository,
        report: ExtractionReport,
        *,
        cdp_mode: bool = False,
    ) -> None:
        if cdp_mode:
            candidate_pages = [
                p for p in context.pages if not p.url.startswith(("file://", "data:"))
            ]
            page = candidate_pages[0] if candidate_pages else await context.new_page()
        else:
            page = context.pages[0] if context.pages else await context.new_page()

        for index, job in enumerate(jobs):
            if index > 0:
                delay = random.uniform(
                    self._settings.SCRAPER_MIN_DELAY_SECONDS,
                    self._settings.SCRAPER_MAX_DELAY_SECONDS,
                )
                logger.debug("aguardando delay anti-bloqueio", extra={"delay_s": round(delay, 2)})
                await asyncio.sleep(delay)

            try:
                extracted = await self._scrape_job_page(page, job)
            except AuthBlockError as exc:
                report.aborted_by_auth_block = True
                report.auth_block_reason = exc.reason
                logger.critical(
                    "BLOQUEIO DE LOGIN/CAPTCHA DETECTADO — abortando extração sem marcar erro "
                    "definitivo na vaga. Reautentique manualmente o perfil Chromium "
                    f"(ex.: chromium --user-data-dir={self._settings.CHROMIUM_USER_DATA_DIR!s} "
                    "--password-store=basic).",
                    extra={
                        "job_id": job.id,
                        "canonical_url": job.canonical_url,
                        "final_url": exc.url,
                        "reason": exc.reason,
                    },
                )
                break
            except (PlaywrightTimeoutError, PlaywrightError, ValueError) as exc:
                report.jobs_failed += 1
                repository.update_status(job.id, JobStatus.ERROR, error=str(exc)[:500])
                logger.error(
                    "falha ao extrair JD da vaga",
                    extra={
                        "job_id": job.id,
                        "canonical_url": job.canonical_url,
                        "error": str(exc),
                    },
                )
                page = await self._reset_page(context, page, cdp_mode=cdp_mode)
                continue

            if extracted.expired:
                if extracted.title or extracted.company:
                    repository.update_details(
                        job.id,
                        title=extracted.title,
                        company=extracted.company,
                        posted_at=extracted.posted_at,
                        posted_at_source=extracted.posted_at_source,
                        expires_at=extracted.expires_at,
                    )
                elif extracted.posted_at or extracted.expires_at:
                    repository.update_job_dates(
                        job.id,
                        posted_at=extracted.posted_at,
                        posted_at_source=extracted.posted_at_source,
                        expires_at=extracted.expires_at,
                    )
                repository.update_status(job.id, JobStatus.EXPIRED)
                report.jobs_expired += 1
                logger.info(
                    "vaga encerrada detectada",
                    extra={
                        "job_id": job.id,
                        "canonical_url": job.canonical_url,
                        "reason": extracted.expired_reason,
                        "posted_at": extracted.posted_at,
                        "posted_at_source": extracted.posted_at_source,
                    },
                )
                continue

            effective_title = extracted.title or job.title
            excluded = match_excluded_title(
                effective_title, self._settings.TITLE_EXCLUDE_PATTERNS
            )
            not_included = bool(
                effective_title
                and not matches_included_title(
                    effective_title, self._settings.TITLE_INCLUDE_PATTERNS
                )
            )
            if excluded is not None or not_included:
                if excluded is not None:
                    matched_term, matched_pattern = excluded
                    note = (
                        f"Descarte automático por título na extração: termo {matched_term!r} "
                        f"(regex: {matched_pattern})"
                    )
                else:
                    matched_term = "OUT_OF_AREA"
                    note = (
                        f"Descarte automático por título fora da área (TITLE_INCLUDE_PATTERNS): "
                        f"{effective_title!r}"
                    )
                repository.save_extracted_jd(
                    job.id,
                    raw_jd=extracted.raw_jd,
                    title=extracted.title,
                    company=extracted.company,
                    status=JobStatus.TRIAGED_OUT,
                    match_score=0.0,
                    triage_reasoning=note,
                    posted_at=extracted.posted_at,
                    posted_at_source=extracted.posted_at_source,
                    expires_at=extracted.expires_at,
                )
                report.jobs_triaged_out_title += 1
                logger.info(
                    "vaga descartada preventivamente pelo título (TRIAGED_OUT)",
                    extra={
                        "job_id": job.id,
                        "platform": job.source_platform.value,
                        "title": effective_title,
                        "company": extracted.company,
                        "matched_term": matched_term,
                    },
                )
                continue

            effective_company = extracted.company or job.company
            duplicate = find_exact_jd_duplicate(
                repository,
                job_id=job.id,
                company=effective_company,
                raw_jd=extracted.raw_jd,
            )
            if duplicate is not None:
                dup_note = (
                    f"Duplicata exata da vaga {duplicate.id[:12]} ({duplicate.status.value})"
                )
                repository.save_extracted_jd(
                    job.id,
                    raw_jd=extracted.raw_jd,
                    title=extracted.title,
                    company=extracted.company,
                    status=JobStatus.TRIAGED_OUT,
                    match_score=0.0,
                    triage_reasoning=dup_note,
                    posted_at=extracted.posted_at,
                    posted_at_source=extracted.posted_at_source,
                    expires_at=extracted.expires_at,
                )
                report.jobs_deduplicated += 1
                logger.info(
                    "vaga duplicada exata descartada na extração (TRIAGED_OUT)",
                    extra={
                        "job_id": job.id,
                        "duplicate_of": duplicate.id,
                        "duplicate_status": duplicate.status.value,
                        "company": effective_company,
                    },
                )
                continue

            repository.save_extracted_jd(
                job.id,
                raw_jd=extracted.raw_jd,
                title=extracted.title,
                company=extracted.company,
                posted_at=extracted.posted_at,
                posted_at_source=extracted.posted_at_source,
                expires_at=extracted.expires_at,
            )
            report.jobs_fetched += 1
            logger.info(
                "JD extraída com sucesso",
                extra={
                    "job_id": job.id,
                    "platform": job.source_platform.value,
                    "title": extracted.title,
                    "company": extracted.company,
                    "jd_chars": len(extracted.raw_jd),
                    "posted_at": extracted.posted_at,
                    "posted_at_source": extracted.posted_at_source,
                    "expires_at": extracted.expires_at,
                },
            )

    async def _wait_for_cloudflare_challenge(self, page: Page) -> None:
        """Espera ativa (até ``challenge_timeout_s``, checando a cada ``challenge_poll_interval_s``)
        quando o título corresponde a um desafio transitório do Cloudflare."""
        deadline = time.monotonic() + self._challenge_timeout_s
        waited = False

        while True:
            if is_hard_auth_redirect(page.url):
                return

            title = await _safe_page_title(page)
            # title is None significa que a página está em plena navegação pós-challenge.
            if title is not None and not is_transient_cloudflare_title(title):
                if waited:
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=5_000)
                    except PlaywrightTimeoutError:
                        pass
                    await page.wait_for_timeout(500)
                    logger.info(
                        "desafio Cloudflare superado automaticamente",
                        extra={"url": page.url, "new_title": await _safe_page_title(page)},
                    )
                return

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return

            if not waited:
                logger.info(
                    "desafio transitório Cloudflare detectado; aguardando resolução automática",
                    extra={
                        "url": page.url,
                        "title": title,
                        "timeout_s": self._challenge_timeout_s,
                    },
                )
                waited = True

            await asyncio.sleep(min(self._challenge_poll_interval_s, remaining))

    async def _scrape_job_page(self, page: Page, job: JobPosting) -> ExtractedJobPage:
        parsed_url = urlsplit(job.canonical_url)
        if parsed_url.scheme.lower() not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError(f"canonical_url inválida (esperado http/https absoluto): {job.canonical_url}")

        response = await page.goto(
            job.canonical_url,
            wait_until="domcontentloaded",
            timeout=self._settings.SCRAPER_NAV_TIMEOUT_MS,
        )
        http_status = response.status if response is not None else None

        await self._wait_for_cloudflare_challenge(page)

        # Aguarda estabilização curta para SPAs (LinkedIn/Gupy/Glassdoor), sem travar em websockets.
        try:
            await page.wait_for_load_state("networkidle", timeout=4_000)
        except PlaywrightTimeoutError:
            pass
        await page.wait_for_timeout(800)

        await _click_expand_buttons(page)

        final_url = page.url
        page_title = await _safe_page_title(page) or ""
        probes = await _probe_dom(page)
        html = await page.content()

        raw_jd, title, company = extract_job_content_from_html(
            html, platform=job.source_platform
        )
        visible_body = clean_jd_text(probes.get("body_text") or raw_jd)
        banner_text = str(probes.get("banner_text") or "")
        posted_at, posted_at_source, expires_at = extract_job_dates_from_html(
            html,
            platform=job.source_platform,
            banner_text=banner_text,
            visible_text=visible_body,
        )

        block_reason = detect_auth_block(
            final_url=final_url,
            page_title=page_title,
            visible_text=visible_body,
            has_captcha_widget=bool(probes.get("has_captcha")),
            has_login_form=bool(probes.get("has_login_form")),
            extracted_jd_len=len(raw_jd),
        )
        host_slug = (urlsplit(final_url).hostname or "unknown").replace(":", "_")
        logger.debug(
            "scrape página concluído",
            extra={
                "job_id": job.id,
                "canonical_url": job.canonical_url,
                "final_url": final_url,
                "http_status": http_status,
                "page_title": page_title,
                "raw_jd_chars": len(raw_jd),
                "extracted_title": title,
                "extracted_company": company,
                "has_captcha": bool(probes.get("has_captcha")),
                "has_login_form": bool(probes.get("has_login_form")),
                "block_reason": block_reason,
            },
        )
        if block_reason is not None:
            save_session_artifact(
                f"{job.id[:12]}_jd_blocked_{host_slug}.json",
                {
                    "job_id": job.id,
                    "canonical_url": job.canonical_url,
                    "final_url": final_url,
                    "http_status": http_status,
                    "page_title": page_title,
                    "block_reason": block_reason,
                    "probes": probes,
                    "visible_body_excerpt": visible_body[:3000],
                },
            )
            raise AuthBlockError(block_reason, url=final_url)

        expired_reason = detect_expired_job(
            visible_body,
            http_status=http_status,
            banner_text=banner_text,
        )
        if expired_reason is not None:
            return ExtractedJobPage(
                raw_jd=raw_jd,
                title=title,
                company=company,
                expired=True,
                expired_reason=expired_reason,
                posted_at=posted_at,
                posted_at_source=posted_at_source,
                expires_at=expires_at,
            )

        if http_status is not None and http_status >= 400 and len(raw_jd) < _MIN_JD_CHARS:
            save_session_artifact(
                f"{job.id[:12]}_jd_http_{http_status}_{host_slug}.json",
                {
                    "job_id": job.id,
                    "canonical_url": job.canonical_url,
                    "final_url": final_url,
                    "http_status": http_status,
                    "page_title": page_title,
                    "raw_jd_chars": len(raw_jd),
                    "probes": probes,
                    "visible_body_excerpt": visible_body[:3000],
                },
            )
            raise ValueError(f"HTTP {http_status} ao carregar página da vaga ({final_url})")

        if len(raw_jd) < _MIN_JD_CHARS:
            save_session_artifact(
                f"{job.id[:12]}_jd_short_{host_slug}.json",
                {
                    "job_id": job.id,
                    "canonical_url": job.canonical_url,
                    "final_url": final_url,
                    "http_status": http_status,
                    "page_title": page_title,
                    "raw_jd_chars": len(raw_jd),
                    "probes": probes,
                    "visible_body_excerpt": visible_body[:3000],
                },
            )
            raise ValueError(
                f"descrição extraída muito curta ({len(raw_jd)} caracteres) em {final_url}"
            )

        return ExtractedJobPage(
            raw_jd=raw_jd,
            title=title,
            company=company,
            posted_at=posted_at,
            posted_at_source=posted_at_source,
            expires_at=expires_at,
        )

    @staticmethod
    async def _reset_page(
        context: BrowserContext, page: Page, *, cdp_mode: bool = False
    ) -> Page:
        if cdp_mode:
            try:
                await page.goto("about:blank", wait_until="domcontentloaded", timeout=5_000)
            except PlaywrightError:
                pass
            return page
        # Abre a nova aba antes de fechar a atual para impedir que o Chromium
        # encerre a janela/contexto ao fechar a última aba restante.
        new_page = await context.new_page()
        try:
            await page.close()
        except PlaywrightError:
            pass
        return new_page


async def _safe_page_title(page: Page) -> str | None:
    """Lê ``page.title()`` tolerando destruição transitória de contexto em redirecionamentos."""
    try:
        return await page.title()
    except PlaywrightError:
        return None


async def _click_expand_buttons(page: Page) -> None:
    for selector in _EXPAND_SELECTORS:
        try:
            locator = page.locator(selector).first
            if await locator.is_visible(timeout=250):
                await locator.click(timeout=1_000)
                await page.wait_for_timeout(300)
        except PlaywrightError:
            continue


async def _probe_dom(page: Page) -> dict[str, Any]:
    """Coleta sinais do DOM renderizado (widgets de CAPTCHA/login e banners de alerta)."""
    return await page.evaluate(
        """() => {
            const hasCaptcha = Boolean(
                document.querySelector(
                    "#px-captcha, #cf-challenge-running, " +
                    "iframe[src*='recaptcha'], iframe[src*='hcaptcha'], " +
                    "iframe[src*='challenges.cloudflare.com']"
                )
            );
            const hasLoginForm = Boolean(
                document.querySelector(
                    "input[name='session_password'], form[action*='/login'], " +
                    "form[action*='/checkpoint'], input[type='password']"
                )
            );
            const banners = Array.from(
                document.querySelectorAll(
                    "[role='alert'], .artdeco-inline-feedback, " +
                    ".jobs-details-top-card__apply-error, [data-test='expired-job-banner'], " +
                    "[data-test*='expired' i], [class*='ExpiredJob']"
                )
            ).map(el => el.innerText || "").join("\\n");

            const bodyText = document.body ? (document.body.innerText || "") : "";
            return {
                has_captcha: hasCaptcha,
                has_login_form: hasLoginForm,
                banner_text: banners,
                body_text: bodyText.slice(0, 8000),
            };
        }"""
    )


async def fetch_pending_jds(
    *,
    settings: Settings,
    repository: JobRepository,
    max_jobs: int | None = None,
    headless: bool | None = None,
    job_id: str | None = None,
) -> ExtractionReport:
    """Entry-point funcional da Fase 2.1."""
    extractor = JDExtractor(settings)
    return await extractor.run(
        repository,
        max_jobs=max_jobs,
        headless=headless,
        job_id=job_id,
    )
