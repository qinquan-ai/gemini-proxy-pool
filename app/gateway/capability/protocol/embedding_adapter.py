"""OpenAI embeddings 与 Gemini embedContent 的纯协议转换。

不依赖 FastAPI / httpx：只吃 dict，吐 dict，校验失败抛 EmbeddingInputError。
HTTP 适配在 api/embeddings.py，上游调用在 consumer/embedding.py。

字段依据为 2026-11-27 对线上 v1beta 的实测，不是 discovery 文档：
- POST /v1beta/models/{model}:batchEmbedContents
- 请求 {"requests": [{"model": "models/{model}", "content": {"parts": [{"text": "..."}]},
  "outputDimensionality": ..., "taskType": ...}]}
- 响应 {"embeddings": [{"values": [...]}]}
- 实测：outputDimensionality 放 embedContentConfig 子对象会被静默忽略（仍 3072 维），
  放请求条目顶层才生效（返回 768 维）。usageMetadata 上游未返回。
- 实测两个模型 gemini-embedding-001 / gemini-embedding-2 均可用、默认 3072 维、
  都支持 outputDimensionality 降到 768。两者在 AI Studio 限流页是两个独立配额条目，
  各 100 RPM / 30K TPM / 1000 RPD，按 (Key, 模型) 分别记账，不共享额度。
- text-embedding-004 / text-embedding-005 / gemini-embedding-1.0 元数据均 404。
"""

from app.config import ConfigKey, get as cfg_get

from app.shared import request_tag

DEFAULT_EMBEDDING_MODEL = cfg_get(ConfigKey.GEMINI_EMBEDDING_MODEL).strip() or "gemini-embedding-001"

# 文档化支持的嵌入模型。白名单防止任意模型名进账本和上游 URL。
# 2026-11-27 实测：两个模型元数据 200、batchEmbedContents 200、降维 768 生效。
# text-embedding-004 / text-embedding-005 / gemini-embedding-1.0 均 404，不收录。
SUPPORTED_EMBEDDING_MODELS = ("gemini-embedding-001", "gemini-embedding-2")

# OpenAI 允许的 taskType 扩展；Gemini 枚举见官方文档。
TASK_TYPES = (
    "TASK_TYPE_UNSPECIFIED",
    "RETRIEVAL_QUERY",
    "RETRIEVAL_DOCUMENT",
    "SEMANTIC_SIMILARITY",
    "CLASSIFICATION",
    "CLUSTERING",
    "QUESTION_ANSWERING",
    "FACT_VERIFICATION",
    "CODE_RETRIEVAL_QUERY",
)

MAX_BATCH_SIZE = 256
MAX_INPUT_CHARS = 20_000


class EmbeddingInputError(ValueError):
    """请求体不合法。由路由层转成 OpenAI 风格 400。"""


def normalize_embedding_model(requested: str | None) -> str:
    """校验模型名。空值取默认，白名单外的直接拒。"""
    model = (requested or "").strip() or DEFAULT_EMBEDDING_MODEL
    if model not in SUPPORTED_EMBEDDING_MODELS:
        raise EmbeddingInputError(
            f"Unsupported embedding model: {model}. "
            f"Supported: {', '.join(SUPPORTED_EMBEDDING_MODELS)}"
        )
    return model


def normalize_inputs(raw) -> list[str]:
    """OpenAI input: str 或 list[str]。token id 数组不支持，明确拒绝。"""
    if isinstance(raw, str):
        inputs = [raw]
    elif isinstance(raw, list) and raw:
        if not all(isinstance(item, str) for item in raw):
            raise EmbeddingInputError("input array must contain only strings")
        inputs = list(raw)
    else:
        raise EmbeddingInputError("input must be a non-empty string or array of strings")

    if len(inputs) > MAX_BATCH_SIZE:
        raise EmbeddingInputError(
            f"input batch size {len(inputs)} exceeds limit {MAX_BATCH_SIZE}"
        )
    for index, text in enumerate(inputs):
        if not text:
            raise EmbeddingInputError(f"input[{index}] must not be empty")
        if len(text) > MAX_INPUT_CHARS:
            raise EmbeddingInputError(
                f"input[{index}] exceeds {MAX_INPUT_CHARS} characters"
            )
    return inputs


