"""端点命名空间：各端点为独立子作用域，导入即注册路由。"""
from . import admin, chat, embeddings, models, native
__all__ = ["admin", "chat", "embeddings", "models", "native"]
