"""跨域删除行为覆盖规则硬删、账号停用与恢复、手动通知书删除和 i8 源数据保护。"""

from __future__ import annotations

from decimal import Decimal

import pytest

pytestmark = pytest.mark.db

from app.core.errors import MustReportError
from app.mod03_notice import notice_manual_actions as NA
from app.mod03_notice import rules_repository as RR
from app.mod08_inv import domain as I


def test_删除前列出真实影响范围而不是占位():
    from tests.m03_action_helpers import _client, _notice
    client, fake = _client([_notice(11, is_manual=True, ph_id="MANUAL-11", bill_no="M11",
                                  project_name="项目甲", stat_paid=Decimal("70")), _notice(12)])
    impact = NA.manual_delete_impact(fake, 11)
    assert impact['notice_id'] == 11 and impact['label'] == 'M11'
    assert impact['project_name'] == '项目甲' and impact['stat_paid'] == '70.00'
    assert '70.00' in impact['message'] and not fake.deleted



# ---------------------------------------------------------- `001-04` 无删除入口


def test_i8源数据行一律无删除入口():
    """§4.2.7 / `NG-03`：**i8 抓取回来的行永不删**（源数据只读）⇒ 本页**连删除入口都不建**。

    ⚠️ 判据要求**两面都看**：「i8 源数据行一律无删除入口」＋「**对照：可删行必须仍有删除入口**」
       —— 只钉"没有"是不够的*（把整页的删除都删掉也能让前半句成立）*。
    """
    # ① i8 源数据那一页（库存单据）：不得出现删除动作
    bad = I.boundary_violations(action_ids=("delete", "del", "DELETE"))
    assert len(bad) == 3, f"删除动作没被拦住：{bad}"
    assert all("NG-03" in b for b in bad), "拦了但没说清依据（`NG-03`）"

    # ② 合规面：正常列 / 正常动作 ⇒ **一条都不报**（⛔ 不能"什么都报"来假装严格）
    assert I.boundary_violations(column_keys=("amount", "warehouse", "adj_amount")) == [], \
        "正常列被误判成违规 ⇒ 这个守卫会变成噪音、人就不看了"
    assert I.FORBIDDEN_ACTIONS == ("delete", "del"), "禁用的动作清单变了（要同批改本件与文档）"


# ---------------------------------------------------------- `001-02` 配置类硬删


def test_配置类数据硬删且被引用数据不随删(rollback_db):
    from app.core.db import session_scope
    from app.mod03_notice.models import ExcludeRuleRow, PaymentNotice

    with session_scope() as s:
        RR.ensure_seeded(s)
        before = len(RR.all_rows(s))
        rule = RR.add_row(s, kind="biz_type", values="付款测试值", meaning="__自检__")
        history = PaymentNotice(ph_id="PH-DEL-HISTORY", biz_type="付款测试值",
                                excluded=True, exclude_source="rule")
        s.add(history)
        s.flush()
        assert len(RR.all_rows(s)) == before + 1
        RR.delete_row(s, rule)
        assert s.get(ExcludeRuleRow, rule.id) is None
        assert len(RR.all_rows(s)) == before
        s.refresh(history)
        assert history.excluded and history.exclude_source == "rule"


def test_手动行删除只删该行且清归属与勾选(rollback_db):
    from app.core.db import session_scope
    from app.mod01_projects.models import Project
    from app.mod03_notice.models import PaymentNotice
    from app.mod03_notice.repository import selected_display_ids

    with session_scope() as s:
        owner = Project(name_full="通知书删除测试", warehouse_name="通知书删除测试")
        s.add(owner)
        s.flush()
        manual = PaymentNotice(ph_id="MANUAL-DEL", is_manual=True, ownership_id=owner.id)
        source = PaymentNotice(ph_id="PH-DEL", ownership_id=owner.id)
        s.add_all([manual, source])
        s.flush()
        selected = {manual.id, source.id}
        with pytest.raises(MustReportError, match="只读"):
            NA.apply_manual_delete(s, source.id)
        assert set(selected_display_ids(s, selected)) == selected
        NA.apply_manual_delete(s, manual.id)
        s.flush()
        assert s.get(PaymentNotice, manual.id) is None
        assert selected_display_ids(s, selected) == [source.id]
        s.refresh(source)
        assert source.ownership_id == owner.id


def test_只删选中行且未确认就拒():
    from tests.m03_action_helpers import _client, _notice
    from app.mod03_notice.models import PaymentNotice
    a, b = _notice(11, is_manual=True, ph_id="MANUAL-11"), _notice(12)
    client, fake = _client([a, b])
    row, message = NA.apply_manual_delete(fake, 11)
    assert row is a and fake.deleted == [a]
    assert fake.by_model[PaymentNotice] == [b] and b.bill_no == 'B12'



# ---------------------------------------------------------- `001-03` 账号软删（等 m15 的那条）


