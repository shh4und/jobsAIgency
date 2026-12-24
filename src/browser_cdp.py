"""Helpers para detecção, reuso e diagnóstico de sessão Chromium via CDP."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse
from urllib.request import Request, urlopen

from src.config import Settings

ATS_SESSION_HEALTH_PLATFORMS: tuple[str, ...] = ("gupy", "solides", "jobbol", "infojobs")
SOLIDES_MIN_EXP_MARGIN_SECONDS: int = 600  # 10 min (TTL Keycloak ~3h)

_ATS_SESSION_SPECS: dict[str, dict[str, Any]] = {
    "gupy": {
        "label": "Gupy",
        "domains": (".gupy.io",),
        "cookie_names": ("candidate_secure_token",),
        "jwt": True,
        "min_margin_seconds": 0,
        "missing_hint": "faça login em portal.gupy.io antes de candidatar",
        "expired_hint": "refaça login em portal.gupy.io",
    },
    "solides": {
        "label": "Sólides",
        "domains": (".vagas.solides.com.br",),
        "cookie_names": ("refreshToken",),
        "jwt": True,
        "min_margin_seconds": SOLIDES_MIN_EXP_MARGIN_SECONDS,
        "missing_hint": "faça login em auth.vagas.solides.com.br (TTL ~3h)",
        "expired_hint": "refaça login em auth.vagas.solides.com.br (TTL ~3h)",
    },
    "jobbol": {
        "label": "Jobbol",
        "domains": ("www.jobbol.com.br", ".jobbol.com.br"),
        "cookie_names": ("JBSID",),
        "jwt": False,
        "min_margin_seconds": 0,
        "missing_hint": "faça login em www.jobbol.com.br antes de candidatar",
        "expired_hint": "refaça login em www.jobbol.com.br",
    },
    "infojobs": {
        "label": "InfoJobs",
        "domains": ("www.infojobs.com.br", "login.infojobs.com.br", ".infojobs.com.br"),
        "cookie_names": ("ASP.NET_SessionId", "idsrv.session"),
        "jwt": False,
        "min_margin_seconds": 0,
        "missing_hint": "faça login em www.infojobs.com.br antes de candidatar",
        "expired_hint": "refaça login em www.infojobs.com.br",
    },
}


def probe_cdp_url(cdp_port: int, *, timeout: float = 0.35) -> str | None:
    """Retorna ``http://127.0.0.1:<cdp_port>`` se houver um Chromium CDP ativo na porta."""
    base = f"http://127.0.0.1:{int(cdp_port)}"
    req = Request(f"{base}/json/version", method="GET")
    try:
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                if isinstance(data, dict) and data.get("webSocketDebuggerUrl"):
                    return base
    except Exception:
        return None
    return None


def probe_devtools_active_port(
    user_data_dir: Path | str | None,
    *,
    timeout: float = 0.35,
) -> str | None:
    """Lê ``<user_data_dir>/DevToolsActivePort`` (ex.: Chromium aberto pelo browser-use) e valida CDP."""
    if not user_data_dir:
        return None
    port_file = Path(user_data_dir).expanduser() / "DevToolsActivePort"
    if not port_file.is_file():
        return None
    try:
        first_line = port_file.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
        port = int(first_line)
    except Exception:
        return None
    if not (1024 <= port <= 65535):
        return None
    return probe_cdp_url(port, timeout=timeout)


def resolve_active_cdp_url(settings: Settings, *, timeout: float = 0.35) -> str | None:
    """Retorna ``BROWSER_CDP_URL`` explícita ou auto-detecta CDP em ``BROWSER_CDP_PORT`` / ``DevToolsActivePort``."""
    explicit = (getattr(settings, "BROWSER_CDP_URL", None) or "").strip()
    if explicit:
        return explicit
    port = getattr(settings, "BROWSER_CDP_PORT", 9222)
    direct = probe_cdp_url(int(port), timeout=timeout)
    if direct:
        return direct
    return probe_devtools_active_port(
        getattr(settings, "CHROMIUM_USER_DATA_DIR", None),
        timeout=timeout,
    )


