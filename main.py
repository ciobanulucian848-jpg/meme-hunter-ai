import os
import json
import time
import math
import logging
from datetime import datetime, timezone, date
from statistics import mean

import ccxt

# ============================================================
# MEME HUNTER AI V32 SMART FILTER + RISK CONTROL
# KRAKEN FUTURES | PAPER ONLY | NO REAL ORDERS
# Compatible with V31 bot_state.json
# ============================================================

VERSION = "V32 SMART FILTER PAPER"
LIVE_ORDERS = False  # HARD SAFETY - NU EXISTA ORDINE REALE

SCAN_INTERVAL = int(os.getenv("SCAN_INTERVAL", "60"))
MANAGE_INTERVAL = int(os.getenv("MANAGE_INTERVAL", "5"))
REPORT_INTERVAL = int(os.getenv("REPORT_INTERVAL", "120"))
INITIAL_BALANCE = float(os.getenv("INITIAL_BALANCE", "20"))

MAX_POSITIONS = 5
MAX_COINS = 0
MAX_DEEP_ANALYSIS = int(os.getenv("MAX_DEEP_ANALYSIS", "12"))
MIN_QUICK_SCORE = 30
OHLCV_LIMIT = 100
ORDERBOOK_LIMIT = 10

POSITION_NOTIONAL_PCT = 0.10
MAX_TOTAL_EXPOSURE_PCT = 0.40
RISK_BUDGET_PCT = 0.0035

STOP_LOSS_PCT = 0.006
TAKE_PROFIT_PCT = 0.010
TRAILING_ACTIVATION_PCT = 0.006
TRAILING_DISTANCE_PCT = 0.003

FEE_RATE = float(os.getenv("PAPER_FEE_RATE", "0.0005"))

# V32 filters
MAX_SPREAD = 0.0006
MIN_EXPECTED_NET_PCT = 0.0030
MIN_VOLUME_RATIO = 0.80
MAX_VOLUME_RATIO = 12.0
MIN_ENTRY_SCORE = 82
REQUIRE_FULL_TREND = True

MIN_ATR_PCT = float(os.getenv("MIN_ATR_PCT", "0.0008"))
MAX_ATR_PCT = float(os.getenv("MAX_ATR_PCT", "0.0180"))

BUY_RSI_MIN = 45.0
BUY_RSI_MAX = 66.0
SELL_RSI_MIN = 34.0
SELL_RSI_MAX = 55.0

# Risk controls (UTC day)
DAILY_LOSS_LIMIT_PCT = float(os.getenv("DAILY_LOSS_LIMIT_PCT", "0.02"))
MAX_CONSECUTIVE_LOSSES = int(os.getenv("MAX_CONSECUTIVE_LOSSES", "4"))
LOSS_COOLDOWN_SECONDS = int(os.getenv("LOSS_COOLDOWN_SECONDS", "900"))
SYMBOL_COOLDOWN_SECONDS = int(os.getenv("SYMBOL_COOLDOWN_SECONDS", "600"))

RSI_PERIOD = 14
STATE_FILE = os.getenv("BOT_STATE_FILE", "bot_state.json")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

balance = INITIAL_BALANCE
realized_net = 0.0
positions = {}
trades = []
initial_balance_loaded = INITIAL_BALANCE
last_manage = 0.0
daily_start_equity = None
daily_start_date = None
daily_realized_net = 0.0
consecutive_losses = 0
global_cooldown_until = 0.0
symbol_cooldowns = {}


def now():
    return datetime.now(timezone.utc).isoformat()


def utc_day():
    return datetime.now(timezone.utc).date().isoformat()


def valid_number(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def safe_float(value, default=None):
    return float(value) if valid_number(value) else default


def fmt(value):
    return f"{float(value):.12g}"


def save_state():
    state = {
        "version": VERSION,
        "balance": balance,
        "realized_net": realized_net,
        "positions": positions,
        "trades": trades,
        "initial_balance": initial_balance_loaded,
        "risk_control": {
            "daily_start_equity": daily_start_equity,
            "daily_start_date": daily_start_date,
            "daily_realized_net": daily_realized_net,
            "consecutive_losses": consecutive_losses,
            "global_cooldown_until": global_cooldown_until,
            "symbol_cooldowns": symbol_cooldowns,
        },
        "saved_at": now(),
    }

    temp = STATE_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, STATE_FILE)


