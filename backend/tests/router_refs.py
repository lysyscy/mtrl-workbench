"""**路由静态引用自检**的公共件 —— 扫路由里的 `别名.属性` 是否**真实存在**。

⚠️ 它守的是一类**离线断言天生看不见**的错：路由里写 `别名.出口`，若那个出口其实住在**另一个模块**，
   而所有断言都是**直接调函数**（不走 HTTP）⇒ 全部照绿，只有**真机请求**才会 500。
   （2026-09-17 活动大表实测一次：`parse_state` 住在 `big_service`，router 里写成了 `big_domain.parse_state`。）

⚠️ **按 glob 发现路由**（⛔ 不逐份列清单）—— 逐份列会让**新加的路由文件漏网不被查**。
"""

from __future__ import annotations

import ast
import importlib
import pathlib
from types import ModuleType


def app_dir() -> pathlib.Path:
    return pathlib.Path(importlib.import_module("app").__file__).resolve().parent


def router_modules() -> list[tuple[str, ModuleType]]:
    """全站路由件：`(相对路径, 模块)` —— 文件名**含 `router` 或 `api`** 的都算。

    ⚠️ **2026-09-21 加宽**（`§19` 四个暂留件收口）：新加的四个模块端点件叫 `*_api.py`
       （`settings_api.py` / `import_api.py`）—— 只扫 `*router*` 会**漏掉它们**，
       而本守卫的全部价值就在「**按形态发现、新加的路由件不许漏网**」（见模块头）。
    ⚠️ `notice_api_router.py` 两个模式都命中 ⇒ **必须去重**（否则同一个模块被扫两遍、
       报告里出现重复条目，人就看不出到底有几件）。
    """
    root = app_dir()
    paths = {p for pat in ("**/*router*.py", "**/*api*.py") for p in root.glob(pat)}
    out: list[tuple[str, ModuleType]] = []
    for path in sorted(paths):
        rel = path.relative_to(root.parent).with_suffix("")
        name = ".".join(rel.parts)
        out.append((str(path.relative_to(root.parent)), importlib.import_module(name)))
    return out


def _resolve_import(node: ast.Import | ast.ImportFrom, package: str | None) -> list[tuple[str, object | None, str]]:
    """AST 导入节点 → `[(来源描述, 目标对象, 本地引用名)]`。"""
    out: list[tuple[str, object | None, str]] = []
    if isinstance(node, ast.Import):
        for item in node.names:
            alias = item.asname or item.name.split(".")[0]
            try:
                obj = importlib.import_module(item.name if item.asname else alias)
            except ModuleNotFoundError:
                obj = None
            out.append((item.name, obj, alias))
        return out
    prefix = "." * node.level
    mod_name = f"{prefix}{node.module or ''}"
    try:
        base = importlib.import_module(mod_name, package=package)
    except ModuleNotFoundError:
        base = None
    for item in node.names:
        if item.name == "*":
            continue
        alias = item.asname or item.name
        obj = getattr(base, item.name, None) if base is not None else None
        if obj is None:
            sub = f"{mod_name}{item.name}" if mod_name.endswith(".") else f"{mod_name}.{item.name}"
            try:
                obj = importlib.import_module(sub, package=package)
            except ModuleNotFoundError:
                obj = None
        out.append((f"{mod_name}.{item.name}", obj, alias))
    return out


def broken_refs(module: ModuleType) -> list[str]:
    """该路由件里**引用了但不存在**的 `引用名.属性`（空 = 没问题）。"""
    tree = ast.parse(pathlib.Path(module.__file__).read_text(encoding="utf-8"))
    attrs_by_name: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            attrs_by_name.setdefault(node.value.id, set()).add(node.attr)
    bad: list[str] = []
    seen: set[str] = set()
    for node in tree.body:
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        for label, obj, alias in _resolve_import(node, module.__package__):
            if obj is None:
                bad.append(f"`{label}` 导入失败（引用名 `{alias}`）")
                continue
            if not isinstance(obj, ModuleType):
                continue
            for attr in sorted(attrs_by_name.get(alias, ())):
                if not hasattr(obj, attr):
                    msg = f"`{alias}.{attr}`（= `{label}`）不存在"
                    if msg not in seen:
                        seen.add(msg)
                        bad.append(msg)
    return bad


__all__ = ["app_dir", "router_modules", "broken_refs"]
