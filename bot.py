#!/usr/bin/env python3
"""
Paper-trading crypto bot (NO real money, NO API keys, NO paid services).

- Starts with fake ₦100,000.
- Uses free public price data (Binance public endpoint, CoinGecko fallback).
- Strategy: trend-following (fast/slow moving average) with RSI filter.
- Strict risk rules: max % of wallet per trade, stop-loss, take-profit,
  daily loss halt, max open positions, trading fees included.

Usage:
    python bot.py live        # run once: fetch live prices, trade on paper (schedule every hour)
    python bot.py backtest    # test on simulated prices (works offline)
    python bot.py historical  # backtest on recent closed Binance candles
    python bot.py doctor      # read-only market and storage diagnostics
    python bot.py report      # rebuild dashboard.html from saved state

Only uses the Python standard library.
"""
import json, os, sys, time, random, math, tempfile, urllib.request, urllib.error
from datetime import datetime, timezone

# ---------------- SETTINGS (edit these) ----------------
START_NGN = 100_000          # fake starting money in naira
NGN_PER_USDT = 1500.0        # fallback rate; bot tries to fetch a live one
COINS = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT"]
CANDLE_INTERVAL = "1h"
FAST, SLOW, RSI_LEN = 9, 21, 14
MAX_PER_TRADE_PCT = 0.20     # never put more than 20% of wallet in one coin
MAX_OPEN_POSITIONS = 3
STOP_LOSS_PCT = 0.04         # sell if down 4% from entry
TAKE_PROFIT_PCT = 0.08       # sell if up 8% from entry
DAILY_LOSS_HALT_PCT = 0.05   # stop buying for the day if down 5% today
KILL_SWITCH_PCT = 0.15       # stop everything if total down 15% from start
FEE_PCT = 0.001              # 0.1% per trade (typical exchange fee)
DATA_DIR = os.environ.get("PAPER_BOTS_DATA_DIR", os.path.join(os.path.expanduser("~"), ".paper-bots"))
STATE_FILE = os.path.join(DATA_DIR, "state.json")
DASHBOARD_FILE = os.path.join(DATA_DIR, "dashboard.html")
MIN_MARKETS = 3
MAX_PRICE_AGE_SECONDS = 2 * 60 * 60
MIN_HISTORY = SLOW + 3
# -------------------------------------------------------


def http_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "paper-bot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def fetch_yahoo_candles(symbol, range_period="5d"):
    """Public Yahoo Finance hourly candles; used only when primary feeds fail."""
    yahoo_symbols = {
        "BTCUSDT": "BTC-USD", "ETHUSDT": "ETH-USD", "BNBUSDT": "BNB-USD",
        "SOLUSDT": "SOL-USD", "XRPUSDT": "XRP-USD",
    }
    ticker = yahoo_symbols.get(symbol)
    if not ticker:
        return None
    try:
        payload = http_json(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range={range_period}&interval=1h"
        )
        result = payload["chart"]["result"][0]
        timestamps = result.get("timestamp") or []
        quotes = result["indicators"]["quote"][0]
        closes = quotes.get("close") or []
        now_ms = time.time() * 1000
        candles = {}
        for timestamp, close in zip(timestamps, closes):
            if close is None:
                continue
            close_time = (int(timestamp) + 3600) * 1000
            price = float(close)
            if close_time <= now_ms and math.isfinite(price) and price > 0:
                candles[close_time] = price
        return candles or None
    except (KeyError, IndexError, TypeError, ValueError, OSError):
        return None


