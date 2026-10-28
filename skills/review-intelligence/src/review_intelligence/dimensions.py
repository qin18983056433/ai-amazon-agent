from __future__ import annotations

DIMENSIONS: dict[str, tuple[str, str, str]] = {
    "P01": ("persona", "购买角色", "Purchase role"),
    "P02": ("persona", "实际使用者", "Actual user"),
    "P03": ("persona", "专业程度", "Expertise level"),
    "S01": ("scenario", "使用对象", "Usage object"),
    "S02": ("scenario", "使用地点", "Usage location"),
    "S03": ("scenario", "使用任务", "Usage task"),
    "S04": ("scenario", "使用时刻", "Usage occasion"),
    "N01": ("pain_point", "质量失效", "Quality failure"),
    "N02": ("pain_point", "安装或操作困难", "Installation or operation difficulty"),
    "N03": ("pain_point", "规格或适配不符", "Specification or fit mismatch"),
    "V01": ("selling_point", "性能效果", "Performance outcome"),
    "V02": ("selling_point", "易用性", "Ease of use"),
    "V03": ("selling_point", "性价比", "Value for money"),
    "U01": ("unmet_need", "功能改进", "Feature improvement"),
    "U02": ("unmet_need", "规格扩展", "Specification expansion"),
    "U03": ("unmet_need", "配件或套装完善", "Accessory or bundle improvement"),
}

NON_PRODUCT_FACTORS = {
    "packaging": "包装",
    "logistics": "物流",
    "customer_service": "客服与售后",
}

DIMENSION_CODES = tuple(DIMENSIONS)


def dimension_name(code: str) -> str:
    return DIMENSIONS.get(code, ("", "", ""))[1]


def validate_dimension(item_type: str, code: str, non_product_factor: str = "") -> None:
    if code == "NON_PRODUCT":
        if non_product_factor not in NON_PRODUCT_FACTORS:
            raise ValueError("NON_PRODUCT requires packaging, logistics or customer_service")
        return
    definition = DIMENSIONS.get(code)
    if not definition:
        raise ValueError(f"unsupported dimension code: {code}")
    if definition[0] != item_type:
        raise ValueError(f"dimension code {code} is incompatible with VOC type {item_type}")
