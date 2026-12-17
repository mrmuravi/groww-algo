(() => {
    "use strict";

    const STORAGE_KEY = "groww_algo_admin_portal_v2";
    const SUPPORTED_INDICES = ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX"];
    const INDEX_LOT_HINTS = { NIFTY: 65, BANKNIFTY: 30, FINNIFTY: 65, MIDCPNIFTY: 120, SENSEX: 20 };

    const VIEW_TITLES = {
        overview: "Overview",
        orders: "Orders & P&L",
        flags: "Strategies & Flags",
        config: "Configuration",
        inspector: "JSON & Audit",
    };

    const DEFAULT_STRATEGIES = [
        {
            id: "orb_nifty",
            strategy: "orb",
            enabled: false,
            index: "NIFTY",
            exchange: "NSE",
            product: "MIS",
            lots: 1,
            lot_size_override: null,
            strike_offset: 0,
            params: {
                window_minutes: 15, entry_cutoff: "14:30", square_off_time: "15:15",
                candle_interval_min: 5, entry_mode: "candle_close", buffer_pct: 0.0005,
                volume_multiplier: 1.5, min_range_pct: 0.2, max_range_pct: 1.5,
                sl_mode: "range", option_sl_pct: 20.0, risk_reward: 2.0,
                enable_trailing_sl: true, max_trades_per_day: 2, daily_max_loss: -2000.0,
            },
        },
        {
            id: "orb_banknifty",
            strategy: "orb",
            enabled: false,
            index: "BANKNIFTY",
            exchange: "NSE",
            product: "MIS",
            lots: 1,
            lot_size_override: null,
            strike_offset: 0,
            params: {
                window_minutes: 15, entry_cutoff: "14:30", square_off_time: "15:15",
                candle_interval_min: 5, entry_mode: "candle_close", buffer_pct: 0.0005,
                volume_multiplier: 1.5, min_range_pct: 0.2, max_range_pct: 1.5,
                sl_mode: "range", option_sl_pct: 20.0, risk_reward: 2.0,
                enable_trailing_sl: true, max_trades_per_day: 2, daily_max_loss: -3000.0,
            },
        },
        {
            id: "orb_sensex",
            strategy: "orb",
            enabled: true,
            index: "SENSEX",
            exchange: "BSE",
            product: "MIS",
            lots: 1,
            lot_size_override: null,
            strike_offset: 0,
            params: {
                window_minutes: 15, entry_cutoff: "14:30", square_off_time: "15:15",
                candle_interval_min: 5, entry_mode: "candle_close", buffer_pct: 0.0005,
                volume_multiplier: 1.5, min_range_pct: 0.2, max_range_pct: 1.5,
                sl_mode: "range", option_sl_pct: 20.0, risk_reward: 2.0,
                enable_trailing_sl: true, max_trades_per_day: 2, daily_max_loss: -2500.0,
            },
        },
    ];

    const DEFAULT_FLAGS = [
        { key: "trailing_sl_breakeven", name: "1:1 Breakeven Trailing SL", cat: "Risk", tag: "CORE", enabled: true, desc: "Moves SL to entry cost once 1:1 R:R is reached.", warn: "Winning breakouts will not auto-trail to breakeven." },
        { key: "opening_range_filter", name: "Range Width Filter (0.2%–1.5%)", cat: "Signal", tag: "CORE", enabled: true, desc: "Skips exhausted wide gaps (>1.5%) and narrow chop (<0.2%).", warn: "Allows entries on choppy or gap-exhausted opens." },
        { key: "volume_confirmation", name: "1.5x ORB Volume Filter", cat: "Signal", tag: "CORE", enabled: true, desc: "Requires 1.5x ORB volume (auto-bypassed when index spot reports 0 volume).", warn: "Accepts breakouts without volume expansion." },
        { key: "broker_side_sl_order", name: "Exchange SL-Limit Protection", cat: "Safety", tag: "PROD", enabled: true, desc: "Places tick-rounded broker-side SL-Limit immediately after option entry.", warn: "Positions rely only on polling ticks if VPS drops." },
        { key: "hard_1515_square_off", name: "Hard 15:15 IST Square-Off", cat: "Safety", tag: "PROD", enabled: true, desc: "Exits open MIS positions before 15:20 broker auto-square-off.", warn: "Risks broker auto-square-off charges at 15:20 IST." },
    ];

    const clone = (o) => JSON.parse(JSON.stringify(o));
    const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[c]));
    const fmtINR = (n) => `${Number(n) > 0 ? "+" : ""}INR ${Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
    const estQty = (s) => Number(s.lots || 1) * Number(s.lot_size_override || INDEX_LOT_HINTS[s.index] || 50);
    const fmtTime = (iso) => {
        try {
            return new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", hour12: false, month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
        } catch { return String(iso); }
    };

    const defaultPersisted = () => ({
        ui: { theme: "light", sidebarCollapsed: false },
        runtime: { mode: "PAPER", enableLiveOrders: false, configFile: "config/strategies.json" },
        strategies: clone(DEFAULT_STRATEGIES),
        featureFlags: clone(DEFAULT_FLAGS),
        auditLog: [{ id: "init", ts: new Date().toISOString(), action: "INIT", target: "portal", detail: "Initialized in PAPER mode." }],
    });

    /* Storage Adapter */
    const Storage = {
        load() {
            try {
                const raw = localStorage.getItem(STORAGE_KEY);
                if (!raw) return defaultPersisted();
                const d = defaultPersisted();
                const p = JSON.parse(raw);
                return {
                    ui: { ...d.ui, ...(p.ui || {}) },
                    runtime: { ...d.runtime, ...(p.runtime || {}) },
                    strategies: Array.isArray(p.strategies) && p.strategies.length ? p.strategies : d.strategies,
                    featureFlags: Array.isArray(p.featureFlags) && p.featureFlags.length ? p.featureFlags : d.featureFlags,
                    auditLog: Array.isArray(p.auditLog) ? p.auditLog : d.auditLog,
                };
            } catch { return defaultPersisted(); }
        },
        save(data) { try { localStorage.setItem(STORAGE_KEY, JSON.stringify(data)); } catch {} },
        reset() { const f = defaultPersisted(); this.save(f); return f; },
        exportPayload(strategies) {
            return {
                strategies: strategies.map((s) => ({
                    id: s.id, strategy: s.strategy, enabled: Boolean(s.enabled), index: s.index,
                    exchange: s.exchange, product: s.product, lots: Number(s.lots),
                    lot_size_override: s.lot_size_override === "" || s.lot_size_override === null ? null : Number(s.lot_size_override),
                    strike_offset: Number(s.strike_offset || 0), params: clone(s.params || {}),
                })),
            };
        },
    };

    /* Validation */
    const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;
    const ID_RE = /^[a-zA-Z0-9_-]+$/;
    const Validator = {
        validate(entry, all = [], ignoreId = null) {
            const err = {};
            if (!entry.id || !ID_RE.test(entry.id)) err.id = "Letters, numbers, '-' or '_' only.";
            else if (all.some((s) => s.id === entry.id && s.id !== ignoreId)) err.id = `ID '${entry.id}' already exists.`;
            if (!SUPPORTED_INDICES.includes(entry.index)) err.index = "Unsupported index.";
            const lots = Number(entry.lots);
            if (!Number.isInteger(lots) || lots < 1 || lots > 100) err.lots = "Integer 1–100.";
            if (entry.lot_size_override !== null && entry.lot_size_override !== "") {
                const ov = Number(entry.lot_size_override);
                if (!Number.isInteger(ov) || ov < 1) err.lot_size_override = "Positive integer or blank.";
            }
            const off = Number(entry.strike_offset);
            if (!Number.isInteger(off) || off < 0 || off > 5) err.strike_offset = "Integer 0–5.";
            const p = entry.params || {};
            if (!Number.isInteger(Number(p.window_minutes)) || Number(p.window_minutes) < 5 || Number(p.window_minutes) > 60) err.window_minutes = "5–60 min.";
            if (!HHMM.test(String(p.entry_cutoff || ""))) err.entry_cutoff = "HH:MM format.";
            if (!HHMM.test(String(p.square_off_time || ""))) err.square_off_time = "HH:MM format.";
            if (Number(p.min_range_pct) < 0 || Number(p.min_range_pct) >= Number(p.max_range_pct)) err.max_range_pct = "Must exceed Min ORB %.";
            if (Number(p.option_sl_pct) < 1 || Number(p.option_sl_pct) > 80) err.option_sl_pct = "1%–80%.";
            if (Number(p.risk_reward) < 0.5 || Number(p.risk_reward) > 10) err.risk_reward = "0.5–10.";
            if (!Number.isInteger(Number(p.max_trades_per_day)) || Number(p.max_trades_per_day) < 1 || Number(p.max_trades_per_day) > 10) err.max_trades_per_day = "Integer 1–10.";
            if (Number.isNaN(Number(p.daily_max_loss)) || Number(p.daily_max_loss) > 0) err.daily_max_loss = "0 or negative INR.";
            return { valid: !Object.keys(err).length, errors: err };
        },
        validateImport(parsed) {
            if (!parsed || !Array.isArray(parsed.strategies) || !parsed.strategies.length) return { valid: false, message: "Missing non-empty 'strategies' array." };
            const seen = new Set();
            for (const s of parsed.strategies) {
                if (!s.id || seen.has(s.id)) return { valid: false, message: `Duplicate/missing id: ${s.id}` };
                seen.add(s.id);
                const c = this.validate(s);
                if (!c.valid) return { valid: false, message: `Invalid ${s.id}: ${Object.values(c.errors)[0]}` };
            }
            return { valid: true };
        },
    };

    /* API Adapter */
    const Api = {
        enabled: () => location.protocol === "http:" || location.protocol === "https:",
        async req(url, opts = {}) {
            const r = await fetch(url, {
                credentials: "same-origin",
                headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
                ...opts,
            });
            const ct = (r.headers.get("content-type") || "").toLowerCase();
            if (r.redirected && !ct.includes("application/json")) {
                throw new Error("Session expired — refresh the page to re-authenticate.");
            }
            const data = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || r.statusText));
            return data;
        },
        async health() {
            if (!this.enabled()) return { connected: false, dbReady: false };
            try {
                await this.req("/health/live");
                let dbReady = false;
                try { await this.req("/health/ready"); dbReady = true; } catch {}
                return { connected: true, dbReady };
            } catch { return { connected: false, dbReady: false }; }
        },
        getStrategies: () => Api.req("/strategies"),
        saveStrategies: (payload) => Api.req("/strategies", { method: "PUT", body: JSON.stringify(payload) }),
        getOrdersSummary: (includeBroker = true) => Api.req(`/orders/summary?include_broker=${includeBroker ? "true" : "false"}`),
        setMode: (enableLive, confirm = "") => Api.req("/runtime/mode", { method: "POST", body: JSON.stringify({ enable_live_orders: enableLive, confirm }) }),
        simulate: (id) => Api.req(`/strategies/${encodeURIComponent(id)}/simulate`, { method: "POST" }),
    };

    /* Reactive Proxy Store */
    function createStore(init) {
        const subs = new Set();
        const raw = {
            ...init,
            activeView: "overview",
            search: "",
            flagFilter: "all",
            configTab: "strategy",
            selectedId: init.strategies[0]?.id || "",
            draft: init.strategies[0] ? clone(init.strategies[0]) : null,
            dirty: false,
            errors: {},
            apiHealth: { connected: false, dbReady: false },
            ordersReport: null,
            ordersBusy: false,
            brokerBusy: false,
            brokerStatus: { connected: false, checkedAt: null },
            autoRefreshOrders: true,
            sims: {},
            simBusy: null,
        };
        const persist = () => Storage.save({ ui: raw.ui, runtime: raw.runtime, strategies: raw.strategies, featureFlags: raw.featureFlags, auditLog: raw.auditLog.slice(0, 80) });
        const state = new Proxy(raw, {
            set(t, k, v) {
                t[k] = v;
                if (["ui", "runtime", "strategies", "featureFlags", "auditLog"].includes(k)) persist();
                subs.forEach((fn) => fn(state));
                return true;
            },
        });
        return {
            state,
            subscribe: (fn) => { subs.add(fn); return () => subs.delete(fn); },
            audit(action, target, detail) {
                state.auditLog = [{ id: `${Date.now()}`, ts: new Date().toISOString(), action, target, detail }, ...raw.auditLog].slice(0, 80);
            },
        };
    }

    const store = createStore(Storage.load());

    function toast(msg, type = "info") {
        const el = document.createElement("div");
        el.className = `toast toast-${type}`;
        el.textContent = msg;
        document.getElementById("toastRegion").appendChild(el);
        setTimeout(() => el.remove(), 3400);
    }

    const Modal = {
        open({ title, body, footer, onMount }) {
            document.getElementById("modalTitle").textContent = title;
            document.getElementById("modalBody").innerHTML = body;
            document.getElementById("modalFooter").innerHTML = footer;
            document.getElementById("modalOverlay").hidden = false;
            if (onMount) onMount();
        },
        close() { document.getElementById("modalOverlay").hidden = true; },
    };

    /* Renderers */
    function growwPnlDisplay(st) {
        if (!st.brokerStatus.checkedAt) {
            return { amount: null, value: "—", detail: "Connect to Groww to load F&O account P&L." };
        }
        if (!st.brokerStatus.connected) {
            return { amount: null, value: "—", detail: "Groww connection unavailable. Retry to refresh." };
        }

        const pnl = st.ordersReport?.broker?.pnl_summary;
        if (!pnl || !Number.isFinite(pnl.realized_pnl)) {
            return { amount: null, value: "—", detail: "Groww P&L is unavailable in the positions response." };
        }

        const amount = Number.isFinite(pnl.net_pnl) ? pnl.net_pnl : null;
        const openPnl = Number.isFinite(pnl.unrealized_pnl)
            ? fmtINR(pnl.unrealized_pnl)
            : "unavailable";
        return {
            amount,
            value: amount === null ? "—" : fmtINR(amount),
            detail: `Realized ${fmtINR(pnl.realized_pnl)} · Open ${openPnl}`,
        };
    }

    function renderOverview(st) {
        const active = st.strategies.filter((s) => s.enabled);
        const totalLots = active.reduce((a, s) => a + Number(s.lots || 0), 0);
        const riskCap = active.reduce((a, s) => a + Math.abs(Number(s.params?.daily_max_loss ?? -2000)), 0);
        const rep = st.ordersReport;
        const sum = rep?.summary || null;
        const growwPnl = growwPnlDisplay(st);
        const lossPct = sum ? Number(sum.loss_used_pct || 0) : 0;
        const lossCls = lossPct >= 80 ? "is-danger" : lossPct >= 45 ? "is-warn" : "";
        const q = st.search.trim().toLowerCase();
        const strats = st.strategies.filter((s) => !q || `${s.id} ${s.index} ${s.exchange}`.toLowerCase().includes(q));
        const brokerChecked = Boolean(st.brokerStatus.checkedAt);
        const brokerLabel = !brokerChecked ? "BROKER NOT CHECKED" : st.brokerStatus.connected ? "BROKER CONNECTED" : "BROKER OFFLINE";
        const brokerCheckedAt = brokerChecked
            ? new Date(st.brokerStatus.checkedAt).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false })
            : "Not checked this session";

        return `
            ${sum?.circuit_breaker_hit ? `<div class="breaker-banner" role="alert">DAILY MAX LOSS CIRCUIT BREAKER TRIGGERED — new entries halted for today.</div>` : ""}
            <section class="kpi-grid" aria-label="Metrics">
                <div class="kpi">
                    <div class="kpi-label">Today's Groww F&amp;O Net P&amp;L</div>
                    <div class="kpi-value ${growwPnl.amount > 0 ? "pos" : growwPnl.amount < 0 ? "neg" : ""}">${growwPnl.value}</div>
                    <div class="kpi-sub">${growwPnl.detail}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Execution Mode</div>
                    <div class="kpi-value ${st.runtime.enableLiveOrders ? "neg" : "pos"}">${st.runtime.mode}</div>
                    <div class="kpi-sub">${st.runtime.enableLiveOrders ? "Live Groww orders ON" : "Safe paper simulation"}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Active Exposure</div>
                    <div class="kpi-value">${totalLots} lot${totalLots === 1 ? "" : "s"}</div>
                    <div class="kpi-sub">${active.map((s) => `${s.index} ${estQty(s)} qty`).join(" · ") || "Flat"}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Daily Loss Budget</div>
                    <div class="kpi-value">INR ${(sum ? sum.remaining_loss_budget : riskCap).toLocaleString("en-IN")}</div>
                    <div class="kpi-sub">${sum ? `${lossPct}% of INR ${Math.abs(sum.daily_loss_cap).toLocaleString("en-IN")} cap used` : `Cap INR ${riskCap.toLocaleString("en-IN")} · 15:15 exit`}</div>
                    <div class="loss-meter"><div class="loss-fill ${lossCls}" style="width:${Math.min(100, lossPct)}%"></div></div>
                </div>
            </section>

            <section class="grid-2">
                <article class="card">
                    <div class="card-head">
                        <div>
                            <h2 class="card-title">Strategies</h2>
                            <p class="card-sub">Toggle active index strategies or test with paper simulation.</p>
                        </div>
                        <button type="button" class="btn btn-secondary btn-sm" data-action="add-strategy">+ Add</button>
                    </div>
                    <div class="stack">
                        ${strats.length ? strats.map((s) => {
                            const sim = st.sims[s.id];
                            return `
                                <div class="row-item ${s.enabled ? "is-on" : ""}">
                                    <div class="row-main">
                                        <div class="row-top">
                                            <span class="row-name">${esc(s.id)}</span>
                                            <span class="tag ${s.exchange === "BSE" ? "tag-bse" : "tag-nse"}">${esc(s.exchange)} · ${esc(s.index)}</span>
                                            <span class="tag">${esc(s.lots)} lot (${estQty(s)} qty)</span>
                                        </div>
                                        <div class="row-meta">
                                            <span>${esc(s.params.window_minutes)}m ORB</span>
                                            <span>SL ${esc(s.params.option_sl_pct)}%</span>
                                            <span>TP 1:${esc(s.params.risk_reward)}</span>
                                            <span>Max ${fmtINR(s.params.daily_max_loss)}</span>
                                        </div>
                                        ${sim ? `
                                            <div class="sim-box">
                                                <div class="sim-stats">
                                                    <span>ORB ${sim.opening_range.low}–${sim.opening_range.high}</span>
                                                    <span>${sim.trades_today} trades</span>
                                                    <span class="${sim.realized_pnl >= 0 ? "pos" : "neg"}">${fmtINR(sim.realized_pnl)}</span>
                                                </div>
                                                <div class="hint">${sim.trade_history.map((t) => `${t.option_type} ${t.trading_symbol} (${t.exit_reason})`).join(" · ")}</div>
                                            </div>
                                        ` : ""}
                                    </div>
                                    <div class="row-actions">
                                        <button type="button" class="btn btn-ghost btn-sm" data-action="edit-strategy" data-id="${esc(s.id)}">Edit</button>
                                        <button type="button" class="btn btn-secondary btn-sm" data-action="simulate" data-id="${esc(s.id)}" ${st.simBusy === s.id ? "disabled" : ""}>${st.simBusy === s.id ? "..." : "Sim"}</button>
                                        <button type="button" class="switch" role="switch" aria-checked="${s.enabled}" aria-label="Toggle ${esc(s.id)}" data-action="toggle-strategy" data-id="${esc(s.id)}"></button>
                                    </div>
                                </div>
                            `;
                        }).join("") : '<div class="empty">No strategies match filter.</div>'}
                    </div>
                </article>

                <article class="card">
                    <div class="card-head">
                        <div>
                            <h2 class="card-title">Status &amp; Activity</h2>
                            <p class="card-sub">${st.apiHealth.connected ? "Connected to FastAPI" : "Local browser storage"}</p>
                        </div>
                        <button type="button" class="btn btn-ghost btn-sm" data-action="goto" data-view="inspector">Audit</button>
                    </div>
                    <div class="btn-row" style="margin-bottom:12px;">
                        <span class="tag ${st.apiHealth.connected ? "tag-on" : "tag-warn"}">${st.apiHealth.connected ? "API ONLINE" : "LOCAL MODE"}</span>
                        <span class="tag">${st.apiHealth.dbReady ? "PG READY" : "PG DEFERRED"}</span>
                        <span class="tag ${st.runtime.enableLiveOrders ? "tag-live" : "tag-on"}">${st.runtime.mode}</span>
                    </div>
                    <div class="btn-row" style="margin-bottom:4px;" aria-live="polite">
                        <span class="tag ${st.brokerStatus.connected ? "tag-on" : "tag-warn"}">${brokerLabel}</span>
                        <span class="hint">Last checked: ${esc(brokerCheckedAt)}</span>
                        <button type="button" class="btn btn-primary btn-sm" data-action="connect-broker" ${st.ordersBusy || !st.apiHealth.connected ? "disabled" : ""}>${st.brokerBusy ? "Connecting..." : st.brokerStatus.connected ? "Refresh Groww" : brokerChecked ? "Retry connection" : "Connect to Groww"}</button>
                    </div>
                    <p class="hint" style="margin:0 0 12px;">Read-only broker sync; this does not enable live orders.</p>
                    <div class="table-wrap">
                        <table>
                            <thead><tr><th>IST</th><th>Event</th><th>Target</th></tr></thead>
                            <tbody>
                                ${st.auditLog.slice(0, 6).map((l) => `
                                    <tr>
                                        <td class="mono">${esc(fmtTime(l.ts))}</td>
                                        <td><span class="tag">${esc(l.action)}</span></td>
                                        <td><div class="mono">${esc(l.target)}</div><div class="hint">${esc(l.detail)}</div></td>
                                    </tr>
                                `).join("")}
                            </tbody>
                        </table>
                    </div>
                </article>
            </section>
        `;
    }

    function statusTagClass(status) {
        const s = String(status || "").toUpperCase();
        if (["EXECUTED", "COMPLETE", "COMPLETED", "FILLED", "PAPER_FILLED"].includes(s)) return "tag-on";
        if (["REJECTED", "FAILED", "CANCELLED"].includes(s)) return "tag-live";
        if (["OPEN", "PENDING", "TRIGGER_PENDING", "SUBMITTED", "PAPER_OPEN"].includes(s)) return "tag-warn";
        return "";
    }

    function renderOrders(st) {
        const rep = st.ordersReport;
        const growwPnl = growwPnlDisplay(st);
        const brokerChecked = Boolean(st.brokerStatus.checkedAt);
        const sum = rep?.summary || {
            total_realized_pnl: 0, total_unrealized_pnl: 0, total_pnl: 0,
            gross_profit: 0, gross_loss: 0, winning_trades: 0, losing_trades: 0,
            total_trades_today: 0, open_positions_count: 0, daily_loss_cap: 0,
            remaining_loss_budget: 0, loss_used_pct: 0, circuit_breaker_hit: false,
        };
        const broker = rep?.broker || { connected: false, error: "", margin: { clear_cash: 0, option_buy_balance_available: 0, net_fno_margin_used: 0 }, orders: [], positions: [] };
        const openPos = rep?.open_positions || [];
        const stratRows = rep?.strategies || [];
        const trades = rep?.trades || [];
        const events = rep?.events || [];
        const q = st.search.trim().toLowerCase();
        const filtTrades = trades.filter((t) => !q || `${t.strategy_id} ${t.trading_symbol} ${t.exit_reason} ${t.entry_order_id}`.toLowerCase().includes(q));
        const filtBrokerOrders = (broker.orders || []).filter((o) => !q || `${o.trading_symbol} ${o.order_status} ${o.order_id} ${o.remark}`.toLowerCase().includes(q));
        const lossPct = Number(sum.loss_used_pct || 0);
        const lossCls = lossPct >= 80 ? "is-danger" : lossPct >= 45 ? "is-warn" : "";

        return `
            <div class="toolbar">
                <div class="btn-row">
                    <span class="tag">${esc(rep?.trading_date || "Today IST")}</span>
                    <span class="tag ${st.brokerStatus.connected ? "tag-on" : "tag-warn"}">${!brokerChecked ? "BROKER NOT CHECKED" : st.brokerStatus.connected ? "BROKER CONNECTED" : "BROKER OFFLINE"}</span>
                    <span class="tag ${st.runtime.enableLiveOrders ? "tag-live" : "tag-on"}">${st.runtime.mode}</span>
                </div>
                <div class="btn-row">
                    <button type="button" class="btn btn-ghost btn-sm" data-action="toggle-auto-refresh">Auto 10s: ${st.autoRefreshOrders ? "ON" : "OFF"}</button>
                    <button type="button" class="btn btn-primary btn-sm" data-action="refresh-orders" ${st.ordersBusy || !st.apiHealth.connected ? "disabled" : ""}>${st.brokerBusy ? "Connecting..." : st.brokerStatus.connected ? "Refresh Orders" : "Connect to Groww"}</button>
                </div>
            </div>

            ${sum.circuit_breaker_hit ? `<div class="breaker-banner" role="alert">DAILY MAX LOSS CIRCUIT BREAKER HIT — Strategy entries are paused for ${esc(rep?.trading_date || "today")}.</div>` : ""}

            <section class="kpi-grid" aria-label="Orders and P&L metrics">
                <div class="kpi">
                    <div class="kpi-label">Today's Groww F&amp;O Net P&amp;L</div>
                    <div class="kpi-value ${growwPnl.amount > 0 ? "pos" : growwPnl.amount < 0 ? "neg" : ""}">${growwPnl.value}</div>
                    <div class="kpi-sub">${growwPnl.detail}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Daily Loss Limit</div>
                    <div class="kpi-value ${lossPct >= 80 ? "neg" : ""}">INR ${Number(sum.remaining_loss_budget || 0).toLocaleString("en-IN")}</div>
                    <div class="kpi-sub">${lossPct}% used of INR ${Math.abs(Number(sum.daily_loss_cap || 0)).toLocaleString("en-IN")} cap</div>
                    <div class="loss-meter"><div class="loss-fill ${lossCls}" style="width:${Math.min(100, lossPct)}%"></div></div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Groww Free Margin</div>
                    <div class="kpi-value">INR ${Number(broker.margin?.option_buy_balance_available || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })}</div>
                    <div class="kpi-sub">Used INR ${Number(broker.margin?.net_fno_margin_used || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })} · Cash INR ${Number(broker.margin?.clear_cash || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Win / Loss Breakdown</div>
                    <div class="kpi-value">${sum.winning_trades}W / ${sum.losing_trades}L</div>
                    <div class="kpi-sub"><span class="pos">${fmtINR(sum.gross_profit)}</span> · <span class="neg">${fmtINR(sum.gross_loss)}</span></div>
                </div>
            </section>

            <section class="card">
                <div class="card-head">
                    <div>
                        <h2 class="card-title">Open Positions</h2>
                        <p class="card-sub">Live active option positions tracked by the ORB engine with SL &amp; Target levels.</p>
                    </div>
                    <span class="tag ${openPos.length ? "tag-on" : ""}">${openPos.length} Open</span>
                </div>
                ${openPos.length ? `<div class="stack">${openPos.map((p) => {
                    const upnl = p.unrealized_pnl;
                    const cls = upnl === null ? "" : upnl >= 0 ? "is-profit" : "is-loss";
                    return `
                        <div class="pos-card ${cls}">
                            <div class="row-top">
                                <span class="row-name">${esc(p.trading_symbol)}</span>
                                <span class="tag ${p.exchange === "BSE" ? "tag-bse" : "tag-nse"}">${esc(p.strategy_id)}</span>
                                <span class="tag">${esc(p.direction)} · ${esc(p.quantity)} qty</span>
                                ${p.trailing_sl_active ? `<span class="tag tag-on">TSL BREAKEVEN</span>` : ""}
                                <span class="tag ${p.paper ? "" : "tag-live"}">${p.paper ? "PAPER" : "LIVE"}</span>
                            </div>
                            <div class="pos-grid">
                                <div class="pos-stat"><span class="pos-stat-lbl">Entry / LTP</span><span class="pos-stat-val">INR ${Number(p.entry_premium).toFixed(2)} → ${p.current_ltp !== null ? `INR ${Number(p.current_ltp).toFixed(2)}` : "--"}</span></div>
                                <div class="pos-stat"><span class="pos-stat-lbl">Unrealized P&amp;L</span><span class="pos-stat-val ${upnl === null ? "" : upnl >= 0 ? "pos" : "neg"}">${upnl !== null ? fmtINR(upnl) : "--"}</span></div>
                                <div class="pos-stat"><span class="pos-stat-lbl">Stop Loss</span><span class="pos-stat-val neg">INR ${Number(p.option_sl).toFixed(2)}</span></div>
                                <div class="pos-stat"><span class="pos-stat-lbl">Target (1:2)</span><span class="pos-stat-val pos">INR ${Number(p.option_target).toFixed(2)}</span></div>
                            </div>
                            <div class="hint mono">Entry ID: ${esc(p.entry_order_id)} · SL ID: ${esc(p.sl_order_id || "software-SL")} · Entered ${esc(fmtTime(p.entry_time))}</div>
                        </div>
                    `;
                }).join("")}</div>` : '<div class="empty">No open positions right now.</div>'}
            </section>

            <section class="grid-equal">
                <article class="card">
                    <div class="card-head">
                        <div>
                            <h2 class="card-title">Strategy Loss Budget &amp; ORB Levels</h2>
                            <p class="card-sub">Per-strategy opening range, trade cap, and remaining loss limit.</p>
                        </div>
                    </div>
                    <div class="table-wrap">
                        <table>
                            <thead><tr><th>Strategy</th><th>ORB Range</th><th>Trades</th><th>Realized P&amp;L</th><th>Loss Cap Left</th></tr></thead>
                            <tbody>
                                ${stratRows.length ? stratRows.map((s) => `
                                    <tr>
                                        <td>
                                            <div class="mono" style="font-weight:700;">${esc(s.strategy_id)}</div>
                                            <div class="hint">${esc(s.exchange)}:${esc(s.index)} · ${s.enabled ? "ACTIVE" : "OFF"}${s.circuit_breaker_hit ? " · HALTED" : ""}</div>
                                        </td>
                                        <td class="mono">${s.opening_range ? `${s.opening_range.low}–${s.opening_range.high} <div class="hint">${s.opening_range.width_pct}%${s.opening_range.filtered_out ? " (SKIP)" : ""}</div>` : '<span class="hint">Waiting 09:30</span>'}</td>
                                        <td class="mono">${s.trades_today}/${s.max_trades_per_day}</td>
                                        <td class="mono ${s.realized_pnl > 0 ? "pos" : s.realized_pnl < 0 ? "neg" : ""}" style="font-weight:700;">${fmtINR(s.realized_pnl)}</td>
                                        <td class="mono">INR ${Number(s.remaining_loss_budget).toLocaleString("en-IN")}<div class="hint">of INR ${Math.abs(Number(s.daily_max_loss)).toLocaleString("en-IN")} (${s.loss_used_pct}%)</div></td>
                                    </tr>
                                `).join("") : '<tr><td colspan="5" class="empty">No strategy states loaded yet.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </article>

                <article class="card">
                    <div class="card-head">
                        <div>
                            <h2 class="card-title">Groww Live F&amp;O Orders</h2>
                            <p class="card-sub">${broker.connected ? `Synced directly from Groww (${filtBrokerOrders.length} orders today)` : (broker.error || "Click Refresh Orders to query Groww.")}</p>
                        </div>
                    </div>
                    <div class="table-wrap">
                        <table>
                            <thead><tr><th>Symbol</th><th>Side / Type</th><th>Qty</th><th>Price</th><th>Status</th></tr></thead>
                            <tbody>
                                ${filtBrokerOrders.length ? filtBrokerOrders.map((o) => `
                                    <tr>
                                        <td class="mono">${esc(o.trading_symbol)}<div class="hint">${esc(o.order_id)}</div></td>
                                        <td class="mono">${esc(o.transaction_type)} ${esc(o.order_type)}<div class="hint">${esc(o.product)}</div></td>
                                        <td class="mono">${o.filled_quantity}/${o.quantity}</td>
                                        <td class="mono">${o.average_fill_price ? `INR ${o.average_fill_price}` : (o.price ? `INR ${o.price}` : "MKT")}${o.trigger_price ? `<div class="hint">Trig INR ${o.trigger_price}</div>` : ""}</td>
                                        <td><span class="tag ${statusTagClass(o.order_status)}">${esc(o.order_status)}</span>${o.remark ? `<div class="hint">${esc(o.remark)}</div>` : ""}</td>
                                    </tr>
                                `).join("") : '<tr><td colspan="5" class="empty">No Groww F&amp;O orders today.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </article>
            </section>

            <section class="grid-equal">
                <article class="card">
                    <div class="card-head">
                        <div>
                            <h2 class="card-title">Completed Trades &amp; Realized P&amp;L</h2>
                            <p class="card-sub">Closed trades with entry/exit premiums, net INR P&amp;L, and exit trigger.</p>
                        </div>
                        <span class="tag">${filtTrades.length}</span>
                    </div>
                    <div class="table-wrap">
                        <table>
                            <thead><tr><th>Contract</th><th>Qty</th><th>Entry → Exit</th><th>P&amp;L</th><th>Reason</th></tr></thead>
                            <tbody>
                                ${filtTrades.length ? filtTrades.map((t) => `
                                    <tr>
                                        <td class="mono">${esc(t.trading_symbol)}<div class="hint">${esc(t.strategy_id)} · ${t.paper ? "PAPER" : "LIVE"}</div></td>
                                        <td class="mono">${esc(t.quantity)}</td>
                                        <td class="mono">INR ${Number(t.entry_premium || 0).toFixed(2)} → INR ${Number(t.exit_premium || 0).toFixed(2)}</td>
                                        <td class="mono ${Number(t.pnl) >= 0 ? "pos" : "neg"}" style="font-weight:700;">${fmtINR(t.pnl)}</td>
                                        <td><span class="tag">${esc(t.exit_reason)}</span><div class="hint">${esc(fmtTime(t.exit_time))}</div></td>
                                    </tr>
                                `).join("") : '<tr><td colspan="5" class="empty">No completed trades yet today.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </article>

                <article class="card">
                    <div class="card-head">
                        <div>
                            <h2 class="card-title">Engine Execution Log (CSV)</h2>
                            <p class="card-sub">Today's ORB lock, entry, TSL, and exit events.</p>
                        </div>
                        <span class="tag">${events.length}</span>
                    </div>
                    <div class="table-wrap" style="max-height:360px;overflow-y:auto;">
                        <table>
                            <thead><tr><th>IST</th><th>Event</th><th>Details</th></tr></thead>
                            <tbody>
                                ${events.length ? events.slice(0, 25).map((ev) => `
                                    <tr>
                                        <td class="mono">${esc(ev.timestamp_ist)}</td>
                                        <td><span class="tag ${statusTagClass(ev.event)}">${esc(ev.event)}</span></td>
                                        <td><div class="mono">${esc(ev.option_symbol || ev.underlying)} ${ev.pnl ? `(${fmtINR(ev.pnl)})` : ""}</div><div class="hint">${esc(ev.reason || ev.order_id)}</div></td>
                                    </tr>
                                `).join("") : '<tr><td colspan="3" class="empty">No execution events recorded yet today.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </article>
            </section>
        `;
    }

    function renderFlags(st) {
        const q = st.search.trim().toLowerCase();
        const ok = (en, txt) => (st.flagFilter === "all" || (st.flagFilter === "enabled" ? en : !en)) && (!q || txt.toLowerCase().includes(q));
        const strats = st.strategies.filter((s) => ok(s.enabled, `${s.id} ${s.index} ${s.exchange}`));
        const flags = st.featureFlags.filter((f) => ok(f.enabled, `${f.key} ${f.name} ${f.cat} ${f.desc}`));

        return `
            <div class="toolbar">
                <div class="tabs" role="group" aria-label="Status filter">
                    ${["all", "enabled", "disabled"].map((f) => `<button type="button" class="tab ${st.flagFilter === f ? "is-active" : ""}" data-action="flag-filter" data-filter="${f}">${f[0].toUpperCase() + f.slice(1)}</button>`).join("")}
                </div>
                <button type="button" class="btn btn-primary btn-sm" data-action="add-strategy">+ Add Strategy</button>
            </div>

            <section class="card">
                <div class="card-head">
                    <div><h2 class="card-title">Strategy Instances</h2><p class="card-sub">Persisted to <code>config/strategies.json</code>.</p></div>
                    <span class="tag">${strats.length}</span>
                </div>
                <div class="stack">
                    ${strats.map((s) => `
                        <div class="row-item ${s.enabled ? "is-on" : ""}">
                            <div class="row-main">
                                <div class="row-top">
                                    <span class="row-name">${esc(s.id)}</span>
                                    <span class="tag ${s.exchange === "BSE" ? "tag-bse" : "tag-nse"}">${esc(s.exchange)} · ${esc(s.index)}</span>
                                    <span class="tag ${s.enabled ? "tag-on" : ""}">${s.enabled ? "ACTIVE" : "OFF"}</span>
                                    <span class="tag">${esc(s.lots)} lot (${estQty(s)} qty)</span>
                                </div>
                                <div class="row-meta">
                                    <span>${s.strike_offset === 0 ? "ATM" : `${s.strike_offset}-step ITM`}</span>
                                    <span>Cutoff ${esc(s.params.entry_cutoff)} IST</span>
                                    <span>Square-off ${esc(s.params.square_off_time)} IST</span>
                                </div>
                            </div>
                            <div class="row-actions">
                                <button type="button" class="btn btn-ghost btn-sm" data-action="edit-strategy" data-id="${esc(s.id)}">Config</button>
                                <button type="button" class="switch" role="switch" aria-checked="${s.enabled}" aria-label="Toggle ${esc(s.id)}" data-action="toggle-strategy" data-id="${esc(s.id)}"></button>
                            </div>
                        </div>
                    `).join("") || '<div class="empty">No matching strategies.</div>'}
                </div>
            </section>

            <section class="card">
                <div class="card-head">
                    <div><h2 class="card-title">Risk &amp; Signal Guardrails</h2><p class="card-sub">Core ORB execution protections.</p></div>
                    <span class="tag">${flags.length}</span>
                </div>
                <div class="stack">
                    ${flags.map((f) => `
                        <div class="row-item ${f.enabled ? "is-on" : ""}">
                            <div class="row-main">
                                <div class="row-top">
                                    <span class="row-name">${esc(f.name)}</span>
                                    <span class="tag">${esc(f.cat)}</span>
                                    <span class="tag ${f.tag === "PROD" ? "tag-warn" : ""}">${esc(f.tag)}</span>
                                </div>
                                <div class="row-meta">${esc(f.desc)}</div>
                                ${!f.enabled ? `<div class="row-warn">${esc(f.warn)}</div>` : ""}
                            </div>
                            <div class="row-actions">
                                <button type="button" class="switch" role="switch" aria-checked="${f.enabled}" aria-label="Toggle ${esc(f.name)}" data-action="toggle-flag" data-key="${esc(f.key)}"></button>
                            </div>
                        </div>
                    `).join("") || '<div class="empty">No matching flags.</div>'}
                </div>
            </section>
        `;
    }

    function renderConfig(st) {
        const d = st.draft;
        const errs = st.errors || {};
        const orig = st.strategies.find((s) => s.id === st.selectedId);
        const dirty = (k, p = false) => orig && d && String((p ? orig.params?.[k] : orig[k]) ?? "") !== String((p ? d.params?.[k] : d[k]) ?? "");
        const fld = (k, lbl, html, hint = "", p = false) => `
            <div class="field ${dirty(k, p) ? "is-dirty" : ""} ${errs[k] ? "has-error" : ""}">
                <label for="cfg_${k}">${esc(lbl)}</label>${html}
                ${errs[k] ? `<span class="err">${esc(errs[k])}</span>` : hint ? `<span class="hint">${esc(hint)}</span>` : ""}
            </div>
        `;

        return `
            <div class="toolbar">
                <div class="tabs" role="tablist">
                    <button type="button" role="tab" class="tab ${st.configTab === "strategy" ? "is-active" : ""}" data-action="config-tab" data-tab="strategy">Strategy Parameters</button>
                    <button type="button" role="tab" class="tab ${st.configTab === "runtime" ? "is-active" : ""}" data-action="config-tab" data-tab="runtime">Live Orders &amp; Runtime</button>
                </div>
                ${st.configTab === "strategy" ? `
                    <div class="btn-row">
                        <select id="strategySelector" class="picker-select" aria-label="Select strategy">
                            ${st.strategies.map((s) => `<option value="${esc(s.id)}" ${s.id === st.selectedId ? "selected" : ""}>${esc(s.id)} (${esc(s.index)} · ${s.enabled ? "ON" : "OFF"})</option>`).join("")}
                        </select>
                        <button type="button" class="btn btn-secondary btn-sm" data-action="add-strategy">+ New</button>
                    </div>
                ` : ""}
            </div>

            ${st.configTab === "strategy" && d ? `
                <form class="card" id="configForm" novalidate>
                    <div class="card-head">
                        <div>
                            <h2 class="card-title mono">${esc(d.id)}</h2>
                            <p class="card-sub">Estimated order quantity: <strong>${estQty(d)}</strong> (${esc(d.lots)} lot × ${d.lot_size_override || INDEX_LOT_HINTS[d.index] || 50})</p>
                        </div>
                        ${st.strategies.length > 1 ? `<button type="button" class="btn btn-danger btn-sm" data-action="delete-strategy" data-id="${esc(d.id)}">Remove</button>` : ""}
                    </div>
                    <div class="form-grid">
                        ${fld("index", "Index", `<select id="cfg_index" name="index">${SUPPORTED_INDICES.map((i) => `<option value="${i}" ${d.index === i ? "selected" : ""}>${i} (${INDEX_LOT_HINTS[i]}/lot)</option>`).join("")}</select>`)}
                        ${fld("lots", "Lots", `<input id="cfg_lots" name="lots" type="number" min="1" max="100" value="${esc(d.lots)}">`, "Multiplied by live Groww lot size")}
                        ${fld("lot_size_override", "Lot Size Override", `<input id="cfg_lot_size_override" name="lot_size_override" type="number" min="1" placeholder="Auto (${INDEX_LOT_HINTS[d.index]})" value="${esc(d.lot_size_override ?? "")}">`, "Blank = auto from Groww")}
                        ${fld("strike_offset", "Strike Offset", `<input id="cfg_strike_offset" name="strike_offset" type="number" min="0" max="5" value="${esc(d.strike_offset)}">`, "0 = ATM, 1 = 1-step ITM")}
                        ${fld("window_minutes", "ORB Window (min)", `<input id="cfg_window_minutes" name="param.window_minutes" type="number" min="5" max="60" step="5" value="${esc(d.params.window_minutes)}">`, "15 = 09:15–09:30 IST", true)}
                        ${fld("entry_mode", "Entry Trigger", `<select id="cfg_entry_mode" name="param.entry_mode"><option value="candle_close" ${d.params.entry_mode === "candle_close" ? "selected" : ""}>5m Candle Close</option><option value="ltp_buffer" ${d.params.entry_mode === "ltp_buffer" ? "selected" : ""}>LTP + Buffer</option></select>`, "", true)}
                        ${fld("sl_mode", "Spot SL Mode", `<select id="cfg_sl_mode" name="param.sl_mode"><option value="range" ${d.params.sl_mode === "range" ? "selected" : ""}>Opposite ORB Edge</option><option value="midpoint" ${d.params.sl_mode === "midpoint" ? "selected" : ""}>ORB Midpoint</option></select>`, "", true)}
                        ${fld("option_sl_pct", "Option SL (%)", `<input id="cfg_option_sl_pct" name="param.option_sl_pct" type="number" min="1" max="80" step="0.5" value="${esc(d.params.option_sl_pct)}">`, "Recommended 20–25%", true)}
                        ${fld("risk_reward", "Take-Profit (1:N)", `<input id="cfg_risk_reward" name="param.risk_reward" type="number" min="0.5" max="10" step="0.1" value="${esc(d.params.risk_reward)}">`, "Default 2.0", true)}
                        ${fld("min_range_pct", "Min ORB %", `<input id="cfg_min_range_pct" name="param.min_range_pct" type="number" min="0" max="10" step="0.05" value="${esc(d.params.min_range_pct)}">`, "", true)}
                        ${fld("max_range_pct", "Max ORB %", `<input id="cfg_max_range_pct" name="param.max_range_pct" type="number" min="0.1" max="20" step="0.1" value="${esc(d.params.max_range_pct)}">`, "", true)}
                        ${fld("max_trades_per_day", "Max Trades / Day", `<input id="cfg_max_trades_per_day" name="param.max_trades_per_day" type="number" min="1" max="10" value="${esc(d.params.max_trades_per_day)}">`, "Max 1 CE + 1 PE", true)}
                        ${fld("daily_max_loss", "Daily Max Loss (INR)", `<input id="cfg_daily_max_loss" name="param.daily_max_loss" type="number" max="0" step="100" value="${esc(d.params.daily_max_loss)}">`, "Negative INR cap", true)}
                        ${fld("entry_cutoff", "Entry Cutoff (IST)", `<input id="cfg_entry_cutoff" name="param.entry_cutoff" type="text" value="${esc(d.params.entry_cutoff)}">`, "e.g. 14:30", true)}
                        ${fld("square_off_time", "Square-Off (IST)", `<input id="cfg_square_off_time" name="param.square_off_time" type="text" value="${esc(d.params.square_off_time)}">`, "e.g. 15:15", true)}
                    </div>
                    <div class="form-foot">
                        <span class="hint">${st.dirty ? "Unsaved changes ready." : "Synced with saved configuration."}</span>
                        <div class="btn-row">
                            <button type="button" class="btn btn-ghost" data-action="discard" ${st.dirty ? "" : "disabled"}>Discard</button>
                            <button type="submit" class="btn btn-primary" ${st.dirty ? "" : "disabled"}>Save Configuration</button>
                        </div>
                    </div>
                </form>
            ` : `
                <article class="card">
                    <div class="card-head">
                        <div>
                            <h2 class="card-title">Live Order Execution Gate</h2>
                            <p class="card-sub">Stored in isolated <code>data/runtime_mode.json</code> (never modifies <code>.env</code> secrets). Switching back to PAPER is an instant kill-switch.</p>
                        </div>
                        <span class="tag ${st.runtime.enableLiveOrders ? "tag-live" : "tag-on"}">${st.runtime.mode}</span>
                    </div>
                    <div class="exec-box ${st.runtime.enableLiveOrders ? "is-live" : ""}">
                        <div>
                            <div class="row-name">${st.runtime.enableLiveOrders ? "LIVE ORDERS ENABLED" : "PAPER MODE (SIMULATED ONLY)"}</div>
                            <div class="hint" style="margin-top:4px;">
                                ${st.runtime.enableLiveOrders
                                    ? "Active strategies will submit real Groww F&O MIS orders. Click to immediately revert to PAPER mode."
                                    : "All broker order calls are blocked and simulated. Requires typing 'LIVE' to arm real execution."}
                            </div>
                        </div>
                        <button
                            type="button"
                            class="switch switch-danger"
                            role="switch"
                            aria-checked="${st.runtime.enableLiveOrders}"
                            aria-label="Enable live orders"
                            data-action="toggle-live-mode"
                        ></button>
                    </div>
                    <div class="form-grid">
                        <div class="field"><label>Strategies File</label><input type="text" value="${esc(st.runtime.configFile)}" disabled></div>
                        <div class="field"><label>Trading Clock</label><input type="text" value="Asia/Kolkata (IST)" disabled></div>
                        <div class="field"><label>Access Protection</label><input type="text" value="Cloudflare Zero Trust" disabled></div>
                    </div>
                </article>
            `}
        `;
    }

    function renderInspector(st) {
        const json = JSON.stringify(Storage.exportPayload(st.strategies), null, 2);
        const q = st.search.trim().toLowerCase();
        const logs = st.auditLog.filter((l) => !q || `${l.action} ${l.target} ${l.detail}`.toLowerCase().includes(q));
        return `
            <section class="grid-equal">
                <article class="card">
                    <div class="card-head">
                        <div><h2 class="card-title mono">config/strategies.json</h2><p class="card-sub">Live schema exported to engine.</p></div>
                        <div class="btn-row">
                            <button type="button" class="btn btn-secondary btn-sm" data-action="copy-json">Copy</button>
                            <button type="button" class="btn btn-secondary btn-sm" data-action="download-json">Export</button>
                            <button type="button" class="btn btn-secondary btn-sm" data-action="import-json">Import</button>
                            <button type="button" class="btn btn-danger btn-sm" data-action="reset-all">Reset</button>
                        </div>
                    </div>
                    <pre class="json-box"><code>${esc(json)}</code></pre>
                </article>
                <article class="card">
                    <div class="card-head">
                        <div><h2 class="card-title">Audit Log</h2><p class="card-sub">Persisted config &amp; mode changes.</p></div>
                        <button type="button" class="btn btn-ghost btn-sm" data-action="clear-audit">Clear</button>
                    </div>
                    <div class="table-wrap" style="max-height:460px;overflow-y:auto;">
                        ${logs.length ? `<table><thead><tr><th>IST</th><th>Action</th><th>Detail</th></tr></thead><tbody>${logs.map((l) => `<tr><td class="mono">${esc(fmtTime(l.ts))}</td><td><span class="tag">${esc(l.action)}</span></td><td><span class="mono">${esc(l.target)}</span> — ${esc(l.detail)}</td></tr>`).join("")}</tbody></table>` : '<div class="empty">No events yet.</div>'}
                    </div>
                </article>
            </section>
        `;
    }

    function renderAll(st) {
        document.documentElement.setAttribute("data-theme", st.ui.theme);
        document.getElementById("themeToggleBtn").setAttribute("aria-pressed", String(st.ui.theme === "dark"));
        document.getElementById("appShell").classList.toggle("is-collapsed", Boolean(st.ui.sidebarCollapsed));
        document.getElementById("sidebarCollapseBtn").setAttribute("aria-expanded", String(!st.ui.sidebarCollapsed));

        const activeCount = st.strategies.filter((s) => s.enabled).length;
        document.getElementById("navActiveCount").textContent = String(activeCount);
        document.getElementById("mobileActiveCount").textContent = String(activeCount);
        const ordersCount = st.ordersReport
            ? Number(st.ordersReport.summary?.open_positions_count || 0) + Number(st.ordersReport.summary?.total_trades_today || 0)
            : 0;
        const navOrd = document.getElementById("navOrdersCount");
        const mobOrd = document.getElementById("mobileOrdersCount");
        if (navOrd) navOrd.textContent = String(ordersCount);
        if (mobOrd) mobOrd.textContent = String(ordersCount);
        document.getElementById("navDirtyDot").hidden = !st.dirty;
        document.getElementById("mobileDirtyDot").hidden = !st.dirty;
        document.getElementById("dirtyBanner").hidden = !st.dirty;

        const live = Boolean(st.runtime.enableLiveOrders);
        document.getElementById("liveRibbon").hidden = !live;
        const sbMode = document.getElementById("sidebarModeBtn");
        sbMode.classList.toggle("is-live", live);
        sbMode.innerHTML = `<span class="dot ${live ? "dot-danger" : "dot-safe"}"></span><span class="nav-label">${live ? "LIVE ORDERS ON" : "PAPER MODE"}</span>`;
        const tbMode = document.getElementById("topbarModeBtn");
        tbMode.classList.toggle("is-live", live);
        tbMode.innerHTML = `<span class="dot ${live ? "dot-danger" : "dot-safe"}"></span><span>${live ? "LIVE" : "PAPER"}</span>`;

        const apiStatus = document.getElementById("topbarApiStatus");
        apiStatus.classList.toggle("is-online", st.apiHealth.connected);
        apiStatus.classList.toggle("is-pending", !st.apiHealth.connected);
        apiStatus.querySelector(".dot").className = `dot ${st.apiHealth.connected ? "dot-safe" : "dot-warn"}`;
        apiStatus.title = st.apiHealth.connected ? "FastAPI online" : "FastAPI offline";
        apiStatus.setAttribute("aria-label", apiStatus.title);

        const databaseStatus = document.getElementById("topbarDatabaseStatus");
        databaseStatus.classList.toggle("is-online", st.apiHealth.dbReady);
        databaseStatus.classList.toggle("is-pending", !st.apiHealth.dbReady);
        databaseStatus.querySelector(".dot").className = `dot ${st.apiHealth.dbReady ? "dot-safe" : "dot-warn"}`;
        databaseStatus.title = st.apiHealth.dbReady ? "PostgreSQL ready" : "PostgreSQL deferred";
        databaseStatus.setAttribute("aria-label", databaseStatus.title);

        const brokerChecked = Boolean(st.brokerStatus.checkedAt);
        const brokerLabel = st.brokerBusy
            ? "Connecting..."
            : st.brokerStatus.connected
                ? "Refresh Groww"
                : brokerChecked
                    ? "Retry Groww"
                    : "Connect Groww";
        const growwButton = document.getElementById("topbarGrowwBtn");
        growwButton.disabled = !st.apiHealth.connected || st.ordersBusy || st.brokerBusy;
        growwButton.title = st.brokerBusy
            ? "Fetching read-only Groww account data"
            : st.brokerStatus.connected
                ? "Refresh Groww F&O P&L (read-only)"
                : "Connect to Groww for read-only F&O P&L";
        growwButton.setAttribute("aria-label", growwButton.title);
        document.getElementById("topbarGrowwDot").className = `dot ${
            st.brokerBusy ? "dot-warn" : st.brokerStatus.connected ? "dot-safe" : brokerChecked ? "dot-danger" : "dot-muted"
        }`;
        document.getElementById("topbarGrowwLabel").textContent = brokerLabel;

        document.getElementById("pageTitle").textContent = VIEW_TITLES[st.activeView] || "Overview";
        document.querySelectorAll(".nav-item, .mobile-nav-item").forEach((b) => {
            const on = b.dataset.view === st.activeView;
            b.classList.toggle("is-active", on);
            if (on) b.setAttribute("aria-current", "page");
            else b.removeAttribute("aria-current");
        });

        const main = document.getElementById("mainContent");
        if (st.activeView === "overview") main.innerHTML = renderOverview(st);
        else if (st.activeView === "orders") main.innerHTML = renderOrders(st);
        else if (st.activeView === "flags") main.innerHTML = renderFlags(st);
        else if (st.activeView === "config") main.innerHTML = renderConfig(st);
        else main.innerHTML = renderInspector(st);
    }

    /* Actions */
    function selectStrategy(id) {
        const t = store.state.strategies.find((s) => s.id === id) || store.state.strategies[0];
        store.state.selectedId = t ? t.id : "";
        store.state.draft = t ? clone(t) : null;
        store.state.dirty = false;
        store.state.errors = {};
    }

    async function pushStrategies(list) {
        if (!store.state.apiHealth.connected) return false;
        try { await Api.saveStrategies(Storage.exportPayload(list)); return true; }
        catch (e) { toast(`Saved locally; API sync failed: ${e.message}`, "warn"); return false; }
    }

    async function refreshOrdersSummary({ includeBroker = false, silent = true } = {}) {
        if (!store.state.apiHealth.connected || store.state.ordersBusy) return;
        store.state.ordersBusy = true;
        if (includeBroker) store.state.brokerBusy = true;
        try {
            const report = await Api.getOrdersSummary(includeBroker);
            store.state.ordersReport = report;
            if (includeBroker) {
                const broker = report.broker || {};
                store.state.brokerStatus = {
                    connected: Boolean(broker.connected),
                    checkedAt: broker.fetched_at || new Date().toISOString(),
                };
                if (!silent) {
                    toast(
                        broker.connected ? "Groww connected; read-only account data refreshed." : "Groww connection failed. Check broker settings and server logs.",
                        broker.connected ? "success" : "error",
                    );
                }
            } else if (!silent) {
                toast("Orders & P&L refreshed.", "success");
            }
        } catch (e) {
            if (includeBroker) {
                store.state.brokerStatus = {
                    connected: false,
                    checkedAt: new Date().toISOString(),
                };
            }
            if (!silent) toast(includeBroker ? "Groww connection failed. Check broker settings and server logs." : `Orders refresh failed: ${e.message}`, "error");
        } finally {
            if (includeBroker) store.state.brokerBusy = false;
            store.state.ordersBusy = false;
        }
    }

    async function syncFromApi({ silent = false } = {}) {
        const h = await Api.health();
        store.state.apiHealth = h;
        if (!h.connected) { if (!silent) toast("Offline — using local storage.", "info"); return; }
        try {
            const data = await Api.getStrategies();
            const live = Boolean(data.enable_live_orders);
            store.state.runtime = { mode: live ? "LIVE" : "PAPER", enableLiveOrders: live, configFile: data.config_file || "config/strategies.json" };
            if (Array.isArray(data.strategies) && data.strategies.length) {
                store.state.strategies = data.strategies.map((s) => ({
                    id: s.id, strategy: s.strategy, enabled: Boolean(s.enabled), index: s.index,
                    exchange: s.exchange || "NSE", product: s.product || "MIS", lots: Number(s.lots || 1),
                    lot_size_override: s.lot_size_override ?? null, strike_offset: Number(s.strike_offset || 0),
                    params: { ...DEFAULT_STRATEGIES[0].params, ...(s.params || {}) },
                }));
                selectStrategy(store.state.selectedId || store.state.strategies[0].id);
            }
            await refreshOrdersSummary({ includeBroker: store.state.brokerStatus.connected, silent: true });
            if (!silent) toast("Synced with FastAPI.", "success");
        } catch (e) { if (!silent) toast(`Sync failed: ${e.message}`, "error"); }
    }

    async function switchLiveMode(enableLive, confirmText = "") {
        if (store.state.apiHealth.connected) {
            const res = await Api.setMode(enableLive, confirmText);
            store.state.runtime = { ...store.state.runtime, mode: res.mode, enableLiveOrders: Boolean(res.enable_live_orders) };
        } else {
            store.state.runtime = { ...store.state.runtime, mode: enableLive ? "LIVE" : "PAPER", enableLiveOrders: enableLive };
        }
        store.audit(enableLive ? "LIVE_MODE_ENABLED" : "PAPER_MODE_RESTORED", "runtime_mode", `enable_live_orders=${enableLive}`);
        toast(enableLive ? "LIVE TRADING ENABLED — real orders active!" : "Switched safely back to PAPER mode.", enableLive ? "warn" : "success");
    }

    function openLiveModeDialog() {
        if (store.state.runtime.enableLiveOrders) {
            switchLiveMode(false).catch((e) => toast(e.message, "error"));
            return;
        }
        const active = store.state.strategies.filter((s) => s.enabled);
        const summary = active.length
            ? active.map((s) => `<li><code>${esc(s.id)}</code> — ${esc(s.exchange)}:${esc(s.index)}, <strong>${s.lots} lot (${estQty(s)} qty)</strong>, max loss ${fmtINR(s.params.daily_max_loss)}</li>`).join("")
            : "<li>No strategies currently enabled.</li>";
        Modal.open({
            title: "Enable Live Order Execution?",
            body: `
                <p class="hint" style="font-size:13px;color:var(--text-2);margin:0;">Enabling <strong>LIVE</strong> mode allows active strategies to place real Groww F&amp;O orders:</p>
                <ul style="margin:0;padding-left:18px;font-size:12.5px;">${summary}</ul>
                <div class="field">
                    <label for="liveConfirmInput">Type <code>LIVE</code> to confirm</label>
                    <input id="liveConfirmInput" type="text" placeholder="LIVE" autocomplete="off">
                    <span class="err" id="liveConfirmErr"></span>
                </div>
            `,
            footer: `
                <button type="button" class="btn btn-ghost" data-close-modal="1">Cancel</button>
                <button type="button" class="btn btn-danger" id="confirmLiveBtn">Enable Live Orders</button>
            `,
            onMount() {
                const inp = document.getElementById("liveConfirmInput");
                const btn = document.getElementById("confirmLiveBtn");
                inp.focus();
                const submitLive = async () => {
                    if (inp.value.trim().toUpperCase() !== "LIVE") {
                        document.getElementById("liveConfirmErr").textContent = "Please type LIVE exactly.";
                        return;
                    }
                    btn.disabled = true;
                    try {
                        await switchLiveMode(true, "LIVE");
                        Modal.close();
                    } catch (e) {
                        document.getElementById("liveConfirmErr").textContent = e.message;
                        btn.disabled = false;
                    }
                };
                btn.addEventListener("click", submitLive);
                inp.addEventListener("keydown", (ev) => {
                    if (ev.key === "Enter") {
                        ev.preventDefault();
                        submitLive();
                    }
                });
            },
        });
    }

    async function saveDraft() {
        const d = store.state.draft;
        if (!d) return;
        const c = Validator.validate(d, store.state.strategies, store.state.selectedId);
        if (!c.valid) { store.state.errors = c.errors; toast("Fix validation errors first.", "error"); return; }
        const clean = clone(d);
        clean.lots = Number(clean.lots);
        clean.lot_size_override = clean.lot_size_override === "" || clean.lot_size_override === null ? null : Number(clean.lot_size_override);
        clean.strike_offset = Number(clean.strike_offset);
        for (const k of ["window_minutes", "min_range_pct", "max_range_pct", "option_sl_pct", "risk_reward", "max_trades_per_day", "daily_max_loss"]) {
            clean.params[k] = Number(clean.params[k]);
        }
        const next = store.state.strategies.map((s) => (s.id === store.state.selectedId ? clean : s));
        store.state.strategies = next;
        store.state.draft = clone(clean);
        store.state.dirty = false;
        store.state.errors = {};
        store.audit("CONFIG_SAVED", clean.id, `${clean.index} ${clean.lots} lot (${estQty(clean)} qty).`);
        const ok = await pushStrategies(next);
        toast(`Saved ${clean.id}${ok ? " to server" : ""}.`, "success");
    }

    function openAddModal() {
        Modal.open({
            title: "Add Strategy Instance",
            body: `
                <div class="field"><label for="newId">Strategy ID</label><input id="newId" type="text" placeholder="orb_finnifty"></div>
                <div class="field"><label for="newIdx">Index</label><select id="newIdx">${SUPPORTED_INDICES.map((i) => `<option value="${i}">${i} (${INDEX_LOT_HINTS[i]}/lot)</option>`).join("")}</select></div>
                <div class="field"><label for="newLots">Lots</label><input id="newLots" type="number" min="1" max="100" value="1"></div>
                <span class="err" id="newErr"></span>
            `,
            footer: `<button type="button" class="btn btn-ghost" data-close-modal="1">Cancel</button><button type="button" class="btn btn-primary" id="doAddBtn">Create</button>`,
            onMount() {
                document.getElementById("newId").focus();
                document.getElementById("doAddBtn").addEventListener("click", async () => {
                    const id = document.getElementById("newId").value.trim();
                    const index = document.getElementById("newIdx").value;
                    const lots = Number(document.getElementById("newLots").value);
                    const item = { ...clone(DEFAULT_STRATEGIES[0]), id, index, exchange: index === "SENSEX" ? "BSE" : "NSE", lots, enabled: false };
                    const c = Validator.validate(item, store.state.strategies);
                    if (!c.valid) { document.getElementById("newErr").textContent = Object.values(c.errors)[0]; return; }
                    const next = [...store.state.strategies, item];
                    store.state.strategies = next;
                    selectStrategy(id);
                    store.audit("STRATEGY_ADDED", id, `${index} (${lots} lot) created.`);
                    await pushStrategies(next);
                    Modal.close();
                    toast(`Added ${id}.`, "success");
                });
            },
        });
    }

    /* Events */
    function bindEvents() {
        const sidebar = document.getElementById("sidebar");
        const backdrop = document.getElementById("sidebarBackdrop");
        const mobileBtn = document.getElementById("mobileMenuBtn");
        const closeNav = () => { sidebar.classList.remove("is-mobile-open"); backdrop.hidden = true; mobileBtn.setAttribute("aria-expanded", "false"); };

        document.querySelectorAll(".nav-item, .mobile-nav-item").forEach((b) => b.addEventListener("click", () => {
            store.state.activeView = b.dataset.view;
            if (b.dataset.view === "orders") refreshOrdersSummary({ includeBroker: store.state.brokerStatus.connected, silent: true });
            closeNav();
            scrollTo({ top: 0, behavior: "smooth" });
        }));
        document.getElementById("sidebarCollapseBtn").addEventListener("click", () => {
            store.state.ui = { ...store.state.ui, sidebarCollapsed: !store.state.ui.sidebarCollapsed };
        });
        mobileBtn.addEventListener("click", () => {
            const open = !sidebar.classList.contains("is-mobile-open");
            sidebar.classList.toggle("is-mobile-open", open);
            backdrop.hidden = !open;
            mobileBtn.setAttribute("aria-expanded", String(open));
        });
        backdrop.addEventListener("click", closeNav);
        document.getElementById("themeToggleBtn").addEventListener("click", () => {
            store.state.ui = { ...store.state.ui, theme: store.state.ui.theme === "dark" ? "light" : "dark" };
        });
        document.getElementById("globalSearch").addEventListener("input", (e) => { store.state.search = e.target.value; });
        document.getElementById("syncApiBtn").addEventListener("click", () => syncFromApi());
        document.getElementById("topbarGrowwBtn").addEventListener("click", () => refreshOrdersSummary({ includeBroker: true, silent: false }));
        document.getElementById("topbarAuditBtn").addEventListener("click", () => {
            store.state.activeView = "inspector";
            scrollTo({ top: 0, behavior: "smooth" });
        });
        document.getElementById("topbarModeBtn").addEventListener("click", openLiveModeDialog);
        document.getElementById("sidebarModeBtn").addEventListener("click", openLiveModeDialog);
        document.getElementById("ribbonKillBtn").addEventListener("click", () => switchLiveMode(false).catch((e) => toast(e.message, "error")));
        document.getElementById("bannerSaveBtn").addEventListener("click", saveDraft);
        document.getElementById("bannerDiscardBtn").addEventListener("click", () => { selectStrategy(store.state.selectedId); toast("Changes discarded.", "info"); });
        document.getElementById("modalCloseBtn").addEventListener("click", Modal.close);
        document.getElementById("modalOverlay").addEventListener("click", (e) => { if (e.target.id === "modalOverlay" || e.target.dataset.closeModal) Modal.close(); });
        document.addEventListener("keydown", (e) => { if (e.key === "Escape") { Modal.close(); closeNav(); } });

        document.getElementById("jsonFileInput").addEventListener("change", async (e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (!file) return;
            try {
                const parsed = JSON.parse(await file.text());
                const c = Validator.validateImport(parsed);
                if (!c.valid) { toast(c.message, "error"); return; }
                store.state.strategies = parsed.strategies;
                selectStrategy(parsed.strategies[0].id);
                store.audit("JSON_IMPORTED", file.name, `${parsed.strategies.length} strategies loaded.`);
                await pushStrategies(parsed.strategies);
                toast(`Imported ${file.name}.`, "success");
            } catch (err) { toast(`Invalid JSON: ${err.message}`, "error"); }
        });

        const main = document.getElementById("mainContent");
        main.addEventListener("click", async (e) => {
            const el = e.target.closest("[data-action]");
            if (!el) return;
            const act = el.dataset.action;
            if (act === "toggle-strategy") {
                const id = el.dataset.id;
                const next = store.state.strategies.map((s) => (s.id === id ? { ...s, enabled: !s.enabled } : s));
                const ch = next.find((s) => s.id === id);
                store.state.strategies = next;
                if (store.state.selectedId === id && store.state.draft) store.state.draft = { ...store.state.draft, enabled: ch.enabled };
                store.audit(ch.enabled ? "ENABLED" : "DISABLED", id, `${ch.index} (${ch.lots} lot)`);
                const ok = await pushStrategies(next);
                toast(`${id} ${ch.enabled ? "enabled" : "disabled"}${ok ? " & synced" : ""}.`, "success");
            } else if (act === "toggle-flag") {
                const k = el.dataset.key;
                const next = store.state.featureFlags.map((f) => (f.key === k ? { ...f, enabled: !f.enabled } : f));
                const ch = next.find((f) => f.key === k);
                store.state.featureFlags = next;
                store.audit(ch.enabled ? "FLAG_ON" : "FLAG_OFF", k, ch.name);
                toast(`${ch.name} ${ch.enabled ? "on" : "off"}.`, ch.enabled ? "success" : "warn");
            } else if (act === "toggle-live-mode") {
                openLiveModeDialog();
            } else if (act === "refresh-orders") {
                await refreshOrdersSummary({ includeBroker: true, silent: false });
            } else if (act === "connect-broker") {
                await refreshOrdersSummary({ includeBroker: true, silent: false });
            } else if (act === "toggle-auto-refresh") {
                store.state.autoRefreshOrders = !store.state.autoRefreshOrders;
                toast(`Auto-refresh ${store.state.autoRefreshOrders ? "enabled (10s)" : "paused"}.`, "info");
            } else if (act === "simulate") {
                const id = el.dataset.id;
                store.state.simBusy = id;
                try {
                    let res;
                    if (store.state.apiHealth.connected) res = await Api.simulate(id);
                    else {
                        const s = store.state.strategies.find((x) => x.id === id);
                        const qty = estQty(s);
                        const base = s.index === "SENSEX" ? 79000 : s.index === "BANKNIFTY" ? 52000 : 24000;
                        res = { opening_range: { low: base + 20, high: base + 120 }, trades_today: 2, realized_pnl: Math.round(82.5 * qty), trade_history: [{ option_type: "CE", trading_symbol: `${s.index}CE`, exit_reason: "TARGET_1TO2_HIT" }, { option_type: "PE", trading_symbol: `${s.index}PE`, exit_reason: "HARD_SQUARE_OFF_1515_IST" }] };
                    }
                    store.state.sims = { ...store.state.sims, [id]: res };
                    store.audit("SIMULATED", id, `${res.trades_today} trades · ${fmtINR(res.realized_pnl)}`);
                    toast(`${id} sim: ${fmtINR(res.realized_pnl)}`, "success");
                } catch (err) { toast(`Sim failed: ${err.message}`, "error"); }
                finally { store.state.simBusy = null; }
            } else if (act === "edit-strategy") {
                selectStrategy(el.dataset.id);
                store.state.activeView = "config";
                store.state.configTab = "strategy";
            } else if (act === "add-strategy") openAddModal();
            else if (act === "delete-strategy") {
                const id = el.dataset.id;
                Modal.open({
                    title: `Remove ${id}?`,
                    body: `<p class="hint" style="font-size:13px;margin:0;">Removes <code>${esc(id)}</code> from <code>config/strategies.json</code>.</p>`,
                    footer: `<button type="button" class="btn btn-ghost" data-close-modal="1">Cancel</button><button type="button" class="btn btn-danger" id="doDelBtn">Remove</button>`,
                    onMount() {
                        document.getElementById("doDelBtn").addEventListener("click", async () => {
                            const next = store.state.strategies.filter((s) => s.id !== id);
                            store.state.strategies = next;
                            selectStrategy(next[0]?.id || "");
                            store.audit("REMOVED", id, "Removed from strategies.json.");
                            await pushStrategies(next);
                            Modal.close();
                            toast(`Removed ${id}.`, "warn");
                        });
                    },
                });
            } else if (act === "discard") { selectStrategy(store.state.selectedId); toast("Discarded.", "info"); }
            else if (act === "goto") store.state.activeView = el.dataset.view;
            else if (act === "flag-filter") store.state.flagFilter = el.dataset.filter;
            else if (act === "config-tab") store.state.configTab = el.dataset.tab;
            else if (act === "copy-json") {
                await navigator.clipboard.writeText(JSON.stringify(Storage.exportPayload(store.state.strategies), null, 2));
                toast("Copied JSON.", "success");
            } else if (act === "download-json") {
                const b = new Blob([JSON.stringify(Storage.exportPayload(store.state.strategies), null, 2)], { type: "application/json" });
                const u = URL.createObjectURL(b);
                const a = document.createElement("a"); a.href = u; a.download = "strategies.json"; a.click();
                URL.revokeObjectURL(u);
                toast("Exported strategies.json.", "success");
            } else if (act === "import-json") document.getElementById("jsonFileInput").click();
            else if (act === "clear-audit") { store.state.auditLog = []; toast("Audit cleared.", "info"); }
            else if (act === "reset-all") {
                Modal.open({
                    title: "Reset Defaults?",
                    body: `<p class="hint" style="font-size:13px;margin:0;">Restores default NIFTY, BANKNIFTY, and SENSEX strategy presets.</p>`,
                    footer: `<button type="button" class="btn btn-ghost" data-close-modal="1">Cancel</button><button type="button" class="btn btn-danger" id="doResetBtn">Reset</button>`,
                    onMount() {
                        document.getElementById("doResetBtn").addEventListener("click", async () => {
                            const f = Storage.reset();
                            store.state.strategies = f.strategies;
                            store.state.featureFlags = f.featureFlags;
                            store.state.auditLog = f.auditLog;
                            selectStrategy(f.strategies[0].id);
                            await pushStrategies(f.strategies);
                            Modal.close();
                            toast("Reset to defaults.", "warn");
                        });
                    },
                });
            }
        });

        const updateField = (el, preserveFocus) => {
            if (!el.name || !store.state.draft) return;
            const d = clone(store.state.draft);
            if (el.name.startsWith("param.")) {
                const k = el.name.slice(6);
                d.params[k] = el.type === "number" ? (el.value === "" ? "" : Number(el.value)) : el.value;
            } else {
                d[el.name] = el.type === "number" ? (el.value === "" ? null : Number(el.value)) : el.value;
                if (el.name === "index") d.exchange = el.value === "SENSEX" ? "BSE" : "NSE";
            }
            const id = el.id;
            const pos = typeof el.selectionStart === "number" ? el.selectionStart : null;
            store.state.draft = d;
            store.state.dirty = true;
            store.state.errors = Validator.validate(d, store.state.strategies, store.state.selectedId).errors;
            if (preserveFocus) {
                const next = document.getElementById(id);
                if (next) {
                    next.focus();
                    if (pos !== null && typeof next.setSelectionRange === "function") {
                        try { next.setSelectionRange(pos, pos); } catch {}
                    }
                }
            }
        };

        main.addEventListener("change", (e) => {
            if (e.target.id === "strategySelector") { selectStrategy(e.target.value); return; }
            if (e.target.closest("#configForm")) updateField(e.target, false);
        });
        main.addEventListener("input", (e) => {
            if (e.target.closest("#configForm") && e.target.tagName === "INPUT") updateField(e.target, true);
        });
        main.addEventListener("submit", (e) => {
            if (e.target.id === "configForm") { e.preventDefault(); saveDraft(); }
        });
    }

    function startClock() {
        const el = document.getElementById("istClock");
        const tick = () => {
            el.textContent = new Date().toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false }) + " IST";
        };
        tick();
        setInterval(tick, 1000);
    }

    store.subscribe(renderAll);
    bindEvents();
    startClock();
    renderAll(store.state);
    syncFromApi({ silent: true });
    setInterval(() => {
        if (store.state.autoRefreshOrders && (store.state.activeView === "orders" || store.state.activeView === "overview")) {
            refreshOrdersSummary({ includeBroker: store.state.brokerStatus.connected, silent: true });
        }
    }, 10000);
})();
