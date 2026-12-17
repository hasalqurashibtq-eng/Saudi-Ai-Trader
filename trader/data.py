"""مصادر بيانات الأسعار.

  yahoo : Yahoo Finance (واجهة غير رسمية، بدون مفتاح). بيانات السوق السعودي متأخرة نحو 15 دقيقة
          حسب صفحة Yahoo نفسها، ومزوّدها ICE Data Services. للمعلومة فقط، لا لإعادة النشر.
          شموع 5 و15 و30 دقيقة لآخر 60 يومًا تقريبًا.
  csv   : ملفات CSV حقيقية تصدّرها أنت من منصة وسيطك أو أي مزوّد مرخّص.
  demo  : بيانات اصطناعية مولّدة بالكامل — ليست أسعارًا حقيقية إطلاقًا، لتجربة الواجهة فقط.

كل مصدر يُرجع (bars, info) حيث info يحتوي "label" و "real" (هل الأسعار حقيقية) و "delay".
"""
from __future__ import annotations

import csv
import json
import os
import random
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Dict, List, Tuple

from .models import Bar, RIYADH

SESSION_START_MIN = 10 * 60
SESSION_END_MIN = 15 * 60


class DataError(Exception):
    pass


def in_session(b: Bar) -> bool:
    m = b.minute_of_day
    return SESSION_START_MIN <= m < SESSION_END_MIN


