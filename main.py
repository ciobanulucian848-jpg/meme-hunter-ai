import os
import json
import time
import math
import logging
from datetime import datetime, timezone
from statistics import mean

import ccxt

# ============================================================
# MEME HUNTER AI V23 - MULTI-TIMEFRAME PAPER TRADING
# Kraken Futures | NO REAL ORDERS
# ============================================================

VERSION = "V23 MULTI-TIMEFRAME PAPER"
LIVE_ORDERS = False

SCAN_INTERVAL = int(os.getenv("SCAN_INTERVAL", "180"))
MANAGE_INTERVAL = int(os.getenv("MANAGE_INTERVAL", "10"))
REPORT_INTERVAL = int(os.getenv("REPORT_INTERVAL", "180"))

INITIAL_BALANCE = float(os.getenv("INITIAL_BALANCE", "20"))
MAX_POSITIONS = 5
MAX_COINS = 50

# Position sizing and portfolio risk
POSITION_NOTIONAL_PCT = 0.10       # max 10% of equity per position
MAX_TOTAL_EXPOSURE_PCT = 0.50      # max 50% of equity across open positions
RISK_BUDGET_PCT = 0.005            # target risk budget: 0.5% equity per position
STOP_LOSS_PCT = 0.015
TAKE_PROFIT_PCT = 0.030
TRAILING_ACTIVATION_PCT = 0.010
TRAILING_DISTANCE_PCT = 0.010

FEE_RATE = 0.0005
MAX_SPREAD = 0.005
MIN_VOLUME_RATIO = 0.80
MIN_ENTRY_SCORE = 75
ORDERBOOK_LIMIT = 10
OHLCV_LIMIT = 100
RSI_PERIOD = 14

TIMEFRAMES = ("5m", "15m", "1h")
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


def now():
    return datetime.now(timezone.utc).isoformat()


def fmt(value):
    return f"{float(value):.12g}"


def valid_number(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def safe_float(value, default=None):
    return float(value) if valid_number(value) else default


def save_state():
    state = {
        "version": VERSION,
        "balance": balance,
        "realized_net": realized_net,
        "positions": positions,
        "trades": trades,
        "initial_balance": initial_balance_loaded,
        "saved_at": now()
    }
    temp = STATE_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as file:
        json.dump(state, file, indent=2)
    os.replace(temp, STATE_FILE)


def load_state():
    global balance, realized_net, positions, trades, initial_balance_loaded

    if not os.path.exists(STATE_FILE):
        initial_balance_loaded = INITIAL_BALANCE
        logging.info("ISTORIC NOU | SOLD INITIAL: %.2f USD", INITIAL_BALANCE)
        return

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)

        balance = float(state.get("balance", INITIAL_BALANCE))
        positions = state.get("positions", {}) or {}
        trades = state.get("trades", []) or []
        initial_balance_loaded = float(
            state.get("initial_balance", INITIAL_BALANCE)
        )
        realized_net = sum(float(t.get("net", 0)) for t in trades)

        # Compatibilitate cu pozitiile salvate in V22.
        for position in positions.values():
            position.setdefault("contract_size", 1.0)
            position.setdefault("entry_fee", 0.0)
            position.setdefault("notional", 0.0)
            position.setdefault("best_price", position.get("entry"))
            position.setdefault("trailing_active", False)

        logging.info("ISTORIC RESTAURAT | VERSIUNE ANTERIOARA: %s",
                     state.get("version", "necunoscuta"))
        logging.info("SOLD: %.6f USD | POZITII RESTAURATE: %s | TRANZACTII: %s",
                     balance, len(positions), len(trades))
    except Exception as error:
        raise RuntimeError(
            f"Nu pot citi {STATE_FILE}; nu suprascriu istoricul: {error}"
        )


def ema(values, period):
    if len(values) < period:
        raise ValueError("DATE INSUFICIENTE EMA")
    multiplier = 2.0 / (period + 1.0)
    result = mean(values[:period])
    for value in values[period:]:
        result = (value - result) * multiplier + result
    return result


def calculate_rsi(values, period=14):
    if len(values) < period + 1:
        raise ValueError("DATE INSUFICIENTE RSI")
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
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
    return 100.0 - (100.0 / (1.0 + rs))