def load_state():
    global balance, realized_net, positions, trades
    global initial_balance_loaded, daily_start_equity
    global daily_start_date, daily_realized_net
    global consecutive_losses, global_cooldown_until
    global symbol_cooldowns

    if not os.path.exists(STATE_FILE):
        logging.info("ISTORIC NOU | SOLD INITIAL: %.2f USD", INITIAL_BALANCE)
        return

    with open(STATE_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)

    balance = float(state.get("balance", INITIAL_BALANCE))
    positions = state.get("positions", {}) or {}
    trades = state.get("trades", []) or []
    initial_balance_loaded = float(state.get("initial_balance", INITIAL_BALANCE))

    # Nu recalculam si nu resetam soldul; folosim istoricul existent.
    realized_net = float(state.get(
        "realized_net",
        sum(float(t.get("net", 0)) for t in trades)
    ))

    # Pozitiile V31 sunt pastrate: entry, stop, target, best_price,
    # quantity, contract_size si trailing_active nu sunt suprascrise.
    for symbol, p in positions.items():
        p.setdefault("symbol", symbol)
        p.setdefault("contract_size", 1.0)
        p.setdefault("entry_fee", 0.0)
        p.setdefault("notional", 0.0)
        p.setdefault("best_price", p.get("entry"))
        p.setdefault("trailing_active", False)
        p.setdefault("stop_pct", STOP_LOSS_PCT)
        p.setdefault("target_pct", TAKE_PROFIT_PCT)
        p.setdefault("atr_pct", None)
        p.setdefault("volume_ratio", None)
        p.setdefault("entry_spread", None)
        p.setdefault("strategy_version", "V31 LEGACY")

        entry = safe_float(p.get("entry"), 0.0)
        if "stop" not in p:
            p["stop"] = entry * (
                1 - STOP_LOSS_PCT if p.get("side") == "BUY"
                else 1 + STOP_LOSS_PCT
            )
        if "target" not in p:
            p["target"] = entry * (
                1 + TAKE_PROFIT_PCT if p.get("side") == "BUY"
                else 1 - TAKE_PROFIT_PCT
            )

    risk = state.get("risk_control", {}) or {}
    daily_start_equity = safe_float(risk.get("daily_start_equity"))
    daily_start_date = risk.get("daily_start_date")
    daily_realized_net = float(risk.get("daily_realized_net", 0.0))
    consecutive_losses = int(risk.get("consecutive_losses", 0))
    global_cooldown_until = float(risk.get("global_cooldown_until", 0.0))
    symbol_cooldowns = risk.get("symbol_cooldowns", {}) or {}

    # Eticheteaza doar in memorie tranzactiile vechi; nu modifica net-ul.
    for t in trades:
        t.setdefault("version", "V31 LEGACY")

    logging.info(
        "STATE RESTAURAT | FISIER: %s | VERSIUNE: %s",
        STATE_FILE, state.get("version", "necunoscuta")
    )
    logging.info(
        "SOLD: %.6f USD | POZITII: %s | TRANZACTII ISTORICE: %s",
        balance, len(positions), len(trades)
    )
    if positions:
        for symbol, p in positions.items():
            logging.info(
                "POZITIE MOSTENITA | %s | %s | ENTRY %s | STOP %s | TARGET %s",
                symbol, p.get("side"), fmt(p.get("entry", 0)),
                fmt(p.get("stop", 0)), fmt(p.get("target", 0))
            )


# ============================================================
# INDICATORS
# ============================================================

def ema(values, period):
    if len(values) < period:
        raise ValueError("DATE INSUFICIENTE EMA")
    k = 2.0 / (period + 1.0)
    result = mean(values[:period])
    for value in values[period:]:
        result = (value - result) * k + result
    return result


def calculate_rsi(values, period=14):
    if len(values) < period + 1:
        raise ValueError("DATE INSUFICIENTE RSI")
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]
    avg_gain = mean(gains[:period])
    avg_loss = mean(losses[:period])
    for i in range(period, len(changes)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_gain == 0 and avg_loss == 0:
        return 50.0
    if avg_loss == 0:
        return 100.0
    if avg_gain == 0:
        return 0.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def calculate_atr(highs, lows, closes, period=14):
    if len(closes) < period + 1 or len(highs) != len(closes) or len(lows) != len(closes):
        return None
    trs = []
    for i in range(1, len(closes)):
        trs.append(max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1])
        ))
    if len(trs) < period:
        return None
    value = mean(trs[:period])
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
    return value


# ============================================================
# MARKET DATA
# ============================================================

def get_quote(exchange, symbol):
    ticker = exchange.fetch_ticker(symbol)
    bid = safe_float(ticker.get("bid"))
    ask = safe_float(ticker.get("ask"))
    if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
        return None
    mid = (bid + ask) / 2.0
    return {"bid": bid, "ask": ask, "mid": mid, "spread": (ask - bid) / mid}


def build_timeframe_data(exchange, timeframe, candles):
    if not candles or len(candles) < 40:
        return None
    closed = candles[:-1]
    if len(closed) < 30:
        return None

    age_ms = time.time() * 1000 - closed[-1][0]
    tf_ms = exchange.parse_timeframe(timeframe) * 1000
    if age_ms > max(tf_ms * 2.5, 15 * 60 * 1000):
        return None

    closes = [safe_float(c[4]) for c in closed]
    highs = [safe_float(c[2]) for c in closed]
    lows = [safe_float(c[3]) for c in closed]
    volumes = [safe_float(c[5], 0.0) for c in closed]

    if any(x is None or x <= 0 for x in closes + highs + lows):
        return None
    if any(x is None or x < 0 for x in volumes):
        return None

    fast = ema(closes, 9)
    slow = ema(closes, 21)
    rsi_now = calculate_rsi(closes, RSI_PERIOD)
    rsi_prev = calculate_rsi(closes[:-1], RSI_PERIOD)

    avg_volume = mean(volumes[-21:-1])
    last_volume = volumes[-1]
    volume_ratio = last_volume / avg_volume if avg_volume > 0 else None

    # Volum zero / imposibil sau spike extrem: nu intra in analiza.
    if avg_volume <= 0 or last_volume <= 0:
        return None
    if volume_ratio is None or not valid_number(volume_ratio):
        return None

    prior_high = max(highs[-21:-1])
    prior_low = min(lows[-21:-1])
    atr = calculate_atr(highs, lows, closes, 14)
    atr_pct = atr / closes[-1] if atr is not None else None

    return {
        "fast": fast, "slow": slow, "rsi": rsi_now, "rsi_prev": rsi_prev,
        "volume_ratio": volume_ratio, "last_volume": last_volume,
        "avg_volume": avg_volume, "atr": atr, "atr_pct": atr_pct,
        "close": closes[-1], "prev_close": closes[-2],
        "breakout_up": closes[-1] > prior_high,
        "breakout_down": closes[-1] < prior_low,
        "bull": fast > slow, "bear": fast < slow,
    }


