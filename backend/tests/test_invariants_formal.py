"""Exact arithmetic and bounded transition models. A SAT mutation witnesses each family.

Amounts are integer cents except for unrounded spreadsheet lines (rational cents).
These proofs cover the models; test_invariant_counterexamples drives the real entry points.
"""
import z3 as z

from app.core.history import UNDO_STEPS


def prove(premises, claim):
    solver = z.Solver()
    solver.add(*premises)
    assert solver.check() == z.sat, 'inconsistent model assumptions'
    solver.add(z.Not(claim))
    result = solver.check()
    assert result == z.unsat, solver.model() if result == z.sat else solver.reason_unknown()


def counterexample(premises, broken_claim):
    solver = z.Solver()
    solver.add(*premises, z.Not(broken_claim))
    assert solver.check() == z.sat
    return solver.model()


def test_payment_cap_and_atomic_commit():
    caps = z.Ints('cap_a cap_b')
    paid = z.Ints('paid_a paid_b')
    amounts = z.Ints('pay_a pay_b')
    eligible = z.Bools('eligible_a eligible_b')
    premises = [z.And(p >= 0, p <= cap) for p, cap in zip(paid, caps, strict=True)]
    valid = [z.And(ok, a > 0, a <= cap - p)
             for ok, a, cap, p in zip(eligible, amounts, caps, paid, strict=True)]
    commit = z.And(*valid)
    posted = [z.If(commit, a, 0) for a in amounts]
    for p, cap, a, delta in zip(paid, caps, amounts, posted, strict=True):
        prove(premises, z.And(p + delta <= cap, delta >= 0, z.If(commit, delta == a, delta == 0)))
    partial = [z.If(ok, a, 0) for ok, a in zip(valid, amounts, strict=True)]
    witness = counterexample([*premises, valid[0], z.Not(valid[1])], z.Sum(partial) == 0)
    assert witness.eval(amounts[0]).as_long() > 0


def test_jc_settlement_debt_and_strict_overage():
    trade = z.Bool('has_trade_company')
    supplier, trading, paid, invoice, payment, contract = z.Ints('supplier trading paid invoice payment contract')
    settlement = z.If(trade, trading, supplier)
    debt = settlement - paid
    next_debt = z.If(trade, trading, supplier + invoice) - (paid + payment)
    prove([], next_debt - debt == z.If(trade, 0, invoice) - payment)
    ratio = z.ToReal(settlement) / z.ToReal(contract)
    threshold = z.Q(11, 10)
    prove([contract > 0], (settlement * 10 > contract * 11) == (ratio > threshold))
    witness = counterexample([contract > 0, settlement > 0], (settlement * 10 >= contract * 11) == (ratio > threshold))
    assert witness.eval(ratio) == threshold


def half_up(cents):
    half = z.Q(1, 2)
    return z.If(cents >= 0, z.ToInt(cents + half), -z.ToInt(-cents + half))


def nearest_cent(raw, cents):
    half = z.Q(1, 2)
    error = cents - raw
    return z.If(raw >= 0, z.And(error > -half, error <= half), z.And(error >= -half, error < half))


def test_project_rounding_and_cross_sheet_conservation():
    """The stored company amounts and the detail-sheet formulas must select the same integer cents."""
    lines = z.Reals('a1 a2 b1 b2')
    a, b = lines[0] + lines[1], lines[2] + lines[3]
    company_a, company_b = z.Ints('company_a company_b')
    premises = [nearest_cent(a, company_a), nearest_cent(b, company_b)]
    detail_total = half_up(a) + half_up(b)
    prove(premises, z.And(half_up(a) == company_a, half_up(b) == company_b,
                          detail_total == company_a + company_b))
    witness = counterexample([a == z.Q(201, 2), b == a], half_up(a + b) == detail_total)
    assert (witness.eval(half_up(a + b)).as_long(), witness.eval(detail_total).as_long()) == (201, 202)


