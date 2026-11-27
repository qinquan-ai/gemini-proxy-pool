"""OpenAI 兼容 embeddings 入口：POST /v1/embeddings。

薄路由：鉴权、参数解析、转换、调用执行层、错误映射。
业务与协议转换分别在 core/embedding_adapter.py 和 consumer/embedding.py。
"""

from fastapi import Request

from fastapi import HTTPException

from app.consumer.embedding import complete_embeddings
from app.core.embedding_adapter import (
    EmbeddingInputError,
    build_batch_payload,
    normalize_embedding_model,
    normalize_inputs,
)
from app.execution.classify import openai_error
from app.runtime import app, get_http_client, require_proxy_auth, slot_registry
from app.scheduling.policy import DeadlineBelowFloor, parse_route_spec


@app.post("/v1/embeddings")
async def embeddings(request: Request):
    try:
        require_proxy_auth(request)
    except HTTPException as exc:
        return openai_error(str(exc.detail), exc.status_code, "invalid_api_key")

    try:
        body = await request.json()
    except Exception:
        return openai_error("Invalid JSON body", 400, "invalid_request_error")

    if not isinstance(body, dict):
        return openai_error("Body must be an object", 400, "invalid_request_error")

    # 嵌入端点不开放模型降级：fallback 只走字符校验，可能把 chat 模型拼进
    # batchEmbedContents URL。这里直接拒绝，保证候选集只有白名单里的单模型。
    if (
        request.headers.get("x-fallback-models")
        or request.headers.get("x-allow-model-switch")
        or body.get("fallback_models")
        or body.get("allow_model_switch")
    ):
        return openai_error(
            "Model fallback is not supported for /v1/embeddings",
            400,
            "invalid_request_error",
        )

    task_type = request.headers.get("x-embedding-task-type") or None
    if task_type:
        task_type = task_type.strip().upper()

    try:
        model = normalize_embedding_model(body.get("model"))
        inputs = normalize_inputs(body.get("input"))
        expected_count = len(inputs)
        expected_dimensions = body.get("dimensions")
        payload = build_batch_payload(body, model=model, task_type=task_type)
    except EmbeddingInputError as exc:
        return openai_error(str(exc), 400, "invalid_request_error")

    encoding_format = body.get("encoding_format", "float")
    try:
        spec = parse_route_spec(
            request,
            body,
            model=model,
            is_stream=False,
            timeouts_for=slot_registry.timeouts_for,
        )
    except DeadlineBelowFloor as exc:
        return openai_error(
            f"X-Request-Timeout-Ms={exc.requested_s * 1000:.0f} is below the floor of "
            f"{exc.floor_s * 1000:.0f} ms",
            400,
            "invalid_request_error",
        )

    client = get_http_client(request)
    return await complete_embeddings(
        client,
        payload,
        spec,
        model=model,
        encoding_format=encoding_format,
        expected_count=expected_count,
        expected_dimensions=expected_dimensions,
    )
