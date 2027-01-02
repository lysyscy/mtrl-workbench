from decimal import Decimal

import pytest

from app.core.money import sum_money
from app.mod11_jc import domain as D


def test_waterfall_replays_chronological_flows_after_revocation():
    links = [D.LinkAllocation(2, Decimal("30"), 2), D.LinkAllocation(1, Decimal("30"), 1)]
    flows = [{"pay_date": "2026-02-01", "id": 1, "amount": Decimal("40")},
             {"pay_date": "2026-01-01", "id": 3, "amount": Decimal("15")},
             {"pay_date": "2026-01-01", "id": 2, "amount": Decimal("20")}]
    assert D.allocate_notice_paid(Decimal("40"), []) == {}
    single = [D.LinkAllocation(2, None, 0)]
    assert D.allocate_notice_paid(Decimal("-1"), single) == {2: Decimal("-1")}
    assert D.split_notice_flows(flows, single) == {2: flows}
    assert D.allocate_notice_paid(Decimal("40"), links) == {1: 30, 2: 10}
    assert D.allocate_notice_paid(Decimal("-1"), links) == {1: 0, 2: 0}
    slices = D.split_notice_flows(flows, links)
    assert [(f["id"], f["amount"]) for f in slices[1]] == [(2, 20), (3, 10)]
    assert [(f["id"], f["amount"]) for f in slices[2]] == [(3, 5), (1, 40)]
    for live in (flows, flows[:1], flows[1:], []):
        total = sum_money(f["amount"] for f in live)
        paid = D.allocate_notice_paid(total, links)
        assert sum(paid.values()) == total
        assert {cid: sum(f["amount"] for f in rows) for cid, rows in D.split_notice_flows(live, links).items()} == paid


def test_method_and_allocation_validation():
    assert D.merge_contract_payment_methods(["", " "]) == ("", False)
    assert D.merge_contract_payment_methods([" 银行承兑", "", "银行承兑"]) == ("银行承兑", False)
    assert D.merge_contract_payment_methods(["银行承兑", "现汇"]) == ("", True)
    assert D.validate_link_allocations(Decimal("10"), [(1, Decimal("4.995")), (2, Decimal("5"))]) == [(1, 5), (2, 5)]
    for a, b, cid in [("5", "5", 1), ("4", "5", 2), ("0", "10", 2), ("-1", "11", 2)]:
        with pytest.raises(ValueError):
            D.validate_link_allocations(Decimal("10"), [(1, Decimal(a)), (cid, Decimal(b))])
