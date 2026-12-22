"""StudioKey_proxy 配置键单一真源与根路径派生。

设计约束（config-env skill）：
- 所有配置键在此声明一次，其他模块从 schema 引用键名，不散落字符串。
- 默认值同样收敛在此，读取点不再各自兜底。
- 根路径只有一处：APP_ROOT。其余路径全部由它派生。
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
    GEMINI_ACCOUNTS = "GEMINI_ACCOUNTS"
    GEMINI_DEFAULT_MODEL = "GEMINI_DEFAULT_MODEL"
    GEMINI_MODELS = "GEMINI_MODELS"
    GEMINI_EMBEDDING_MODEL = "GEMINI_EMBEDDING_MODEL"
    PROXY_API_TOKEN = "PROXY_API_TOKEN"
    PROXY_HOST = "PROXY_HOST"
    PROXY_PORT = "PROXY_PORT"
    PROXY_RELOAD = "PROXY_RELOAD"
    PROXY_CORS_ORIGINS = "PROXY_CORS_ORIGINS"
    REQUEST_TIMEOUT_SECONDS = "REQUEST_TIMEOUT_SECONDS"
    MAX_RETRY_AFTER_SECONDS = "MAX_RETRY_AFTER_SECONDS"
    PERMISSION_COOLDOWN_SECONDS = "PERMISSION_COOLDOWN_SECONDS"
    RETRY_MAX_PER_REQUEST = "RETRY_MAX_PER_REQUEST"
    RATE_LIMIT_MODE = "RATE_LIMIT_MODE"
    RATE_LIMIT_COOLDOWN_SECONDS = "RATE_LIMIT_COOLDOWN_SECONDS"
    TRANSIENT_COOLDOWN_SECONDS = "TRANSIENT_COOLDOWN_SECONDS"
    KEY_POOL_STATE_FILE = "KEY_POOL_STATE_FILE"

    # 超时档：lite / flash / text / embedding
    TIMEOUT_LITE_FLOOR_S = "TIMEOUT_LITE_FLOOR_S"
    TIMEOUT_LITE_DEFAULT_S = "TIMEOUT_LITE_DEFAULT_S"
    TIMEOUT_LITE_CEIL_S = "TIMEOUT_LITE_CEIL_S"
    TIMEOUT_FLASH_FLOOR_S = "TIMEOUT_FLASH_FLOOR_S"
    TIMEOUT_FLASH_DEFAULT_S = "TIMEOUT_FLASH_DEFAULT_S"
    TIMEOUT_FLASH_CEIL_S = "TIMEOUT_FLASH_CEIL_S"
    TIMEOUT_TEXT_FLOOR_S = "TIMEOUT_TEXT_FLOOR_S"
    TIMEOUT_TEXT_DEFAULT_S = "TIMEOUT_TEXT_DEFAULT_S"
    TIMEOUT_TEXT_CEIL_S = "TIMEOUT_TEXT_CEIL_S"
    TIMEOUT_EMBEDDING_FLOOR_S = "TIMEOUT_EMBEDDING_FLOOR_S"
    TIMEOUT_EMBEDDING_DEFAULT_S = "TIMEOUT_EMBEDDING_DEFAULT_S"
    TIMEOUT_EMBEDDING_CEIL_S = "TIMEOUT_EMBEDDING_CEIL_S"

    TTFB_STREAM_S = "TTFB_STREAM_S"
    STREAM_STALL_S = "STREAM_STALL_S"
    TRANSIENT_COOLDOWN_S = "TRANSIENT_COOLDOWN_S"
    SLOT_FAIL_THRESHOLD = "SLOT_FAIL_THRESHOLD"
    SLOT_FAIL_COOLDOWN_S = "SLOT_FAIL_COOLDOWN_S"

    # Studio Inspector：空值表示走自动探测，规则见 inspector_config.py
    STUDIO_ACCOUNT = "STUDIO_ACCOUNT"
    STUDIO_AI_PROJECT_ID = "STUDIO_AI_PROJECT_ID"
    STUDIO_AI_URL = "STUDIO_AI_URL"
    STUDIO_CHROME_PATH = "STUDIO_CHROME_PATH"
    STUDIO_CDP_PORT = "STUDIO_CDP_PORT"

    @classmethod
    def all_keys(cls) -> tuple[str, ...]:
        return tuple(
            v for k, v in vars(cls).items()
            if k.isupper() and isinstance(v, str)
        )


# 所有默认值集中在此。数值与原读取点保持一致。
DEFAULTS: dict[str, str] = {
    ConfigKey.LOG_LEVEL: "INFO",
    ConfigKey.GEMINI_API_KEY: "",
    ConfigKey.GEMINI_KEYS: "",
    ConfigKey.GEMINI_ACCOUNTS: "",
    ConfigKey.GEMINI_DEFAULT_MODEL: "gemini-3.5-flash-lite",
    ConfigKey.GEMINI_MODELS: "",
    ConfigKey.GEMINI_EMBEDDING_MODEL: "gemini-embedding-001",
    ConfigKey.PROXY_API_TOKEN: "",
    ConfigKey.PROXY_HOST: "127.0.0.1",
    ConfigKey.PROXY_PORT: "8008",
    ConfigKey.PROXY_RELOAD: "false",
    ConfigKey.PROXY_CORS_ORIGINS: "http://127.0.0.1:8008,http://localhost:8008,tauri://localhost",
    ConfigKey.REQUEST_TIMEOUT_SECONDS: "180",
    ConfigKey.MAX_RETRY_AFTER_SECONDS: "86400",
    ConfigKey.PERMISSION_COOLDOWN_SECONDS: "300",
    ConfigKey.RETRY_MAX_PER_REQUEST: "3",
    ConfigKey.RATE_LIMIT_MODE: "shadow",
    ConfigKey.RATE_LIMIT_COOLDOWN_SECONDS: "5",
    ConfigKey.TRANSIENT_COOLDOWN_SECONDS: "3",
    ConfigKey.KEY_POOL_STATE_FILE: "data/key_pool_state.json",
    ConfigKey.TIMEOUT_LITE_FLOOR_S: "20",
    ConfigKey.TIMEOUT_LITE_DEFAULT_S: "40",
    ConfigKey.TIMEOUT_LITE_CEIL_S: "90",
    ConfigKey.TIMEOUT_FLASH_FLOOR_S: "45",
    ConfigKey.TIMEOUT_FLASH_DEFAULT_S: "90",
    ConfigKey.TIMEOUT_FLASH_CEIL_S: "180",
    ConfigKey.TIMEOUT_TEXT_FLOOR_S: "40",
    ConfigKey.TIMEOUT_TEXT_DEFAULT_S: "75",
    ConfigKey.TIMEOUT_TEXT_CEIL_S: "150",
    ConfigKey.TIMEOUT_EMBEDDING_FLOOR_S: "5",
    ConfigKey.TIMEOUT_EMBEDDING_DEFAULT_S: "30",
    ConfigKey.TIMEOUT_EMBEDDING_CEIL_S: "90",
    ConfigKey.TTFB_STREAM_S: "15",
    ConfigKey.STREAM_STALL_S: "60",
    ConfigKey.TRANSIENT_COOLDOWN_S: "3",
    ConfigKey.SLOT_FAIL_THRESHOLD: "2",
    ConfigKey.SLOT_FAIL_COOLDOWN_S: "300",
    ConfigKey.STUDIO_ACCOUNT: "",
    ConfigKey.STUDIO_AI_PROJECT_ID: "",
    ConfigKey.STUDIO_AI_URL: "",
    ConfigKey.STUDIO_CHROME_PATH: "",
    ConfigKey.STUDIO_CDP_PORT: "",
}

# 缺失即无法启动的键。其余键允许留空并使用 DEFAULTS。
REQUIRED_KEYS: tuple[str, ...] = (ConfigKey.GEMINI_KEYS,)


def get(key: str, default: str | None = None) -> str:
    """读取配置值。键名必须是 schema 声明过的。"""
    if key not in ConfigKey.all_keys():
        raise KeyError(f"Undeclared config key: {key}")
    if default is None:
        default = DEFAULTS.get(key, "")
    return os.getenv(key, default)


def validate_required() -> None:
    """启动校验：一次列出全部缺失的必填键。"""
    missing = [key for key in REQUIRED_KEYS if not get(key).strip()]
    if missing:
        raise RuntimeError("缺少必填配置: " + ", ".join(missing))


# 所有派生路径，单一来源
STATIC_DIR = APP_ROOT / "app" / "static"
DATA_DIR = APP_ROOT / "data"
LOGS_DIR = APP_ROOT / "logs"
PROFILE_ROOT = DATA_DIR / "studio_profiles"
LEGACY_PROFILE_DIR = DATA_DIR / "studio_chrome_profile"
SNAPSHOTS_DIR = LOGS_DIR / "snapshots"
TIMING_DIR = LOGS_DIR / "timing"