def ensure_cdp_browser_running(
    settings: Settings,
    *,
    wait_timeout: float = 10.0,
    poll_interval: float = 0.25,
) -> str | None:
    """Garante uma instância Chromium reutilizável via CDP em ``BROWSER_CDP_PORT``.

    - Se já houver CDP ativo (``BROWSER_CDP_URL``, ``BROWSER_CDP_PORT`` ou ``DevToolsActivePort``),
      reutiliza imediatamente sem reiniciar o navegador.
    - Se ``SingletonLock`` existir sem CDP ativo, levanta ``RuntimeError`` acionável explicando
      que o perfil está travado por uma janela sem ``--remote-debugging-port``.
    - Caso contrário, se ``CHROMIUM_EXECUTABLE_PATH`` existir, inicia o Chromium em
      ``BROWSER_CDP_PORT`` (9222) via ``launch_browser_session`` e aguarda o endpoint CDP ficar pronto.
    """
    active = resolve_active_cdp_url(settings)
    if active:
        return active

    user_data_dir = getattr(settings, "CHROMIUM_USER_DATA_DIR", None)
    if has_chromium_singleton_lock(user_data_dir):
        time.sleep(min(0.5, max(0.05, poll_interval)))
        active = resolve_active_cdp_url(settings)
        if active:
            return active
        raise RuntimeError(
            f"Outra instância do Chromium está usando {user_data_dir} sem porta CDP ativa "
            "(sem --remote-debugging-port). Feche essa janela do Chromium ou abra-a pelo botão "
            "'Abrir Chromium' da interface para permitir reuso automático."
        )

    exec_path = getattr(settings, "CHROMIUM_EXECUTABLE_PATH", None)
    if exec_path is None or not Path(exec_path).exists():
        return None

    from src.server.services import launch_browser_session

    port = int(getattr(settings, "BROWSER_CDP_PORT", 9222))
    launch_browser_session(settings, url="about:blank", cdp_port=port)
    deadline = time.monotonic() + max(0.5, wait_timeout)
    while time.monotonic() < deadline:
        ready = probe_cdp_url(port, timeout=0.35)
        if ready:
            return ready
        time.sleep(max(0.05, poll_interval))
    return probe_cdp_url(port, timeout=0.35)


def open_cdp_tab(cdp_url: str, url: str, *, timeout: float = 1.5) -> bool:
    """Abre ``url`` em uma nova aba de uma instância Chromium CDP já ativa."""
    target = f"{cdp_url.rstrip('/')}/json/new?{quote(url, safe=':/?&=%#')}"
    for method in ("PUT", "GET"):
        req = Request(target, method=method)
        try:
            with urlopen(req, timeout=timeout) as resp:  # noqa: S310
                if 200 <= resp.status < 300:
                    return True
        except Exception:
            continue
    return False