def get_timeframe_data(exchange, symbol, timeframe):
    candles = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=OHLCV_LIMIT)
    return build_timeframe_data(exchange, timeframe, candles)


def get_orderbook_imbalance(exchange, symbol):
    try:
        book = exchange.fetch_order_book(symbol, limit=ORDERBOOK_LIMIT)
        bids = book.get("bids") or []
        asks = book.get("asks") or []
        bid_depth = sum(
            float(x[0]) * float(x[1]) for x in bids[:ORDERBOOK_LIMIT]
            if len(x) >= 2 and valid_number(x[0]) and valid_number(x[1])
        )
        ask_depth = sum(
            float(x[0]) * float(x[1]) for x in asks[:ORDERBOOK_LIMIT]
            if len(x) >= 2 and valid_number(x[0]) and valid_number(x[1])
        )
        total = bid_depth + ask_depth
        return (bid_depth - ask_depth) / total if total > 0 else None
    except Exception:
        return None


def get_funding_rate(exchange, symbol):
    try:
        if not exchange.has.get("fetchFundingRate"):
            return None
        result = exchange.fetch_funding_rate(symbol)
        return safe_float(result.get("fundingRate"))
    except Exception:
        return None


# ============================================================
# SIGNALS
# ============================================================

def quick_score(data):
    if not data:
        return 0, "WAIT"
    rsi = data["rsi"]
    vr = data["volume_ratio"]
    buy = 0
    sell = 0

    if data["bull"]:
        buy += 25
    if data["bear"]:
        sell += 25

    if 42 <= rsi <= 68:
        buy += 15
    if 32 <= rsi <= 58:
        sell += 15
    if rsi < 35 and rsi > data["rsi_prev"]:
        buy += 12
    if rsi > 65 and rsi < data["rsi_prev"]:
        sell += 12

    if MIN_VOLUME_RATIO <= vr <= MAX_VOLUME_RATIO:
        volume_points = 18 if vr >= 1.2 else 12
        buy += volume_points
        sell += volume_points

    if data["breakout_up"]:
        buy += 25
    if data["breakout_down"]:
        sell += 25

    if buy >= sell:
        return min(100, buy), "BUY"
    return min(100, sell), "SELL"


def score_opportunity(tf_data, imbalance, funding):
    five = tf_data.get("5m")
    fifteen = tf_data.get("15m")
    hourly = tf_data.get("1h")
    if not five or not fifteen or not hourly:
        return "WAIT", 0, "LIPSESC DATE MULTI-TIMEFRAME"

    vr = five.get("volume_ratio")
    if vr is None:
        return "WAIT", 0, "VOLUM INDISPONIBIL"
    if vr < MIN_VOLUME_RATIO:
        return "WAIT", 0, f"VOLUM SUB MINIM {vr:.3f}x"
    if vr > MAX_VOLUME_RATIO:
        return "WAIT", 0, f"SPIKE VOLUM ANORMAL {vr:.3f}x"

    rsi = five["rsi"]
    candidates = []

    recovering_up = (
        rsi < 32 and rsi > five["rsi_prev"]
        and five["close"] > five["prev_close"] and five["bull"]
    )
    reversing_down = (
        rsi > 68 and rsi < five["rsi_prev"]
        and five["close"] < five["prev_close"] and five["bear"]
    )

    for side in ("BUY", "SELL"):
        score = 0
        reasons = []
        aligned = sum(
            1 for x in (five, fifteen, hourly)
            if (x["bull"] if side == "BUY" else x["bear"])
        )
        score += 30 if aligned == 3 else aligned * 6
        reasons.append(f"TREND {aligned}/3")

        if side == "BUY" and BUY_RSI_MIN <= rsi <= BUY_RSI_MAX:
            score += 15
            reasons.append("RSI OK")
        elif side == "SELL" and SELL_RSI_MIN <= rsi <= SELL_RSI_MAX:
            score += 15
            reasons.append("RSI OK")
        elif side == "BUY" and recovering_up:
            score += 10
            reasons.append("RSI RECUPERARE")
        elif side == "SELL" and reversing_down:
            score += 10
            reasons.append("RSI INTOARCERE")

        if vr >= 1.2:
            score += 15
            reasons.append("VOLUM CONFIRMAT")
        else:
            score += 8
            reasons.append("VOLUM ACCEPTABIL")

        breakout = five["breakout_up"] if side == "BUY" else five["breakout_down"]
        if breakout:
            score += 15
            reasons.append("BREAKOUT")

        # Orderbook este confirmare optionala, nu presupunem ca lipsa lui e pozitiva.
        if imbalance is not None:
            favorable = imbalance >= 0.10 if side == "BUY" else imbalance <= -0.10
            against = imbalance <= -0.15 if side == "BUY" else imbalance >= 0.15
            if favorable:
                score += 10
                reasons.append("ORDERBOOK FAVORABIL")
            elif against:
                score -= 10
                reasons.append("ORDERBOOK CONTRA")

        if funding is not None:
            crowded = (
                side == "BUY" and funding > 0.001
            ) or (
                side == "SELL" and funding < -0.001
            )
            if crowded:
                score -= 5
                reasons.append("FUNDING AGLOMERAT")

        candidates.append((side, max(0, min(100, score)), " + ".join(reasons), aligned))

    best = max(candidates, key=lambda x: x[1])

    if REQUIRE_FULL_TREND and best[3] != 3:
        return "WAIT", best[1], best[2] + " | TREND SUB 3/3"
    if best[1] < MIN_ENTRY_SCORE:
        return "WAIT", best[1], best[2] + " | SCOR SUB PRAG"
    atr_pct = five.get("atr_pct")
    if atr_pct is None:
        return "WAIT", best[1], best[2] + " | ATR INDISPONIBIL"
    if atr_pct < MIN_ATR_PCT:
        return "WAIT", best[1], best[2] + " | ATR PREA MIC"
    if atr_pct > MAX_ATR_PCT:
        return "WAIT", best[1], best[2] + " | ATR PREA MARE"

    if best[0] == "BUY" and not (BUY_RSI_MIN <= rsi <= BUY_RSI_MAX or recovering_up):
        return "WAIT", best[1], best[2] + " | RSI BUY NEPOTRIVIT"
    if best[0] == "SELL" and not (SELL_RSI_MIN <= rsi <= SELL_RSI_MAX or reversing_down):
        return "WAIT", best[1], best[2] + " | RSI SELL NEPOTRIVIT"

    return best[0], best[1], best[2]