def test_inventory_respects_the_driving_value():
    """Quantities are hundredths of a unit, prices and amounts are integer cents."""
    numerator, denominator, quotient, rem = z.Ints('numerator denominator quotient rem')
    rounded = quotient + z.If(2 * rem >= denominator, 1, 0)
    premises = [denominator > 0, numerator >= 0, quotient >= 0, rem >= 0,
                rem < denominator, numerator == quotient * denominator + rem]
    error = rounded * denominator - numerator
    prove(premises, z.And(2 * error > -denominator, 2 * error <= denominator))
    qty, price, amount = z.Ints('qty price amount')
    price_mode = z.Bool('price_mode')
    next_amount = z.If(price_mode, rounded, amount)
    next_price = z.If(price_mode, price, rounded)
    inputs = [*premises, qty > 0, price >= 0, amount >= 0,
              numerator == z.If(price_mode, qty * price, amount * 100),
              denominator == z.If(price_mode, 100, qty)]
    prove(inputs, z.If(price_mode,
                       z.And(next_price == price, nearest_cent(z.ToReal(qty * price) / 100, next_amount)),
                       z.And(next_amount == amount, nearest_cent(z.ToReal(amount * 100) / qty, next_price))))
    witness = counterexample([*inputs, z.Not(price_mode), qty == 300, amount == 100],
                             half_up(z.ToReal(qty * next_price) / 100) == amount)
    assert witness.eval(next_price).as_long() == 33


def test_oil_transfer_allocation_credit_and_account_reconciliation():
    opening_a, opening_b, recharge_a, recharge_b, transfer = z.Ints('open_a open_b recharge_a recharge_b transfer')
    invoice, allocated_a, allocated_b, prior_credit, new_credit = z.Ints('invoice alloc_a alloc_b prior_credit new_credit')
    difference_a = opening_a + recharge_a - transfer - allocated_a
    difference_b = opening_b + recharge_b + transfer - allocated_b
    total = opening_a + opening_b + recharge_a + recharge_b
    discrepancy = difference_a + difference_b
    prove([transfer > 0], (discrepancy == total - invoice) == (allocated_a + allocated_b == invoice))
    prove([transfer > 0, allocated_a + allocated_b == invoice], discrepancy + invoice == total)
    premises = [invoice > 0, prior_credit >= 0, prior_credit <= invoice, new_credit > 0]
    posted = z.If(new_credit <= invoice - prior_credit, -new_credit, 0)
    net = invoice - prior_credit + posted
    prove(premises, z.And(net >= 0, net <= invoice, z.Implies(net < invoice - prior_credit, posted == -new_credit)))
    witness = counterexample(premises, invoice - prior_credit + z.If(new_credit <= invoice, -new_credit, 0) >= 0)
    assert witness.eval(prior_credit + new_credit > invoice)
    witness = counterexample([transfer > 0, allocated_a + allocated_b == invoice],
                             difference_a + (difference_b - transfer) == total - invoice)
    assert witness.eval(transfer).as_long() > 0


def test_mechanical_signed_clearing_and_reversal():
    report, source, pending, permanent, clear = z.Ints('report source pending permanent clear')
    premises = [clear > 0, clear <= z.Abs(pending)]
    signed = z.If(pending < 0, -clear, clear)
    remaining = pending - signed
    raw = report - source
    unexplained = raw - pending - permanent
    after = raw - remaining - permanent
    prove(premises, z.And(z.Abs(remaining) == z.Abs(pending) - clear,
                          after - unexplained == signed, after + remaining + permanent == raw,
                          remaining + signed == pending, after - signed == unexplained))
    witness = counterexample(premises, z.Abs(pending - clear) == z.Abs(pending) - clear)
    assert witness.eval(pending).as_long() < 0


def test_valid_calendar_year_equals_union_of_months():
    year, month, day, requested = z.Ints('year month day requested')

    def days_in_month(y, m):
        leap = z.And(y % 4 == 0, z.Or(y % 100 != 0, y % 400 == 0))
        return z.If(m == 2, z.If(leap, 29, 28), z.If(z.Or(*[m == i for i in (4, 6, 9, 11)]), 30, 31))

    encoded = year * 10000 + month * 100 + day
    premises = [year >= 1, year <= 9999, month >= 1, month <= 12, day >= 1, day <= days_in_month(year, month)]
    start = requested * 10000
    annual = z.And(encoded >= start + 101, encoded <= start + 1231)
    monthly = [z.And(encoded >= start + m * 100 + 1,
                     encoded <= start + m * 100 + days_in_month(requested, m)) for m in range(1, 13)]
    prove(premises, annual == z.Or(*monthly))
    monthly[1] = z.And(encoded >= start + 201, encoded <= start + 228)
    witness = counterexample(premises, annual == z.Or(*monthly))
    assert (witness.eval(month).as_long(), witness.eval(day).as_long()) == (2, 29)