def get_quote(exchange, symbol):
    ticker = exchange.fetch_ticker(symbol)
    bid = safe_float(ticker.get("bid"))
    ask = safe_float(ticker.get("ask"))
    if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
        return None
    mid = (bid + ask) / 2.0
    spread = (ask - bid) / mid if mid else 1.0
    return {"bid": bid, "ask": ask, "mid": mid, "spread": spread}


def get_timeframe_data(exchange, symbol, timeframe):
    candles = exchange.fetch_ohlcv(
        symbol, timeframe=timeframe, limit=OHLCV_LIMIT
    )
    if not candles or len(candles) < 35:
        return None

    # Ignore the currently-forming candle.
    closed = candles[:-1]
    if len(closed) < 30:
        return None

    last_ts = closed[-1][0]
    age_ms = time.time() * 1000 - last_ts
    timeframe_ms = exchange.parse_timeframe(timeframe) * 1000
    if age_ms > max(timeframe_ms * 2.5, 15 * 60 * 1000):
        return None

    closes = [safe_float(c[4]) for c in closed]
    highs = [safe_float(c[2]) for c in closed]
    lows = [safe_float(c[3]) for c in closed]
    volumes = [safe_float(c[5], 0.0) for c in closed]

    if any(v is None or v <= 0 for v in closes):
        return None
    if any(v is None or v <= 0 for v in highs + lows):
        return None
    if any(v is None or v < 0 for v in volumes):
        return None

    fast = ema(closes, 9)
    slow = ema(closes, 21)
    rsi = calculate_rsi(closes, RSI_PERIOD)

    previous_volumes = volumes[-21:-1]
    avg_volume = mean(previous_volumes) if previous_volumes else 0.0
    volume_ratio = (
        volumes[-1] / avg_volume if avg_volume > 0 else None
    )

    # Breakout against the 20 preceding closed candles, excluding latest.
    prior_high = max(highs[-21:-1])
    prior_low = min(lows[-21:-1])
    last_close = closes[-1]
    breakout_up = last_close > prior_high
    breakout_down = last_close < prior_low

    return {
        "fast": fast,
        "slow": slow,
        "rsi": rsi,
        "volume_ratio": volume_ratio,
        "close": last_close,
        "breakout_up": breakout_up,
        "breakout_down": breakout_down,
        "bull": fast > slow,
        "bear": fast < slow
    }


def get_orderbook_imbalance(exchange, symbol):
    try:
        book = exchange.fetch_order_book(symbol, limit=ORDERBOOK_LIMIT)
        bids = book.get("bids") or []
        asks = book.get("asks") or []
        bid_depth = sum(
            float(level[0]) * float(level[1])
            for level in bids[:ORDERBOOK_LIMIT]
            if len(level) >= 2 and valid_number(level[0]) and valid_number(level[1])
        )
        ask_depth = sum(
            float(level[0]) * float(level[1])
            for level in asks[:ORDERBOOK_LIMIT]
            if len(level) >= 2 and valid_number(level[0]) and valid_number(level[1])
        )
        total = bid_depth + ask_depth
        if total <= 0:
            return None
        return (bid_depth - ask_depth) / total
    except Exception as error:
        logging.info("ORDERBOOK INDISPONIBIL %s | %s", symbol, error)
        return None


def get_funding_rate(exchange, symbol):
    try:
        if not exchange.has.get("fetchFundingRate"):
            return None
        result = exchange.fetch_funding_rate(symbol)
        return safe_float(result.get("fundingRate"))
    except Exception:
        return None


