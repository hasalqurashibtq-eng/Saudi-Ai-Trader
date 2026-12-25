"""الاستراتيجية ومحرك التداول الورقي المشترك بين الاختبار التاريخي والتشغيل المباشر.

الاستراتيجية (شراء فقط، تداول يومي):
  شروط الدخول تُفحص عند إغلاق الشمعة i، والتنفيذ الورقي عند افتتاح الشمعة i+1 من نفس اليوم:
    1) نمط شموع شرائي: ابتلاع شرائي أو مطرقة أو خط ثاقب أو نجمة الصباح.
    2) اتجاه صاعد: المتوسط الأسي 20 فوق المتوسط الأسي 50.
    3) الإغلاق فوق VWAP الجلسة.
    4) RSI(14) بين 45 و 70.
    5) حجم الشمعة ≥ متوسط حجم آخر 20 شمعة × المعامل.
    6) خارج أول شمعة في الجلسة، وقبل آخر وقت للدخول (14:30 افتراضيًا).
  الخروج (أول شرط يتحقق):
    - وقف الخسارة: 5% تحت سعر الدخول (يُنفذ عند الافتتاح إذا فتحت الشمعة تحته = فجوة).
    - جني الربح: +1.5% افتراضيًا.
    - نمط شموع بيعي (ابتلاع بيعي أو شهاب) أو إغلاق تحت المتوسط الأسي 20.
    - انتهاء مدة الاحتفاظ القصوى (30 دقيقة افتراضيًا).
    - نهاية الجلسة: لا مراكز مفتوحة بين يوم وآخر.
  حجم المركز: المخاطرة = 1% من قيمة المحفظة شاملة العمولة والانزلاق عند الوقف.
    مع وقف 5% يعني ذلك أن قيمة المركز ≈ 18–20% من المحفظة (≈ 185 ريال من 1000).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Sequence

from . import candles
from .indicators import ema, rsi, session_vwap, sma
from .models import Bar, fmt_time


def _hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


@dataclass
class Params:
    timeframe_min: int = 5
    initial_capital: float = 1000.0
    risk_per_trade_pct: float = 1.0
    stop_loss_pct: float = 5.0
    take_profit_pct: float = 1.5
    max_hold_min: int = 30
    max_positions: int = 3
    ema_fast: int = 20
    ema_slow: int = 50
    rsi_period: int = 14
    rsi_min: float = 45.0
    rsi_max: float = 70.0
    volume_period: int = 20
    volume_mult: float = 1.0
    exit_on_bearish_pattern: bool = True
    exit_below_ema: bool = True
    session_start: str = "10:00"
    last_entry: str = "14:30"
    session_end: str = "15:00"
    commission_pct: float = 0.155   # تقدير لعمولة الوسيط لكل جهة — عدّلها حسب وسيطك
    vat_pct: float = 15.0            # ضريبة القيمة المضافة على العمولة
    slippage_pct: float = 0.05

    @classmethod
    def from_dict(cls, d: dict) -> "Params":
        names = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in (d or {}).items() if k in names})

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def cost_rate(self) -> float:
        """تكلفة جهة واحدة كنسبة: عمولة + ضريبة على العمولة."""
        return self.commission_pct / 100 * (1 + self.vat_pct / 100)

    def validate(self) -> List[str]:
        errs = []
        if self.timeframe_min not in (5, 15, 30):
            errs.append("الإطار الزمني يجب أن يكون 5 أو 15 أو 30 دقيقة")
        if not (0 < self.stop_loss_pct < 50):
            errs.append("نسبة وقف الخسارة غير صحيحة")
        if not (0 < self.risk_per_trade_pct <= 5):
            errs.append("نسبة المخاطرة لكل صفقة يجب أن تكون بين 0 و 5%")
        if self.initial_capital <= 0:
            errs.append("رأس المال يجب أن يكون أكبر من صفر")
        if self.max_hold_min < self.timeframe_min:
            errs.append("مدة الاحتفاظ القصوى أقل من شمعة واحدة")
        return errs


class Indicators:
    """مؤشرات محسوبة مسبقًا لقائمة شموع سهم واحد."""

    def __init__(self, bars: Sequence[Bar], p: Params):
        closes = [b.close for b in bars]
        self.ema_fast = ema(closes, p.ema_fast)
        self.ema_slow = ema(closes, p.ema_slow)
        self.rsi = rsi(closes, p.rsi_period)
        self.vwap = session_vwap(bars)
        self.vol_avg = sma([b.volume for b in bars], p.volume_period)


def entry_signal(bars: Sequence[Bar], ind: Indicators, i: int, p: Params) -> Optional[dict]:
    b = bars[i]
    m = b.minute_of_day
    if m < _hm(p.session_start) + p.timeframe_min:   # تجاهل أول شمعة في الجلسة
        return None
    if m + p.timeframe_min > _hm(p.last_entry):
        return None
    ef, es, r, vw, va = ind.ema_fast[i], ind.ema_slow[i], ind.rsi[i], ind.vwap[i], ind.vol_avg[i]
    if None in (ef, es, r, vw, va):
        return None
    pats = candles.detect(bars, i, candles.BULLISH_PATTERNS)
    if not pats:
        return None
    if not (ef > es and b.close > vw and p.rsi_min <= r <= p.rsi_max
            and va > 0 and b.volume >= va * p.volume_mult):
        return None
    return {
        "patterns": pats,
        "rsi": round(r, 1),
        "ema_fast": round(ef, 3),
        "ema_slow": round(es, 3),
        "vwap": round(vw, 3),
        "reason": "نمط " + " + ".join(pats) + f" | EMA{p.ema_fast}>EMA{p.ema_slow} | فوق VWAP | RSI {r:.0f} | حجم مرتفع",
    }


def position_size(equity: float, cash: float, entry: float, p: Params, stop: Optional[float] = None) -> int:
    """عدد الأسهم بحيث لا تتجاوز الخسارة عند الوقف (شاملة التكاليف) نسبة المخاطرة من المحفظة.

    stop: وقف مخصص (من خطة التحليل). بدونه يُستخدم وقف الإعدادات (5% افتراضيًا)."""
    if entry <= 0:
        return 0
    if stop is None or not (0 < stop < entry):
        stop = entry * (1 - p.stop_loss_pct / 100)
    slip = p.slippage_pct / 100
    loss_per_share = (entry - stop * (1 - slip)) + entry * p.cost_rate + stop * p.cost_rate
    risk_budget = equity * p.risk_per_trade_pct / 100
    qty = math.floor(risk_budget / loss_per_share)
    max_by_cash = math.floor(cash / (entry * (1 + p.cost_rate)))
    return max(0, min(qty, max_by_cash))


def plan_cap(equity: float, entry: float, p: Params) -> int:
    """مع وقف الخطة الأقرب من 5% قد تسمح قاعدة 1% بمركز كبير، فنحدّ قيمة المركز بنصيبه من المحفظة
    (المحفظة ÷ الحد الأقصى للمراكز) حتى لا تتركز المحفظة في سهم واحد."""
    if entry <= 0:
        return 0
    return max(0, math.floor(equity / max(1, p.max_positions) / (entry * (1 + p.cost_rate))))


@dataclass
class Position:
    symbol: str
    qty: int
    entry_price: float
    entry_ts: int
    stop: float
    target: float
    entry_cost: float
    reason: str
    last_price: float = 0.0
    plan: bool = False   # مركز من خطة التحليل: يخرج فقط بالوقف أو الهدف أو نهاية الجلسة

    def to_dict(self) -> dict:
        return asdict(self)


class Engine:
    """محفظة ورقية + منطق الاستراتيجية. تُغذّى شمعة مغلقة تلو الأخرى."""

    def __init__(self, p: Params, state: Optional[dict] = None):
        self.p = p
        self.cash = p.initial_capital
        self.positions: Dict[str, Position] = {}
        self.pending: Dict[str, dict] = {}
        self.trades: List[dict] = []
        self.events: List[dict] = []
        if state:
            self.cash = state.get("cash", self.cash)
            self.positions = {k: Position(**v) for k, v in state.get("positions", {}).items()}
            self.pending = state.get("pending", {})
            self.trades = state.get("trades", [])

    # ---------- حالة ----------
    def equity(self) -> float:
        return self.cash + sum(pos.qty * (pos.last_price or pos.entry_price) for pos in self.positions.values())

    def state(self) -> dict:
        return {
            "cash": self.cash,
            "positions": {k: v.to_dict() for k, v in self.positions.items()},
            "pending": self.pending,
            "trades": self.trades,
        }

    def _event(self, kind: str, symbol: str, ts: int, price: float, text: str, **extra):
        ev = {"type": kind, "symbol": symbol, "ts": ts, "time": fmt_time(ts), "price": round(price, 4), "text": text}
        ev.update(extra)
        self.events.append(ev)
        return ev

    # ---------- المعالجة ----------
    def on_bar(self, symbol: str, bars: Sequence[Bar], ind: Indicators, i: int) -> None:
        p = self.p
        b = bars[i]
        slip = p.slippage_pct / 100

        # 1) تنفيذ دخول معلّق عند افتتاح هذه الشمعة (من نفس يوم الإشارة فقط)
        pend = self.pending.pop(symbol, None)
        if pend and symbol not in self.positions:
            if pend["day"] != b.day:
                self._event("skip", symbol, b.ts, b.open, "أُلغيت الإشارة: انتهت الجلسة قبل التنفيذ")
            elif len(self.positions) >= p.max_positions:
                self._event("skip", symbol, b.ts, b.open, "أُلغيت الإشارة: الحد الأقصى للمراكز المفتوحة")
            else:
                entry = b.open * (1 + slip)
                qty = position_size(self.equity(), self.cash, entry, p)
                if qty < 1:
                    self._event("skip", symbol, b.ts, entry, "أُلغيت الإشارة: السيولة أو حد المخاطرة لا يسمح بسهم واحد")
                else:
                    cost = qty * entry * p.cost_rate
                    self.cash -= qty * entry + cost
                    pos = Position(symbol, qty, entry, b.ts,
                                   stop=round(entry * (1 - p.stop_loss_pct / 100), 4),
                                   target=round(entry * (1 + p.take_profit_pct / 100), 4),
                                   entry_cost=cost, reason=pend["reason"], last_price=b.open)
                    self.positions[symbol] = pos
                    risk_amt = qty * (entry - pos.stop)
                    self._event("entry", symbol, b.ts, entry,
                                f"دخول ورقي {symbol}: {qty} سهم بسعر {entry:.2f} | وقف {pos.stop:.2f} | هدف {pos.target:.2f}",
                                qty=qty, stop=pos.stop, target=pos.target, risk=round(risk_amt, 2))

        # 2) فحص الخروج للمركز المفتوح
        pos = self.positions.get(symbol)
        if pos:
            exit_price = None
            why = ""
            if Bar(pos.entry_ts, 0, 0, 0, 0, 0).day != b.day:
                exit_price, why = b.open, "إغلاق مركز بقي من جلسة سابقة (انقطعت البيانات)"
            elif b.open <= pos.stop:
                exit_price, why = b.open, "وقف الخسارة (فجوة سعرية تحت الوقف)"
            elif b.low <= pos.stop:
                exit_price, why = pos.stop, ("وقف الخطة" if pos.plan else f"وقف الخسارة {p.stop_loss_pct:g}%")
            elif b.open >= pos.target:
                exit_price, why = b.open, "جني الربح"
            elif b.high >= pos.target:
                exit_price, why = pos.target, "جني الربح"
            else:
                end_of_bar = b.ts + p.timeframe_min * 60
                session_over = b.minute_of_day + p.timeframe_min >= _hm(p.session_end) or (
                    i + 1 < len(bars) and bars[i + 1].day != b.day)
                if pos.plan:
                    if session_over:
                        exit_price, why = b.close, "نهاية الجلسة"
                elif p.exit_on_bearish_pattern and candles.detect(bars, i, candles.BEARISH_PATTERNS):
                    exit_price, why = b.close, "نمط بيعي: " + " + ".join(candles.detect(bars, i, candles.BEARISH_PATTERNS))
                elif p.exit_below_ema and ind.ema_fast[i] is not None and b.close < ind.ema_fast[i]:
                    exit_price, why = b.close, f"إغلاق تحت المتوسط {p.ema_fast}"
                elif end_of_bar - pos.entry_ts >= p.max_hold_min * 60:
                    exit_price, why = b.close, f"انتهاء مدة الاحتفاظ ({p.max_hold_min} دقيقة)"
                elif session_over:
                    exit_price, why = b.close, "نهاية الجلسة"
            if exit_price is not None:
                at_open = exit_price == b.open and ("فجوة" in why or "جلسة سابقة" in why or b.open >= pos.target)
                self._close(pos, exit_price * (1 - slip), b, why,
                            exit_ts=b.ts if at_open else b.ts + p.timeframe_min * 60)
            else:
                pos.last_price = b.close

        # 3) إشارة دخول جديدة عند إغلاق هذه الشمعة
        if symbol not in self.positions and symbol not in self.pending:
            sig = entry_signal(bars, ind, i, p)
            if sig:
                self.pending[symbol] = {"day": b.day, "ts": b.ts, "reason": sig["reason"]}
                self._event("signal", symbol, b.ts, b.close,
                            f"إشارة شراء {symbol} عند إغلاق {b.close:.2f}: {sig['reason']} — التنفيذ الورقي عند افتتاح الشمعة التالية",
                            detail=sig)

    # ---------- تداول ورقي يدوي (مثل live.html القديمة لكن مع قواعد المخاطرة) ----------
    def manual_buy(self, symbol: str, bar: Bar, qty: int = 0, stop: Optional[float] = None,
                   target: Optional[float] = None, ref: Optional[float] = None) -> dict:
        """شراء ورقي يدوي بسعر إغلاق آخر شمعة مغلقة. الكمية لا تتجاوز حد المخاطرة 1%.

        مع stop و target (خطة التحليل): الوقف لا يبعد أكثر من وقف الإعدادات، والمركز يخرج
        فقط عند الوقف أو الهدف أو نهاية الجلسة."""
        p = self.p
        if symbol in self.positions:
            raise ValueError("لديك مركز مفتوح في هذا السهم")
        if len(self.positions) >= p.max_positions:
            raise ValueError("وصلت للحد الأقصى للمراكز المفتوحة")
        entry = bar.close * (1 + p.slippage_pct / 100)
        plan = stop is not None and target is not None
        if plan:
            stop, target = float(stop), float(target)
            floor_stop = entry * (1 - p.stop_loss_pct / 100)
            if ref and stop < ref and abs(bar.close - ref) > 0.3 * (ref - stop):
                raise ValueError(f"تحرك السعر منذ التحليل (من {ref:.2f} إلى {bar.close:.2f}). أعد التحليل قبل الشراء")
            if not (stop < bar.close):
                raise ValueError("وقف الخطة يجب أن يكون تحت سعر الدخول")
            if not (target > entry):
                raise ValueError("هدف الخطة يجب أن يكون فوق سعر الدخول")
            stop = max(stop, floor_stop)
            stop = min(stop, entry * 0.9995)
        else:
            stop = entry * (1 - p.stop_loss_pct / 100)
            target = entry * (1 + p.take_profit_pct / 100)
        cap = position_size(self.equity(), self.cash, entry, p, stop if plan else None)
        if plan:
            cap = min(cap, plan_cap(self.equity(), entry, p))
        if cap < 1:
            raise ValueError("حد المخاطرة أو السيولة لا يسمح بسهم واحد من هذا السهم")
        asked = int(qty) if qty and qty > 0 else 0
        qty = cap if not asked else min(asked, cap)
        cost = qty * entry * p.cost_rate
        self.cash -= qty * entry + cost
        pos = Position(symbol, qty, entry, bar.ts + p.timeframe_min * 60,
                       stop=round(stop, 4), target=round(target, 4),
                       entry_cost=cost, reason="شراء بخطة التحليل" if plan else "شراء يدوي",
                       last_price=bar.close, plan=plan)
        self.positions[symbol] = pos
        label = "شراء ورقي بخطة التحليل" if plan else "شراء ورقي يدوي"
        return self._event("entry", symbol, pos.entry_ts, entry,
                           f"{label} {symbol}: {qty} سهم بسعر {entry:.2f} | وقف {pos.stop:.2f} | هدف {pos.target:.2f}"
                           + (f" (خُفّضت الكمية إلى حد المخاطرة {cap})" if asked > cap else ""),
                           qty=qty, stop=pos.stop, target=pos.target)

    def manual_sell(self, symbol: str, bar: Bar) -> dict:
        pos = self.positions.get(symbol)
        if not pos:
            raise ValueError("لا تملك هذا السهم")
        self._close(pos, bar.close * (1 - self.p.slippage_pct / 100), bar, "بيع يدوي",
                    exit_ts=max(pos.entry_ts, bar.ts + self.p.timeframe_min * 60))
        return self.events[-1]

    def _close(self, pos: Position, price: float, b: Bar, why: str, exit_ts: int = None):
        p = self.p
        exit_ts = exit_ts if exit_ts is not None else b.ts + p.timeframe_min * 60
        exit_cost = pos.qty * price * p.cost_rate
        self.cash += pos.qty * price - exit_cost
        pnl = pos.qty * (price - pos.entry_price) - pos.entry_cost - exit_cost
        invested = pos.qty * pos.entry_price
        trade = {
            "symbol": pos.symbol, "qty": pos.qty,
            "entry_ts": pos.entry_ts, "entry_time": fmt_time(pos.entry_ts), "entry_price": round(pos.entry_price, 4),
            "exit_ts": exit_ts, "exit_time": fmt_time(exit_ts), "exit_price": round(price, 4),
            "pnl": round(pnl, 2), "pnl_pct": round(pnl / invested * 100, 2) if invested else 0.0,
            "hold_min": max(0, round((exit_ts - pos.entry_ts) / 60)),
            "exit_reason": why, "entry_reason": pos.reason,
        }
        self.trades.append(trade)
        del self.positions[pos.symbol]
        sign = "ربح" if pnl >= 0 else "خسارة"
        self._event("exit", pos.symbol, exit_ts, price,
                    f"خروج ورقي {pos.symbol}: {pos.qty} سهم بسعر {price:.2f} | {why} | {sign} {pnl:.2f} ريال",
                    pnl=round(pnl, 2), reason=why)
