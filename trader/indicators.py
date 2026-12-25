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


def atr(bars, period: int = 14) -> List[Optional[float]]:
    """متوسط المدى الحقيقي (ATR) بطريقة Wilder: يقيس حجم الحركة المعتاد للشمعة الواحدة."""
    out: List[Optional[float]] = [None] * len(bars)
    if len(bars) <= period:
        return out
    trs = [bars[0].high - bars[0].low]
    for i in range(1, len(bars)):
        pc = bars[i - 1].close
        trs.append(max(bars[i].high - bars[i].low, abs(bars[i].high - pc), abs(bars[i].low - pc)))
    a = sum(trs[1:period + 1]) / period
    out[period] = a
    for i in range(period + 1, len(bars)):
        a = (a * (period - 1) + trs[i]) / period
        out[i] = a
    return out


def macd(closes: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9):
    """MACD = EMA سريع − EMA بطيء، وخط الإشارة EMA للـ MACD، والهستوجرام = الفرق بينهما."""
    n = len(closes)
    ef, es = ema(closes, fast), ema(closes, slow)
    line: List[Optional[float]] = [None] * n
    for i in range(n):
        if ef[i] is not None and es[i] is not None:
            line[i] = ef[i] - es[i]
    first = next((i for i, v in enumerate(line) if v is not None), None)
    sig: List[Optional[float]] = [None] * n
    hist: List[Optional[float]] = [None] * n
    if first is not None:
        s = ema([v for v in line[first:]], signal)
        for k, v in enumerate(s):
            sig[first + k] = v
            if v is not None:
                hist[first + k] = line[first + k] - v
    return line, sig, hist
