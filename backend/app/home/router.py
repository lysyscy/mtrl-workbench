"""默认首页跳转。"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import RedirectResponse

router = APIRouter(tags=["home"])


@router.get("/", include_in_schema=False)
def home_page() -> RedirectResponse:
    """默认落地页 = 看板 ⇒ 看板在壳里，跳到壳（`/app` 的初始视图就是 `home`）。

    ⚠️ **用 302、不用 301**：301 会被浏览器**长期缓存** ⇒ 将来这里若换回别的东西，
       老浏览器不会再来问（"改了不生效"的经典坑）。
    """
    return RedirectResponse(url="/app", status_code=302)


__all__ = ["router"]