def analyze_coin(exchange, symbol, cached_5m=None):
    five = cached_5m or get_timeframe_data(exchange, symbol, "5m")
    if not five:
        return None
    fifteen = get_timeframe_data(exchange, symbol, "15m")
    hourly = get_timeframe_data(exchange, symbol, "1h")
    if not fifteen or not hourly:
        return None

    data = {"5m": five, "15m": fifteen, "1h": hourly}
    imbalance = get_orderbook_imbalance(exchange, symbol)
    funding = get_funding_rate(exchange, symbol)
    signal, score, reason = score_opportunity(data, imbalance, funding)

    return {
        "signal": signal, "score": score, "reason": reason,
        "tf": data, "imbalance": imbalance, "funding": funding,
    }


# ============================================================
# RISK CONTROL
# ============================================================

def update_daily_anchor(exchange=None):
    global daily_start_equity, daily_start_date, daily_realized_net
    today = utc_day()
    if daily_start_date != today or daily_start_equity is None:
        daily_start_date = today
        daily_start_equity = current_equity(exchange)
        daily_realized_net = 0.0
        logging.info("RISK DAY RESET | DATA UTC %s | EQUITY START %.6f",
                     today, daily_start_equity)
        save_state()


def daily_loss_limit_hit(exchange=None):
    update_daily_anchor(exchange)
    equity = current_equity(exchange)
    if not daily_start_equity or daily_start_equity <= 0:
        return False
    loss_pct = (daily_start_equity - equity) / daily_start_equity
    if loss_pct >= DAILY_LOSS_LIMIT_PCT:
        logging.warning(
            "LIMITA ZILNICA ATINSA | PIERDERE %.3f%% | LIMIT %.3f%%",
            loss_pct * 100, DAILY_LOSS_LIMIT_PCT * 100
        )
        return True
    return False


def trading_paused(exchange=None):
    if LIVE_ORDERS:
        return True
    if time.time() < global_cooldown_until:
        return True
    if consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
        return True
    if daily_loss_limit_hit(exchange):
        return True
    return False


def symbol_is_cooling(symbol):
    until = float(symbol_cooldowns.get(symbol, 0))
    return time.time() < until


def market_minimum_ok(exchange, symbol, quantity, notional):
    market = exchange.market(symbol)
    limits = market.get("limits") or {}
    amin = (limits.get("amount") or {}).get("min")
    cmin = (limits.get("cost") or {}).get("min")
    if amin is not None and quantity < float(amin):
        logging.info("RESPINS %s | SUB MINIM CANTITATE %s", symbol, amin)
        return False
    if cmin is not None and notional < float(cmin):
        logging.info("RESPINS %s | SUB MINIM VALOARE %s", symbol, cmin)
        return False
    return True


def precision_minimum_quantity(exchange, symbol):
    market = exchange.market(symbol)
    precision = (market.get("precision") or {}).get("amount")
    if precision is None:
        return None
    try:
        precision = float(precision)
    except (TypeError, ValueError):
        return None
    if exchange.precisionMode == ccxt.DECIMAL_PLACES:
        return 10 ** (-int(precision)) if precision >= 0 else None
    if exchange.precisionMode == ccxt.TICK_SIZE:
        return precision if precision > 0 else None
    return None


def calculate_gross(p, price):
    cs = float(p.get("contract_size", 1.0))
    move = price - p["entry"] if p["side"] == "BUY" else p["entry"] - price
    return move * p["quantity"] * cs


def calculate_unrealized(p, price):
    gross = calculate_gross(p, price)
    exit_fee = price * p["quantity"] * p.get("contract_size", 1.0) * FEE_RATE
    return gross - exit_fee


def total_open_notional():
    return sum(float(p.get("notional", 0.0)) for p in positions.values())


def current_equity(exchange=None):
    unrealized = 0.0
    if exchange:
        for symbol, p in list(positions.items()):
            try:
                q = get_quote(exchange, symbol)
                if q:
                    px = q["bid"] if p["side"] == "BUY" else q["ask"]
                    unrealized += calculate_unrealized(p, px)
            except Exception:
                pass
    return balance + unrealized


def expected_net_at_target(target_pct, spread_pct):
    return target_pct - (2.0 * FEE_RATE) - spread_pct


def adaptive_risk_levels(atr_pct):
    if atr_pct is None or not valid_number(atr_pct):
        return STOP_LOSS_PCT, TAKE_PROFIT_PCT
    stop_pct = max(0.0045, min(0.0090, atr_pct * 1.4))
    target_pct = max(0.0090, min(0.0180, atr_pct * 2.5, stop_pct * 2.2))
    target_pct = max(target_pct, stop_pct * 1.6)
    return stop_pct, target_pct


# ============================================================
# PAPER EXECUTION
# ============================================================

