"""特殊费用路由汇总。"""

from __future__ import annotations

from fastapi import APIRouter

# ⭐ 前端壳的 **JSON API**（原型直接接数据，`D18`）—— 独立路由件，由本文件汇总（`main.py` 不用改）
from app.mod09_fee.api import router as api_router

router = APIRouter(tags=["mod09"])
router.include_router(api_router)


__all__ = ["router"]
