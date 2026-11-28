"""OpenAI 兼容的模型列表端点。"""

import time

import httpx
from fastapi import Request

from app.bootstrap import (
    AVAILABLE_MODELS,
    app,
    key_pool,
    logger,
    require_proxy_auth,
)

_OFFICIAL_MODELS_CACHE = {"models": [], "cached_at": 0.0}


@app.get("/v1/models")
async def list_models(request: Request):
    require_proxy_auth(request)
    now = time.time()
    # Cache for 10 minutes
    if not _OFFICIAL_MODELS_CACHE["models"] or (now - _OFFICIAL_MODELS_CACHE["cached_at"] > 600):
        key_info = key_pool.acquire_key()
        if key_info:
            api_key = key_info["key"]
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}")
                    if resp.status_code == 200:
                        raw_models = resp.json().get("models", [])
                        official_ids = [m["name"].replace("models/", "") for m in raw_models]
                        _OFFICIAL_MODELS_CACHE["models"] = official_ids
                        _OFFICIAL_MODELS_CACHE["cached_at"] = now
            except Exception as e:
                logger.warning("Failed to fetch official models from Google, falling back to local list: %s", e)
            finally:
                key_pool.release(api_key)

    model_ids = list(dict.fromkeys((_OFFICIAL_MODELS_CACHE["models"] or []) + AVAILABLE_MODELS))
    return {
        "object": "list",
        "data": [
            {"id": model, "object": "model", "owned_by": "google"}
            for model in model_ids
        ],
    }