def open_position(exchange, symbol, side, quote, score, atr_pct=None, volume_ratio=None):
    global balance

    if LIVE_ORDERS:
        logging.critical("SIGURANTA: ORDINE REALE DEZACTIVATE")
        return
    if trading_paused(exchange):
        logging.info("INTRARE BLOCATA | PROTECTIE RISC ACTIVATA")
        return
    if symbol in positions or len(positions) >= MAX_POSITIONS:
        return
    if symbol_is_cooling(symbol):
        logging.info("RESPINS %s | COOLDOWN SIMBOL", symbol)
        return
    if volume_ratio is None or not (MIN_VOLUME_RATIO <= volume_ratio <= MAX_VOLUME_RATIO):
        logging.info("RESPINS %s | VOLUM INVALID %.4s", symbol, str(volume_ratio))
        return
    if quote["spread"] > MAX_SPREAD:
        logging.info("RESPINS %s | SPREAD %.4f%%", symbol, quote["spread"] * 100)
        return
    if atr_pct is None or not (MIN_ATR_PCT <= atr_pct <= MAX_ATR_PCT):
        logging.info("RESPINS %s | ATR IN AFARA LIMITELOR", symbol)
        return

    stop_pct, target_pct = adaptive_risk_levels(atr_pct)
    net_edge = expected_net_at_target(target_pct, quote["spread"])
    if net_edge < MIN_EXPECTED_NET_PCT:
        logging.info("RESPINS %s | NET TP ESTIMAT PREA MIC %.3f%%", symbol, net_edge * 100)
        return

    equity = current_equity(exchange)
    if equity <= 0:
        return

    price = quote["ask"] if side == "BUY" else quote["bid"]
    market = exchange.market(symbol)
    if market.get("inverse"):
        logging.info("RESPINS %s | CONTRACT INVERSE", symbol)
        return

    cs = safe_float(market.get("contractSize"), 1.0)
    if not cs or cs <= 0:
        return

    # Notional-ul este limitat atat de marimea pozitiei, cat si de riscul SL.
    risk_notional = equity * RISK_BUDGET_PCT / stop_pct
    notional = min(equity * POSITION_NOTIONAL_PCT, risk_notional)

    if total_open_notional() + notional > equity * MAX_TOTAL_EXPOSURE_PCT:
        logging.info("RESPINS %s | EXPUNERE MAXIMA", symbol)
        return

    raw_qty = notional / (price * cs)
    limits = market.get("limits") or {}
    amount_min = (limits.get("amount") or {}).get("min")
    cost_min = (limits.get("cost") or {}).get("min")
    if amount_min is not None and raw_qty < float(amount_min):
        logging.info("RESPINS %s | CANTITATE SUB MINIM", symbol)
        return
    if cost_min is not None and notional < float(cost_min):
        logging.info("RESPINS %s | NOTIONAL SUB MINIM", symbol)
        return

    qty_step = precision_minimum_quantity(exchange, symbol)
    if qty_step is not None and raw_qty < qty_step:
        logging.info("RESPINS %s | SUB PAS PRECIZIE", symbol)
        return

    try:
        qty = float(exchange.amount_to_precision(symbol, raw_qty))
    except Exception as e:
        logging.info("RESPINS %s | PRECIZIE CANTITATE | %s", symbol, str(e)[:150])
        return

    if qty <= 0:
        return
    notional = qty * price * cs
    if not market_minimum_ok(exchange, symbol, qty, notional):
        return
    if qty_step is not None and qty + 1e-12 < qty_step:
        return

    entry_fee = notional * FEE_RATE
    if balance < entry_fee:
        logging.info("RESPINS %s | SOLD INSUFICIENT PENTRU COMISION", symbol)
        return

    stop = price * (1 - stop_pct) if side == "BUY" else price * (1 + stop_pct)
    target = price * (1 + target_pct) if side == "BUY" else price * (1 - target_pct)
    balance -= entry_fee

    positions[symbol] = {
        "symbol": symbol, "side": side, "entry": price,
        "quantity": qty, "contract_size": cs, "notional": notional,
        "entry_fee": entry_fee, "stop": stop, "target": target,
        "best_price": price, "trailing_active": False, "score": score,
        "opened_at": now(), "stop_pct": stop_pct, "target_pct": target_pct,
        "atr_pct": atr_pct, "volume_ratio": volume_ratio,
        "entry_spread": quote["spread"], "strategy_version": "V32",
    }

    logging.info(
        "DESCHIDERE PAPER V32 %s | %s | SCORE %s | ENTRY %s | QTY %s | "
        "NOTIONAL %.5f | VOL %.2fx | SPREAD %.4f%% | ATR %.3f%% | SL %.3f%% | TP %.3f%%",
        side, symbol, score, fmt(price), fmt(qty), notional,
        volume_ratio, quote["spread"] * 100, atr_pct * 100,
        stop_pct * 100, target_pct * 100
    )
    save_state()


