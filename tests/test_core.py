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



class TasiIndex(unittest.TestCase):
    """مؤشر تاسي: يُقرأ ويُعرض فقط، ولا يُتداول عليه أبدًا."""
    PAYLOAD = {"chart": {"error": None, "result": [{
        "meta": {"symbol": "^TASI.SR", "regularMarketPrice": 9850.5, "chartPreviousClose": 9900.0,
                 "regularMarketTime": T0 + 3600},
        "timestamp": [T0, T0 + 300, T0 + 600],
        "indicators": {"quote": [{"close": [9890.0, None, 9850.5]}]}}]}}

    def test_parse_index(self):
        from trader.data import parse_index
        x = parse_index(self.PAYLOAD)
        self.assertTrue(x["ok"])
        self.assertFalse(x["traded"])
        self.assertEqual(x["level"], 9850.5)
        self.assertEqual(x["change"], -49.5)
        self.assertEqual(x["change_pct"], -0.5)
        self.assertEqual(x["spark"], [9890.0, 9850.5])

    def test_parse_index_error(self):
        from trader.data import parse_index
        with self.assertRaises(DataError):
            parse_index({"chart": {"error": {"description": "No data found"}}})

    def test_not_real_outside_yahoo(self):
        from trader.data import fetch_index
        for src in ("demo", "csv"):
            x = fetch_index({"source": src})
            self.assertFalse(x["ok"])
            self.assertFalse(x["real"])
            self.assertNotIn("level", x)

    def test_index_never_traded(self):
        import tempfile
        from trader.data import is_index_symbol, tradable_symbols
        from trader.live import LiveRunner
        from trader.server import merge_settings
        self.assertTrue(is_index_symbol("^TASI.SR"))
        self.assertTrue(is_index_symbol("tasi"))
        self.assertFalse(is_index_symbol("2222"))
        self.assertEqual(tradable_symbols(["2222", "^TASI.SR", "TASI", "1120"]), ["2222", "1120"])
        cfg = {"symbols": ["2222"]}
        merge_settings(cfg, {"symbols": ["2222", "^TASI.SR"]})
        self.assertEqual(cfg["symbols"], ["2222"])
        # حتى لو وُضع المؤشر يدويًا في config.json، لا يُجلب ولا يُتداول عليه
        cfg = {"source": "demo", "symbols": ["2222", "^TASI.SR"], "strategy": {"timeframe_min": 5}}
        with tempfile.TemporaryDirectory() as d:
            r = LiveRunner(cfg, os.path.join(d, "st.json"), AlertHub(cfg, []))
            for _ in range(3):
                r.poll()
            self.assertEqual(set(r.bars), {"2222"})
            self.assertEqual([q["symbol"] for q in r.quotes()], ["2222"])
            self.assertFalse(r.index_state()["ok"])
            self.assertTrue(all(not is_index_symbol(t["symbol"]) for t in r.engine.trades))


class OtherIndices(unittest.TestCase):
    """المؤشرات الأخرى: تُجرب صيغ الرمز، والمفقود يظهر "غير متاح" بدون أن يتعطل شيء."""
    def test_candidates_and_missing(self):
        import urllib.error
        from trader.data import INDICES, _NoData, fetch_indices, fetch_one_index, is_index_symbol, parse_index
        calls = []

        def getter(sym, code, name, timeout):
            calls.append(sym)
            if sym in ("^TASI.SR", "^MT30"):
                return parse_index(TasiIndex.PAYLOAD, code, name)
            raise _NoData()
        known = {}
        cfg = {"source": "yahoo"}
        out = fetch_indices(cfg, known, getter=getter)
        self.assertEqual([x["symbol"] for x in out], [c for c, _, _ in INDICES])
        self.assertTrue(out[0]["ok"] and out[1]["ok"])
        self.assertEqual(known["MT30"], "^MT30")
        self.assertTrue(all(x.get("missing") and not x["ok"] for x in out[2:]))
        self.assertTrue(all(not x["traded"] for x in out))
        calls.clear()
        fetch_one_index(cfg, "MT30", "x", ["^MT30.SR", "^MT30"], known, getter=getter)
        self.assertEqual(calls, ["^MT30"])  # الصيغة الناجحة تُجرب أولًا

        def offline(sym, code, name, timeout):
            raise urllib.error.URLError("no internet")
        x = fetch_one_index(cfg, "TBNI", "x", ["^TBNI.SR", "^TBNI"], {}, getter=offline)
        self.assertFalse(x["ok"])
        self.assertNotIn("missing", x)
        for code, _, _ in INDICES:
            self.assertTrue(is_index_symbol(code))


