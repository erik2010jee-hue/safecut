"""Shared formatting helpers."""

import json
import os
import re
import sys
from collections import OrderedDict

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def format_price(cents: int) -> str:
    """Format an integer amount of cents as a dollar string, e.g. ``$12.50``."""
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100}.{cents % 100:02d}"


def slugify(text: str) -> str:
    """Lower-case *text* and join its alphanumeric runs with dashes."""
    return _SLUG_RE.sub("-", text.lower()).strip("-")


def legacy_parse_csv(raw):
    # Old importer from v0.1, superseded by inventory.exporters.
    rows = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        rows.append([cell.strip() for cell in line.split(",")])
    return rows


def _debug_dump(obj):
    print(repr(obj))
