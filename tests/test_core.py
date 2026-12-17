import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from trader import candles  # noqa: E402
from trader.alerts import AlertHub  # noqa: E402
from trader.backtest import run_backtest  # noqa: E402
from trader.data import CSVSource, DemoSource, YahooSource, resample, DataError  # noqa: E402
from trader.indicators import ema, rsi, sma  # noqa: E402
from trader.models import Bar  # noqa: E402
from trader.strategy import Engine, Indicators, Params, position_size  # noqa: E402

# 2026-12-14 10:00 الرياض = 07:00 UTC
T0 = 1797231600


def bar(i, o, h, l, c, v=1000, t0=T0, tf=5):
    return Bar(t0 + i * tf * 60, o, h, l, c, v)


class Indicators_(unittest.TestCase):
    def test_ema_sma(self):
        self.assertEqual(sma([1, 2, 3, 4], 2), [None, 1.5, 2.5, 3.5])
        e = ema([1, 2, 3, 4, 5], 3)
        self.assertEqual(e[:2], [None, None])
        self.assertAlmostEqual(e[2], 2.0)
        self.assertAlmostEqual(e[3], 3.0)

    def test_rsi_bounds(self):
        up = rsi(list(range(1, 30)), 14)
        self.assertEqual(up[-1], 100.0)
        r = rsi([10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11], 14)
        self.assertTrue(40 < r[-1] < 60)

    def test_no_lookahead(self):
        bars = DemoSource().fetch("2222", 5)[0][:300]
        p = Params()
        full = Indicators(bars, p)
        part = Indicators(bars[:200], p)
        self.assertAlmostEqual(full.ema_fast[199], part.ema_fast[199])
        self.assertAlmostEqual(full.rsi[199], part.rsi[199])
        self.assertAlmostEqual(full.vwap[199], part.vwap[199])


class Patterns(unittest.TestCase):
    def test_engulfing(self):
        bs = [bar(0, 10, 10.1, 9.8, 9.9), bar(1, 9.85, 10.2, 9.8, 10.1)]
        self.assertTrue(candles.bullish_engulfing(bs, 1))
        self.assertFalse(candles.bearish_engulfing(bs, 1))

    def test_hammer(self):
        bs = [bar(0, 10.5, 10.6, 10.4, 10.4), bar(1, 10.4, 10.4, 10.2, 10.2), bar(2, 10.2, 10.2, 10.0, 10.0),
              bar(3, 10.0, 10.02, 9.5, 10.01)]
        self.assertTrue(candles.hammer(bs, 3))


class Risk(unittest.TestCase):
    def test_risk_one_percent_including_costs(self):
        p = Params()
        for price in (5.0, 27.4, 63.1, 95.0, 150.0):
            q = position_size(1000, 1000, price, p)
            stop = price * 0.95
            loss = q * (price - stop * (1 - p.slippage_pct / 100)) + q * price * p.cost_rate + q * stop * p.cost_rate
            self.assertLessEqual(loss, 10.0 + 1e-9, price)
            self.assertLessEqual(q * price, 200.0)
            self.assertGreater(q * price, 185.0 - price)  # ≈ 18.5% من المحفظة ناقص كسر سهم

    def test_expensive_stock_skipped(self):
        self.assertEqual(position_size(1000, 1000, 250.0, Params()), 0)


class EngineRules(unittest.TestCase):
    def _open(self, eng, sym="1111", entry=10.0):
        from trader.strategy import Position
        eng.positions[sym] = Position(sym, 18, entry, T0, stop=entry * 0.95, target=entry * 1.015,
                                      entry_cost=0.3, reason="test", last_price=entry)
        eng.cash -= 18 * entry

    def test_stop_loss_and_gap(self):
        p = Params(slippage_pct=0)
        eng = Engine(p)
        self._open(eng)
        bs = [bar(0, 10, 10, 10, 10), bar(1, 9.9, 9.95, 9.3, 9.6)]
        eng.on_bar("1111", bs, Indicators(bs, p), 1)
        t = eng.trades[-1]
        self.assertAlmostEqual(t["exit_price"], 9.5)
        self.assertIn("وقف الخسارة", t["exit_reason"])
        eng = Engine(p)
        self._open(eng)
        bs = [bar(0, 10, 10, 10, 10), bar(1, 9.2, 9.3, 9.0, 9.1)]
        eng.on_bar("1111", bs, Indicators(bs, p), 1)
        self.assertAlmostEqual(eng.trades[-1]["exit_price"], 9.2)
        self.assertIn("فجوة", eng.trades[-1]["exit_reason"])

    def test_time_and_session_exit(self):
        p = Params(slippage_pct=0, exit_below_ema=False, exit_on_bearish_pattern=False)
        eng = Engine(p)
        self._open(eng)
        bs = [bar(i, 10, 10.05, 9.98, 10.01) for i in range(8)]
        ind = Indicators(bs, p)
        for i in range(1, 8):
            eng.on_bar("1111", bs, ind, i)
            if eng.trades:
                break
        self.assertIn("مدة الاحتفاظ", eng.trades[-1]["exit_reason"])
        self.assertEqual(eng.trades[-1]["hold_min"], 30)

    def test_no_overnight(self):
        src = DemoSource()
        series = {s: src.fetch(s, 5)[0] for s in ("2222", "1120", "2010")}
        r = run_backtest(series, Params(max_hold_min=300, take_profit_pct=50), src.info())
        for t in r["trades"]:
            self.assertEqual(t["entry_time"][:10], t["exit_time"][:10])
            self.assertLessEqual(t["exit_time"][11:], "15:00")
            self.assertGreaterEqual(t["entry_time"][11:], "10:05")
        self.assertLessEqual(r["metrics"]["largest_loss_pct_of_equity"], 1.0)

    def test_entry_is_next_bar_open(self):
        src = DemoSource()
        series = {"2222": src.fetch("2222", 5)[0]}
        eng = Engine(Params())
        bars = series["2222"]
        ind = Indicators(bars, eng.p)
        for i in range(len(bars)):
            eng.on_bar("2222", bars, ind, i)
        sigs = [e for e in eng.events if e["type"] == "signal"]
        ents = [e for e in eng.events if e["type"] == "entry"]
        self.assertTrue(ents)
        by_ts = {b.ts: k for k, b in enumerate(bars)}
        for e in ents:
            k = by_ts[e["ts"]]
            self.assertTrue(any(s["ts"] == bars[k - 1].ts for s in sigs))
            self.assertAlmostEqual(e["price"], round(bars[k].open * 1.0005, 4), places=3)


