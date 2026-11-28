"""网关进程入口的编排：参数解析、启动顺序、退出收口。

进程入口脚本 main.py 只 import 本模块并调用 main() 一次。
"""

import argparse
import os

import uvicorn

from app.config import ConfigKey, get as cfg_get, validate_required


def main() -> None:
    parser = argparse.ArgumentParser(description="Start StudioKey Gemini Proxy Gateway")
    parser.add_argument("--port", "-p", type=int, default=None,
                        help="Port to bind (overrides PROXY_PORT in .env)")
    parser.add_argument("--host", "-H", type=str, default=None,
                        help="Host to bind (overrides PROXY_HOST in .env)")
    parser.add_argument("--reload", action="store_true",
                        help="Enable auto-reload on code changes")
    args = parser.parse_args()

    validate_required()

    host = args.host or cfg_get(ConfigKey.PROXY_HOST)
    port = args.port or int(cfg_get(ConfigKey.PROXY_PORT))
    reload_enabled = args.reload or (
        cfg_get(ConfigKey.PROXY_RELOAD).lower() == "true"
    )
    display_host = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host

    print("Starting StudioKey Proxy Gateway...")
    print(f"  Dashboard: http://{display_host}:{port}")
    print(f"  API docs:  http://{display_host}:{port}/docs")
    print(f"  Bind:      {host}:{port}")
    uvicorn.run("app.main:app", host=host, port=port, reload=reload_enabled)
