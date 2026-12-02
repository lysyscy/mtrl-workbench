"""已归档项目类型继续影响同名仓库的建档判定。"""

from app.mod01_projects.archive import plan_archive
from app.mod01_projects.models import TYPE_NORMAL, TYPE_SHELL

_SHELL_NO_KEYWORD = "第四工程公司 2024 前置车间项目"      # ⚠️ **全名不含「小微」** = 那条根因
_SHELL_WITH_KEYWORD = "第四工程公司 2024小微项目"


def test_人工纠正过的壳_同族仓库在建行时按壳处理():
    """⭐ 根因的**后果**：纠正过一次之后，同族的仓库不该再被当成普通项目建出来。

    做法：该全名（**不含「小微」**）在档案里已是壳 ⇒ `plan_archive` 要按壳判
    （**走判定唯一出口的 `manual_override`**，⛔ 不是在这儿另写一条规则）。

    ⚠️ 两种仓库数都要试，因为**没有人工覆盖时它们判的不是一回事**：
    挂 1 个仓库 ⇒ 按关键字判成**普通项目**（根因本体）；
    挂 ≥2 个 ⇒ 判成 `needs_confirm`（既不建也归集，甩给人工）—— **人工一句"它是壳"就把这条悬案定死**。
    """
    def rows(*whs):
        return {
            "common_rows": [{"name_full": _SHELL_NO_KEYWORD, "phid": "P1"}],
            "warehouse_rows": [{"owner_full_name": _SHELL_NO_KEYWORD, "warehouse_name": w} for w in whs],
        }

    one = rows("前置车间-1号仓")
    plain1 = plan_archive(**one)
    assert [c["project_type"] for c in plain1["create"]] == [TYPE_NORMAL], \
        "先确认这就是那条根因：全名不含「小微」＋ 刚好 1 个仓库 ⇒ 被判成**普通项目**"
    sticky1 = plan_archive(**one, shell_names_in_archive={_SHELL_NO_KEYWORD})
    assert [c["project_type"] for c in sticky1["create"]] == [TYPE_SHELL], \
        "人工纠正过的全名 ⇒ 同族仓库也按壳处理（否则下次同步又建一条普通项目）"
    assert sticky1["create"][0]["warehouse_name"] is None, "壳不挂仓库"
    assert sticky1["manual"], "壳下的仓库 = 具体小微 ⇒ 要**显式列出**走人工（⛔ 不静默跳过）"

    two = rows("前置车间-1号仓", "前置车间-2号仓")
    plain2 = plan_archive(**two)
    assert plain2["create"] == [], "≥2 个仓库 ⇒ 原口径**不自动建**（悬着）"
    assert len(plain2["manual"]) == 1 and "选一个" in plain2["manual"][0]["reason"], \
        "≥2 个仓库 ⇒ 进人工（原话「需人工选一个再建」），这正是人工要介入的那条路"
    sticky2 = plan_archive(**two, shell_names_in_archive={_SHELL_NO_KEYWORD})
    assert [c["project_type"] for c in sticky2["create"]] == [TYPE_SHELL], \
        "⭐ 人工纠正过 ⇒ ≥2 仓库这条**悬案当场定死**（按壳建 ＋ 壳下仓库进人工）"
    assert sticky2["manual"], "壳下的两个仓库仍要显式列出（具体小微得人配关键词）"


def test_粘住只认壳不认普通项目():
    """反向看住：`shell_names_in_archive` 只喂**壳**的全名 —— 别把普通项目的全名也算成壳。
    （`sync_and_archive` 里那条筛选就是按 `project_type == TYPE_SHELL` 取的。）"""
    rows = {
        "common_rows": [{"name_full": _SHELL_WITH_KEYWORD, "phid": "P2"}],
        "warehouse_rows": [{"owner_full_name": _SHELL_WITH_KEYWORD, "warehouse_name": "小微仓A"}],
    }
    assert [c["project_type"] for c in plan_archive(**rows)["create"]] == [TYPE_SHELL], \
        "含「小微」的全名本来就判壳（与人工覆盖无关）—— 这条不变量不许被这次改动带歪"
    build_rows = {
        "common_rows": [{"name_full": _SHELL_NO_KEYWORD, "phid": "P3"}],
        "warehouse_rows": [{"owner_full_name": _SHELL_NO_KEYWORD, "warehouse_name": "手动覆盖仓A"}],
    }
    from app.mod01_projects.sync_service import build_plan
    out = build_plan(load_common=lambda: build_rows["common_rows"],
                     load_warehouses=lambda: build_rows["warehouse_rows"],
                     shells={_SHELL_NO_KEYWORD})
    assert [c["project_type"] for c in out["plan"]["create"]] == [TYPE_SHELL], \
        "`build_plan` 要把 `shells` 透传给计划（这一路断了 ⇒ 人工覆盖就粘不住）"
