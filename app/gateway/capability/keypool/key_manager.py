"""KeyManager 门面：由账本、调度、状态三个 mixin 组合而成。"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

from app.config import ConfigKey, get as cfg_get
from app.gateway.capability.keypool.catalog import (
    CANONICAL_MODELS, DEFAULT_FALLBACK_RPD, DEFAULT_FALLBACK_TPD,
    DEFAULT_MODEL_RPD, DEPRECATED_MODELS, PACIFIC_TZ, PERSISTED_FIELDS,
    PRIMARY_MODELS, UNCOMMON_MODELS,
)  # noqa: F401 — re-export，保持迁移前的导入路径可用
from app.gateway.capability.keypool.ledger import KeyLedgerMixin
from app.gateway.capability.keypool.scheduling import KeySchedulingMixin
from app.gateway.capability.keypool.status import KeyStatusMixin

logger = logging.getLogger(__name__)


class KeyManager(KeyLedgerMixin, KeySchedulingMixin, KeyStatusMixin):
    """Key 池门面。迁移前的单文件按职责拆到三个 mixin，行为不变。"""

    def __init__(
        self,
        keys_value: str | None = None,
        clock: Callable[[], float] | None = None,
        state_file: str | Path | None = None,
    ):
        self.keys: list[dict] = []
        self.current_index = 0
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self.last_reset_date: str = ""
        self.quota_history: dict[str, dict] = {}
        self.verification_batches: list[dict] = []

        if state_file is not None:
            self.state_file = Path(state_file).resolve()
        elif keys_value is None:
            configured_state = cfg_get(ConfigKey.KEY_POOL_STATE_FILE).strip()
            self.state_file = (
                Path(configured_state).resolve() if configured_state else None
            )
        else:
            self.state_file = None
        self.default_rate_limit_cooldown = int(
            cfg_get(ConfigKey.RATE_LIMIT_COOLDOWN_SECONDS)
        )
        self.transient_cooldown = int(cfg_get(ConfigKey.TRANSIENT_COOLDOWN_SECONDS))

        keys_str = cfg_get(ConfigKey.GEMINI_KEYS) if keys_value is None else keys_value
        if keys_str:
            # 支持两种分隔：换行与逗号；支持两种标识：“account_id|key” 与旧的 “名称|key”
            import re as _re

            from app.gateway.capability.keypool import load_accounts as _load_accounts

            _accounts = _load_accounts()
            for item in _re.split(r"[\n,]+", keys_str.replace("\\n", "\n")):
                item = item.strip()
                if "|" not in item:
                    continue
                ident, key = item.split("|", 1)
                ident, key = ident.strip(), key.strip()
                if not key:
                    continue
                # 只接受 account_id 作为标识（旧的「名称|key」已废弃）
                if not ident.isdigit():
                    logging.getLogger(__name__).warning(
                        "GEMINI_KEYS 条目标识不是 account_id，已忽略：%r（格式应为 <account_id>|<api_key>）",
                        ident,
                    )
                    continue
                acc_id = int(ident)
                name = _accounts.get(acc_id, {}).get("name") or f"account-{acc_id}"
                self._add_key(name, key, account_id=acc_id)
        elif keys_value is None:
            single_key = cfg_get(ConfigKey.GEMINI_API_KEY).strip()
            if single_key:
                self._add_key("Default", single_key)
        self._load_state()
        self._check_and_reset_daily()
