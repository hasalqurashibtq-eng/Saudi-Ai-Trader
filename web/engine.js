/* Saudi AI Trader V5 — محرك الاستراتيجية والتداول الورقي (نسخة المتصفح).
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

  function positionSize(equity, cash, entry, p, stopIn) {
    if (entry <= 0) return 0;
    const stop = stopIn != null && stopIn > 0 && stopIn < entry ? stopIn : entry * (1 - p.stop_loss_pct / 100), slip = p.slippage_pct / 100, cr = costRate(p);
    const lossPerShare = (entry - stop * (1 - slip)) + entry * cr + stop * cr;
    const qty = Math.floor(equity * p.risk_per_trade_pct / 100 / lossPerShare);
    const byCash = Math.floor(cash / (entry * (1 + cr)));
    return Math.max(0, Math.min(qty, byCash));
  }

  const planCap = (equity, entry, p) => entry <= 0 ? 0 : Math.max(0, Math.floor(equity / Math.max(1, p.max_positions) / (entry * (1 + costRate(p)))));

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
        else if (b.low <= pos.stop) { px = pos.stop; why = pos.plan ? "وقف الخطة" : `وقف الخسارة ${p.stop_loss_pct}%`; }
        else if (b.open >= pos.target) { px = b.open; why = "جني الربح"; }
        else if (b.high >= pos.target) { px = pos.target; why = "جني الربح"; }
        else {
          const endOfBar = b.ts + p.timeframe_min * 60;
          const sessionOver = minuteOfDay(b.ts) + p.timeframe_min >= hm(p.session_end) || (i + 1 < bars.length && dayOf(bars[i + 1].ts) !== day);
          const bp = !pos.plan && p.exit_on_bearish_pattern ? detect(bars, i, BEAR) : [];
          if (pos.plan) { if (sessionOver) { px = b.close; why = "نهاية الجلسة"; } }
          else if (bp.length) { px = b.close; why = "نمط بيعي: " + bp.join(" + "); }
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
    manualBuy(sym, bar, qty, stop, target, ref) {
      const p = this.p, cr = costRate(p);
      if (this.positions[sym]) throw new Error("لديك مركز مفتوح في هذا السهم");
      if (Object.keys(this.positions).length >= p.max_positions) throw new Error("وصلت للحد الأقصى للمراكز المفتوحة");
      const entry = bar.close * (1 + p.slippage_pct / 100), plan = stop != null && target != null;
      if (plan) {
        stop = +stop; target = +target;
        if (ref > 0 && stop < ref && Math.abs(bar.close - ref) > 0.3 * (ref - stop))
          throw new Error(`تحرك السعر منذ التحليل (من ${ref.toFixed(2)} إلى ${bar.close.toFixed(2)}). أعد التحليل قبل الشراء`);
        if (!(stop < bar.close)) throw new Error("وقف الخطة يجب أن يكون تحت سعر الدخول");
        if (!(target > entry)) throw new Error("هدف الخطة يجب أن يكون فوق سعر الدخول");
        stop = Math.min(Math.max(stop, entry * (1 - p.stop_loss_pct / 100)), entry * 0.9995);
      } else { stop = entry * (1 - p.stop_loss_pct / 100); target = entry * (1 + p.take_profit_pct / 100); }
      let cap = positionSize(this.equity(), this.cash, entry, p, plan ? stop : null);
      if (plan) cap = Math.min(cap, planCap(this.equity(), entry, p));
      if (cap < 1) throw new Error("حد المخاطرة أو السيولة لا يسمح بسهم واحد من هذا السهم");
      const asked = qty && qty > 0 ? Math.floor(qty) : 0; qty = asked ? Math.min(asked, cap) : cap;
      const cost = qty * entry * cr; this.cash -= qty * entry + cost;
      const ts = bar.ts + p.timeframe_min * 60;
      const pos = { symbol: sym, qty, entry_price: entry, entry_ts: ts, stop: Math.round(stop * 1e4) / 1e4,
        target: Math.round(target * 1e4) / 1e4, entry_cost: cost, reason: plan ? "شراء بخطة التحليل" : "شراء يدوي", last_price: bar.close, plan };
      this.positions[sym] = pos;
      return this.ev("entry", sym, ts, entry, `${plan ? "شراء ورقي بخطة التحليل" : "شراء ورقي يدوي"} ${sym}: ${qty} سهم بسعر ${entry.toFixed(2)} | وقف ${pos.stop.toFixed(2)} | هدف ${pos.target.toFixed(2)}` + (asked > cap ? ` (خُفّضت الكمية إلى حد المخاطرة ${cap})` : ""), { qty, stop: pos.stop, target: pos.target });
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

  // ---------- تحليل السهم (مطابق لـ trader/analysis.py) ----------
  function atr(bars, n) {
    n = n || 14; const out = new Array(bars.length).fill(null);
    if (bars.length <= n) return out;
    const tr = [bars[0].high - bars[0].low];
    for (let i = 1; i < bars.length; i++) { const pc = bars[i - 1].close; tr.push(Math.max(bars[i].high - bars[i].low, Math.abs(bars[i].high - pc), Math.abs(bars[i].low - pc))); }
    let a = 0; for (let i = 1; i <= n; i++) a += tr[i]; a /= n; out[n] = a;
    for (let i = n + 1; i < bars.length; i++) { a = (a * (n - 1) + tr[i]) / n; out[i] = a; }
    return out;
  }
  function macd(c, f, sl, sg) {
    f = f || 12; sl = sl || 26; sg = sg || 9;
    const n = c.length, ef = ema(c, f), es = ema(c, sl), line = new Array(n).fill(null);
    for (let i = 0; i < n; i++) if (ef[i] !== null && es[i] !== null) line[i] = ef[i] - es[i];
    const first = line.findIndex(v => v !== null), sig = new Array(n).fill(null), hist = new Array(n).fill(null);
    if (first >= 0) { const s = ema(line.slice(first), sg); s.forEach((v, k) => { sig[first + k] = v; if (v !== null) hist[first + k] = line[first + k] - v; }); }
    return [line, sig, hist];
  }
  const AN = { MAX: 8, POS: 3, NEG: -2, W: 3, DAYS: 5 };
  const biasOf = sc => sc >= AN.POS ? "pos" : (sc <= AN.NEG ? "neg" : "neu");
  const f2 = x => x.toFixed(2), sg2 = (x, d) => (x >= 0 ? "+" : "-") + Math.abs(x).toFixed(d);
  const rnd = (x, d) => x == null ? null : Math.round(x * Math.pow(10, d)) / Math.pow(10, d);
  const r4 = x => rnd(x, 4);
  const cRate = p => p.commission_pct / 100 * (1 + p.vat_pct / 100);

  function anSeries(bars, p) {
    const c = bars.map(b => b.close), m = macd(c), s = { bars, ema_fast: ema(c, p.ema_fast), ema_slow: ema(c, p.ema_slow), rsi: rsi(c, p.rsi_period),
      vwap: vwap(bars), vol_avg: sma(bars.map(b => b.volume), p.volume_period), atr: atr(bars, 14), macd: m[0], macd_signal: m[1], macd_hist: m[2], days: [], day_hlc: {} };
    for (const b of bars) { const d = dayOf(b.ts), x = s.day_hlc[d];
      if (!x) { s.days.push(d); s.day_hlc[d] = [b.high, b.low, b.close, b.open]; } else { x[0] = Math.max(x[0], b.high); x[1] = Math.min(x[1], b.low); x[2] = b.close; } }
    const prev = {}; s.days.forEach((d, k) => prev[d] = k ? s.days[k - 1] : null);
    s.prev_day = bars.map(b => prev[dayOf(b.ts)]); s.dayIdx = {}; s.days.forEach((d, k) => s.dayIdx[d] = k);
    return s;
  }

  function anFactors(s, i, p, explain) {
    const b = s.bars[i], ef = s.ema_fast[i], es = s.ema_slow[i], r = s.rsi[i], vw = s.vwap[i], va = s.vol_avg[i], h = s.macd_hist[i];
    if ([ef, es, r, vw, va, h].some(x => x === null) || i < 10 || s.ema_slow[i - 10] === null || s.macd_hist[i - 1] === null) return [null, []];
    const out = []; let total = 0;
    const add = (key, name, sig, weight, value, text, why) => { total += sig * weight; if (explain) out.push({ key, name, signal: sig, weight, value, text, why }); };
    let sig, txt, val;
    const slope = (es - s.ema_slow[i - 10]) / es * 100;
    if (ef > es && slope > 0) { sig = 2; txt = "صاعد: المتوسط 20 فوق المتوسط 50، والمتوسط 50 يرتفع"; }
    else if (ef > es) { sig = 1; txt = "صاعد لكنه يتباطأ: المتوسط 20 فوق 50، والمتوسط 50 لا يرتفع"; }
    else if (slope < 0) { sig = -2; txt = "هابط: المتوسط 20 تحت المتوسط 50، والمتوسط 50 ينخفض"; }
    else { sig = -1; txt = "هابط لكنه يتحسن: المتوسط 20 تحت 50، والمتوسط 50 بدأ يستقر"; }
    add("trend", "الاتجاه", sig > 0 ? 1 : -1, Math.abs(sig), `EMA${p.ema_fast} ${f2(ef)} • EMA${p.ema_slow} ${f2(es)} • ميل ${sg2(slope, 2)}%`, txt,
      "الشراء مع الاتجاه أعلى احتمالًا من الشراء ضده. المتوسطان يلخصان اتجاه آخر ساعات التداول.");
    const gap = (b.close / vw - 1) * 100;
    add("vwap", "VWAP", b.close > vw ? 1 : -1, 1, `${f2(vw)} (${sg2(gap, 2)}%)`,
      b.close > vw ? "السعر فوق متوسط سعر اليوم المرجّح بالحجم: المشترون مسيطرون اليوم" : "السعر تحت متوسط سعر اليوم المرجّح بالحجم: البائعون مسيطرون اليوم",
      "VWAP هو متوسط السعر الذي تداولت به الأموال اليوم، والمؤسسات تقيس أداءها عليه.");
    if (r >= 50 && r <= 68) { sig = 1; txt = "زخم صاعد صحي، بعيد عن التشبع"; }
    else if (r > 68 && r <= 75) { sig = 0; txt = "مرتفع وقريب من التشبع الشرائي: الصعود ممكن لكن مساحته أقل"; }
    else if (r > 75) { sig = -1; txt = "تشبع شرائي: احتمال تراجع أو تهدئة قبل أي صعود جديد"; }
    else if (r >= 40) { sig = 0; txt = "محايد يميل للضعف"; }
    else if (r >= 30) { sig = -1; txt = "زخم هابط"; }
    else { sig = 0; txt = "تشبع بيعي: قد يرتد، لكن الارتداد عكس الاتجاه مخاطرة عالية"; }
    add("rsi", "RSI", sig, 1, r.toFixed(0), txt, "RSI يقيس قوة آخر 14 شمعة بين 0 و100. فوق 70 تشبع شرائي وتحت 30 تشبع بيعي.");
    const hp = s.macd_hist[i - 1];
    if (h > 0 && h >= hp) { sig = 1; txt = "إيجابي ويتسارع"; } else if (h > 0) { sig = 0; txt = "إيجابي لكنه يضعف"; }
    else if (h < hp) { sig = -1; txt = "سلبي ويتسارع هبوطًا"; } else { sig = 0; txt = "سلبي لكنه يتحسن"; }
    add("macd", "MACD", sig, 1, `هستوجرام ${sg2(h, 3)}`, txt, "MACD يقيس تسارع الحركة: تغيّر الهستوجرام يسبق غالبًا تغيّر السعر.");
    const ratio = va > 0 ? b.volume / va : 0;
    if (ratio >= 1.2 && b.close > b.open) { sig = 1; txt = "حجم أعلى من المعتاد مع شمعة صاعدة: شراء حقيقي"; }
    else if (ratio >= 1.2 && b.close < b.open) { sig = -1; txt = "حجم أعلى من المعتاد مع شمعة هابطة: بيع حقيقي"; }
    else { sig = 0; txt = "حجم عادي: لا تأكيد من السيولة"; }
    add("volume", "الحجم", sig, 1, `${ratio.toFixed(1)}× المتوسط`, txt, "الحركة التي يرافقها حجم كبير أصدق من الحركة بحجم ضعيف.");
    let bu = null, be = null;
    for (let j = i; j > Math.max(-1, i - 3); j--) { const pb = detect(s.bars, j, BULL), pr = detect(s.bars, j, BEAR);
      if (pr.length) { be = [pr, i - j]; break; } if (pb.length) { bu = [pb, i - j]; break; } }
    const ago = k => k === 0 ? "الشمعة الأخيرة" : `قبل ${k} شمعة`;
    if (bu) { sig = 1; txt = "نمط شرائي: " + bu[0].join("، "); val = ago(bu[1]); }
    else if (be) { sig = -1; txt = "نمط بيعي: " + be[0].join("، "); val = ago(be[1]); }
    else { sig = 0; txt = "لا نمط انعكاسي واضح في آخر 3 شموع"; val = "—"; }
    add("pattern", "أنماط الشموع", sig, 1, val, txt, "أنماط الانعكاس (الابتلاع، المطرقة، الشهاب…) تُظهر من فاز في المعركة بين المشترين والبائعين.");
    const pd = s.prev_day[i];
    if (pd) { const [ph, pl, pc] = s.day_hlc[pd];
      if (b.close > ph) { sig = 1; txt = "اخترق قمة الجلسة السابقة"; } else if (b.close < pl) { sig = -1; txt = "كسر قاع الجلسة السابقة"; } else { sig = 0; txt = "داخل نطاق الجلسة السابقة"; }
      val = `أعلى ${f2(ph)} • أدنى ${f2(pl)} • إغلاق ${f2(pc)}`; }
    else { sig = 0; txt = "لا توجد جلسة سابقة في البيانات"; val = "—"; }
    add("prevday", "نطاق الأمس", sig, 1, val, txt, "قمة وقاع الجلسة السابقة مستويات يراقبها كل المتداولين، واختراقها يجذب سيولة جديدة.");
    return [total, out];
  }
  const inEntryWindow = (b, p) => { const m = minuteOfDay(b.ts); return m >= hm(p.session_start) + p.timeframe_min && m + p.timeframe_min <= hm(p.last_entry); };

  function findLevels(s, i, a) {
    const bars = s.bars, di = s.dayIdx[dayOf(bars[i].ts)], keep = new Set(s.days.slice(Math.max(0, di - AN.DAYS + 1), di + 1)), raw = [];
    let lo = i; while (lo > 0 && keep.has(dayOf(bars[lo - 1].ts))) lo--;
    for (let j = Math.max(lo, AN.W); j <= i - AN.W; j++) {
      const win = bars.slice(j - AN.W, j + AN.W + 1);
      if (bars[j].high >= Math.max(...win.map(x => x.high))) raw.push([bars[j].high, "قمة سابقة", 1]);
      if (bars[j].low <= Math.min(...win.map(x => x.low))) raw.push([bars[j].low, "قاع سابق", 1]);
    }
    const pd = s.prev_day[i];
    if (pd) { const [ph, pl, pc] = s.day_hlc[pd]; raw.push([ph, "أعلى أمس", 2], [pl, "أدنى أمس", 2], [pc, "إغلاق أمس", 1]); }
    const d = dayOf(bars[i].ts), today = bars.slice(lo, i + 1).filter(x => dayOf(x.ts) === d);
    if (today.length >= 3) { const t = today.slice(0, -1); raw.push([Math.max(...t.map(x => x.high)), "أعلى اليوم", 1], [Math.min(...t.map(x => x.low)), "أدنى اليوم", 1], [today[0].open, "افتتاح اليوم", 1]); }
    raw.sort((x, y) => x[0] - y[0]);
    const tol = Math.max(0.25 * a, bars[i].close * 0.0015), L = [];
    for (const [price, name, w] of raw) {
      const last = L[L.length - 1];
      if (last && price - last.hi <= tol) { last.sum += price * w; last.w += w; last.hi = price; last.touches++; if (!last.names.includes(name)) last.names.push(name); }
      else L.push({ sum: price * w, w, hi: price, touches: 1, names: [name] });
    }
    return L.map(x => ({ price: r4(x.sum / x.w), touches: x.touches, strength: x.w, label: x.names.slice(0, 3).join("، ") }));
  }
  const roundTrip = (e, x, p) => (e + x) * cRate(p);
  function riskReward(entry, stop, target, p) {
    const slip = p.slippage_pct / 100, risk = (entry - stop * (1 - slip)) + roundTrip(entry, stop, p);
    const reward = target * (1 - slip) - entry - roundTrip(entry, target, p);
    return risk > 0 ? rnd(Math.max(0, reward) / risk, 2) : 0;
  }
  function stopTargets(entry, levels, a, p) {
    const floor = entry * (1 - p.stop_loss_pct / 100);
    const sup = levels.filter(L => L.price < entry - 0.3 * a).sort((x, y) => y.price - x.price);
    let tech, why;
    if (sup.length && entry - sup[0].price <= 3 * a) { tech = sup[0].price - 0.25 * a; why = `تحت الدعم ${f2(sup[0].price)} (${sup[0].label}) بهامش ربع ATR`; }
    else { tech = entry - 1.5 * a; why = "1.5 × ATR تحت الدخول (لا يوجد دعم قريب)"; }
    let stop = Math.min(tech, entry - Math.max(1.2 * a, entry * 0.006));
    if (stop < tech - 1e-9) why += "، ووُسّع ليبتعد عن تذبذب الشمعة المعتاد";
    if (stop < floor) { stop = floor; why = `حد البرنامج الأقصى للوقف ${p.stop_loss_pct}%`; }
    const R = entry - stop, above = levels.filter(L => L.price > entry + 0.2 * a).sort((x, y) => x.price - y.price), t = [];
    const forRr = k => { const cr = cRate(p), slip = p.slippage_pct / 100, risk = (entry - stop * (1 - slip)) + roundTrip(entry, stop, p);
      return (k * risk + entry * (1 + cr)) / (1 - slip - cr); };
    const t1 = above.find(L => L.price <= entry + 4 * R && riskReward(entry, stop, L.price, p) >= 1.0);
    if (t1) t.push({ price: t1.price, why: `مقاومة: ${t1.label}` }); else t.push({ price: forRr(1.5), why: "1.5 × المخاطرة بعد العمولة (لا مقاومة مناسبة)" });
    const obstacles = above.filter(L => L.price < t[0].price - 0.1 * a);
    const t2 = above.find(L => L.price > t[0].price + 0.5 * a && L.price <= entry + 6 * R && riskReward(entry, stop, L.price, p) >= 2.0);
    if (t2) t.push({ price: t2.price, why: `مقاومة: ${t2.label}` });
    else { const k = Math.max(2.5, riskReward(entry, stop, t[0].price, p) + 1); t.push({ price: forRr(k), why: `${k} × المخاطرة بعد العمولة` }); }
    for (const x of t) { x.pct = rnd((x.price / entry - 1) * 100, 2); x.rr = riskReward(entry, stop, x.price, p); x.price = r4(x.price); }
    return [stop, why, t, obstacles];
  }
  function simulate(s, scores, bucket, stopPct, tgtPct, p, end) {
    const bars = s.bars; let wins = 0, losses = 0, flats = 0, fr = 0, j = 0;
    while (j < end - 1) {
      const sc = scores[j];
      if (sc === null || !inEntryWindow(bars[j], p) || (bucket && biasOf(sc) !== bucket) || dayOf(bars[j + 1].ts) !== dayOf(bars[j].ts)) { j++; continue; }
      const e = bars[j + 1].open, st = e * (1 - stopPct / 100), tg = e * (1 + tgtPct / 100), d = dayOf(bars[j + 1].ts);
      let k = j + 1, res = null;
      while (k < end && dayOf(bars[k].ts) === d) { if (bars[k].low <= st) { res = "loss"; break; } if (bars[k].high >= tg) { res = "win"; break; } k++; }
      if (res === null) { if (k >= end) break; k--; flats++; fr += (bars[k].close / e - 1) * 100; }
      else if (res === "win") wins++; else losses++;
      j = k + 1;
    }
    const n = wins + losses + flats;
    return { n, wins, losses, flats, hit_pct: n ? rnd(wins / n * 100, 1) : null, stop_pct: n ? rnd(losses / n * 100, 1) : null, flat_avg_pct: flats ? rnd(fr / flats, 2) : null };
  }
  function anMarket(nowTs, last) {
    if (nowTs == null) return { open: null, text: "" };
    const wd = new Date((nowTs + TZ) * 1000).getUTCDay(), m = minuteOfDay(nowTs), open = wd <= 4 && m >= 600 && m < 900;
    const stale = Math.round((Date.parse(dayOf(nowTs)) - Date.parse(dayOf(last.ts))) / 864e5);
    return { open, stale_days: stale, text: open ? "السوق مفتوح" : "السوق مغلق الآن: الخطة تخص الجلسة القادمة وقد يفتح السهم بفجوة" };
  }

  function analyze(bars, pIn, equity, cash, info, nowTs, symbol) {
    const p = params(pIn); info = info || {}; symbol = symbol || "";
    const n = bars.length, need = Math.max(p.ema_slow + 12, 60);
    if (n < need) throw new Error(`البيانات قليلة للتحليل: ${n} شمعة، والمطلوب ${need} على الأقل`);
    const s = anSeries(bars, p), i = n - 1, b = bars[i], scores = bars.map((_, j) => anFactors(s, j, p, false)[0]);
    const [score, facts] = anFactors(s, i, p, true);
    if (score === null) throw new Error("المؤشرات لم تكتمل بعد لهذا السهم");
    const bias = biasOf(score), a = s.atr[i] || (b.high - b.low) || b.close * 0.003, st = Math.abs(score) / AN.MAX;
    const strengthTxt = st >= 0.6 ? "قوية" : (st >= 0.35 ? "متوسطة" : "ضعيفة");
    const levels = findLevels(s, i, a), px = b.close;
    const supports = levels.filter(L => L.price < px - 0.1 * a).sort((x, y) => y.price - x.price);
    const resist = levels.filter(L => L.price > px + 0.1 * a).sort((x, y) => x.price - y.price);
    const ef = s.ema_fast[i], vw = s.vwap[i];
    let pullback = null;
    for (const [v, nm] of [[vw, "VWAP"], [ef, `EMA${p.ema_fast}`]]) if (v !== null && px - 1.5 * a <= v && v < px - 0.05 * a)
      if (!pullback || v > pullback[0] || (v === pullback[0] && nm > pullback[1])) pullback = [v, nm];
    const rNow = s.rsi[i];
    let kind, entry, trigger, stop, stopWhy, targets, obstacles;
    if (bias === "pos") {
      if (rNow !== null && rNow > 72 && pullback) { kind = "pullback"; entry = pullback[0]; trigger = `انتظر تراجع السعر إلى ${f2(pullback[0])} (${pullback[1]}) ثم ادخل؛ RSI مرتفع ومطاردة السعر الآن مكلفة`; }
      else { kind = "now"; entry = px; trigger = "الدخول عند افتتاح الشمعة التالية قرب سعر آخر إغلاق"; }
      [stop, stopWhy, targets, obstacles] = stopTargets(entry, levels, a, p);
      if (obstacles.length) {
        const bl = obstacles[0]; kind = "breakout"; entry = bl.price + 0.1 * a;
        trigger = `الاتجاه إيجابي لكن المقاومة ${f2(bl.price)} (${bl.label}) قريبة. الشراء بعد إغلاق شمعة فوقها`;
        [stop, stopWhy, targets, obstacles] = stopTargets(entry, levels, a, p);
      }
    } else if (bias === "neu") {
      const ref = resist.length && resist[0].price <= px + 2.5 * a ? resist[0] : null;
      const lvl = ref ? ref.price : Math.max(...bars.slice(Math.max(0, i - 11), i + 1).map(x => x.high));
      entry = lvl + 0.1 * a; kind = "breakout";
      trigger = `لا دخول الآن. الشراء فقط إذا أغلقت شمعة فوق ${f2(lvl)} (${ref ? ref.label : "أعلى آخر 12 شمعة"})`;
      [stop, stopWhy, targets, obstacles] = stopTargets(entry, levels, a, p);
    } else { kind = "none"; entry = px; trigger = ""; [stop, stopWhy, targets, obstacles] = stopTargets(entry, levels, a, p); }
    const rr1 = targets[0].rr, stopPct = (1 - stop / entry) * 100, tgtPct = targets[0].pct;
    const hist = simulate(s, scores, bias, stopPct, tgtPct, p, i + 1), base = simulate(s, scores, null, stopPct, tgtPct, p, i + 1);
    const breakeven = rr1 > 0 ? rnd(100 / (1 + rr1), 1) : null, expR = hist.n ? rnd((hist.wins * rr1 - hist.losses) / hist.n, 2) : null, reliable = hist.n >= 12;
    const slip = p.slippage_pct / 100, qty = Math.min(positionSize(equity, cash, entry * (1 + slip), p, stop), planCap(equity, entry * (1 + slip), p));
    const lossPs = (entry * (1 + slip) - stop * (1 - slip)) + roundTrip(entry, stop, p);
    const size = { qty, value: rnd(qty * entry, 2), pct_of_equity: equity ? rnd(qty * entry / equity * 100, 1) : 0,
      risk_sar: rnd(qty * lossPs, 2), risk_pct: equity ? rnd(qty * lossPs / equity * 100, 2) : 0,
      reward_sar: rnd(qty * (targets[0].price * (1 - slip) - entry * (1 + slip) - roundTrip(entry, targets[0].price, p)), 2),
      budget_sar: rnd(equity * p.risk_per_trade_pct / 100, 2), cap_sar: rnd(equity / Math.max(1, p.max_positions), 2), note: qty >= 1 ? "" : "سعر السهم أو السيولة لا يسمح بسهم واحد ضمن حد المخاطرة" };
    const costPct = rnd(2 * cRate(p) * 100 + 2 * p.slippage_pct, 2);
    let grade;
    if (bias === "neg") grade = "avoid";
    else if (rr1 < 1 || (reliable && expR !== null && expR <= 0)) grade = "weak";
    else if (bias === "pos" && rr1 >= 1.5 && !obstacles.length && (!reliable || (expR || 0) > 0.1)) grade = "good";
    else grade = "fair";
    const gradeTxt = { good: "فرصة جيدة", fair: "فرصة مقبولة", weak: "فرصة ضعيفة", avoid: "تجنّب الشراء الآن" }[grade];
    const plus = facts.filter(f => f.signal > 0).map(f => f.text), minus = facts.filter(f => f.signal < 0).map(f => f.text);
    const biasTxt = { pos: "إيجابي", neu: "محايد", neg: "سلبي" }[bias];
    let summary;
    if (bias === "pos") { summary = "العوامل تميل للشراء: " + plus.slice(0, 3).join("؛ ") + "."; if (minus.length) summary += " لكن انتبه: " + minus.slice(0, 2).join("؛ ") + "."; }
    else if (bias === "neu") summary = "الصورة غير محسومة: " + (plus.length ? plus.slice(0, 2).join("؛ ") : "لا عوامل شراء قوية") + (minus.length ? "، مقابل " + minus.slice(0, 2).join("؛ ") : "") + ". الأفضل انتظار تأكيد بالاختراق.";
    else summary = "العوامل تميل للبيع: " + minus.slice(0, 3).join("؛ ") + ". البرنامج يشتري فقط، فلا خطة شراء الآن.";
    if (bias !== "neg" && obstacles.length) summary += ` في الطريق مقاومة عند ${f2(obstacles[0].price)} (${obstacles[0].label}) قد توقف الصعود قبل الهدف الأول.`;
    const warnings = [], mk = anMarket(nowTs, b);
    if (info.real === false) warnings.push("بيانات اصطناعية: هذا التحليل لتجربة الواجهة فقط وليس عن سهم حقيقي");
    else if (info.delay && info.source === "yahoo") warnings.push(`الأسعار متأخرة ${info.delay}، فقد يكون السعر الفعلي الآن مختلفًا`);
    if (mk.open === false) warnings.push(mk.text);
    if (mk.stale_days && mk.stale_days > 4) warnings.push(`آخر شمعة عمرها ${mk.stale_days} أيام`);
    if (minuteOfDay(b.ts) + p.timeframe_min > hm(p.last_entry) && mk.open) warnings.push(`بعد ${p.last_entry} لا يدخل البرنامج صفقات جديدة، والجلسة تُغلق ${p.session_end}`);
    if (costPct >= stopPct * 0.4) warnings.push(`تكلفة الصفقة ذهابًا وإيابًا ≈ ${costPct}% وهي كبيرة مقارنة بالوقف ${stopPct.toFixed(2)}%`);
    if (qty < 1) warnings.push(size.note);
    if (!reliable) warnings.push(`عينة الحالات المشابهة صغيرة (${hist.n})، فنسبة النجاح التاريخية تقريبية جدًا`);
    return { version: 1, symbol, name: info.name || symbol, time: fmtTime(b.ts), ts: b.ts, timeframe: p.timeframe_min, price: r4(px),
      source: { source: info.source, label: info.label, real: info.real, delay: info.delay }, market: mk,
      bias, bias_text: biasTxt, score, max_score: AN.MAX, strength: strengthTxt, grade, grade_text: gradeTxt,
      headline: `${biasTxt} (${strengthTxt}) • ${gradeTxt}`, summary, factors: facts, atr: r4(a), atr_pct: rnd(a / px * 100, 2),
      levels: { supports: supports.slice(0, 3), resistances: resist.slice(0, 3) },
      plan: { kind, trigger, entry: r4(entry), stop: r4(stop), stop_pct: rnd(stopPct, 2), stop_why: stopWhy, targets, rr: rr1, cost_pct: costPct,
        obstacles: kind !== "none" ? obstacles.slice(0, 3).map(L => ({ price: L.price, label: L.label })) : [],
        pullback: pullback && kind === "now" ? { price: r4(pullback[0]), name: pullback[1] } : null,
        holder_stop: kind === "none" ? r4(stop) : null, reclaim: kind === "none" && resist.length ? r4(resist[0].price) : null },
      size, odds: { similar: hist, baseline: base, breakeven_pct: breakeven, expectancy_r: expR, reliable, days: s.days.length, from: s.days[0] || null, to: s.days[s.days.length - 1] || null },
      warnings, disclaimer: "رأي آلي مبني على مؤشرات فنية وأسعار متأخرة، وليس توصية استثمارية ولا ضمان ربح. التداول في البرنامج ورقي فقط." };
  }

  const api = { quote, DEFAULTS, params, costRate, ema, sma, rsi, vwap, indicators, detect, BULL, BEAR, entrySignal, positionSize,
    Engine, backtest, demoBars, parseCSV, resample, fmtTime, dayOf, minuteOfDay, atr, macd, analyze, planCap };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.SAT = api;
})(typeof self !== "undefined" ? self : this);