def _config(task_type: str | None, output_dimensionality: int | None) -> dict:
    config: dict = {}
    if task_type:
        if task_type not in TASK_TYPES:
            raise EmbeddingInputError(f"Unsupported taskType: {task_type}")
        config["taskType"] = task_type
    if output_dimensionality is not None:
        if isinstance(output_dimensionality, bool) or not isinstance(
            output_dimensionality, int
        ):
            raise EmbeddingInputError("dimensions must be an integer")
        if output_dimensionality <= 0:
            raise EmbeddingInputError("dimensions must be positive")
        config["outputDimensionality"] = output_dimensionality
    return config


def build_batch_payload(
    openai_request: dict,
    *,
    model: str,
    task_type: str | None = None,
) -> dict:
    """构造 Gemini batchEmbedContents 请求体。

    OpenAI 没有 taskType 字段，这里由路由层从 X-Embedding-Task-Type 读入。
    dimensions → 请求条目顶层 outputDimensionality（嵌套写法实测无效）。
    encoding_format 只支持 float（默认）与 base64；base64 在响应层编码。
    """
    encoding_format = openai_request.get("encoding_format", "float")
    if encoding_format not in ("float", "base64"):
        raise EmbeddingInputError(
            f"Unsupported encoding_format: {encoding_format}. Use float or base64"
        )

    inputs = normalize_inputs(openai_request.get("input"))
    config = _config(task_type, openai_request.get("dimensions"))
    resource = f"models/{model}"
    requests = []
    for text in inputs:
        item = {
            "model": resource,
            "content": {"parts": [{"text": text}]},
        }
        # 实测：这些字段必须放请求条目顶层；放 embedContentConfig 里会被静默忽略。
        item.update(config)
        requests.append(item)
    return {"requests": requests}


def embedding_response_to_openai(
    data: dict,
    *,
    model: str,
    encoding_format: str = "float",
    expected_count: int | None = None,
    expected_dimensions: int | None = None,
) -> dict:
    """把 Gemini 响应转成 OpenAI embeddings 响应。

    batch 返回的 embeddings 顺序与请求一致，直接按 index 编号。
    条数必须与输入一致，否则 OpenAI 客户端按 index 回填会与文档错位。
    """
    import base64
    import struct

    embeddings = data.get("embeddings", [])
    if not isinstance(embeddings, list) or not embeddings:
        raise ValueError("Upstream returned no embeddings")
    if expected_count is not None and len(embeddings) != expected_count:
        raise ValueError(
            f"Upstream returned {len(embeddings)} embeddings, expected {expected_count}"
        )

    rows = []
    dims_seen = None
    for index, item in enumerate(embeddings):
        values = item.get("values", []) if isinstance(item, dict) else []
        if not isinstance(values, list) or not values:
            raise ValueError(f"embedding[{index}] has no values")
        if dims_seen is None:
            dims_seen = len(values)
        elif len(values) != dims_seen:
            raise ValueError(f"embedding[{index}] dimension mismatch")
        if expected_dimensions is not None and len(values) != expected_dimensions:
            raise ValueError(
                f"embedding[{index}] has {len(values)} dims, expected {expected_dimensions}"
            )
        try:
            if encoding_format == "base64":
                packed = b"".join(struct.pack("<f", float(v)) for v in values)
                vector = base64.b64encode(packed).decode("ascii")
            else:
                vector = values
        except (TypeError, ValueError, OverflowError, struct.error) as exc:
            raise ValueError(f"embedding[{index}] contains invalid values: {exc}") from exc
        rows.append({"object": "embedding", "index": index, "embedding": vector})

    usage = data.get("usageMetadata", {}) or {}
    prompt_tokens = int(usage.get("promptTokenCount", 0) or 0)
    return {
        "object": "list",
        "data": rows,
        "model": model,
        "usage": {"prompt_tokens": prompt_tokens, "total_tokens": prompt_tokens},
    }


def embedding_tag() -> str:
    """给 timing 日志打标，chat 与 embeddings 分开统计。"""
    tag = request_tag.get()
    return f"emb:{tag}" if tag else "emb"
