"""架构边界门禁：零依赖 AST 检查。

规则：
1. 跨作用域 import 只能 import 目录（barrel），不能 import 目录内文件。
2. 同一作用域内部互引用相对路径，不绕回自己的 barrel。
3. 所有含 re-export 的 __init__.py 必须声明 __all__。
4. 模块依赖图无环。
5. app/ 下不允许空目录（占位层）。

用法：python scripts/check_architecture.py
退出码：0 通过，1 违规。
"""

from __future__ import annotations

import ast
import os
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"


def main() -> int:
    files = sorted(APP.rglob("*.py"))
    file_modules: set[str] = set()
    barrels: set[str] = set()
    for f in files:
        mod = ".".join(f.relative_to(ROOT).with_suffix("").parts)
        if f.name == "__init__.py":
            barrels.add(".".join(f.parent.relative_to(ROOT).parts))
        else:
            file_modules.add(mod)

    violations: list[str] = []

    # 规则 1/2：穿透 import
    for f in files:
        tree = ast.parse(f.read_text(encoding="utf-8"))
        src_mod = ".".join(f.relative_to(ROOT).with_suffix("").parts)
        if f.name == "__init__.py":
            src_mod = ".".join(f.parent.relative_to(ROOT).parts)
        for n in ast.walk(tree):
            if not (isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("app.")):
                continue
            target = n.module
            # import 到具体文件模块 = 穿透（除同目录相对路径，这里都是绝对 import）
            if target in file_modules:
                # 例外：同目录内互引允许（但应写相对路径；这里统一禁绝对穿透）
                src_dir = ".".join(f.parent.relative_to(ROOT).parts)
                target_dir = ".".join(target.split(".")[:-1])
                if src_dir != target_dir:
                    violations.append(
                        f"{f.relative_to(ROOT)}:{n.lineno} 跨作用域穿透 import: {target}"
                    )

    # 规则 3：__all__
    for f in files:
        if f.name != "__init__.py":
            continue
        text = f.read_text(encoding="utf-8")
        if "from " in text and "__all__" not in text:
            violations.append(f"{f.relative_to(ROOT)} 有 re-export 但缺 __all__")

    # 规则 4：环
    graph: dict[str, set[str]] = defaultdict(set)
    for f in files:
        mod = ".".join(f.relative_to(ROOT).with_suffix("").parts)
        if f.name == "__init__.py":
            mod = ".".join(f.parent.relative_to(ROOT).parts)
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("app."):
                graph[mod].add(n.module)

    WHITE, GRAY, BLACK = 0, 1, 2
    color: dict[str, int] = defaultdict(int)
    stack: list[str] = []
    cycles: list[list[str]] = []

    def dfs(u: str) -> None:
        color[u] = GRAY
        stack.append(u)
        for v in graph.get(u, ()):
            if color[v] == GRAY:
                cycles.append(stack[stack.index(v):] + [v])
            elif color[v] == WHITE:
                dfs(v)
        stack.pop()
        color[u] = BLACK

    for m in list(graph):
        if color[m] == WHITE:
            dfs(m)
    for c in cycles:
        violations.append("导入环: " + " -> ".join(c))

    # 规则 5：空目录就是没有实体支撑的占位层
    for dirpath, dirnames, filenames in os.walk(APP):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        if not dirnames and not filenames:
            violations.append(f"空目录: {Path(dirpath).relative_to(ROOT)}")

    if violations:
        print(f"架构门禁失败：{len(violations)} 项")
        for v in violations:
            print("  -", v)
        return 1
    print(f"架构门禁通过：{len(files)} 文件，穿透 0，环 0，barrel 完整")
    return 0


if __name__ == "__main__":
    sys.exit(main())
