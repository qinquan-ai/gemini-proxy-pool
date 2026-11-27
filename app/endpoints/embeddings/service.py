"""embeddings 上游执行：复用 run_candidates 的重试与结算，不另写一套。"""

import time

import httpx
from fastapi.responses import JSONResponse

from app.gateway.pipeline import outcome_from_status, run_candidates, slot_headers
from app.gateway.capability.protocol import (
    embedding_response_to_openai,
    embedding_tag,
)
from app.gateway.capability.errors import (
    google_error_message,
    openai_error,
    retry_after_seconds,
    usage_metadata_from_payload,
)
from app.bootstrap import logger, record_trace


def upstream_url(model: str) -> str:
    return (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:batchEmbedContents"
    )


def _result_from_response(resp: httpx.Response, cost_ms: float):
    from app.gateway.pipeline import AttemptResult

    if resp.status_code == 200:
        try:
            data = resp.json()
        except ValueError as exc:
            return AttemptResult(
                ok=False,
                status=502,
                error=f"Malformed upstream JSON: {exc}",
                outcome="server_error",
                cost_ms=cost_ms,
            )
        return AttemptResult(
            ok=True,
            status=200,
            payload=data,
            usage=usage_metadata_from_payload(data),
            outcome="ok",
            cost_ms=cost_ms,
        )
    status = resp.status_code
    return AttemptResult(
        ok=False,
        status=status,
        error=google_error_message(resp),
        outcome=outcome_from_status(status),
        cost_ms=cost_ms,
        retry_after_s=retry_after_seconds(resp) if status == 429 else None,
        terminal=status in (400, 401, 403, 404),
    )


async def complete_embeddings(
    client: httpx.AsyncClient,
    payload: dict,
    spec,
    *,
    model: str,
    encoding_format: str,
    expected_count: int,
    expected_dimensions: int | None = None,
    registry=None,
    pool=None,
) -> JSONResponse:
    from app.bootstrap import key_pool, slot_registry

    registry = registry or slot_registry
    pool = pool or key_pool
    started = time.time()

    async def attempt(key_info: dict, cand_model: str, lease):
        t0 = time.time()
        try:
            resp = await client.post(
                upstream_url(cand_model),
                headers={
                    "x-goog-api-key": key_info["key"],
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=httpx.Timeout(spec.timeout_s),
            )
        except httpx.TimeoutException as exc:
            from app.gateway.pipeline import AttemptResult

            return AttemptResult(
                ok=False,
                status=504,
                error=f"Upstream timeout: {exc}",
                outcome="timeout",
                cost_ms=(time.time() - t0) * 1000,
            )
        except (httpx.HTTPError, OSError) as exc:
            from app.gateway.pipeline import AttemptResult

            return AttemptResult(
                ok=False,
                status=504,
                error=f"Transport error: {exc}",
                outcome="server_error",
                cost_ms=(time.time() - t0) * 1000,
            )
        return _result_from_response(resp, (time.time() - t0) * 1000)

    winner, result = await run_candidates(spec, registry, pool, attempt)
    headers = slot_headers(
        spec,
        model_used=winner.model if winner else "",
        key_used=winner.key_name if winner else "",
        result=result,
        pool=pool,
    )

    if not result.ok or result.payload is None:
        record_trace(
            "OpenAI Compat",
            "POST",
            "/v1/embeddings",
            winner.model if winner else spec.model,
            winner.key_name if winner else "N/A",
            result.status or 503,
            (time.time() - started) * 1000,
            error=result.error,
            route_mode=spec.label,
        )
        return openai_error(
            result.error or "All candidate keys/models unavailable",
            result.status or 503,
            result.reason or "service_unavailable",
            headers=headers,
        )

    try:
        response_body = embedding_response_to_openai(
            result.payload,
            model=winner.model,
            encoding_format=encoding_format,
            expected_count=expected_count,
            expected_dimensions=expected_dimensions,
        )
    except ValueError as exc:
        record_trace(
            "OpenAI Compat",
            "POST",
            "/v1/embeddings",
            winner.model,
            winner.key_name,
            502,
            (time.time() - started) * 1000,
            error=str(exc),
            route_mode=spec.label,
        )
        return openai_error(str(exc), 502, "invalid_upstream_response", headers=headers)

    record_trace(
        "OpenAI Compat",
        "POST",
        "/v1/embeddings",
        winner.model,
        winner.key_name,
        200,
        (time.time() - started) * 1000,
        tokens=result.usage,
        route_mode=spec.label,
    )
    logger.info(
        "embeddings ok model=%s key=%s count=%d",
        winner.model,
        winner.key_name,
        len(response_body["data"]),
    )
    headers["X-Request-Tag"] = embedding_tag()
    return JSONResponse(headers=headers, content=response_body)