def score_opportunity(tf_data, orderbook_imbalance, funding_rate):
    """Return BUY/SELL/WAIT and transparent 0-100 score."""
    five = tf_data.get("5m")
    fifteen = tf_data.get("15m")
    hourly = tf_data.get("1h")

    if not five or not fifteen or not hourly:
        return "WAIT", 0, "LIPSESC DATE MULTI-TIMEFRAME"

    candidates = []
    for side in ("BUY", "SELL"):
        score = 0
        reasons = []

        aligned = (
            five["bull"] and fifteen["bull"] and hourly["bull"]
            if side == "BUY"
            else five["bear"] and fifteen["bear"] and hourly["bear"]
        )
        if aligned:
            score += 30
            reasons.append("TREND 3/3")
        else:
            aligned_count = sum(
                1 for item in (five, fifteen, hourly)
                if (item["bull"] if side == "BUY" else item["bear"])
            )
            score += aligned_count * 6
            reasons.append(f"TREND {aligned_count}/3")

        rsi = five["rsi"]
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

        volume_ratio = five["volume_ratio"]
        if volume_ratio is not None:
            if volume_ratio >= 1.5:
                score += 15
                reasons.append("VOLUM PUTERNIC")
            elif volume_ratio >= MIN_VOLUME_RATIO:
                score += 10
                reasons.append("VOLUM CONFIRMAT")
            elif volume_ratio >= 0.5:
                score += 4

        breakout = (
            five["breakout_up"] if side == "BUY"
            else five["breakout_down"]
        )
        if breakout:
            score += 15
            reasons.append("BREAKOUT")

        if orderbook_imbalance is not None:
            favorable = (
                orderbook_imbalance >= 0.10 if side == "BUY"
                else orderbook_imbalance <= -0.10
            )
            if favorable:
                score += 15
                reasons.append("ORDERBOOK FAVORABIL")
            elif (
                orderbook_imbalance <= -0.10 if side == "BUY"
                else orderbook_imbalance >= 0.10
            ):
                score -= 5
                reasons.append("ORDERBOOK CONTRA")

        # Funding is a small filter/bonus, not a standalone signal.
        if funding_rate is not None:
            if side == "BUY" and funding_rate > 0.001:
                score -= 5
                reasons.append("FUNDING LONG AGLOMERAT")
            elif side == "SELL" and funding_rate < -0.001:
                score -= 5
                reasons.append("FUNDING SHORT AGLOMERAT")
            else:
                score += 5
                reasons.append("FUNDING ACCEPTABIL")
        else:
            score += 2  # neutral, small credit only when unavailable

        candidates.append((side, max(0, min(100, score)), " + ".join(reasons)))

    best = max(candidates, key=lambda item: item[1])
    if best[1] < MIN_ENTRY_SCORE:
        return "WAIT", best[1], best[2] + " | SCOR SUB PRAG"
    return best


def market_minimum_ok(exchange, symbol, quantity, notional):
    market = exchange.market(symbol)
    limits = market.get("limits") or {}
    amount_limits = limits.get("amount") or {}
    cost_limits = limits.get("cost") or {}

    minimum_amount = amount_limits.get("min")
    minimum_cost = cost_limits.get("min")

    if minimum_amount is not None and quantity < minimum_amount:
        logging.info("RESPINS %s | SUB MINIM CANTITATE: %s",
                     symbol, minimum_amount)
        return False
    if minimum_cost is not None and notional < minimum_cost:
        logging.info("RESPINS %s | SUB MINIM VALOARE: %s",
                     symbol, minimum_cost)
        return False
    return True


def current_equity(exchange=None):
    unrealized = 0.0
    if exchange is not None:
        for symbol, position in list(positions.items()):
            try:
                quote = get_quote(exchange, symbol)
                if quote:
                    price = quote["bid"] if position["side"] == "BUY" else quote["ask"]
                    unrealized += calculate_unrealized(position, price)
            except Exception:
                pass
    return balance + unrealized


def total_open_notional():
    return sum(float(p.get("notional", 0.0)) for p in positions.values())


