"""网关进程入口：只调用 bootstrap.launcher.main() 一次。"""

from app.bootstrap.launcher import main

if __name__ == "__main__":
    main()
