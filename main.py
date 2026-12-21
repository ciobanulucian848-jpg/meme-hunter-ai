
import os
import json
import time
import math
import logging
from datetime import datetime, timezone
from statistics import mean

import ccxt

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

VERSION = "V22 SMART DIAGNOSTIC"

SCAN_INTERVAL = 60
MANAGE_INTERVAL = 10

INITIAL_BALANCE = 20.0
MAX_POSITIONS = 3
POSITION_SIZE = 0.10

STOP_LOSS = 0.015
TAKE_PROFIT = 0.03

FEE_RATE = 0.0005
MAX_SPREAD = 0.005
MIN_VOLUME_RATIO = 0.8

TIMEFRAME = "5m"
CANDLE_LIMIT = 100
RSI_PERIOD = 14

STATE_FILE = os.getenv("BOT_STATE_FILE", "bot_state.json")

balance = INITIAL_BALANCE
realized_net = 0.0
positions = {}
trades = []


def now():
    return datetime.now(timezone.utc).isoformat()


def fmt(value):
    return f"{value:.12g}"


def save_state():
    state = {
        "version": VERSION,
        "balance": balance,
        "realized_net": realized_net,
        "positions": positions,
        "trades": trades,
        "initial_balance": INITIAL_BALANCE
    }

    temp = STATE_FILE + ".tmp"

    with open(temp, "w") as file:
        json.dump(state, file, indent=2)

    os.replace(temp, STATE_FILE)


def load_state():
    global balance, realized_net, positions, trades

    if not os.path.exists(STATE_FILE):
        logging.info("ISTORIC NOU | SOLD: %.2f USD", INITIAL_BALANCE)
        return

    with open(STATE_FILE, "r") as file:
        state = json.load(file)

    balance = float(state["balance"])
    positions = state.get("positions", {})
    trades = state.get("trades", [])

    # Compatibilitate cu pozitiile salvate in V21
    for position in positions.values():
        position.setdefault("contract_size", 1.0)

    # Profit realizat = numai tranzactii inchise
    realized_net = sum(
        float(trade.get("net", 0))
        for trade in trades
    )

    logging.info("ISTORIC RESTAURAT")
    logging.info("SOLD: %.6f USD", balance)
    logging.info("POZITII: %s", len(positions))
    logging.info("TRANZACTII: %s", len(trades))


def ema(values, period):
    if len(values) < period:
        raise ValueError("DATE INSUFICIENTE EMA")

    multiplier = 2 / (period + 1)
    result = mean(values[:period])

    for value in values[period:]:
        result = (value - result) * multiplier + result

    return result


def calculate_rsi(values, period=14):
    if len(values) < period + 1:
        raise ValueError("DATE INSUFICIENTE RSI")

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(change, 0) for change in changes]
    losses = [max(-change, 0) for change in changes]

    avg_gain = mean(gains[:period])
    avg_loss = mean(losses[:period])

    # RSI Wilder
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

    return 100 - (100 / (1 + rs))


