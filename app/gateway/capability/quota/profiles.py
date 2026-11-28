"""令牌桶限速与配额账本。

单一职责：判定某个 (key, model) 此刻能否发出一次请求，以及一次请求结束后如何记账。
候选选择见 ``scheduling/policy.py``，请求执行见 ``consumer/dispatch.py``。

账本字段复用 KeyManager 的 ``model_quotas[model]``，不另存一份：

* ``used_today``      今日已发往上游的请求数，限流与面板都读它（权威账本）
* ``success_today``   今日成功数，仅统计，不参与限流判定
* ``cooldown_until``  冷却截止时刻

令牌与预留计数属于运行时状态，只在本模块内存中，不落盘。
"""

import os
import threading
import time
from collections import deque
from dataclasses import dataclass

from app.config import get as cfg_get
from app.gateway.capability.keypool import CANONICAL_MODELS

# 稳态占比与突发占比分开固定，不做配置项：
# 一旦可配就等于允许把 burst 调出 RPM 上界，硬保证立刻失效。
# 硬上限 = (RATE_RATIO + BURST_RATIO) × rpm = 0.9 × rpm
# 留 10% 缓冲：我方滑动窗口与上游固定窗口不重合时可能叠加

def _env_float(name: str, default: float) -> float:
    raw = cfg_get(name, str(default)).strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default

@dataclass
class TimeoutProfile:
    """一类请求的超时区间。低于 floor 直接拒，高于 ceiling 截断。"""

    name: str
    floor_s: float
    default_s: float
    ceiling_s: float
    ttfb_s: float | None = None

    def clamp(self, requested_s: float | None) -> tuple[float | None, str | None]:
        """返回 (生效超时, 错误码)。错误码非空表示应当拒绝，不投递。"""
        if requested_s is None:
            return self.default_s, None
        if requested_s < self.floor_s:
            return None, "deadline_below_floor"
        if requested_s > self.ceiling_s:
            return self.ceiling_s, "deadline_truncated"
        return requested_s, None

def build_timeout_profiles() -> dict[str, TimeoutProfile]:
    ttfb = _env_float("TTFB_STREAM_S", 15.0)
    return {
        "lite": TimeoutProfile(
            "lite",
            _env_float("TIMEOUT_LITE_FLOOR_S", 20.0),
            _env_float("TIMEOUT_LITE_DEFAULT_S", 40.0),
            _env_float("TIMEOUT_LITE_CEIL_S", 90.0),
            ttfb,
        ),
        "flash": TimeoutProfile(
            "flash",
            _env_float("TIMEOUT_FLASH_FLOOR_S", 45.0),
            _env_float("TIMEOUT_FLASH_DEFAULT_S", 90.0),
            _env_float("TIMEOUT_FLASH_CEIL_S", 180.0),
            ttfb,
        ),
        "text": TimeoutProfile(
            "text",
            _env_float("TIMEOUT_TEXT_FLOOR_S", 40.0),
            _env_float("TIMEOUT_TEXT_DEFAULT_S", 75.0),
            _env_float("TIMEOUT_TEXT_CEIL_S", 150.0),
            ttfb,
        ),
        # 嵌入是单批短请求。沿用 chat 的 45s 下限会让短预算调用方直接 400。
        "embedding": TimeoutProfile(
            "embedding",
            _env_float("TIMEOUT_EMBEDDING_FLOOR_S", 5.0),
            _env_float("TIMEOUT_EMBEDDING_DEFAULT_S", 30.0),
            _env_float("TIMEOUT_EMBEDDING_CEIL_S", 90.0),
        ),
    }

TIMEOUT_PROFILES = build_timeout_profiles()

DEFAULT_TIMEOUT_PROFILE = TIMEOUT_PROFILES["flash"]