def close_position(symbol, price, reason):
    global balance, realized_net, daily_realized_net
    global consecutive_losses, global_cooldown_until, symbol_cooldowns

    if symbol not in positions:
        return

    p = positions[symbol]
    gross = calculate_gross(p, price)
    exit_fee = price * p["quantity"] * p.get("contract_size", 1.0) * FEE_RATE
    entry_fee = float(p.get("entry_fee", 0.0))
    net = gross - entry_fee - exit_fee

    balance += gross - exit_fee
    realized_net += net
    daily_realized_net += net

    entry = float(p["entry"])
    move_pct = (
        (price / entry - 1) * 100 if p["side"] == "BUY"
        else ((entry / price - 1) * 100 if price > 0 else 0)
    )

    try:
        opened = datetime.fromisoformat(p.get("opened_at", now()))
        duration = (datetime.now(timezone.utc) - opened).total_seconds()
    except Exception:
        duration = 0

    trades.append({
        "version": p.get("strategy_version", "V31 LEGACY"),
        "symbol": symbol, "side": p["side"], "entry": entry, "exit": price,
        "quantity": p["quantity"], "gross": gross,
        "entry_fee": entry_fee, "exit_fee": exit_fee, "net": net,
        "score": p.get("score"), "volume_ratio": p.get("volume_ratio"),
        "entry_spread": p.get("entry_spread"), "reason": reason,
        "trailing_active": p.get("trailing_active", False),
        "best_price": p.get("best_price"), "opened_at": p.get("opened_at"),
        "closed_at": now(), "duration_seconds": duration,
    })

    if net < 0:
        consecutive_losses += 1
        symbol_cooldowns[symbol] = time.time() + SYMBOL_COOLDOWN_SECONDS
        if consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
            global_cooldown_until = time.time() + LOSS_COOLDOWN_SECONDS
            logging.warning(
                "COOLDOWN GLOBAL | %s PIERDERI CONSECUTIVE | PAUZA %ss",
                consecutive_losses, LOSS_COOLDOWN_SECONDS
            )
    elif net > 0:
        consecutive_losses = 0

    logging.info(
        "INCHIDERE %s | %s | ENTRY %s | EXIT %s | BRUT %+.6f | "
        "FEE IN %.6f | FEE OUT %.6f | NET %+.6f | MOVE %.3f%% | %s",
        symbol, p["side"], fmt(entry), fmt(price), gross,
        entry_fee, exit_fee, net, move_pct, reason
    )

    del positions[symbol]
    save_state()


# ============================================================
# POSITION MANAGEMENT
# ============================================================

def manage_positions(exchange):
    for symbol in list(positions):
        p = positions.get(symbol)
        if not p:
            continue
        try:
            q = get_quote(exchange, symbol)
            if not q:
                continue
            price = q["bid"] if p["side"] == "BUY" else q["ask"]
            entry = float(p["entry"])
            old_stop = float(p["stop"])

            # Pozitiile mostenite V31 isi pastreaza stop/target si trailing.
            # V32 nu le inchide doar pe baza unui semnal opus.
            activation = (
                float(p.get("trailing_activation_pct", TRAILING_ACTIVATION_PCT))
                if p.get("strategy_version") == "V32"
                else TRAILING_ACTIVATION_PCT
            )
            distance = (
                float(p.get("trailing_distance_pct", TRAILING_DISTANCE_PCT))
                if p.get("strategy_version") == "V32"
                else TRAILING_DISTANCE_PCT
            )

            if p["side"] == "BUY":
                p["best_price"] = max(float(p.get("best_price", entry)), price)
                if not p.get("trailing_active") and price >= entry * (1 + activation):
                    p["trailing_active"] = True
                    logging.info("TRAILING ACTIVAT BUY %s | PRET %s", symbol, fmt(price))
                if p.get("trailing_active"):
                    p["stop"] = max(float(p["stop"]), float(p["best_price"]) * (1 - distance))
                if p["stop"] > old_stop * 1.0001:
                    logging.info("TRAILING UPDATE BUY %s | STOP %s -> %s", symbol, fmt(old_stop), fmt(p["stop"]))
                if price <= float(p["stop"]):
                    close_position(symbol, price, "TRAILING STOP" if p.get("trailing_active") else "STOP LOSS")
                elif price >= float(p["target"]):
                    close_position(symbol, price, "TAKE PROFIT")
            else:
                p["best_price"] = min(float(p.get("best_price", entry)), price)
                if not p.get("trailing_active") and price <= entry * (1 - activation):
                    p["trailing_active"] = True
                    logging.info("TRAILING ACTIVAT SELL %s | PRET %s", symbol, fmt(price))
                if p.get("trailing_active"):
                    p["stop"] = min(float(p["stop"]), float(p["best_price"]) * (1 + distance))
                if p["stop"] < old_stop * 0.9999:
                    logging.info("TRAILING UPDATE SELL %s | STOP %s -> %s", symbol, fmt(old_stop), fmt(p["stop"]))
                if price >= float(p["stop"]):
                    close_position(symbol, price, "TRAILING STOP" if p.get("trailing_active") else "STOP LOSS")
                elif price <= float(p["target"]):
                    close_position(symbol, price, "TAKE PROFIT")
        except Exception as e:
            logging.warning("EROARE POZITIE %s | %s", symbol, e)

    save_state()


def maybe_manage_positions(exchange, force=False):
    global last_manage
    current = time.monotonic()
    if force or current - last_manage >= MANAGE_INTERVAL:
        manage_positions(exchange)
        last_manage = time.monotonic()


# ============================================================
# REPORTING
# ============================================================

def stats_for(items):
    wins = [t for t in items if float(t.get("net", 0)) > 0]
    losses = [t for t in items if float(t.get("net", 0)) < 0]
    net_values = [float(t.get("net", 0)) for t in items]
    gross_wins = sum(float(t.get("net", 0)) for t in wins)
    gross_losses = abs(sum(float(t.get("net", 0)) for t in losses))
    pf = gross_wins / gross_losses if gross_losses > 0 else (float("inf") if gross_wins > 0 else 0.0)
    return {
        "count": len(items), "wins": len(wins), "losses": len(losses),
        "win_rate": len(wins) / len(items) * 100 if items else 0.0,
        "pf": pf, "avg": sum(net_values) / len(items) if items else 0.0,
        "net": sum(net_values),
    }


