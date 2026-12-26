"""核对后端运行依赖声明。

backend/pyproject.toml 声明直接依赖，uv.lock 锁定解析版本。
本文件检查 backend/app 的第三方导入，并单独检查机械费技能读取旧 .xls 所需的 xlrd。
"""

from __future__ import annotations

import ast
import pathlib
import re
import sys
import tomllib


BACKEND = pathlib.Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND.parent
APP = BACKEND / "app"
PROJECT = BACKEND / "pyproject.toml"
LOCAL_PACKAGES = {"app", "ops", "tests", "tools"}

#: `import 名 ≠ 发行名` 的少数几个 —— 实测共享 backend/.venv 的目录（app / ops / skills）得出。
DISTRIBUTION_OF = {
    "dotenv": "python-dotenv",
    "win32api": "pywin32",
    "win32print": "pywin32",     # pywin32 发行包里的打印模块
}


def _normalize_dep(item: str) -> str:
    return re.split(r"[<>=!~;\[]", item, maxsplit=1)[0].strip().lower().replace("_", "-")


def _declared() -> set[str]:
    dependencies = tomllib.loads(PROJECT.read_text(encoding="utf-8"))["project"]["dependencies"]
    return {_normalize_dep(item) for item in dependencies}


def _declared_with_dev() -> set[str]:
    data = tomllib.loads(PROJECT.read_text(encoding="utf-8"))
    dev = data.get("dependency-groups", {}).get("dev", [])
    return _declared() | {_normalize_dep(item) for item in dev}


def _scan_dirs() -> list[pathlib.Path]:
    dirs = [APP, REPO_ROOT / "ops"]
    skills_dir = REPO_ROOT / "skills"
    if skills_dir.is_dir():
        dirs.extend(sorted(p for p in skills_dir.glob("*/scripts") if p.is_dir()))
    return [d for d in dirs if d.is_dir()]


def _imported(dirs: list[pathlib.Path] | None = None) -> dict[str, list[str]]:
    """共享 `backend/.venv` 的运行源码（`backend/app`、`ops`、`skills/*/scripts`）import 到的第三方模块。

    函数内的 import 也纳入检查；跳过 `test_*.py` 与技能目录内同级模块。
    """
    stdlib = set(sys.stdlib_module_names)
    out: dict[str, list[str]] = {}
    for base in _scan_dirs() if dirs is None else dirs:
        siblings = {p.stem for p in base.glob("*.py")} if base != APP else set()
        for py in sorted(base.rglob("*.py")):
            if py.name.startswith("test_"):
                continue
            tree = ast.parse(py.read_text(encoding="utf-8-sig"))
            rel = py.relative_to(REPO_ROOT).as_posix()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    mods = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    mods = [node.module.split(".")[0]]
                else:
                    continue
                for mod in mods:
                    if mod in stdlib or mod in LOCAL_PACKAGES or mod in siblings:
                        continue
                    out.setdefault(mod, [])
                    if rel not in out[mod]:
                        out[mod].append(rel)
    return out


def test_代码里用到的第三方库都在依赖清单里():
    """`app/` import 到的每个第三方模块，其**发行包**必须在运行依赖里。

    ⛔ 判**发行包**（`DISTRIBUTION_OF` 换名）而不是 import 名 —— 两者不同时（`win32print`）
    判「import 名在不在清单里」会给出**假红**（清单里写的是 `pywin32`）。
    """
    declared = _declared()
    missing: dict[str, list[str]] = {}
    for mod, files in _imported().items():
        dist = DISTRIBUTION_OF.get(mod, mod)
        if dist.lower().replace("_", "-") not in declared:
            missing[mod] = files
    assert not missing, (
        "⛔ `app/` 里 import 了、而 pyproject.toml 运行依赖没登记的第三方库："
        + "；".join(f"`{m}`（{', '.join(f[:2])}…）" for m, f in sorted(missing.items()))
        + "\n  ⇒ 换机落地后 venv 里没有它 ⇒ 走到那条路就「解析失败 / 报错」，而**开发机测不出来**。"
        + "\n  ⇒ 修法：加进 `backend/pyproject.toml` 的运行依赖，然后用 `uv sync` 同步环境，"
        + "⛔ 别改成 try/except 绕过去。")


def test_老xls台账的读表件在依赖清单里():
    """机械费技能用后端虚拟环境读取旧 .xls 报表。"""
    assert "xlrd" in _declared(), (
        "旧 .xls 机械费报表需要 xlrd，请在 backend/pyproject.toml 声明该依赖。")


def test_tools_脚本依赖都在清单里():
    """共享 `backend/.venv` 的 `tools/` 脚本也不得使用未声明的第三方依赖。"""
    tools_dir = REPO_ROOT / "tools"
    assert tools_dir.is_dir()
    declared = _declared_with_dev()
    missing: dict[str, list[str]] = {}
    for mod, files in _imported([tools_dir]).items():
        dist = DISTRIBUTION_OF.get(mod, mod)
        if dist.lower().replace("_", "-") not in declared:
            missing[mod] = files
    assert not missing, (
        "`tools/` import 了未在 `backend/pyproject.toml` 声明的第三方库："
        + "；".join(f"`{m}`（{', '.join(f[:2])}）" for m, f in sorted(missing.items()))
    )


def test_ty_配置不得回退引入基线文件():
    """`backend/ty-baseline.json` 已清零退役，禁止重新引入类型错误基线隐藏类型债。"""
    baseline = BACKEND / "ty-baseline.json"
    assert not baseline.exists(), (
        "`backend/ty-baseline.json` 已在 Plane 4 退役清零，请直接修复 `ty check` 诊断而非新建基线文件。"
    )
    ty_cfg = tomllib.loads(PROJECT.read_text(encoding="utf-8")).get("tool", {}).get("ty", {})
    assert "baseline" not in ty_cfg, (
        "`backend/pyproject.toml` 的 `[tool.ty]` 禁止重新配置 `baseline`，请直接修复类型错误。"
    )
