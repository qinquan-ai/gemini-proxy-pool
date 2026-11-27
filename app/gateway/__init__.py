"""gateway 命名空间。

pipeline 与 capability 是独立子作用域，各自有 barrel。
顶层不聚合，避免导入子模块时触发父包 __init__ 造成的导入环。
调用方显式 import 到子作用域，例如：
    from app.gateway.pipeline import run_candidates
    from app.gateway.capability.protocol import openai_to_gemini
"""
__all__ = []