def has_chromium_singleton_lock(user_data_dir: Path | str | None) -> bool:
    """Verifica se há lock de perfil Chromium ativo em ``user_data_dir``."""
    if not user_data_dir:
        return False
    base = Path(user_data_dir).expanduser()
    return any((base / name).exists() for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"))


def _extract_host(url_or_host: str | None) -> str:
    raw = (url_or_host or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        return (urlparse(raw).hostname or "").strip().lower()
    if "/" in raw:
        return (urlparse(f"https://{raw}").hostname or "").strip().lower()
    return raw.split(":", 1)[0].strip().lower()


def _match_platform_from_host(host: str) -> str | None:
    if not host:
        return None
    if host == "gupy.io" or host.endswith(".gupy.io"):
        return "gupy"
    if host == "vagas.solides.com.br" or host.endswith(".vagas.solides.com.br") or host == "solides.com.br" or host.endswith(".solides.com.br"):
        return "solides"
    if host == "jobbol.com.br" or host.endswith(".jobbol.com.br"):
        return "jobbol"
    if host == "infojobs.com.br" or host.endswith(".infojobs.com.br"):
        return "infojobs"
    return None


def detect_session_health_platforms(
    urls: Iterable[str | None],
    *,
    source_platforms: Iterable[str | None] | None = None,
) -> list[str]:
    """Identifica quais plataformas ATS monitoradas estão presentes em um conjunto de URLs/origens."""
    found: set[str] = set()
    for url in urls:
        matched = _match_platform_from_host(_extract_host(url))
        if matched:
            found.add(matched)
    if source_platforms is not None:
        for raw_platform in source_platforms:
            key = (str(raw_platform or "")).strip().lower()
            if key in _ATS_SESSION_SPECS:
                found.add(key)
    return [p for p in ATS_SESSION_HEALTH_PLATFORMS if p in found]


def _resolve_cdp_ws_url(cdp_url: str, *, timeout: float = 1.5) -> str:
    cleaned = (cdp_url or "").strip()
    if not cleaned:
        raise ValueError("cdp_url vazio")
    if cleaned.startswith(("ws://", "wss://")):
        return cleaned
    req = Request(f"{cleaned.rstrip('/')}/json/version", method="GET")
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status} ao consultar /json/version")
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    ws_url = data.get("webSocketDebuggerUrl") if isinstance(data, dict) else None
    if not isinstance(ws_url, str) or not ws_url.strip():
        raise RuntimeError("webSocketDebuggerUrl ausente em /json/version")
    return ws_url.strip()


def _fetch_cdp_cookies(cdp_url: str, *, timeout: float = 2.0) -> list[dict[str, Any]]:
    """Consulta ``Storage.getCookies`` via WebSocket CDP local sem logar valores brutos."""
    from websockets.sync.client import connect

    ws_url = _resolve_cdp_ws_url(cdp_url, timeout=timeout)
    deadline = time.monotonic() + max(0.2, float(timeout))
    with connect(
        ws_url,
        open_timeout=timeout,
        close_timeout=min(timeout, 1.0),
        max_size=16 * 1024 * 1024,
    ) as ws:
        ws.send(json.dumps({"id": 1, "method": "Storage.getCookies", "params": {}}))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("timeout aguardando resposta de Storage.getCookies")
            raw_msg = ws.recv(timeout=remaining)
            if isinstance(raw_msg, bytes):
                raw_msg = raw_msg.decode("utf-8", errors="replace")
            msg = json.loads(raw_msg)
            if not isinstance(msg, dict) or msg.get("id") != 1:
                continue
            if "error" in msg:
                err = msg["error"]
                err_msg = err.get("message") if isinstance(err, dict) else str(err)
                raise RuntimeError(f"CDP Storage.getCookies falhou: {str(err_msg)[:160]}")
            result = msg.get("result")
            cookies = result.get("cookies") if isinstance(result, dict) else None
            if not isinstance(cookies, list):
                return []
            return [c for c in cookies if isinstance(c, dict)]


def _decode_jwt_exp(token: str) -> float | None:
    """Extrai exclusivamente o claim numérico ``exp`` de um JWT sem validar assinatura nem logar o token."""
    if not isinstance(token, str):
        return None
    raw = token.strip()
    if not raw:
        return None
    if "%" in raw:
        raw = unquote(raw).strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    parts = raw.split(".")
    if len(parts) < 2 or not parts[1]:
        return None
    payload_b64 = parts[1]
    try:
        padding = "=" * (-len(payload_b64) % 4)
        decoded = base64.urlsafe_b64decode(payload_b64 + padding)
        payload = json.loads(decoded.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        return None
    exp_f = float(exp)
    if exp_f != exp_f or exp_f in (float("inf"), float("-inf")):
        return None
    return exp_f


def _cookie_domain_matches(cookie_domain: str, allowed_domains: tuple[str, ...]) -> bool:
    d = (cookie_domain or "").strip().lower()
    if not d:
        return False
    for pattern in allowed_domains:
        pat = pattern.strip().lower()
        if pat.startswith("."):
            if d == pat or d == pat[1:] or d.endswith(pat):
                return True
        else:
            if d == pat or d == f".{pat}":
                return True
    return False


_HEALTH_STATUS_PRIORITY: dict[str, int] = {
    "ok": 4,
    "expiring_soon": 3,
    "expired": 2,
    "invalid_token": 1,
    "missing": 0,
}


def _evaluate_platform_session(
    platform: str,
    cookies: list[dict[str, Any]],
    *,
    now_ts: float,
) -> dict[str, Any]:
    spec = _ATS_SESSION_SPECS[platform]
    label: str = spec["label"]
    allowed_domains: tuple[str, ...] = spec["domains"]
    cookie_names: tuple[str, ...] = spec["cookie_names"]
    is_jwt: bool = bool(spec["jwt"])
    min_margin: int = int(spec["min_margin_seconds"])

    matching = [
        c
        for c in cookies
        if c.get("name") in cookie_names
        and _cookie_domain_matches(str(c.get("domain") or ""), allowed_domains)
        and str(c.get("value") or "").strip() != ""
    ]

    if not matching:
        return {
            "platform": platform,
            "healthy": False,
            "status": "missing",
            "cookie_name": None,
            "expected_cookies": list(cookie_names),
            "cookie_present": False,
            "is_session_cookie": None,
            "jwt_exp": None,
            "jwt_exp_iso": None,
            "seconds_remaining": None,
            "min_margin_seconds": min_margin,
            "warning": (
                f"{label}: cookie de sessão ausente ({', '.join(cookie_names)}); "
                f"{spec['missing_hint']}."
            ),
        }

    candidates: list[tuple[tuple[int, float], dict[str, Any]]] = []
    for cookie in matching:
        cookie_name = str(cookie.get("name") or "")
        is_session_cookie = cookie.get("session")
        if not isinstance(is_session_cookie, bool):
            raw_exp = cookie.get("expires")
            is_session_cookie = not (isinstance(raw_exp, (int, float)) and float(raw_exp) > 0)

        cookie_expires_raw = cookie.get("expires")
        cookie_expired = (
            not is_session_cookie
            and isinstance(cookie_expires_raw, (int, float))
            and not isinstance(cookie_expires_raw, bool)
            and float(cookie_expires_raw) > 0
            and float(cookie_expires_raw) <= now_ts
        )

        jwt_exp: float | None = None
        jwt_exp_int: int | None = None
        jwt_exp_iso: str | None = None
        seconds_remaining: int | None = None

        if is_jwt:
            jwt_exp = _decode_jwt_exp(str(cookie.get("value") or ""))
            if jwt_exp is None:
                status = "invalid_token"
                warning: str | None = (
                    f"{label}: cookie {cookie_name} presente sem claim JWT exp válido; "
                    f"{spec['expired_hint']}."
                )
            else:
                jwt_exp_int = int(jwt_exp)
                jwt_exp_iso = datetime.fromtimestamp(jwt_exp, tz=UTC).isoformat()
                seconds_remaining = int(jwt_exp - now_ts)
                if cookie_expired or jwt_exp <= now_ts:
                    status = "expired"
                    warning = (
                        f"{label}: sessão expirada ({cookie_name} vencido em {jwt_exp_iso}); "
                        f"{spec['expired_hint']}."
                    )
                elif min_margin > 0 and (jwt_exp - now_ts) <= min_margin:
                    status = "expiring_soon"
                    rem_min = max(0, seconds_remaining // 60)
                    warning = (
                        f"{label}: {cookie_name} expira em {rem_min} min "
                        f"(margem mínima {min_margin // 60} min); {spec['expired_hint']}."
                    )
                else:
                    status = "ok"
                    warning = None
        else:
            if cookie_expired:
                status = "expired"
                warning = (
                    f"{label}: cookie de sessão {cookie_name} expirado; "
                    f"{spec['expired_hint']}."
                )
            else:
                status = "ok"
                warning = None

        entry = {
            "platform": platform,
            "healthy": status == "ok",
            "status": status,
            "cookie_name": cookie_name,
            "expected_cookies": list(cookie_names),
            "cookie_present": True,
            "is_session_cookie": is_session_cookie,
            "jwt_exp": jwt_exp_int,
            "jwt_exp_iso": jwt_exp_iso,
            "seconds_remaining": seconds_remaining,
            "min_margin_seconds": min_margin,
            "warning": warning,
        }
        sort_key = (
            _HEALTH_STATUS_PRIORITY[status],
            jwt_exp if jwt_exp is not None else float("-inf"),
        )
        candidates.append((sort_key, entry))

    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def check_ats_session_health(
    cdp_url: str,
    platforms: Iterable[str] | None = None,
    *,
    timeout: float = 2.0,
    now: float | None = None,
) -> dict[str, Any]:
    """Diagnostica saúde de cookies de sessão ATS via CDP ``Storage.getCookies``.

    Nunca registra nem retorna valores brutos de cookies/tokens — apenas presença,
    flags de sessão e ``exp`` numérico/ISO de JWT quando aplicável.
    """
    now_ts = time.time() if now is None else float(now)
    checked_at = datetime.fromtimestamp(now_ts, tz=UTC).isoformat()

    if platforms is None:
        selected = list(ATS_SESSION_HEALTH_PLATFORMS)
    else:
        selected = []
        seen: set[str] = set()
        for item in platforms:
            key = (str(item or "")).strip().lower()
            if key in _ATS_SESSION_SPECS:
                resolved = key
            else:
                resolved = _match_platform_from_host(_extract_host(key))
            if resolved and resolved not in seen:
                seen.add(resolved)
                selected.append(resolved)

    if not selected:
        return {
            "cdp_url": cdp_url,
            "reachable": True,
            "checked_at": checked_at,
            "platforms": {},
            "warnings": [],
            "all_healthy": True,
            "error": None,
        }

    cleaned_cdp = (cdp_url or "").strip()
    if not cleaned_cdp:
        return {
            "cdp_url": cdp_url,
            "reachable": False,
            "checked_at": checked_at,
            "platforms": {},
            "warnings": [],
            "all_healthy": False,
            "error": "cdp_url vazio",
        }

    try:
        cookies = _fetch_cdp_cookies(cleaned_cdp, timeout=timeout)
    except Exception as exc:
        return {
            "cdp_url": cleaned_cdp,
            "reachable": False,
            "checked_at": checked_at,
            "platforms": {},
            "warnings": [],
            "all_healthy": False,
            "error": str(exc)[:200],
        }

    platform_results: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    for platform in selected:
        item = _evaluate_platform_session(platform, cookies, now_ts=now_ts)
        platform_results[platform] = item
        if item["warning"]:
            warnings.append(item["warning"])

    return {
        "cdp_url": cleaned_cdp,
        "reachable": True,
        "checked_at": checked_at,
        "platforms": platform_results,
        "warnings": warnings,
        "all_healthy": all(item["healthy"] for item in platform_results.values()),
        "error": None,
    }