def valid_number(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def get_quote(exchange, symbol):
    ticker = exchange.fetch_ticker(symbol)

    bid = ticker.get("bid")
    ask = ticker.get("ask")

    if not valid_number(bid) or not valid_number(ask):
        return None

    bid = float(bid)
    ask = float(ask)

    if bid <= 0 or ask <= 0 or ask < bid:
        return None

    mid = (bid + ask) / 2

    if mid <= 0:
        return None

    spread = (ask - bid) / mid

    return {
        "bid": bid,
        "ask": ask,
        "spread": spread
    }


def get_signal(exchange, symbol):
    candles = exchange.fetch_ohlcv(
        symbol,
        timeframe=TIMEFRAME,
        limit=CANDLE_LIMIT
    )

    if not candles or len(candles) < 30:
        return None

    # Ultima lumanare este inca in formare
    closed = candles[:-1]

    if len(closed) < 30:
        return None

    # Verificare vechime date
    last_closed_timestamp = closed[-1][0]
    age = time.time() * 1000 - last_closed_timestamp

    if age > 15 * 60 * 1000:
        return {
            "signal": "WAIT",
            "reason": "DATE OHLCV PREA VECHI"
        }

    closes = [float(c[4]) for c in closed]
    volumes = [float(c[5]) for c in closed]

    if not all(valid_number(x) and x > 0 for x in closes):
        return {
            "signal": "WAIT",
            "reason": "PRETURI INVALIDe"
        }

    if not all(valid_number(x) and x >= 0 for x in volumes):
        return {
            "signal": "WAIT",
            "reason": "VOLUM INVALID"
        }

    fast = ema(closes, 9)
    slow = ema(closes, 21)

    rsi = calculate_rsi(closes, RSI_PERIOD)

    # Ultima lumanare inchisa comparata cu cele
    # 20 de lumanari inchise anterioare
    avg_volume = mean(volumes[-21:-1])
    current_volume = volumes[-1]

    if avg_volume <= 0:
        return {
            "signal": "WAIT",
            "reason": "VOLUM MEDIU ZERO",
            "rsi": rsi,
            "fast": fast,
            "slow": slow,
            "volume": None
        }

    volume_ratio = current_volume / avg_volume

    signal = "WAIT"
    reason = "CONDITII NEINDEPLINITE"

    if fast > slow and 50 <= rsi <= 68:
        if volume_ratio >= MIN_VOLUME_RATIO:
            signal = "BUY"
            reason = "EMA BULLISH + RSI + VOLUM"
        else:
            reason = "VOLUM PREA MIC BUY"

    elif fast < slow and rsi >= 45:
        if volume_ratio >= MIN_VOLUME_RATIO:
            signal = "SELL"
            reason = "EMA BEARISH + RSI + VOLUM"
        else:
            reason = "VOLUM PREA MIC SELL"

    elif fast > slow:
        reason = "EMA BULLISH DAR RSI INVALID"

    elif fast < slow:
        reason = "EMA BEARISH DAR RSI SUB 45"

    return {
        "signal": signal,
        "rsi": rsi,
        "volume": volume_ratio,
        "fast": fast,
        "slow": slow,
        "reason": reason
    }


def get_exit_price(position, quote):
    if position["side"] == "BUY":
        return quote["bid"]

    return quote["ask"]


def calculate_gross(position, price):
    contract_size = float(position.get("contract_size", 1.0))

    if position["side"] == "BUY":
        return (
            (price - position["entry"])
            * position["quantity"]
            * contract_size
        )

    return (
        (position["entry"] - price)
        * position["quantity"]
        * contract_size
    )


def calculate_unrealized(position, price):
    gross = calculate_gross(position, price)

    exit_fee = (
        price
        * position["quantity"]
        * position.get("contract_size", 1.0)
        * FEE_RATE
    )

    # Comisionul de intrare este deja scazut din sold
    return gross - exit_fee


def market_minimum_ok(exchange, symbol, quantity, notional):
    market = exchange.market(symbol)

    limits = market.get("limits") or {}
    amount_limits = limits.get("amount") or {}
    cost_limits = limits.get("cost") or {}

    minimum_amount = amount_limits.get("min")
    minimum_cost = cost_limits.get("min")

    if minimum_amount is not None:
        if quantity < minimum_amount:
            logging.info(
                "RESPINS %s | SUB MINIM CANTITATE: %s",
                symbol, minimum_amount
            )
            return False

    if minimum_cost is not None:
        if notional < minimum_cost:
            logging.info(
                "RESPINS %s | SUB MINIM VALOARE: %s",
                symbol, minimum_cost
            )
            return False

    return True


def open_position(exchange, symbol, side, quote):
    global balance

    if len(positions) >= MAX_POSITIONS:
        logging.info("RESPINS %s | LIMITA POZITII", symbol)
        return

    if symbol in positions:
        return

    if quote["spread"] > MAX_SPREAD:
        logging.info(
            "RESPINS %s | SPREAD PREA MARE %.3f%%",
            symbol, quote["spread"] * 100
        )
        return

    price = quote["ask"] if side == "BUY" else quote["bid"]

    if price <= 0 or balance <= 0:
        return

    market = exchange.market(symbol)

    if market.get("inverse"):
        logging.info(
            "RESPINS %s | CONTRACT INVERSE NESUPORTAT",
            symbol
        )
        return

    contract_size = float(market.get("contractSize") or 1.0)

    if contract_size <= 0:
        return

    notional = balance * POSITION_SIZE
    quantity = notional / (price * contract_size)

    try:
        quantity = float(
            exchange.amount_to_precision(symbol, quantity)
        )
    except Exception as error:
        logging.warning(
            "PRECIZIE CANTITATE %s | %s",
            symbol, error
        )
        return

    if quantity <= 0:
        return

    notional = quantity * price * contract_size

    if not market_minimum_ok(
        exchange, symbol, quantity, notional
    ):
        return

    entry_fee = notional * FEE_RATE

    if balance < entry_fee:
        return

    if side == "BUY":
        stop = price * (1 - STOP_LOSS)
        target = price * (1 + TAKE_PROFIT)
    else:
        stop = price * (1 + STOP_LOSS)
        target = price * (1 - TAKE_PROFIT)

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
        "opened_at": now()
    }

    logging.info(
        "DESCHIDERE VIRTUALA %s | %s | PRET %s | "
        "CANTITATE %s | VALOARE %.4f | COMISION %.6f | "
        "SL %s | TP %s",
        side,
        symbol,
        fmt(price),
        fmt(quantity),
        notional,
        entry_fee,
        fmt(stop),
        fmt(target)
    )

    save_state()


