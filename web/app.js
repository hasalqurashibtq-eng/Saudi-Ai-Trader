/* Saudi AI Trader V4 — الواجهة. تعمل بوضعين:
 *  - وضع الخادم: عند فتحها من run.py (أسعار Yahoo الحقيقية المتأخرة أو CSV، تداول ورقي مستمر، تيليجرام).
 *  - وضع مستقل: داخل المتصفح فقط (بيانات اصطناعية واضحة أو ملفات CSV ترفعها أنت).
 * لا تُنفذ أي صفقة حقيقية في أي وضع. */
(() => {
  "use strict";
  const S = window.SAT;
  const $ = id => document.getElementById(id);
  const h = (tag, attrs, ...kids) => {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "class") el.className = v; else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (v !== false && v != null) el.setAttribute(k, v === true ? "" : v);
    }
    for (const c of kids.flat()) if (c != null && c !== false) el.append(c.nodeType ? c : document.createTextNode(String(c)));
    return el;
  };
  const fmt = (n, d = 2) => (n == null || isNaN(n)) ? "—" : Number(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  const sgn = n => (n > 0 ? "+" : "") + fmt(n);
  const cls = n => n > 0 ? "up" : n < 0 ? "down" : "";
  const store = { get(k, d) { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) : d; } catch (e) { return d; } },
                  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch (e) { return false; } } };
  const DEFAULT_SYMS = ["2222", "1120", "2010", "7010", "1180"];
  const todayRiyadh = () => new Date(Date.now() + 3 * 3600e3).toISOString().slice(0, 10);
  const LABELS = {
    demo: { real: false, kind: "synthetic", label: "بيانات اصطناعية للتجربة فقط — ليست أسعارًا حقيقية" },
    csv: { real: true, kind: "csv", label: "ملفات CSV من مصدرك — دقة الأسعار مسؤولية مصدر الملف" },
    yahoo: { real: true, kind: "real", label: "Yahoo Finance — أسعار حقيقية متأخرة نحو 15 دقيقة (مصدر غير رسمي)" }
  };

  // =============================================================== الوضع المستقل
  class LocalBackend {
    constructor() {
      this.mode = "local"; this.K = "sat4_local_v1";
      const st = store.get(this.K, null) || {};
      this.settings = Object.assign({ source: "demo", symbols: DEFAULT_SYMS.slice(), strategy: {}, speed: 1, day: todayRiyadh() }, st.settings || {});
      this.csv = store.get("sat4_csv_v1", {});
      if (this.settings.source === "csv" && !Object.keys(this.csv).length) this.settings.source = "demo";
      this.p = S.params(this.settings.strategy);
      this.engine = new S.Engine(this.p, st.engine);
      this.cursor = st.cursor || 0; this.eqHist = st.eqHist || []; this.alerts = st.alerts || []; this.nextId = st.nextId || 1;
      this.timer = null; this.cache = {}; this.error = "";
    }
    save() { store.set(this.K, { settings: this.settings, engine: this.engine.state(), cursor: this.cursor, eqHist: this.eqHist.slice(-1500), alerts: this.alerts.slice(-300), nextId: this.nextId }); }
    info() { return Object.assign({ source: this.settings.source }, LABELS[this.settings.source]); }
    bars(sym, tf) {
      const key = this.settings.source + sym + tf + this.settings.day;
      if (!this.cache[key]) {
        if (this.settings.source === "csv") { const b = this.csv[sym] || []; this.cache[key] = b.length > 1 && b[1].ts - b[0].ts < tf * 60 ? S.resample(b, tf) : b; }
        else this.cache[key] = S.demoBars(sym, tf, 40, this.settings.day);
      }
      return this.cache[key];
    }
    symbols() { return this.settings.source === "csv" ? this.settings.symbols.filter(s => this.csv[s]) : this.settings.symbols; }
    timeline() {
      // إعادة عرض آخر 3 جلسات شمعةً شمعة
      const tf = this.p.timeframe_min, all = new Set();
      const per = {}; for (const s of this.symbols()) { const b = this.bars(s, tf); per[s] = b; b.forEach(x => all.add(x.ts)); }
      const ts = [...all].sort((a, b) => a - b), days = [...new Set(ts.map(S.dayOf))];
      const startDay = days[Math.max(0, days.length - 3)], start = Math.max(Math.min(60, ts.length), ts.findIndex(t => S.dayOf(t) === startDay));
      return { ts: ts.slice(start), per };
    }
    replayTs() { const tl = this.timeline(); return this.cursor > 0 ? tl.ts[Math.min(this.cursor, tl.ts.length) - 1] : (tl.ts[0] || 0) - 1; }
    tick() {
      const tl = this.timeline();
      if (this.cursor >= tl.ts.length) { this.stop(); this.push({ type: "info", ts: tl.ts[tl.ts.length - 1] || 0, text: "انتهت إعادة العرض. اضغط «تصفير المحفظة» ثم «تشغيل» للإعادة." }); return; }
      const t = tl.ts[this.cursor]; let marks = 0;
      for (const [s, bars] of Object.entries(tl.per)) {
        const i = bars.findIndex(b => b.ts === t); if (i < 0) continue;
        if (!this["ind_" + s] || this["indLen_" + s] !== bars.length) { this["ind_" + s] = S.indicators(bars, this.p); this["indLen_" + s] = bars.length; }
        const before = this.engine.events.length;
        this.engine.onBar(s, bars, this["ind_" + s], i); marks++;
        this.engine.events.slice(before).forEach(e => this.push(e));
      }
      this.engine.events = this.engine.events.slice(-50);
      this.cursor++;
      this.eqHist.push({ ts: t, time: S.fmtTime(t), equity: Math.round(this.engine.equity() * 100) / 100 });
      this.save();
    }
    push(e) { const a = Object.assign({ time: S.fmtTime(e.ts || 0) }, e, { id: this.nextId++ }); this.alerts.push(a); }
    start() { if (!this.symbols().length) { this.error = "لا توجد أسهم لها بيانات. ارفع ملفات CSV أو اختر البيانات الاصطناعية."; return; }
      this.error = ""; if (!this.timer) this.timer = setInterval(() => this.tick(), Math.max(400, this.settings.speed * 1000)); this.tick(); }
    stop() { clearInterval(this.timer); this.timer = null; this.save(); }
    reset() { this.stop(); this.p = S.params(this.settings.strategy); this.engine = new S.Engine(this.p); this.cursor = 0; this.eqHist = [];
      Object.keys(this).filter(k => k.startsWith("ind")).forEach(k => delete this[k]);
      this.push({ type: "info", ts: Math.floor(Date.now() / 1000), text: `أُعيدت المحفظة الورقية إلى ${fmt(this.p.initial_capital, 0)} ريال` }); this.save(); }
    async state(since) {
      const e = this.engine, positions = Object.values(e.positions).map(p => Object.assign({}, p, { unrealized: Math.round(p.qty * ((p.last_price || p.entry_price) - p.entry_price) * 100) / 100 }));
      const tl = this.timeline(), rt = this.replayTs();
      return { mode: "local", source: this.info(), running: !!this.timer, error: this.error,
        market: { open: !!this.timer, text: this.cursor > 0 ? `إعادة عرض • ${S.fmtTime(rt)} (${Math.min(this.cursor, tl.ts.length)}/${tl.ts.length})` : "وضع إعادة العرض — ليس سوقًا مباشرًا" },
        symbols: this.settings.symbols, params: this.p, config: { source: this.settings.source, symbols: this.settings.symbols, strategy: this.p },
        portfolio: { initial: this.p.initial_capital, cash: e.cash, equity: e.equity(), positions, pending: e.pending },
        trades: e.trades.slice(-100), equity_history: this.eqHist.slice(-500), alerts: this.alerts.filter(a => a.id > since).slice(-100),
        quotes: this.settings.symbols.map(s => { const b = this.visibleBars(s); return S.quote(s, b, Object.assign({ name: this.settings.source === "demo" ? "سهم تجريبي " + s : s }, this.info())); }) };
    }
    visibleBars(sym) { const all = this.bars(sym, this.p.timeframe_min); if (this.cursor <= 0) return all; const rt = this.replayTs(); return all.filter(b => b.ts <= rt); }
    async trade(sym, side, qty) {
      const b = this.visibleBars(sym); if (!b.length) throw new Error("لا يوجد سعر لهذا السهم");
      const e = side === "buy" ? this.engine.manualBuy(sym, b[b.length - 1], qty) : this.engine.manualSell(sym, b[b.length - 1]);
      this.push(e); this.save(); return e;
    }
    async candles(sym, limit) {
      const all = this.bars(sym, this.p.timeframe_min); if (!all.length) throw new Error("لا توجد بيانات لهذا السهم");
      const bars = this.visibleBars(sym);
      const ind = S.indicators(bars, this.p), s = Math.max(0, bars.length - limit);
      return { symbol: sym, info: Object.assign({ name: this.settings.source === "demo" ? "سهم تجريبي " + sym : sym }, this.info()), timeframe: this.p.timeframe_min,
        bars: bars.slice(s), ema_fast: ind.ema_fast.slice(s), ema_slow: ind.ema_slow.slice(s), vwap: ind.vwap.slice(s), trades: this.engine.trades.filter(t => t.symbol === sym) };
    }
    async backtest(o) {
      const p = S.params(Object.assign({}, this.settings.strategy, { timeframe_min: +o.timeframe })), series = {};
      for (const s of o.symbols) { const b = this.bars(s, p.timeframe_min); if (b.length) { const cut = b[b.length - 1].ts - o.days * 86400; series[s] = b.filter(x => x.ts > cut); } }
      if (!Object.keys(series).length) throw new Error("لا توجد بيانات للأسهم المختارة");
      const r = S.backtest(series, p, this.info()); r.errors = o.symbols.filter(s => !series[s]).map(s => "لا بيانات للسهم " + s); return r;
    }
    async saveSettings(n) {
      if (n.strategy) { const p = S.params(Object.assign({}, this.settings.strategy, n.strategy)); const err = validate(p); if (err) throw new Error(err); }
      Object.assign(this.settings, n); this.cache = {}; this.reset(); return true;
    }
    addCSV(sym, bars) { this.csv[sym] = bars; if (!store.set("sat4_csv_v1", this.csv)) throw new Error("مساحة التخزين في المتصفح لا تكفي لهذا الملف"); this.cache = {}; }
  }

  // =============================================================== وضع الخادم
  class ServerBackend {
    constructor(key) { this.mode = "server"; this.key = key; }
    async req(path, body) {
      const r = await fetch(path, body ? { method: "POST", headers: { "X-Key": this.key, "Content-Type": "application/json" }, body: JSON.stringify(body) } : { headers: { "X-Key": this.key } });
      const j = await r.json().catch(() => ({ error: "رد غير مفهوم من الخادم" }));
      if (!r.ok) throw new Error(j.error || ("خطأ " + r.status)); return j;
    }
    state(since) { return this.req("api/state?since=" + since); }
    candles(sym, limit) { return this.req(`api/candles?symbol=${encodeURIComponent(sym)}&limit=${limit}`); }
    backtest(o) { return this.req("api/backtest", o); }
    start() { return this.req("api/control", { action: "start" }); }
    stop() { return this.req("api/control", { action: "stop" }); }
    reset() { return this.req("api/control", { action: "reset" }); }
    saveSettings(n) { return this.req("api/settings", n); }
    testAlert() { return this.req("api/test-alert", {}); }
    trade(symbol, side, qty) { return this.req("api/trade", { symbol, side, qty }); }
  }

  function validate(p) {
    if (![5, 15, 30].includes(+p.timeframe_min)) return "الإطار الزمني يجب أن يكون 5 أو 15 أو 30 دقيقة";
    if (!(p.stop_loss_pct > 0 && p.stop_loss_pct < 50)) return "نسبة وقف الخسارة غير صحيحة";
    if (!(p.risk_per_trade_pct > 0 && p.risk_per_trade_pct <= 5)) return "المخاطرة لكل صفقة بين 0 و 5%";
    if (!(p.initial_capital > 0)) return "رأس المال يجب أن يكون أكبر من صفر";
    if (p.max_hold_min < p.timeframe_min) return "مدة الاحتفاظ أقل من شمعة واحدة";
    return "";
  }

  async function pickBackend() {
    if (window.SAT_STANDALONE || !/^https?:$/.test(location.protocol)) return new LocalBackend();
    const qk = new URLSearchParams(location.search).get("key");
    if (qk) { store.set("sat4_key", qk); history.replaceState(null, "", location.pathname); }
    let key = qk || store.get("sat4_key", "");
    try {
      let r = await fetch("api/state?since=-1", { headers: { "X-Key": key } });
      if (r.status === 401) { key = (prompt("أدخل مفتاح الوصول الظاهر في نافذة التشغيل (access key):") || "").trim();
        r = await fetch("api/state?since=-1", { headers: { "X-Key": key } }); }
      if (r.ok) { store.set("sat4_key", key); return new ServerBackend(key); }
    } catch (e) { /* لا يوجد خادم */ }
    return new LocalBackend();
  }

  // =============================================================== الحالة والواجهة
  let B, ST = null, lastAlert = 0, chartSym = null, chartData = null, firstAlerts = true;
  const prefs = store.get("sat4_prefs", { sound: true });
  const toast = (text, type) => { const t = h("div", { class: "toast " + (type || "") }, text); $("toasts").append(t); setTimeout(() => t.remove(), 5200); };

  function beep(type) {
    if (!prefs.sound) return;
    try { const C = window.AudioContext || window.webkitAudioContext; if (!C) return; const a = beep.ctx || (beep.ctx = new C());
      const o = a.createOscillator(), g = a.createGain(); o.frequency.value = type === "exit" ? 520 : type === "entry" ? 880 : 700;
      g.gain.setValueAtTime(0.0001, a.currentTime); g.gain.exponentialRampToValueAtTime(0.2, a.currentTime + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, a.currentTime + 0.35);
      o.connect(g).connect(a.destination); o.start(); o.stop(a.currentTime + 0.4); } catch (e) { /* */ }
  }

  function onAlerts(list) {
    for (const a of list) {
      lastAlert = Math.max(lastAlert, a.id || 0);
      if (firstAlerts || !["signal", "entry", "exit", "test"].includes(a.type)) continue;
      toast(a.text, a.type); beep(a.type);
      if ("Notification" in window && Notification.permission === "granted" && document.hidden) {
        try { new Notification("Saudi AI Trader V4", { body: a.text, tag: "sat4-" + a.id }); } catch (e) { /* */ }
      }
      if (!$("tab-alerts").classList.contains("active")) $("alertDot").hidden = false;
    }
    firstAlerts = false;
    allAlerts = allAlerts.concat(list).slice(-300);
  }
  let allAlerts = [];

  function alertItem(a) {
    const icon = { signal: "🔔", entry: "🟢", exit: "🔴", skip: "⚪", info: "ℹ️", test: "🧪" }[a.type] || "•";
    return h("div", { class: "item" }, h("div", null, h("div", { class: "t" }, icon + " " + a.text), h("div", { class: "m" }, a.time || "")));
  }

  function render() {
    const s = ST; if (!s) return;
    const src = s.source || {};
    const badge = $("srcBadge"); badge.textContent = src.label || "—"; badge.className = "badge " + (src.kind || (src.real ? "real" : "synthetic"));
    if (src.source === "csv") badge.className = "badge csv";
    $("market").textContent = (s.market && s.market.text) || "";
    const pf = s.portfolio, pnl = pf.equity - pf.initial;
    $("equity").textContent = fmt(pf.equity) + " ريال";
    $("pnl").textContent = sgn(pnl) + " (" + sgn(pnl / pf.initial * 100).replace(/\.(\d\d)$/, ".$1") + "%)"; $("pnl").className = cls(pnl);
    $("cash").textContent = fmt(pf.cash); $("ntrades").textContent = s.trades.length;
    drawLine($("eqMini"), (s.equity_history || []).map(x => x.equity), pf.initial, true);
    $("runPill").textContent = s.running ? "يعمل" : "متوقف"; $("runPill").className = "pill" + (s.running ? " on" : "");
    $("runNote").textContent = s.mode === "server"
      ? (src.source === "demo" ? "الخادم يعيد عرض بيانات اصطناعية. " : "الخادم يجلب الشموع كل دقيقة ويتداول ورقيًا على الشموع المغلقة فقط. ") + (s.last_poll ? "آخر تحديث: " + s.last_poll : "")
      : "يعيد عرض آخر 3 جلسات شمعةً شمعة ويتداول عليها ورقيًا داخل المتصفح.";
    $("runErr").textContent = [s.error, ...(s.alert_errors || [])].filter(Boolean).join(" • ");
    const pos = $("positions"); pos.replaceChildren();
    if (!pf.positions.length) pos.append(h("div", { class: "empty" }, Object.keys(pf.pending || {}).length ? "إشارة بانتظار التنفيذ عند افتتاح الشمعة التالية: " + Object.keys(pf.pending).join("، ") : "لا توجد مراكز مفتوحة"));
    for (const p of pf.positions) pos.append(h("div", { class: "item" },
      h("div", null, h("div", { class: "t" }, `${p.symbol} • ${p.qty} سهم @ ${fmt(p.entry_price)}`), h("div", { class: "m" }, `وقف ${fmt(p.stop)} • هدف ${fmt(p.target)} • منذ ${S.fmtTime(p.entry_ts).slice(11)}`)),
      h("div", { class: "v " + cls(p.unrealized) }, sgn(p.unrealized))));
    renderQuotes(s);
    const lt = $("latest"); lt.replaceChildren();
    const recent = allAlerts.filter(a => ["signal", "entry", "exit"].includes(a.type)).slice(-5).reverse();
    if (!recent.length) lt.append(h("div", { class: "empty" }, s.running ? "لا توجد إشارات بعد. البرنامج يراقب الشموع." : "لا توجد إشارات بعد. اضغط «تشغيل».")); else recent.forEach(a => lt.append(alertItem(a)));
    const al = $("alertsList"); al.replaceChildren(); const rev = allAlerts.slice().reverse().slice(0, 150);
    if (!rev.length) al.append(h("div", { class: "empty" }, "لا توجد تنبيهات")); else rev.forEach(a => al.append(alertItem(a)));
    renderRules(s.params);
  }

  function renderQuotes(s) {
    const box = $("quotes"); if (box.contains(document.activeElement)) return; box.replaceChildren();
    const held = {}; s.portfolio.positions.forEach(p => held[p.symbol] = p);
    for (const q of s.quotes || []) {
      if (!q.ok) { box.append(h("div", { class: "quote" }, h("b", null, q.symbol), h("div", { class: "m err" }, q.error))); continue; }
      const qty = h("input", { type: "number", min: "1", inputmode: "numeric", placeholder: "تلقائي", "aria-label": "الكمية" });
      const pos = held[q.symbol];
      box.append(h("div", { class: "quote" },
        h("div", { class: "q-top" }, h("div", null, h("b", null, q.name), h("span", { class: "m" }, " " + q.symbol)), h("div", { class: "q-px " + cls(q.change) }, fmt(q.price))),
        h("div", { class: "m " + cls(q.change) }, `${sgn(q.change)} (${sgn(q.change_pct)}%) عن إغلاق اليوم السابق`),
        h("div", { class: "m" }, `افتتاح ${fmt(q.open)} • أعلى ${fmt(q.high)} • أدنى ${fmt(q.low)}`),
        h("div", { class: "m" }, `آخر شمعة مغلقة ${q.time}` + (q.real === false ? " • اصطناعي" : q.delay ? " • متأخر " + q.delay : "")),
        h("div", { class: "q-act" }, pos ? h("span", { class: "m" }, `تملك ${pos.qty}`) : qty,
          pos ? h("button", { class: "sell", onclick: () => manual(q.symbol, "sell") }, "بيع ورقي")
              : h("button", { class: "primary", onclick: () => manual(q.symbol, "buy", +qty.value || 0) }, "شراء ورقي"),
          h("button", { class: "ghost", onclick: () => { go("chart"); loadChart(q.symbol); } }, "الشارت"))));
    }
  }
  // نافذة تأكيد داخل الصفحة (confirm محجوب في بعض المتصفحات والإطارات)
  function ask(msg) {
    return new Promise(res => {
      const bg = document.createElement("div"); bg.className = "dlg-bg";
      const box = document.createElement("div"); box.className = "dlg"; box.setAttribute("role", "dialog");
      const p = document.createElement("p"); p.textContent = msg;
      const row = document.createElement("div"); row.className = "dlg-row";
      const ok = document.createElement("button"); ok.className = "primary"; ok.textContent = "متابعة";
      const no = document.createElement("button"); no.className = "ghost"; no.textContent = "إلغاء";
      const done = v => { bg.remove(); res(v); };
      ok.onclick = () => done(true); no.onclick = () => done(false); bg.onclick = e => { if (e.target === bg) done(false); };
      row.append(ok, no); box.append(p, row); bg.append(box); document.body.append(bg); ok.focus();
    });
  }
  async function manual(sym, side, qty) {
    if (side === "buy" && !await ask(`شراء ورقي (وهمي) للسهم ${sym} بسعر آخر شمعة مغلقة؟ الكمية تُخفّض تلقائيًا لحد المخاطرة ${ST.params.risk_per_trade_pct}%، ويُطبق وقف ${ST.params.stop_loss_pct}%.`)) return;
    try { const e = await B.trade(sym, side, qty); toast(e.text, e.type); await refresh(); } catch (e) { toast(e.message); }
  }

  function renderRules(p) {
    const ex = S.positionSize(p.initial_capital, p.initial_capital, 30, p), val = ex * 30 * (1 + 0.0005);
    const ul = $("rulesList"); ul.replaceChildren(
      h("li", null, `رأس المال التجريبي: ${fmt(p.initial_capital, 0)} ريال`),
      h("li", null, `وقف الخسارة: ${p.stop_loss_pct}% تحت سعر الدخول`),
      h("li", null, `المخاطرة لكل صفقة: ${p.risk_per_trade_pct}% من المحفظة (≈ ${fmt(p.initial_capital * p.risk_per_trade_pct / 100)} ريال) شاملة العمولة`),
      h("li", null, `لذلك حجم المركز ≈ ${fmt(val / p.initial_capital * 100, 0)}% من المحفظة (مثال: سهم بـ30 ريال ← ${ex} سهم)`),
      h("li", null, `جني الربح ${p.take_profit_pct}% • أقصى مدة ${p.max_hold_min} دقيقة • حد ${p.max_positions} مراكز • لا مراكز بعد 15:00`),
      h("li", null, "قد تتجاوز الخسارة الفعلية 1% إذا فتح السهم بفجوة تحت الوقف"));
    $("sizeNote").textContent = `مع وقف ${p.stop_loss_pct}% ومخاطرة ${p.risk_per_trade_pct}%: الخسارة عند الوقف ≤ ${fmt(p.initial_capital * p.risk_per_trade_pct / 100)} ريال، وقيمة المركز ≈ ${fmt(val, 0)} ريال لسهم بـ30 ريال. الأسهم التي يزيد سعرها عن ~${fmt(p.initial_capital * p.risk_per_trade_pct / 100 / (p.stop_loss_pct / 100 + 0.004), 0)} ريال لا يمكن شراء سهم واحد منها ضمن حد المخاطرة.`;
  }

  async function refresh() {
    try { ST = await B.state(lastAlert); onAlerts(ST.alerts || []); render(); }
    catch (e) { $("runErr").textContent = e.message; }
  }

  // =============================================================== الرسم
  function canvasCtx(cv) {
    const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, hh = cv.clientHeight;
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(hh * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(hh * dpr); }
    const c = cv.getContext("2d"); c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, w, hh); return [c, w, hh];
  }
  function drawLine(cv, vals, base, mini) {
    const [c, w, hh] = canvasCtx(cv); if (!vals.length) { c.fillStyle = "#8fa0bd"; c.font = "12px sans-serif"; c.textAlign = "center"; c.fillText("سيظهر منحنى المحفظة هنا", w / 2, hh / 2); return; }
    const all = vals.concat([base]), lo = Math.min(...all), hi = Math.max(...all), pad = (hi - lo) * 0.1 || 1;
    const y = v => hh - 6 - (v - lo + pad) / (hi - lo + 2 * pad) * (hh - 12), x = i => vals.length < 2 ? w / 2 : 4 + i / (vals.length - 1) * (w - 8);
    c.strokeStyle = "rgba(143,160,189,.35)"; c.setLineDash([4, 4]); c.beginPath(); c.moveTo(0, y(base)); c.lineTo(w, y(base)); c.stroke(); c.setLineDash([]);
    const up = vals[vals.length - 1] >= base; c.strokeStyle = up ? "#22c55e" : "#ef4444"; c.lineWidth = 2; c.beginPath();
    vals.forEach((v, i) => i ? c.lineTo(x(i), y(v)) : c.moveTo(x(i), y(v))); c.stroke();
    if (!mini) { c.fillStyle = "#8fa0bd"; c.font = "11px sans-serif"; c.textAlign = "left"; c.fillText(fmt(hi), 4, 12); c.fillText(fmt(lo), 4, hh - 4); }
  }

  function drawChart() {
    const cv = $("chart"); if (!chartData) return;
    const [c, w, hh] = canvasCtx(cv), d = chartData, n = d.bars.length;
    const visible = Math.max(20, Math.min(n, Math.floor((w - 50) / 8))), maxOff = Math.max(0, n - visible);
    const pan = $("chartPan"); pan.max = maxOff; if (+pan.value > maxOff) pan.value = maxOff;
    const end = n - (+pan.value), start = Math.max(0, end - visible), bars = d.bars.slice(start, end);
    if (!bars.length) return;
    const pr = [];
    bars.forEach((b, k) => { pr.push(b.high, b.low); const j = start + k; [d.ema_fast[j], d.ema_slow[j], d.vwap[j]].forEach(v => v != null && pr.push(v)); });
    const lo = Math.min(...pr), hi = Math.max(...pr), pad = (hi - lo) * 0.08 || 0.5, right = 48, volH = 46;
    const y = v => 8 + (hi + pad - v) / (hi - lo + 2 * pad) * (hh - 24 - volH), cw = (w - right - 8) / bars.length, x = k => 4 + k * cw + cw / 2;
    c.font = "10.5px sans-serif"; c.fillStyle = "#8fa0bd"; c.textAlign = "left";
    for (let g = 0; g <= 4; g++) { const v = lo - pad + (hi - lo + 2 * pad) * g / 4, yy = y(v); c.strokeStyle = "rgba(36,48,74,.7)"; c.beginPath(); c.moveTo(0, yy); c.lineTo(w - right, yy); c.stroke(); c.fillText(fmt(v), w - right + 4, yy + 3); }
    const maxV = Math.max(...bars.map(b => b.volume)) || 1;
    bars.forEach((b, k) => {
      const up = b.close >= b.open, col = up ? "#22c55e" : "#ef4444", xx = x(k);
      c.fillStyle = up ? "rgba(34,197,94,.25)" : "rgba(239,68,68,.25)"; const vh = b.volume / maxV * volH; c.fillRect(xx - cw * 0.35, hh - 14 - vh, cw * 0.7, vh);
      c.strokeStyle = col; c.lineWidth = 1; c.beginPath(); c.moveTo(xx, y(b.high)); c.lineTo(xx, y(b.low)); c.stroke();
      c.fillStyle = col; const top = y(Math.max(b.open, b.close)), bh = Math.max(1, Math.abs(y(b.open) - y(b.close))); c.fillRect(xx - cw * 0.35, top, Math.max(1, cw * 0.7), bh);
      if (k > 0 && S.dayOf(b.ts) !== S.dayOf(bars[k - 1].ts)) { c.strokeStyle = "rgba(143,160,189,.3)"; c.setLineDash([3, 3]); c.beginPath(); c.moveTo(xx - cw / 2, 0); c.lineTo(xx - cw / 2, hh); c.stroke(); c.setLineDash([]); c.fillStyle = "#8fa0bd"; c.fillText(S.dayOf(b.ts).slice(5), xx - cw / 2 + 3, hh - 2); }
    });
    const line = (arr, col, dash) => { c.strokeStyle = col; c.lineWidth = 1.5; c.setLineDash(dash || []); c.beginPath(); let st = false;
      bars.forEach((b, k) => { const v = arr[start + k]; if (v == null) { st = false; return; } st ? c.lineTo(x(k), y(v)) : c.moveTo(x(k), y(v)); st = true; }); c.stroke(); c.setLineDash([]); };
    line(d.ema_fast, "#facc15"); line(d.ema_slow, "#a78bfa"); line(d.vwap, "#38bdf8", [5, 4]);
    const idx = ts => { for (let k = bars.length - 1; k >= 0; k--) if (bars[k].ts <= ts) return k; return -1; };
    for (const t of d.trades || []) {
      const ke = idx(t.entry_ts), kx = idx(t.exit_ts - 1);
      if (ke >= 0 && bars[ke].ts >= t.entry_ts - d.timeframe * 60) { c.fillStyle = "#22c55e"; tri(c, x(ke), y(bars[ke].low) + 12, 6, true); }
      if (kx >= 0 && t.exit_ts - d.timeframe * 60 <= bars[kx].ts + d.timeframe * 60 && kx >= 0) { c.fillStyle = "#ef4444"; tri(c, x(kx), y(bars[kx].high) - 12, 6, false); }
    }
    if (drawChart.sel != null && bars[drawChart.sel]) { const k = drawChart.sel; c.strokeStyle = "rgba(232,238,248,.35)"; c.beginPath(); c.moveTo(x(k), 0); c.lineTo(x(k), hh); c.stroke(); }
    drawChart.geo = { start, cw, bars };
  }
  function tri(c, x, y, s, up) { c.beginPath(); if (up) { c.moveTo(x, y - s); c.lineTo(x - s, y + s); c.lineTo(x + s, y + s); } else { c.moveTo(x, y + s); c.lineTo(x - s, y - s); c.lineTo(x + s, y - s); } c.closePath(); c.fill(); }

  function chartTouch(ev) {
    const g = drawChart.geo; if (!g) return; const r = $("chart").getBoundingClientRect(), px = (ev.touches ? ev.touches[0].clientX : ev.clientX) - r.left;
    const k = Math.max(0, Math.min(g.bars.length - 1, Math.floor((px - 4) / g.cw))); drawChart.sel = k; drawChart();
    const b = g.bars[k], j = g.start + k, pats = S.detect(chartData.bars, j, S.BULL.concat(S.BEAR));
    $("ohlc").textContent = `${S.fmtTime(b.ts)} • افتتاح ${fmt(b.open)} • أعلى ${fmt(b.high)} • أدنى ${fmt(b.low)} • إغلاق ${fmt(b.close)} • حجم ${fmt(b.volume, 0)}` + (pats.length ? " • " + pats.join("، ") : "");
  }

  async function loadChart(sym) {
    chartSym = sym || chartSym || (ST && ST.symbols[0]);
    renderChips();
    if (!chartSym) return;
    try {
      chartData = await B.candles(chartSym, 240);
      const info = chartData.info || {};
      $("chartTitle").textContent = `${info.name || chartSym} (${chartSym}) • ${chartData.timeframe} د`;
      const last = chartData.bars[chartData.bars.length - 1];
      $("chartInfo").textContent = last ? `آخر شمعة مغلقة ${S.fmtTime(last.ts)} • ${fmt(last.close)}` : "";
      drawChart.sel = null; drawChart();
      const pl = $("patterns"); pl.replaceChildren(); let found = 0;
      for (let j = chartData.bars.length - 1; j >= Math.max(0, chartData.bars.length - 24); j--) {
        const bull = S.detect(chartData.bars, j, S.BULL), bear = S.detect(chartData.bars, j, S.BEAR);
        if (bull.length || bear.length) { found++; pl.append(h("div", { class: "item" }, h("div", { class: "t" }, S.fmtTime(chartData.bars[j].ts)),
          h("div", { class: "v " + (bull.length ? "up" : "down") }, bull.concat(bear).join("، ")))); }
      }
      if (!found) pl.append(h("div", { class: "empty" }, "لا توجد أنماط في آخر 24 شمعة"));
    } catch (e) { $("chartTitle").textContent = chartSym; $("chartInfo").textContent = e.message; chartData = null; canvasCtx($("chart")); }
  }
  function renderChips() {
    const box = $("symChips"); box.replaceChildren();
    for (const s of (ST && ST.symbols) || []) box.append(h("button", { class: "chip" + (s === chartSym ? " active" : ""), onclick: () => loadChart(s) }, s));
  }

  // =============================================================== الاختبار التاريخي
  async function runBacktest() {
    $("btErr").textContent = ""; const btn = $("btnBt"); btn.disabled = true; btn.textContent = "جاري الاختبار…";
    try {
      const syms = $("btSyms").value.split(/[,،\s]+/).map(s => s.trim()).filter(s => /^\d{4}$/.test(s));
      const r = await B.backtest({ timeframe: +$("btTf").value, days: Math.max(5, Math.min(59, +$("btDays").value || 59)), symbols: syms.length ? syms : ST.symbols });
      showBacktest(r);
    } catch (e) { $("btErr").textContent = e.message; }
    btn.disabled = false; btn.textContent = "تشغيل الاختبار";
  }
  function showBacktest(r) {
    $("btOut").hidden = false; const m = r.metrics, warn = $("btWarn");
    warn.hidden = r.source && r.source.real !== false;
    warn.textContent = "هذه النتائج على بيانات اصطناعية مولّدة عشوائيًا، فهي تختبر أن البرنامج يعمل فقط ولا تقول شيئًا عن أداء الاستراتيجية في السوق السعودي الحقيقي. للنتائج الحقيقية شغّل البرنامج على جهازك بمصدر Yahoo أو ارفع ملفات CSV حقيقية.";
    $("btPeriod").textContent = `${r.period.from} ← ${r.period.to} • ${r.period.trading_days} يوم • ${r.bars} شمعة • ${r.symbols.join("، ")}`;
    const box = $("btMetrics"); box.replaceChildren();
    const add = (k, v, c) => box.append(h("div", { class: "metric" }, h("div", { class: "k" }, k), h("div", { class: "v " + (c || "") }, v)));
    add("العائد", sgn(m.return_pct) + "%", cls(m.return_pct)); add("الرصيد النهائي", fmt(m.final_equity));
    add("عدد الصفقات", m.trades); add("نسبة النجاح", m.win_rate_pct + "%");
    add("أقصى تراجع", "-" + fmt(m.max_drawdown_pct) + "%", "down"); add("عامل الربح", m.profit_factor == null ? "—" : fmt(m.profit_factor));
    add("متوسط الربح / الخسارة", fmt(m.avg_win) + " / " + fmt(m.avg_loss)); add("متوسط المدة", fmt(m.avg_hold_min, 0) + " د");
    add("أكبر خسارة من المحفظة", fmt(m.largest_loss_pct_of_equity) + "%"); add("أيام رابحة / خاسرة", m.profitable_days + " / " + m.losing_days);
    add("الشراء والاحتفاظ (مقارنة)", m.buy_hold_avg_pct == null ? "—" : sgn(m.buy_hold_avg_pct) + "%", cls(m.buy_hold_avg_pct)); add("المصدر", r.source && r.source.real === false ? "اصطناعي" : (r.source.source || "حقيقي"));
    drawLine($("btCurve"), r.equity_curve.map(x => x.equity), m.initial_capital, false);
    $("btReasons").textContent = "أسباب الخروج: " + Object.entries(r.exit_reasons).map(([k, v]) => `${k} (${v})`).join("، ") + ((r.errors || []).length ? " • " + r.errors.join("، ") : "");
    const tb = $("btTrades"); tb.replaceChildren();
    r.trades.slice(-150).reverse().forEach(t => tb.append(h("tr", null, h("td", null, t.symbol), h("td", null, t.entry_time.slice(5) + " @" + fmt(t.entry_price)),
      h("td", null, t.exit_time.slice(11) + " @" + fmt(t.exit_price)), h("td", { class: cls(t.pnl) }, sgn(t.pnl)), h("td", null, t.exit_reason))));
  }

  // =============================================================== الإعدادات
  const PARAMS = [["timeframe_min", "الإطار الزمني (دقيقة)", [5, 15, 30]], ["initial_capital", "رأس المال (ريال)"], ["stop_loss_pct", "وقف الخسارة %"],
    ["risk_per_trade_pct", "المخاطرة لكل صفقة %"], ["take_profit_pct", "جني الربح %"], ["max_hold_min", "أقصى مدة للصفقة (دقيقة)"],
    ["max_positions", "أقصى عدد مراكز"], ["commission_pct", "العمولة لكل جهة %"], ["slippage_pct", "الانزلاق %"]];
  function renderSettings() {
    const s = ST, cfg = s.config || {}, cur = cfg.source || s.source.source;
    const choices = B.mode === "server"
      ? [["yahoo", "Yahoo Finance", "أسعار حقيقية متأخرة نحو 15 دقيقة، مجانية وغير رسمية"], ["csv", "ملفات CSV", "ضع الملفات في مجلد data/csv على الجهاز"], ["demo", "بيانات اصطناعية", "لتجربة البرنامج فقط، ليست أسعارًا"]]
      : [["demo", "بيانات اصطناعية", "لتجربة البرنامج فقط، ليست أسعارًا حقيقية"], ["csv", "ملفات CSV حقيقية", "ارفع ملفات مصدّرة من منصة وسيطك"]];
    const box = $("srcChoices"); box.replaceChildren();
    for (const [k, t, d] of choices) box.append(h("button", { class: "choice" + (k === cur ? " active" : ""), onclick: () => changeSource(k) }, h("div", null, t, h("small", null, d))));
    $("csvBox").hidden = !(B.mode === "local" && cur === "csv" || B.mode === "local");
    if (B.mode === "local") $("csvList").textContent = Object.keys(B.csv).length ? "ملفات محفوظة: " + Object.entries(B.csv).map(([k, v]) => `${k} (${v.length} شمعة)`).join("، ") : "لا توجد ملفات بعد";
    $("srcHelp").textContent = B.mode === "server" ? "الأسعار الحية من Yahoo متأخرة نحو 15 دقيقة، لذا تصل الإشارات متأخرة بالقدر نفسه. للأسعار اللحظية تحتاج اشتراكًا مرخّصًا من مزوّد معتمد لدى تداول السعودية (مثل أرقام)."
      : "هذه الصفحة تعمل بدون خادم، فلا تستطيع جلب أسعار السوق مباشرة. للأسعار الحقيقية شغّل run.py على جهازك أو ارفع ملفات CSV.";
    const se = $("symEdit"); se.replaceChildren();
    for (const sy of s.symbols) se.append(h("button", { class: "chip", onclick: () => saveSyms(s.symbols.filter(x => x !== sy)) }, sy, h("span", { class: "x" }, "✕")));
    const f = $("paramForm"); f.replaceChildren(); const p = s.params;
    for (const [k, label, opts] of PARAMS) {
      const inp = opts ? h("select", { id: "p_" + k }, ...opts.map(o => h("option", { value: o, selected: +p[k] === o }, o))) : h("input", { id: "p_" + k, type: "number", step: "any", value: p[k], inputmode: "decimal" });
      f.append(h("label", null, label, inp));
    }
    $("btTf").value = p.timeframe_min; if (!$("btSyms").value) $("btSyms").value = s.symbols.join(",");
    $("btSrcNote").textContent = "المصدر الحالي: " + s.source.label;
    $("modeNote").textContent = B.mode === "server" ? "تعمل الآن متصلة بالخادم على جهازك." : "تعمل الآن مستقلة داخل المتصفح. لا يُرسل شيء خارج جهازك.";
    $("extAlerts").hidden = B.mode !== "server";
    if (B.mode === "server") { const a = cfg.alerts || {}, tg = a.telegram || {}, wh = a.webhook || {};
      $("tgOn").checked = !!tg.enabled; $("tgToken").value = tg.bot_token || ""; $("tgChat").value = tg.chat_id || ""; $("whOn").checked = !!wh.enabled; $("whUrl").value = wh.url || ""; }
  }
  async function changeSource(k) {
    if (!await ask("تغيير المصدر يعيد المحفظة الورقية إلى البداية. متابعة؟")) return;
    try { await B.saveSettings({ source: k }); await refresh(); renderSettings(); loadChart(); } catch (e) { toast(e.message); }
  }
  async function saveSyms(list) {
    try { if (B.mode === "local") { B.settings.symbols = list; B.save(); } else await B.saveSettings({ symbols: list }); await refresh(); renderSettings(); } catch (e) { toast(e.message); }
  }

  // =============================================================== الربط
  function bind() {
    document.querySelectorAll(".tabbar button").forEach(b => b.addEventListener("click", () => go(b.dataset.tab)));
    document.querySelectorAll("[data-go]").forEach(b => b.addEventListener("click", () => go(b.dataset.go)));
    $("btnStart").onclick = async () => { try { await B.start(); await refresh(); } catch (e) { toast(e.message); } };
    $("btnStop").onclick = async () => { try { await B.stop(); await refresh(); } catch (e) { toast(e.message); } };
    $("btnReset").onclick = async () => { if (!await ask(`إعادة المحفظة الورقية إلى ${fmt(ST.params.initial_capital, 0)} ريال ومسح الصفقات؟`)) return; try { await B.reset(); await refresh(); } catch (e) { toast(e.message); } };
    $("btnBt").onclick = runBacktest;
    $("chartPan").oninput = () => drawChart();
    ["touchstart", "touchmove", "mousemove"].forEach(ev => $("chart").addEventListener(ev, chartTouch, { passive: true }));
    $("btnAddSym").onclick = () => { const v = $("symInput").value.trim(); if (!/^\d{4}$/.test(v)) return toast("رمز السهم السعودي 4 أرقام"); if (ST.symbols.includes(v)) return;
      $("symInput").value = ""; saveSyms(ST.symbols.concat([v]).slice(0, 20)); };
    $("btnSaveParams").onclick = async () => {
      const st = {}; for (const [k] of PARAMS) st[k] = Number($("p_" + k).value);
      const err = validate(Object.assign({}, ST.params, st)); if (err) { $("paramNote").textContent = err; $("paramNote").className = "small err"; return; }
      if (!await ask("حفظ الإعدادات يعيد المحفظة الورقية إلى البداية. متابعة؟")) return;
      try { await B.saveSettings({ strategy: st }); $("paramNote").textContent = "حُفظت الإعدادات"; $("paramNote").className = "small ok"; await refresh(); renderSettings(); loadChart(); }
      catch (e) { $("paramNote").textContent = e.message; $("paramNote").className = "small err"; }
    };
    $("csvFiles").onchange = async ev => {
      const out = [];
      for (const f of ev.target.files) {
        const sym = (f.name.match(/(\d{4})/) || [])[1]; if (!sym) { out.push(f.name + ": اسم الملف يجب أن يحتوي رمز السهم"); continue; }
        try { const bars = S.parseCSV(await f.text(), 1); if (bars.length < 60) throw new Error("أقل من 60 شمعة"); B.addCSV(sym, bars);
          if (!B.settings.symbols.includes(sym)) B.settings.symbols.push(sym); out.push(`${sym}: ${bars.length} شمعة ✓`); }
        catch (e) { out.push(`${f.name}: ${e.message}`); }
      }
      toast(out.join(" • ")); ev.target.value = ""; if (B.settings.source !== "csv") await B.saveSettings({ source: "csv" }); else { B.cache = {}; B.save(); }
      await refresh(); renderSettings(); loadChart();
    };
    $("btnSound").onclick = () => { prefs.sound = !prefs.sound; store.set("sat4_prefs", prefs); $("btnSound").textContent = "الصوت: " + (prefs.sound ? "يعمل" : "مغلق"); if (prefs.sound) beep("entry"); };
    $("btnSound").textContent = "الصوت: " + (prefs.sound ? "يعمل" : "مغلق");
    $("btnNotif").onclick = async () => {
      if (!("Notification" in window)) { $("notifNote").textContent = "هذا المتصفح لا يدعم إشعارات الويب هنا. على الآيفون تعمل فقط بعد «إضافة إلى الشاشة الرئيسية» من رابط https (iOS 16.4 أو أحدث). التنبيهات داخل الصفحة بالصوت تعمل دائمًا، وتيليجرام يعمل من الخادم."; return; }
      const r = await Notification.requestPermission(); $("notifNote").textContent = r === "granted" ? "فُعّلت الإشعارات وتظهر عندما تكون الصفحة في الخلفية." : "لم يُسمح بالإشعارات من إعدادات المتصفح.";
    };
    $("btnSaveAlerts").onclick = async () => {
      try { await B.saveSettings({ alerts: { telegram: { enabled: $("tgOn").checked, bot_token: $("tgToken").value.trim(), chat_id: $("tgChat").value.trim() }, webhook: { enabled: $("whOn").checked, url: $("whUrl").value.trim() } } });
        $("alertSaveNote").textContent = "حُفظت"; $("alertSaveNote").className = "small ok"; await refresh(); renderSettings(); }
      catch (e) { $("alertSaveNote").textContent = e.message; $("alertSaveNote").className = "small err"; }
    };
    $("btnTestAlert").onclick = async () => { try { await B.testAlert(); toast("أُرسل تنبيه تجريبي"); } catch (e) { toast(e.message); } };
    window.addEventListener("resize", () => { drawChart(); render(); });
  }
  function go(tab) {
    document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.id === "tab-" + tab));
    document.querySelectorAll(".tabbar button").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
    if (tab === "alerts") $("alertDot").hidden = true;
    if (tab === "chart") loadChart(); if (tab === "settings") renderSettings();
    try { window.scrollTo({ top: 0 }); } catch (e) { /* */ }
    requestAnimationFrame(() => { drawChart(); render(); });
  }

  async function init() {
    B = await pickBackend(); bind(); await refresh();
    if (B.mode === "local" && !ST.trades.length && !ST.running && !B.cursor) { B.start(); await refresh(); }
    renderSettings();
    setInterval(async () => { await refresh(); if ($("tab-chart").classList.contains("active") && ST.running) loadChart(); }, B.mode === "server" ? 5000 : 2000);
  }
  init();
})();