def fetch_closes(symbol, limit=100):
    """Free public data. Binance first, CoinGecko fallback."""
    try:
        d = http_json(f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={CANDLE_INTERVAL}&limit={limit}")
        now_ms = time.time() * 1000
        closed = [c for c in d if len(c) > 6 and float(c[6]) <= now_ms]
        if not closed or now_ms - float(closed[-1][6]) > MAX_PRICE_AGE_SECONDS * 1000:
            raise ValueError("Binance candles are stale or unavailable")
        closes = [float(c[4]) for c in closed][-limit:]
        return closes if valid_closes(closes) else None
    except Exception:
        pass
    cg = {"BTCUSDT": "bitcoin", "ETHUSDT": "ethereum", "BNBUSDT": "binancecoin",
          "SOLUSDT": "solana", "XRPUSDT": "ripple"}.get(symbol)
    if cg:
        try:
            d = http_json(f"https://api.coingecko.com/api/v3/coins/{cg}/market_chart?vs_currency=usd&days=5")
            now_ms = time.time() * 1000
            points = [p for p in d["prices"] if len(p) > 1 and float(p[0]) <= now_ms]
            if points and now_ms - float(points[-1][0]) <= MAX_PRICE_AGE_SECONDS * 1000:
                closes = [float(p[1]) for p in points][-limit:]
                if valid_closes(closes):
                    return closes
        except Exception:
            pass
    yahoo = fetch_yahoo_candles(symbol)
    if yahoo:
        ordered = sorted(yahoo.items())
        now_ms = time.time() * 1000
        if ordered and now_ms - ordered[-1][0] <= MAX_PRICE_AGE_SECONDS * 1000:
            closes = [price for _, price in ordered[-limit:]]
            if valid_closes(closes):
                return closes
    return None



def fetch_historical_candles(symbol, limit=1000):
    """Return closed Binance candles as {close_time_ms: close_price}; old candles are valid history."""
    try:
        limit = max(1, min(int(limit), 1000))
        data = http_json(
            f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={CANDLE_INTERVAL}&limit={limit}"
        )
        now_ms = time.time() * 1000
        candles = {}
        for candle in data:
            if len(candle) <= 6:
                continue
            close_time = int(candle[6])
            price = float(candle[4])
            if close_time <= now_ms and math.isfinite(price) and price > 0:
                candles[close_time] = price
        return candles or None
    except Exception:
        pass

    # Secondary public source: Yahoo Finance hourly candles.
    yahoo = fetch_yahoo_candles(symbol, "5d")
    if yahoo:
        return dict(sorted(yahoo.items())[-limit:])

    # Tertiary public source: CoinGecko hourly price observations.
    cg = {"BTCUSDT": "bitcoin", "ETHUSDT": "ethereum", "BNBUSDT": "binancecoin",
          "SOLUSDT": "solana", "XRPUSDT": "ripple"}.get(symbol)
    if cg:
        try:
            data = http_json(
                f"https://api.coingecko.com/api/v3/coins/{cg}/market_chart?vs_currency=usd&days=5"
            )
            candles = {}
            for point in data.get("prices", []):
                if len(point) < 2:
                    continue
                timestamp, price = int(point[0]), float(point[1])
                close_time = (timestamp // 3_600_000 + 1) * 3_600_000
                if close_time <= time.time() * 1000 and math.isfinite(price) and price > 0:
                    candles[close_time] = price
            return dict(sorted(candles.items())[-limit:]) or None
        except (KeyError, TypeError, ValueError, OSError):
            pass
    return None


def align_historical_data(data_by_coin):
    """Align markets to timestamps present in every supplied market."""
    if not data_by_coin or any(not series for series in data_by_coin.values()):
        return [], {}
    common = sorted(set.intersection(*(set(series) for series in data_by_coin.values())))
    aligned = {symbol: [series[ts] for ts in common]
               for symbol, series in data_by_coin.items()}
    return common, aligned

def fetch_ngn_rate():
    try:
        d = http_json("https://api.coingecko.com/api/v3/simple/price?ids=tether&vs_currencies=ngn")
        rate = float(d["tether"]["ngn"])
        if math.isfinite(rate) and rate > 0:
            return rate
    except Exception:
        pass
    print(f"WARNING: FX feed unavailable; using fallback ₦{NGN_PER_USDT:,.2f}/USDT. NGN dashboard values may be inaccurate.")
    return NGN_PER_USDT


def valid_closes(values):
    """True only for a non-empty series of finite, positive prices."""
    try:
        return bool(values) and all(math.isfinite(float(value)) and float(value) > 0 for value in values)
    except (TypeError, ValueError):
        return False


def sma(v, n):
    return sum(v[-n:]) / n


def rsi(v, n=14):
    if len(v) < n + 1:
        return 50.0
    gains = losses = 0.0
    for i in range(-n, 0):
        ch = v[i] - v[i - 1]
        gains += max(ch, 0)
        losses += max(-ch, 0)
    if gains == 0 and losses == 0:
        return 50.0
    if losses == 0:
        return 100.0
    if gains == 0:
        return 0.0
    rs = (gains / n) / (losses / n)
    return 100 - 100 / (1 + rs)


def signal(closes):
    """Returns 'buy', 'sell' or 'hold'."""
    if len(closes) < SLOW + 2:
        return "hold"
    f_now, s_now = sma(closes, FAST), sma(closes, SLOW)
    f_prev, s_prev = sma(closes[:-1], FAST), sma(closes[:-1], SLOW)
    r = rsi(closes, RSI_LEN)
    if f_prev <= s_prev and f_now > s_now and r < 70:
        return "buy"
    if f_prev >= s_prev and f_now < s_now:
        return "sell"
    return "hold"


def new_state(rate):
    if not math.isfinite(float(rate)) or float(rate) <= 0:
        raise ValueError("exchange rate must be finite and positive")
    rate = float(rate)
    usdt = START_NGN / rate
    return {"rate": rate, "start_usdt": usdt, "cash": usdt, "positions": {},
            "trades": [], "equity_history": [], "day": today(), "day_start_equity": usdt,
            "halted": False, "halt_reason": ""}


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def load_state(rate):
    if not os.path.exists(STATE_FILE):
        return new_state(rate)
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
        required = {"rate", "start_usdt", "cash", "positions", "trades", "equity_history",
                    "day", "day_start_equity", "halted", "halt_reason"}
        if not isinstance(state, dict) or not required.issubset(state):
            raise ValueError("missing required state fields")
        if not isinstance(state["positions"], dict) or not isinstance(state["trades"], list):
            raise ValueError("invalid state structure")
        if not isinstance(state["equity_history"], list):
            raise ValueError("invalid equity history")
        for field in ("rate", "start_usdt", "cash", "day_start_equity"):
            value = state[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"invalid numeric field: {field}")
        if state["rate"] <= 0 or state["start_usdt"] <= 0 or state["cash"] < 0:
            raise ValueError("invalid portfolio balances")
        if not isinstance(state["day"], str) or not isinstance(state["halted"], bool):
            raise ValueError("invalid state metadata")
        if not isinstance(state["halt_reason"], str):
            raise ValueError("invalid halt reason")
        return state
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise RuntimeError(f"state file is invalid; refusing to reset paper-trading history: {exc}") from exc


def save_state(s):
    directory = os.path.dirname(os.path.abspath(STATE_FILE))
    os.makedirs(directory, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=directory,
                                         prefix=".state-", suffix=".tmp", delete=False) as f:
            temp_path = f.name
            json.dump(s, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, STATE_FILE)
    finally:
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)


def equity(s, prices):
    return s["cash"] + sum(p["qty"] * prices.get(sym, p["entry"]) for sym, p in s["positions"].items())


def log_trade(s, ts, side, sym, price, qty, note, pnl=None):
    s["trades"].append({"time": ts, "side": side, "coin": sym, "price": round(price, 4),
                        "qty": qty, "note": note, "pnl_usdt": None if pnl is None else round(pnl, 4)})


def step(s, ts, closes_by_coin):
    """One decision round. Same code is used for live and backtest."""
    # Indicators only inspect recent history; validate that window to keep backtests linear.
    closes_by_coin = {c: v for c, v in closes_by_coin.items()
                      if len(v) >= MIN_HISTORY and valid_closes(v[-MIN_HISTORY:])}
    missing_positions = set(s["positions"]) - set(closes_by_coin)
    if missing_positions:
        raise ValueError("missing current prices for open positions: " + ", ".join(sorted(missing_positions)))
    prices = {c: v[-1] for c, v in closes_by_coin.items() if v}
    eq = equity(s, prices)

    if s["day"] != ts[:10]:
        s["day"], s["day_start_equity"] = ts[:10], eq
        if s["halted"] and s["halt_reason"] == "daily":
            s["halted"], s["halt_reason"] = False, ""

    if not s["halted"]:
        if eq < s["start_usdt"] * (1 - KILL_SWITCH_PCT):
            s["halted"], s["halt_reason"] = True, "kill_switch"
        elif eq < s["day_start_equity"] * (1 - DAILY_LOSS_HALT_PCT):
            s["halted"], s["halt_reason"] = True, "daily"

    # exits first
    for sym in list(s["positions"]):
        if sym not in prices:
            continue
        p, px = s["positions"][sym], prices[sym]
        chg = px / p["entry"] - 1
        reason = None
        if chg <= -STOP_LOSS_PCT:
            reason = "stop-loss"
        elif chg >= TAKE_PROFIT_PCT:
            reason = "take-profit"
        elif signal(closes_by_coin[sym][:-1]) == "sell":
            reason = "trend-reversal"
        if reason or s["halt_reason"] == "kill_switch":
            gross = p["qty"] * px
            fee = gross * FEE_PCT
            s["cash"] += gross - fee
            pnl = gross - fee - p["cost"]
            log_trade(s, ts, "SELL", sym, px, p["qty"], reason or "kill-switch", pnl)
            del s["positions"][sym]

    # entries
    if not s["halted"]:
        for sym, closes in closes_by_coin.items():
            if sym in s["positions"] or len(s["positions"]) >= MAX_OPEN_POSITIONS:
                continue
            if signal(closes[:-1]) == "buy":
                eq = equity(s, prices)
                spend = min(eq * MAX_PER_TRADE_PCT, s["cash"])
                if spend < 1:
                    continue
                fee = spend * FEE_PCT
                qty = (spend - fee) / prices[sym]
                s["cash"] -= spend
                s["positions"][sym] = {"entry": prices[sym], "qty": qty, "cost": spend, "time": ts}
                log_trade(s, ts, "BUY", sym, prices[sym], qty, "ma-cross + rsi ok")

    eq = equity(s, prices)
    s["equity_history"].append({"t": ts, "usdt": round(eq, 4), "ngn": round(eq * s["rate"], 2)})


def make_dashboard(s, label):
    os.makedirs(os.path.dirname(os.path.abspath(DASHBOARD_FILE)), exist_ok=True)
    rate = s["rate"]
    eq = s["equity_history"][-1]["usdt"] if s["equity_history"] else s["start_usdt"]
    start_ngn = s["start_usdt"] * rate
    now_ngn = eq * rate
    pnl = now_ngn - start_ngn
    sells = [t for t in s["trades"] if t["side"] == "SELL"]
    wins = [t for t in sells if (t["pnl_usdt"] or 0) > 0]
    winrate = (100 * len(wins) / len(sells)) if sells else 0
    hist = s["equity_history"]
    step_n = max(1, len(hist) // 120)
    pts = [h["ngn"] for h in hist[::step_n]] or [start_ngn]
    lo, hi = min(pts + [start_ngn]), max(pts + [start_ngn])
    span = (hi - lo) or 1
    W, H = 340, 140
    poly = " ".join(f"{i * W / max(1, len(pts) - 1):.1f},{H - (v - lo) / span * H:.1f}" for i, v in enumerate(pts))
    base_y = H - (start_ngn - lo) / span * H
    color = "#16a34a" if pnl >= 0 else "#dc2626"
    rows = ""
    for t in reversed(s["trades"][-15:]):
        pl = "" if t["pnl_usdt"] is None else "₦{:,.0f}".format(t["pnl_usdt"] * rate)
        rows += ("<tr><td>" + t["time"][5:16] + "</td><td class='" + t["side"].lower() + "'>" + t["side"]
                 + "</td><td>" + t["coin"][:-4] + "</td><td>" + t["note"] + "</td><td>" + pl + "</td></tr>")
    if not rows:
        rows = "<tr><td colspan=5>No trades yet</td></tr>"
    pos = "".join(f"<li>{k[:-4]}: entered at ${v['entry']:,.2f}</li>" for k, v in s["positions"].items()) or "<li>None (holding cash)</li>"
    status = "HALTED (" + s["halt_reason"] + ")" if s["halted"] else "Running"
    sign = "+" if pnl >= 0 else ""
    updated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    html = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper Bot</title><style>
body{{font-family:system-ui,sans-serif;margin:0;padding:16px;background:#f8fafc;color:#0f172a;max-width:480px;margin:auto}}
.card{{background:#fff;border-radius:12px;padding:14px;margin-bottom:12px;box-shadow:0 1px 3px #0001}}
.big{{font-size:30px;font-weight:700}} .pl{{color:{color};font-weight:600}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:8px}} small{{color:#64748b}}
table{{width:100%;font-size:12px;border-collapse:collapse}} td{{padding:4px 2px;border-bottom:1px solid #eee}}
.buy{{color:#16a34a}} .sell{{color:#dc2626}} ul{{margin:4px 0;padding-left:18px}}
.badge{{background:#fef3c7;color:#92400e;padding:2px 8px;border-radius:8px;font-size:12px}}
</style></head><body>
<div class="card"><span class="badge">PAPER MONEY - NOT REAL</span> <small>{label}</small>
<div class="big">₦{now_ngn:,.0f}</div>
<div class="pl">{sign}₦{pnl:,.0f} ({pnl/start_ngn*100:+.2f}%)</div>
<small>Started with ₦{start_ngn:,.0f} · Status: {status}</small></div>
<div class="card"><svg viewBox="0 0 {W} {H}" width="100%"><line x1="0" x2="{W}" y1="{base_y:.1f}" y2="{base_y:.1f}" stroke="#94a3b8" stroke-dasharray="4"/>
<polyline fill="none" stroke="{color}" stroke-width="2" points="{poly}"/></svg><small>Dashed line = starting money</small></div>
<div class="card grid"><div><small>Trades closed</small><br><b>{len(sells)}</b></div><div><small>Win rate</small><br><b>{winrate:.0f}%</b></div></div>
<div class="card"><b>Open positions</b><ul>{pos}</ul></div>
<div class="card"><b>Recent trades</b><table>{rows}</table></div>
<small>Updated {updated} UTC. Past paper results do not guarantee future profit.</small>
</body></html>"""
    with open(DASHBOARD_FILE, "w", encoding="utf-8") as f:
        f.write(html)



def run_doctor():
    """Read-only diagnostic: checks storage, current data coverage and saved state."""
    print("PAPER-BOTS DIAGNOSTICS — read-only; no trades or orders")
    storage_ok = False
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=DATA_DIR,
                                         prefix=".doctor-", delete=True) as probe:
            probe.write("ok")
        storage_ok = True
        print(f"Storage: writable ({DATA_DIR})")
    except OSError as exc:
        print(f"Storage: NOT WRITABLE ({exc})")

    data = {}
    for symbol in COINS:
        closes = fetch_closes(symbol)
        if valid_closes(closes) and len(closes) >= MIN_HISTORY:
            data[symbol] = closes
            print(f"{symbol}: OK ({len(closes)} fresh closed prices)")
        else:
            print(f"{symbol}: unavailable, stale, or insufficient history")

    state_ok = False
    missing_positions = set()
    try:
        rate = fetch_ngn_rate()
        state = load_state(rate)
        state_ok = True
        missing_positions = set(state["positions"]) - set(data)
        print(f"Portfolio state: valid ({len(state['positions'])} open positions)")
        if missing_positions:
            print("Open positions without fresh prices: " + ", ".join(sorted(missing_positions)))
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"Portfolio state: INVALID ({exc})")

    ready = storage_ok and len(data) >= MIN_MARKETS and state_ok and not missing_positions
    print(f"Usable markets: {len(data)}/{len(COINS)} (minimum {MIN_MARKETS})")
    print("Paper cycle: READY" if ready else "Paper cycle: BLOCKED — resolve the checks above")
    return ready

# ---------------- MODES ----------------
def run_live():
    rate = fetch_ngn_rate()
    s = load_state(rate)
    s["rate"] = rate
    data = {c: fetch_closes(c) for c in COINS}
    data = {c: v for c, v in data.items() if valid_closes(v) and len(v) >= SLOW + 2}
    if len(data) < MIN_MARKETS:
        print(f"Only {len(data)}/{len(COINS)} markets returned usable price history; need at least {MIN_MARKETS}. Nothing traded.")
        return
    missing_positions = set(s["positions"]) - set(data)
    if missing_positions:
        print("No fresh prices for open positions: " + ", ".join(sorted(missing_positions)) + ". Skipping cycle; portfolio value is unknown.")
        return
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    step(s, ts, data)
    save_state(s)
    make_dashboard(s, "live paper trading")
    e = s["equity_history"][-1]
    print(f"[{ts}] wallet ≈ ₦{e['ngn']:,.0f} | usable markets: {len(data)}/{len(COINS)} | open: {list(s['positions'])} | halted: {s['halted']}")


def synthetic_series(n, seed, drift=0.0, vol=0.012, persist=0.97):
    """persist=0.97 -> prices move in streaks (flattering to trend bots, NOT realistic proof).
    persist=0    -> pure random walk (the fair 'no edge' test)."""
    random.seed(seed)
    price, out, trend = 100.0, [], 0.0
    for _ in range(n):
        trend = persist * trend + random.gauss(0, 0.0008) if persist else 0.0
        price *= math.exp(drift + trend + random.gauss(0, vol))
        out.append(price)
    return out


def run_backtest(seed=1, n=1500, drift=0.0, persist=0.97):
    s = new_state(NGN_PER_USDT)  # backtest never touches the live state file
    series = {c: synthetic_series(n, seed * 100 + i, drift, persist=persist) for i, c in enumerate(COINS)}
    for i in range(SLOW + 2, n):
        ts = datetime.fromtimestamp(1_700_000_000 + i * 3600, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        step(s, ts, {c: v[: i + 1] for c, v in series.items()})
    return s




def run_historical_backtest(limit=1000):
    """Backtest on aligned, closed Binance 1-hour candles; never submits orders."""
    raw = {symbol: fetch_historical_candles(symbol, limit) for symbol in COINS}
    usable = {symbol: candles for symbol, candles in raw.items()
              if candles and len(candles) >= MIN_HISTORY}
    if len(usable) < MIN_MARKETS:
        print(f"Historical data available for only {len(usable)}/{len(COINS)} markets; need at least {MIN_MARKETS}. Backtest skipped.")
        return None
    timestamps, aligned = align_historical_data(usable)
    if len(timestamps) < MIN_HISTORY:
        print(f"Only {len(timestamps)} common historical candles; need at least {SLOW + 2}. Backtest skipped.")
        return None
    rate = fetch_ngn_rate()
    state = new_state(rate)
    for index in range(SLOW + 2, len(timestamps)):
        ts = datetime.fromtimestamp(timestamps[index] / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        history = {symbol: values[:index + 1] for symbol, values in aligned.items()}
        step(state, ts, history)
    ending, closed_trades, max_drawdown = summary(state)
    first = datetime.fromtimestamp(timestamps[0] / 1000, timezone.utc).strftime("%Y-%m-%d")
    last = datetime.fromtimestamp(timestamps[-1] / 1000, timezone.utc).strftime("%Y-%m-%d")
    print(f"BINANCE HISTORICAL ({len(aligned)} markets, {len(timestamps)} aligned hourly candles, {first} to {last})")
    print(f"Ending virtual balance: ₦{ending:,.0f} | closed trades: {closed_trades} | max drawdown: {max_drawdown * 100:.1f}%")
    make_dashboard(state, "BINANCE HISTORICAL BACKTEST (closed candles; not a prediction)")
    return state

def summary(s):
    e = s["equity_history"][-1]["ngn"]
    sells = [t for t in s["trades"] if t["side"] == "SELL"]
    peak, mdd = 0, 0
    for h in s["equity_history"]:
        peak = max(peak, h["ngn"])
        mdd = max(mdd, (peak - h["ngn"]) / peak)
    return e, len(sells), mdd


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "live"
    try:
        if mode == "live":
            run_live()
        elif mode == "backtest":
            for name, persist in (("STREAKY prices (flattering, proves nothing)", 0.97),
                                  ("PURE RANDOM prices (fair 'no edge' test)", 0.0)):
                results = []
                for seed in range(1, 21):
                    s = run_backtest(seed, persist=persist)
                    results.append(summary(s) + (s["halted"],))
                ends = [r[0] for r in results]
                worst = max(r[2] for r in results)
                print(f"{name}: avg end ₦{sum(ends)/len(ends):,.0f} | profitable {sum(e>START_NGN for e in ends)}/20 "
                      f"| worst dip {worst*100:.1f}% | avg trades {sum(r[1] for r in results)/20:.0f}")
            s = run_backtest(1, persist=0.0)
            make_dashboard(s, "SIMULATED demo on random prices (not real data)")
        elif mode == "historical":
            run_historical_backtest()
        elif mode == "doctor":
            if not run_doctor():
                sys.exit(2)
        elif mode == "report":
            s = load_state(NGN_PER_USDT)
            make_dashboard(s, "live paper trading")
        else:
            print(__doc__)
    except (RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
