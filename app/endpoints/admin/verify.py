"""Key 批量验证端点：从 admin router 拆出的独立端点小组。"""

import asyncio
import time

import httpx
from fastapi import Request
from pydantic import BaseModel

from app.bootstrap import app, key_pool, logger, require_proxy_auth
from app.gateway.capability.keypool import CANONICAL_MODELS
from app.gateway.capability.errors import google_error_message

class BatchVerifyRequest(BaseModel):
    model: str | None = None
    models: list[str] | None = None
    keys: list[str] | None = None
    probe_type: str = "ping"


class DeleteBatchesRequest(BaseModel):
    batch_ids: list[str]


@app.post("/v1/keys/verify-batch")
async def verify_batch(req_data: BatchVerifyRequest, request: Request):
    require_proxy_auth(request)
    target_models = []
    if req_data.models:
        target_models = [normalize_model(m) for m in req_data.models if m]
    elif req_data.model:
        target_models = [normalize_model(req_data.model)]
    if not target_models:
        target_models = ["gemini-3.8-flash"]

    probe_type = req_data.probe_type or "ping"

    selected_keys = []
    if req_data.keys:
        for k_name in req_data.keys:
            k = key_pool.find_key_by_name(k_name)
            if k:
                selected_keys.append(k)
    else:
        selected_keys = [k for k in key_pool.keys if not k.get("disabled")]

    if not selected_keys:
        raise HTTPException(status_code=400, detail="未选择任何有效 Key")

    batch_id = f"batch_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    batch_start = time.time()

    async def _test_single(key_info: dict, m_target: str) -> dict:
        api_key = key_info["key"]
        k_name = key_info["name"]
        t0 = time.time()
        now_ts = time.time()
        can_consume, reason = key_pool.can_consume(key_info, m_target, check_concurrency=False, now=now_ts)
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                if probe_type == "generate":
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{m_target}:generateContent?key={api_key}"
                    payload = {
                        "contents": [{"parts": [{"text": "Hi"}]}],
                        "generationConfig": {"maxOutputTokens": 1},
                    }
                    resp = await client.post(url, json=payload)
                else:
                    # Health 探针 (GET models/{model}，验证权限且 0 配额消耗)
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{m_target}?key={api_key}"
                    resp = await client.get(url)

                lat = round((time.time() - t0) * 1000, 1)
                if resp.status_code == 200:
                    return {
                        "key_name": k_name,
                        "key_prefix": key_pool._mask_key(api_key),
                        "model": m_target,
                        "probe_type": probe_type,
                        "status": "Success",
                        "status_code": 200,
                        "latency_ms": lat,
                        "can_consume": can_consume,
                        "reason": reason,
                        "message": "生成连通测试正常 (HTTP 200)" if probe_type == "generate" else "模型支持且接口健康 (0额度消耗)",
                    }
                err_msg = google_error_message(resp)
                if resp.status_code == 503:
                    st = "HighDemand"
                elif resp.status_code == 429:
                    st = "RateLimited"
                elif resp.status_code in (401, 403):
                    st = "AuthError"
                else:
                    st = "Failed"
                return {
                    "key_name": k_name,
                    "key_prefix": key_pool._mask_key(api_key),
                    "model": m_target,
                    "probe_type": probe_type,
                    "status": st,
                    "status_code": resp.status_code,
                    "latency_ms": lat,
                    "can_consume": can_consume,
                    "reason": reason,
                    "message": err_msg,
                }
        except Exception as e:
            lat = round((time.time() - t0) * 1000, 1)
            return {
                "key_name": k_name,
                "key_prefix": key_pool._mask_key(api_key),
                "model": m_target,
                "probe_type": probe_type,
                "status": "Failed",
                "status_code": 500,
                "latency_ms": lat,
                "can_consume": False,
                "reason": "Exception",
                "message": f"连接异常: {str(e)}",
            }

    tasks = [
        _test_single(k, m)
        for k in selected_keys
        for m in target_models
    ]
    records = await asyncio.gather(*tasks)

    success_cnt = sum(1 for r in records if r["status"] == "Success")
    cooling_cnt = sum(1 for r in records if r["status"] in ("HighDemand", "RateLimited"))
    failed_cnt = sum(1 for r in records if r["status"] in ("Failed", "AuthError"))

    models_display = ", ".join(target_models) if len(target_models) <= 3 else f"{len(target_models)} 款模型"
    batch_record = {
        "batch_id": batch_id,
        "verified_at": int(batch_start),
        "model": models_display,
        "probe_type": probe_type,
        "total": len(records),
        "success_count": success_cnt,
        "cooling_count": cooling_cnt,
        "failed_count": failed_cnt,
        "records": records,
    }
    key_pool.add_verification_batch(batch_record)
    return batch_record


@app.get("/v1/keys/verify-history")
async def get_verify_history():
    return {
        "status": "ok",
        "batches": key_pool.get_verification_batches(),
    }


@app.delete("/v1/keys/verify-history")
async def delete_verify_batches(req_data: DeleteBatchesRequest, request: Request):
    require_proxy_auth(request)
    key_pool.delete_verification_batches(req_data.batch_ids)
    return {"status": "ok", "deleted": req_data.batch_ids}


@app.delete("/v1/keys/verify-history/{batch_id}")
async def delete_single_verify_batch(batch_id: str, request: Request):
    require_proxy_auth(request)
    key_pool.delete_verification_batches([batch_id])
    return {"status": "ok", "deleted": [batch_id]}