class Sources(unittest.TestCase):
    def test_yahoo_parse(self):
        payload = {"chart": {"result": [{"meta": {"currency": "SAR", "regularMarketPrice": 25.1},
                   "timestamp": [T0, T0 + 300, T0 - 3600],
                   "indicators": {"quote": [{"open": [25, None, 1], "high": [25.2, 1, 1], "low": [24.9, 1, 1],
                                             "close": [25.1, 1, 1], "volume": [100, 1, 1]}]}}], "error": None}}
        bars, info = YahooSource().parse(payload, "2222")
        self.assertEqual(len(bars), 1)  # None تُستبعد، وما قبل 10:00 يُستبعد
        self.assertTrue(info["real"])
        with self.assertRaises(DataError):
            YahooSource().parse({"chart": {"error": {"description": "No data found"}}}, "9999")

    def test_demo_is_labelled_synthetic(self):
        self.assertFalse(DemoSource().info()["real"])
        self.assertIn("اصطناعية", DemoSource().info()["label"])

    def test_csv_and_resample(self):
        d = os.path.join(ROOT, "tests", "_tmp_csv")
        os.makedirs(d, exist_ok=True)
        try:
            with open(os.path.join(d, "2222.csv"), "w") as f:
                f.write("datetime,open,high,low,close,volume\n")
                for m in range(10):
                    f.write(f"2026-12-14 10:{m:02d},10,{10 + m / 100},9.9,{10 + m / 200},100\n")
            bars, info = CSVSource(d).fetch("2222", 5)
            self.assertEqual(len(bars), 2)
            self.assertEqual(bars[0].volume, 500)
            self.assertEqual(bars[0].dt.strftime("%H:%M"), "10:00")
            self.assertAlmostEqual(bars[1].high, 10.09)
        finally:
            shutil.rmtree(d)


class Alerts(unittest.TestCase):
    def test_telegram_and_webhook(self):
        cfg = {"alerts": {"types": ["entry"], "telegram": {"enabled": True, "bot_token": "T", "chat_id": "1"},
                          "webhook": {"enabled": True, "url": "https://example.invalid/hook"}}}
        hub = AlertHub(cfg)
        with mock.patch("urllib.request.urlopen") as uo:
            hub._send_external({"type": "entry", "time": "x", "text": "دخول"})
            self.assertEqual(uo.call_count, 2)
            self.assertIn("api.telegram.org/botT/sendMessage", uo.call_args_list[0][0][0].full_url)
        item = hub.push({"type": "signal", "text": "s"}, external=False)
        self.assertEqual(hub.since(item["id"] - 1)[0]["text"], "s")


@unittest.skipUnless(shutil.which("node"), "node غير مثبت")
class Parity(unittest.TestCase):
    """نسخة المتصفح (web/engine.js) تعطي نفس الصفقات بالضبط على نفس الشموع."""

    def test_python_js_same_trades(self):
        src = DemoSource()
        for tf in (5, 15, 30):
            series = {s: src.fetch(s, tf)[0] for s in ("2222", "1120", "2010", "7010")}
            py = run_backtest(series, Params(timeframe_min=tf), {})
            payload = json.dumps({"tf": tf, "series": {s: [b.to_dict() for b in bs] for s, bs in series.items()}})
            js = subprocess.run(["node", "-e", """
const S=require(process.argv[1]);let d='';process.stdin.on('data',c=>d+=c).on('end',()=>{
const x=JSON.parse(d);const r=S.backtest(x.series,{timeframe_min:x.tf},{});
process.stdout.write(JSON.stringify({m:r.metrics,t:r.trades.map(t=>[t.symbol,t.entry_ts,t.exit_ts,t.qty,t.pnl])}));});
""", os.path.join(ROOT, "web", "engine.js")], input=payload, capture_output=True, text=True, check=True)
            out = json.loads(js.stdout)
            self.assertEqual([[t["symbol"], t["entry_ts"], t["exit_ts"], t["qty"], t["pnl"]] for t in py["trades"]], out["t"], tf)
            self.assertEqual(py["metrics"]["final_equity"], out["m"]["final_equity"])


if __name__ == "__main__":
    unittest.main()
