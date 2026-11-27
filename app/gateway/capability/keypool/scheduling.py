from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import APP_ROOT
from app.gateway.capability.keypool.catalog import (
    CANONICAL_MODELS, DEFAULT_FALLBACK_RPD, DEFAULT_FALLBACK_TPD,
    DEFAULT_MODEL_RPD, DEPRECATED_MODELS, PACIFIC_TZ, PERSISTED_FIELDS,
    PRIMARY_MODELS, UNCOMMON_MODELS,
)
logger = logging.getLogger(__name__)


class KeySchedulingMixin:
    """KeyManager 的职责 mixin；self 由宿主类提供。"""

    def get_min_cooldown_remaining(
        self,
        model: str | None = None,
        target_key_name: str | None = None,
    ) -> float:
        """检查是否有 Key 仅处于短时瞬态退避冷却中（<= 5s），返回最短剩余等待秒数；若无或已长时耗尽，返回 0.0"""
        with self._lock:
            now = self._clock()
            normalized = self._normalize_model(model)
            candidates = [self.find_key_by_name(target_key_name)] if target_key_name else self.keys
            min_cd = float("inf")
            found_transient = False
            for k in candidates:
                if not k or k.get("disabled"):
                    continue
                if k.get("cooldown_until", 0.0) > now + 30.0:
                    continue
                if normalized:
                    m_quota = self._get_model_quota(k, normalized)
                    if m_quota.get("used_today", 0) >= m_quota.get("limit_rpd", DEFAULT_FALLBACK_RPD):
                        continue
                    cd = m_quota.get("cooldown_until", 0.0) - now
                    if 0 < cd <= 5.0:
                        min_cd = min(min_cd, cd)
                        found_transient = True
                else:
                    cd = k.get("cooldown_until", 0.0) - now
                    if 0 < cd <= 5.0:
                        min_cd = min(min_cd, cd)
                        found_transient = True
            return min_cd if found_transient else 0.0

    def can_consume(
        self,
        key_info: dict | None,
        model: str,
        check_concurrency: bool = True,
        now: float | None = None,
    ) -> tuple[bool, str]:
        """原子性判定某 Key 对特定模型当前是否可消费并返回状态归因"""
        if not key_info:
            return False, "KeyNotFound"
        if key_info.get("disabled", False):
            return False, "KeyDisabled"
        cur_time = now if now is not None else self._clock()
        if key_info.get("cooldown_until", 0.0) > cur_time + 30.0:
            return False, "KeyCooling"
        m = self._normalize_model(model)
        if m:
            m_quota = self._get_model_quota(key_info, m)
            limit_rpd = m_quota.get("limit_rpd", DEFAULT_FALLBACK_RPD)
            used_rpd = m_quota.get("used_today", 0)
            if used_rpd >= limit_rpd:
                return False, "RpdExhausted"
            if m_quota.get("cooldown_until", 0.0) > cur_time:
                return False, "ModelCooling"
        # 并发数不再是准入条件：P1 起由 TokenBucket 的令牌与 RPD 共同决定吞吐。
        # check_concurrency 参数保留只为不破坏调用方签名。
        return True, "Available"

    def can_consume_bool(
        self,
        key_info: dict | None,
        model: str,
        check_concurrency: bool = True,
        now: float | None = None,
    ) -> bool:
        """原子性判定某 Key 对特定模型当前是否可消费（仅返回布尔值）"""
        ok, _ = self.can_consume(
            key_info, model, check_concurrency=check_concurrency, now=now
        )
        return ok

    def get_ranked_models(
        self,
        target_model: str,
        key_info: dict | None = None,
        custom_fallbacks: list[str] | None = None,
    ) -> list[dict]:
        """
        计算模型候选队列，实现 RPD > 0.6 后置与动态余量加权排序:
        Tier A (优先池): usage_ratio <= 0.6 且剩余配额 > 0
        Tier B (后置池): usage_ratio > 0.6 且剩余配额 > 0
        Score = remaining_rpd * (1 - usage_ratio) * similarity
        """
        with self._lock:
            now = self._clock()
            target_norm = self._normalize_model(target_model)

            if custom_fallbacks:
                raw_candidates = [self._normalize_model(m) for m in custom_fallbacks if m]
            else:
                # 默认候选只取同族的常用模型：lite 只换 lite，flash 只换 flash，text 只换 text。
                # 跨族一律不换——那要么烧 flash 的 20 RPD，要么把音频任务丢给 TPM 16K 的 gemma。
                family = CANONICAL_MODELS.get(target_norm, {}).get("tier")
                if family:
                    raw_candidates = [
                        m
                        for m in PRIMARY_MODELS
                        if CANONICAL_MODELS.get(m, {}).get("tier") == family
                    ]
                else:
                    raw_candidates = list(PRIMARY_MODELS)
            if target_norm and target_norm not in raw_candidates:
                raw_candidates.insert(0, target_norm)

            candidates = []
            seen = set()
            for m in raw_candidates:
                if m and m not in seen:
                    seen.add(m)
                    candidates.append(m)

            tier_a = []
            tier_b = []

            for m in candidates:
                if key_info:
                    q = self._get_model_quota(key_info, m)
                    used_rpd = q.get("used_today", 0)
                    limit_rpd = q.get("limit_rpd", DEFAULT_FALLBACK_RPD)
                    is_cooling = q.get("cooldown_until", 0.0) > now
                else:
                    active_keys = [k for k in self.keys if not k.get("disabled")]
                    if active_keys:
                        used_rpd = sum(self._get_model_quota(k, m).get("used_today", 0) for k in active_keys) // len(active_keys)
                        limit_rpd = CANONICAL_MODELS.get(m, {}).get("limit_rpd", DEFAULT_FALLBACK_RPD)
                        is_cooling = all(self._get_model_quota(k, m).get("cooldown_until", 0.0) > now for k in active_keys)
                    else:
                        used_rpd = 0
                        limit_rpd = DEFAULT_FALLBACK_RPD
                        is_cooling = False

                remaining_rpd = max(0, limit_rpd - used_rpd)
                if remaining_rpd <= 0:
                    continue

                usage_ratio = round(used_rpd / limit_rpd, 3) if limit_rpd > 0 else 1.0

                if m == target_norm:
                    similarity = 1.0
                elif "lite" in m and "lite" in target_norm:
                    similarity = 0.95
                elif "flash" in m and "flash" in target_norm:
                    similarity = 0.90
                elif "lite" in m:
                    similarity = 0.85
                elif "flash" in m:
                    similarity = 0.80
                else:
                    similarity = 0.70

                item = {
                    "model": m,
                    "usage_ratio": usage_ratio,
                    "remaining_rpd": remaining_rpd,
                    "limit_rpd": limit_rpd,
                    "used_rpd": used_rpd,
                    "similarity": similarity,
                    "is_cooling": is_cooling,
                }

                if usage_ratio <= 0.6:
                    item["tier"] = "A"
                    item["score"] = round(remaining_rpd * similarity, 2)
                    tier_a.append(item)
                else:
                    item["tier"] = "B"
                    score = remaining_rpd * max(0.01, (1.0 - usage_ratio)) * similarity
                    item["score"] = round(score, 3)
                    tier_b.append(item)

            tier_a.sort(key=lambda x: (x["is_cooling"], -x["similarity"], x["usage_ratio"], -x["remaining_rpd"]))
            tier_b.sort(key=lambda x: (x["is_cooling"], -x["score"], -x["remaining_rpd"]))

            return tier_a + tier_b

    def acquire_key(
        self,
        model: str | None = None,
        target_key_name: str | None = None,
        allow_transient_cooling: bool = False,
        check_concurrency: bool = True,
    ) -> dict | None:
        with self._lock:
            if not self.keys:
                return None

            self._check_and_reset_daily()
            now = self._clock()
            normalized_model = self._normalize_model(model)

            # 若明确指定目标 Key，优先且仅尝试该 Key
            if target_key_name:
                key_info = self.find_key_by_name(target_key_name)
                if key_info:
                    if not key_info["disabled"] and key_info["cooldown_until"] <= now:
                        if normalized_model:
                            m_quota = self._get_model_quota(key_info, normalized_model)
                            if m_quota["used_today"] >= m_quota["limit_rpd"]:
                                return None
                            if allow_transient_cooling:
                                if m_quota.get("cooldown_until", 0.0) > now + 15.0:
                                    return None
                            elif m_quota.get("cooldown_until", 0.0) > now:
                                return None
                        key_info["req_count"] += 1
                        key_info["today_req_count"] = key_info.get("today_req_count", 0) + 1
                        key_info["last_used_at"] = now
                        if normalized_model:
                            m_quota = self._get_model_quota(key_info, normalized_model)
                            m_quota["used_today"] += 1
                            key_info.setdefault("model_in_flight", {})[normalized_model] = (
                                key_info.get("model_in_flight", {}).get(normalized_model, 0) + 1
                            )
                            key_info["in_flight"] = sum(key_info.setdefault("model_in_flight", {}).values())
                        else:
                            key_info["in_flight"] = key_info.get("in_flight", 0) + 1
                        self._persist_state()
                        return {"name": key_info["name"], "key": key_info["key"]}
                return None

            for _ in range(len(self.keys)):
                idx = self.current_index
                self.current_index = (self.current_index + 1) % len(self.keys)
                key_info = self.keys[idx]

                if key_info["disabled"] or key_info["cooldown_until"] > now:
                    continue

                if normalized_model:
                    m_quota = self._get_model_quota(key_info, normalized_model)
                    if m_quota["used_today"] >= m_quota["limit_rpd"]:
                        continue
                    if allow_transient_cooling:
                        if m_quota.get("cooldown_until", 0.0) > now + 15.0:
                            continue
                    elif m_quota.get("cooldown_until", 0.0) > now:
                        continue

                key_info["req_count"] += 1
                key_info["today_req_count"] = key_info.get("today_req_count", 0) + 1
                key_info["last_used_at"] = now
                if normalized_model:
                    m_quota = self._get_model_quota(key_info, normalized_model)
                    m_quota["used_today"] += 1
                    key_info.setdefault("model_in_flight", {})[normalized_model] = (
                        key_info.get("model_in_flight", {}).get(normalized_model, 0) + 1
                    )
                    key_info["in_flight"] = sum(key_info.setdefault("model_in_flight", {}).values())
                else:
                    key_info["in_flight"] = key_info.get("in_flight", 0) + 1
                self._persist_state()
                return {"name": key_info["name"], "key": key_info["key"]}

            return None