def close_position(symbol, price, reason):
    global balance, realized_net

    position = positions[symbol]

    gross = calculate_gross(position, price)

    exit_fee = (
        price
        * position["quantity"]
        * position.get("contract_size", 1.0)
        * FEE_RATE
    )

    entry_fee = position["entry_fee"]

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
        "reason": reason,
        "opened_at": position["opened_at"],
        "closed_at": now()
    })

    logging.info(
        "INCHIDERE %s | %s | BRUT %+.6f | "
        "COMISIOANE %.6f | NET %+.6f | %s",
        symbol,
        position["side"],
        gross,
        entry_fee + exit_fee,
        net,
        reason
    )

    del positions[symbol]

    save_state()


def manage_positions(exchange):
    for symbol in list(positions.keys()):
        position = positions[symbol]

        try:
            quote = get_quote(exchange, symbol)

            if not quote:
                continue

            price = get_exit_price(position, quote)

            if position["side"] == "BUY":
                if price <= position["stop"]:
                    close_position(symbol, price, "STOP LOSS")

                elif price >= position["target"]:
                    close_position(symbol, price, "TAKE PROFIT")

            else:
                if price >= position["stop"]:
                    close_position(symbol, price, "STOP LOSS")

                elif price <= position["target"]:
                    close_position(symbol, price, "TAKE PROFIT")

        except Exception as error:
            logging.warning(
                "EROARE POZITIE %s | %s",
                symbol, error
            )


def report(exchange):
    unrealized = 0.0

    for symbol, position in positions.items():
        try:
            quote = get_quote(exchange, symbol)

            if quote:
                price = get_exit_price(position, quote)
                unrealized += calculate_unrealized(
                    position, price
                )

        except Exception as error:
            logging.warning(
                "EROARE RAPORT %s | %s",
                symbol, error
            )

    equity = balance + unrealized
    total_profit = equity - INITIAL_BALANCE

    wins = sum(1 for trade in trades if trade["net"] > 0)
    losses = sum(1 for trade in trades if trade["net"] < 0)

    win_rate = (
        wins / len(trades) * 100
        if trades else 0
    )

    logging.info("========== RAPORT V22 ==========")
    logging.info("SOLD DISPONIBIL: %.6f USD", balance)
    logging.info("PROFIT REALIZAT NET: %+.6f USD", realized_net)
    logging.info("PROFIT NEREALIZAT NET: %+.6f USD", unrealized)
    logging.info("EQUITY VIRTUALA: %.6f USD", equity)
    logging.info("PROFIT TOTAL NET: %+.6f USD", total_profit)
    logging.info("POZITII DESCHISE: %s", len(positions))
    logging.info("TRANZACTII INCHISE: %s", len(trades))
    logging.info("CASTIGATOARE: %s", wins)
    logging.info("PIERZATOARE: %s", losses)
    logging.info("RATA CASTIG: %.2f%%", win_rate)
    logging.info("ORDINE REALE: 0")

    save_state()


