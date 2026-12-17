# Opening Range Breakout (ORB) Strategy Blueprint for Groww Trade API

This document provides an implementation-ready specification for an **Opening Range Breakout (ORB)** algorithmic trading strategy designed for Indian equities and index derivatives (Nifty / BankNifty Options) using the **Groww Trade API**.

---

## 1. Strategy Overview & Logic

The Opening Range Breakout (ORB) strategy capitalizes on the high volatility and institutional order flow observed during the first 15 to 30 minutes of the Indian market session (NSE/BSE). Once the initial range is established, the algorithm enters a momentum trade when price decisively breaks above the opening high or below the opening low.

### Core Market Parameters (IST)
* **Market Open:** `09:15:00`
* **Opening Range Window:** `09:15:00` to `09:30:00` (15-minute ORB) or `09:45:00` (30-minute ORB)
* **Trade Entry Window:** `09:30:01` to `14:30:00` (Avoid late entries when momentum fades)
* **Hard Intraday Square-Off:** `15:15:00` (Before broker auto-square-off at `15:20:00`)

---

## 2. Exact Entry, Exit & Risk Rules

### A. Range Calculation (`09:15` – `09:30`)
* **OR High ($H_{OR}$):** Highest price traded between `09:15:00` and `09:29:59`.
* **OR Low ($L_{OR}$):** Lowest price traded between `09:15:00` and `09:29:59`.
* **Range Width ($W_{OR}$):** $H_{OR} - L_{OR}$
* **Range Filter:** Skip trading if $W_{OR} > 1.5\%$ of spot price (exhausted gap) or $W_{OR} < 0.2\%$ (low-volatility chop).

### B. Entry Conditions
1. **Long Entry (Bullish Breakout → Buy ATM/ITM Call `CE`):**
   * **Trigger:** A 5-minute candle closes above $H_{OR}$ (or LTP crosses $H_{OR} + \text{Buffer}$, where $\text{Buffer} = 0.05\%$ of price).
   * **Volume Confirmation:** Breakout candle volume $> 1.5 \times$ average volume of the opening range candles (automatically bypassed when an index spot feed reports zero volume).
   * **Action:** Place a **BUY** order (Intraday / MIS) for the resolved ATM/ITM Call (`CE`) option contract.
2. **Short Entry (Bearish Breakdown → Buy ATM/ITM Put `PE`):**
   * **Trigger:** A 5-minute candle closes below $L_{OR}$ (or LTP crosses $L_{OR} - \text{Buffer}$).
   * **Volume Confirmation:** Breakout candle volume $> 1.5 \times$ average volume of the opening range candles (automatically bypassed when an index spot feed reports zero volume).
   * **Action:** Place a **BUY** order (Intraday / MIS) for the resolved ATM/ITM Put (`PE`) option contract.

### C. Stop-Loss, Take-Profit & Trailing SL Rules
* **Spot Invalidation Stop-Loss:**
  * *Conservative (`range`):* Opposite end of the Opening Range ($L_{OR}$ for Longs / CE, $H_{OR}$ for Shorts / PE).
  * *Tight (`midpoint`):* Midpoint of the Opening Range: $\frac{H_{OR} + L_{OR}}{2}$.
* **Option Premium Stop-Loss:** `20%–25%` of option entry premium (default `20%`) alongside the spot-based invalidation rule.
* **Take-Profit Target (TP):** Fixed Risk-to-Reward ratio of **1:2** ($\text{Target} = \text{Entry} + 2 \times \text{Risk}$).
* **Trailing Stop-Loss (TSL):** Once price reaches **1:1 Risk-to-Reward**, move Stop-Loss to **Cost (Breakeven)**.
* **Re-Entry Limit:** Maximum **1 Long (`CE`) and 1 Short (`PE`)** (max **2 total trades**) per instrument per day.
* **Daily Max Loss Circuit Breaker:** Hard stop on new entries once realized daily PnL breaches `ORB_DAILY_MAX_LOSS` (default `-2000.0` INR).

---

## 3. Index Options Adaptation (Nifty / BankNifty)

1. **Track the Spot Index:** Calculate `OR_HIGH` and `OR_LOW` on the **Nifty 50** (`NSE-NIFTY`) or **BankNifty** (`NSE-BANKNIFTY`) Spot Index chart, not on the option premium chart.
2. **Strike Selection:** Resolve the nearest active expiry (`>= today IST`) from Groww's F&O instrument master (`get_all_instruments()`), selecting the **ATM** (`ORB_STRIKE_OFFSET=0`) or **1-step ITM** (`ORB_STRIKE_OFFSET=1`) Call (`CE`) on bullish breakout or Put (`PE`) on bearish breakdown.
3. **Broker-Side Protection:** Immediately place a paper/exchange stop-loss order (`SL-M`) after entry, maintain a duplicate-order lock (`order_pending`), and enforce `ENABLE_LIVE_ORDERS=false` until verified across paper trading days.

---

## 4. Production Checklist & Risk Controls

| Control Mechanism | Implementation in `groww-algo` |
| :--- | :--- |
| **API Rate Limit Handling** | Exponential backoff retries around Groww API calls in `app/brokers/groww_client.py`. |
| **Duplicate Order Guard** | `order_pending` flag persisted in `orb_state.json` before order submission. |
| **Broker-Side Stop-Loss** | Protective `SL_M` order submitted immediately after entry (simulated in paper mode). |
| **Paper Trading First** | `ENABLE_LIVE_ORDERS=false` blocks all live broker order calls by default. |
| **Hard Square-Off** | Forces exit of any open MIS position at `15:15:00 IST`. |
