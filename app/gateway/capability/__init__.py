"""能力层命名空间：各族为独立子作用域。

各族有独立 barrel，调用方显式 import 到族，例如：
    from app.gateway.capability.protocol import openai_to_gemini
避免在此聚合，防止 capability -> bootstrap -> capability 的导入环。
"""
__all__ = []