def test_equipment_transfer_preserves_ledger_quantity():
    origin, destination, other_owner, qty, other_qty = z.Ints('origin destination other_owner qty other_qty')
    projects = range(3)
    premises = [origin >= 0, origin < 3, destination >= 0, destination < 3, origin != destination,
                other_owner >= 0, other_owner < 3, qty > 0, other_qty >= 0]

    def by_project(owner, p):
        return z.If(owner == p, qty, 0) + z.If(other_owner == p, other_qty, 0)

    before = [by_project(origin, p) for p in projects]
    after = [by_project(destination, p) for p in projects]
    prove(premises, z.And(z.Sum(after) == z.Sum(before),
                          by_project(destination, origin) == by_project(origin, origin) - qty,
                          by_project(destination, destination) == by_project(origin, destination) + qty))
    duplicated = [stock + z.If(destination == p, qty, 0) for p, stock in enumerate(before)]
    witness = counterexample(premises, z.Sum(duplicated) == z.Sum(before))
    assert witness.eval(qty).as_long() > 0


def test_history_undo_redo_restores_state_and_respects_version():
    before, after, live, version, expected = z.Ints('before after live version expected')
    applied = z.Bool('applied')

    def replay(value, is_applied, undo, matches_version):
        source, target = (after, before) if undo else (before, after)
        allowed = z.And(is_applied == undo, value == source, matches_version)
        return z.If(allowed, target, value), z.If(allowed, z.BoolVal(not undo), is_applied)

    same_version = version == expected
    for undo, start in ((True, after), (False, before)):
        changed, state = replay(live, applied, undo, same_version)
        restored, final_state = replay(changed, state, not undo, same_version)
        prove([applied == undo, live == start, same_version],
              z.And(changed == (before if undo else after), state != applied, restored == live, final_state == applied))
        prove([z.Not(same_version)], z.And(changed == live, state == applied))
    witness = counterexample([before != after, live == after, applied, version != expected],
                             replay(live, applied, True, True)[0] == live)
    assert witness.eval(version != expected)


def test_history_barrier_and_window_eviction():
    """The window counts applied and undone operations for one actor. IDs may have gaps."""
    ids = z.IntVector('op', UNDO_STEPS + 1)
    barrier = z.Int('latest_barrier')
    applied = z.BoolVector('applied', len(ids))
    premises = [ids[0] > 0, barrier >= 0, *[a < b for a, b in zip(ids[:-1], ids[1:], strict=True)]]

    def top(undo, *, keep_evicted=False, check_barrier=True):
        pairs = list(zip(ids, applied, strict=True))
        candidates = pairs if keep_evicted else pairs[1:]
        selected = z.IntVal(0)
        for op, state in candidates if undo else reversed(candidates):
            eligible = z.And(state == undo, op > barrier if check_barrier else True)
            selected = z.If(eligible, op, selected)
        return selected

    for undo in (True, False):
        selected = top(undo)
        eligible = [z.And(state == undo, op > barrier) for op, state in zip(ids[1:], applied[1:], strict=True)]
        prove(premises, z.And((selected != 0) == z.Or(*eligible),
                              z.Or(selected == 0, z.And(selected > barrier, selected > ids[0])),
                              *[z.Implies(ok, selected >= op if undo else selected <= op)
                                for op, ok in zip(ids[1:], eligible, strict=True)]))
    witness = counterexample([*premises, barrier >= ids[-1]], top(True, check_barrier=False) == 0)
    assert witness.eval(top(True, check_barrier=False)).as_long() > 0
    witness = counterexample([*premises, barrier == 0, applied[0], *[z.Not(x) for x in applied[1:]]],
                             top(True, keep_evicted=True) == 0)
    assert witness.eval(top(True, keep_evicted=True)) == witness.eval(ids[0])
