"""`ACC-PRJ-OWN-001`（归属判定 / 链路 C）8 个判据点的验收断言。"""

from __future__ import annotations

import pytest

from app.core.errors import MustReportError
from app.mod01_projects.domain import (
    OwnershipDecision,
    append_keyword_dedup,
    candidates_of,
    needs_archive,
    resolve_ownership,
    validate_keyword_in_doc,
)
from app.mod01_projects.models import STATUS_ACTIVE, STATUS_ARCHIVED, TYPE_SHELL, TYPE_SMALL
from app.mod03_notice.classify import (
    DEFAULT_RULES,
    KIND_PROJECT_NAME,
    decide_placement,
    rows_needing_ownership,
)
from tests.m01_helpers import make_project

_SHELL_A = "第四工程公司 2024甲小微项目"
_SHELL_B = "第四工程公司 2024乙小微项目"


def _two_shells_same_keyword():
    """两个壳、关键词**故意重复**（决策 4 允许重复 ⇒ 不跨壳就必须区分得开）。"""
    shell_a = make_project(1, name_full=_SHELL_A, ptype=TYPE_SHELL)
    small_a = make_project(11, name_full=_SHELL_A, warehouse="甲仓库", ptype=TYPE_SMALL,
                           parent_shell_id=1, keywords=["大唐雷州"])
    shell_b = make_project(2, name_full=_SHELL_B, ptype=TYPE_SHELL)
    small_b = make_project(21, name_full=_SHELL_B, warehouse="乙仓库", ptype=TYPE_SMALL,
                           parent_shell_id=2, keywords=["大唐雷州"])
    return [shell_a, small_a, shell_b, small_b]


def test_普通项目全名归属自动确定永不待指定():
    p = make_project(1, name_full="百通宏达热力热电联产项目", warehouse="泗阳百通4#锅炉项目仓库")
    d = resolve_ownership(
        name_full="百通宏达热力热电联产项目(XMCB2025080001)",  # 带尾码 → 归一后仍命中
        doc_name="付进度款",
        projects=[p],
    )
    assert d.kind == "normal" and d.target_id == 1 and d.settled


def test_壳全名关键词命中则自动归集不弹窗():
    d = resolve_ownership(name_full=_SHELL_A, doc_name="付大唐雷州项目进度款", projects=_two_shells_same_keyword())
    assert d.kind == "small" and d.target_id == 11 and d.settled
    assert d.keyword_to_add == "大唐雷州"


def test_匹配范围只在该壳下不跨壳():
    d = resolve_ownership(name_full=_SHELL_A, doc_name="付大唐雷州项目进度款", projects=_two_shells_same_keyword())
    # 只命中甲壳下的 11；**绝不**命中乙壳的 21（否则别的壳把钱抢走）
    assert 21 not in [d.target_id, *d.matched_ids]
    assert d.target_id == 11


def test_命中多个或未命中须弹窗问用户():
    shell = make_project(1, name_full=_SHELL_A, ptype=TYPE_SHELL)
    a = make_project(11, name_full=_SHELL_A, warehouse="甲1", ptype=TYPE_SMALL, parent_shell_id=1, keywords=["大唐"])
    b = make_project(12, name_full=_SHELL_A, warehouse="甲2", ptype=TYPE_SMALL, parent_shell_id=1, keywords=["雷州"])
    multi = resolve_ownership(name_full=_SHELL_A, doc_name="大唐雷州项目款", projects=[shell, a, b])
    assert multi.kind == "needs_choice" and set(multi.matched_ids) == {11, 12} and not multi.settled
    none = resolve_ownership(name_full=_SHELL_A, doc_name="某工程款", projects=[shell, a, b])
    assert none.kind == "needs_keyword" and not none.settled


def test_拟补关键词未出现在单据名里须拒绝归集():
    with pytest.raises(MustReportError):
        validate_keyword_in_doc("焦作百利", "大唐雷州项目进度款")
    with pytest.raises(MustReportError):
        validate_keyword_in_doc("", "大唐雷州项目进度款")
    assert validate_keyword_in_doc("大唐雷州", "大唐雷州项目进度款") == "大唐雷州"


