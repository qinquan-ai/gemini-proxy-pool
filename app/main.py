"""装配层：只负责把 app 与各路由模块组装起来。

业务实现分布：
    runtime        进程级状态（app、Key 池、SlotRegistry、trace、鉴权、HTTP 客户端）
    scheduling     路由契约解析、候选构造、令牌桶与账本
    producer       请求体构造
    execution      错误分类、响应解析、流式转发
    consumer       候选推进、结算、非流式响应
    api            native / openai / admin 三组路由

对外仍以 app.main 为入口，故在此重导出历史符号，避免调用方与测试改动。
"""

from app.bootstrap import (  # noqa: F401
    REQUEST_TRACES,
    app,
    key_pool,
    record_trace,
    slot_registry,
)
from app.gateway.pipeline import (  # noqa: F401
    DeadlineBelowFloor,
    RouteSpec,
    build_candidates,
    extract_fallback_models,
    extract_target_key,
    normalize_model,
    parse_route_spec,
)
from app.gateway.capability.quota import (  # noqa: F401
    ModelQuota,
    SlotRegistry,
    TimeoutProfile,
    build_model_quota,
    build_timeout_profiles,
    rate_limit_mode,
)
from app.gateway.pipeline import run_candidates, slot_headers  # noqa: F401
from app.gateway.pipeline import build_generation_config  # noqa: F401
from app.gateway.capability.errors import (  # noqa: F401
    extract_response_parts,
    is_allowed_native_gemini_path,
    retry_after_seconds,
    usage_metadata_from_sse_tail,
)
# 端点路由：导入各端点作用域以触发路由注册
from app.endpoints import admin, chat, embeddings, native  # noqa: F401
from app.endpoints import chat as openai  # noqa: F401

__all__ = ["app"]