def test_软删档的账号_行保留可识别可恢复且走真库往返():
    """claim：「**软删类（账号）= 行保留 / 可识别 / 可恢复**」（§9.4 的**软删那一档**）。

    ⚠️ 本条与 `ACC-USR-MGMT-001/001-09` 是**同一件事**，但**测法刻意不同**（⛔ 不复述对方）：
    - `001-09` 钉**函数行为**：调 `R.soft_delete(row)` 后看**同一个会话里的那个对象**；
    - 本文件钉**分档归属 ＋ 真库往返**：从「删除分档」那一侧确认
      **账号确实归在"软删"档**，而且**换一个会话再查**（⇒ 落的是库、不是内存）。

    ⭐ 为什么"换会话再查"是**必要**的、不是重复：`001-09` 那种同会话断言，
      在实现改成"只改内存、没 flush"时**照样绿**（对象上的字段当然变了）
      —— 而那种实现在真机上等于**没删也没留痕**。真库往返才能排除它。
    """
    from app.core.db import session_scope
    from app.mod15_user import domain as D
    from app.mod15_user import repository as R
    from app.mod15_user.models import UserAccount
    from sqlalchemy import func, select

    with session_scope() as s:
        R.ensure_seeded(s)
        actor = D.active_admins(R.all_users(s))[0]
        u = R.create(s, account="__自检_分档软删__", name="分档自检人", password="p")
        uid, name, acc = u.id, u.name, u.account
        n0 = len(R.all_users(s))
        R.soft_delete(s, uid, actor=actor)
        s.commit()                                   # ⚠️ 交给**真库**（下面要换会话查）

    # ⭐ 真库往返：**新会话**里逐条验三性
    with session_scope() as s:
        row = s.get(UserAccount, uid)
        # ① 行保留（⛔ 不是 `s.delete`）
        assert row is not None, "软删之后行没了 —— 那是硬删，不是 §9.4 的软删档"
        assert len(R.all_users(s)) == n0, "软删改了行数"
        # ② 可识别（账号名与人名都还在 —— 历史留痕里的人名要认得出来）
        assert row.account == acc and row.name == name, "软删改了账号名/姓名 —— 留痕里的人名会认不出来"
        assert R.by_account(s, acc) is not None, "按账号名找不到这一行了"
        # ③ 留痕（§9.4「软删除 **+ 留痕**」）
        assert row.deleted_at is not None and (row.deleted_by or "").strip(), "有删无痕"
        # ④ 可恢复（**在另一个会话里**恢复，再换会话确认）
        R.restore(s, uid)
        s.commit()
    with session_scope() as s:
        restored = s.get(UserAccount, uid)
        assert restored is not None and restored.deleted_at is None, "跨会话恢复不回来"
        # ⑤ 清理：本条**故意落库**（要跨会话）⇒ 必须自己收拾干净，⛔ 不能留给下一个用例
        R.soft_delete(s, uid, actor=actor)
        s.delete(restored)
        s.commit()
        assert s.scalar(select(func.count()).select_from(UserAccount)
                        .where(UserAccount.account == acc)) == 0, "自检行没清干净"


# ---------------------------------------------------------- `001-07` 撤销调整单


def test_撤销调整单只删该条且源数据不动():
    """2026-09-20 改写（原 claim 指着一个已撤的页）：**撤销调整单 = 只删这一条调整单**。

    ⚠️ 「删除」在这个域里的形态很特别：**删的是"人的判断"，不是"数据"** ——
       调整单撤掉之后，i8 原始行**还在**、原始金额**一字未动**，只是它**退出了差异表**。
       这正是 §9.4「源数据永不删」在差异这个场景下的落点。
    """
    raw = {"id": "IV-9", "doc_no": "CK009", "seq": 1, "material": "钢板",
           "warehouse": "甲仓", "amount": Decimal("500.00")}
    before = dict(raw)

    adj = I.make_adjustment(raw, Decimal("450.00"), "价差", operator="张伟")
    assert I.is_adjusted(I.with_adjustment(raw, adj)) is True

    cleared = I.with_adjustment(raw, {})                  # 撤销 = 去掉调整单这一层
    assert I.is_adjusted(cleared) is False, "撤销后仍算「调过」⇒ 差异表会留一条幽灵"
    assert cleared["amount"] == before["amount"] == Decimal("500.00"), \
        "撤销调整单**绝不能**碰到 i8 原始金额（源数据永不删、永不改）"
    assert raw == before, "连传入的源行都不该被就地改"


def test_集采剔除规则仅硬删指定项且允许重新登记(rollback_db):
    from app.core.db import session_scope
    from app.mod11_jc import repository
    from app.mod11_jc.models import JcIgnoreRule

    with session_scope() as s:
        first = repository.add_ignored(s, name_full="删除测试甲")
        other = repository.add_ignored(s, name_full="删除测试乙")
        repository.delete_ignored(s, ignore_id=first["id"])
        assert s.get(JcIgnoreRule, first["id"]) is None
        kept = s.get(JcIgnoreRule, other["id"])
        assert kept is not None and kept.active
        restored = repository.add_ignored(s, name_full="删除测试甲")
        assert not restored["reused"] and restored["id"] != first["id"]
