"""端点作用域：导入本模块即完成路由注册。"""
from . import router
from .service import complete_embeddings
__all__ = ["router", "complete_embeddings"]
