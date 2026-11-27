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

from app.gateway.capability.quota.profiles import (
    DEFAULT_TIMEOUT_PROFILE, TIMEOUT_PROFILES, TimeoutProfile,
)

from app.gateway.capability.keypool import CANONICAL_MODELS

# 稳态占比与突发占比分开固定，不做配置项：
# 一旦可配就等于允许把 burst 调出 RPM 上界，硬保证立刻失效。
# 硬上限 = (RATE_RATIO + BURST_RATIO) × rpm = 0.9 × rpm
# 留 10% 缓冲：我方滑动窗口与上游固定窗口不重合时可能叠加

RATE_RATIO = 0.7

BURST_RATIO = 0.2

@dataclass
class ModelQuota:
    """每模型一份静态配额，由 CANONICAL_MODELS 推导。"""

    model: str
    rpm: int
    rpd: int
    tpm: int
    tier: str
    timeouts: TimeoutProfile

    @property
    def rate(self) -> float:
        """令牌补充速率，个/秒。"""
        return self.rpm * RATE_RATIO / 60.0

    @property
    def burst(self) -> float:
        """桶容量。取 rpm 的 20%，与 RATE_RATIO（0.7）相加后硬上限为 0.9×rpm。

        用 round 而非 floor：安全系数是浮点数，15 × 0.19999999999999996 得 2.9999999999999996，
        floor 会掉到 2，白丢一个突发额度。
        """
        return float(max(1, round(self.rpm * BURST_RATIO)))

    @property
    def in_flight_bound(self) -> float:
        """在途上界 = burst + rate × ceiling。恒等式，只用于容量核算与泄漏告警。"""
        return self.burst + self.rate * self.timeouts.ceiling_s

def build_model_quota(model: str) -> ModelQuota:
    meta = CANONICAL_MODELS.get(model, {})
    tier = meta.get("tier", "flash")
    return ModelQuota(
        model=model,
        rpm=int(meta.get("limit_rpm") or 15),
        rpd=int(meta.get("limit_rpd") or 20),
        tpm=int(meta.get("tpm") or 250_000),
        tier=tier,
        timeouts=TIMEOUT_PROFILES.get(tier, DEFAULT_TIMEOUT_PROFILE),
    )
