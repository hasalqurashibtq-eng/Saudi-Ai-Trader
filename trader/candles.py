"""كشف أنماط الشموع اليابانية.

كل دالة تفحص الشمعة رقم i (ومعها شموع سابقة فقط) وتُرجع True/False.
"""
from __future__ import annotations

from typing import Dict, List, Sequence

from .models import Bar


def _body(b: Bar) -> float:
    return abs(b.close - b.open)


def _range(b: Bar) -> float:
    return max(b.high - b.low, 1e-9)


def _upper(b: Bar) -> float:
    return b.high - max(b.open, b.close)


def _lower(b: Bar) -> float:
    return min(b.open, b.close) - b.low


def bullish(b: Bar) -> bool:
    return b.close > b.open


def bearish(b: Bar) -> bool:
    return b.close < b.open


def doji(b: Bar) -> bool:
    return _body(b) <= 0.1 * _range(b)


def hammer(bars: Sequence[Bar], i: int) -> bool:
    """مطرقة: ذيل سفلي طويل (≥ ضعفي الجسم)، ذيل علوي قصير، بعد هبوط قصير."""
    if i < 3:
        return False
    b = bars[i]
    body = max(_body(b), 0.05 * _range(b))
    after_drop = bars[i - 3].close > b.close or bars[i - 1].close < bars[i - 3].close
    return _lower(b) >= 2 * body and _upper(b) <= 0.6 * body + 0.1 * _range(b) and after_drop


def bullish_engulfing(bars: Sequence[Bar], i: int) -> bool:
    """ابتلاع شرائي: شمعة صاعدة يحتوي جسمها جسم الشمعة الهابطة السابقة."""
    if i < 1:
        return False
    p, c = bars[i - 1], bars[i]
    return bearish(p) and bullish(c) and c.close >= p.open and c.open <= p.close and _body(c) > _body(p)


def piercing_line(bars: Sequence[Bar], i: int) -> bool:
    """الخط الثاقب: هابطة ثم صاعدة تفتح تحت إغلاقها وتغلق فوق منتصف جسمها."""
    if i < 1:
        return False
    p, c = bars[i - 1], bars[i]
    mid = (p.open + p.close) / 2
    return bearish(p) and bullish(c) and c.open <= p.close and mid < c.close < p.open


def morning_star(bars: Sequence[Bar], i: int) -> bool:
    """نجمة الصباح: هابطة كبيرة، شمعة صغيرة، ثم صاعدة تغلق فوق منتصف الأولى."""
    if i < 2:
        return False
    a, b, c = bars[i - 2], bars[i - 1], bars[i]
    return (bearish(a) and _body(a) > 0.5 * _range(a) and _body(b) < 0.5 * _body(a)
            and bullish(c) and c.close > (a.open + a.close) / 2)


def bearish_engulfing(bars: Sequence[Bar], i: int) -> bool:
    if i < 1:
        return False
    p, c = bars[i - 1], bars[i]
    return bullish(p) and bearish(c) and c.open >= p.close and c.close <= p.open and _body(c) > _body(p)


def shooting_star(bars: Sequence[Bar], i: int) -> bool:
    """الشهاب: ذيل علوي طويل بعد صعود."""
    if i < 3:
        return False
    b = bars[i]
    body = max(_body(b), 0.05 * _range(b))
    after_rise = bars[i - 3].close < b.close
    return _upper(b) >= 2 * body and _lower(b) <= 0.6 * body + 0.1 * _range(b) and after_rise


BULLISH_PATTERNS = {
    "bullish_engulfing": ("ابتلاع شرائي", bullish_engulfing),
    "hammer": ("مطرقة", hammer),
    "piercing_line": ("الخط الثاقب", piercing_line),
    "morning_star": ("نجمة الصباح", morning_star),
}

BEARISH_PATTERNS = {
    "bearish_engulfing": ("ابتلاع بيعي", bearish_engulfing),
    "shooting_star": ("الشهاب", shooting_star),
}


def detect(bars: Sequence[Bar], i: int, which: Dict = None) -> List[str]:
    """أسماء الأنماط (بالعربية) المكتشفة عند الشمعة i."""
    pats = which if which is not None else {**BULLISH_PATTERNS, **BEARISH_PATTERNS}
    return [name_ar for key, (name_ar, fn) in pats.items() if fn(bars, i)]