def open_position(exchange, symbol, side, quote, score):
    global balance

    if LIVE_ORDERS:
        logging.critical("SIGURANTA: V23 nu trebuie sa trimita ordine reale.")
        return
    if len(positions) >= MAX_POSITIONS:
        logging.info("RESPINS %s | LIMITA %s POZITII", symbol, MAX_POSITIONS)
        return
    if symbol in positions:
        return
    if quote["spread"] > MAX_SPREAD:
        logging.info("RESPINS %s | SPREAD PREA MARE %.3f%%",
                     symbol, quote["spread"] * 100)
        return

    equity = current_equity(exchange)
    if equity <= 0:
        return

    price = quote["ask"] if side == "BUY" else quote["bid"]
    if price <= 0:
        return

    market = exchange.market(symbol)
    if market.get("inverse"):
        logging.info("RESPINS %s | CONTRACT INVERSE NESUPORTAT", symbol)
        return

    contract_size = safe_float(market.get("contractSize"), 1.0)
    if contract_size is None or contract_size <= 0:
        return

    # Size is capped both by notional allocation and risk budget.
    notional_cap = equity * POSITION_NOTIONAL_PCT
    risk_notional = (equity * RISK_BUDGET_PCT) / STOP_LOSS_PCT
    notional = min(notional_cap, risk_notional)

    if total_open_notional() + notional > equity * MAX_TOTAL_EXPOSURE_PCT:
        logging.info("RESPINS %s | LIMITA EXPUNERE PORTOFOLIU", symbol)
        return

    quantity = notional / (price * contract_size)
    try:
        quantity = float(exchange.amount_to_precision(symbol, quantity))
    except Exception as error:
        logging.warning("PRECIZIE CANTITATE %s | %s", symbol, error)
        return

    if quantity <= 0:
        return

    notional = quantity * price * contract_size
    if not market_minimum_ok(exchange, symbol, quantity, notional):
        return

    entry_fee = notional * FEE_RATE
    if balance < entry_fee:
        return

    stop = price * (1 - STOP_LOSS_PCT) if side == "BUY" else price * (1 + STOP_LOSS_PCT)
    target = price * (1 + TAKE_PROFIT_PCT) if side == "BUY" else price * (1 - TAKE_PROFIT_PCT)

    balance -= entry_fee
    positions[symbol] = {
        "symbol": symbol,
        "side": side,
        "entry": price,
        "quantity": quantity,
        "contract_size": contract_size,
        "notional": notional,
        "entry_fee": entry_fee,
        "stop": stop,
        "target": target,
        "best_price": price,
        "trailing_active": False,
        "score": score,
        "opened_at": now()
    }

    logging.info(
        "DESCHIDERE VIRTUALA %s | %s | SCOR %s/100 | PRET %s | "
        "CANTITATE %s | NOTIONAL %.4f | FEE %.6f | SL %s | TP %s",
        side, symbol, score, fmt(price), fmt(quantity), notional,
        entry_fee, fmt(stop), fmt(target)
    )
    save_state()


def calculate_gross(position, price):
    contract_size = float(position.get("contract_size", 1.0))
    if position["side"] == "BUY":
        return (price - position["entry"]) * position["quantity"] * contract_size
    return (position["entry"] - price) * position["quantity"] * contract_size


def calculate_unrealized(position, price):
    gross = calculate_gross(position, price)
    exit_fee = (
        price * position["quantity"]
        * position.get("contract_size", 1.0) * FEE_RATE
    )
    return gross - float(position.get("entry_fee", 0.0)) - exit_fee


def close_position(symbol, price, reason):
    global balance, realized_net
    if symbol not in positions:
        return

    position = positions[symbol]
    gross = calculate_gross(position, price)
    exit_fee = (
        price * position["quantity"]
        * position.get("contract_size", 1.0) * FEE_RATE
    )
    entry_fee = float(position.get("entry_fee", 0.0))
    net = gross - entry_fee - exit_fee

    balance += gross - exit_fee
    realized_net += net

    trades.append({
        "symbol": symbol,
        "side": position["side"],
        "entry": position["entry"],
        "exit": price,
        "quantity": position["quantity"],
        "gross": gross,
        "entry_fee": entry_fee,
        "exit_fee": exit_fee,
        "net": net,
        "score": position.get("score"),
        "reason": reason,
        "opened_at": position["opened_at"],
        "closed_at": now()
    })

    logging.info(
        "INCHIDERE %s | %s | BRUT %+.6f | COMISIOANE %.6f | NET %+.6f | %s",
        symbol, position["side"], gross, entry_fee + exit_fee, net, reason
    )
    del positions[symbol]
    save_state()