def report(exchange):
    global daily_start_equity
    unrealized = 0.0
    for symbol, p in list(positions.items()):
        try:
            q = get_quote(exchange, symbol)
            if q:
                px = q["bid"] if p["side"] == "BUY" else q["ask"]
                unrealized += calculate_unrealized(p, px)
        except Exception:
            pass

    equity = balance + unrealized
    v32_trades = [t for t in trades if t.get("version") == "V32"]
    legacy_trades = [t for t in trades if t.get("version") != "V32"]
    all_stats = stats_for(trades)
    v32_stats = stats_for(v32_trades)
    legacy_stats = stats_for(legacy_trades)

    update_daily_anchor(exchange)
    day_loss_pct = (
        (daily_start_equity - equity) / daily_start_equity * 100
        if daily_start_equity else 0.0
    )

    logging.info("========== RAPORT V32 ==========")
    logging.info("SOLD DISPONIBIL: %.6f USD", balance)
    logging.info("PROFIT REALIZAT NET TOTAL: %+.6f USD", realized_net)
    logging.info("PROFIT NEREALIZAT NET: %+.6f USD", unrealized)
    logging.info("EQUITY VIRTUALA: %.6f USD", equity)
    logging.info("PROFIT TOTAL NET VS INITIAL: %+.6f USD", equity - initial_balance_loaded)
    logging.info("POZITII: %s / %s | EXPUNERE: %.6f USD", len(positions), MAX_POSITIONS, total_open_notional())

    logging.info(
        "V32 ONLY | TRADES %s | WIN %s | LOSS %s | WIN RATE %.2f%% | PF %.3f | NET %+.6f | AVG %+.6f",
        v32_stats["count"], v32_stats["wins"], v32_stats["losses"],
        v32_stats["win_rate"], v32_stats["pf"], v32_stats["net"], v32_stats["avg"]
    )
    logging.info(
        "V31/LEGACY | TRADES %s | WIN %s | LOSS %s | WIN RATE %.2f%% | PF %.3f | NET %+.6f",
        legacy_stats["count"], legacy_stats["wins"], legacy_stats["losses"],
        legacy_stats["win_rate"], legacy_stats["pf"], legacy_stats["net"]
    )
    logging.info(
        "TOTAL ISTORIC | TRADES %s | WIN %s | LOSS %s | WIN RATE %.2f%% | PF %.3f | NET %+.6f",
        all_stats["count"], all_stats["wins"], all_stats["losses"],
        all_stats["win_rate"], all_stats["pf"], all_stats["net"]
    )
    logging.info(
        "RISK | PIERDERE ZILNICA %.3f%% / %.3f%% | PIERDERI CONSECUTIVE %s/%s | COOLDOWN %s",
        day_loss_pct, DAILY_LOSS_LIMIT_PCT * 100,
        consecutive_losses, MAX_CONSECUTIVE_LOSSES,
        "ACTIV" if time.time() < global_cooldown_until else "NU"
    )
    logging.info(
        "FILTRE V32 | SCORE >= %s | VOLUM %.2fx-%.1fx | SPREAD <= %.3f%% | TREND 3/3",
        MIN_ENTRY_SCORE, MIN_VOLUME_RATIO, MAX_VOLUME_RATIO, MAX_SPREAD * 100
    )
    logging.info("ORDINE REALE: 0 | MOD: PAPER ONLY")
    save_state()


# ============================================================
# FUTURES UNIVERSE
# ============================================================

def get_all_futures_instruments(exchange):
    eligible = []
    now_ms = exchange.milliseconds()
    for symbol, market in exchange.markets.items():
        try:
            if market.get("active") is False:
                continue
            if not market.get("contract"):
                continue
            if not (market.get("swap") or market.get("future")):
                continue
            if market.get("inverse") is True or market.get("linear") is False:
                continue
            settle = str(market.get("settle") or "").upper()
            quote = str(market.get("quote") or "").upper()
            if settle not in ("USD", "USDT") and quote not in ("USD", "USDT"):
                continue
            expiry = market.get("expiry")
            if expiry and expiry <= now_ms:
                continue
            eligible.append(symbol)
        except Exception:
            continue

    eligible = sorted(set(eligible))
    total = len(eligible)
    if MAX_COINS > 0:
        eligible = eligible[:MAX_COINS]
    logging.info("UNIVERS FUTURES | ELIGIBILE %s | SELECTATE %s", total, len(eligible))
    return eligible, total


# ============================================================
# SCANNER
# ============================================================