def resample(bars: List[Bar], tf_min: int) -> List[Bar]:
    """تجميع شموع أصغر إلى إطار أكبر، محاذاة لبداية الجلسة 10:00."""
    out: List[Bar] = []
    cur = None
    for b in bars:
        m = b.minute_of_day - SESSION_START_MIN
        bucket_start_min = SESSION_START_MIN + (m // tf_min) * tf_min
        d = b.dt
        bucket_ts = int(d.replace(hour=bucket_start_min // 60, minute=bucket_start_min % 60, second=0, microsecond=0).timestamp())
        if cur is None or cur.ts != bucket_ts:
            if cur is not None:
                out.append(cur)
            cur = Bar(bucket_ts, b.open, b.high, b.low, b.close, b.volume)
        else:
            cur.high = max(cur.high, b.high)
            cur.low = min(cur.low, b.low)
            cur.close = b.close
            cur.volume += b.volume
    if cur is not None:
        out.append(cur)
    return out


# ---------------------------------------------------------------- Yahoo
class YahooSource:
    name = "yahoo"
    URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval={tf}m&range={days}d&includePrePost=false"

    def __init__(self, suffix: str = ".SR", timeout: int = 20):
        self.suffix = suffix
        self.timeout = timeout

    def info(self) -> dict:
        return {"source": "yahoo", "real": True, "delay": "نحو 15 دقيقة",
                "label": "Yahoo Finance — أسعار حقيقية متأخرة نحو 15 دقيقة (مصدر غير رسمي)"}

    def fetch(self, symbol: str, tf_min: int, days: int = 59) -> Tuple[List[Bar], dict]:
        if tf_min not in (5, 15, 30):
            raise DataError("Yahoo يدعم 5 و15 و30 دقيقة فقط")
        days = max(1, min(int(days), 59))
        url = self.URL.format(sym=urllib.parse.quote(symbol + self.suffix), tf=tf_min, days=days)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 SaudiAITrader/4"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise DataError(f"Yahoo رد بخطأ {e.code} للسهم {symbol}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise DataError(f"تعذر الاتصال بـ Yahoo للسهم {symbol} (تحقق من الإنترنت): {str(reason)[:80]}") from e
        return self.parse(payload, symbol)

    def parse(self, payload: dict, symbol: str) -> Tuple[List[Bar], dict]:
        chart = (payload or {}).get("chart") or {}
        if chart.get("error"):
            raise DataError(f"Yahoo: {chart['error'].get('description') or chart['error']}")
        res = (chart.get("result") or [None])[0]
        if not res or not res.get("timestamp"):
            raise DataError(f"لا توجد شموع للسهم {symbol} من Yahoo (تأكد من الرمز)")
        q = res["indicators"]["quote"][0]
        bars: List[Bar] = []
        for i, ts in enumerate(res["timestamp"]):
            o, h, l, c, v = (q.get(k, [None])[i] if i < len(q.get(k, [])) else None
                             for k in ("open", "high", "low", "close", "volume"))
            if None in (o, h, l, c) or c <= 0:
                continue
            b = Bar(int(ts), float(o), float(h), float(l), float(c), float(v or 0))
            if in_session(b):
                bars.append(b)
        meta = res.get("meta", {})
        info = self.info()
        info.update({
            "name": meta.get("longName") or meta.get("shortName") or symbol,
            "currency": meta.get("currency"),
            "data_time": meta.get("regularMarketTime"),
            "last_price": meta.get("regularMarketPrice"),
        })
        return bars, info


# ---------------------------------------------------------------- CSV
class CSVSource:
    """يقرأ data/csv/<الرمز>.csv بأعمدة: datetime,open,high,low,close,volume

    datetime بصيغة ISO (مثل 2026-12-15 10:05). إذا لم تحدد المنطقة الزمنية تُعتبر بتوقيت الرياض.
    يقبل أيضًا عمود timestamp بالثواني. يمكن أن تكون الشموع 1 أو 5 دقائق وتُجمّع تلقائيًا.
    """
    name = "csv"

    def __init__(self, folder: str):
        self.folder = folder

    def info(self) -> dict:
        return {"source": "csv", "real": True, "delay": "حسب الملف",
                "label": "ملف CSV من مصدرك — دقة الأسعار مسؤولية مصدر الملف"}

    def fetch(self, symbol: str, tf_min: int, days: int = 3650) -> Tuple[List[Bar], dict]:
        path = None
        for cand in (f"{symbol}.csv", f"{symbol}_{tf_min}m.csv"):
            pth = os.path.join(self.folder, cand)
            if os.path.exists(pth):
                path = pth
        if not path:
            raise DataError(f"لا يوجد ملف {symbol}.csv داخل {self.folder}")
        bars: List[Bar] = []
        with open(path, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                try:
                    if row.get("timestamp"):
                        ts = int(float(row["timestamp"]))
                    else:
                        raw = row.get("datetime") or row.get("date") or row.get("time")
                        d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                        if d.tzinfo is None:
                            d = d.replace(tzinfo=RIYADH)
                        ts = int(d.timestamp())
                    b = Bar(ts, float(row["open"]), float(row["high"]), float(row["low"]),
                            float(row["close"]), float(row.get("volume") or 0))
                except (KeyError, ValueError, AttributeError) as e:
                    raise DataError(f"صف غير صالح في {os.path.basename(path)}: {e}") from e
                if in_session(b):
                    bars.append(b)
        bars.sort(key=lambda x: x.ts)
        if len(bars) >= 2 and bars[1].ts - bars[0].ts < tf_min * 60:
            bars = resample(bars, tf_min)
        if days:
            cutoff = bars[-1].ts - days * 86400 if bars else 0
            bars = [b for b in bars if b.ts >= cutoff]
        info = self.info()
        info["name"] = symbol
        info["file"] = os.path.basename(path)
        return bars, info


# ---------------------------------------------------------------- Demo (synthetic)
class DemoSource:
    """أسعار اصطناعية بالكامل (مسار عشوائي حتمي حسب الرمز). ليست أسعار تداول حقيقية."""
    name = "demo"
    _shared: Dict[Tuple[str, int], List[Bar]] = {}

    def __init__(self, days: int = 40, end_date: str = "2026-12-15"):
        self.days = days
        self.end_date = end_date
        self._cache = DemoSource._shared  # ذاكرة مشتركة حتى لا تُولّد البيانات في كل تحديث

    def info(self) -> dict:
        return {"source": "demo", "real": False, "delay": "—",
                "label": "بيانات اصطناعية للتجربة فقط — ليست أسعارًا حقيقية"}

    def _gen_1m(self, symbol: str) -> List[Bar]:
        rng = random.Random("saudi-ai-trader-demo-" + symbol)
        price = 20.0 + (sum(map(ord, symbol)) % 60)
        end = datetime.fromisoformat(self.end_date).replace(tzinfo=RIYADH)
        days: List[datetime] = []
        d = end
        while len(days) < self.days:
            if d.weekday() in (6, 0, 1, 2, 3):  # الأحد إلى الخميس
                days.append(d)
            d -= timedelta(days=1)
        days.reverse()
        bars: List[Bar] = []
        for day in days:
            drift = rng.gauss(0, 0.0004)
            price *= 1 + rng.gauss(0, 0.006)  # فجوة افتتاح
            vol_base = rng.uniform(20000, 60000)
            for m in range(SESSION_START_MIN, SESSION_END_MIN):
                if rng.random() < 0.02:
                    drift = rng.gauss(0, 0.0004)
                o = price
                c = max(0.5, o * (1 + drift + rng.gauss(0, 0.0012)))
                h = max(o, c) * (1 + abs(rng.gauss(0, 0.0006)))
                l = min(o, c) * (1 - abs(rng.gauss(0, 0.0006)))
                u_shape = 1.8 if m < SESSION_START_MIN + 20 or m > SESSION_END_MIN - 20 else 1.0
                v = vol_base * u_shape * rng.uniform(0.3, 1.8)
                ts = int(day.replace(hour=m // 60, minute=m % 60, second=0, microsecond=0).timestamp())
                bars.append(Bar(ts, round(o, 2), round(h, 2), round(l, 2), round(c, 2), round(v)))
                price = c
        return bars

    def fetch(self, symbol: str, tf_min: int, days: int = 3650) -> Tuple[List[Bar], dict]:
        key = (symbol, tf_min)
        if key not in self._cache:
            self._cache[key] = resample(self._gen_1m(symbol), tf_min)
        bars = self._cache[key]
        info = self.info()
        info["name"] = f"سهم تجريبي {symbol}"
        return list(bars), info


def make_source(cfg: dict):
    kind = (cfg.get("source") or "demo").lower()
    if kind == "yahoo":
        return YahooSource(cfg.get("yahoo_suffix", ".SR"))
    if kind == "csv":
        folder = cfg.get("csv_folder") or "data/csv"
        if not os.path.isabs(folder):
            folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), folder)
        return CSVSource(folder)
    return DemoSource()