def test_写库按id且关键词去重追加():
    # 关键词去重追加
    assert append_keyword_dedup(["雷州"], "雷州") == ["雷州"]
    assert append_keyword_dedup(["雷州"], "大唐") == ["雷州", "大唐"]
    assert append_keyword_dedup(None, "新词") == ["新词"]
    # 归属按 id：**改全名不影响**（不按全名反查）
    small = make_project(11, name_full=_SHELL_A, warehouse="甲仓库", ptype=TYPE_SMALL,
                         parent_shell_id=1, keywords=["大唐雷州"])
    shell = make_project(1, name_full=_SHELL_A, ptype=TYPE_SHELL)
    d = resolve_ownership(name_full=_SHELL_A, doc_name="大唐雷州款", projects=[shell, small])
    assert d.target_id == 11


def test_匹配范围含已归档小微():
    shell = make_project(1, name_full=_SHELL_A, ptype=TYPE_SHELL)
    archived_small = make_project(11, name_full=_SHELL_A, warehouse="甲仓库", ptype=TYPE_SMALL,
                                  parent_shell_id=1, status=STATUS_ARCHIVED, keywords=["大唐雷州"])
    d = resolve_ownership(name_full=_SHELL_A, doc_name="大唐雷州项目款", projects=[shell, archived_small])
    assert d.kind == "small" and d.target_id == 11   # 壳归档后仍可有新单据 ⇒ 只匹配在建会阻塞导入


# ============================================================ 001-09（2026-09-17 新增 · `TAIL-29`-①）


def _rule_hit_row(kind: str = KIND_PROJECT_NAME) -> dict:
    """按**现有规则**造一行「必被规则命中」的记录（⚠️ **不硬编码任何业务取值**）。"""
    rule = next(r for r in DEFAULT_RULES if r.kind == kind)
    return {kind: str(rule.values[0]), "fields": {"BillName": "材料款"}}


def test_规则剔除行不参与归属校验():
    """§4.2.2「指定项目不在统计范围」的行**天生没有归属** ⇒ 不得拦下整批。

    实测由来：2026-09 真机抓 **61 行**，其中「集团公司第四分公司机关工程」×2 行
    （该值**本来就在** `DEFAULT_RULES` 的「付款项目名」命中值里）**参与了整批校验**
    ⇒ **61 行全被拦下**，该月一条都进不来。
    """
    rows = [
        {"project_name": "某在建项目", "fields": {"BillName": "材料款"}},
        _rule_hit_row(),
    ]
    need = rows_needing_ownership(rows)
    assert [i for i, _ in need] == [0], f"剔除行没被排除：{[i for i, _ in need]}"


def test_剔除行只是不参与校验_其余行原序号不被挪动():
    """⚠️ 剔除行**不是不落库**（落库时 `decide_placement` 会给它打 `exclude_source=rule`）；
    这里只断言「它不进校验」＋「**其余行的原序号不被挪动**」—— 序号错了落库会串行。"""
    rows = [
        _rule_hit_row(),                                                  # 0：剔除
        {"project_name": "某在建项目", "fields": {"BillName": "材料款"}},    # 1：需归属
        _rule_hit_row(),                                                  # 2：剔除
    ]
    assert [i for i, _ in rows_needing_ownership(rows)] == [1]


def test_两条判定同源_不许另写一份剔除判定():
    """⭐ 钉住「**同一份规则源**」：`rows_needing_ownership` 与 `decide_placement` 对同一行
    的剔除结论必须**完全一致** —— 谁在编排层抄一份判定，这条就红。"""
    rows = [
        _rule_hit_row(),
        {"project_name": "某在建项目", "fields": {"BillName": "材料款"}},
        {"project_name": "", "fields": {"BillName": ""}},
    ]
    need_idx = {i for i, _ in rows_needing_ownership(rows)}
    for i, row in enumerate(rows):
        assert decide_placement(row).excluded == (i not in need_idx), f"第 {i} 行两条判定不一致"


def test_整批全是剔除行时校验直接放行():
    """边界：全是被剔除的行 ⇒ **没有需要归属的行** ⇒ 不报错、整批可落库。"""
    rows = [_rule_hit_row(), _rule_hit_row()]
    assert rows_needing_ownership(rows) == []
    assert all(decide_placement(r).excluded for r in rows)


def test_有未建档的行就要走建档():
    assert needs_archive([OwnershipDecision("not_archived")]) is True


def test_全部已走完就不必建档():
    ds = [OwnershipDecision("normal", target_id=1), OwnershipDecision("small", target_id=2)]
    assert needs_archive(ds) is False