def fast_scan(exchange, symbols):
    started = time.monotonic()
    quick_results = []
    failed = 0
    logging.info("========== FAST SCAN V32 ==========")

    for index, symbol in enumerate(symbols, 1):
        try:
            maybe_manage_positions(exchange)
            candles = exchange.fetch_ohlcv(symbol, timeframe="5m", limit=OHLCV_LIMIT)
            data = build_timeframe_data(exchange, "5m", candles)
            if not data:
                failed += 1
                continue

            score, side = quick_score(data)
            quick_results.append({"symbol": symbol, "score": score, "side": side, "data": data})
            logging.info(
                "FAST %s/%s | %s | %s | SCORE %s | RSI %.1f | VOL %.3fx",
                index, len(symbols), symbol, side, score,
                data["rsi"], data["volume_ratio"]
            )
        except Exception as e:
            failed += 1
            logging.warning("FAST EROARE %s | %s", symbol, str(e)[:160])

    quick_results.sort(key=lambda x: x["score"], reverse=True)
    selected = []
    selected_symbols = set()

    # Pozitiile deschise sunt analizate pentru monitorizare, dar nu sunt
    # inchise pe semnal invers.
    for symbol in list(positions):
        for item in quick_results:
            if item["symbol"] == symbol:
                selected.append(item)
                selected_symbols.add(symbol)
                break

    for item in quick_results:
        if len(selected) >= MAX_DEEP_ANALYSIS:
            break
        if item["symbol"] in selected_symbols or item["score"] < MIN_QUICK_SCORE:
            continue
        selected.append(item)
        selected_symbols.add(item["symbol"])

    logging.info(
        "FAST TERMINAT | CONTRACTE %s | DATE LIPSA %s | DEEP %s | DURATA %.1fs",
        len(symbols), failed, len(selected), time.monotonic() - started
    )

    opportunities = []
    for index, item in enumerate(selected, 1):
        maybe_manage_positions(exchange)
        symbol = item["symbol"]
        try:
            d = analyze_coin(exchange, symbol, cached_5m=item["data"])
            maybe_manage_positions(exchange)
            if not d:
                logging.info("DEEP %s | DATE INSUFICIENTE", symbol)
                continue

            five = d["tf"]["5m"]
            logging.info(
                "DEEP %s/%s | %s | %s | SCORE %s/100 | RSI %.2f | VOL %.3fx | "
                "ATR %.3f%% | OB %s | FUNDING %s | %s",
                index, len(selected), symbol, d["signal"], d["score"],
                five["rsi"], five["volume_ratio"],
                (five["atr_pct"] or 0) * 100,
                fmt(d["imbalance"]) if d["imbalance"] is not None else "N/A",
                fmt(d["funding"]) if d["funding"] is not None else "N/A",
                d["reason"]
            )
            if d["signal"] in ("BUY", "SELL"):
                opportunities.append((d["score"], symbol, d))
        except Exception as e:
            logging.warning("DEEP EROARE %s | %s", symbol, str(e)[:180])

    opportunities.sort(key=lambda x: x[0], reverse=True)

    for score, symbol, d in opportunities:
        maybe_manage_positions(exchange)
        if symbol in positions:
            # Nu inchidem si nu inversam automat pozitiile V31/V32.
            continue
        if trading_paused(exchange):
            logging.warning("SCANARE INTRARI OPRITA DE RISK CONTROL")
            break
        try:
            q = get_quote(exchange, symbol)
            if not q:
                continue
            logging.info(
                "PIATA %s | BID %s | ASK %s | SPREAD %.4f%%",
                symbol, fmt(q["bid"]), fmt(q["ask"]), q["spread"] * 100
            )
            open_position(
                exchange, symbol, d["signal"], q, score,
                d["tf"]["5m"].get("atr_pct"),
                d["tf"]["5m"].get("volume_ratio")
            )
        except Exception as e:
            logging.warning("EROARE EXECUTIE PAPER %s | %s", symbol, e)
        maybe_manage_positions(exchange)

    maybe_manage_positions(exchange, force=True)
    logging.info("SCANARE COMPLETA V32 | DURATA %.1fs", time.monotonic() - started)


# ============================================================
# MAIN
# ============================================================

def main():
    logging.info("========== MEME HUNTER AI %s ==========", VERSION)
    logging.info("KRAKEN FUTURES | PAPER ONLY | ORDINE REALE DEZACTIVATE")
    logging.info(
        "UNIVERS TOATE CONTRACTELE | MAX POSITIONS %s | DEEP %s | SCAN %ss",
        MAX_POSITIONS, MAX_DEEP_ANALYSIS, SCAN_INTERVAL
    )
    logging.info(
        "V32 FILTERS | SCORE %s | VOL %.2fx-%.1fx | SPREAD %.3f%% | TREND 3/3",
        MIN_ENTRY_SCORE, MIN_VOLUME_RATIO, MAX_VOLUME_RATIO, MAX_SPREAD * 100
    )
    logging.info(
        "RISK | DAILY LOSS %.2f%% | MAX CONSECUTIVE LOSSES %s | COOLDOWN %ss",
        DAILY_LOSS_LIMIT_PCT * 100, MAX_CONSECUTIVE_LOSSES, LOSS_COOLDOWN_SECONDS
    )

    key = os.getenv("KRAKEN_API_KEY")
    secret = os.getenv("KRAKEN_API_SECRET")
    if not key or not secret:
        logging.error("LIPSESC CHEILE API KRAKEN FUTURES")
        return

    exchange = ccxt.krakenfutures({
        "apiKey": key,
        "secret": secret,
        "enableRateLimit": True,
        "timeout": 30000,
    })

    try:
        logging.info("CONECTARE KRAKEN FUTURES...")
        exchange.load_markets()
        load_state()

        # Stabilim ancora zilnica doar dupa restaurarea starii.
        update_daily_anchor(exchange)

        symbols, total = get_all_futures_instruments(exchange)
        logging.info("CONTRACTE ELIGIBILE %s | SELECTATE %s", total, len(symbols))
        if not symbols:
            logging.error("NU AM GASIT CONTRACTE ELIGIBILE")
            return

        last_scan = 0.0
        last_report = 0.0
        global last_manage
        last_manage = time.monotonic()

        while True:
            maybe_manage_positions(exchange)
            current = time.monotonic()

            if current - last_scan >= SCAN_INTERVAL:
                fast_scan(exchange, symbols)
                last_scan = time.monotonic()

            if time.monotonic() - last_report >= REPORT_INTERVAL:
                report(exchange)
                last_report = time.monotonic()

            time.sleep(1)

    except KeyboardInterrupt:
        logging.info("OPRIRE MANUALA")
        save_state()
    except Exception as e:
        logging.exception("EROARE GENERALA: %s: %s", type(e).__name__, e)
    finally:
        try:
            save_state()
        except Exception as e:
            logging.error("EROARE SALVARE STATE: %s", e)


if __name__ == "__main__":
    main()
