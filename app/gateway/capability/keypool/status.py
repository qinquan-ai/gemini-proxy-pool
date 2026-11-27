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


class KeyStatusMixin:
    """KeyManager 的职责 mixin；self 由宿主类提供。"""

    def get_status(self) -> dict:
        with self._lock:
            self._check_and_reset_daily()
            now = self._clock()
            pool = []
            for key_info in self.keys:
                cooldown = max(0, int(key_info["cooldown_until"] - now))
                if key_info["disabled"]:
                    status = "Disabled"
                elif cooldown > 0:
                    status = "Cooling"
                else:
                    status = "Active"

                # 提取该 Key 各模型的实时配额与状态，优先采用 MRU 动态置顶（最新使用的模型排在最前）
                m_map = {}
                base_models = list(CANONICAL_MODELS.keys())
                # 仅将今日有实际调用的额外冷门模型追加至扩展区，避免历史遗留脏模型破坏等高性
                extra_models = [
                    m
                    for m in key_info.get("model_quotas", {}).keys()
                    if m not in CANONICAL_MODELS
                    and m not in DEPRECATED_MODELS
                    and key_info["model_quotas"][m].get("used_today", 0) > 0
                ]
                all_models = base_models + extra_models

                def _mru_sort_key(m_name: str):
                    q_data = key_info.get("model_quotas", {}).get(m_name, {})
                    last_used = float(q_data.get("last_used_at", 0.0) or 0.0)
                    base_idx = base_models.index(m_name) if m_name in base_models else 999
                    return (0 if last_used > 0 else 1, -last_used, base_idx)

                all_models.sort(key=_mru_sort_key)

                used_today_total = 0
                limit_rpd_total = 0
                for m in all_models:
                    q = self._get_model_quota(key_info, m)
                    limit_rpd = q.get("limit_rpd", DEFAULT_FALLBACK_RPD)
                    limit_tpd = q.get("limit_tpd", DEFAULT_FALLBACK_TPD)
                    used_rpd = q.get("used_today", 0)
                    used_tpd = q.get("today_tokens", 0)
                    remaining_rpd = max(0, limit_rpd - used_rpd)
                    is_cooling = q.get("cooldown_until", 0.0) > now
                    m_status = (
                        "Disabled"
                        if key_info["disabled"]
                        else (
                            "RateLimited"
                            if is_cooling
                            else ("Exhausted" if remaining_rpd == 0 else "Active")
                        )
                    )
                    canon_meta = CANONICAL_MODELS.get(m, {})
                    is_core = canon_meta.get("is_core", False)
                    category = canon_meta.get("category", "扩展模型")
                    m_in_flight = key_info.get("model_in_flight", {}).get(m, 0)

                    m_map[m] = {
                        "limit_rpd": limit_rpd,
                        "used_today": used_rpd,
                        "remaining": remaining_rpd,
                        "limit_tpd": limit_tpd,
                        "used_tokens_today": used_tpd,
                        "status": m_status,
                        "is_core": is_core,
                        "category": category,
                        "cooldown_remaining_sec": max(0, int(q.get("cooldown_until", 0.0) - now)),
                        "in_flight": m_in_flight,
                        "last_used_at": q.get("last_used_at", 0.0),
                    }
                    used_today_total += used_rpd
                    limit_rpd_total += limit_rpd

                current_tpm, peak_tpm = self._get_key_tpm(key_info, now)
                active_models = [
                    {"model": m, "in_flight": count}
                    for m, count in key_info.get("model_in_flight", {}).items()
                    if count > 0
                ]

                pool.append(
                    {
                        "name": key_info["name"],
                        "status": status,
                        "disabled": key_info["disabled"],
                        "req_count": key_info["req_count"],
                        "success_count": key_info["success_count"],
                        "failure_count": key_info["failure_count"],
                        "rate_limit_count": key_info["rate_limit_count"],
                        "today_req_count": key_info.get("today_req_count", 0),
                        "today_success_count": key_info.get("today_success_count", 0),
                        "today_failure_count": key_info.get("today_failure_count", 0),
                        "today_rate_limit_count": key_info.get("today_rate_limit_count", 0),
                        "current_tpm": current_tpm,
                        "today_peak_tpm": peak_tpm,
                        "input_tokens": key_info["input_tokens"],
                        "output_tokens": key_info["output_tokens"],
                        "thought_tokens": key_info["thought_tokens"],
                        "total_tokens": key_info["total_tokens"],
                        "cached_tokens": key_info["cached_tokens"],
                        "today_input_tokens": key_info.get("today_input_tokens", 0),
                        "today_output_tokens": key_info.get("today_output_tokens", 0),
                        "today_total_tokens": key_info.get("today_total_tokens", 0),
                        "in_flight": key_info["in_flight"],
                        "model_in_flight": key_info.get("model_in_flight", {}),
                        "active_models": active_models,
                        "cooldown_remaining_sec": cooldown,
                        "last_error": key_info["last_error"],
                        "last_used_at": key_info["last_used_at"],
                        "key_prefix": self._mask_key(key_info["key"]),
                        "models": m_map,
                        "used_today_total": used_today_total,
                        "limit_rpd_total": limit_rpd_total,
                        "tpm_limit": 1000000,
                        "last_check_time": now,
                    }
                )

            next_reset_epoch = self._get_next_reset_epoch()
            total_requests = sum(item["req_count"] for item in self.keys)
            total_successes = sum(item["success_count"] for item in self.keys)
            total_tokens = sum(item["total_tokens"] for item in self.keys)
            return {
                "total_keys": len(self.keys),
                "available_keys": sum(item["status"] == "Active" for item in pool),
                "cooling_keys": sum(item["status"] == "Cooling" for item in pool),
                "disabled_keys": sum(item["status"] == "Disabled" for item in pool),
                "in_flight": sum(item["in_flight"] for item in self.keys),
                "total_requests": total_requests,
                "total_successes": total_successes,
                "input_tokens": sum(item["input_tokens"] for item in self.keys),
                "output_tokens": sum(item["output_tokens"] for item in self.keys),
                "thought_tokens": sum(item["thought_tokens"] for item in self.keys),
                "total_tokens": total_tokens,
                "cached_tokens": sum(item["cached_tokens"] for item in self.keys),
                "quota_reset_in_hours": round(max(0.0, (next_reset_epoch - now) / 3600), 1),
                "next_reset_epoch": next_reset_epoch,
                "success_rate": (
                    round(total_successes / total_requests * 100, 1)
                    if total_requests
                    else 0.0
                ),
                "pool": pool,
            }

    def get_quota_status(self) -> dict:
        with self._lock:
            self._check_and_reset_daily()
            now = self._clock()
            today_pt = self._get_pacific_date()
            next_reset_epoch = self._get_next_reset_epoch()
            seconds_to_reset = max(0, int(next_reset_epoch - now))

            keys_summary = []
            for k in self.keys:
                m_map = {}
                all_models = sorted(
                    {
                        m
                        for m in list(DEFAULT_MODEL_RPD.keys())
                        + list(k.get("model_quotas", {}).keys())
                        if m not in DEPRECATED_MODELS
                    }
                )
                for m in all_models:
                    q = self._get_model_quota(k, m)
                    limit = q["limit_rpd"]
                    used = q["used_today"]
                    remaining = max(0, limit - used)
                    is_cooling = q["cooldown_until"] > now
                    status = (
                        "Disabled"
                        if k["disabled"]
                        else (
                            "RateLimited"
                            if is_cooling
                            else ("Exhausted" if remaining == 0 else "Active")
                        )
                    )
                    m_map[m] = {
                        "limit_rpd": limit,
                        "used_today": used,
                        "remaining": remaining,
                        "status": status,
                        "cooldown_remaining_sec": max(0, int(q["cooldown_until"] - now)),
                    }
                keys_summary.append({
                    "name": k["name"],
                    "key_prefix": self._mask_key(k["key"]),
                    "disabled": k["disabled"],
                    "models": m_map,
                })

            model_totals = {}
            for m in sorted(DEFAULT_MODEL_RPD.keys()):
                total_limit = 0
                total_used = 0
                total_remaining = 0
                active_keys = 0
                for k in keys_summary:
                    m_stat = k["models"].get(m, {})
                    total_limit += m_stat.get("limit_rpd", 0)
                    total_used += m_stat.get("used_today", 0)
                    total_remaining += m_stat.get("remaining", 0)
                    if m_stat.get("status") == "Active":
                        active_keys += 1
                model_totals[m] = {
                    "total_limit": total_limit,
                    "total_used": total_used,
                    "total_remaining": total_remaining,
                    "active_keys": active_keys,
                }

            return {
                "current_pacific_date": today_pt,
                "seconds_to_next_reset": seconds_to_reset,
                "next_reset_in_hours": round(seconds_to_reset / 3600, 2),
                "summary_by_model": model_totals,
                "keys": keys_summary,
                "history": self.quota_history,
            }

    def add_verification_batch(self, batch: dict):
        with self._lock:
            self.verification_batches.insert(0, batch)
            if len(self.verification_batches) > 50:
                self.verification_batches = self.verification_batches[:50]
            self._persist_state()

    def get_verification_batches(self) -> list[dict]:
        with self._lock:
            return list(self.verification_batches)

    def delete_verification_batches(self, batch_ids: list[str]):
        with self._lock:
            ids_set = set(batch_ids)
            self.verification_batches = [
                b for b in self.verification_batches if b.get("batch_id") not in ids_set
            ]
            self._persist_state()
