#!/usr/bin/env python3
"""يبني صفحة واحدة مستقلة dist/saudi-ai-trader-v5.html (بدون خادم) من ملفات web/."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W = os.path.join(ROOT, "web")


def read(n):
    with open(os.path.join(W, n), encoding="utf-8") as f:
        return f.read()


html = read("index.html")
html = re.sub(r'<link rel="(manifest|apple-touch-icon|icon)"[^>]*>\n?', "", html)
html = html.replace('<link rel="stylesheet" href="style.css">', "<style>\n" + read("style.css") + "\n</style>")
html = html.replace('<script src="engine.js"></script>',
                    "<script>window.SAT_STANDALONE = true;</script>\n<script>\n" + read("engine.js") + "\n</script>")
html = html.replace('<script src="app.js"></script>', "<script>\n" + read("app.js") + "\n</script>")
SEARCH = ("Arabic paper-trading app for Saudi stocks that runs in the browser. It replays candlestick charts, "
          "flags entry and exit signals, manages a 1000 riyal practice portfolio with a 5% stop and 1% risk per trade, "
          "and runs a backtest. An analyze button builds a trade plan with entry, stop, targets, risk/reward and a historical hit rate. Dark mobile layout with a bottom tab bar, like a simple trading terminal. Demo data is synthetic.")
html = html.replace("</title>", '</title>\n<meta name="claude:search" content="' + SEARCH + '">', 1)
os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
out = os.path.join(ROOT, "dist", "saudi-ai-trader-v5.html")
with open(out, "w", encoding="utf-8") as f:
    f.write(html)
print(out, len(html) // 1024, "KB")
