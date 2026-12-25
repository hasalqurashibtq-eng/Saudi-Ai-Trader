"""تحليل السهم: خطة تداول واضحة من الشموع المتاحة فقط (نسخة بايثون، ونسختها المطابقة في web/engine.js).

ماذا يفعل:
  1) يقرأ سبعة عوامل فنية عند آخر شمعة مغلقة، ولكل عامل إشارة (+ / محايد / −) ووزن وشرح "لماذا":
     الاتجاه (EMA20/EMA50 وميله)، VWAP، RSI، MACD، الحجم، أنماط الشموع، موقع السعر من نطاق أمس.
  2) يحدد الدعوم والمقاومات من القمم والقيعان المحلية لآخر 5 جلسات + أعلى/أدنى/إغلاق أمس، ويجمع المتقاربة.
  3) يبني خطة شراء فقط (البرنامج لا يبيع على المكشوف): دخول، وقف فني تحت الدعم بهامش ATR، هدفان عند المقاومات،
     ونسبة العائد للمخاطرة بعد العمولة والانزلاق، وحجم المركز بقاعدة 1% من المحفظة.
  4) "تقييم الاحتمال" ليس تخمينًا: يبحث في تاريخ السهم نفسه عن كل شمعة كان تقييمها من نفس الفئة، ويحاكي
     نفس نسب الوقف والهدف داخل الجلسة، ويعدّ كم مرة وصل السعر للهدف قبل الوقف. ويقارنها بالدخول العشوائي.

حدود صريحة: رأي آلي مبني على أسعار متأخرة (Yahoo ~15 دقيقة)، ونتائج الماضي لا تضمن المستقبل، وليس توصية.
لا توجد أي دالة هنا ترسل أمرًا أو تنظر لشموع بعد الشمعة المحللة.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Dict, List, Optional, Sequence

from . import candles
from .indicators import atr, ema, macd, rsi, session_vwap, sma
from .models import Bar, RIYADH, fmt_time
from .strategy import Params, _hm, plan_cap, position_size

VERSION = 1
MAX_SCORE = 8          # 2 للاتجاه + 1 لكل عامل من الستة الباقية
POS_MIN, NEG_MAX = 3, -2
PIVOT_W = 3            # قمة/قاع محلي: أعلى/أدنى شمعة بين 3 قبلها و3 بعدها
LEVEL_DAYS = 5         # الدعوم والمقاومات من آخر 5 جلسات


def _rd(x: float, n: int = 0) -> float:
    """تقريب مثل Math.round في المتصفح (حتى تتطابق النسختان رقمًا برقم)."""
    k = 10 ** n
    return math.floor(x * k + 0.5) / k


def bias_of(score: int) -> str:
    return "pos" if score >= POS_MIN else ("neg" if score <= NEG_MAX else "neu")


class Series:
    """كل المؤشرات اللازمة للتحليل محسوبة مرة واحدة على كامل الشموع."""

    def __init__(self, bars: Sequence[Bar], p: Params):
        closes = [b.close for b in bars]
        self.bars = bars
        self.ema_fast = ema(closes, p.ema_fast)
        self.ema_slow = ema(closes, p.ema_slow)
        self.rsi = rsi(closes, p.rsi_period)
        self.vwap = session_vwap(bars)
        self.vol_avg = sma([b.volume for b in bars], p.volume_period)
        self.atr = atr(bars, 14)
        self.macd, self.macd_signal, self.macd_hist = macd(closes)
        # نطاق اليوم السابق لكل شمعة (أعلى/أدنى/إغلاق الجلسة التي قبلها)
        self.days: List[str] = []
        day_hlc: Dict[str, List[float]] = {}
        for b in bars:
            d = b.day
            if d not in day_hlc:
                self.days.append(d)
                day_hlc[d] = [b.high, b.low, b.close, b.open]
            else:
                x = day_hlc[d]
                x[0] = max(x[0], b.high)
                x[1] = min(x[1], b.low)
                x[2] = b.close
        self.day_hlc = day_hlc
        prev_of = {d: (self.days[k - 1] if k else None) for k, d in enumerate(self.days)}
        self.prev_day = [prev_of[b.day] for b in bars]


def factors(s: Series, i: int, p: Params, explain: bool = False):
    """تقييم الشمعة i. يُرجع (المجموع، قائمة العوامل) أو (None, []) إذا لم تكتمل المؤشرات بعد."""
    b = s.bars[i]
    ef, es, r, vw, va, h = s.ema_fast[i], s.ema_slow[i], s.rsi[i], s.vwap[i], s.vol_avg[i], s.macd_hist[i]
    if None in (ef, es, r, vw, va, h) or i < 10 or s.ema_slow[i - 10] is None or s.macd_hist[i - 1] is None:
        return None, []
    out = []
    total = 0

    def add(key, name, sig, weight, value, text, why):
        nonlocal total
        total += sig * weight
        if explain:
            out.append({"key": key, "name": name, "signal": sig, "weight": weight, "value": value, "text": text, "why": why})

    # 1) الاتجاه
    slope = (es - s.ema_slow[i - 10]) / es * 100
    if ef > es and slope > 0:
        sig, txt = 2, "صاعد: المتوسط 20 فوق المتوسط 50، والمتوسط 50 يرتفع"
    elif ef > es:
        sig, txt = 1, "صاعد لكنه يتباطأ: المتوسط 20 فوق 50، والمتوسط 50 لا يرتفع"
    elif slope < 0:
        sig, txt = -2, "هابط: المتوسط 20 تحت المتوسط 50، والمتوسط 50 ينخفض"
    else:
        sig, txt = -1, "هابط لكنه يتحسن: المتوسط 20 تحت 50، والمتوسط 50 بدأ يستقر"
    add("trend", "الاتجاه", 1 if sig > 0 else -1, abs(sig),
        f"EMA{p.ema_fast} {ef:.2f} • EMA{p.ema_slow} {es:.2f} • ميل {slope:+.2f}%", txt,
        "الشراء مع الاتجاه أعلى احتمالًا من الشراء ضده. المتوسطان يلخصان اتجاه آخر ساعات التداول.")

    # 2) VWAP
    gap = (b.close / vw - 1) * 100
    add("vwap", "VWAP", 1 if b.close > vw else -1, 1, f"{vw:.2f} ({gap:+.2f}%)",
        "السعر فوق متوسط سعر اليوم المرجّح بالحجم: المشترون مسيطرون اليوم" if b.close > vw
        else "السعر تحت متوسط سعر اليوم المرجّح بالحجم: البائعون مسيطرون اليوم",
        "VWAP هو متوسط السعر الذي تداولت به الأموال اليوم، والمؤسسات تقيس أداءها عليه.")

    # 3) RSI
    if 50 <= r <= 68:
        sig, txt = 1, "زخم صاعد صحي، بعيد عن التشبع"
    elif 68 < r <= 75:
        sig, txt = 0, "مرتفع وقريب من التشبع الشرائي: الصعود ممكن لكن مساحته أقل"
    elif r > 75:
        sig, txt = -1, "تشبع شرائي: احتمال تراجع أو تهدئة قبل أي صعود جديد"
    elif 40 <= r < 50:
        sig, txt = 0, "محايد يميل للضعف"
    elif 30 <= r < 40:
        sig, txt = -1, "زخم هابط"
    else:
        sig, txt = 0, "تشبع بيعي: قد يرتد، لكن الارتداد عكس الاتجاه مخاطرة عالية"
    add("rsi", "RSI", sig, 1, f"{r:.0f}", txt, "RSI يقيس قوة آخر 14 شمعة بين 0 و100. فوق 70 تشبع شرائي وتحت 30 تشبع بيعي.")

    # 4) MACD
    hp = s.macd_hist[i - 1]
    if h > 0 and h >= hp:
        sig, txt = 1, "إيجابي ويتسارع"
    elif h > 0:
        sig, txt = 0, "إيجابي لكنه يضعف"
    elif h < hp:
        sig, txt = -1, "سلبي ويتسارع هبوطًا"
    else:
        sig, txt = 0, "سلبي لكنه يتحسن"
    add("macd", "MACD", sig, 1, f"هستوجرام {h:+.3f}", txt, "MACD يقيس تسارع الحركة: تغيّر الهستوجرام يسبق غالبًا تغيّر السعر.")

    # 5) الحجم
    ratio = b.volume / va if va > 0 else 0
    if ratio >= 1.2 and b.close > b.open:
        sig, txt = 1, "حجم أعلى من المعتاد مع شمعة صاعدة: شراء حقيقي"
    elif ratio >= 1.2 and b.close < b.open:
        sig, txt = -1, "حجم أعلى من المعتاد مع شمعة هابطة: بيع حقيقي"
    else:
        sig, txt = 0, "حجم عادي: لا تأكيد من السيولة"
    add("volume", "الحجم", sig, 1, f"{ratio:.1f}× المتوسط", txt, "الحركة التي يرافقها حجم كبير أصدق من الحركة بحجم ضعيف.")

    # 6) أنماط الشموع (آخر 3 شموع)
    bull = bear = None
    for j in range(i, max(-1, i - 3), -1):
        pb, pr = candles.detect(s.bars, j, candles.BULLISH_PATTERNS), candles.detect(s.bars, j, candles.BEARISH_PATTERNS)
        if pr:
            bear = (pr, i - j)
            break
        if pb:
            bull = (pb, i - j)
            break
    if bull:
        sig, txt, val = 1, "نمط شرائي: " + "، ".join(bull[0]), ("الشمعة الأخيرة" if bull[1] == 0 else f"قبل {bull[1]} شمعة")
    elif bear:
        sig, txt, val = -1, "نمط بيعي: " + "، ".join(bear[0]), ("الشمعة الأخيرة" if bear[1] == 0 else f"قبل {bear[1]} شمعة")
    else:
        sig, txt, val = 0, "لا نمط انعكاسي واضح في آخر 3 شموع", "—"
    add("pattern", "أنماط الشموع", sig, 1, val, txt, "أنماط الانعكاس (الابتلاع، المطرقة، الشهاب…) تُظهر من فاز في المعركة بين المشترين والبائعين.")

    # 7) نطاق اليوم السابق
    pd = s.prev_day[i]
    if pd:
        ph, pl, pc, _ = s.day_hlc[pd]
        if b.close > ph:
            sig, txt = 1, "اخترق قمة الجلسة السابقة"
        elif b.close < pl:
            sig, txt = -1, "كسر قاع الجلسة السابقة"
        else:
            sig, txt = 0, "داخل نطاق الجلسة السابقة"
        val = f"أعلى {ph:.2f} • أدنى {pl:.2f} • إغلاق {pc:.2f}"
    else:
        sig, txt, val = 0, "لا توجد جلسة سابقة في البيانات", "—"
    add("prevday", "نطاق الأمس", sig, 1, val, txt, "قمة وقاع الجلسة السابقة مستويات يراقبها كل المتداولين، واختراقها يجذب سيولة جديدة.")
    return total, out


def in_entry_window(b: Bar, p: Params) -> bool:
    m = b.minute_of_day
    return m >= _hm(p.session_start) + p.timeframe_min and m + p.timeframe_min <= _hm(p.last_entry)


def find_levels(s: Series, i: int, a: float) -> List[dict]:
    """الدعوم والمقاومات حتى الشمعة i فقط، مجمّعة إذا تقاربت."""
    bars = s.bars
    keep_days = set(s.days[max(0, s.days.index(bars[i].day) - LEVEL_DAYS + 1): s.days.index(bars[i].day) + 1])
    raw = []
    lo = i
    while lo > 0 and bars[lo - 1].day in keep_days:
        lo -= 1
    for j in range(max(lo, PIVOT_W), i - PIVOT_W + 1):
        win = bars[j - PIVOT_W: j + PIVOT_W + 1]
        if bars[j].high >= max(x.high for x in win):
            raw.append((bars[j].high, "قمة سابقة", 1))
        if bars[j].low <= min(x.low for x in win):
            raw.append((bars[j].low, "قاع سابق", 1))
    pd = s.prev_day[i]
    if pd:
        ph, pl, pc, _ = s.day_hlc[pd]
        raw += [(ph, "أعلى أمس", 2), (pl, "أدنى أمس", 2), (pc, "إغلاق أمس", 1)]
    today = [x for x in bars[lo:i + 1] if x.day == bars[i].day]
    if len(today) >= 3:
        raw += [(max(x.high for x in today[:-1]), "أعلى اليوم", 1), (min(x.low for x in today[:-1]), "أدنى اليوم", 1),
                (today[0].open, "افتتاح اليوم", 1)]
    raw.sort(key=lambda x: x[0])
    tol = max(0.25 * a, bars[i].close * 0.0015)
    levels: List[dict] = []
    for price, name, w in raw:
        if levels and price - levels[-1]["_hi"] <= tol:
            L = levels[-1]
            L["_sum"] += price * w
            L["_w"] += w
            L["_hi"] = price
            L["touches"] += 1
            if name not in L["names"]:
                L["names"].append(name)
        else:
            levels.append({"_sum": price * w, "_w": w, "_hi": price, "touches": 1, "names": [name]})
    out = []
    for L in levels:
        out.append({"price": _rd(L["_sum"] / L["_w"], 4), "touches": L["touches"], "strength": L["_w"],
                    "label": "، ".join(L["names"][:3])})
    return out


def _round_trip(e: float, x: float, p: Params) -> float:
    return (e + x) * p.cost_rate


def risk_reward(entry: float, stop: float, target: float, p: Params) -> float:
    """العائد للمخاطرة بعد العمولة (ذهابًا وإيابًا) والانزلاق."""
    slip = p.slippage_pct / 100
    risk = (entry - stop * (1 - slip)) + _round_trip(entry, stop, p)
    reward = target * (1 - slip) - entry - _round_trip(entry, target, p)
    return _rd(max(0.0, reward) / risk, 2) if risk > 0 else 0.0


def _stop_targets(entry: float, levels: List[dict], a: float, p: Params):
    """الوقف تحت أقرب دعم (بهامش ربع ATR) أو 1.5 ATR، بحد أدنى يتجاوز تذبذب الشمعة وحد أقصى هو وقف البرنامج.
    الهدفان عند المقاومات التالية، أو مضاعفات المخاطرة إذا لم توجد مقاومة."""
    floor_stop = entry * (1 - p.stop_loss_pct / 100)
    sup = sorted([L for L in levels if L["price"] < entry - 0.3 * a], key=lambda L: -L["price"])
    if sup and entry - sup[0]["price"] <= 3 * a:
        tech, why = sup[0]["price"] - 0.25 * a, f"تحت الدعم {_f(sup[0]['price'])} ({sup[0]['label']}) بهامش ربع ATR"
    else:
        tech, why = entry - 1.5 * a, "1.5 × ATR تحت الدخول (لا يوجد دعم قريب)"
    min_dist = max(1.2 * a, entry * 0.006)
    stop = min(tech, entry - min_dist)
    if stop < tech - 1e-9:
        why += "، ووُسّع ليبتعد عن تذبذب الشمعة المعتاد"
    if stop < floor_stop:
        stop, why = floor_stop, f"حد البرنامج الأقصى للوقف {p.stop_loss_pct:g}%"
    R = entry - stop
    above = sorted([L for L in levels if L["price"] > entry + 0.2 * a], key=lambda L: L["price"])

    def for_rr(k: float) -> float:
        """السعر الذي يعطي عائدًا صافيًا = k × المخاطرة بعد العمولة والانزلاق."""
        cr, slip = p.cost_rate, p.slippage_pct / 100
        risk = (entry - stop * (1 - slip)) + _round_trip(entry, stop, p)
        return (k * risk + entry * (1 + cr)) / (1 - slip - cr)

    t1 = next((L for L in above if L["price"] <= entry + 4 * R and risk_reward(entry, stop, L["price"], p) >= 1.0), None)
    if t1:
        targets = [{"price": t1["price"], "why": f"مقاومة: {t1['label']}"}]
    else:
        targets = [{"price": for_rr(1.5), "why": "1.5 × المخاطرة بعد العمولة (لا مقاومة مناسبة)"}]
    obstacles = [L for L in above if L["price"] < targets[0]["price"] - 0.1 * a]
    t2 = next((L for L in above if L["price"] > targets[0]["price"] + 0.5 * a and L["price"] <= entry + 6 * R
               and risk_reward(entry, stop, L["price"], p) >= 2.0), None)
    if t2:
        targets.append({"price": t2["price"], "why": f"مقاومة: {t2['label']}"})
    else:
        k = max(2.5, risk_reward(entry, stop, targets[0]["price"], p) + 1)
        targets.append({"price": for_rr(k), "why": f"{k:g} × المخاطرة بعد العمولة"})
    for t in targets:
        t["pct"] = _rd((t["price"] / entry - 1) * 100, 2)
        t["rr"] = risk_reward(entry, stop, t["price"], p)
        t["price"] = _rd(t["price"], 4)
    return stop, why, targets, obstacles


def simulate(s: Series, scores: List[Optional[int]], bucket: Optional[str], stop_pct: float, tgt_pct: float,
             p: Params, end: int) -> dict:
    """محاكاة غير متداخلة على تاريخ السهم حتى الشمعة end (غير شاملة):
    عند كل شمعة تقييمها من نفس الفئة (أو أي شمعة إذا bucket=None) ندخل عند افتتاح الشمعة التالية،
    ونرى أيهما يأتي أولًا داخل نفس الجلسة: الهدف أو الوقف. إذا لمس الاثنان نفس الشمعة نحسبها وقفًا (تحفظًا)."""
    bars = s.bars
    wins = losses = flats = 0
    flat_ret = 0.0
    j = 0
    while j < end - 1:
        sc = scores[j]
        if sc is None or not in_entry_window(bars[j], p) or (bucket and bias_of(sc) != bucket) or bars[j + 1].day != bars[j].day:
            j += 1
            continue
        e = bars[j + 1].open
        st, tg = e * (1 - stop_pct / 100), e * (1 + tgt_pct / 100)
        k = j + 1
        res = None
        while k < end and bars[k].day == bars[j + 1].day:
            if bars[k].low <= st:
                res = "loss"
                break
            if bars[k].high >= tg:
                res = "win"
                break
            k += 1
        if res is None:
            if k >= end:
                break  # الجلسة لم تكتمل بعد في البيانات
            k -= 1     # انتهت الجلسة بدون وقف ولا هدف: الخروج بإغلاق آخر شمعة
            flats += 1
            flat_ret += (bars[k].close / e - 1) * 100
        elif res == "win":
            wins += 1
        else:
            losses += 1
        j = k + 1
    n = wins + losses + flats
    return {"n": n, "wins": wins, "losses": losses, "flats": flats,
            "hit_pct": _rd(wins / n * 100, 1) if n else None,
            "stop_pct": _rd(losses / n * 100, 1) if n else None,
            "flat_avg_pct": _rd(flat_ret / flats, 2) if flats else None}


def _market(now_ts: Optional[int], last: Bar) -> dict:
    if now_ts is None:
        return {"open": None, "text": ""}
    now = datetime.fromtimestamp(now_ts, RIYADH)
    m = now.hour * 60 + now.minute
    trading_day = now.weekday() in (6, 0, 1, 2, 3)
    is_open = trading_day and 600 <= m < 900
    stale_days = (now.date() - last.dt.date()).days
    return {"open": is_open, "stale_days": stale_days,
            "text": "السوق مفتوح" if is_open else "السوق مغلق الآن: الخطة تخص الجلسة القادمة وقد يفتح السهم بفجوة"}


def _f(x: float) -> str:
    return f"{x:.2f}"


def analyze(bars: Sequence[Bar], p: Params, equity: float, cash: float, info: Optional[dict] = None,
            now_ts: Optional[int] = None, symbol: str = "") -> dict:
    """تحليل آخر شمعة مغلقة في bars. يُرجع قاموسًا جاهزًا للعرض (نفس البنية في نسخة المتصفح)."""
    info = info or {}
    n = len(bars)
    need = max(p.ema_slow + 12, 60)
    if n < need:
        raise ValueError(f"البيانات قليلة للتحليل: {n} شمعة، والمطلوب {need} على الأقل")
    s = Series(bars, p)
    i = n - 1
    b = bars[i]
    scores: List[Optional[int]] = [factors(s, j, p)[0] for j in range(n)]
    score, facts = factors(s, i, p, explain=True)
    if score is None:
        raise ValueError("المؤشرات لم تكتمل بعد لهذا السهم")
    bias = bias_of(score)
    a = s.atr[i] or (b.high - b.low) or b.close * 0.003
    strength = abs(score) / MAX_SCORE
    strength_txt = "قوية" if strength >= 0.6 else ("متوسطة" if strength >= 0.35 else "ضعيفة")
    levels = find_levels(s, i, a)
    px = b.close
    supports = sorted([L for L in levels if L["price"] < px - 0.1 * a], key=lambda L: -L["price"])
    resist = sorted([L for L in levels if L["price"] > px + 0.1 * a], key=lambda L: L["price"])
    ef, vw = s.ema_fast[i], s.vwap[i]

    # ---------- نوع الخطة ونقطة الدخول ----------
    pullback = None
    cands = [(v, nm) for v, nm in ((vw, "VWAP"), (ef, f"EMA{p.ema_fast}")) if v is not None and px - 1.5 * a <= v < px - 0.05 * a]
    if cands:
        pullback = max(cands)
    r_now = s.rsi[i]
    blocker = None
    if bias == "pos":
        if r_now is not None and r_now > 72 and pullback:
            kind, entry = "pullback", pullback[0]
            trigger = f"انتظر تراجع السعر إلى {_f(pullback[0])} ({pullback[1]}) ثم ادخل؛ RSI مرتفع ومطاردة السعر الآن مكلفة"
        else:
            kind, entry, trigger = "now", px, "الدخول عند افتتاح الشمعة التالية قرب سعر آخر إغلاق"
        stop, stop_why, targets, obstacles = _stop_targets(entry, levels, a, p)
        if obstacles:
            # مقاومة قريبة تسد الطريق قبل الهدف: الأفضل انتظار اختراقها بدل الشراء تحتها مباشرة
            blocker = obstacles[0]
            kind, entry = "breakout", blocker["price"] + 0.1 * a
            trigger = (f"الاتجاه إيجابي لكن المقاومة {_f(blocker['price'])} ({blocker['label']}) قريبة. "
                       f"الشراء بعد إغلاق شمعة فوقها")
            stop, stop_why, targets, obstacles = _stop_targets(entry, levels, a, p)
    elif bias == "neu":
        ref = resist[0] if resist and resist[0]["price"] <= px + 2.5 * a else None
        lvl = ref["price"] if ref else max(x.high for x in bars[max(0, i - 11):i + 1])
        entry = lvl + 0.1 * a
        kind = "breakout"
        trigger = f"لا دخول الآن. الشراء فقط إذا أغلقت شمعة فوق {_f(lvl)} ({ref['label'] if ref else 'أعلى آخر 12 شمعة'})"
        stop, stop_why, targets, obstacles = _stop_targets(entry, levels, a, p)
    else:
        kind, entry, trigger = "none", px, ""
        stop, stop_why, targets, obstacles = _stop_targets(entry, levels, a, p)
    rr1 = targets[0]["rr"]
    stop_pct = (1 - stop / entry) * 100
    tgt_pct = targets[0]["pct"]

    # ---------- الاحتمال من تاريخ السهم نفسه ----------
    hist = simulate(s, scores, bias, stop_pct, tgt_pct, p, i + 1)
    base = simulate(s, scores, None, stop_pct, tgt_pct, p, i + 1)
    breakeven = _rd(100 / (1 + rr1), 1) if rr1 > 0 else None
    exp_r = None
    if hist["n"]:
        exp_r = _rd((hist["wins"] * rr1 - hist["losses"]) / hist["n"], 2)
    reliable = hist["n"] >= 12

    # ---------- حجم المركز (قاعدة 1%) ----------
    slip = p.slippage_pct / 100
    qty = min(position_size(equity, cash, entry * (1 + slip), p, stop), plan_cap(equity, entry * (1 + slip), p))
    loss_ps = (entry * (1 + slip) - stop * (1 - slip)) + _round_trip(entry, stop, p)
    size = {"qty": qty, "value": _rd(qty * entry, 2), "pct_of_equity": _rd(qty * entry / equity * 100, 1) if equity else 0,
            "risk_sar": _rd(qty * loss_ps, 2), "risk_pct": _rd(qty * loss_ps / equity * 100, 2) if equity else 0,
            "reward_sar": _rd(qty * (targets[0]["price"] * (1 - slip) - entry * (1 + slip) - _round_trip(entry, targets[0]["price"], p)), 2),
            "budget_sar": _rd(equity * p.risk_per_trade_pct / 100, 2),
            "cap_sar": _rd(equity / max(1, p.max_positions), 2),
            "note": "" if qty >= 1 else "سعر السهم أو السيولة لا يسمح بسهم واحد ضمن حد المخاطرة"}
    cost_pct = _rd(2 * p.cost_rate * 100 + 2 * p.slippage_pct, 2)

    # ---------- الجودة والخلاصة ----------
    if bias == "neg":
        grade = "avoid"
    elif rr1 < 1 or (reliable and exp_r is not None and exp_r <= 0):
        grade = "weak"
    elif bias == "pos" and rr1 >= 1.5 and not obstacles and (not reliable or (exp_r or 0) > 0.1):
        grade = "good"
    else:
        grade = "fair"
    grade_txt = {"good": "فرصة جيدة", "fair": "فرصة مقبولة", "weak": "فرصة ضعيفة", "avoid": "تجنّب الشراء الآن"}[grade]
    plus = [f["text"] for f in facts if f["signal"] > 0]
    minus = [f["text"] for f in facts if f["signal"] < 0]
    bias_txt = {"pos": "إيجابي", "neu": "محايد", "neg": "سلبي"}[bias]
    headline = f"{bias_txt} ({strength_txt}) • {grade_txt}"
    if bias == "pos":
        summary = "العوامل تميل للشراء: " + "؛ ".join(plus[:3]) + "."
        if minus:
            summary += " لكن انتبه: " + "؛ ".join(minus[:2]) + "."
    elif bias == "neu":
        summary = "الصورة غير محسومة: " + ("؛ ".join(plus[:2]) if plus else "لا عوامل شراء قوية") + \
                  ("، مقابل " + "؛ ".join(minus[:2]) if minus else "") + ". الأفضل انتظار تأكيد بالاختراق."
    else:
        summary = "العوامل تميل للبيع: " + "؛ ".join(minus[:3]) + ". البرنامج يشتري فقط، فلا خطة شراء الآن."
    if bias != "neg" and obstacles:
        summary += f" في الطريق مقاومة عند {_f(obstacles[0]['price'])} ({obstacles[0]['label']}) قد توقف الصعود قبل الهدف الأول."

    warnings = []
    mk = _market(now_ts, b)
    if info.get("real") is False:
        warnings.append("بيانات اصطناعية: هذا التحليل لتجربة الواجهة فقط وليس عن سهم حقيقي")
    elif info.get("delay") and info.get("source") == "yahoo":
        warnings.append(f"الأسعار متأخرة {info['delay']}، فقد يكون السعر الفعلي الآن مختلفًا")
    if mk.get("open") is False:
        warnings.append(mk["text"])
    if mk.get("stale_days", 0) and mk["stale_days"] > 4:
        warnings.append(f"آخر شمعة عمرها {mk['stale_days']} أيام")
    if b.minute_of_day + p.timeframe_min > _hm(p.last_entry) and mk.get("open"):
        warnings.append(f"بعد {p.last_entry} لا يدخل البرنامج صفقات جديدة، والجلسة تُغلق {p.session_end}")
    if cost_pct >= stop_pct * 0.4:
        warnings.append(f"تكلفة الصفقة ذهابًا وإيابًا ≈ {cost_pct}% وهي كبيرة مقارنة بالوقف {stop_pct:.2f}%")
    if qty < 1:
        warnings.append(size["note"])
    if not reliable:
        warnings.append(f"عينة الحالات المشابهة صغيرة ({hist['n']})، فنسبة النجاح التاريخية تقريبية جدًا")

    days = s.days
    return {
        "version": VERSION, "symbol": symbol, "name": info.get("name") or symbol,
        "time": fmt_time(b.ts), "ts": b.ts, "timeframe": p.timeframe_min, "price": _rd(px, 4),
        "source": {k: info.get(k) for k in ("source", "label", "real", "delay")},
        "market": mk,
        "bias": bias, "bias_text": bias_txt, "score": score, "max_score": MAX_SCORE, "strength": strength_txt,
        "grade": grade, "grade_text": grade_txt, "headline": headline, "summary": summary,
        "factors": facts,
        "atr": _rd(a, 4), "atr_pct": _rd(a / px * 100, 2),
        "levels": {"supports": [dict(L) for L in supports[:3]], "resistances": [dict(L) for L in resist[:3]]},
        "plan": {
            "kind": kind, "trigger": trigger,
            "entry": _rd(entry, 4), "stop": _rd(stop, 4), "stop_pct": _rd(stop_pct, 2), "stop_why": stop_why,
            "targets": targets, "rr": rr1, "cost_pct": cost_pct,
            "obstacles": [{"price": L["price"], "label": L["label"]} for L in obstacles[:3]] if kind != "none" else [],
            "pullback": {"price": _rd(pullback[0], 4), "name": pullback[1]} if pullback and kind == "now" else None,
            "holder_stop": _rd(stop, 4) if kind == "none" else None,
            "reclaim": _rd(resist[0]["price"], 4) if kind == "none" and resist else None,
        },
        "size": size,
        "odds": {"similar": hist, "baseline": base, "breakeven_pct": breakeven, "expectancy_r": exp_r,
                 "reliable": reliable, "days": len(days), "from": days[0] if days else None, "to": days[-1] if days else None},
        "warnings": warnings,
        "disclaimer": "رأي آلي مبني على مؤشرات فنية وأسعار متأخرة، وليس توصية استثمارية ولا ضمان ربح. التداول في البرنامج ورقي فقط.",
    }