def manage_positions(exchange):
    for symbol in list(positions.keys()):
        position = positions.get(symbol)
        if not position:
            continue
        try:
            quote = get_quote(exchange, symbol)
            if not quote:
                continue
            price = quote["bid"] if position["side"] == "BUY" else quote["ask"]

            if position["side"] == "BUY":
                if price > float(position.get("best_price", position["entry"])):
                    position["best_price"] = price
                if (
                    not position.get("trailing_active")
                    and price >= position["entry"] * (1 + TRAILING_ACTIVATION_PCT)
                ):
                    position["trailing_active"] = True
                    logging.info("TRAILING ACTIVAT %s", symbol)
                if position.get("trailing_active"):
                    trailing_stop = position["best_price"] * (1 - TRAILING_DISTANCE_PCT)
                    position["stop"] = max(position["stop"], trailing_stop)
                if price <= position["stop"]:
                    close_position(symbol, price, "STOP LOSS / TRAILING STOP")
                elif price >= position["target"]:
                    close_position(symbol, price, "TAKE PROFIT")
            else:
                if price < float(position.get("best_price", position["entry"])):
                    position["best_price"] = price
                if (
                    not position.get("trailing_active")
                    and price <= position["entry"] * (1 - TRAILING_ACTIVATION_PCT)
                ):
                    position["trailing_active"] = True
                    logging.info("TRAILING ACTIVAT %s", symbol)
                if position.get("trailing_active"):
                    trailing_stop = position["best_price"] * (1 + TRAILING_DISTANCE_PCT)
                    position["stop"] = min(position["stop"], trailing_stop)
                if price >= position["stop"]:
                    close_position(symbol, price, "STOP LOSS / TRAILING STOP")
                elif price <= position["target"]:
                    close_position(symbol, price, "TAKE PROFIT")
        except Exception as error:
            logging.warning("EROARE POZITIE %s | %s", symbol, error)


def report(exchange):
    unrealized = 0.0
    for symbol, position in list(positions.items()):
        try:
            quote = get_quote(exchange, symbol)
            if quote:
                price = quote["bid"] if position["side"] == "BUY" else quote["ask"]
                unrealized += calculate_unrealized(position, price)
        except Exception as error:
            logging.warning("EROARE RAPORT %s | %s", symbol, error)

    equity = balance + unrealized
    total_profit = equity - initial_balance_loaded
    wins = sum(1 for trade in trades if float(trade.get("net", 0)) > 0)
    losses = sum(1 for trade in trades if float(trade.get("net", 0)) < 0)
    win_rate = wins / len(trades) * 100 if trades else 0.0

    logging.info("========== RAPORT V23 ==========")
    logging.info("SOLD DISPONIBIL: %.6f USD", balance)
    logging.info("PROFIT REALIZAT NET: %+.6f USD", realized_net)
    logging.info("PROFIT NEREALIZAT NET: %+.6f USD", unrealized)
    logging.info("EQUITY VIRTUALA: %.6f USD", equity)
    logging.info("PROFIT TOTAL NET: %+.6f USD", total_profit)
    logging.info("POZITII DESCHISE: %s / %s", len(positions), MAX_POSITIONS)
    logging.info("EXPUNERE NOTIONALA: %.6f USD", total_open_notional())
    logging.info("TRANZACTII INCHISE: %s", len(trades))
    logging.info("CASTIGATOARE: %s | PIERZATOARE: %s", wins, losses)
    logging.info("RATA CASTIG: %.2f%%", win_rate)
    logging.info("ORDINE REALE: 0")
    save_state()


def get_meme_instruments(exchange):
    result = exchange.public_get_instruments()
    instruments = [
        item for item in result.get("instruments", [])
        if item.get("category") == "Meme"
        and item.get("tradeable", True)
        and not item.get("isExpired")
        and not item.get("suspended")
    ]

    market_by_id = {
        market.get("id"): market
        for market in exchange.markets.values()
    }

    candidates = []
    for item in instruments:
        market = market_by_id.get(item.get("symbol"))
        if market and market.get("active", True):
            candidates.append(market["symbol"])

    # Rank by quote volume where available; if ticker bulk endpoint fails,
    # keep the exchange instrument order rather than inventing volume.
    try:
        tickers = exchange.fetch_tickers(candidates)
        ranked = []
        for symbol in candidates:
            ticker = tickers.get(symbol, {})
            quote_volume = safe_float(ticker.get("quoteVolume"), 0.0) or 0.0
            base_volume = safe_float(ticker.get("baseVolume"), 0.0) or 0.0
            ranked.append((symbol, quote_volume, base_volume))
        ranked.sort(key=lambda row: (row[1], row[2]), reverse=True)
        candidates = [row[0] for row in ranked]
    except Exception as error:
        logging.warning("CLASAMENT VOLUM INDISPONIBIL | %s", error)

    return candidates[:MAX_COINS], len(instruments)


def analyze_coin(exchange, symbol):
    tf_data = {}
    for timeframe in TIMEFRAMES:
        tf_data[timeframe] = get_timeframe_data(exchange, symbol, timeframe)
        if tf_data[timeframe] is None:
            return None

    imbalance = get_orderbook_imbalance(exchange, symbol)
    funding = get_funding_rate(exchange, symbol)
    signal, score, reason = score_opportunity(tf_data, imbalance, funding)

    return {
        "signal": signal,
        "score": score,
        "reason": reason,
        "tf": tf_data,
        "imbalance": imbalance,
        "funding": funding
    }


