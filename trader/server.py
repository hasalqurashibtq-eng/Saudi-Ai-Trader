"""خادم ويب محلي (مكتبة بايثون القياسية فقط): يقدّم الواجهة + واجهة JSON.

الحماية: مفتاح الوصول (access_key) مطفأ افتراضيًا أثناء التجربة الورقية، بطلب المستخدم.
لتشغيله ضع "require_key": true في config.json، فتحتاج كل طلبات /api المفتاح
(الخادم مفتوح على شبكة الواي فاي المنزلية لتفتحه من الآيفون).
"""
from __future__ import annotations

import copy
import hmac
import json
import mimetypes
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .alerts import AlertHub
from .backtest import run_backtest
from .data import DataError, make_source, tradable_symbols
from .live import LiveRunner, market_status
from .models import fmt_time
from .strategy import Indicators, Params
from .analysis import analyze

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")
SECRET_FIELDS = (("alerts", "telegram", "bot_token"), ("alerts", "webhook", "url"))


def public_config(cfg: dict) -> dict:
    c = copy.deepcopy({k: v for k, v in cfg.items() if not k.startswith("_") and k != "access_key"})
    for path in SECRET_FIELDS:
        d = c
        for k in path[:-1]:
            d = d.get(k, {})
        if d.get(path[-1]):
            d[path[-1]] = "••••" + str(d[path[-1]])[-4:]
    return c


def merge_settings(cfg: dict, new: dict) -> None:
    allowed = {"symbols", "source", "csv_folder", "yahoo_suffix", "poll_seconds", "demo_speed_seconds", "history_days"}
    for k in allowed & new.keys():
        cfg[k] = new[k]
    if "symbols" in new:
        cfg["symbols"] = tradable_symbols(new["symbols"])  # المؤشر يُعرض فقط ولا يدخل قائمة التداول
    if isinstance(new.get("strategy"), dict):
        names = Params.__dataclass_fields__.keys()
        cfg.setdefault("strategy", {}).update({k: v for k, v in new["strategy"].items() if k in names})
    if isinstance(new.get("alerts"), dict):
        a = cfg.setdefault("alerts", {})
        if "types" in new["alerts"]:
            a["types"] = list(new["alerts"]["types"])
        for ch in ("telegram", "webhook"):
            if isinstance(new["alerts"].get(ch), dict):
                dst = a.setdefault(ch, {})
                for k, v in new["alerts"][ch].items():
                    if isinstance(v, str) and v.startswith("••••"):
                        continue  # قيمة مخفية لم تتغير
                    dst[k] = v


