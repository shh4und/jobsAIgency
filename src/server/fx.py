"""Serviço de câmbio USD → BRL com cache SQLite e rate limit rígido de 1 req/dia (UX-5A).

Regras:
- Antes de qualquer chamada HTTP externa, consulta ``fx_rates`` no SQLite para
  ``(pair, rate_date == data civil local de hoje)``. Se houver registro, retorna
  imediatamente do cache sem tocar a rede.
- Mesmo em caso de falha das APIs externas, registra a tentativa do dia em
  ``fx_fetch_attempts`` (``claim_fx_attempt`` com ``INSERT OR IGNORE``) para
  garantir no máximo 1 tentativa externa por dia civil no total.
- Um lock assíncrono por ``(event_loop, db_path, pair)`` serializa chamadas
  concorrentes no mesmo processo, impedindo rajadas simultâneas de dispararem
  mais de uma requisição externa.
- Provedores públicos gratuitos sem API key:
  1. Primário: AwesomeAPI (``https://economia.awesomeapi.com.br/json/last/USD-BRL``)
  2. Fallback: Frankfurter (``https://api.frankfurter.app/latest?from=USD&to=BRL``)
  3. Fallback offline: última cotação salva em ``fx_rates`` marcada ``stale: True``.
"""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

import httpx

from src.config import Settings
from src.db import JobRepository

logger = logging.getLogger(__name__)

DEFAULT_FX_PAIR = "USD-BRL"
AWESOMEAPI_USD_BRL_URL = "https://economia.awesomeapi.com.br/json/last/USD-BRL"
FRANKFURTER_USD_BRL_URL = "https://api.frankfurter.app/latest?from=USD&to=BRL"
FX_HTTP_TIMEOUT_SECONDS = 6.0
FX_HTTP_CONNECT_TIMEOUT_SECONDS = 4.0

# Locks por event loop + (db_path, pair) para evitar conflitos entre event loops em testes.
_LOOP_LOCKS: WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[str, str], asyncio.Lock]
] = WeakKeyDictionary()


def _get_fx_lock(db_path: str, pair: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    bucket = _LOOP_LOCKS.get(loop)
    if bucket is None:
        bucket = {}
        _LOOP_LOCKS[loop] = bucket
    key = (db_path, pair)
    lock = bucket.get(key)
    if lock is None:
        lock = asyncio.Lock()
        bucket[key] = lock
    return lock


def local_today_iso() -> str:
    """Retorna a data civil local atual no formato ``YYYY-MM-DD``."""
    return datetime.now().date().isoformat()


def _parse_positive_float(raw: Any) -> float | None:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0.0:
        return None
    return val


async def _fetch_awesomeapi_usd_brl(client: httpx.AsyncClient) -> float:
    resp = await client.get(AWESOMEAPI_USD_BRL_URL)
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict):
        raise ValueError("AwesomeAPI retornou payload inválido")
    usdbrl = payload.get("USDBRL")
    if not isinstance(usdbrl, dict):
        raise ValueError("AwesomeAPI sem chave USDBRL")
    rate = _parse_positive_float(usdbrl.get("bid"))
    if rate is None:
        raise ValueError(f"AwesomeAPI bid inválido: {usdbrl.get('bid')!r}")
    return rate


async def _fetch_frankfurter_usd_brl(client: httpx.AsyncClient) -> float:
    resp = await client.get(FRANKFURTER_USD_BRL_URL)
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict):
        raise ValueError("Frankfurter retornou payload inválido")
    rates = payload.get("rates")
    if not isinstance(rates, dict):
        raise ValueError("Frankfurter sem chave rates")
    rate = _parse_positive_float(rates.get("BRL"))
    if rate is None:
        raise ValueError(f"Frankfurter BRL inválido: {rates.get('BRL')!r}")
    return rate