class AccessKey(unittest.TestCase):
    """المفتاح مطفأ افتراضيًا (تجربة ورقية)، ويعود إذا فُعّل require_key."""
    def test_key_optional(self):
        import tempfile
        import threading
        import urllib.error
        import urllib.request
        from trader import server
        with tempfile.TemporaryDirectory() as d:
            cfg = {"source": "demo", "symbols": ["2222"], "access_key": "abc", "strategy": {"timeframe_min": 5}}
            with mock.patch.object(server, "ROOT", d):
                app = server.App(cfg, os.path.join(d, "config.json"))
            httpd = server.serve(app, "127.0.0.1", 0)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{httpd.server_address[1]}/api/state?since=-1"
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with op.open(url, timeout=10) as r:
                    self.assertEqual(r.status, 200)
                cfg["require_key"] = True
                with self.assertRaises(urllib.error.HTTPError) as e:
                    op.open(url, timeout=10)
                self.assertEqual(e.exception.code, 401)
                with op.open(url + "&key=abc", timeout=10) as r:
                    self.assertEqual(r.status, 200)
            finally:
                httpd.shutdown()


class Analysis(unittest.TestCase):
    """زر «حلّل السهم»: خطة منطقية، بلا نظر للمستقبل، وبحدود المخاطرة."""

    def setUp(self):
        from trader import analysis
        self.an = analysis

    def test_plan_is_consistent(self):
        src = DemoSource()
        for sym in ("2222", "1120", "2010", "7010", "1180"):
            for tf in (5, 15, 30):
                bars, info = src.fetch(sym, tf)
                for cut in (len(bars), len(bars) - 23, len(bars) // 2):
                    p = Params(timeframe_min=tf)
                    r = self.an.analyze(bars[:cut], p, 1000, 1000, info, now_ts=bars[cut - 1].ts + 60, symbol=sym)
                    pl, z = r["plan"], r["size"]
                    t1, t2 = pl["targets"]
                    self.assertLess(pl["stop"], pl["entry"])
                    self.assertLess(pl["entry"], t1["price"])
                    self.assertLess(t1["price"], t2["price"])
                    self.assertGreaterEqual(t1["rr"], 1.0)          # الهدف الأول يغطي المخاطرة بعد العمولة
                    self.assertLessEqual(pl["stop_pct"], p.stop_loss_pct + 1e-9)
                    self.assertLessEqual(z["risk_sar"], 1000 * p.risk_per_trade_pct / 100 + 0.01)
                    self.assertLessEqual(z["value"], z["cap_sar"] + 1e-6)
                    self.assertTrue(-r["max_score"] <= r["score"] <= r["max_score"])
                    self.assertIn(r["bias"], ("pos", "neu", "neg"))
                    self.assertEqual(r["source"]["real"], False)
                    self.assertTrue(any("اصطناعية" in w for w in r["warnings"]))
                    self.assertEqual(len(r["factors"]), 7)

    def test_no_lookahead(self):
        bars = DemoSource().fetch("2222", 5)[0][:700]
        p = Params()
        full, part = self.an.Series(bars, p), self.an.Series(bars[:500], p)
        for i in (300, 420, 499):
            self.assertEqual(self.an.factors(full, i, p, True), self.an.factors(part, i, p, True))
            a = full.atr[i]
            self.assertEqual(self.an.find_levels(full, i, a), self.an.find_levels(part, i, a))

    def test_simulate_counts_target_before_stop(self):
        # يوم واحد: دخول عند 10.00 ثم صعود يلمس الهدف 2% قبل أي هبوط للوقف 1%
        bs = [bar(0, 10, 10.02, 9.98, 10.0)] + [bar(k, 10.0 + 0.03 * (k - 1), 10.03 + 0.03 * (k - 1), 9.995 + 0.03 * (k - 1), 10.03 + 0.03 * (k - 1)) for k in range(1, 12)]
        s = self.an.Series(bs, Params())
        scores = [1] * len(bs)
        p = Params(session_start="09:00", last_entry="15:00")
        res = self.an.simulate(s, scores, None, 1.0, 2.0, p, len(bs))
        self.assertEqual((res["wins"], res["losses"]), (1, 0))

    def test_plan_position_exits(self):
        p = Params()
        eng = Engine(p)
        bs = [bar(i, 10, 10.05, 9.95, 10.0) for i in range(3)]
        ev = eng.manual_buy("2222", bs[-1], 0, stop=9.9, target=10.3)
        pos = eng.positions["2222"]
        self.assertTrue(pos.plan)
        self.assertAlmostEqual(pos.stop, 9.9)
        self.assertLessEqual(pos.qty * pos.entry_price, 1000 / p.max_positions)
        ind = Indicators(bs + [bar(3, 10, 10.1, 9.95, 10.05)], p)
        # بعد 60 دقيقة بلا وقف ولا هدف يبقى المركز (لا خروج بالوقت لخطة التحليل)
        more = bs + [bar(i, 10.0, 10.1, 9.95, 10.0) for i in range(3, 20)]
        ind = Indicators(more, p)
        for i in range(3, 20):
            eng.on_bar("2222", more, ind, i)
        self.assertIn("2222", eng.positions)
        more.append(bar(20, 10.0, 10.35, 9.98, 10.2))
        eng.on_bar("2222", more, Indicators(more, p), 20)
        self.assertNotIn("2222", eng.positions)
        self.assertEqual(eng.trades[-1]["exit_reason"], "جني الربح")
        self.assertIn("بخطة التحليل", ev["text"])
        # إذا تحرك السعر كثيرًا منذ التحليل يُرفض الشراء ويُطلب تحليل جديد
        with self.assertRaises(ValueError):
            Engine(p).manual_buy("2010", bs[-1], 0, stop=9.5, target=11, ref=10.4)
        # الوقف الأبعد من 5% يُقرّب إلى حد البرنامج
        eng2 = Engine(p)
        eng2.manual_buy("1120", bs[-1], 0, stop=5.0, target=11)
        self.assertAlmostEqual(eng2.positions["1120"].stop, round(10 * 1.0005 * 0.95, 4))

    def test_api_analyze(self):
        import tempfile
        import threading
        import urllib.request
        from trader import server
        with tempfile.TemporaryDirectory() as d:
            cfg = {"source": "demo", "symbols": ["2222"], "strategy": {"timeframe_min": 15}}
            with mock.patch.object(server, "ROOT", d):
                app = server.App(cfg, os.path.join(d, "config.json"))
            httpd = server.serve(app, "127.0.0.1", 0)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with op.open(base + "/api/analyze?symbol=2222", timeout=20) as r:
                    j = json.loads(r.read().decode("utf-8"))
                self.assertEqual(j["symbol"], "2222")
                self.assertIn(j["plan"]["kind"], ("now", "pullback", "breakout", "none"))
                self.assertIn("holding", j)
            finally:
                httpd.shutdown()


@unittest.skipUnless(shutil.which("node"), "node غير مثبت")
class AnalysisParity(unittest.TestCase):
    """نسخة المتصفح من التحليل تعطي نفس النتيجة رقمًا برقم."""

    def test_python_js_same_analysis(self):
        from trader.analysis import analyze

        def norm(x):
            if isinstance(x, dict):
                return {k: norm(v) for k, v in x.items() if v is not None}
            if isinstance(x, list):
                return [norm(v) for v in x]
            return x
        src, cases, py = DemoSource(), [], []
        for sym in ("2222", "7010", "1180"):
            for tf in (5, 30):
                bars, info = src.fetch(sym, tf)
                for cut in (len(bars), len(bars) // 2):
                    b = bars[:cut]
                    py.append(norm(analyze(b, Params(timeframe_min=tf), 987.5, 700, info, b[-1].ts + 600, sym)))
                    cases.append({"tf": tf, "sym": sym, "now": b[-1].ts + 600, "info": info, "bars": [x.to_dict() for x in b]})
        js = subprocess.run(["node", "-e", """
const S=require(process.argv[1]);let d='';process.stdin.on('data',c=>d+=c).on('end',()=>{
const xs=JSON.parse(d);process.stdout.write(JSON.stringify(xs.map(x=>S.analyze(x.bars,{timeframe_min:x.tf},987.5,700,x.info,x.now,x.sym))));});
""", os.path.join(ROOT, "web", "engine.js")], input=json.dumps(cases), capture_output=True, text=True, check=True)
        out = [norm(x) for x in json.loads(js.stdout)]
        self.assertEqual(len(out), len(py))

        def same(a, b, path=""):
            if isinstance(a, dict):
                self.assertEqual(set(a), set(b), path)
                for k in a:
                    same(a[k], b[k], path + "." + k)
            elif isinstance(a, list):
                self.assertEqual(len(a), len(b), path)
                for k, (x, y) in enumerate(zip(a, b)):
                    same(x, y, f"{path}[{k}]")
            elif isinstance(a, (int, float)) and not isinstance(a, bool):
                self.assertAlmostEqual(a, b, places=6, msg=path)
            else:
                self.assertEqual(a, b, path)
        for a, b in zip(py, out):
            same(a, b)


if __name__ == "__main__":
    unittest.main()
