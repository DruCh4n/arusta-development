"""The one place where tax is calculated. Money is integer Rupiah; rounding is half-up to whole Rupiah.

Modes (per company):
  none       no tax line
  exclusive  prices are before tax: tax = subtotal × rate, total = subtotal + tax
  inclusive  prices already include tax: tax = total − total ÷ (1 + rate), total = subtotal
"""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

MODES = ("none", "exclusive", "inclusive")


@dataclass(frozen=True)
class TaxResult:
    subtotal: int   # what the lines add up to (after discounts)
    tax: int
    total: int      # what the customer pays


def _round(d: Decimal) -> int:
    return int(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def compute(subtotal: int, mode: str, rate: Decimal | float | int | str) -> TaxResult:
    if not isinstance(subtotal, int):
        raise TypeError("subtotal must be integer Rupiah")
    r = Decimal(str(rate))
    if mode not in MODES:
        raise ValueError(f"unknown tax mode {mode!r}")
    if mode == "none" or r <= 0 or subtotal == 0:
        return TaxResult(subtotal, 0, subtotal)
    if mode == "exclusive":
        tax = _round(Decimal(subtotal) * r / 100)
        return TaxResult(subtotal, tax, subtotal + tax)
    net = _round(Decimal(subtotal) / (1 + r / 100))
    return TaxResult(subtotal, subtotal - net, subtotal)


def label(name: str, rate: Decimal | float | int | str) -> str:
    """'PB1 10%' style label."""
    r = Decimal(str(rate)).normalize()
    pct = f"{r:f}".rstrip("0").rstrip(".") if "." in f"{r:f}" else f"{r:f}"
    return f"{(name or 'Pajak').strip()} {pct}%"
