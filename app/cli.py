"""CLI 进程入口：只调用 bootstrap 的 CLI 入口一次。"""

from app.bootstrap import run_cli

if __name__ == "__main__":
    run_cli()
