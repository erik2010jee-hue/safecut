"""Export inventory snapshots in different formats."""

from __future__ import annotations

import json
import sys

from inventory.utils import format_price


def export(service, fmt: str) -> str:
    """Render *service*'s items as *fmt* (``"csv"`` or ``"json"``)."""
    handler = getattr(sys.modules[__name__], f"_export_{fmt}", None)
    if handler is None:
        raise ValueError(f"unsupported format: {fmt!r}")
    return handler(service.items())


def _export_csv(items) -> str:
    lines = ["sku,name,price,quantity"]
    for item in items:
        lines.append(f"{item.sku},{item.name},{format_price(item.price_cents)},{item.quantity}")
    return "\n".join(lines)


def _export_json(items) -> str:
    return json.dumps(
        [
            {
                "sku": item.sku,
                "name": item.name,
                "price": format_price(item.price_cents),
                "quantity": item.quantity,
            }
            for item in items
        ],
        indent=2,
    )
