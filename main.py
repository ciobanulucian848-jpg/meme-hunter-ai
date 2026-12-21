
import os
import json
import time
import math
import logging
from datetime import datetime, timezone
from statistics import mean

import ccxt

# ============================================================
# MEME HUNTER AI V31 STRICT FILTER PAPER
# KRAKEN FUTURES | PAPER ONLY | NO REAL ORDERS
# ============================================================

VERSION = "V31 STRICT FILTER PAPER"
LIVE_ORDERS = False  # HARD SAFETY - NU ACTIVA ORDINE REALE

SCAN_INTERVAL = int(os.getenv("SCAN_INTERVAL", "60"))
MANAGE_INTERVAL = int(os.getenv("MANAGE_INTERVAL", "5"))
REPORT_INTERVAL = int(os.getenv("REPORT_INTERVAL", "120"))

INITIAL_BALANCE = float(os.getenv("INITIAL_BALANCE", "20"))

MAX_POSITIONS = 5
MAX_COINS = 0
MAX_DEEP_ANALYSIS = int(os.getenv("MAX_DEEP_ANALYSIS", "12"))
MIN_QUICK_SCORE = 25

OHLCV_LIMIT = 100
ORDERBOOK_LIMIT = 10

POSITION_NOTIONAL_PCT = 0.10
MAX_TOTAL_EXPOSURE_PCT = 0.50
RISK_BUDGET_PCT = 0.005

STOP_LOSS_PCT = 0.006
TAKE_PROFIT_PCT = 0.007
TRAILING_ACTIVATION_PCT = 0.0045
TRAILING_DISTANCE_PCT = 0.0025

FEE_RATE = float(os.getenv("PAPER_FEE_RATE", "0.0005"))

# V31 STRICT FILTERS
MAX_SPREAD_BASE = 0.0006
MAX_SPREAD_STRONG = 0.0006
MIN_EXPECTED_NET_PCT = 0.003

MIN_VOLUME_RATIO = 0.80
MIN_ENTRY_SCORE = 75
REQUIRE_FULL_TREND = True

MIN_ATR_PCT = float(os.getenv("MIN_ATR_PCT", "0.0008"))
MAX_ATR_PCT = float(os.getenv("MAX_ATR_PCT", "0.0200"))

BUY_RSI_MAX = 68.0
SELL_RSI_MIN = 32.0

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


def now():
    return datetime.now(timezone.utc).isoformat()


