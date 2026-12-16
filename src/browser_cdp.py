"""Helpers para detecção e reuso de instância Chromium via CDP."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from src.config import Settings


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


def resolve_active_cdp_url(settings: Settings, *, timeout: float = 0.35) -> str | None:
    """Retorna ``BROWSER_CDP_URL`` explícita ou auto-detecta CDP local em ``BROWSER_CDP_PORT``."""
    explicit = (getattr(settings, "BROWSER_CDP_URL", None) or "").strip()
    if explicit:
        return explicit
    port = getattr(settings, "BROWSER_CDP_PORT", 9222)
    return probe_cdp_url(int(port), timeout=timeout)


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