def main():
    logging.info("========== MEME HUNTER AI %s ==========", VERSION)
    logging.info("KRAKEN FUTURES | PAPER TRADING")
    logging.info("ORDINE REALE: DEZACTIVATE")
    logging.info("MAX COINS: %s | MAX POSITIONS: %s", MAX_COINS, MAX_POSITIONS)
    logging.info("TIMEFRAMES: %s | MIN SCORE: %s", ",".join(TIMEFRAMES), MIN_ENTRY_SCORE)

    key = os.getenv("KRAKEN_API_KEY")
    secret = os.getenv("KRAKEN_API_SECRET")
    if not key or not secret:
        logging.error("LIPSESC CHEILE API")
        return

    exchange = ccxt.krakenfutures({
        "apiKey": key,
        "secret": secret,
        "enableRateLimit": True,
        "timeout": 30000
    })

    try:
        exchange.load_markets()
        load_state()

        symbols, total_meme = get_meme_instruments(exchange)
        logging.info("CONTRACTE MEME ELIGIBILE: %s | SELECTATE: %s",
                     total_meme, len(symbols))
        if not symbols:
            logging.error("NU AM GASIT CONTRACTE MEME ELIGIBILE")
            return

        last_scan = 0.0
        last_report = 0.0

        while True:
            manage_positions(exchange)
            monotonic_now = time.monotonic()

            if monotonic_now - last_scan >= SCAN_INTERVAL:
                logging.info("========== SCANARE V23 ==========")
                opportunities = []

                for symbol in symbols:
                    try:
                        data = analyze_coin(exchange, symbol)
                        if not data:
                            logging.info("ANALIZA %s | WAIT | DATE INSUFICIENTE", symbol)
                            continue

                        five = data["tf"]["5m"]
                        logging.info(
                            "ANALIZA %s | %s | SCOR %s/100 | RSI5m %.2f | "
                            "VOLUM %.2fx | OB %s | FUNDING %s | %s",
                            symbol, data["signal"], data["score"],
                            five["rsi"],
                            five["volume_ratio"] if five["volume_ratio"] is not None else 0.0,
                            fmt(data["imbalance"]) if data["imbalance"] is not None else "N/A",
                            fmt(data["funding"]) if data["funding"] is not None else "N/A",
                            data["reason"]
                        )

                        if data["signal"] in ("BUY", "SELL"):
                            opportunities.append((data["score"], symbol, data))

                    except Exception as error:
                        logging.warning("EROARE ANALIZA %s | %s: %s",
                                        symbol, type(error).__name__, error)

                # Highest-scoring signals are considered first.
                opportunities.sort(key=lambda item: item[0], reverse=True)

                for score, symbol, data in opportunities:
                    if len(positions) >= MAX_POSITIONS:
                        break
                    try:
                        quote = get_quote(exchange, symbol)
                        if not quote:
                            continue

                        logging.info(
                            "PIATA %s | BID %s | ASK %s | SPREAD %.3f%%",
                            symbol, fmt(quote["bid"]), fmt(quote["ask"]),
                            quote["spread"] * 100
                        )

                        side = data["signal"]
                        if symbol in positions:
                            existing = positions[symbol]
                            if side != existing["side"]:
                                exit_price = (
                                    quote["bid"] if existing["side"] == "BUY"
                                    else quote["ask"]
                                )
                                close_position(symbol, exit_price, "SEMNAL INVERS")
                            else:
                                logging.info("%s | POZITIE EXISTENTA", symbol)
                        else:
                            open_position(exchange, symbol, side, quote, score)

                    except Exception as error:
                        logging.warning("EROARE EXECUTIE SIMULATA %s | %s",
                                        symbol, error)

                last_scan = time.monotonic()

            if time.monotonic() - last_report >= REPORT_INTERVAL:
                report(exchange)
                last_report = time.monotonic()

            time.sleep(MANAGE_INTERVAL)

    except KeyboardInterrupt:
        logging.info("OPRIRE MANUALA")
        save_state()
    except Exception as error:
        logging.exception("EROARE GENERALA: %s: %s",
                          type(error).__name__, error)


if __name__ == "__main__":
    main()
