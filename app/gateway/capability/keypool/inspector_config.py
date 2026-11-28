"""
Studio Inspector: Launches visible Chrome, navigates to Google AI Studio rate-limit dashboard,
handles automated 'See more' expansion, smooth scrolling, dynamic DOM metric extraction,
and captures high-resolution snapshots for manual calibration.
"""

import os
import sys
import time
import json
import subprocess
from pathlib import Path
from typing import Optional, List, Dict, Any
from playwright.sync_api import sync_playwright
from app.config import (
    LEGACY_PROFILE_DIR as LEGACY_PROFILE_DIR_PATH,
    PROFILE_ROOT as PROFILE_ROOT_PATH,
    SNAPSHOTS_DIR as SNAPSHOTS_DIR_PATH,
    ConfigKey, get as cfg_get,
)


DEFAULT_PROJECT_ID = "gen-lang-client-0386075480"

DEFAULT_AI_STUDIO_URL_TEMPLATE = (
    "https://aistudio.google.com/rate-limit?timeRange=last-1-day&project={project_id}"
)

DEFAULT_PROFILE = "Default"

PROFILE_ROOT = PROFILE_ROOT_PATH

LEGACY_PROFILE_DIR = LEGACY_PROFILE_DIR_PATH

SNAPSHOTS_DIR = SNAPSHOTS_DIR_PATH

def _env(key: str, default: str = "") -> str:
    return cfg_get(key, default).strip() or default

def resolve_ai_studio_url(account: str = "") -> str:
    """STUDIO_AI_URL 优先；其次 STUDIO_AI_PROJECT_ID；最后按账号自动取 project_id。

    account 可以是 account_id（"2"）、名字（"edis"）或邮箱，
    这样查任意账号额度都不用再手拼 URL。
    """
    explicit = _env(ConfigKey.STUDIO_AI_URL)
    if explicit:
        return explicit

    project = _env(ConfigKey.STUDIO_AI_PROJECT_ID)
    if not project and account:
        try:
            from app.gateway.capability.keypool import project_for_ident

            project = project_for_ident(account)
        except Exception:
            project = ""

    return DEFAULT_AI_STUDIO_URL_TEMPLATE.format(
        project_id=project or DEFAULT_PROJECT_ID
    )

def resolve_cdp_port() -> int:
    """Chrome 远程调试端口，被占用时用 STUDIO_CDP_PORT 改。"""
    raw = _env(ConfigKey.STUDIO_CDP_PORT)
    try:
        return int(raw) if raw else 9222
    except ValueError:
        return 9222

def find_system_chrome() -> str:
    """按 STUDIO_CHROME_PATH → 常见安装位置探测；都找不到直接报错。

    不再返回一个不存在的路径——那会让 Playwright 抛一个很难懂的启动错误。
    """
    env_path = _env(ConfigKey.STUDIO_CHROME_PATH)
    if env_path:
        if os.path.isfile(env_path):
            return env_path
        raise FileNotFoundError(f"STUDIO_CHROME_PATH 指向的文件不存在: {env_path}")

    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expanduser(r"~\AppData\Local\Google\Chrome\Application\chrome.exe"),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError(
        "未找到 Google Chrome，请设置环境变量 STUDIO_CHROME_PATH 指向 chrome.exe"
    )

def resolve_profile_dir(account: str = "") -> Path:
    """每个账号一份独立 Chrome 数据目录：data/studio_profiles/<account>/。

    三个 Key 分属三个独立 Google 账号，Cookie 不通用，必须各自一份 profile。
    未指定账号时回落到旧目录（data/studio_chrome_profile），保证初号机已有登录态不断。
    """
    name = (account or _env(ConfigKey.STUDIO_ACCOUNT, "default")).strip() or "default"
    safe = "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in name)
    target = PROFILE_ROOT / safe
    if safe == "default" and not target.exists() and LEGACY_PROFILE_DIR.is_dir():
        return LEGACY_PROFILE_DIR
    return target