class App:
    def __init__(self, cfg: dict, cfg_path: str):
        self.cfg = cfg
        self.cfg_path = cfg_path
        state_path = os.path.join(ROOT, "data", "paper_state.json")
        history = []
        if os.path.exists(state_path):
            try:
                with open(state_path, encoding="utf-8") as f:
                    history = json.load(f).get("alerts", [])
            except (OSError, json.JSONDecodeError):
                history = []
        self.alerts = AlertHub(cfg, history)
        self.runner = LiveRunner(cfg, state_path, self.alerts)
        self.bt_lock = threading.Lock()
        self._an_cache = {}

    def save_cfg(self):
        tmp = self.cfg_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in self.cfg.items() if not k.startswith("_")}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.cfg_path)

    def state(self, since: int) -> dict:
        r = self.runner
        with r.lock:
            eng = r.engine
            positions = []
            for pos in eng.positions.values():
                d = pos.to_dict()
                last = pos.last_price or pos.entry_price
                d["unrealized"] = round(pos.qty * (last - pos.entry_price), 2)
                positions.append(d)
            src = make_source(self.cfg).info()
            market = market_status()
            if self.cfg.get("source") == "demo":
                last = max((b[-1].ts for b in r.bars.values() if b), default=None)
                market = {"open": r.running, "now": market["now"],
                          "text": "إعادة عرض بيانات اصطناعية" + (f" • {fmt_time(last)}" if last else "")}
            return {
                "mode": "server",
                "source": src,
                "market": market,
                "running": r.running,
                "last_poll": r.last_poll,
                "error": r.last_error,
                "alert_errors": list(self.alerts.last_errors),
                "symbols": self.cfg.get("symbols", []),
                "params": eng.p.to_dict(),
                "portfolio": {"initial": eng.p.initial_capital, "cash": round(eng.cash, 2),
                              "equity": round(eng.equity(), 2), "positions": positions,
                              "pending": eng.pending},
                "trades": eng.trades[-100:],
                "quotes": r.quotes(),
                "indices": r.indices_state(),
                "equity_history": r.equity_history[-500:],
                "alerts": self.alerts.since(since) if since >= 0 else self.alerts.recent(50),
                "config": public_config(self.cfg),
            }

    def candles(self, symbol: str, limit: int) -> dict:
        p = Params.from_dict(self.cfg.get("strategy", {}))
        bars = self.runner.bars.get(symbol)
        info = self.runner.info.get(symbol)
        if not bars:
            bars, info = make_source(self.cfg).fetch(symbol, p.timeframe_min, self.cfg.get("history_days", 10))
        ind = Indicators(bars, p)
        n = len(bars)
        s = max(0, n - limit)
        trades = [t for t in self.runner.engine.trades if t["symbol"] == symbol]
        return {
            "symbol": symbol, "info": info, "timeframe": p.timeframe_min,
            "bars": [b.to_dict() for b in bars[s:]],
            "ema_fast": ind.ema_fast[s:], "ema_slow": ind.ema_slow[s:], "vwap": ind.vwap[s:],
            "trades": trades[-50:],
        }

    def analyze(self, symbol: str) -> dict:
        """تحليل السهم: مع Yahoo نجلب 59 يومًا (أكبر عينة متاحة) لحساب نسب النجاح التاريخية،
        ونحتفظ بالنتيجة دقيقة واحدة حتى لا نكرر الطلب. الشمعة قيد التكوين أثناء الجلسة تُستبعد."""
        p = Params.from_dict(self.cfg.get("strategy", {}))
        src_kind = self.cfg.get("source")
        bars = info = None
        if src_kind == "yahoo":
            key = (symbol, p.timeframe_min)
            hit = self._an_cache.get(key)
            if hit and time.time() - hit[0] < 60:
                bars, info = hit[1], hit[2]
            else:
                try:
                    bars, info = make_source(self.cfg).fetch(symbol, p.timeframe_min, 59)
                    self._an_cache[key] = (time.time(), bars, info)
                except DataError:
                    bars = None
            if bars:
                mk = market_status()
                if mk["open"] and bars[-1].day == mk["now"][:10]:
                    bars = bars[:-1]
        if not bars:
            with self.runner.lock:
                bars = list(self.runner.bars.get(symbol) or [])
                info = self.runner.info.get(symbol)
        if not bars:
            bars, info = make_source(self.cfg).fetch(symbol, p.timeframe_min, self.cfg.get("history_days", 10))
        with self.runner.lock:
            eng = self.runner.engine
            equity, cash = eng.equity(), eng.cash
            holding = eng.positions.get(symbol)
            holding = holding.to_dict() if holding else None
        try:
            res = analyze(bars, p, equity, cash, info or {}, now_ts=int(time.time()), symbol=symbol)
        except ValueError as e:
            raise DataError(str(e)) from e
        res["holding"] = holding
        return res

    def backtest(self, body: dict) -> dict:
        cfg = dict(self.cfg)
        if body.get("source"):
            cfg["source"] = body["source"]
        strat = dict(self.cfg.get("strategy", {}))
        strat.update({k: v for k, v in (body.get("strategy") or {}).items() if k in Params.__dataclass_fields__})
        if body.get("timeframe"):
            strat["timeframe_min"] = int(body["timeframe"])
        p = Params.from_dict(strat)
        src = make_source(cfg)
        symbols = tradable_symbols(body.get("symbols") or cfg.get("symbols", []))
        days = int(body.get("days") or 59)
        series, errors = {}, []
        for s in symbols:
            try:
                series[s] = src.fetch(s, p.timeframe_min, days)[0]
            except DataError as e:
                errors.append(str(e))
        if not series:
            raise DataError("لا توجد بيانات للاختبار: " + " | ".join(errors))
        with self.bt_lock:
            res = run_backtest(series, p, src.info())
        res["errors"] = errors
        res["generated_at"] = fmt_time(int(time.time()))
        os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
        with open(os.path.join(ROOT, "reports", "last_backtest.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
        return res


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SaudiAITrader/5"

        def log_message(self, fmt, *args):  # إسكات سجل كل طلب
            pass

        def _json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authed(self, qs) -> bool:
            if not app.cfg.get("require_key", False):
                return True  # بدون مفتاح أثناء التجربة الورقية
            key = self.headers.get("X-Key") or (qs.get("key") or [""])[0]
            return hmac.compare_digest(str(key), str(app.cfg.get("access_key", "")))

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1_000_000:
                raise ValueError("الطلب كبير جدًا")
            raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")

        def do_GET(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if u.path.startswith("/api/"):
                if not self._authed(qs):
                    return self._json({"error": "مفتاح الوصول غير صحيح"}, 401)
                try:
                    if u.path == "/api/state":
                        return self._json(app.state(int((qs.get("since") or ["-1"])[0])))
                    if u.path == "/api/analyze":
                        sym = (qs.get("symbol") or [""])[0]
                        if not (sym.isdigit() and len(sym) == 4):
                            return self._json({"error": "رمز السهم يجب أن يكون 4 أرقام"}, 400)
                        return self._json(app.analyze(sym))
                    if u.path == "/api/candles":
                        sym = (qs.get("symbol") or [""])[0]
                        if not (sym.isdigit() and len(sym) == 4):
                            return self._json({"error": "رمز السهم يجب أن يكون 4 أرقام"}, 400)
                        return self._json(app.candles(sym, int((qs.get("limit") or ["240"])[0])))
                except DataError as e:
                    return self._json({"error": str(e)}, 502)
                return self._json({"error": "غير موجود"}, 404)
            return self._static(u.path)

        def do_POST(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if not self._authed(qs):
                return self._json({"error": "مفتاح الوصول غير صحيح"}, 401)
            try:
                body = self._body()
                if u.path == "/api/backtest":
                    return self._json(app.backtest(body))
                if u.path == "/api/control":
                    act = body.get("action")
                    if act == "start":
                        app.runner.start()
                    elif act == "stop":
                        app.runner.stop()
                    elif act == "reset":
                        app.runner.reset()
                    elif act == "poll":
                        app.runner.poll()
                    else:
                        return self._json({"error": "إجراء غير معروف"}, 400)
                    return self._json({"ok": True})
                if u.path == "/api/settings":
                    old_src = (app.cfg.get("source"), app.cfg.get("strategy", {}).get("timeframe_min"))
                    merge_settings(app.cfg, body)
                    syms = [s for s in app.cfg.get("symbols", []) if str(s).isdigit() and len(str(s)) == 4]
                    app.cfg["symbols"] = syms[:20]
                    errs = Params.from_dict(app.cfg.get("strategy", {})).validate()
                    if errs:
                        return self._json({"error": "؛ ".join(errs)}, 400)
                    app.save_cfg()
                    new_src = (app.cfg.get("source"), app.cfg.get("strategy", {}).get("timeframe_min"))
                    if new_src != old_src or "strategy" in body:
                        was = app.runner.running
                        app.runner.stop()
                        app.runner.reset()
                        if was:
                            time.sleep(0.2)
                            app.runner.start()
                    return self._json({"ok": True, "config": public_config(app.cfg)})
                if u.path == "/api/trade":
                    sym = str(body.get("symbol", ""))
                    if body.get("side") not in ("buy", "sell") or not (sym.isdigit() and len(sym) == 4):
                        return self._json({"error": "طلب تداول ورقي غير صالح"}, 400)
                    try:
                        stop, target = body.get("stop"), body.get("target")
                        plan = None
                        if stop is not None and target is not None:
                            plan = (float(stop), float(target), float(body.get("ref") or 0) or None)
                        ev = app.runner.manual(sym, body["side"], int(body.get("qty") or 0), plan)
                    except ValueError as e:
                        return self._json({"error": str(e)}, 400)
                    return self._json({"ok": True, "event": ev})
                if u.path == "/api/test-alert":
                    now = int(time.time())
                    app.alerts.push({"type": "test", "ts": now, "time": fmt_time(now),
                                     "text": "تنبيه تجريبي من Saudi AI Trader V5 — القناة تعمل"})
                    return self._json({"ok": True})
            except DataError as e:
                return self._json({"error": str(e)}, 502)
            except (ValueError, TypeError, json.JSONDecodeError) as e:
                return self._json({"error": f"طلب غير صالح: {e}"}, 400)
            return self._json({"error": "غير موجود"}, 404)

        def _static(self, path):
            if path in ("", "/"):
                path = "/index.html"
            full = os.path.normpath(os.path.join(WEB, path.lstrip("/")))
            if not full.startswith(WEB + os.sep) or not os.path.isfile(full):
                self.send_error(404)
                return
            with open(full, "rb") as f:
                data = f.read()
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if full.endswith(".webmanifest"):
                ctype = "application/manifest+json"
            self.send_response(200)
            self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith(("text/", "application/javascript", "application/manifest")) else ""))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def serve(app: App, host: str, port: int):
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    return httpd
