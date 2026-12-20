"""Cliente assíncrono para o modelo System 1 TypeSafe Jev via OpenRouter Decisions API."""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json
import logging
import math
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, TypeAlias

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.config import Settings, get_settings
from src.db import record_usage_best_effort

logger = logging.getLogger(__name__)

try:  # pragma: no cover - Pillow está no lockfile via browser-use
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

_MIN_IMAGE_DIM = 280
_MAX_IMAGE_DIM = 1568
_MIN_IMAGE_PIXELS = 78_400
_MAX_IMAGE_PIXELS = 2_458_624
_MAX_RETRY_AFTER_SECONDS = 10.0

DEFAULT_SCORE_CRITERIA: tuple[str, ...] = (
    "0 - Incompatible: wrong seniority, hard blocker, or unrelated stack",
    "1 - Weak fit: major missing required skills or mismatched role",
    "2 - Moderate fit: partial overlap, worth deeper evaluation",
    "3 - Strong fit: solid stack, domain, and seniority alignment",
    "4 - Excellent fit: meets almost all stated requirements",
)

JevStateInput: TypeAlias = str | Mapping[str, Any] | Sequence[Mapping[str, Any]]


# --------------------------------------------------------------------------- #
# Exceções
# --------------------------------------------------------------------------- #
class JevError(RuntimeError):
    """Erro base do cliente TypeSafe Jev."""


class JevInputError(JevError, ValueError):
    """Entrada inválida fornecida ao JevClient."""


class JevTimeoutError(JevError):
    """Timeout ao consultar a Decisions API após retries."""


class JevTransportError(JevError):
    """Falha de transporte/rede ao consultar a Decisions API após retries."""


