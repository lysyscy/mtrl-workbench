"""材料属性与 5 大材料类别目录（纯配置与纯映射，不依赖任何业务包）。"""

from __future__ import annotations

MATERIAL_PROPERTIES: tuple[str, ...] = ("主材", "辅材", "工具", "劳保", "周转材料", "临时设施")
PROPERTY_TO_CATEGORY: dict[str, str] = {
    "主材": "主辅材",
    "辅材": "主辅材",
    "工具": "工具",
    "劳保": "劳保",
    "周转材料": "周转材料",
    "临时设施": "临时设施",
    "周转物资": "周转材料",
}
CATEGORIES: tuple[str, ...] = ("主辅材", "工具", "劳保", "周转材料", "临时设施")


def to_category(material_property: str | None) -> str | None:
    """物料性质 → 5 类别之一；认不出的取值返回 `None`。"""
    return PROPERTY_TO_CATEGORY.get(str(material_property or "").strip())


__all__ = ["CATEGORIES", "MATERIAL_PROPERTIES", "PROPERTY_TO_CATEGORY", "to_category"]