def valid_number(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def safe_float(value, default=None):
    return float(value) if valid_number(value) else default


def fmt(value):
    return f"{float(value):.12g}"


# ============================================================
# STATE - COMPATIBIL CU VERSIUNILE ANTERIOARE
# ============================================================

def save_state():
    state = {
        "version": VERSION,
        "balance": balance,
        "realized_net": realized_net,
        "positions": positions,
        "trades": trades,
        "initial_balance": initial_balance_loaded,
        "saved_at": now(),
    }

    temp = STATE_FILE + ".tmp"

    with open(temp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)

    os.replace(temp, STATE_FILE)


def load_state():
    global balance, realized_net, positions, trades
    global initial_balance_loaded

    if not os.path.exists(STATE_FILE):
        logging.info(
            "ISTORIC NOU | SOLD INITIAL: %.2f USD",
            INITIAL_BALANCE
        )
        return

    with open(STATE_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)

    balance = float(state.get("balance", INITIAL_BALANCE))
    positions = state.get("positions", {}) or {}
    trades = state.get("trades", []) or []

    initial_balance_loaded = float(
        state.get("initial_balance", INITIAL_BALANCE)
    )

    realized_net = sum(
        float(t.get("net", 0)) for t in trades
    )

    for p in positions.values():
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

        entry = float(p.get("entry", 0))

        p.setdefault(
            "stop",
            entry * (
                1 - STOP_LOSS_PCT
                if p.get("side") == "BUY"
                else 1 + STOP_LOSS_PCT
            )
        )

        p.setdefault(
            "target",
            entry * (
                1 + TAKE_PROFIT_PCT
                if p.get("side") == "BUY"
                else 1 - TAKE_PROFIT_PCT
            )
        )

    logging.info(
        "ISTORIC RESTAURAT | VERSIUNE ANTERIOARA: %s",
        state.get("version", "necunoscuta")
    )
    logging.info(
        "SOLD: %.6f USD | POZITII: %s | TRANZACTII: %s",
        balance, len(positions), len(trades)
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

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]

    avg_gain = mean(gains[:period])
    avg_loss = mean(losses[:period])

    for i in range(period, len(changes)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

    if avg_gain == 0 and avg_loss == 0:
        return 50.0
    if avg_loss == 0:
        return 100.0
    if avg_gain == 0:
        return 0.0

    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def calculate_atr(highs, lows, closes, period=14):
    if (
        len(closes) < period + 1
        or len(highs) != len(closes)
        or len(lows) != len(closes)
    ):
        return None

    true_ranges = []

    for i in range(1, len(closes)):
        true_ranges.append(
            max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
        )

    if len(true_ranges) < period:
        return None

    value = mean(true_ranges[:period])

    for tr in true_ranges[period:]:
        value = (
            value * (period - 1) + tr
        ) / period

    return value


# ============================================================
# MARKET DATA
# ============================================================

def get_quote(exchange, symbol):
    ticker = exchange.fetch_ticker(symbol)

    bid = safe_float(ticker.get("bid"))
    ask = safe_float(ticker.get("ask"))

    if (
        bid is None or ask is None
        or bid <= 0 or ask <= 0
        or ask < bid
    ):
        return None

    mid = (bid + ask) / 2.0

    return {
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "spread": (ask - bid) / mid,
    }


def build_timeframe_data(exchange, timeframe, candles):
    if not candles or len(candles) < 35:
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

    volume_ratio = (
        last_volume / avg_volume
        if avg_volume > 0 else None
    )

    prior_high = max(highs[-21:-1])
    prior_low = min(lows[-21:-1])

    atr = calculate_atr(highs, lows, closes, 14)
    atr_pct = atr / closes[-1] if atr is not None else None

    return {
        "fast": fast,
        "slow": slow,
        "rsi": rsi_now,
        "rsi_prev": rsi_prev,
        "volume_ratio": volume_ratio,
        "last_volume": last_volume,
        "avg_volume": avg_volume,
        "atr": atr,
        "atr_pct": atr_pct,
        "close": closes[-1],
        "prev_close": closes[-2],
        "breakout_up": closes[-1] > prior_high,
        "breakout_down": closes[-1] < prior_low,
        "bull": fast > slow,
        "bear": fast < slow,
    }


def get_timeframe_data(exchange, symbol, timeframe):
    candles = exchange.fetch_ohlcv(
        symbol,
        timeframe=timeframe,
        limit=OHLCV_LIMIT
    )
    return build_timeframe_data(exchange, timeframe, candles)


def get_orderbook_imbalance(exchange, symbol):
    try:
        book = exchange.fetch_order_book(
            symbol,
            limit=ORDERBOOK_LIMIT
        )

        bids = book.get("bids") or []
        asks = book.get("asks") or []

        bid_depth = sum(
            float(x[0]) * float(x[1])
            for x in bids[:ORDERBOOK_LIMIT]
            if len(x) >= 2
            and valid_number(x[0])
            and valid_number(x[1])
        )

        ask_depth = sum(
            float(x[0]) * float(x[1])
            for x in asks[:ORDERBOOK_LIMIT]
            if len(x) >= 2
            and valid_number(x[0])
            and valid_number(x[1])
        )

        total = bid_depth + ask_depth

        return (
            (bid_depth - ask_depth) / total
            if total > 0 else None
        )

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
# FAST PRE-FILTER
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

    if 42 <= rsi <= 70:
        buy += 15

    if 30 <= rsi <= 58:
        sell += 15

    if rsi < 35 and rsi > data["rsi_prev"]:
        buy += 15

    if rsi > 65 and rsi < data["rsi_prev"]:
        sell += 15

    if vr is not None:
        if vr >= 1.5:
            buy += 20
            sell += 20
        elif vr >= MIN_VOLUME_RATIO:
            buy += 12
            sell += 12
        elif vr >= 0.5:
            buy += 5
            sell += 5

    if data["breakout_up"]:
        buy += 25

    if data["breakout_down"]:
        sell += 25

    if buy >= sell:
        return min(100, buy), "BUY"

    return min(100, sell), "SELL"


# ============================================================
# SIGNAL SCORING - V31 HARD FILTERS
# ============================================================

def score_opportunity(tf_data, imbalance, funding):
    five = tf_data.get("5m")
    fifteen = tf_data.get("15m")
    hourly = tf_data.get("1h")

    if not five or not fifteen or not hourly:
        return "WAIT", 0, "LIPSESC DATE MULTI-TIMEFRAME"

    # FILTRU OBLIGATORIU DE VOLUM
    vr = five.get("volume_ratio")

    if vr is None:
        return "WAIT", 0, "VOLUM INDISPONIBIL"

    if vr < MIN_VOLUME_RATIO:
        return (
            "WAIT", 0,
            f"VOLUM SUB MINIM | {vr:.3f}x < {MIN_VOLUME_RATIO:.2f}x"
        )

    candidates = []
    rsi = five["rsi"]

    recovering_up = (
        rsi < 30
        and rsi > five["rsi_prev"]
        and five["close"] > five["prev_close"]
        and five["bull"]
    )

    reversing_down = (
        rsi > 70
        and rsi < five["rsi_prev"]
        and five["close"] < five["prev_close"]
        and five["bear"]
    )

    for side in ("BUY", "SELL"):
        score = 0
        reasons = []

        aligned_count = sum(
            1 for x in (five, fifteen, hourly)
            if (
                x["bull"] if side == "BUY"
                else x["bear"]
            )
        )

        score += (
            30 if aligned_count == 3
            else aligned_count * 6
        )

        reasons.append(f"TREND {aligned_count}/3")

        if side == "BUY" and 48 <= rsi <= 68:
            score += 15
            reasons.append("RSI OK")

        elif side == "SELL" and 32 <= rsi <= 52:
            score += 15
            reasons.append("RSI OK")

        elif side == "BUY" and 43 <= rsi < 48:
            score += 8

        elif side == "SELL" and 52 < rsi <= 57:
            score += 8

        elif side == "BUY" and recovering_up:
            score += 12
            reasons.append("RSI RECUPERARE")

        elif side == "SELL" and reversing_down:
            score += 12
            reasons.append("RSI INTOARCERE")

        if vr >= 1.5:
            score += 15
            reasons.append("VOLUM PUTERNIC")
        elif vr >= MIN_VOLUME_RATIO:
            score += 10
            reasons.append("VOLUM CONFIRMAT")

        breakout = (
            five["breakout_up"]
            if side == "BUY"
            else five["breakout_down"]
        )

        if breakout:
            score += 15
            reasons.append("BREAKOUT")

        if imbalance is not None:
            favorable = (
                imbalance >= 0.10
                if side == "BUY"
                else imbalance <= -0.10
            )

            against = (
                imbalance <= -0.10
                if side == "BUY"
                else imbalance >= 0.10
            )

            if favorable:
                score += 12
                reasons.append("ORDERBOOK FAVORABIL")
            elif against:
                score -= 8
                reasons.append("ORDERBOOK CONTRA")

        if funding is not None:
            if (
                side == "BUY" and funding > 0.001
            ) or (
                side == "SELL" and funding < -0.001
            ):
                score -= 5
                reasons.append("FUNDING AGLOMERAT")
            else:
                score += 5
                reasons.append("FUNDING ACCEPTABIL")
        else:
            score += 2

        candidates.append(
            (
                side,
                max(0, min(100, score)),
                " + ".join(reasons),
                aligned_count
            )
        )

    best = max(candidates, key=lambda x: x[1])

    # FILTRU OBLIGATORIU: TREND 3/3
    if REQUIRE_FULL_TREND and best[3] != 3:
        return (
            "WAIT", best[1],
            best[2] + " | TREND SUB CONFIRMARE 3/3"
        )

    if best[1] < MIN_ENTRY_SCORE:
        return (
            "WAIT", best[1],
            best[2] + " | SCOR SUB PRAG 75"
        )

    atr_pct = five.get("atr_pct")

    if atr_pct is None:
        return "WAIT", best[1], best[2] + " | ATR INDISPONIBIL"

    if atr_pct < MIN_ATR_PCT:
        return "WAIT", best[1], best[2] + " | ATR PREA MIC"

    if atr_pct > MAX_ATR_PCT:
        return "WAIT", best[1], best[2] + " | ATR PREA MARE"

    if best[0] == "BUY" and rsi > BUY_RSI_MAX:
        return "WAIT", best[1], best[2] + " | BUY RSI PREA RIDICAT"

    if best[0] == "SELL" and rsi < SELL_RSI_MIN:
        return "WAIT", best[1], best[2] + " | SELL RSI PREA SCAZUT"

    if rsi < 25 and not recovering_up:
        return "WAIT", best[1], best[2] + " | RSI SUPRAVANDUT"

    if rsi > 75 and not reversing_down:
        return "WAIT", best[1], best[2] + " | RSI SUPRACUMPARAT"

    if best[0] == "BUY" and rsi < 40 and not recovering_up:
        return "WAIT", best[1], best[2] + " | BUY FARA CONFIRMARE RSI"

    if best[0] == "SELL" and rsi > 60 and not reversing_down:
        return "WAIT", best[1], best[2] + " | SELL FARA CONFIRMARE RSI"

    return best[0], best[1], best[2]


def analyze_coin(exchange, symbol, cached_5m=None):
    five = cached_5m or get_timeframe_data(
        exchange, symbol, "5m"
    )

    if not five:
        return None

    fifteen = get_timeframe_data(
        exchange, symbol, "15m"
    )

    hourly = get_timeframe_data(
        exchange, symbol, "1h"
    )

    if not fifteen or not hourly:
        return None

    data = {
        "5m": five,
        "15m": fifteen,
        "1h": hourly,
    }

    imbalance = get_orderbook_imbalance(
        exchange, symbol
    )

    funding = get_funding_rate(
        exchange, symbol
    )

    signal, score, reason = score_opportunity(
        data, imbalance, funding
    )

    return {
        "signal": signal,
        "score": score,
        "reason": reason,
        "tf": data,
        "imbalance": imbalance,
        "funding": funding,
    }


# ============================================================
# RISK AND PAPER POSITIONS
# ============================================================

def market_minimum_ok(exchange, symbol, quantity, notional):
    market = exchange.market(symbol)
    limits = market.get("limits") or {}

    amin = (limits.get("amount") or {}).get("min")
    cmin = (limits.get("cost") or {}).get("min")

    if amin is not None and quantity < float(amin):
        logging.info(
            "RESPINS %s | SUB MINIM CANTITATE %s | QTY %s",
            symbol, amin, fmt(quantity)
        )
        return False

    if cmin is not None and notional < float(cmin):
        logging.info(
            "RESPINS %s | SUB MINIM VALOARE %s | NOTIONAL %.6f",
            symbol, cmin, notional
        )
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

    mode = exchange.precisionMode

    if mode == ccxt.DECIMAL_PLACES:
        if precision < 0:
            return None
        return 10 ** (-int(precision))

    if mode == ccxt.TICK_SIZE:
        return precision if precision > 0 else None

    return None


def calculate_gross(p, price):
    cs = float(p.get("contract_size", 1.0))

    move = (
        price - p["entry"]
        if p["side"] == "BUY"
        else p["entry"] - price
    )

    return move * p["quantity"] * cs


def calculate_unrealized(p, price):
    gross = calculate_gross(p, price)

    exit_fee = (
        price * p["quantity"]
        * p.get("contract_size", 1.0)
        * FEE_RATE
    )

    return gross - exit_fee


def total_open_notional():
    return sum(
        float(p.get("notional", 0.0))
        for p in positions.values()
    )


def current_equity(exchange=None):
    unrealized = 0.0

    if exchange:
        for symbol, p in list(positions.items()):
            try:
                q = get_quote(exchange, symbol)

                if q:
                    px = (
                        q["bid"] if p["side"] == "BUY"
                        else q["ask"]
                    )
                    unrealized += calculate_unrealized(p, px)

            except Exception:
                pass

    return balance + unrealized


def allowed_spread(score):
    return MAX_SPREAD_STRONG if score >= 70 else MAX_SPREAD_BASE


def expected_net_at_target(target_pct, spread_pct):
    return target_pct - (2.0 * FEE_RATE) - spread_pct


def adaptive_risk_levels(atr_pct):
    if atr_pct is None or not valid_number(atr_pct):
        return STOP_LOSS_PCT, TAKE_PROFIT_PCT

    stop_pct = max(
        0.0045,
        min(0.0100, atr_pct * 1.5)
    )

    target_pct = max(
        0.0090,
        min(0.0180, atr_pct * 2.4, stop_pct * 2.0)
    )

    target_pct = max(
        target_pct,
        stop_pct * 1.5
    )

    return stop_pct, target_pct


def open_position(
    exchange, symbol, side, quote, score,
    atr_pct=None, volume_ratio=None
):
    global balance

    if LIVE_ORDERS:
        logging.critical(
            "SIGURANTA: ORDINE REALE DEZACTIVATE"
        )
        return

    if symbol in positions:
        return

    if len(positions) >= MAX_POSITIONS:
        return

    # Verificare volum repetata la deschidere.
    if volume_ratio is None or volume_ratio < MIN_VOLUME_RATIO:
        logging.info(
            "RESPINS %s | VOLUM SUB MINIM | %s",
            symbol,
            "N/A" if volume_ratio is None else f"{volume_ratio:.3f}x"
        )
        return

    # V31: spread maxim strict 0.06%.
    if quote["spread"] > MAX_SPREAD_BASE:
        logging.info(
            "RESPINS %s | SPREAD PREA MARE %.4f%% | MAXIM 0.0600%%",
            symbol, quote["spread"] * 100
        )
        return

    if atr_pct is None:
        logging.info("RESPINS %s | ATR INDISPONIBIL", symbol)
        return

    if atr_pct < MIN_ATR_PCT or atr_pct > MAX_ATR_PCT:
        logging.info(
            "RESPINS %s | ATR IN AFARA LIMITELOR %.4f%%",
            symbol, atr_pct * 100
        )
        return

    stop_pct, target_pct = adaptive_risk_levels(atr_pct)

    net_edge = expected_net_at_target(
        target_pct, quote["spread"]
    )

    if net_edge < MIN_EXPECTED_NET_PCT:
        logging.info(
            "RESPINS %s | NET TP SUB PRAG | ESTIMAT %.3f%%",
            symbol, net_edge * 100
        )
        return

    equity = current_equity(exchange)

    if equity <= 0:
        return

    price = (
        quote["ask"] if side == "BUY"
        else quote["bid"]
    )

    market = exchange.market(symbol)

    if market.get("inverse"):
        logging.info("RESPINS %s | CONTRACT INVERSE", symbol)
        return

    cs = safe_float(market.get("contractSize"), 1.0)

    if not cs or cs <= 0:
        return

    notional = min(
        equity * POSITION_NOTIONAL_PCT,
        equity * RISK_BUDGET_PCT / stop_pct
    )

    if (
        total_open_notional() + notional
        > equity * MAX_TOTAL_EXPOSURE_PCT
    ):
        logging.info(
            "RESPINS %s | EXPUNERE MAXIMA ATINSA",
            symbol
        )
        return

    raw_qty = notional / (price * cs)

    limits = market.get("limits") or {}
    amount_min = (limits.get("amount") or {}).get("min")
    cost_min = (limits.get("cost") or {}).get("min")

    if amount_min is not None and raw_qty < float(amount_min):
        logging.info(
            "RESPINS %s | CANTITATE SUB MINIM | "
            "CALCULAT %.10g | MINIM %s",
            symbol, raw_qty, amount_min
        )
        return

    if cost_min is not None and notional < float(cost_min):
        logging.info(
            "RESPINS %s | VALOARE SUB MINIM | "
            "CALCULAT %.6f | MINIM %s",
            symbol, notional, cost_min
        )
        return

    qty_step = precision_minimum_quantity(exchange, symbol)

    if qty_step is not None and raw_qty < qty_step:
        logging.info(
            "RESPINS %s | SUB PAS PRECIZIE | "
            "QTY %.10g | PAS MINIM %.10g",
            symbol, raw_qty, qty_step
        )
        return

    try:
        qty_text = exchange.amount_to_precision(symbol, raw_qty)
        qty = float(qty_text)

    except Exception as e:
        logging.info(
            "RESPINS %s | PRECIZIE CANTITATE | %s",
            symbol, str(e)[:180]
        )
        return

    if qty <= 0:
        logging.info(
            "RESPINS %s | CANTITATE ROTUNJITA ZERO",
            symbol
        )
        return

    notional = qty * price * cs

    if not market_minimum_ok(exchange, symbol, qty, notional):
        return

    if qty_step is not None and qty + 1e-12 < qty_step:
        logging.info(
            "RESPINS %s | CANTITATE SUB PAS DUPA ROTUNJIRE",
            symbol
        )
        return

    entry_fee = notional * FEE_RATE

    if balance < entry_fee:
        logging.info(
            "RESPINS %s | SOLD INSUFICIENT PENTRU COMISION",
            symbol
        )
        return

    stop = (
        price * (1 - stop_pct)
        if side == "BUY"
        else price * (1 + stop_pct)
    )

    target = (
        price * (1 + target_pct)
        if side == "BUY"
        else price * (1 - target_pct)
    )

    balance -= entry_fee

    positions[symbol] = {
        "symbol": symbol,
        "side": side,
        "entry": price,
        "quantity": qty,
        "contract_size": cs,
        "notional": notional,
        "entry_fee": entry_fee,
        "stop": stop,
        "target": target,
        "best_price": price,
        "trailing_active": False,
        "score": score,
        "opened_at": now(),
        "stop_pct": stop_pct,
        "target_pct": target_pct,
        "atr_pct": atr_pct,
        "volume_ratio": volume_ratio,
        "entry_spread": quote["spread"],
    }

    logging.info(
        "DESCHIDERE PAPER %s | %s | SCOR %s/100 | "
        "PRET %s | QTY %s | NOTIONAL %.4f | "
        "VOLUM %.3fx | SPREAD %.4f%% | ATR %.3f%% | "
        "SL %.3f%% | TP %.3f%%",
        side, symbol, score,
        fmt(price), fmt(qty), notional,
        volume_ratio, quote["spread"] * 100,
        atr_pct * 100,
        stop_pct * 100, target_pct * 100
    )

    save_state()


def close_position(symbol, price, reason):
    global balance, realized_net

    if symbol not in positions:
        return

    p = positions[symbol]

    gross = calculate_gross(p, price)

    exit_fee = (
        price * p["quantity"]
        * p.get("contract_size", 1.0)
        * FEE_RATE
    )

    entry_fee = float(p.get("entry_fee", 0.0))
    net = gross - entry_fee - exit_fee

    balance += gross - exit_fee
    realized_net += net

    entry = float(p["entry"])
    if p["side"] == "BUY":
        move_pct = (price / entry - 1) * 100
    else:
        move_pct = (entry / price - 1) * 100 if price > 0 else 0

    try:
        opened = datetime.fromisoformat(
            p.get("opened_at", now())
        )
        duration = (
            datetime.now(timezone.utc) - opened
        ).total_seconds()
    except Exception:
        duration = 0

    trades.append({
        "symbol": symbol,
        "side": p["side"],
        "entry": entry,
        "exit": price,
        "quantity": p["quantity"],
        "gross": gross,
        "entry_fee": entry_fee,
        "exit_fee": exit_fee,
        "net": net,
        "score": p.get("score"),
        "volume_ratio": p.get("volume_ratio"),
        "entry_spread": p.get("entry_spread"),
        "reason": reason,
        "trailing_active": p.get("trailing_active", False),
        "best_price": p.get("best_price"),
        "opened_at": p.get("opened_at"),
        "closed_at": now(),
        "duration_seconds": duration,
    })

    logging.info(
        "INCHIDERE %s | %s | INTRARE %s | IESIRE %s | "
        "QTY %s | BRUT %+.6f | FEE IN %.6f | "
        "FEE OUT %.6f | NET %+.6f | MISCARE %.3f%% | "
        "TRAILING %s | MAXIM %s | DURATA %.0fs | %s",
        symbol, p["side"],
        fmt(entry), fmt(price),
        fmt(p["quantity"]),
        gross, entry_fee, exit_fee, net,
        move_pct,
        p.get("trailing_active", False),
        fmt(p.get("best_price", entry)),
        duration, reason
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

            price = (
                q["bid"] if p["side"] == "BUY"
                else q["ask"]
            )

            entry = float(p["entry"])
            old_stop = float(p["stop"])

            if p["side"] == "BUY":
                p["best_price"] = max(
                    float(p.get("best_price", entry)),
                    price
                )

                if (
                    not p.get("trailing_active")
                    and price >= entry * (
                        1 + TRAILING_ACTIVATION_PCT
                    )
                ):
                    p["trailing_active"] = True

                    logging.info(
                        "TRAILING ACTIVAT BUY %s | "
                        "INTRARE %s | PRET %s | PROFIT %.3f%%",
                        symbol, fmt(entry), fmt(price),
                        (price / entry - 1) * 100
                    )

                if p.get("trailing_active"):
                    p["stop"] = max(
                        float(p["stop"]),
                        float(p["best_price"])
                        * (1 - TRAILING_DISTANCE_PCT)
                    )

                if p["stop"] > old_stop * 1.0001:
                    logging.info(
                        "TRAILING UPDATE BUY %s | "
                        "STOP VECHI %s | STOP NOU %s | "
                        "PRET MAXIM %s",
                        symbol, fmt(old_stop),
                        fmt(p["stop"]),
                        fmt(p["best_price"])
                    )

                if price <= float(p["stop"]):
                    reason = (
                        "TRAILING STOP"
                        if p.get("trailing_active")
                        else "STOP LOSS"
                    )
                    close_position(symbol, price, reason)

                elif price >= float(p["target"]):
                    close_position(symbol, price, "TAKE PROFIT")

            else:
                p["best_price"] = min(
                    float(p.get("best_price", entry)),
                    price
                )

                if (
                    not p.get("trailing_active")
                    and price <= entry * (
                        1 - TRAILING_ACTIVATION_PCT
                    )
                ):
                    p["trailing_active"] = True

                    logging.info(
                        "TRAILING ACTIVAT SELL %s | "
                        "INTRARE %s | PRET %s | PROFIT %.3f%%",
                        symbol, fmt(entry), fmt(price),
                        (entry / price - 1) * 100 if price > 0 else 0
                    )

                if p.get("trailing_active"):
                    p["stop"] = min(
                        float(p["stop"]),
                        float(p["best_price"])
                        * (1 + TRAILING_DISTANCE_PCT)
                    )

                if p["stop"] < old_stop * 0.9999:
                    logging.info(
                        "TRAILING UPDATE SELL %s | "
                        "STOP VECHI %s | STOP NOU %s | "
                        "PRET MINIM %s",
                        symbol, fmt(old_stop),
                        fmt(p["stop"]),
                        fmt(p["best_price"])
                    )

                if price >= float(p["stop"]):
                    reason = (
                        "TRAILING STOP"
                        if p.get("trailing_active")
                        else "STOP LOSS"
                    )
                    close_position(symbol, price, reason)

                elif price <= float(p["target"]):
                    close_position(symbol, price, "TAKE PROFIT")

        except Exception as e:
            logging.warning(
                "EROARE POZITIE %s | %s",
                symbol, e
            )

    save_state()


def maybe_manage_positions(exchange, force=False):
    global last_manage

    current = time.monotonic()

    if force or current - last_manage >= MANAGE_INTERVAL:
        manage_positions(exchange)
        last_manage = time.monotonic()


# ============================================================
# REPORT
# ============================================================

def report(exchange):
    unrealized = 0.0

    for symbol, p in list(positions.items()):
        try:
            q = get_quote(exchange, symbol)

            if q:
                px = (
                    q["bid"] if p["side"] == "BUY"
                    else q["ask"]
                )
                unrealized += calculate_unrealized(p, px)

        except Exception:
            pass

    equity = balance + unrealized

    wins = sum(
        1 for t in trades
        if float(t.get("net", 0)) > 0
    )

    losses = sum(
        1 for t in trades
        if float(t.get("net", 0)) < 0
    )

    win_rate = (
        wins / len(trades) * 100
        if trades else 0.0
    )

    gross_wins = sum(
        float(t.get("net", 0))
        for t in trades
        if float(t.get("net", 0)) > 0
    )

    gross_losses = abs(sum(
        float(t.get("net", 0))
        for t in trades
        if float(t.get("net", 0)) < 0
    ))

    profit_factor = (
        gross_wins / gross_losses
        if gross_losses > 0
        else (
            float("inf")
            if gross_wins > 0
            else 0.0
        )
    )

    avg_trade = (
        sum(float(t.get("net", 0)) for t in trades)
        / len(trades)
        if trades else 0.0
    )

    logging.info("========== RAPORT V31 ==========")
    logging.info("SOLD DISPONIBIL: %.6f USD", balance)
    logging.info(
        "PROFIT REALIZAT NET: %+.6f USD",
        realized_net
    )
    logging.info(
        "PROFIT NEREALIZAT NET: %+.6f USD",
        unrealized
    )
    logging.info("EQUITY VIRTUALA: %.6f USD", equity)
    logging.info(
        "PROFIT TOTAL NET: %+.6f USD",
        equity - initial_balance_loaded
    )
    logging.info(
        "POZITII: %s / %s",
        len(positions), MAX_POSITIONS
    )
    logging.info(
        "EXPUNERE: %.6f USD",
        total_open_notional()
    )

    logging.info(
        "TRANZACTII: %s | WIN: %s | LOSS: %s | "
        "WIN RATE: %.2f%% | PF: %.3f | NET MEDIU: %+.6f",
        len(trades), wins, losses,
        win_rate, profit_factor, avg_trade
    )

    logging.info(
        "FILTRE V31 | SCOR MINIM: %s | VOLUM MINIM: %.2fx | "
        "SPREAD MAXIM: %.3f%% | TREND: 3/3",
        MIN_ENTRY_SCORE,
        MIN_VOLUME_RATIO,
        MAX_SPREAD_BASE * 100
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

            if not (
                market.get("swap")
                or market.get("future")
            ):
                continue

            if market.get("inverse") is True:
                continue

            if market.get("linear") is False:
                continue

            settle = str(
                market.get("settle") or ""
            ).upper()

            quote = str(
                market.get("quote") or ""
            ).upper()

            if (
                settle not in ("USD", "USDT")
                and quote not in ("USD", "USDT")
            ):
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

    logging.info(
        "UNIVERS FUTURES | ELIGIBILE: %s | SELECTATE: %s",
        total, len(eligible)
    )

    return eligible, total


# ============================================================
# FAST SCAN ENGINE
# ============================================================

def fast_scan(exchange, symbols):
    started = time.monotonic()
    quick_results = []
    failed = 0

    logging.info("========== FAST SCAN V31 ==========")

    for index, symbol in enumerate(symbols, 1):
        try:
            maybe_manage_positions(exchange)

            candles = exchange.fetch_ohlcv(
                symbol,
                timeframe="5m",
                limit=OHLCV_LIMIT
            )

            data = build_timeframe_data(
                exchange, "5m", candles
            )

            if not data:
                failed += 1
                continue

            score, side = quick_score(data)

            quick_results.append({
                "symbol": symbol,
                "score": score,
                "side": side,
                "data": data,
            })

            logging.info(
                "FAST %s/%s | %s | %s | "
                "SCOR RAPID %s | RSI %.1f | VOLUM %s",
                index, len(symbols), symbol,
                side, score, data["rsi"],
                (
                    f"{data['volume_ratio']:.3f}x"
                    if data["volume_ratio"] is not None
                    else "N/A"
                )
            )

        except Exception as e:
            failed += 1
            logging.warning(
                "FAST EROARE %s | %s",
                symbol, str(e)[:180]
            )

    quick_results.sort(
        key=lambda x: x["score"],
        reverse=True
    )

    selected = []
    selected_symbols = set()

    # Pozitiile existente au prioritate.
    for symbol in list(positions):
        for item in quick_results:
            if item["symbol"] == symbol:
                selected.append(item)
                selected_symbols.add(symbol)
                break

    for item in quick_results:
        if len(selected) >= MAX_DEEP_ANALYSIS:
            break

        if item["symbol"] in selected_symbols:
            continue

        if item["score"] < MIN_QUICK_SCORE:
            continue

        selected.append(item)
        selected_symbols.add(item["symbol"])

    logging.info(
        "FAST SCAN TERMINAT | CONTRACTE: %s | "
        "DATE LIPSA: %s | CANDIDATI PROFUNZI: %s | "
        "DURATA: %.1f SEC",
        len(symbols), failed, len(selected),
        time.monotonic() - started
    )

    opportunities = []

    for index, item in enumerate(selected, 1):
        maybe_manage_positions(exchange)

        symbol = item["symbol"]

        try:
            d = analyze_coin(
                exchange,
                symbol,
                cached_5m=item["data"]
            )

            maybe_manage_positions(exchange)

            if not d:
                logging.info(
                    "DEEP %s | DATE INSUFICIENTE",
                    symbol
                )
                continue

            five = d["tf"]["5m"]

            volume_text = (
                f"{five['volume_ratio']:.3f}x"
                if five["volume_ratio"] is not None
                else "N/A"
            )

            logging.info(
                "DEEP %s/%s | %s | %s | SCOR %s/100 | "
                "RSI %.2f | VOLUM %s | ATR %.3f%% | "
                "OB %s | FUNDING %s | %s",
                index, len(selected), symbol,
                d["signal"], d["score"],
                five["rsi"], volume_text,
                (five["atr_pct"] or 0.0) * 100,
                fmt(d["imbalance"])
                if d["imbalance"] is not None
                else "N/A",
                fmt(d["funding"])
                if d["funding"] is not None
                else "N/A",
                d["reason"]
            )

            if d["signal"] in ("BUY", "SELL"):
                opportunities.append(
                    (d["score"], symbol, d)
                )

        except Exception as e:
            logging.warning(
                "DEEP EROARE %s | %s: %s",
                symbol, type(e).__name__, e
            )

    opportunities.sort(
        key=lambda x: x[0],
        reverse=True
    )

    for score, symbol, d in opportunities:
        maybe_manage_positions(exchange)

        try:
            q = get_quote(exchange, symbol)

            if not q:
                continue

            logging.info(
                "PIATA %s | BID %s | ASK %s | SPREAD %.4f%%",
                symbol, fmt(q["bid"]),
                fmt(q["ask"]), q["spread"] * 100
            )

            if symbol in positions:
                p = positions[symbol]

                if d["signal"] != p["side"]:
                    px = (
                        q["bid"] if p["side"] == "BUY"
                        else q["ask"]
                    )

                    close_position(
                        symbol, px, "SEMNAL INVERS"
                    )

            elif len(positions) < MAX_POSITIONS:
                open_position(
                    exchange,
                    symbol,
                    d["signal"],
                    q,
                    score,
                    d["tf"]["5m"].get("atr_pct"),
                    d["tf"]["5m"].get("volume_ratio")
                )

        except Exception as e:
            logging.warning(
                "EROARE EXECUTIE SIMULATA %s | %s",
                symbol, e
            )

        maybe_manage_positions(exchange)

    maybe_manage_positions(exchange, force=True)

    logging.info(
        "SCANARE COMPLETA V31 | DURATA TOTALA: %.1f SECUNDE",
        time.monotonic() - started
    )


# ============================================================
# MAIN
# ============================================================

def main():
    logging.info(
        "========== MEME HUNTER AI %s ==========",
        VERSION
    )

    logging.info(
        "KRAKEN FUTURES | PAPER ONLY | ORDINE REALE: DEZACTIVATE"
    )

    logging.info(
        "UNIVERS: TOATE CONTRACTELE | MAX POSITIONS: %s | "
        "DEEP ANALYSIS: %s | SCAN INTERVAL: %ss",
        MAX_POSITIONS, MAX_DEEP_ANALYSIS,
        SCAN_INTERVAL
    )

    logging.info(
        "FILTRE V31 | SCOR MINIM: %s | VOLUM MINIM: %.2fx | "
        "SPREAD MAX: %.3f%% | TREND: 3/3 | "
        "RSI BUY MAX: %.1f | RSI SELL MIN: %.1f",
        MIN_ENTRY_SCORE, MIN_VOLUME_RATIO,
        MAX_SPREAD_BASE * 100,
        BUY_RSI_MAX, SELL_RSI_MIN
    )

    logging.info(
        "ATR MIN: %.3f%% | ATR MAX: %.2f%%",
        MIN_ATR_PCT * 100, MAX_ATR_PCT * 100
    )

    key = os.getenv("KRAKEN_API_KEY")
    secret = os.getenv("KRAKEN_API_SECRET")

    if not key or not secret:
        logging.error(
            "LIPSESC CHEILE API KRAKEN FUTURES"
        )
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

        symbols, total = get_all_futures_instruments(
            exchange
        )

        logging.info(
            "CONTRACTE ELIGIBILE: %s | SELECTATE: %s",
            total, len(symbols)
        )

        if not symbols:
            logging.error(
                "NU AM GASIT CONTRACTE ELIGIBILE"
            )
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

            if (
                time.monotonic() - last_report
                >= REPORT_INTERVAL
            ):
                report(exchange)
                last_report = time.monotonic()

            time.sleep(1)

    except KeyboardInterrupt:
        logging.info("OPRIRE MANUALA")
        save_state()

    except Exception as e:
        logging.exception(
            "EROARE GENERALA: %s: %s",
            type(e).__name__, e
        )

    finally:
        try:
            save_state()
        except Exception as e:
            logging.error(
                "EROARE SALVARE STATE: %s", e
            )


if __name__ == "__main__":
    main()
