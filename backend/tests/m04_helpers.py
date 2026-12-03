"""按模型类型提供测试数据的只读会话桩。"""

from __future__ import annotations

from collections import namedtuple


class _Result:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def scalars(self) -> "_Result":
        return self

    def __iter__(self):
        return iter(self._rows)

    def all(self) -> list:
        return list(self._rows)

    def first(self):
        """真 `Session.execute(...).scalars().first()` 的等价物（桩也要有，否则调用方会炸）。"""
        return self._rows[0] if self._rows else None


class FakeSession:
    """按**模型类型**分发的最小会话桩（只实现 `service` / `repository` 用到的那点 API）。"""

    def __init__(self, by_model: dict) -> None:
        self.by_model = dict(by_model)

    def execute(self, stmt):  # noqa: ANN001
        entity = stmt.column_descriptions[0]["entity"]
        rows = self.by_model.get(entity, [])
        columns = stmt.column_descriptions
        if len(columns) > 1:
            # 只模拟单模型的字段投影；where/join 的正确性由真实测试库用例保护。
            assert all(c['entity'] is entity for c in columns) or not rows
            names = [c['name'] for c in columns]
            projected = namedtuple('ProjectedRow', names)
            rows = [projected(*(getattr(row, name) for name in names)) for row in rows]
        return _Result(rows)

    def get(self, model, ident, **kwargs):  # noqa: ANN001
        for row in self.by_model.get(model, []):
            if getattr(row, "id", None) == ident:
                return row
        return None