class JevHTTPError(JevError):
    """Erro HTTP retornado pela Decisions API."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"OpenRouter Decisions API HTTP {status_code}: {detail}")


class JevResponseError(JevError):
    """Payload JSON inesperado ou inválido retornado pela Decisions API."""


# --------------------------------------------------------------------------- #
# Resultados tipados
# --------------------------------------------------------------------------- #
class JevBinaryResult(BaseModel):
    """Resultado de uma pergunta ``noul`` (probabilidade calibrada em ``[0, 1]``)."""

    model_config = ConfigDict(frozen=True)

    probability: float = Field(ge=0.0, le=1.0)
    decision: bool
    raw: dict[str, Any] = Field(default_factory=dict)


class JevChoiceResult(BaseModel):
    """Resultado de uma pergunta ``choice`` (seleção entre rótulos discretos)."""

    model_config = ConfigDict(frozen=True)

    choice: str = Field(min_length=1)
    probabilities: dict[str, float] = Field(default_factory=dict)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    raw: dict[str, Any] = Field(default_factory=dict)


class JevScoreResult(BaseModel):
    """Resultado de uma pergunta ``score``.

    ``score`` é normalizado para ``[0.0, 1.0]`` (``raw_score / max_score``) para
    comparação direta com ``Settings.JEV_PREFILTER_MIN_SCORE``, enquanto
    ``raw_score`` e ``max_score`` preservam a escala ordinal ``0 .. len(criteria)-1``.
    """

    model_config = ConfigDict(frozen=True)

    score: float = Field(ge=0.0, le=1.0)
    raw_score: float = Field(ge=0.0)
    max_score: float = Field(gt=0.0)
    probabilities: dict[str, float] = Field(default_factory=dict)
    legend: dict[str, str] = Field(default_factory=dict)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    raw: dict[str, Any] = Field(default_factory=dict)


JevAnswerResult: TypeAlias = JevBinaryResult | JevChoiceResult | JevScoreResult


class JevDecisionResponse(BaseModel):
    """Resposta agregada de uma chamada ``POST /api/alpha/decisions``."""

    model_config = ConfigDict(frozen=True)

    id: str | None = None
    model: str
    provider: str | None = None
    answers: dict[str, JevAnswerResult] = Field(default_factory=dict)
    usage: dict[str, Any] = Field(default_factory=dict)
    raw: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Helpers de imagem / payload / resposta
# --------------------------------------------------------------------------- #
def _decode_image_input(image: str | bytes | bytearray) -> tuple[str | None, bytes | None, str]:
    """Extrai ``(url_direta, bytes_decodificados, mime_sugerido)`` de imagem."""
    if isinstance(image, (bytes, bytearray)):
        if not image:
            raise JevInputError("image bytes cannot be empty")
        return None, bytes(image), "image/png"

    if not isinstance(image, str):
        raise JevInputError("image_b64 must be str or bytes")

    stripped = image.strip()
    if not stripped:
        raise JevInputError("image_b64 cannot be empty")

    if stripped.startswith(("http://", "https://")):
        return stripped, None, ""

    mime = "image/png"
    b64_payload = stripped
    if stripped.startswith("data:"):
        header, sep, body = stripped.partition(",")
        if not sep or ";base64" not in header.lower():
            raise JevInputError("data URI image must use base64 encoding")
        mime_part = header[5:].split(";", 1)[0].strip().lower()
        if mime_part:
            mime = mime_part
        b64_payload = body.strip()

    try:
        raw_bytes = base64.b64decode(b64_payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise JevInputError("Invalid base64 image payload") from exc

    if not raw_bytes:
        raise JevInputError("Decoded image payload is empty")
    return None, raw_bytes, mime


def _normalize_image_bytes(raw_bytes: bytes, fallback_mime: str) -> tuple[bytes, str]:
    """Garante PNG/JPEG com dimensões válidas para TypeSafe Jev (280..1568 px)."""
    if Image is None:  # pragma: no cover
        return raw_bytes, fallback_mime

    try:
        with Image.open(io.BytesIO(raw_bytes)) as opened:
            orig_format = (opened.format or "").upper()
            img = ImageOps.exif_transpose(opened) if ImageOps is not None else opened.copy()
            width, height = img.size

            supported_format = orig_format in {"PNG", "JPEG"}
            within_bounds = (
                _MIN_IMAGE_DIM <= width <= _MAX_IMAGE_DIM
                and _MIN_IMAGE_DIM <= height <= _MAX_IMAGE_DIM
                and _MIN_IMAGE_PIXELS <= (width * height) <= _MAX_IMAGE_PIXELS
            )
            if supported_format and within_bounds:
                mime = "image/jpeg" if orig_format == "JPEG" else "image/png"
                return raw_bytes, mime

            target_format = "JPEG" if orig_format == "JPEG" else "PNG"
            if width > _MAX_IMAGE_DIM or height > _MAX_IMAGE_DIM:
                resampling = getattr(Image, "Resampling", Image).LANCZOS
                img.thumbnail((_MAX_IMAGE_DIM, _MAX_IMAGE_DIM), resampling)
                width, height = img.size

            if width < _MIN_IMAGE_DIM or height < _MIN_IMAGE_DIM:
                canvas_w = max(width, _MIN_IMAGE_DIM)
                canvas_h = max(height, _MIN_IMAGE_DIM)
                canvas = Image.new("RGB", (canvas_w, canvas_h), "white")
                base_img = img.convert("RGB") if img.mode not in {"RGB", "RGBA"} else img
                offset = ((canvas_w - width) // 2, (canvas_h - height) // 2)
                if base_img.mode == "RGBA":
                    canvas.paste(base_img, offset, base_img.getchannel("A"))
                else:
                    canvas.paste(base_img, offset)
                img = canvas
            elif target_format == "JPEG" and img.mode != "RGB":
                img = img.convert("RGB")

            out = io.BytesIO()
            if target_format == "JPEG":
                img.save(out, format="JPEG", quality=90)
                return out.getvalue(), "image/jpeg"
            img.save(out, format="PNG")
            return out.getvalue(), "image/png"
    except JevInputError:
        raise
    except Exception:
        # Se a imagem não for decodificável localmente (ex.: mock sintético), preserva bytes originais.
        return raw_bytes, fallback_mime


def _normalize_image_data_uri(image: str | bytes | bytearray) -> str:
    direct_url, raw_bytes, fallback_mime = _decode_image_input(image)
    if direct_url is not None:
        return direct_url
    assert raw_bytes is not None
    normalized_bytes, mime = _normalize_image_bytes(raw_bytes, fallback_mime)
    encoded = base64.b64encode(normalized_bytes).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _build_state_payload(
    state: JevStateInput,
    image_b64: str | bytes | bytearray | None,
) -> str | dict[str, Any] | list[dict[str, Any]]:
    is_parts_seq = isinstance(state, Sequence) and not isinstance(state, (str, bytes, bytearray))
    if image_b64 is None:
        if isinstance(state, str):
            return state
        if isinstance(state, Mapping):
            return dict(state)
        if is_parts_seq:
            return [dict(part) for part in state]
        raise JevInputError("state must be str, mapping, or sequence of parts")

    image_url = _normalize_image_data_uri(image_b64)
    image_part: dict[str, Any] = {"type": "image_url", "image_url": {"url": image_url}}

    if isinstance(state, str):
        parts: list[dict[str, Any]] = []
        if state:
            parts.append({"type": "text", "text": state})
        parts.append(image_part)
        return parts
    if isinstance(state, Mapping):
        text_repr = json.dumps(dict(state), ensure_ascii=False)
        return [{"type": "text", "text": text_repr}, image_part]
    if is_parts_seq:
        parts = [dict(part) for part in state]
        parts.append(image_part)
        return parts
    raise JevInputError("state must be str, mapping, or sequence of parts")


def _extract_error_detail(response: httpx.Response) -> str:
    """Extrai mensagem de erro sanitizada sem expor segredos ou headers."""
    try:
        payload = response.json()
    except ValueError:
        text = response.text.strip()
        return text[:400] if text else f"HTTP {response.status_code}"

    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:500]
        if payload.get("message"):
            return str(payload["message"])[:500]
    return json.dumps(payload, ensure_ascii=False)[:500]


def _parse_float_map(raw_map: Any, *, field_name: str) -> dict[str, float]:
    if raw_map is None:
        return {}
    if not isinstance(raw_map, Mapping):
        raise JevResponseError(f"Expected mapping for {field_name}")
    parsed: dict[str, float] = {}
    for key, value in raw_map.items():
        try:
            parsed[str(key)] = float(value)
        except (TypeError, ValueError) as exc:
            raise JevResponseError(f"Invalid float in {field_name}[{key!r}]") from exc
    return parsed


def _parse_answer(
    qid: str,
    spec: Mapping[str, Any],
    raw_answer: Any,
    *,
    threshold: float,
) -> JevAnswerResult:
    if not isinstance(raw_answer, Mapping):
        raise JevResponseError(f"Answer for {qid!r} must be an object")

    expected_type = str(spec.get("type", "")).strip()
    actual_type = str(raw_answer.get("type", expected_type)).strip()
    if expected_type and actual_type != expected_type:
        raise JevResponseError(
            f"Answer type mismatch for {qid!r}: expected {expected_type!r}, got {actual_type!r}"
        )

    raw_copy = dict(raw_answer)
    try:
        if actual_type == "noul":
            if "noul" not in raw_answer:
                raise JevResponseError(f"Missing 'noul' field in answer for {qid!r}")
            prob = float(raw_answer["noul"])
            return JevBinaryResult(
                probability=prob,
                decision=prob >= threshold,
                raw=raw_copy,
            )

        if actual_type == "choice":
            choice_val = raw_answer.get("choice")
            if not isinstance(choice_val, str) or not choice_val:
                raise JevResponseError(f"Missing 'choice' string in answer for {qid!r}")
            probs = _parse_float_map(raw_answer.get("probabilities"), field_name="probabilities")
            confidence = float(raw_answer.get("confidence", probs.get(choice_val, 0.0)))
            return JevChoiceResult(
                choice=choice_val,
                probabilities=probs,
                confidence=confidence,
                raw=raw_copy,
            )

        if actual_type == "score":
            if "score" not in raw_answer:
                raise JevResponseError(f"Missing 'score' field in answer for {qid!r}")
            raw_score = float(raw_answer["score"])
            raw_legend = raw_answer.get("legend")
            legend: dict[str, str] = (
                {str(k): str(v) for k, v in raw_legend.items()}
                if isinstance(raw_legend, Mapping)
                else {}
            )
            criteria = spec.get("criteria")
            criteria_count = len(criteria) if isinstance(criteria, Sequence) else 0
            level_count = len(legend) if legend else criteria_count
            max_score = float(max(level_count - 1, 1))
            if raw_score < 0.0 or raw_score > max_score + 1e-6:
                raise JevResponseError(
                    f"Score {raw_score} out of expected range [0, {max_score}] for {qid!r}"
                )
            normalized = max(0.0, min(1.0, raw_score / max_score))
            probs = _parse_float_map(raw_answer.get("probabilities"), field_name="probabilities")
            confidence = float(raw_answer.get("confidence", 0.0))
            return JevScoreResult(
                score=normalized,
                raw_score=raw_score,
                max_score=max_score,
                probabilities=probs,
                legend=legend,
                confidence=confidence,
                raw=raw_copy,
            )
    except (TypeError, ValueError, ValidationError) as exc:
        raise JevResponseError(f"Invalid answer payload for {qid!r}: {exc}") from exc

    raise JevResponseError(f"Unsupported question type {actual_type!r} for {qid!r}")


def _extract_jev_usage_metrics(
    usage: Mapping[str, Any],
) -> tuple[float | None, int | None, int | None, int | None]:
    """Extrai ``(cost_usd, input_tokens, output_tokens, cached_tokens)`` de ``usage``."""
    cost_usd: float | None = None
    for key in ("cost", "total_cost", "cost_usd"):
        raw = usage.get(key)
        if raw is None or isinstance(raw, bool):
            continue
        try:
            parsed = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(parsed) and parsed > 0.0:
            cost_usd = parsed
            break

    def _opt_int(val: Any) -> int | None:
        if val is None or isinstance(val, bool):
            return None
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    input_tokens = _opt_int(usage.get("prompt_tokens"))
    if input_tokens is None:
        input_tokens = _opt_int(usage.get("input_tokens"))

    output_tokens = _opt_int(usage.get("completion_tokens"))
    if output_tokens is None:
        output_tokens = _opt_int(usage.get("output_tokens"))

    cached_tokens = _opt_int(usage.get("cached_tokens"))
    if cached_tokens is None:
        details = usage.get("prompt_tokens_details")
        if isinstance(details, Mapping):
            cached_tokens = _opt_int(details.get("cached_tokens"))

    return cost_usd, input_tokens, output_tokens, cached_tokens


def record_jev_usage(
    db_path: Path | None,
    decision_resp: JevDecisionResponse,
    *,
    stage: str | None = None,
    job_id: str | None = None,
    latency_ms: float | None = None,
    session_id: str | None = None,
) -> bool:
    """Persiste uso/custo de uma resposta ``JevDecisionResponse`` em ``jobs.db`` (best-effort)."""
    cost_usd, input_tokens, output_tokens, cached_tokens = _extract_jev_usage_metrics(
        decision_resp.usage
    )
    if cost_usd is None and input_tokens is None and output_tokens is None:
        return False
    source_key = f"jev:{decision_resp.id}" if decision_resp.id else None
    return record_usage_best_effort(
        db_path,
        session_id=session_id,
        stage=stage,
        event_name="jev decision response",
        job_id=job_id,
        model=decision_resp.model,
        provider=decision_resp.provider,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        cost_usd=cost_usd if cost_usd is not None else 0.0,
        latency_ms=latency_ms,
        source_key=source_key,
    )


# --------------------------------------------------------------------------- #
# Cliente principal
# --------------------------------------------------------------------------- #
class JevClient:
    """Cliente assíncrono para TypeSafe Jev (``POST /api/alpha/decisions``)."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
        max_retries: int = 2,
        retry_base_delay: float = 0.5,
        threshold: float = 0.5,
        db_path: Path | None = None,
        usage_recorder: Callable[[dict[str, Any]], None] | None = None,
        stage: str | None = None,
    ) -> None:
        if max_retries < 0:
            raise JevInputError("max_retries must be >= 0")
        if retry_base_delay < 0:
            raise JevInputError("retry_base_delay must be >= 0")
        if not 0.0 <= threshold <= 1.0:
            raise JevInputError("threshold must be between 0.0 and 1.0")

        self._settings = settings or get_settings()
        self._transport = transport
        self._client = client
        self._owns_client = client is None
        self._max_retries = max_retries
        self._retry_base_delay = retry_base_delay
        self._threshold = threshold
        self._db_path = db_path
        self._usage_recorder = usage_recorder
        self._stage = stage
        self._concurrency = max(1, int(self._settings.JEV_CONCURRENCY))
        self._semaphores: dict[asyncio.AbstractEventLoop, asyncio.Semaphore] = {}

    async def __aenter__(self) -> JevClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        sem = self._semaphores.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(self._concurrency)
            self._semaphores[loop] = sem
        return sem

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            kwargs: dict[str, Any] = {
                "timeout": httpx.Timeout(self._settings.JEV_TIMEOUT_SECONDS),
            }
            if self._transport is not None:
                kwargs["transport"] = self._transport
            self._client = httpx.AsyncClient(**kwargs)
            self._owns_client = True
        return self._client

    def _build_headers(self) -> dict[str, str]:
        api_key = self._settings.OPENROUTER_API_KEY.get_secret_value().strip()
        if not api_key:
            raise JevInputError("OPENROUTER_API_KEY cannot be empty")
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def _retry_delay(self, attempt: int, response: httpx.Response | None) -> float:
        delay = self._retry_base_delay * (2**attempt)
        if response is not None and response.status_code == 429:
            raw_after = response.headers.get("retry-after")
            if raw_after is not None:
                try:
                    parsed = float(raw_after.strip())
                except ValueError:
                    parsed = -1.0
                if parsed >= 0.0:
                    delay = min(max(delay, parsed), _MAX_RETRY_AFTER_SECONDS)
        return delay

    async def _post_with_retries(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = self._settings.JEV_DECISIONS_URL
        headers = self._build_headers()
        client = self._get_client()

        async with self._get_semaphore():
            for attempt in range(self._max_retries + 1):
                try:
                    response = await client.post(url, headers=headers, json=payload)
                except httpx.TimeoutException as exc:
                    if attempt < self._max_retries:
                        delay = self._retry_delay(attempt, None)
                        logger.warning(
                            "Jev request timed out; retrying",
                            extra={"attempt": attempt + 1, "delay_s": delay},
                        )
                        if delay > 0:
                            await asyncio.sleep(delay)
                        continue
                    raise JevTimeoutError("OpenRouter Decisions API request timed out") from exc
                except httpx.TransportError as exc:
                    if attempt < self._max_retries:
                        delay = self._retry_delay(attempt, None)
                        logger.warning(
                            "Jev transport error; retrying",
                            extra={"attempt": attempt + 1, "delay_s": delay, "error": type(exc).__name__},
                        )
                        if delay > 0:
                            await asyncio.sleep(delay)
                        continue
                    raise JevTransportError(
                        f"OpenRouter Decisions API transport error: {type(exc).__name__}"
                    ) from exc

                if response.status_code == 429 or 500 <= response.status_code < 600:
                    detail = _extract_error_detail(response)
                    if attempt < self._max_retries:
                        delay = self._retry_delay(attempt, response)
                        logger.warning(
                            "Jev transient HTTP error; retrying",
                            extra={
                                "status_code": response.status_code,
                                "attempt": attempt + 1,
                                "delay_s": delay,
                            },
                        )
                        if delay > 0:
                            await asyncio.sleep(delay)
                        continue
                    raise JevHTTPError(response.status_code, detail)

                if response.status_code >= 400:
                    raise JevHTTPError(response.status_code, _extract_error_detail(response))

                try:
                    body = response.json()
                except ValueError as exc:
                    raise JevResponseError("OpenRouter Decisions API returned invalid JSON") from exc

                if not isinstance(body, dict):
                    raise JevResponseError("OpenRouter Decisions API response must be a JSON object")
                return body

        raise JevError("Unreachable retry loop termination")  # pragma: no cover

    async def decide(
        self,
        state: JevStateInput,
        questions: Mapping[str, Mapping[str, Any]],
        image_b64: str | bytes | bytearray | None = None,
        *,
        job_id: str | None = None,
        stage: str | None = None,
    ) -> JevDecisionResponse:
        """Executa uma ou mais perguntas tipadas na Decisions API."""
        if not questions:
            raise JevInputError("questions mapping cannot be empty")

        normalized_questions: dict[str, dict[str, Any]] = {
            str(qid): dict(spec) for qid, spec in questions.items()
        }
        payload: dict[str, Any] = {
            "model": self._settings.JEV_MODEL,
            "state": _build_state_payload(state, image_b64),
            "questions": normalized_questions,
        }

        started = time.perf_counter()
        logger.debug(
            "jev decision request",
            extra={
                "model": self._settings.JEV_MODEL,
                "url": self._settings.JEV_DECISIONS_URL,
                "questions": {
                    qid: str(spec.get("type") or "")
                    for qid, spec in normalized_questions.items()
                },
                "has_image": image_b64 is not None,
                "state_preview": (
                    state[:500]
                    if isinstance(state, str)
                    else f"{type(state).__name__}"
                ),
            },
        )
        body = await self._post_with_retries(payload)
        raw_answers = body.get("answers")
        if not isinstance(raw_answers, Mapping):
            raise JevResponseError("Decisions API response missing 'answers' object")

        parsed_answers: dict[str, JevAnswerResult] = {}
        for qid, spec in normalized_questions.items():
            if qid not in raw_answers:
                raise JevResponseError(f"Decisions API response missing answer for {qid!r}")
            parsed_answers[qid] = _parse_answer(
                qid,
                spec,
                raw_answers[qid],
                threshold=self._threshold,
            )

        raw_usage = body.get("usage")
        usage = dict(raw_usage) if isinstance(raw_usage, Mapping) else {}
        decision_resp = JevDecisionResponse(
            id=str(body["id"]) if body.get("id") is not None else None,
            model=str(body.get("model") or self._settings.JEV_MODEL),
            provider=str(body["provider"]) if body.get("provider") is not None else None,
            answers=parsed_answers,
            usage=usage,
            raw=body,
        )
        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
        cost_usd, input_tokens, output_tokens, cached_tokens = _extract_jev_usage_metrics(usage)
        log_extra: dict[str, Any] = {
            "response_id": decision_resp.id,
            "model": decision_resp.model,
            "provider": decision_resp.provider,
            "latency_ms": latency_ms,
            "usage": usage,
            "answers": {
                qid: ans.model_dump(exclude={"raw"})
                for qid, ans in parsed_answers.items()
            },
        }
        if job_id:
            log_extra["job_id"] = job_id
        if cost_usd is not None and cost_usd > 0.0:
            log_extra["cost_usd"] = cost_usd
        logger.debug("jev decision response", extra=log_extra)

        effective_stage = stage or self._stage
        if self._usage_recorder is not None:
            try:
                self._usage_recorder(
                    {
                        "event_name": "jev decision response",
                        "stage": effective_stage,
                        "job_id": job_id,
                        "model": decision_resp.model,
                        "provider": decision_resp.provider,
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "cached_tokens": cached_tokens,
                        "cost_usd": cost_usd if cost_usd is not None else 0.0,
                        "latency_ms": latency_ms,
                        "source_key": f"jev:{decision_resp.id}" if decision_resp.id else None,
                        "usage": usage,
                    }
                )
            except Exception as exc:
                logger.debug("usage_recorder ignorou erro", extra={"error": str(exc)})
        else:
            target_db = (
                self._db_path
                if self._db_path is not None
                else (
                    self._settings.DB_PATH
                    if self._settings.DB_PATH.exists()
                    else None
                )
            )
            if target_db is not None:
                record_jev_usage(
                    target_db,
                    decision_resp,
                    stage=effective_stage,
                    job_id=job_id,
                    latency_ms=latency_ms,
                )
        return decision_resp

    async def noul(
        self,
        state: JevStateInput,
        query: str,
        image_b64: str | bytes | bytearray | None = None,
        *,
        criteria: Mapping[str, str] | None = None,
        question_id: str = "decision",
    ) -> JevBinaryResult:
        """Pergunta binária (``type="noul"``), retornando probabilidade em ``[0, 1]``."""
        instructions = query.strip()
        if not instructions:
            raise JevInputError("query cannot be empty")
        spec: dict[str, Any] = {
            "type": "noul",
            "instructions": instructions,
        }
        if criteria is not None:
            spec["criteria"] = {str(k): str(v) for k, v in criteria.items()}

        res = await self.decide(state, {question_id: spec}, image_b64=image_b64)
        answer = res.answers[question_id]
        assert isinstance(answer, JevBinaryResult)
        return answer

    async def choice(
        self,
        state: JevStateInput,
        options: Sequence[str] | Mapping[str, str],
        query: str,
        image_b64: str | bytes | bytearray | None = None,
        *,
        question_id: str = "decision",
    ) -> JevChoiceResult:
        """Classificação categórica (``type="choice"``) entre rótulos discretos."""
        instructions = query.strip()
        if not instructions:
            raise JevInputError("query cannot be empty")

        if isinstance(options, Mapping):
            criteria_map = {str(k).strip(): str(v).strip() for k, v in options.items() if str(k).strip()}
        elif isinstance(options, Sequence) and not isinstance(options, (str, bytes, bytearray)):
            criteria_map = {str(opt).strip(): str(opt).strip() for opt in options if str(opt).strip()}
        else:
            raise JevInputError("options must be a non-empty sequence or mapping")

        if not criteria_map:
            raise JevInputError("options cannot be empty")

        spec: dict[str, Any] = {
            "type": "choice",
            "instructions": instructions,
            "criteria": criteria_map,
        }
        res = await self.decide(state, {question_id: spec}, image_b64=image_b64)
        answer = res.answers[question_id]
        assert isinstance(answer, JevChoiceResult)
        return answer

    async def score(
        self,
        state: JevStateInput,
        query: str,
        image_b64: str | bytes | bytearray | None = None,
        *,
        criteria: Sequence[str] | None = None,
        question_id: str = "decision",
    ) -> JevScoreResult:
        """Avaliação ordinal (``type="score"``) normalizada para ``[0.0, 1.0]``."""
        instructions = query.strip()
        if not instructions:
            raise JevInputError("query cannot be empty")

        effective_criteria = (
            [str(item).strip() for item in criteria if str(item).strip()]
            if criteria is not None
            else list(DEFAULT_SCORE_CRITERIA)
        )
        if not 2 <= len(effective_criteria) <= 10:
            raise JevInputError("score criteria must contain between 2 and 10 levels")

        spec: dict[str, Any] = {
            "type": "score",
            "instructions": instructions,
            "criteria": effective_criteria,
        }
        res = await self.decide(state, {question_id: spec}, image_b64=image_b64)
        answer = res.answers[question_id]
        assert isinstance(answer, JevScoreResult)
        return answer


__all__ = [
    "DEFAULT_SCORE_CRITERIA",
    "JevAnswerResult",
    "JevBinaryResult",
    "JevChoiceResult",
    "JevClient",
    "JevDecisionResponse",
    "JevError",
    "JevHTTPError",
    "JevInputError",
    "JevResponseError",
    "JevScoreResult",
    "JevStateInput",
    "JevTimeoutError",
    "JevTransportError",
    "record_jev_usage",
]
