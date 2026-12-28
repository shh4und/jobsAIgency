"""Extração, resolução e normalização de links de e-mails de alerta de vagas.

Pipeline por e-mail:

1. ``extract_links`` / ``should_discard_url``: coleta ``<a href>`` http(s) e
   aplica descarte preventivo por domínio/regex/path ANTES de qualquer requisição
   HTTP (agregadores de baixo sinal, redes sociais, configurações/unsubscribe,
   paths genéricos de listagem/busca e URLs não-vaga do Glassdoor/LinkedIn).
2. ``LinkResolver.resolve``: segue redirecionamentos (301/302/303/307/308 e
   ``<meta refresh>``) com ``httpx.AsyncClient``, timeouts explícitos, retry com
   backoff para falhas transitórias e desembrulho de authwall do LinkedIn.
   Reaplica o descarte preventivo a cada hop antes de disparar GET.
   URLs que já são reconhecidamente de vaga são canonicalizadas localmente,
   sem requisição de rede.
3. ``canonicalize_url``: remove parâmetros de rastreamento e aplica regras
   específicas por plataforma para gerar uma ``canonical_url`` estável.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from types import TracebackType
from typing import Self
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

from src.agent.ats_playbooks import match_ats_family
from src.config import (
    Settings,
    SourcePlatform,
    match_excluded_title,
    matches_included_title,
    normalize_platform,
)

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Regras de filtragem preventiva (zero rede)
# --------------------------------------------------------------------------- #
_LOW_SIGNAL_AGGREGATOR_HOSTS: tuple[str, ...] = (
    "trabajo.org",
    "bebee.com",
    "jooble.org",
    "neuvoo.com",
)

_BLOCKED_HOSTS: tuple[str, ...] = (
    *_LOW_SIGNAL_AGGREGATOR_HOSTS,
    "facebook.com", "fb.com", "fb.me", "instagram.com", "twitter.com", "x.com",
    "t.co", "youtube.com", "youtu.be", "tiktok.com", "pinterest.com", "threads.net",
    "whatsapp.com", "wa.me", "t.me", "discord.gg", "apps.apple.com",
    "itunes.apple.com", "play.google.com", "apps.microsoft.com",
    "support.google.com", "accounts.google.com", "policies.google.com",
    "mercadopago.com.br", "mercadolivre.com.br", "mercadolivre.com",
    "pulses.com.br", "cts.indeed.com",
    "github.com", "zendesk.com",
)

# Regex preventivo para paths genéricos de busca/listagem, alertas e área logada.
_DISCARD_PATH_RE = re.compile(
    r"(?:"
    r"/(?:alerts|manage-alerts|alert-settings|email-settings)(?:/|$)"
    r"|/jobs/search(?:-results)?(?:/|$)"
    r"|/empregos-"
    r"|/vagas-"
    r"|/member(?:/|$)"
    r"|/vaga/[^?#]*-srch_"
    r"|/indeedapply/confirmemail/"
    r"|/cmp(?:/|$)"
    r"|/candidates(?:/|$)"
    r")",
    re.IGNORECASE,
)

# Tokens de caminho/query (segmentados por / _ . = & ?) que indicam link institucional.
_BLOCKED_PATH_TOKENS: frozenset[str] = frozenset({
    "unsubscribe", "unsub", "optout", "opt-out", "descadastrar", "descadastro",
    "preferences", "preferencias", "psettings", "settings", "configuracoes",
    "privacy", "privacidade", "legal", "terms", "termos", "cookies", "cookie-policy",
    "email-settings", "alert-settings", "manage-alerts", "jobalerts", "savedsearches",
    "applyconfirmation", "apply-confirmation",
})

# Frases no texto âncora (multi-palavra para não descartar vagas como "Analista de Suporte").
_BLOCKED_ANCHOR_PHRASES: tuple[str, ...] = (
    "unsubscribe", "cancelar inscri", "descadastr", "cancelar o recebimento",
    "gerenciar alerta", "gerenciar seus alertas", "manage alert", "manage your alert",
    "alert settings", "configurações de alerta", "configurações de e-mail",
    "configurações de email", "email settings", "email preferences",
    "preferências de e-mail", "preferências de email", "privacy policy",
    "política de privacidade", "termos de uso", "terms of service", "terms of use",
    "help center", "central de ajuda", "baixe o app", "download the app",
    "baixar o aplicativo", "view in browser", "ver no navegador",
)

# Parâmetros de rastreamento removidos de qualquer URL.
_TRACKING_PARAMS: frozenset[str] = frozenset({
    "trk", "trkinfo", "trkemail", "refid", "trackingid", "lipi", "midtoken", "midsig",
    "eid", "otptoken", "ssid", "messageid", "senderid", "lgtrk", "alertaction",
    "fbclid", "gclid", "dclid", "msclkid", "yclid", "igshid", "mkt_tok", "_hsenc",
    "_hsmi", "mc_cid", "mc_eid", "ref", "referer", "referrer", "src", "source",
    "origin", "campaign", "cmp", "clickid", "click_id", "si", "tk",
    "sc_src", "sc_lid", "sc_uid", "sc_llid", "sc_eh", "jobboardsource",
})
# Obs.: a lista genérica é conservadora de propósito (ATSs desconhecidos podem usar
# nomes como "id", "s" ou "guid" para identificar a vaga). Plataformas conhecidas
# usam allowlist em _PLATFORM_QUERY_ALLOWLIST.
_TRACKING_PREFIXES: tuple[str, ...] = (
    "utm_", "trk", "mc_", "_hs", "hsa_", "pk_", "matomo_", "ga_", "_ga", "vero_", "oly_",
)

# Parâmetros que identificam a vaga e são os ÚNICOS mantidos por plataforma.
_PLATFORM_QUERY_ALLOWLIST: dict[str, frozenset[str]] = {
    SourcePlatform.LINKEDIN: frozenset(),
    SourcePlatform.INDEED: frozenset({"jk"}),
    SourcePlatform.GLASSDOOR: frozenset({"jl", "joblistingid"}),
    SourcePlatform.GUPY: frozenset(),
}

# Plataformas com heurística estrita em is_job_url (seguras para atalho local sem rede)
_STRICT_JOB_URL_PLATFORMS: frozenset[str] = frozenset(
    {
        SourcePlatform.LINKEDIN,
        SourcePlatform.GLASSDOOR,
        SourcePlatform.INDEED,
        SourcePlatform.GUPY,
        SourcePlatform.NERDIN,
    }
)

# Camada 2: dicionário curado de job boards e ATS populares (mais específicos primeiro)
_CURATED_PLATFORM_DOMAINS: tuple[tuple[str, str], ...] = (
    ("pandape.infojobs.com.br", "pandape"),
    ("pandape.com", "pandape"),
    ("lever.co", "lever"),
    ("myworkdayjobs.com", "workday"),
    ("workday.com", "workday"),
    ("bamboohr.com", "bamboohr"),
    ("smartrecruiters.com", "smartrecruiters"),
    ("recruitee.com", "recruitee"),
    ("breezy.hr", "breezy"),
    ("vagas.com.br", "vagas"),
    ("programathor.com.br", "programathor"),
    ("trampos.co", "trampos"),
    ("coodesh.com", "coodesh"),
    ("revelo.com.br", "revelo"),
    ("revelo.com", "revelo"),
    ("remotar.com.br", "remotar"),
    ("kenoby.com", "kenoby"),
    ("compleo.com.br", "compleo"),
    ("abler.com.br", "abler"),
    ("abler.in", "abler"),
    ("quickin.io", "quickin"),
    ("empregos.com.br", "empregos"),
    ("bairesdev.com", "bairesdev"),
    ("wellfound.com", "wellfound"),
    ("angel.co", "wellfound"),
    ("workatastartup.com", "workatastartup"),
    ("catho.com.br", "catho"),
    ("jobbol.com.br", "jobbol"),
    ("infojobs.com.br", "infojobs"),
    ("infojobs.net", "infojobs"),
    ("geekhunter.com.br", "geekhunter"),
    ("geekhunter.com", "geekhunter"),
    ("inhire.com.br", "inhire"),
    ("inhire.app", "inhire"),
    ("solides.com.br", "solides"),
    ("github.com", "github"),
    ("zendesk.com", "zendesk"),
    ("starred.com", "starred"),
)

_MULTI_PART_PUBLIC_SUFFIXES: tuple[str, ...] = (
    ".com.br",
    ".org.br",
    ".net.br",
    ".gov.br",
    ".edu.br",
    ".co.uk",
    ".org.uk",
    ".com.au",
    ".co.nz",
    ".com.ar",
    ".com.mx",
    ".com.co",
    ".com.pt",
    ".co.jp",
    ".co.in",
)

_GENERIC_SUBDOMAINS: frozenset[str] = frozenset(
    {
        "www",
        "jobs",
        "careers",
        "carreiras",
        "apply",
        "boards",
        "job-boards",
        "portal",
        "vagas",
        "candidate",
        "candidato",
        "app",
        "m",
        "br",
        "en",
        "pt",
        "go",
        "hire",
        "hiring",
        "join",
        "talent",
        "talentos",
        "recruiting",
        "trabalheconosco",
    }
)
_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")

_LINKEDIN_JOB_ID_RE = re.compile(r"/jobs/view/(?:[^/?#]*?-)?(\d{6,})(?=/|$)")
_GUPY_JOB_RE = re.compile(r"^/jobs?/[^/]+")
_WORKABLE_JOB_PATH_RE = re.compile(r"(?:^|/[^/]+)/j/[^/]+", re.IGNORECASE)
_INHIRE_CAREERS_LISTING_RE = re.compile(r"/carreiras(?:/[^/]+(?:/vagas)?)?", re.IGNORECASE)
_META_REFRESH_RE = re.compile(
    rb"""<meta[^>]+http-equiv\s*=\s*["']?refresh["']?[^>]*content\s*=\s*["']?\s*\d+\s*;\s*url\s*=\s*([^"'>\s]+)""",
    re.IGNORECASE,
)
_TOKEN_SPLIT_RE = re.compile(r"[/_.=&?]+")

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_RETRYABLE_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})
_META_REFRESH_SCAN_BYTES = 64 * 1024

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}


