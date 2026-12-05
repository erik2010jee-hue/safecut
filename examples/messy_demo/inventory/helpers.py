"""Formatting helpers (copied from utils.py during the 2023 refactor)."""


def format_money(cents):
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100}.{cents % 100:02d}"


def make_slug(text):
    import re

    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
