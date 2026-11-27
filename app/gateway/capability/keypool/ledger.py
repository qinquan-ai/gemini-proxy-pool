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


class KeyLedgerMixin:
    """KeyManager 的职责 mixin；self 由宿主类提供。"""

    def _add_key(self, name: str, key: str, account_id: int = 0):
        self.keys.append(
            {
                "name": name,
                "key": key,
                "account_id": account_id,
                "req_count": 0,
                "success_count": 0,
                "failure_count": 0,
                "rate_limit_count": 0,
                "today_req_count": 0,
                "today_success_count": 0,
                "today_failure_count": 0,
                "today_rate_limit_count": 0,
                "today_peak_tpm": 0,
                "recent_tokens": deque(),
                "input_tokens": 0,
                "output_tokens": 0,
                "thought_tokens": 0,
                "total_tokens": 0,
                "cached_tokens": 0,
                "today_input_tokens": 0,
                "today_output_tokens": 0,
                "today_total_tokens": 0,
                "in_flight": 0,
                "model_in_flight": {},
                "cooldown_until": 0.0,
                "disabled": False,
                "last_error": "",
                "last_used_at": 0.0,
                "model_quotas": {},
            }
        )

    def _get_pacific_date(self) -> str:
        now = self._clock()
        dt = datetime.fromtimestamp(now, tz=timezone.utc).astimezone(PACIFIC_TZ)
        return dt.strftime("%Y-%m-%d")

    def _get_next_reset_epoch(self) -> float:
        now = self._clock()
        dt = datetime.fromtimestamp(now, tz=timezone.utc).astimezone(PACIFIC_TZ)
        next_midnight = datetime(dt.year, dt.month, dt.day, tzinfo=PACIFIC_TZ) + timedelta(days=1)
        return next_midnight.timestamp()

    def _check_and_reset_daily(self):
        today_pt = self._get_pacific_date()
        if not self.last_reset_date:
            self.last_reset_date = today_pt
            return

        if today_pt > self.last_reset_date:
            logger.info("Pacific date rollover: %s -> %s. Performing daily quota reset.", self.last_reset_date, today_pt)
            yesterday_record = {}
            for k in self.keys:
                m_quotas = k.get("model_quotas", {})
                k_record = {}
                for m_name, m_stats in m_quotas.items():
                    if m_stats.get("used_today", 0) > 0:
                        k_record[m_name] = {
                            "used": m_stats.get("used_today", 0),
                            "success": m_stats.get("success_today", 0),
                            "rate_limited": m_stats.get("rate_limited_today", 0),
                        }
                if k_record:
                    yesterday_record[k["name"]] = k_record

            if yesterday_record:
                self.quota_history[self.last_reset_date] = yesterday_record
                sorted_days = sorted(self.quota_history.keys())
                if len(sorted_days) > 30:
                    for old_day in sorted_days[:-30]:
                        self.quota_history.pop(old_day, None)

            for k in self.keys:
                k["today_input_tokens"] = 0
                k["today_output_tokens"] = 0
                k["today_total_tokens"] = 0
                k["today_req_count"] = 0
                k["today_success_count"] = 0
                k["today_failure_count"] = 0
                k["today_rate_limit_count"] = 0
                k["today_peak_tpm"] = 0
                if "recent_tokens" in k and isinstance(k["recent_tokens"], deque):
                    k["recent_tokens"].clear()
                for m_stats in k.get("model_quotas", {}).values():
                    m_stats["used_today"] = 0
                    m_stats["success_today"] = 0
                    m_stats["failure_today"] = 0
                    m_stats["rate_limited_today"] = 0
                    m_stats["cooldown_until"] = 0.0
                    m_stats["today_tokens"] = 0
                    m_stats["last_used_at"] = 0.0

            self.last_reset_date = today_pt
            self._persist_state()

    def _get_key_tpm(self, key_info: dict, now: float) -> tuple[int, int]:
        dq = key_info.get("recent_tokens")
        if not isinstance(dq, deque):
            dq = deque()
            key_info["recent_tokens"] = dq
        cutoff = now - 60.0
        while dq and dq[0][0] < cutoff:
            dq.popleft()
        current_tpm = sum(item[1] for item in dq)
        peak_tpm = max(key_info.get("today_peak_tpm", 0), current_tpm)
        key_info["today_peak_tpm"] = peak_tpm
        return current_tpm, peak_tpm

    @staticmethod
    def _normalize_model(model: str | None) -> str:
        if not model:
            return ""
        m = model.strip()
        if m.startswith("models/"):
            m = m[7:]
        if ":" in m:
            m = m.split(":", 1)[0]
        return m

    def _get_model_quota(self, key_info: dict, model: str) -> dict:
        m = self._normalize_model(model)
        if "model_quotas" not in key_info or not isinstance(key_info["model_quotas"], dict):
            key_info["model_quotas"] = {}
        if m not in key_info["model_quotas"]:
            canon = CANONICAL_MODELS.get(m, {})
            limit_rpd = canon.get("limit_rpd", DEFAULT_FALLBACK_RPD)
            limit_tpd = canon.get("limit_tpd", DEFAULT_FALLBACK_TPD)
            key_info["model_quotas"][m] = {
                "used_today": 0,
                "success_today": 0,
                "failure_today": 0,
                "rate_limited_today": 0,
                "limit_rpd": limit_rpd,
                "limit_tpd": limit_tpd,
                "today_tokens": 0,
                "cooldown_until": 0.0,
                "last_used_at": 0.0,
            }
        return key_info["model_quotas"][m]

    def record_usage(
        self,
        key_str: str,
        usage: dict | None = None,
        model: str | None = None,
        success: bool = True,
    ) -> None:
        """只更新 Token 曲线与全局计数。

        P1 起请求路径的 in_flight 与模型级账本由 SlotRegistry 负责，
        这里必须保持「不碰 in_flight、不碰 success_today」，否则会与结算重复计数。
        """
        with self._lock:
            key_info = self._find_key(key_str)
            if not key_info:
                return
            if success:
                key_info["success_count"] += 1
                key_info["today_success_count"] = key_info.get("today_success_count", 0) + 1
                key_info["last_error"] = ""

            tokens_delta = 0
            if usage:
                input_tokens = int(usage.get("promptTokenCount") or 0)
                output_tokens = int(usage.get("candidatesTokenCount") or 0)
                total_tokens = int(
                    usage.get("totalTokenCount") or input_tokens + output_tokens
                )
                tokens_delta = total_tokens
                key_info["input_tokens"] += input_tokens
                key_info["output_tokens"] += output_tokens
                key_info["thought_tokens"] += int(usage.get("thoughtsTokenCount") or 0)
                key_info["total_tokens"] += total_tokens
                key_info["cached_tokens"] += int(
                    usage.get("cachedContentTokenCount") or 0
                )
                key_info["today_input_tokens"] = (
                    key_info.get("today_input_tokens", 0) + input_tokens
                )
                key_info["today_output_tokens"] = (
                    key_info.get("today_output_tokens", 0) + output_tokens
                )
                key_info["today_total_tokens"] = (
                    key_info.get("today_total_tokens", 0) + total_tokens
                )

            now = self._clock()
            if tokens_delta > 0:
                dq = key_info.get("recent_tokens")
                if not isinstance(dq, deque):
                    dq = deque()
                    key_info["recent_tokens"] = dq
                dq.append((now, tokens_delta))
                self._get_key_tpm(key_info, now)
            if model and tokens_delta:
                m_quota = self._get_model_quota(key_info, model)
                m_quota["today_tokens"] = m_quota.get("today_tokens", 0) + tokens_delta
            self._persist_state()

    def mark_success(
        self,
        key_str: str,
        usage: dict | None = None,
        model: str | None = None,
        count_in_flight: bool = True,
    ):
        with self._lock:
            key_info = self._find_key(key_str)
            if not key_info:
                return
            if count_in_flight:
                if model:
                    norm_m = self._normalize_model(model)
                    key_info.setdefault("model_in_flight", {})[norm_m] = max(
                        0, key_info.get("model_in_flight", {}).get(norm_m, 0) - 1
                    )
                    key_info["in_flight"] = sum(
                        key_info.setdefault("model_in_flight", {}).values()
                    )
                else:
                    key_info["in_flight"] = max(0, key_info.get("in_flight", 0) - 1)
            key_info["success_count"] += 1
            key_info["today_success_count"] = key_info.get("today_success_count", 0) + 1
            key_info["last_error"] = ""

            tokens_delta = 0
            if usage:
                input_tokens = int(usage.get("promptTokenCount") or 0)
                output_tokens = int(usage.get("candidatesTokenCount") or 0)
                total_tokens = int(
                    usage.get("totalTokenCount")
                    or input_tokens + output_tokens
                )
                tokens_delta = total_tokens
                key_info["input_tokens"] += input_tokens
                key_info["output_tokens"] += output_tokens
                key_info["thought_tokens"] += int(
                    usage.get("thoughtsTokenCount") or 0
                )
                key_info["total_tokens"] += total_tokens
                key_info["cached_tokens"] += int(
                    usage.get("cachedContentTokenCount") or 0
                )
                key_info["today_input_tokens"] = key_info.get("today_input_tokens", 0) + input_tokens
                key_info["today_output_tokens"] = key_info.get("today_output_tokens", 0) + output_tokens
                key_info["today_total_tokens"] = key_info.get("today_total_tokens", 0) + total_tokens

            now = self._clock()
            if tokens_delta > 0:
                dq = key_info.get("recent_tokens")
                if not isinstance(dq, deque):
                    dq = deque()
                    key_info["recent_tokens"] = dq
                dq.append((now, tokens_delta))
                self._get_key_tpm(key_info, now)

            if model:
                m_quota = self._get_model_quota(key_info, model)
                m_quota["success_today"] += 1
                m_quota["today_tokens"] = m_quota.get("today_tokens", 0) + tokens_delta
                m_quota["last_used_at"] = now
            self._persist_state()

    def mark_failure(
        self,
        key_str: str,
        *,
        reason: str,
        cooldown_seconds: int = 0,
        disable: bool = False,
        rate_limited: bool = False,
        model: str | None = None,
        count_in_flight: bool = True,
    ):
        with self._lock:
            key_info = self._find_key(key_str)
            if not key_info:
                return
            if count_in_flight:
                if model:
                    norm_m = self._normalize_model(model)
                    key_info.setdefault("model_in_flight", {})[norm_m] = max(
                        0, key_info.get("model_in_flight", {}).get(norm_m, 0) - 1
                    )
                    key_info["in_flight"] = sum(
                        key_info.setdefault("model_in_flight", {}).values()
                    )
                else:
                    key_info["in_flight"] = max(0, key_info.get("in_flight", 0) - 1)
            key_info["failure_count"] += 1
            key_info["today_failure_count"] = key_info.get("today_failure_count", 0) + 1
            key_info["last_error"] = reason[:240]
            key_info["disabled"] = disable
            now = self._clock()

            if model:
                m_quota = self._get_model_quota(key_info, model)
                m_quota["failure_today"] += 1
                if rate_limited:
                    m_quota["rate_limited_today"] += 1
                    reason_lower = reason.lower()
                    has_daily_kw = (
                        "queries per day" in reason_lower
                        or "per day" in reason_lower
                        or ("quota" in reason_lower and "day" in reason_lower)
                    )
                    is_daily_exhausted = has_daily_kw or (m_quota["used_today"] >= m_quota["limit_rpd"])
                    if is_daily_exhausted:
                        cd = max(cooldown_seconds, int(self._get_next_reset_epoch() - now))
                        logger.warning(
                            "Model %s on %s daily quota exhausted. Cooldown %ds until reset",
                            model, key_info["name"], cd
                        )
                    else:
                        # 突发分钟限流或拥塞: 仅冷却 3~5 秒 (或上游 Retry-After，最高不超过 30s)
                        cd = max(3, min(cooldown_seconds, 30)) if cooldown_seconds > 0 else 5
                        logger.info(
                            "Model %s on %s temporary RPM spike. Brief cooldown: %ds",
                            model, key_info["name"], cd
                        )
                    m_quota["cooldown_until"] = max(m_quota["cooldown_until"], now + cd)
                elif cooldown_seconds > 0:
                    # 瞬态 503 / 500 / 网络异常: 仅短期退避该特定模型
                    m_quota["cooldown_until"] = max(
                        m_quota["cooldown_until"], now + cooldown_seconds
                    )
            elif cooldown_seconds > 0:
                # 仅在非特定模型级错误时才冷却整个物理 Key (例如 403)
                key_info["cooldown_until"] = max(
                    key_info["cooldown_until"], now + cooldown_seconds
                )

            if rate_limited:
                key_info["rate_limit_count"] += 1
                key_info["today_rate_limit_count"] = key_info.get("today_rate_limit_count", 0) + 1
            self._persist_state()

    def release(self, key_str: str, model: str | None = None):
        with self._lock:
            key_info = self._find_key(key_str)
            if key_info:
                if model:
                    norm_m = self._normalize_model(model)
                    key_info.setdefault("model_in_flight", {})[norm_m] = max(
                        0, key_info.get("model_in_flight", {}).get(norm_m, 0) - 1
                    )
                    key_info["in_flight"] = sum(key_info.setdefault("model_in_flight", {}).values())
                else:
                    key_info["in_flight"] = max(0, key_info.get("in_flight", 0) - 1)
                self._persist_state()

    def _find_key(self, key_str: str) -> dict | None:
        return next((item for item in self.keys if item["key"] == key_str), None)

    def find_key_by_name(self, name: str) -> dict | None:
        with self._lock:
            return next((item for item in self.keys if item["name"] == name), None)

    def unfreeze_key(self, name: str) -> bool:
        with self._lock:
            key_info = self.find_key_by_name(name)
            if not key_info:
                return False
            key_info["cooldown_until"] = 0.0
            key_info["last_error"] = ""
            for m_stats in key_info.get("model_quotas", {}).values():
                m_stats["cooldown_until"] = 0.0
            self._persist_state()
            return True

    def toggle_key(self, name: str) -> bool | None:
        with self._lock:
            key_info = self.find_key_by_name(name)
            if not key_info:
                return None
            key_info["disabled"] = not key_info.get("disabled", False)
            self._persist_state()
            return key_info["disabled"]

    def _load_state(self):
        if not self.state_file or not self.state_file.is_file():
            return
        try:
            payload = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.last_reset_date = payload.get("last_reset_date", "")
            self.quota_history = payload.get("quota_history", {})
            self.verification_batches = payload.get("verification_batches", [])
            persisted_keys = payload.get("keys", {})
            if not isinstance(persisted_keys, dict):
                return
            for key_info in self.keys:
                persisted = persisted_keys.get(self._fingerprint(key_info["key"]), {})
                if not isinstance(persisted, dict):
                    continue
                for field in PERSISTED_FIELDS:
                    if field in persisted:
                        key_info[field] = persisted[field]
                key_info["in_flight"] = 0
                if "recent_tokens" not in key_info or not isinstance(key_info["recent_tokens"], deque):
                    key_info["recent_tokens"] = deque()
                now = self._clock()
                for m_name, m_quota in key_info.get("model_quotas", {}).items():
                    # 旧状态只有 success_today（成功数），used_today（发出数）为 0。
                    # 迁移时取两者较大值：宁可高估消耗，不可超卖。
                    if int(m_quota.get("used_today", 0)) < int(m_quota.get("success_today", 0)):
                        m_quota["used_today"] = int(m_quota.get("success_today", 0))
                    if m_quota.get("cooldown_until", 0.0) > now + 300:
                        remaining_cd = int(m_quota.get("cooldown_until", 0.0) - now)
                        logger.warning(
                            "Persistent cooldown detected: %s on %s has %ds remaining (used %d/%d). Preserved; use dashboard to unfreeze manually.",
                            m_name, key_info["name"], remaining_cd, m_quota.get("used_today", 0), m_quota.get("limit_rpd", 20)
                        )
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Unable to load Key pool state: %s", exc)

    def _persist_state(self):
        if not self.state_file:
            return
        payload = {
            "version": 1,
            "updated_at": self._clock(),
            "last_reset_date": self.last_reset_date,
            "quota_history": self.quota_history,
            "verification_batches": self.verification_batches[:50],
            "keys": {
                self._fingerprint(item["key"]): {
                    "name": item["name"],
                    **{field: item[field] for field in PERSISTED_FIELDS if field in item},
                }
                for item in self.keys
            },
        }
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_file.with_suffix(self.state_file.suffix + ".tmp")
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temporary.replace(self.state_file)
        except OSError as exc:
            logger.warning("Unable to persist Key pool state: %s", exc)

    @staticmethod
    def _fingerprint(key: str) -> str:
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _mask_key(key: str) -> str:
        if len(key) <= 12:
            return "***"
        return f"{key[:6]}...{key[-4:]}"
