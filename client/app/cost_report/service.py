from __future__ import annotations

import dataclasses
import uuid

from . import store
from .models import CostEntry


def add_entry(date: str, category: str, description: str, amount: float, currency: str = "CNY") -> CostEntry:
    entries = store.load_all()
    entry = CostEntry(
        id=uuid.uuid4().hex[:12],
        date=date,
        category=category,
        description=description,
        amount=amount,
        currency=currency,
    )
    entries.append(dataclasses.asdict(entry))
    store.save_all(entries)
    return entry


def list_entries() -> list[CostEntry]:
    return [CostEntry(**e) for e in store.load_all()]


def delete_entry(entry_id: str) -> None:
    entries = [e for e in store.load_all() if e.get("id") != entry_id]
    store.save_all(entries)


def totals_by_category(entries: list[CostEntry]) -> dict:
    totals: dict = {}
    for e in entries:
        totals[e.category] = totals.get(e.category, 0.0) + e.amount
    return totals


def grand_total(entries: list[CostEntry]) -> float:
    return sum(e.amount for e in entries)