def main():
    logging.info(
        "========== MEME HUNTER AI %s ==========",
        VERSION
    )

    logging.info("KRAKEN FUTURES | SMART PAPER TRADING")
    logging.info("ORDINE REALE: DEZACTIVATE")
    logging.info("SCANARE: %s SECUNDE", SCAN_INTERVAL)

    key = os.getenv("KRAKEN_API_KEY")
    secret = os.getenv("KRAKEN_API_SECRET")

    if not key or not secret:
        logging.error("LIPSESC CHEILE API")
        return

    exchange = ccxt.krakenfutures({
        "apiKey": key,
        "secret": secret,
        "enableRateLimit": True,
        "timeout": 20000
    })

    try:
        exchange.load_markets()
        load_state()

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

        logging.info("CONTRACTE MEME: %s", len(instruments))

        last_scan = 0
        last_report = 0

        while True:
            current_time = time.monotonic()

            manage_positions(exchange)

            if current_time - last_scan >= SCAN_INTERVAL:
                logging.info(
                    "========== SCANARE V22 =========="
                )

                for item in instruments:
                    market = market_by_id.get(item.get("symbol"))

                    if not market:
                        logging.info(
                            "RESPINS %s | PIATA NU ESTE IN CCXT",
                            item.get("symbol")
                        )
                        continue

                    symbol = market["symbol"]

                    try:
                        data = get_signal(exchange, symbol)

                        if not data:
                            logging.info(
                                "%s | DATE INSUFICIENTE",
                                symbol
                            )
                            continue

                        if "rsi" not in data:
                            logging.info(
                                "ANALIZA %s | WAIT | %s",
                                symbol,
                                data["reason"]
                            )
                            continue

                        volume = data.get("volume")

                        volume_text = (
                            f"{volume:.2f}x"
                            if volume is not None
                            else "N/A"
                        )

                        logging.info(
                            "ANALIZA %s | %s | RSI %.2f | "
                            "EMA9 %s | EMA21 %s | VOLUM %s | %s",
                            symbol,
                            data["signal"],
                            data["rsi"],
                            fmt(data["fast"]),
                            fmt(data["slow"]),
                            volume_text,
                            data["reason"]
                        )

                        quote = get_quote(exchange, symbol)

                        if not quote:
                            logging.info(
                                "RESPINS %s | BID/ASK INVALID",
                                symbol
                            )
                            continue

                        logging.info(
                            "PIATA %s | BID %s | ASK %s | SPREAD %.3f%%",
                            symbol,
                            fmt(quote["bid"]),
                            fmt(quote["ask"]),
                            quote["spread"] * 100
                        )

                        signal = data["signal"]

                        if signal not in ("BUY", "SELL"):
                            continue

                        if symbol in positions:
                            if signal != positions[symbol]["side"]:
                                price = get_exit_price(
                                    positions[symbol], quote
                                )

                                close_position(
                                    symbol,
                                    price,
                                    "SEMNAL INVERS"
                                )
                            else:
                                logging.info(
                                    "%s | POZITIE EXISTENTA",
                                    symbol
                                )
                        else:
                            open_position(
                                exchange,
                                symbol,
                                signal,
                                quote
                            )

                    except Exception as error:
                        logging.warning(
                            "EROARE ANALIZA %s | %s: %s",
                            symbol,
                            type(error).__name__,
                            error
                        )

                last_scan = time.monotonic()

            if time.monotonic() - last_report >= SCAN_INTERVAL:
                report(exchange)
                last_report = time.monotonic()

            time.sleep(MANAGE_INTERVAL)

    except Exception as error:
        logging.error(
            "EROARE GENERALA: %s: %s",
            type(error).__name__,
            error
        )


if __name__ == "__main__":
    main()
