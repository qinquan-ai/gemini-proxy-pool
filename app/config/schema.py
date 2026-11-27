"""StudioKey_proxy 配置键单一真源与根路径派生。

设计约束（config-env skill）：
- 所有配置键在此声明一次，其他模块从 schema 引用键名，不散落字符串。
- 根路径只有一处：APP_ROOT。其余路径全部由它派生。
- 模块移动后路径推导不变：不再依赖 __file__ 的目录层级。

不改变既有默认值语义：默认值仍由各读取点提供，本模块只统一键名与路径。
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# 唯一根：app/config/ 的上一级是 app/，再上一级是仓库根
APP_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(APP_ROOT / ".env")


class ConfigKey:
    """配置键常量。新增键必须先在此声明。"""

    LOG_LEVEL = "LOG_LEVEL"
    GEMINI_API_KEY = "GEMINI_API_KEY"
    GEMINI_KEYS = "GEMINI_KEYS"
    GEMINI_DEFAULT_MODEL = "GEMINI_DEFAULT_MODEL"
    GEMINI_MODELS = "GEMINI_MODELS"
    GEMINI_EMBEDDING_MODEL = "GEMINI_EMBEDDING_MODEL"
    PROXY_API_TOKEN = "PROXY_API_TOKEN"
    PROXY_HOST = "PROXY_HOST"
    PROXY_PORT = "PROXY_PORT"
    PROXY_RELOAD = "PROXY_RELOAD"
    REQUEST_TIMEOUT_SECONDS = "REQUEST_TIMEOUT_SECONDS"
    MAX_RETRY_AFTER_SECONDS = "MAX_RETRY_AFTER_SECONDS"
    PERMISSION_COOLDOWN_SECONDS = "PERMISSION_COOLDOWN_SECONDS"
    RETRY_MAX_PER_REQUEST = "RETRY_MAX_PER_REQUEST"
    RATE_LIMIT_MODE = "RATE_LIMIT_MODE"
    RATE_LIMIT_COOLDOWN_SECONDS = "RATE_LIMIT_COOLDOWN_SECONDS"
    TRANSIENT_COOLDOWN_SECONDS = "TRANSIENT_COOLDOWN_SECONDS"

    # 超时档
    TIMEOUT_STREAM_FLOOR_S = "TIMEOUT_STREAM_FLOOR_S"
    TIMEOUT_STREAM_DEFAULT_S = "TIMEOUT_STREAM_DEFAULT_S"
    TIMEOUT_STREAM_CEIL_S = "TIMEOUT_STREAM_CEIL_S"
    TIMEOUT_TEXT_FLOOR_S = "TIMEOUT_TEXT_FLOOR_S"
    TIMEOUT_TEXT_DEFAULT_S = "TIMEOUT_TEXT_DEFAULT_S"
    TIMEOUT_TEXT_CEIL_S = "TIMEOUT_TEXT_CEIL_S"
    TIMEOUT_EMBEDDING_FLOOR_S = "TIMEOUT_EMBEDDING_FLOOR_S"
    TIMEOUT_EMBEDDING_DEFAULT_S = "TIMEOUT_EMBEDDING_DEFAULT_S"
    TIMEOUT_EMBEDDING_CEIL_S = "TIMEOUT_EMBEDDING_CEIL_S"
    TIMEOUT_TTFB_S = "TIMEOUT_TTFB_S"

    @classmethod
    def all_keys(cls) -> tuple[str, ...]:
        return tuple(
            v for k, v in vars(cls).items()
            if k.isupper() and isinstance(v, str)
        )


def get(key: str, default: str = "") -> str:
    """读取配置值。键名必须是 schema 声明过的。"""
    if key not in ConfigKey.all_keys():
        raise KeyError(f"Undeclared config key: {key}")
    return os.getenv(key, default)


# 所有派生路径，单一来源
STATIC_DIR = APP_ROOT / "app" / "static"
DATA_DIR = APP_ROOT / "data"
LOGS_DIR = APP_ROOT / "logs"
PROFILE_ROOT = DATA_DIR / "studio_profiles"
LEGACY_PROFILE_DIR = DATA_DIR / "studio_chrome_profile"
SNAPSHOTS_DIR = LOGS_DIR / "snapshots"
TIMING_DIR = LOGS_DIR / "timing"
