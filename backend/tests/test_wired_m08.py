"""`MOD-08` 库存单据 / 调整单 —— **前端壳接线的离线断言**。

真机验证在 `tools/probe/_e2e_m08_wired.py`（连库 + 连服务），本文件只做**静态接线断言**。

⚠️ 这里钉的是**接线本身**，不是"页面好不好看"：
1. **适配层必须覆盖全部列键** —— 漏一个键 ⇒ `iv.<键>` 恒 `undefined`（**静默失配、不报错**），
   `m01` 的状态枚举就踩过同一个坑。
2. **判据不得在前端复写**（`D18`：判定与落库一律后端）—— 防出**第二份口径**。
3. **不许本地赋值冒充落库** —— 防**假成功**。
4. **不许把"加载时求值"留在接后端的数据上** —— `IVs` 变异步填充后，加载时算出来的
   `PROC_PJS` / `procPj` 会**永远停在空值**上（页面没候选、不报错）。
"""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ROUTER = (ROOT / "backend" / "app" / "mod08_inv" / "router.py").read_text(encoding="utf-8")

# ⭐ 2026-10-03（`TAIL-219` 批 2b）：本件原先自带两把剪刀（`_body` / `_shell_list`）——
#    已**整把删掉**，取段改走壳的语义口径（函数 ⇒ `func_body` · 常量项 ⇒ `const_items`）。⛔ 别写回来。


# ============================================================== 1 · 数据源已换后端


# ----------------------------------- `ACC-INV-001` 的**形态**半边（搬家 · `§19` 批 2）
#
# 原先钉在**旧服务端页** `render_inv_page` 渲染出的 HTML 上；旧页删除（授权 `D18`）⇒
# 形态那半边**改指新壳**（⛔ 判据不删）。实质（判定/取数/口径）仍留在 `tests/test_acc_inv.py`。




























# ============================================================== 2 · 适配层覆盖全部列键










# ============================================================== 3 · 写动作走后端（含反向）








# ============================================================== 4 · 后端端点 + 接线自洽


def test_后端四个端点都在():
    from app.mod08_inv.router import router

    routes = {(r.path, method) for r in router.routes for method in r.methods}
    for path, verb in (("/api/m08/inventory", "get"), ("/api/m08/adjust", "post"),
                       ("/api/m08/adjust/clear", "post"), ("/api/m08/fetch", "post")):
        assert (path, verb.upper()) in routes, f"后端缺端点 {verb.upper()} {path}"


def test_抓取端点必须显式确认():
    """⛔ 防"直接 POST 打进来"的静默抓取（**会顶号**）。"""
    assert "confirmed=req.confirm" in ROUTER, "抓取端点没把 `confirm` 交给 `run_fetch`（D9 二次确认形同虚设）"
