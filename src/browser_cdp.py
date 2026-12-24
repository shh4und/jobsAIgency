"""Helpers para detecção e reuso de instância Chromium via CDP."""

from __future__ import annotations

import json
import time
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
