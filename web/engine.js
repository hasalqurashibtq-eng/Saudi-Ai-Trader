/* Saudi AI Trader V4 — محرك الاستراتيجية والتداول الورقي (نسخة المتصفح).
 * مطابق لمنطق trader/strategy.py و trader/backtest.py (يُختبر التطابق في tests/test_parity.py).
 * لا يرسل أي أمر حقيقي. */
(function (root) {
  "use strict";
  const TZ = 3 * 3600; // الرياض UTC+3 بدون توقيت صيفي
  const minuteOfDay = ts => Math.floor((((ts + TZ) % 86400) + 86400) % 86400 / 60);
  const dayOf = ts => new Date((ts + TZ) * 1000).toISOString().slice(0, 10);
  const fmtTime = ts => new Date((ts + TZ) * 1000).toISOString().slice(0, 16).replace("T", " ");
  const hm = s => { const [h, m] = s.split(":").map(Number); return h * 60 + m; };

  const DEFAULTS = {
    timeframe_min: 5, initial_capital: 1000, risk_per_trade_pct: 1, stop_loss_pct: 5,
    take_profit_pct: 1.5, max_hold_min: 30, max_positions: 3, ema_fast: 20, ema_slow: 50,
    rsi_period: 14, rsi_min: 45, rsi_max: 70, volume_period: 20, volume_mult: 1,
    exit_on_bearish_pattern: true, exit_below_ema: true, session_start: "10:00",
    last_entry: "14:30", session_end: "15:00", commission_pct: 0.155, vat_pct: 15, slippage_pct: 0.05
  };
  const params = o => Object.assign({}, DEFAULTS, o || {});
  const costRate = p => p.commission_pct / 100 * (1 + p.vat_pct / 100);

  // ---------- مؤشرات ----------
  function ema(v, n) {
    const out = new Array(v.length).fill(null);
    if (n <= 0 || v.length < n) return out;
    const k = 2 / (n + 1); let s = 0;
    for (let i = 0; i < n; i++) s += v[i];
    let prev = s / n; out[n - 1] = prev;
    for (let i = n; i < v.length; i++) { prev = v[i] * k + prev * (1 - k); out[i] = prev; }
    return out;
  }
  function sma(v, n) {
    const out = new Array(v.length).fill(null); let s = 0;
    for (let i = 0; i < v.length; i++) { s += v[i]; if (i >= n) s -= v[i - n]; if (i >= n - 1) out[i] = s / n; }
    return out;
  }
  function rsi(c, n) {
    const out = new Array(c.length).fill(null);
    if (c.length <= n) return out;
    let g = 0, l = 0;
    for (let i = 1; i <= n; i++) { const d = c[i] - c[i - 1]; g += Math.max(d, 0); l += Math.max(-d, 0); }
    let ag = g / n, al = l / n;
    const val = (a, b) => b === 0 ? (a > 0 ? 100 : 50) : 100 - 100 / (1 + a / b);
    out[n] = val(ag, al);
    for (let i = n + 1; i < c.length; i++) {
      const d = c[i] - c[i - 1];
      ag = (ag * (n - 1) + Math.max(d, 0)) / n; al = (al * (n - 1) + Math.max(-d, 0)) / n;
      out[i] = val(ag, al);
    }
    return out;
  }
  function vwap(bars) {
    const out = new Array(bars.length).fill(null); let day = null, pv = 0, vol = 0;
    bars.forEach((b, i) => {
      const d = dayOf(b.ts); if (d !== day) { day = d; pv = 0; vol = 0; }
      const t = (b.high + b.low + b.close) / 3; pv += t * b.volume; vol += b.volume;
      out[i] = vol > 0 ? pv / vol : t;
    });
    return out;
  }
  function indicators(bars, p) {
    const c = bars.map(b => b.close);
    return { ema_fast: ema(c, p.ema_fast), ema_slow: ema(c, p.ema_slow), rsi: rsi(c, p.rsi_period),
             vwap: vwap(bars), vol_avg: sma(bars.map(b => b.volume), p.volume_period) };
  }

  // ---------- أنماط الشموع ----------
  const body = b => Math.abs(b.close - b.open), rng = b => Math.max(b.high - b.low, 1e-9);
  const upper = b => b.high - Math.max(b.open, b.close), lower = b => Math.min(b.open, b.close) - b.low;
  const bull = b => b.close > b.open, bear = b => b.close < b.open;
  const P = {
    hammer(bs, i) { if (i < 3) return false; const b = bs[i], bd = Math.max(body(b), 0.05 * rng(b));
      const drop = bs[i - 3].close > b.close || bs[i - 1].close < bs[i - 3].close;
      return lower(b) >= 2 * bd && upper(b) <= 0.6 * bd + 0.1 * rng(b) && drop; },
    bullish_engulfing(bs, i) { if (i < 1) return false; const p = bs[i - 1], c = bs[i];
      return bear(p) && bull(c) && c.close >= p.open && c.open <= p.close && body(c) > body(p); },
    piercing_line(bs, i) { if (i < 1) return false; const p = bs[i - 1], c = bs[i], mid = (p.open + p.close) / 2;
      return bear(p) && bull(c) && c.open <= p.close && mid < c.close && c.close < p.open; },
    morning_star(bs, i) { if (i < 2) return false; const a = bs[i - 2], b = bs[i - 1], c = bs[i];
      return bear(a) && body(a) > 0.5 * rng(a) && body(b) < 0.5 * body(a) && bull(c) && c.close > (a.open + a.close) / 2; },
    bearish_engulfing(bs, i) { if (i < 1) return false; const p = bs[i - 1], c = bs[i];
      return bull(p) && bear(c) && c.open >= p.close && c.close <= p.open && body(c) > body(p); },
    shooting_star(bs, i) { if (i < 3) return false; const b = bs[i], bd = Math.max(body(b), 0.05 * rng(b));
      return upper(b) >= 2 * bd && lower(b) <= 0.6 * bd + 0.1 * rng(b) && bs[i - 3].close < b.close; }
  };
  const BULL = [["bullish_engulfing", "ابتلاع شرائي"], ["hammer", "مطرقة"], ["piercing_line", "الخط الثاقب"], ["morning_star", "نجمة الصباح"]];
  const BEAR = [["bearish_engulfing", "ابتلاع بيعي"], ["shooting_star", "الشهاب"]];
  const detect = (bs, i, list) => list.filter(([k]) => P[k](bs, i)).map(([, ar]) => ar);

  function entrySignal(bars, ind, i, p) {
    const b = bars[i], m = minuteOfDay(b.ts);
    if (m < hm(p.session_start) + p.timeframe_min) return null;
    if (m + p.timeframe_min > hm(p.last_entry)) return null;
    const ef = ind.ema_fast[i], es = ind.ema_slow[i], r = ind.rsi[i], vw = ind.vwap[i], va = ind.vol_avg[i];
    if ([ef, es, r, vw, va].some(x => x === null)) return null;
    const pats = detect(bars, i, BULL);
    if (!pats.length) return null;
    if (!(ef > es && b.close > vw && p.rsi_min <= r && r <= p.rsi_max && va > 0 && b.volume >= va * p.volume_mult)) return null;
    return { patterns: pats, rsi: Math.round(r * 10) / 10,
      reason: "نمط " + pats.join(" + ") + ` | EMA${p.ema_fast}>EMA${p.ema_slow} | فوق VWAP | RSI ${Math.round(r)} | حجم مرتفع` };
  }

  function positionSize(equity, cash, entry, p) {
    if (entry <= 0) return 0;
    const stop = entry * (1 - p.stop_loss_pct / 100), slip = p.slippage_pct / 100, cr = costRate(p);
    const lossPerShare = (entry - stop * (1 - slip)) + entry * cr + stop * cr;
    const qty = Math.floor(equity * p.risk_per_trade_pct / 100 / lossPerShare);
    const byCash = Math.floor(cash / (entry * (1 + cr)));
    return Math.max(0, Math.min(qty, byCash));
  }

  class Engine {
    constructor(p, state) {
      this.p = params(p); this.cash = this.p.initial_capital; this.positions = {}; this.pending = {};
      this.trades = []; this.events = [];
      if (state) Object.assign(this, JSON.parse(JSON.stringify(state)));
    }
    state() { return { cash: this.cash, positions: this.positions, pending: this.pending, trades: this.trades }; }
    equity() { return this.cash + Object.values(this.positions).reduce((s, x) => s + x.qty * (x.last_price || x.entry_price), 0); }
    ev(type, symbol, ts, price, text, extra) {
      const e = Object.assign({ type, symbol, ts, time: fmtTime(ts), price: Math.round(price * 1e4) / 1e4, text }, extra || {});
      this.events.push(e); return e;
    }
    onBar(sym, bars, ind, i) {
      const p = this.p, b = bars[i], slip = p.slippage_pct / 100, cr = costRate(p), day = dayOf(b.ts);
      const pend = this.pending[sym]; delete this.pending[sym];
      if (pend && !this.positions[sym]) {
        if (pend.day !== day) this.ev("skip", sym, b.ts, b.open, "أُلغيت الإشارة: انتهت الجلسة قبل التنفيذ");
        else if (Object.keys(this.positions).length >= p.max_positions) this.ev("skip", sym, b.ts, b.open, "أُلغيت الإشارة: الحد الأقصى للمراكز المفتوحة");
        else {
          const entry = b.open * (1 + slip), qty = positionSize(this.equity(), this.cash, entry, p);
          if (qty < 1) this.ev("skip", sym, b.ts, entry, "أُلغيت الإشارة: السيولة أو حد المخاطرة لا يسمح بسهم واحد");
          else {
            const cost = qty * entry * cr; this.cash -= qty * entry + cost;
            const pos = { symbol: sym, qty, entry_price: entry, entry_ts: b.ts,
              stop: Math.round(entry * (1 - p.stop_loss_pct / 100) * 1e4) / 1e4,
              target: Math.round(entry * (1 + p.take_profit_pct / 100) * 1e4) / 1e4,
              entry_cost: cost, reason: pend.reason, last_price: b.open };
            this.positions[sym] = pos;
            this.ev("entry", sym, b.ts, entry, `دخول ورقي ${sym}: ${qty} سهم بسعر ${entry.toFixed(2)} | وقف ${pos.stop.toFixed(2)} | هدف ${pos.target.toFixed(2)}`,
              { qty, stop: pos.stop, target: pos.target, risk: Math.round(qty * (entry - pos.stop) * 100) / 100 });
          }
        }
      }
      const pos = this.positions[sym];
      if (pos) {
        let px = null, why = "";
        if (dayOf(pos.entry_ts) !== day) { px = b.open; why = "إغلاق مركز بقي من جلسة سابقة (انقطعت البيانات)"; }
        else if (b.open <= pos.stop) { px = b.open; why = "وقف الخسارة (فجوة سعرية تحت الوقف)"; }
        else if (b.low <= pos.stop) { px = pos.stop; why = "وقف الخسارة 5%"; }
        else if (b.open >= pos.target) { px = b.open; why = "جني الربح"; }
        else if (b.high >= pos.target) { px = pos.target; why = "جني الربح"; }
        else {
          const endOfBar = b.ts + p.timeframe_min * 60;
          const sessionOver = minuteOfDay(b.ts) + p.timeframe_min >= hm(p.session_end) || (i + 1 < bars.length && dayOf(bars[i + 1].ts) !== day);
          const bp = p.exit_on_bearish_pattern ? detect(bars, i, BEAR) : [];
          if (bp.length) { px = b.close; why = "نمط بيعي: " + bp.join(" + "); }
          else if (p.exit_below_ema && ind.ema_fast[i] !== null && b.close < ind.ema_fast[i]) { px = b.close; why = `إغلاق تحت المتوسط ${p.ema_fast}`; }
          else if (endOfBar - pos.entry_ts >= p.max_hold_min * 60) { px = b.close; why = `انتهاء مدة الاحتفاظ (${p.max_hold_min} دقيقة)`; }
          else if (sessionOver) { px = b.close; why = "نهاية الجلسة"; }
        }
        if (px !== null) {
          const atOpen = px === b.open && (why.includes("فجوة") || why.includes("جلسة سابقة") || b.open >= pos.target);
          this.close(pos, px * (1 - slip), b, why, atOpen ? b.ts : b.ts + p.timeframe_min * 60);
        } else pos.last_price = b.close;
      }
      if (!this.positions[sym] && !this.pending[sym]) {
        const sig = entrySignal(bars, ind, i, p);
        if (sig) {
          this.pending[sym] = { day, ts: b.ts, reason: sig.reason };
          this.ev("signal", sym, b.ts, b.close, `إشارة شراء ${sym} عند إغلاق ${b.close.toFixed(2)}: ${sig.reason} — التنفيذ الورقي عند افتتاح الشمعة التالية`, { detail: sig });
        }
      }
    }
    manualBuy(sym, bar, qty) {
      const p = this.p, cr = costRate(p);
      if (this.positions[sym]) throw new Error("لديك مركز مفتوح في هذا السهم");
      if (Object.keys(this.positions).length >= p.max_positions) throw new Error("وصلت للحد الأقصى للمراكز المفتوحة");
      const entry = bar.close * (1 + p.slippage_pct / 100), cap = positionSize(this.equity(), this.cash, entry, p);
      if (cap < 1) throw new Error("حد المخاطرة أو السيولة لا يسمح بسهم واحد من هذا السهم");
      qty = !qty || qty <= 0 ? cap : Math.min(Math.floor(qty), cap);
      const cost = qty * entry * cr; this.cash -= qty * entry + cost;
      const ts = bar.ts + p.timeframe_min * 60;
      const pos = { symbol: sym, qty, entry_price: entry, entry_ts: ts, stop: Math.round(entry * (1 - p.stop_loss_pct / 100) * 1e4) / 1e4,
        target: Math.round(entry * (1 + p.take_profit_pct / 100) * 1e4) / 1e4, entry_cost: cost, reason: "شراء يدوي", last_price: bar.close };
      this.positions[sym] = pos;
      return this.ev("entry", sym, ts, entry, `شراء ورقي يدوي ${sym}: ${qty} سهم بسعر ${entry.toFixed(2)} | وقف ${pos.stop.toFixed(2)} | هدف ${pos.target.toFixed(2)}` + (qty === cap ? ` (خُفّضت الكمية إلى حد المخاطرة ${cap})` : ""), { qty, stop: pos.stop, target: pos.target });
    }
    manualSell(sym, bar) {
      const pos = this.positions[sym]; if (!pos) throw new Error("لا تملك هذا السهم");
      this.close(pos, bar.close * (1 - this.p.slippage_pct / 100), bar, "بيع يدوي", Math.max(pos.entry_ts, bar.ts + this.p.timeframe_min * 60));
      return this.events[this.events.length - 1];
    }
    close(pos, price, b, why, exitTs) {
      const p = this.p, cr = costRate(p); exitTs = exitTs == null ? b.ts + p.timeframe_min * 60 : exitTs;
      const exitCost = pos.qty * price * cr; this.cash += pos.qty * price - exitCost;
      const pnl = pos.qty * (price - pos.entry_price) - pos.entry_cost - exitCost, inv = pos.qty * pos.entry_price;
      this.trades.push({ symbol: pos.symbol, qty: pos.qty, entry_ts: pos.entry_ts, entry_time: fmtTime(pos.entry_ts),
        entry_price: Math.round(pos.entry_price * 1e4) / 1e4, exit_ts: exitTs, exit_time: fmtTime(exitTs),
        exit_price: Math.round(price * 1e4) / 1e4, pnl: Math.round(pnl * 100) / 100,
        pnl_pct: inv ? Math.round(pnl / inv * 1e4) / 100 : 0, hold_min: Math.max(0, Math.round((exitTs - pos.entry_ts) / 60)),
        exit_reason: why, entry_reason: pos.reason });
      delete this.positions[pos.symbol];
      this.ev("exit", pos.symbol, exitTs, price, `خروج ورقي ${pos.symbol}: ${pos.qty} سهم بسعر ${price.toFixed(2)} | ${why} | ${pnl >= 0 ? "ربح" : "خسارة"} ${pnl.toFixed(2)} ريال`, { pnl: Math.round(pnl * 100) / 100, reason: why });
    }
  }

  function backtest(series, pIn, info) {
    const p = params(pIn), eng = new Engine(p), inds = {}, timeline = new Map(), last = {};
    for (const [s, bars] of Object.entries(series)) { if (!bars.length) continue; inds[s] = indicators(bars, p);
      bars.forEach((b, i) => { if (!timeline.has(b.ts)) timeline.set(b.ts, []); timeline.get(b.ts).push([s, i]); }); }
    const curve = [];
    for (const ts of [...timeline.keys()].sort((a, b) => a - b)) {
      for (const [s, i] of timeline.get(ts)) { eng.onBar(s, series[s], inds[s], i); last[s] = series[s][i].close; }
      curve.push([ts, eng.cash + Object.values(eng.positions).reduce((a, x) => a + x.qty * (last[x.symbol] ?? x.entry_price), 0)]);
    }
    for (const [s, pos] of Object.entries(eng.positions)) { const bs = series[s]; eng.close(pos, bs[bs.length - 1].close, bs[bs.length - 1], "نهاية بيانات الاختبار"); }
    if (curve.length) curve[curve.length - 1] = [curve[curve.length - 1][0], eng.cash];
    return summarize(eng, curve, series, p, info || {});
  }

  function summarize(eng, curve, series, p, info) {
    const t = eng.trades, wins = t.filter(x => x.pnl > 0), losses = t.filter(x => x.pnl <= 0);
    const gw = wins.reduce((a, x) => a + x.pnl, 0), gl = -losses.reduce((a, x) => a + x.pnl, 0);
    let peak = -Infinity, mdd = 0; for (const [, e] of curve) { peak = Math.max(peak, e); if (peak > 0) mdd = Math.max(mdd, (peak - e) / peak); }
    const all = Object.values(series).flat(), days = [...new Set(all.map(b => dayOf(b.ts)))].sort();
    const bh = Object.values(series).filter(b => b.length).map(b => (b[b.length - 1].close / b[0].open - 1) * 100);
    const reasons = {}; t.forEach(x => { const k = x.exit_reason.split(":")[0].split("(")[0].trim(); reasons[k] = (reasons[k] || 0) + 1; });
    const daily = {}; t.forEach(x => { const d = x.exit_time.slice(0, 10); daily[d] = (daily[d] || 0) + x.pnl; });
    let run = p.initial_capital, worst = 0; [...t].sort((a, b) => a.exit_ts - b.exit_ts).forEach(x => { if (run > 0) worst = Math.max(worst, -x.pnl / run * 100); run += x.pnl; });
    const r2 = v => Math.round(v * 100) / 100, final = eng.cash, step = Math.max(1, Math.floor(curve.length / 400));
    return { source: info, params: p, symbols: Object.keys(series).filter(s => series[s].length), bars: all.length,
      period: { from: days[0] || null, to: days[days.length - 1] || null, trading_days: days.length },
      metrics: { initial_capital: p.initial_capital, final_equity: r2(final), net_profit: r2(final - p.initial_capital),
        return_pct: r2((final / p.initial_capital - 1) * 100), trades: t.length, wins: wins.length, losses: losses.length,
        win_rate_pct: t.length ? Math.round(wins.length / t.length * 1000) / 10 : 0, profit_factor: gl > 0 ? r2(gw / gl) : null,
        avg_win: wins.length ? r2(gw / wins.length) : 0, avg_loss: losses.length ? r2(-gl / losses.length) : 0,
        expectancy: t.length ? Math.round((final - p.initial_capital) / t.length * 1000) / 1000 : 0, max_drawdown_pct: r2(mdd * 100),
        avg_hold_min: t.length ? Math.round(t.reduce((a, x) => a + x.hold_min, 0) / t.length * 10) / 10 : 0,
        largest_loss_pct_of_equity: r2(worst), buy_hold_avg_pct: bh.length ? r2(bh.reduce((a, b) => a + b, 0) / bh.length) : null,
        profitable_days: Object.values(daily).filter(v => v > 0).length, losing_days: Object.values(daily).filter(v => v <= 0).length },
      exit_reasons: reasons, equity_curve: curve.filter((_, i) => i % step === 0).map(([ts, e]) => ({ ts, time: fmtTime(ts), equity: r2(e) })), trades: t };
  }

  // ---------- بيانات اصطناعية (ليست أسعارًا حقيقية) ----------
  function mulberry32(a) { return function () { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
  function demoBars(symbol, tf, nDays, endDate) {
    let seed = 0; for (const ch of "demo-" + symbol) seed = (seed * 31 + ch.charCodeAt(0)) | 0;
    const R = mulberry32(seed), gauss = s => { let u = 0, v = 0; while (u === 0) u = R(); v = R(); return s * Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); };
    let price = 20 + ([...symbol].reduce((a, c) => a + c.charCodeAt(0), 0) % 60);
    const end = Date.parse((endDate || new Date(Date.now() + TZ * 1000).toISOString().slice(0, 10)) + "T00:00:00Z") / 1000;
    const days = []; for (let d = end; days.length < (nDays || 40); d -= 86400) { const wd = new Date(d * 1000).getUTCDay(); if (wd <= 4) days.unshift(d); }
    const out = [];
    for (const d0 of days) {
      let drift = gauss(0.0004); price *= 1 + gauss(0.006); const vb = 20000 + R() * 40000; let cur = null;
      for (let m = 600; m < 900; m++) {
        if (R() < 0.02) drift = gauss(0.0004);
        const o = price, c = Math.max(0.5, o * (1 + drift + gauss(0.0012)));
        const h = Math.max(o, c) * (1 + Math.abs(gauss(0.0006))), l = Math.min(o, c) * (1 - Math.abs(gauss(0.0006)));
        const v = vb * (m < 620 || m > 880 ? 1.8 : 1) * (0.3 + R() * 1.5);
        const bucket = d0 - TZ + (600 + Math.floor((m - 600) / tf) * tf) * 60;
        const r = x => Math.round(x * 100) / 100;
        if (!cur || cur.ts !== bucket) { if (cur) out.push(cur); cur = { ts: bucket, open: r(o), high: r(h), low: r(l), close: r(c), volume: Math.round(v) }; }
        else { cur.high = Math.max(cur.high, r(h)); cur.low = Math.min(cur.low, r(l)); cur.close = r(c); cur.volume += Math.round(v); }
        price = c;
      }
      out.push(cur);
    }
    return out;
  }

  // ---------- قراءة CSV حقيقي ----------
  function parseCSV(text, tf) {
    const lines = text.replace(/^﻿/, "").split(/\r?\n/).filter(x => x.trim());
    const head = lines.shift().split(",").map(h => h.trim().toLowerCase());
    const idx = k => head.indexOf(k);
    const tcol = ["timestamp", "datetime", "date", "time"].find(k => idx(k) >= 0);
    if (!tcol || ["open", "high", "low", "close"].some(k => idx(k) < 0)) throw new Error("أعمدة CSV المطلوبة: datetime,open,high,low,close,volume");
    let bars = lines.map((ln, n) => {
      const c = ln.split(","), raw = c[idx(tcol)].trim();
      let ts;
      if (tcol === "timestamp") ts = Math.floor(Number(raw));
      else { const hasTz = /[zZ]|[+-]\d\d:?\d\d$/.test(raw); ts = Math.floor(Date.parse(raw.replace(" ", "T") + (hasTz ? "" : "+03:00")) / 1000); }
      const b = { ts, open: +c[idx("open")], high: +c[idx("high")], low: +c[idx("low")], close: +c[idx("close")], volume: idx("volume") >= 0 ? +c[idx("volume")] || 0 : 0 };
      if (!Number.isFinite(b.ts) || [b.open, b.high, b.low, b.close].some(x => !(x > 0))) throw new Error("صف غير صالح رقم " + (n + 2));
      return b;
    }).filter(b => { const m = minuteOfDay(b.ts); return m >= 600 && m < 900; }).sort((a, b) => a.ts - b.ts);
    if (bars.length > 1 && bars[1].ts - bars[0].ts < tf * 60) bars = resample(bars, tf);
    return bars;
  }
  function resample(bars, tf) {
    const out = []; let cur = null;
    for (const b of bars) {
      const m = minuteOfDay(b.ts), start = 600 + Math.floor((m - 600) / tf) * tf, bucket = b.ts - (m - start) * 60 - (b.ts % 60);
      if (!cur || cur.ts !== bucket) { if (cur) out.push(cur); cur = Object.assign({}, b, { ts: bucket }); }
      else { cur.high = Math.max(cur.high, b.high); cur.low = Math.min(cur.low, b.low); cur.close = b.close; cur.volume += b.volume; }
    }
    if (cur) out.push(cur);
    return out;
  }

  function quote(sym, bars, info) {
    if (!bars || !bars.length) return { symbol: sym, ok: false, error: "لا توجد بيانات بعد" };
    const last = bars[bars.length - 1], d = dayOf(last.ts), today = bars.filter(b => dayOf(b.ts) === d), prev = bars.filter(b => dayOf(b.ts) < d);
    const ref = prev.length ? prev[prev.length - 1].close : today[0].open;
    return { symbol: sym, ok: true, name: (info && info.name) || sym, price: last.close, time: fmtTime(last.ts), open: today[0].open,
      high: Math.max(...today.map(b => b.high)), low: Math.min(...today.map(b => b.low)), change: Math.round((last.close - ref) * 1e4) / 1e4,
      change_pct: ref ? Math.round((last.close / ref - 1) * 1e4) / 100 : 0, real: info ? info.real : false };
  }

  const api = { quote, DEFAULTS, params, costRate, ema, sma, rsi, vwap, indicators, detect, BULL, BEAR, entrySignal, positionSize,
    Engine, backtest, demoBars, parseCSV, resample, fmtTime, dayOf, minuteOfDay };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.SAT = api;
})(typeof self !== "undefined" ? self : this);
