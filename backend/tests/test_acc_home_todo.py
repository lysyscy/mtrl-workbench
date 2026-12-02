"""看板的 React 入口。"""

from __future__ import annotations

from pathlib import Path


def test_旧看板渲染层不得复活():
    """⛔ 旧的服务端渲染看板（`render_home`，已于 2026-09-21 删除）不许长回来。

    ⚠️ 这不是"多此一举"：本页曾经**整块存在过**（`home/view.py` 68 行），
       而壳接管之后它若再出现，就会出现"两个看板、数还不一样"。
       `T8` 那张 `CANCELLED` 表也登记了同一个名字（每次跑批都会端到面前）。
    """
    home_dir = Path(__file__).resolve().parents[1] / "app" / "home"
    assert not (home_dir / "view.py").exists(), "旧看板渲染页 `view.py` 又回来了"
    assert not (home_dir / "domain.py").exists(), "旧看板的 8 项口径出口 `domain.py` 又回来了"
