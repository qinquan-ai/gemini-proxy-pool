"""端点作用域：导入本模块即完成路由注册（现有 @app.post 机制）。"""
from . import router, verify
__all__ = ["router", "verify"]
