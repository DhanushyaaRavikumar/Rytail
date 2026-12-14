"""Currency-aware money formatting.

The currency comes from the "Unit" field of Cost Explorer responses and is stored on every
cost row. The dashboard / e-mails call set_currency() with the stored value, so nothing
assumes US dollars.
"""
from __future__ import annotations

import math

SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CNY": "¥", "INR": "₹", "AUD": "A$", "CAD": "C$",
           "NZD": "NZ$", "SGD": "S$", "HKD": "HK$", "BRL": "R$", "KRW": "₩", "CHF": "CHF ", "SEK": "SEK ",
           "NOK": "NOK ", "DKK": "DKK ", "ZAR": "R "}
DEFAULT_CURRENCY = "USD"
_state = {"code": DEFAULT_CURRENCY}


def set_currency(code: str | None) -> str:
    _state["code"] = (code or DEFAULT_CURRENCY).strip().upper() or DEFAULT_CURRENCY
    return _state["code"]


def currency() -> str:
    return _state["code"]


def symbol(code: str | None = None) -> str:
    c = (code or _state["code"]).upper()
    return SYMBOLS.get(c, f"{c} ")


def fmt(v, d: int = 2, code: str | None = None) -> str:
    """Format an amount, e.g. 1234.5 -> '$1,234.50'. None/NaN -> '–'."""
    if v is None:
        return "–"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "–"
    if math.isnan(f):
        return "–"
    sign = "-" if f < 0 else ""
    return f"{sign}{symbol(code)}{abs(f):,.{d}f}"
