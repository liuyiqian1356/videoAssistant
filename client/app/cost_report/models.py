from __future__ import annotations

import dataclasses


@dataclasses.dataclass
class CostEntry:
    id: str
    date: str  # "YYYY-MM-DD"
    category: str  # e.g. "AI 调用" / "OCR" / "素材" / 自定义
    description: str
    amount: float  # positive number
    currency: str = "CNY"