# --------------------------------------------------------------------------- #
# Tipos de resultado
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class ExtractedLink:
    url: str
    anchor_text: str


@dataclass(frozen=True, slots=True)
class ResolvedLink:
    original_url: str
    final_url: str | None
    canonical_url: str | None
    platform: str
    hops: int = 0
    status_code: int | None = None
    is_job: bool = False
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.canonical_url is not None


@dataclass(slots=True)
class HtmlResolutionResult:
    extracted: int = 0
    accepted: list[ResolvedLink] = field(default_factory=list)
    rejected: list[ResolvedLink] = field(default_factory=list)
    failed: list[ResolvedLink] = field(default_factory=list)

    @property
    def all_failed(self) -> bool:
        """Houve candidatos, mas nenhum foi resolvido (provável falha transitória)."""
        return bool(self.failed) and not self.accepted and not self.rejected


class ResolutionError(Exception):
    """Falha ao resolver um link, com a última URL conhecida na cadeia."""

    def __init__(
        self, message: str, *, last_url: str, status_code: int | None = None,
        retryable: bool = False, hops: int = 0,
    ) -> None:
        super().__init__(message)
        self.last_url = last_url
        self.status_code = status_code
        self.retryable = retryable
        self.hops = hops


# --------------------------------------------------------------------------- #
# Funções puras: extração, plataforma, descarte preventivo, canonicalização
# --------------------------------------------------------------------------- #
def _hostname(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.")


def _host_is(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _extract_domain_platform(host: str) -> str:
    """Camada 3: extrai slug de plataforma a partir do domínio registrável."""
    cleaned = host.strip().lower().rstrip(".")
    if not cleaned or cleaned == "localhost" or "." not in cleaned or ":" in cleaned:
        return SourcePlatform.OTHER
    if _IPV4_RE.fullmatch(cleaned):
        return SourcePlatform.OTHER

    base = cleaned
    stripped_suffix = False
    for suffix in _MULTI_PART_PUBLIC_SUFFIXES:
        if base.endswith(suffix) and len(base) > len(suffix):
            base = base[: -len(suffix)]
            stripped_suffix = True
            break
    if not stripped_suffix:
        parts = base.split(".")
        if len(parts) < 2:
            return SourcePlatform.OTHER
        base = ".".join(parts[:-1])

    labels = [lbl for lbl in base.split(".") if lbl]
    if not labels:
        return SourcePlatform.OTHER
    # O último rótulo antes do sufixo público é o domínio registrável (ex.: acme em jobs.acme.com.br)
    candidate = labels[-1]
    if candidate in _GENERIC_SUBDOMAINS and len(labels) >= 2:
        candidate = labels[-2]
    normalized = normalize_platform(candidate)
    return normalized if normalized else SourcePlatform.OTHER


def detect_platform(url: str) -> str:
    """Detecta a plataforma em 3 camadas: core/ATS_PLAYBOOKS -> dicionário curado -> domínio."""
    host = _hostname(url)
    # Camada 1a: plataformas core
    if _host_is(host, "linkedin.com") or host == "lnkd.in":
        return SourcePlatform.LINKEDIN
    if re.search(r"(^|\.)glassdoor\.[a-z.]+$", host):
        return SourcePlatform.GLASSDOOR
    if re.search(r"(^|\.)indeed\.[a-z.]+$", host):
        return SourcePlatform.INDEED
    if _host_is(host, "gupy.io"):
        return SourcePlatform.GUPY
    if _host_is(host, "nerdin.com.br"):
        return SourcePlatform.NERDIN

    # Camada 2 (curada, checada antes do playbook genérico para subdomínios como pandape.infojobs.com.br)
    for domain, slug in _CURATED_PLATFORM_DOMAINS:
        if _host_is(host, domain):
            return normalize_platform(slug)

    # Camada 1b: famílias ATS conhecidas (inclui embeds ?gh_jid= da Greenhouse)
    ats_family = match_ats_family(url)
    if ats_family:
        if ats_family == "smartapply":
            return SourcePlatform.INDEED
        return normalize_platform(ats_family)

    # Camada 3: extração automática pelo domínio registrável
    return _extract_domain_platform(host)


def _is_valid_glassdoor_job_url(url: str) -> bool:
    """No Glassdoor, aceita apenas ``/partner/jobListing.htm`` ou ``/job-listing/``
    acompanhados de ``jobListingId`` (ou seu alias ``jl``)."""
    parts = urlsplit(url)
    path = parts.path.lower()
    if not ("/partner/joblisting.htm" in path or "/job-listing/" in path):
        return False
    params = {k.lower(): v.strip() for k, v in parse_qsl(parts.query) if v.strip()}
    return bool(params.get("joblistingid") or params.get("jl"))


def should_discard_url(url: str) -> bool:
    """Descarte preventivo por domínio/regex/path antes de qualquer I/O HTTP."""
    target = _unwrap_redirect_wrapper(url) or url
    parts = urlsplit(target)
    host = _hostname(target)
    path = parts.path or "/"

    if any(_host_is(host, blocked) for blocked in _BLOCKED_HOSTS):
        return True

    if _DISCARD_PATH_RE.search(path):
        return True

    tokens = {t for t in _TOKEN_SPLIT_RE.split(f"{path}?{parts.query}".lower()) if t}
    if tokens & _BLOCKED_PATH_TOKENS:
        return True

    platform = detect_platform(target)
    if platform == SourcePlatform.GLASSDOOR:
        return not _is_valid_glassdoor_job_url(target)

    # No LinkedIn (exceto encurtador lnkd.in) só interessa /jobs/view/...
    if _host_is(host, "linkedin.com") and "/jobs/" not in path.lower():
        return True

    # No Indeed, descarta raiz vazia (ex.: https://www.indeed.com sem query).
    if platform == SourcePlatform.INDEED and path in ("", "/") and not parts.query:
        return True

    # No apply.workable.com, exige caminho de vaga específica (/j/<shortcode>).
    if host == "apply.workable.com" and not _WORKABLE_JOB_PATH_RE.search(path):
        return True

    # No InHire, descarta listagem genérica de carreiras sem slug de vaga após a empresa.
    if _host_is(host, "inhire.com.br"):
        clean_path = path.rstrip("/")
        if not clean_path or _INHIRE_CAREERS_LISTING_RE.fullmatch(clean_path):
            return True

    return False


def _is_tracking_param(name: str) -> bool:
    key = name.lower()
    return key in _TRACKING_PARAMS or key.startswith(_TRACKING_PREFIXES)


def canonicalize_url(url: str) -> str:
    """Normaliza a URL para deduplicação (sem tracking, fragmento ou porta padrão)."""
    parts = urlsplit(url.strip())
    scheme = "https" if parts.scheme.lower() in {"http", "https"} else parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")

    platform = detect_platform(url)
    query_pairs = parse_qsl(parts.query, keep_blank_values=False)

    if platform == SourcePlatform.LINKEDIN:
        job_id = _linkedin_job_id(path)
        if job_id:
            return f"https://www.linkedin.com/jobs/view/{job_id}"
    if platform == SourcePlatform.INDEED:
        jk = next((v for k, v in query_pairs if k.lower() in {"jk", "vjk"}), None)
        if jk:
            return urlunsplit(("https", netloc, "/viewjob", urlencode({"jk": jk}), ""))

    allow = _PLATFORM_QUERY_ALLOWLIST.get(platform)
    if allow is not None:
        kept = [(k, v) for k, v in query_pairs if k.lower() in allow]
    else:
        kept = [(k, v) for k, v in query_pairs if not _is_tracking_param(k)]
    query = urlencode(sorted(kept))
    return urlunsplit((scheme, netloc, path, query, ""))


def _linkedin_job_id(path: str) -> str | None:
    if match := _LINKEDIN_JOB_ID_RE.search(path):
        return match.group(1)
    return None


def is_job_url(canonical_url: str, platform: str | None = None) -> bool:
    """Heurística: a URL canônica aponta para uma vaga específica?"""
    parts = urlsplit(canonical_url)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return False
    if should_discard_url(canonical_url):
        return False
    platform = platform or detect_platform(canonical_url)
    path = parts.path.lower()
    query_keys = {k.lower() for k, _ in parse_qsl(parts.query)}
    match platform:
        case SourcePlatform.LINKEDIN:
            return bool(_LINKEDIN_JOB_ID_RE.search(parts.path))
        case SourcePlatform.INDEED:
            return "jk" in query_keys and path.startswith("/viewjob")
        case SourcePlatform.GLASSDOOR:
            return _is_valid_glassdoor_job_url(canonical_url)
        case SourcePlatform.GUPY:
            return bool(_GUPY_JOB_RE.match(path))
        case SourcePlatform.NERDIN:
            return "vaga" in path
        case _:
            return path not in {"", "/"}


def _is_blocked_anchor(text: str) -> bool:
    lowered = text.casefold()
    return any(phrase in lowered for phrase in _BLOCKED_ANCHOR_PHRASES)


_GENERIC_CTA_ANCHORS: frozenset[str] = frozenset({
    "ver vaga", "ver vagas", "ver todas as vagas", "ver mais vagas", "ver detalhes",
    "ver mais", "saiba mais", "candidatar-se", "candidatar-se agora",
    "candidatura rápida", "candidatura simplificada", "aplicar", "aplicar agora",
    "apply", "apply now", "easy apply", "quick apply", "view job", "view jobs",
    "view all jobs", "see job", "see more jobs", "see more", "read more",
    "learn more", "show more", "click here", "clique aqui", "open", "abrir",
    "visualizar", "detalhes", "acessar vaga", "ir para a vaga",
})


def _looks_like_job_title_anchor(text: str) -> bool:
    """Retorna ``True`` quando ``anchor_text`` parece um título de vaga (não um CTA genérico)."""
    cleaned = " ".join((text or "").split()).strip()
    if len(cleaned) < 4:
        return False
    low = cleaned.casefold()
    if low.startswith(("http://", "https://", "www.")):
        return False
    if low in _GENERIC_CTA_ANCHORS:
        return False
    if low.startswith(("ver mais", "ver vaga", "view all", "see all", "see more", "apply ", "candidatar")):
        return False
    return any(ch.isalpha() for ch in cleaned)


def extract_links(
    html: str,
    *,
    include_patterns: Sequence[str] | None = None,
    exclude_patterns: Sequence[str] | None = None,
) -> list[ExtractedLink]:
    """Extrai links http(s) relevantes do HTML (ordem preservada, sem duplicatas)."""
    soup = BeautifulSoup(html, "lxml")
    seen: dict[str, ExtractedLink] = {}
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href.lower().startswith(("http://", "https://")):
            continue  # mailto:, tel:, âncoras internas, javascript:
        text = " ".join(anchor.get_text(" ", strip=True).split())
        if _is_blocked_anchor(text) or should_discard_url(href):
            continue
        if exclude_patterns and text and match_excluded_title(text, exclude_patterns) is not None:
            continue
        if (
            include_patterns
            and _looks_like_job_title_anchor(text)
            and not matches_included_title(text, include_patterns)
        ):
            continue
        if href not in seen:
            seen[href] = ExtractedLink(url=href, anchor_text=text)
    return list(seen.values())


def _unwrap_redirect_wrapper(url: str) -> str | None:
    """Extrai o destino real de páginas intermediárias (authwall/login, google url)."""
    parts = urlsplit(url)
    host = _hostname(url)
    params = {k.lower(): v for k, v in parse_qsl(parts.query)}
    path = parts.path.lower()
    if _host_is(host, "linkedin.com") and (
        path.startswith(("/authwall", "/login", "/uas/login", "/checkpoint", "/signup"))
    ):
        target = params.get("sessionredirect") or params.get("session_redirect")
    elif host in {"google.com", "google.com.br"} and path == "/url":
        target = params.get("q") or params.get("url")
    else:
        return None
    if not target:
        return None
    resolved = urljoin(url, unquote(target).strip())
    return resolved if urlsplit(resolved).scheme.lower() in {"http", "https"} else None


# --------------------------------------------------------------------------- #
# Resolver assíncrono
# --------------------------------------------------------------------------- #
class LinkResolver:
    """Resolve links de e-mail até a URL final, com cache por execução."""

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        connect_timeout: float = 5.0,
        max_redirects: int = 10,
        max_concurrency: int = 8,
        max_retries: int = 2,
        skip_network_for_known_jobs: bool = True,
        client: httpx.AsyncClient | None = None,
        title_include_patterns: Sequence[str] | None = None,
        title_exclude_patterns: Sequence[str] | None = None,
    ) -> None:
        self._timeout = httpx.Timeout(timeout, connect=connect_timeout)
        self._max_redirects = max_redirects
        self._max_retries = max_retries
        self._skip_known = skip_network_for_known_jobs
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._external_client = client
        self._client: httpx.AsyncClient | None = client
        self._cache: dict[str, ResolvedLink] = {}
        self._title_include_patterns = list(title_include_patterns) if title_include_patterns is not None else None
        self._title_exclude_patterns = list(title_exclude_patterns) if title_exclude_patterns is not None else None

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        return cls(
            timeout=settings.HTTP_TIMEOUT_SECONDS,
            connect_timeout=settings.HTTP_CONNECT_TIMEOUT_SECONDS,
            max_redirects=settings.HTTP_MAX_REDIRECTS,
            max_concurrency=settings.HTTP_MAX_CONCURRENCY,
            max_retries=settings.HTTP_MAX_RETRIES,
            title_include_patterns=settings.TITLE_INCLUDE_PATTERNS,
            title_exclude_patterns=settings.TITLE_EXCLUDE_PATTERNS,
        )

    async def __aenter__(self) -> Self:
        if self._client is None:
            self._client = httpx.AsyncClient(
                follow_redirects=False,  # redirecionamentos seguidos manualmente
                timeout=self._timeout,
                headers=_DEFAULT_HEADERS,
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
            )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._client is not None and self._external_client is None:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("LinkResolver não iniciado; use 'async with'.")
        return self._client

    # ------------------------------------------------------------------ #
    async def resolve_html(self, html: str) -> HtmlResolutionResult:
        """Extrai e resolve todos os links de um e-mail, deduplicando por canonical_url."""
        links = extract_links(
            html,
            include_patterns=self._title_include_patterns,
            exclude_patterns=self._title_exclude_patterns,
        )
        result = HtmlResolutionResult(extracted=len(links))
        resolved = await asyncio.gather(*(self.resolve(link.url) for link in links))
        seen_canonical: set[str] = set()
        for item in resolved:
            if not item.ok:
                result.failed.append(item)
            elif not item.is_job:
                result.rejected.append(item)
            elif item.canonical_url not in seen_canonical:
                seen_canonical.add(item.canonical_url)  # type: ignore[arg-type]
                result.accepted.append(item)
        return result

    async def resolve_many(self, urls: Iterable[str]) -> list[ResolvedLink]:
        return list(await asyncio.gather(*(self.resolve(u) for u in urls)))

    async def resolve(self, url: str) -> ResolvedLink:
        """Resolve uma URL. Nunca levanta exceção: erros vão em ``ResolvedLink.error``."""
        if cached := self._cache.get(url):
            return cached

        # Descarte preventivo antes de qualquer tentativa de I/O HTTP.
        if should_discard_url(url):
            target = _unwrap_redirect_wrapper(url) or url
            discarded = ResolvedLink(
                original_url=url,
                final_url=target,
                canonical_url=canonicalize_url(target),
                platform=detect_platform(target),
                hops=0,
                is_job=False,
            )
            self._cache[url] = discarded
            return discarded

        local = self._try_local(url)
        if local is not None:
            self._cache[url] = local
            return local

        async with self._semaphore:
            result = await self._resolve_with_retries(url)
        self._cache[url] = result
        return result

    # ------------------------------------------------------------------ #
    def _try_local(self, url: str) -> ResolvedLink | None:
        """Atalho sem rede para URLs que já identificam uma vaga."""
        if not self._skip_known:
            return None
        target = _unwrap_redirect_wrapper(url) or url
        platform = detect_platform(target)
        if platform not in _STRICT_JOB_URL_PLATFORMS:
            return None  # não dá para saber se é rastreador/redirecionador
        canonical = canonicalize_url(target)
        if not is_job_url(canonical, platform):
            return None
        return ResolvedLink(
            original_url=url, final_url=target, canonical_url=canonical,
            platform=platform, hops=0, is_job=True,
        )

    async def _resolve_with_retries(self, url: str) -> ResolvedLink:
        attempt = 0
        while True:
            try:
                final_url, status, hops = await self._follow(url)
                return self._build_result(url, final_url, status=status, hops=hops)
            except ResolutionError as exc:
                if exc.retryable and attempt < self._max_retries:
                    delay = 0.5 * (2**attempt)
                    attempt += 1
                    logger.debug(
                        "retry resolução",
                        extra={"url": url, "attempt": attempt, "delay_s": delay, "reason": str(exc)},
                    )
                    await asyncio.sleep(delay)
                    continue
                return self._fallback(url, exc)

    def _build_result(
        self, original: str, final_url: str, *, status: int | None, hops: int
    ) -> ResolvedLink:
        platform = detect_platform(final_url)
        canonical = canonicalize_url(final_url)
        job = is_job_url(canonical, platform)
        return ResolvedLink(
            original_url=original, final_url=final_url, canonical_url=canonical,
            platform=platform, hops=hops, status_code=status, is_job=job,
        )

    def _fallback(self, original: str, exc: ResolutionError) -> ResolvedLink:
        """Em erro, aproveita a última URL da cadeia se ela já identifica uma vaga
        em plataforma conhecida (ex.: LinkedIn respondendo 999/403 para bots)."""
        platform = detect_platform(exc.last_url)
        canonical = canonicalize_url(exc.last_url)
        if platform in _STRICT_JOB_URL_PLATFORMS and is_job_url(canonical, platform):
            logger.info(
                "link aceito via fallback",
                extra={"url": original, "canonical_url": canonical, "reason": str(exc)},
            )
            return ResolvedLink(
                original_url=original, final_url=exc.last_url, canonical_url=canonical,
                platform=platform, hops=exc.hops, status_code=exc.status_code, is_job=True,
            )
        logger.warning(
            "falha ao resolver link",
            extra={"url": original, "last_url": exc.last_url, "status": exc.status_code,
                   "reason": str(exc)},
        )
        return ResolvedLink(
            original_url=original, final_url=exc.last_url, canonical_url=None,
            platform=platform, hops=exc.hops, status_code=exc.status_code, error=str(exc),
        )

    async def _follow(self, url: str) -> tuple[str, int, int]:
        """Segue a cadeia de redirecionamentos. Retorna (url_final, status, hops)."""
        current = url
        visited: set[str] = set()
        for hops in range(self._max_redirects + 1):
            if unwrapped := _unwrap_redirect_wrapper(current):
                return unwrapped, 200, hops
            # Se um rastreador redirecionar para agregador bloqueado ou busca genérica,
            # interrompemos antes de fazer GET no destino.
            if should_discard_url(current):
                return current, 200, hops
            if current in visited:
                raise ResolutionError("loop de redirecionamento", last_url=current, hops=hops)
            visited.add(current)

            try:
                async with self.client.stream("GET", current) as resp:
                    status = resp.status_code
                    if status in _REDIRECT_STATUSES:
                        location = resp.headers.get("location")
                        if not location:
                            raise ResolutionError(
                                f"HTTP {status} sem Location", last_url=current,
                                status_code=status, hops=hops,
                            )
                        current = urljoin(str(resp.url), location.strip())
                        continue
                    if status >= 400:
                        raise ResolutionError(
                            f"HTTP {status}", last_url=current, status_code=status,
                            retryable=status in _RETRYABLE_STATUSES, hops=hops,
                        )
                    refresh = await _read_meta_refresh(resp)
            except httpx.TimeoutException as exc:
                raise ResolutionError(
                    f"timeout ({type(exc).__name__})", last_url=current, retryable=True, hops=hops,
                ) from exc
            except httpx.TransportError as exc:  # DNS, conexão recusada, TLS, protocolo
                raise ResolutionError(
                    f"erro de transporte ({type(exc).__name__}: {exc})", last_url=current,
                    retryable=isinstance(exc, httpx.NetworkError), hops=hops,
                ) from exc
            except httpx.InvalidURL as exc:
                raise ResolutionError(f"URL inválida: {exc}", last_url=current, hops=hops) from exc
            except httpx.HTTPError as exc:  # DecodingError e demais erros do httpx
                raise ResolutionError(
                    f"erro HTTP ({type(exc).__name__}: {exc})", last_url=current, hops=hops,
                ) from exc

            if refresh:
                current = urljoin(current, refresh)
                continue
            return current, status, hops

        raise ResolutionError(
            f"excedeu {self._max_redirects} redirecionamentos", last_url=current,
            hops=self._max_redirects,
        )


async def _read_meta_refresh(resp: httpx.Response) -> str | None:
    """Lê no máximo 64 KiB de respostas HTML procurando ``<meta http-equiv=refresh>``."""
    if "html" not in resp.headers.get("content-type", "").lower():
        return None
    buffer = bytearray()
    async for chunk in resp.aiter_bytes():
        buffer.extend(chunk)
        if len(buffer) >= _META_REFRESH_SCAN_BYTES:
            break
    match = _META_REFRESH_RE.search(bytes(buffer[:_META_REFRESH_SCAN_BYTES]))
    if not match:
        return None
    return match.group(1).decode("utf-8", errors="ignore").replace("&amp;", "&") or None