async def _fetch_external_usd_brl(
    client: httpx.AsyncClient | None = None,
) -> tuple[float | None, str | None, str | None]:
    """Tenta AwesomeAPI e depois Frankfurter. Retorna ``(rate, source, error)``."""
    errors: list[str] = []
    owns_client = client is None
    if owns_client:
        timeout = httpx.Timeout(
            FX_HTTP_TIMEOUT_SECONDS, connect=FX_HTTP_CONNECT_TIMEOUT_SECONDS
        )
        client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"Accept": "application/json", "User-Agent": "job-agent/1.0"},
        )

    assert client is not None
    try:
        for source_name, fetcher in (
            ("awesomeapi", _fetch_awesomeapi_usd_brl),
            ("frankfurter", _fetch_frankfurter_usd_brl),
        ):
            try:
                rate = await fetcher(client)
                return rate, source_name, None
            except Exception as exc:
                msg = f"{source_name}: {type(exc).__name__}: {exc}"
                errors.append(msg)
                logger.warning("falha ao consultar câmbio %s", msg)
        return None, None, " | ".join(errors) if errors else "falha desconhecida"
    finally:
        if owns_client:
            await client.aclose()


def _format_response(
    *,
    pair: str,
    record: dict[str, Any] | None,
    stale: bool,
    iof_pct: float,
) -> dict[str, Any]:
    if record is None:
        return {
            "pair": pair,
            "rate": None,
            "rate_date": None,
            "source": None,
            "fetched_at": None,
            "stale": True,
            "iof_pct": iof_pct,
        }
    return {
        "pair": str(record["pair"]),
        "rate": float(record["rate"]),
        "rate_date": str(record["rate_date"]),
        "source": str(record["source"]),
        "fetched_at": str(record["fetched_at"]),
        "stale": bool(stale),
        "iof_pct": iof_pct,
    }


async def get_usd_brl_rate(
    settings: Settings,
    *,
    pair: str = DEFAULT_FX_PAIR,
    today: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Retorna a cotação USD-BRL do dia (cache SQLite) com limite rígido de 1 req/dia."""
    rate_date = today or local_today_iso()
    iof_pct = float(settings.FX_IOF_PCT)
    db_path_str = str(settings.DB_PATH.resolve())
    lock = _get_fx_lock(db_path_str, pair)

    async with lock:
        with JobRepository(settings.DB_PATH) as repo:
            cached_today = repo.get_fx_rate(pair, rate_date)
            if cached_today is not None:
                return _format_response(
                    pair=pair,
                    record=cached_today,
                    stale=False,
                    iof_pct=iof_pct,
                )

            attempted_at = datetime.now(UTC).isoformat()
            claimed = repo.claim_fx_attempt(pair, rate_date, attempted_at)
            if not claimed:
                # Já houve uma tentativa hoje (sucesso ou falha) — não martelar APIs externas.
                latest = repo.get_latest_fx_rate(pair)
                return _format_response(
                    pair=pair,
                    record=latest,
                    stale=latest is None or latest["rate_date"] != rate_date,
                    iof_pct=iof_pct,
                )

        # Única tentativa externa permitida para este dia civil.
        rate, source, error = await _fetch_external_usd_brl(client=http_client)
        fetched_at = datetime.now(UTC).isoformat()

        with JobRepository(settings.DB_PATH) as repo:
            if rate is not None and source is not None:
                repo.upsert_fx_rate(
                    pair=pair,
                    rate_date=rate_date,
                    rate=rate,
                    source=source,
                    fetched_at=fetched_at,
                )
                repo.finish_fx_attempt(pair, rate_date, success=True, error=None)
                return {
                    "pair": pair,
                    "rate": float(rate),
                    "rate_date": rate_date,
                    "source": source,
                    "fetched_at": fetched_at,
                    "stale": False,
                    "iof_pct": iof_pct,
                }

            repo.finish_fx_attempt(pair, rate_date, success=False, error=error)
            latest = repo.get_latest_fx_rate(pair)
            return _format_response(
                pair=pair,
                record=latest,
                stale=True,
                iof_pct=iof_pct,
            )
