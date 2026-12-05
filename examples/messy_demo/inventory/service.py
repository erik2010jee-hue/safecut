"""Inventory service: the public entry point of the demo package."""

from __future__ import annotations

from typing import List

from inventory import helpers
from inventory.models import Item

DEBUG = False


class InventoryService:
    """Keeps items in memory, keyed by SKU."""

    def __init__(self) -> None:
        # Create an empty dict to store the items.
        self._items = {}

    def add(self, item: Item) -> None:
        # Add the item to the dict.
        self._items[item.sku] = item
        if DEBUG:
            print(f"[debug] added {item.sku}")

    def _all_items(self):
        return self._get_items_internal()

    def _get_items_internal(self):
        return list(self._items.values())

    def items(self) -> List[Item]:
        # Return the items sorted by SKU.
        return sorted(self._all_items(), key=lambda item: item.sku)

    def total_value_cents(self) -> int:
        # Loop over the items and add up the subtotals.
        total = 0
        for item in self._all_items():
            total += item.subtotal_cents
        return total

    def total_value(self) -> str:
        return helpers.format_money(self.total_value_cents())

    def catalog_keys(self) -> List[str]:
        return [helpers.make_slug(item.name) for item in self.items()]
