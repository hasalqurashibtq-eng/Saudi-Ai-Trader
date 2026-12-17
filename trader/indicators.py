"""مؤشرات فنية بسيطة بدون مكتبات خارجية.

كل دالة تُرجع قائمة بنفس طول المدخلات، والقيم غير المتاحة بعد = None.
لا تستخدم أي دالة بيانات من المستقبل: القيمة عند i تعتمد على 0..i فقط.
"""
from __future__ import annotations

from typing import List, Optional, Sequence


def ema(values: Sequence[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    k = 2.0 / (period + 1)
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def sma(values: Sequence[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    if period <= 0:
        return out
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= period:
            s -= values[i - period]
        if i >= period - 1:
            out[i] = s / period
    return out


def rsi(closes: Sequence[float], period: int = 14) -> List[Optional[float]]:
    """RSI بطريقة Wilder."""
    out: List[Optional[float]] = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    avg_g, avg_l = gains / period, losses / period

    def val(g: float, l: float) -> float:
        if l == 0:
            return 100.0 if g > 0 else 50.0
        return 100.0 - 100.0 / (1 + g / l)

    out[period] = val(avg_g, avg_l)
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0.0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0.0)) / period
        out[i] = val(avg_g, avg_l)
    return out


def session_vwap(bars) -> List[Optional[float]]:
    """VWAP يبدأ من جديد في كل جلسة (حسب التاريخ المحلي للشمعة)."""
    out: List[Optional[float]] = [None] * len(bars)
    day = None
    pv = vol = 0.0
    for i, b in enumerate(bars):
        if b.day != day:
            day, pv, vol = b.day, 0.0, 0.0
        typical = (b.high + b.low + b.close) / 3.0
        pv += typical * b.volume
        vol += b.volume
        out[i] = pv / vol if vol > 0 else typical
    return out