def test_未命中关键词不触发建档():
    """⚠️ `needs_keyword` / `needs_choice` 走的是**链路 C 弹窗**，不是建档 —— 两者别混。"""
    assert needs_archive([OwnershipDecision("needs_keyword", shell_id=1)]) is False
    assert needs_archive([OwnershipDecision("needs_choice", shell_id=1)]) is False


def test_候选小微按壳取且键是id():
    shell = make_project(1, name_full="某小微项目", ptype=TYPE_SHELL)
    a = make_project(11, name_full="某小微项目", warehouse="甲仓", ptype=TYPE_SMALL,
                     parent_shell_id=1, keywords=["甲"])
    b = make_project(12, name_full="某小微项目", warehouse="乙仓", ptype=TYPE_SMALL,
                     parent_shell_id=1, keywords=["乙"])
    other = make_project(13, name_full="别的", warehouse="丙仓", ptype=TYPE_SMALL, parent_shell_id=99)
    got = candidates_of(1, [shell, a, b, other])
    assert [x["id"] for x in got] == [11, 12], "候选没按壳取，或键不是 id"
    assert got[0]["warehouse_name"] == "甲仓" and got[0]["keywords"] == ["甲"]


def test_候选含已归档的小微():
    """001-07：壳归档后仍可能有新单据 ⇒ **只匹配在建会阻塞导入**，所以候选要含归档项。"""
    shell = make_project(1, name_full="某小微项目", ptype=TYPE_SHELL)
    live = make_project(11, name_full="某小微项目", warehouse="甲仓", ptype=TYPE_SMALL, parent_shell_id=1)
    gone = make_project(12, name_full="某小微项目", warehouse="乙仓", ptype=TYPE_SMALL,
                        parent_shell_id=1, status=STATUS_ARCHIVED)
    got = candidates_of(1, [shell, live, gone])
    assert [x["id"] for x in got] == [11, 12]
    assert got[1]["status"] == STATUS_ARCHIVED and got[0]["status"] == STATUS_ACTIVE


def test_壳下没有小微时候选为空():
    shell = make_project(1, name_full="某小微项目", ptype=TYPE_SHELL)
    assert candidates_of(1, [shell]) == []


def test_归属补词先校验单据名并去重追加_新建小微走建档出口(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock

    from app.mod01_projects.models import Project
    from app.mod03_notice import router as notice_router
    from app.mod03_notice.schemas import AssignRequest
    from tests.m09_helpers import M09Session

    shell = make_project(1, name_full="某小微项目", ptype=TYPE_SHELL)
    small = make_project(11, name_full="某小微项目", warehouse="甲仓", ptype=TYPE_SMALL,
                         parent_shell_id=1, keywords=["旧词"])
    sess = M09Session({Project: [shell, small]})
    monkeypatch.setattr(notice_router, "session_scope", lambda: nullcontext(sess))

    rejected = notice_router.assign_ownership(
        AssignRequest(small_id=11, keyword="不在单据里", doc_name="新词工程款"),
    )
    assert rejected.ok is False
    assert small.match_keywords == ["旧词"]

    ok1 = notice_router.assign_ownership(
        AssignRequest(small_id=11, keyword="新词", doc_name="新词工程款"),
    )
    assert ok1.ok is True
    assert small.match_keywords == ["旧词", "新词"]

    ok2 = notice_router.assign_ownership(
        AssignRequest(small_id=11, keyword="旧词", doc_name="旧词工程款"),
    )
    assert ok2.ok is True
    assert small.match_keywords == ["旧词", "新词"]

    created = Mock(return_value=make_project(12, name_full="某小微项目", warehouse="新小微仓", ptype=TYPE_SMALL, parent_shell_id=1))
    monkeypatch.setattr(notice_router.P1S, "create_project", created)
    ok_new = notice_router.assign_ownership(
        AssignRequest(shell_id=1, new_small_name="新小微仓", keyword="新词", doc_name="新词工程款"),
    )
    assert ok_new.ok is True
    created.assert_called_once()
    assert created.call_args.kwargs["project_type"] == TYPE_SMALL
    assert created.call_args.kwargs["warehouse_name"] == "新小微仓"
    assert created.call_args.kwargs["parent_shell_id"] == 1
    assert created.call_args.kwargs["match_keywords"] == ["新词"]
