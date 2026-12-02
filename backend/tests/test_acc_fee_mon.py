"""费用年度表的取数、金额校验和费用项写入。"""
from datetime import date
from decimal import Decimal

from app.mod08_inv.models import InvDetail
from app.mod09_fee import domain as D
from app.mod09_fee import service as S
from app.mod09_fee.models import FeeManualItem
from tests.m09_helpers import WH_A, WH_B, YM_NOW, YM_OTHER, session


def test_费用导出的默认核算年月为上月():
    assert D.default_ym(date(2026, 9, 15)) == "2026-08"
    assert D.default_ym(date(2026, 1, 5)) == "2025-12"


def test_自动项及手填合计按项目和核算月独立取数():
    s = session()
    year = YM_NOW[:4]
    month = int(YM_NOW[-2:]) - 1
    data = S.build_year_data(s, year=year, project=WH_A)
    auto = next(r for r in data['rows'] if r['item'] == D.AUTO_NAME)
    assert auto['months'][month] == Decimal('1000.00')
    assert [r['item'] for r in data['rows'] if r['manual']] == ['油卡使用', '运费']
    expected_auto = sum(r.amount for r in s.by_model[InvDetail]
                        if r.ym == YM_NOW and r.warehouse_name == WH_A
                        and r.cbs_name == 'CBS-安文费' and r.direction == '出库')
    expected_manual = sum(r.amount for r in s.by_model[FeeManualItem]
                          if r.ym == YM_NOW and r.project_id == 11)
    assert data['months'][month] == expected_auto + expected_manual == Decimal('1300.00')
    other = S.build_year_data(s, year=year, project=WH_B)
    assert other['months'][month] == Decimal('2000.00')
    assert not any(r['manual'] for r in other['rows'])
    assert S.build_year_data(s, year=year, project='')['project'] == WH_A
    assert [p.key for p in S.candidates(s)] == [WH_A, WH_B]


def test_同一费用项的月值独立且同一格重复保存不新增记录():
    s = session()
    year = YM_NOW[:4]
    month = int(YM_NOW[-2:]) - 1
    other_month = int(YM_OTHER[-2:]) - 1
    before = S.build_year_data(s, year=year, project=WH_A)
    result = S.create_item(s, project_key=WH_B, name='试验费用')
    assert result['kind'] == 'ok'
    item = result['row_id']

    def save(action, **values):
        return S.item_action(s, project_key=WH_B, item_id=item, action=action, **values)

    assert save('rename', value='改名后')['kind'] == 'ok'
    first = save('amount', ym=YM_NOW, value='123.45')
    assert first['kind'] == 'ok'
    assert save('amount', ym=YM_NOW, value='123.45')['row_id'] == first['row_id']
    data = S.build_year_data(s, year=year, project=WH_B)
    row = next(r for r in data['rows'] if r.get('item_id') == item)
    assert row['item'] == '改名后' and row['months'][month] == Decimal('123.45')
    assert row['months'][other_month] is None
    assert data['months'][month] == Decimal('2123.45')
    assert S.item_action(s, project_key=WH_A, item_id=item, action='delete')['kind'] == 'err'
    assert save('delete')['kind'] == 'ok'
    assert save('delete')['kind'] == 'err'
    after = S.build_year_data(s, year=year, project=WH_B)
    assert not any(r.get('item_id') == item for r in after['rows'])
    assert after['months'][month] == Decimal('2000.00')
    assert S.build_year_data(s, year=year, project=WH_A) == before


def test_费用未录留空且非法金额不覆盖已存值():
    s = session()
    year = YM_NOW[:4]
    data = S.build_year_data(s, year=year, project=WH_A)
    row = next(r for r in data['rows'] if r['item'] == '油卡使用')
    month = int(YM_NOW[-2:]) - 1
    other = int(YM_OTHER[-2:]) - 1
    assert row['months'][other] is None and data['months'][other] == Decimal('3000.00')

    def save(value):
        return S.item_action(s, project_key=WH_A, item_id=row['item_id'],
                             action='amount', ym=YM_NOW, value=value)

    result = save('oops')
    assert result['kind'] == 'err' and D.MSG_BAD_AMOUNT in result['message']
    for value, expected in [('0', Decimal('0')), ('-500.25', Decimal('-500.25'))]:
        current = next(r for r in S.build_year_data(s, year=year, project=WH_A)['rows']
                       if r.get('item_id') == row['item_id'])
        assert current['months'][month] == row['months'][month]
        assert save(value)['kind'] == 'ok'
        row['months'][month] = expected
    data = S.build_year_data(s, year=year, project=WH_A)
    assert next(r for r in data['rows'] if r['item'] == '油卡使用')['months'][month] == Decimal('-500.25')
