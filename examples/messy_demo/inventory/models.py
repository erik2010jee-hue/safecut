"""Domain model for the inventory demo."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    sku: str
    name: str
    price_cents: int
    quantity: int = 0

    @property
    def subtotal_cents(self) -> int:
        return self.price_cents * self.quantity
