"""اختبار تاريخي على مستوى المحفظة (عدة أسهم بنقد مشترك)، بنفس محرك التشغيل المباشر."""
from __future__ import annotations

import math
from typing import Dict, List, Sequence

from .models import Bar, fmt_time
from .strategy import Engine, Indicators, Params


def run_backtest(series: Dict[str, Sequence[Bar]], p: Params, source_info: dict = None) -> dict:
    errs = p.validate()
    if errs:
        raise ValueError("؛ ".join(errs))
    engine = Engine(p)
    inds = {s: Indicators(bars, p) for s, bars in series.items() if bars}
    # فهرس: لكل طابع زمني، أي سهم لديه شمعة وأين موقعها
    timeline: Dict[int, List[tuple]] = {}
    for s, bars in series.items():
        for i, b in enumerate(bars):
            timeline.setdefault(b.ts, []).append((s, i))
    equity_curve = []
    last_close: Dict[str, float] = {}
    for ts in sorted(timeline):
        for s, i in timeline[ts]:
            bars = series[s]
            engine.on_bar(s, bars, inds[s], i)
            last_close[s] = bars[i].close
        eq = engine.cash + sum(pos.qty * last_close.get(pos.symbol, pos.entry_price)
                               for pos in engine.positions.values())
        equity_curve.append((ts, eq))
    # إغلاق أي مركز متبقٍ عند آخر سعر (نادر لأن الاستراتيجية يومية)
    for sym, pos in list(engine.positions.items()):
        bars = series[sym]
        engine._close(pos, bars[-1].close, bars[-1], "نهاية بيانات الاختبار")
    if equity_curve:
        equity_curve[-1] = (equity_curve[-1][0], engine.cash)
    return summarize(engine, equity_curve, series, p, source_info or {})


def _max_drawdown(curve):
    peak = -math.inf
    mdd = 0.0
    for _, eq in curve:
        peak = max(peak, eq)
        if peak > 0:
            mdd = max(mdd, (peak - eq) / peak)
    return mdd * 100


def summarize(engine: Engine, curve, series, p: Params, info: dict) -> dict:
    trades = engine.trades
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gross_win = sum(t["pnl"] for t in wins)
    gross_loss = -sum(t["pnl"] for t in losses)
    final = engine.cash
    all_bars = [b for bars in series.values() for b in bars]
    days = sorted({b.day for b in all_bars})
    # شراء واحتفاظ متساوي الأوزان كمقارنة مرجعية
    bh = []
    for s, bars in series.items():
        if bars:
            bh.append((bars[-1].close / bars[0].open - 1) * 100)
    reasons: Dict[str, int] = {}
    for t in trades:
        key = t["exit_reason"].split(":")[0].split("(")[0].strip()
        reasons[key] = reasons.get(key, 0) + 1
    daily: Dict[str, float] = {}
    for t in trades:
        daily[t["exit_time"][:10]] = daily.get(t["exit_time"][:10], 0) + t["pnl"]
    max_loss_pct_equity = 0.0
    eq_running = p.initial_capital
    for t in sorted(trades, key=lambda x: x["exit_ts"]):
        if eq_running > 0:
            max_loss_pct_equity = max(max_loss_pct_equity, -t["pnl"] / eq_running * 100)
        eq_running += t["pnl"]
    step = max(1, len(curve) // 400)
    return {
        "source": info,
        "params": p.to_dict(),
        "symbols": [s for s, b in series.items() if b],
        "bars": len(all_bars),
        "period": {"from": days[0] if days else None, "to": days[-1] if days else None, "trading_days": len(days)},
        "metrics": {
            "initial_capital": p.initial_capital,
            "final_equity": round(final, 2),
            "net_profit": round(final - p.initial_capital, 2),
            "return_pct": round((final / p.initial_capital - 1) * 100, 2),
            "trades": len(trades),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_pct": round(len(wins) / len(trades) * 100, 1) if trades else 0.0,
            "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
            "avg_win": round(gross_win / len(wins), 2) if wins else 0.0,
            "avg_loss": round(-gross_loss / len(losses), 2) if losses else 0.0,
            "expectancy": round((final - p.initial_capital) / len(trades), 3) if trades else 0.0,
            "max_drawdown_pct": round(_max_drawdown(curve), 2),
            "avg_hold_min": round(sum(t["hold_min"] for t in trades) / len(trades), 1) if trades else 0.0,
            "largest_loss_pct_of_equity": round(max_loss_pct_equity, 2),
            "buy_hold_avg_pct": round(sum(bh) / len(bh), 2) if bh else None,
            "profitable_days": sum(1 for v in daily.values() if v > 0),
            "losing_days": sum(1 for v in daily.values() if v <= 0),
        },
        "exit_reasons": reasons,
        "equity_curve": [{"ts": ts, "time": fmt_time(ts), "equity": round(eq, 2)} for ts, eq in curve[::step]],
        "trades": trades,
    }


def format_report(r: dict) -> str:
    m = r["metrics"]
    src = r["source"]
    lines = [
        "=" * 60,
        "نتيجة الاختبار التاريخي — Saudi AI Trader V5",
        f"المصدر: {src.get('label', '?')}",
    ]
    if not src.get("real", True):
        lines.append("تنبيه: هذه بيانات اصطناعية، والنتائج لا تعني شيئًا عن السوق الحقيقي.")
    pr = r["period"]
    lines += [
        f"الأسهم: {', '.join(r['symbols'])} | الإطار: {r['params']['timeframe_min']} دقائق",
        f"الفترة: {pr['from']} إلى {pr['to']} ({pr['trading_days']} يوم تداول، {r['bars']} شمعة)",
        f"رأس المال: {m['initial_capital']:.2f} ← النهائي: {m['final_equity']:.2f} ريال ({m['return_pct']:+.2f}%)",
        f"عدد الصفقات: {m['trades']} | الرابحة: {m['wins']} | الخاسرة: {m['losses']} | نسبة النجاح: {m['win_rate_pct']}%",
        f"عامل الربح: {m['profit_factor']} | متوسط الربح: {m['avg_win']} | متوسط الخسارة: {m['avg_loss']}",
        f"أقصى تراجع: {m['max_drawdown_pct']}% | أكبر خسارة صفقة من المحفظة: {m['largest_loss_pct_of_equity']}%",
        f"متوسط مدة الصفقة: {m['avg_hold_min']} دقيقة | الشراء والاحتفاظ (متوسط): {m['buy_hold_avg_pct']}%",
        f"أسباب الخروج: {r['exit_reasons']}",
        "=" * 60,
    ]
    return "\n".join(lines)
