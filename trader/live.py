"""التشغيل المباشر الورقي: يجلب الشموع دوريًا ويمررها للمحرك نفسه المستخدم في الاختبار التاريخي.

- لا يُرسل أي أمر لوسيط. كل الصفقات ورقية تُحفظ في data/paper_state.json.
- يعالج الشموع المغلقة فقط؛ الشمعة الأخيرة أثناء الجلسة تُعتبر قيد التكوين وتُتجاهل.
- مع Yahoo تكون البيانات متأخرة نحو 15 دقيقة، لذلك الإشارات متأخرة بنفس القدر.
- في الوضع التجريبي (demo) تُعاد شموع اصطناعية بسرعة (شمعة كل بضع ثوانٍ) لتجربة الواجهة.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from typing import Dict, List

from .alerts import AlertHub
from .data import INDICES, DataError, fetch_indices, index_unavailable, make_source, tradable_symbols
from .models import Bar, RIYADH, fmt_time
from .strategy import Engine, Indicators, Params


def market_status(now: datetime = None) -> dict:
    now = now or datetime.now(RIYADH)
    m = now.hour * 60 + now.minute
    trading_day = now.weekday() in (6, 0, 1, 2, 3)  # الأحد-الخميس
    open_ = trading_day and 10 * 60 <= m < 15 * 60
    if not trading_day:
        text = "السوق مغلق (عطلة نهاية الأسبوع)"
    elif m < 10 * 60:
        text = "السوق لم يفتح بعد (يفتح 10:00)"
    elif open_:
        text = "السوق مفتوح (10:00–15:00)"
    else:
        text = "السوق مغلق (انتهت الجلسة 15:00)"
    return {"open": open_, "text": text, "now": now.strftime("%Y-%m-%d %H:%M")}


class LiveRunner:
    def __init__(self, cfg: dict, state_path: str, alerts: AlertHub):
        self.cfg = cfg
        self.state_path = state_path
        self.alerts = alerts
        self.lock = threading.RLock()
        self.thread = None
        self.stop_flag = threading.Event()
        self.running = False
        self.last_error = ""
        self.last_poll = None
        self.bars: Dict[str, List[Bar]] = {}
        self.info: Dict[str, dict] = {}
        self.equity_history: List[dict] = []
        self.last_processed: Dict[str, int] = {}
        self.demo_cursor = 0
        self.indices = [index_unavailable("جارٍ جلب المؤشر…", c, n) for c, n, _ in INDICES]
        self.index_known: Dict[str, str] = {}   # صيغة Yahoo الناجحة لكل مؤشر
        self.index_missing_at = 0.0             # آخر مرة تأكدنا فيها من المؤشرات غير المتوفرة
        self.index_at = 0.0
        self.index_busy = False
        self._load()

    # ---------- حفظ واسترجاع ----------
    def params(self) -> Params:
        return Params.from_dict(self.cfg.get("strategy", {}))

    def _load(self):
        st = None
        if os.path.exists(self.state_path):
            try:
                with open(self.state_path, encoding="utf-8") as f:
                    st = json.load(f)
            except (OSError, json.JSONDecodeError):
                st = None
        p = self.params()
        if st and st.get("source") == self.cfg.get("source") and st.get("timeframe") == p.timeframe_min:
            self.engine = Engine(p, st.get("engine"))
            self.last_processed = st.get("last_processed", {})
            self.equity_history = st.get("equity_history", [])
            self.demo_cursor = st.get("demo_cursor", 0)
        else:
            self.engine = Engine(p)

    def save(self):
        with self.lock:
            st = {
                "version": 4,
                "source": self.cfg.get("source"),
                "timeframe": self.engine.p.timeframe_min,
                "engine": self.engine.state(),
                "last_processed": self.last_processed,
                "equity_history": self.equity_history[-2000:],
                "demo_cursor": self.demo_cursor,
                "alerts": self.alerts.recent(200),
            }
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False)
            os.replace(tmp, self.state_path)

    def indices_state(self) -> list:
        """مؤشرات السوق للعرض فقط. تُحدّث في الخلفية كل poll_seconds حتى لا تُبطئ الصفحة، وتعمل والبرنامج متوقف."""
        if (self.cfg.get("source") or "demo") != "yahoo":
            return fetch_indices(self.cfg)  # لا اتصال بالإنترنت: "غير متاح" فورًا
        every = max(30.0, float(self.cfg.get("poll_seconds", 60)))
        if not self.index_busy and time.time() - self.index_at >= every:
            self.index_busy = True
            self.index_at = time.time()
            prev = {x["symbol"]: x for x in self.indices}
            recheck = time.time() - self.index_missing_at >= 1800  # غير المتوفر نعيد فحصه كل 30 دقيقة
            skip = set() if recheck else {c for c, x in prev.items() if x.get("missing")}

            def work():
                try:
                    self.indices = fetch_indices(self.cfg, self.index_known, skip, prev)
                    if recheck:
                        self.index_missing_at = time.time()
                finally:
                    self.index_busy = False
            threading.Thread(target=work, daemon=True).start()
        return self.indices

    def index_state(self) -> dict:
        return self.indices_state()[0]

    def quotes(self) -> list:
        """بطاقة لكل سهم: آخر شمعة مغلقة وتغيّر اليوم، مع اسم المصدر."""
        out = []
        for sym in tradable_symbols(self.cfg.get("symbols", [])):
            bars = self.bars.get(sym) or []
            info = self.info.get(sym, {})
            if not bars:
                out.append({"symbol": sym, "ok": False, "error": "لا توجد بيانات بعد"})
                continue
            last = bars[-1]
            today = [b for b in bars if b.day == last.day]
            prev = [b for b in bars if b.day < last.day]
            ref = prev[-1].close if prev else today[0].open
            out.append({"symbol": sym, "ok": True, "name": info.get("name", sym), "price": last.close,
                        "time": fmt_time(last.ts), "open": today[0].open, "high": max(b.high for b in today),
                        "low": min(b.low for b in today), "change": round(last.close - ref, 4),
                        "change_pct": round((last.close / ref - 1) * 100, 2) if ref else 0.0,
                        "real": info.get("real", False), "delay": info.get("delay", "")})
        return out

    def manual(self, symbol: str, side: str, qty: int = 0, plan=None) -> dict:
        """plan = (وقف، هدف، سعر التحليل) من خطة التحليل، أو None للشراء اليدوي العادي."""
        with self.lock:
            bars = self.bars.get(symbol)
            if not bars:
                raise ValueError("لا يوجد سعر لهذا السهم بعد. اضغط تشغيل وانتظر التحديث.")
            if side == "buy":
                stop, target, ref = plan if plan else (None, None, None)
                ev = self.engine.manual_buy(symbol, bars[-1], qty, stop, target, ref)
            else:
                ev = self.engine.manual_sell(symbol, bars[-1])
            self.alerts.push(ev)
            self.save()
            return ev

    def reset(self):
        with self.lock:
            self.engine = Engine(self.params())
            self.last_processed = {}
            self.equity_history = []
            self.demo_cursor = 0
            self.save()
        self.alerts.push({"type": "info", "ts": int(time.time()), "time": fmt_time(int(time.time())),
                          "text": f"أُعيدت المحفظة الورقية إلى {self.engine.p.initial_capital:.0f} ريال"}, external=False)

    # ---------- التشغيل ----------
    def start(self):
        with self.lock:
            if self.running:
                return
            self.stop_flag.clear()
            self.running = True
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_flag.set()
        self.running = False

    def _loop(self):
        while not self.stop_flag.is_set():
            try:
                self.poll()
                self.last_error = ""
            except DataError as e:
                self.last_error = str(e)
            except Exception as e:  # noqa: BLE001
                self.last_error = f"خطأ غير متوقع: {e}"
            demo = self.cfg.get("source") == "demo"
            wait = self.cfg.get("demo_speed_seconds", 3) if demo else self.cfg.get("poll_seconds", 60)
            self.stop_flag.wait(max(1, float(wait)))
        self.running = False

    def poll(self):
        """جولة واحدة: جلب الشموع لكل سهم ومعالجة الشموع المغلقة الجديدة."""
        src = make_source(self.cfg)
        p = self.params()
        demo = self.cfg.get("source") == "demo"
        mk = market_status()
        symbols = tradable_symbols(self.cfg.get("symbols", []))  # المؤشر لا يُتداول عليه أبدًا
        fetched: Dict[str, List[Bar]] = {}
        errors = []
        for sym in symbols:
            try:
                bars, info = src.fetch(sym, p.timeframe_min, self.cfg.get("history_days", 10))
            except DataError as e:
                errors.append(str(e))
                continue
            if demo:
                # إعادة عرض البيانات الاصطناعية تدريجيًا: نبدأ قبل آخر 3 أيام ونكشف شمعة كل جولة
                per_day = (5 * 60) // p.timeframe_min
                start = max(60, len(bars) - 3 * per_day)
                cut = min(len(bars), start + self.demo_cursor)
                bars = bars[:cut]
                closed = bars
            else:
                closed = bars[:-1] if (mk["open"] and bars and bars[-1].day == mk["now"][:10]) else bars
            fetched[sym] = closed
            self.info[sym] = info
        if demo:
            self.demo_cursor += 1
        with self.lock:
            self.cfg["_source_label"] = src.info()["label"]
            for sym, bars in fetched.items():
                self.bars[sym] = bars
                if not bars:
                    continue
                ind = Indicators(bars, p)
                last = self.last_processed.get(sym)
                if last is None:
                    # أول تشغيل: لا نعيد تداول التاريخ، نبدأ من الشمعة المغلقة الأخيرة
                    self.last_processed[sym] = bars[-1].ts
                    continue
                for i, b in enumerate(bars):
                    if b.ts > last:
                        before = len(self.engine.events)
                        self.engine.on_bar(sym, bars, ind, i)
                        self.last_processed[sym] = b.ts
                        for ev in self.engine.events[before:]:
                            self.alerts.push(ev)
            self.engine.events = self.engine.events[-50:]
            eq = round(self.engine.equity(), 2)
            now_ts = int(time.time())
            if demo:
                tss = [b[-1].ts for b in fetched.values() if b]
                now_ts = max(tss) if tss else now_ts
            if not self.equity_history or self.equity_history[-1]["equity"] != eq or demo:
                self.equity_history.append({"ts": now_ts, "time": fmt_time(now_ts), "equity": eq})
            self.last_poll = fmt_time(int(time.time()))
            self.save()
        if errors:
            raise DataError(" | ".join(errors[:3]))
