#!/usr/bin/env python3
"""Saudi AI Trader V5 — نقطة التشغيل الوحيدة.

  python3 run.py                 تشغيل الواجهة على http://localhost:8000 (ومن الآيفون على نفس الواي فاي)
  python3 run.py --backtest      اختبار تاريخي في الطرفية حسب config.json
  python3 run.py --test          تشغيل الاختبارات الآلية

تداول ورقي فقط. لا يرسل أي أمر لأي وسيط.
"""
import argparse
import json
import os
import secrets
import shutil
import socket
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

if sys.version_info < (3, 8):
    sys.exit("يتطلب Python 3.8 أو أحدث")

from trader.backtest import format_report, run_backtest  # noqa: E402
from trader.data import DataError, make_source, tradable_symbols  # noqa: E402
from trader.strategy import Params  # noqa: E402

CFG = os.path.join(ROOT, "config.json")


def load_config() -> dict:
    if not os.path.exists(CFG):
        shutil.copy(os.path.join(ROOT, "config.example.json"), CFG)
    with open(CFG, encoding="utf-8") as f:
        cfg = json.load(f)
    if not cfg.get("access_key"):
        cfg["access_key"] = secrets.token_urlsafe(9)
        with open(CFG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def main():
    ap = argparse.ArgumentParser(description="Saudi AI Trader V5 (تداول ورقي فقط)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--local", action="store_true", help="من هذا الجهاز فقط (بدون الآيفون)")
    ap.add_argument("--backtest", action="store_true")
    ap.add_argument("--source", choices=["yahoo", "csv", "demo"])
    ap.add_argument("--tf", type=int, choices=[5, 15, 30])
    ap.add_argument("--symbols", help="مثال: 2222,1120,2010")
    ap.add_argument("--days", type=int, default=59)
    ap.add_argument("--test", action="store_true")
    a = ap.parse_args()

    if a.test:
        suite = unittest.defaultTestLoader.discover(os.path.join(ROOT, "tests"))
        ok = unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful()
        sys.exit(0 if ok else 1)

    cfg = load_config()
    if a.source:
        cfg["source"] = a.source
    if a.symbols:
        cfg["symbols"] = [s.strip() for s in a.symbols.split(",") if s.strip()]
    if a.tf:
        cfg.setdefault("strategy", {})["timeframe_min"] = a.tf

    if a.backtest:
        p = Params.from_dict(cfg.get("strategy", {}))
        src = make_source(cfg)
        series = {}
        for s in tradable_symbols(cfg["symbols"]):
            try:
                series[s] = src.fetch(s, p.timeframe_min, a.days)[0]
                print(f"✓ {s}: {len(series[s])} شمعة")
            except DataError as e:
                print(f"✗ {s}: {e}")
        if not series:
            sys.exit("لا توجد بيانات. جرّب --source demo أو تحقق من الإنترنت.")
        r = run_backtest(series, p, src.info())
        print(format_report(r))
        os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
        out = os.path.join(ROOT, "reports", "last_backtest.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
        print("حُفظ التقرير الكامل في:", out)
        return

    from trader.server import App, serve
    app = App(cfg, CFG)
    host = "127.0.0.1" if a.local else "0.0.0.0"
    httpd = serve(app, host, a.port)
    key = cfg["access_key"]
    q = f"/?key={key}" if cfg.get("require_key", False) else ""
    print("=" * 62)
    print(" Saudi AI Trader V5 — تداول ورقي فقط (لا أوامر حقيقية)")
    print(f" المصدر: {make_source(cfg).info()['label']}")
    print(f" على هذا الجهاز:  http://localhost:{a.port}{q}")
    if not a.local:
        print(f" من الآيفون (نفس الواي فاي): http://{lan_ip()}:{a.port}{q}")
    if not cfg.get("require_key", False):
        print(" بدون مفتاح وصول (تجربة ورقية). لتشغيل المفتاح: \"require_key\": true في config.json")
    print(" للإيقاف: Ctrl+C")
    print("=" * 62)
    if cfg.get("autostart", True):
        app.runner.start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nتم الإيقاف.")
        app.runner.stop()


if __name__ == "__main__":
    main()
