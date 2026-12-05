"""Unit conversion between millimetres, inches and pixels."""

from __future__ import annotations

MM_PER_INCH = 25.4


def mm_to_px(mm: float, dpi: float) -> int:
    """Convert a length in mm to whole pixels at the given resolution."""
    return round(mm / MM_PER_INCH * dpi)


def mm_to_px_f(mm: float, dpi: float) -> float:
    """Convert a length in mm to (fractional) pixels."""
    return mm / MM_PER_INCH * dpi


def px_to_mm(px: float, dpi: float) -> float:
    """Convert a pixel length to mm at the given resolution."""
    return px * MM_PER_INCH / dpi


def effective_dpi(pixels: float, length_mm: float) -> float:
    """Resolution obtained when `pixels` are printed over `length_mm`."""
    if length_mm <= 0:
        return float("inf")
    return pixels / (length_mm / MM_PER_INCH)
