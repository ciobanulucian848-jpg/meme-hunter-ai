
import os
import json
import time
import logging
from datetime import datetime, timezone
from statistics import mean

import ccxt

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

VERSION = "V21 DIAGNOSTIC"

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
    realized_net = float(state["realized_net"])
    positions = state.get("positions", {})
    trades = state.get("trades", [])

    logging.info("ISTORIC RESTAURAT")
    logging.info("SOLD: %.6f USD", balance)
    logging.info("POZITII: %s", len(positions))
    logging.info("TRANZACTII: %s", len(trades))


def ema(values, period):
    result = values[0]
    multiplier = 2 / (period + 1)

    for value in values[1:]:
        result = (value - result) * multiplier + result

    return result


def calculate_rsi(values, period=14):
    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]

    avg_gain = mean(gains[-period:])
    avg_loss = mean(losses[-period:])

    if avg_loss == 0:
        return 100.0

    return 100 - (100 / (1 + avg_gain / avg_loss))


def get_quote(exchange, symbol):
    ticker = exchange.fetch_ticker(symbol)

    bid = ticker.get("bid")
    ask = ticker.get("ask")
    last = ticker.get("last")

    if not bid or not ask or bid <= 0 or ask <= 0:
        return None

    if ask < bid:
        return None

    mid = (bid + ask) / 2
    spread = (ask - bid) / mid

    return {
        "bid": bid,
        "ask": ask,
        "last": last,
        "spread": spread
    }


def get_signal(exchange, symbol):
    candles = exchange.fetch_ohlcv(
        symbol,
        timeframe="5m",
        limit=100
    )

    if not candles or len(candles) < 30:
        return None

    closes = [c[4] for c in candles[:-1]]
    volumes = [c[5] for c in candles[:-1]]

    fast = ema(closes[-30:], 9)
    slow = ema(closes[-30:], 21)
    rsi = calculate_rsi(closes)

    avg_volume = mean(volumes[-21:-1])

    volume_ratio = (
        volumes[-1] / avg_volume
        if avg_volume > 0 else 0
    )

    signal = "WAIT"
    reason = "CONDITII NEINDEPLINITE"

    if fast > slow and 50 <= rsi <= 68:
        if volume_ratio >= MIN_VOLUME_RATIO:
            signal = "BUY"
            reason = "EMA BULLISH + RSI VALID + VOLUM"
        else:
            reason = "VOLUM PREA MIC PENTRU BUY"

    elif fast < slow and rsi >= 45:
        if volume_ratio >= MIN_VOLUME_RATIO:
            signal = "SELL"
            reason = "EMA BEARISH + RSI VALID + VOLUM"
        else:
            reason = "VOLUM PREA MIC PENTRU SELL"

    elif fast > slow:
        reason = "EMA BULLISH DAR RSI IN AFARA INTERVALULUI"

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
    if position["side"] == "BUY":
        return (price - position["entry"]) * position["quantity"]

    return (position["entry"] - price) * position["quantity"]


def calculate_unrealized(position, price):
    gross = calculate_gross(position, price)
    exit_fee = price * position["quantity"] * FEE_RATE
    return gross - exit_fee


def market_minimum_ok(exchange, symbol, quantity):
    market = exchange.market(symbol)
    limits = market.get("limits") or {}
    amount_limits = limits.get("amount") or {}

    minimum = amount_limits.get("min")

    if minimum is not None and quantity < minimum:
        logging.info(
            "RESPINS %s | CANTITATE SUB MINIM: %s",
            symbol, minimum
        )
        return False

    if minimum is None:
        logging.info(
            "ATENTIE %s | MINIMUL CONTRACTULUI NU ESTE RAPORTAT DE CCXT",
            symbol
        )

    return True


def open_position(exchange, symbol, side, quote):
    global balance, realized_net

    if len(positions) >= MAX_POSITIONS:
        logging.info("RESPINS %s | LIMITA DE POZITII ATINSA", symbol)
        return

    if symbol in positions:
        logging.info("RESPINS %s | POZITIE DEJA DESCHISA", symbol)
        return

    if quote["spread"] > MAX_SPREAD:
        logging.info(
            "RESPINS %s | SPREAD PREA MARE: %.3f%%",
            symbol, quote["spread"] * 100
        )
        return

    price = quote["ask"] if side == "BUY" else quote["bid"]

    if price <= 0 or balance <= 0:
        logging.info("RESPINS %s | PRET SAU SOLD INVALID", symbol)
        return

    notional = balance * POSITION_SIZE
    quantity = notional / price

    if not market_minimum_ok(exchange, symbol, quantity):
        return

    entry_fee = notional * FEE_RATE

    if balance < entry_fee:
        logging.info("RESPINS %s | SOLD INSUFICIENT", symbol)
        return

    if side == "BUY":
        stop = price * (1 - STOP_LOSS)
        target = price * (1 + TAKE_PROFIT)
    else:
        stop = price * (1 + STOP_LOSS)
        target = price * (1 - TAKE_PROFIT)

    balance -= entry_fee
    realized_net -= entry_fee

    positions[symbol] = {
        "symbol": symbol,
        "side": side,
        "entry": price,
        "quantity": quantity,
        "notional": notional,
        "entry_fee": entry_fee,
        "stop": stop,
        "target": target,
        "opened_at": now()
    }

    logging.info(
        "DESCHIDERE VIRTUALA %s | %s | INTRARE %s | SL %s | TP %s",
        side, symbol, fmt(price), fmt(stop), fmt(target)
    )

    save_state()


def close_position(symbol, price, reason):
    global balance, realized_net

    position = positions[symbol]

    gross = calculate_gross(position, price)
    exit_fee = price * position["quantity"] * FEE_RATE
    entry_fee = position["entry_fee"]

    net = gross - entry_fee - exit_fee

    balance += gross - exit_fee
    realized_net += gross - exit_fee

    trades.append({
        "symbol": symbol,
        "side": position["side"],
        "entry": position["entry"],
        "exit": price,
        "gross": gross,
        "entry_fee": entry_fee,
        "exit_fee": exit_fee,
        "net": net,
        "reason": reason,
        "closed_at": now()
    })

    logging.info(
        "INCHIDERE %s | %s | PROFIT NET %+.6f USD | %s",
        symbol, position["side"], net, reason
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
            logging.warning("EROARE POZITIE %s: %s", symbol, error)


def report(exchange):
    unrealized = 0.0

    for symbol, position in positions.items():
        try:
            quote = get_quote(exchange, symbol)

            if quote:
                price = get_exit_price(position, quote)
                unrealized += calculate_unrealized(position, price)

        except Exception as error:
            logging.warning("EROARE RAPORT %s: %s", symbol, error)

    equity = balance + unrealized
    total_profit = equity - INITIAL_BALANCE

    wins = sum(1 for trade in trades if trade["net"] > 0)
    losses = sum(1 for trade in trades if trade["net"] < 0)

    win_rate = wins / len(trades) * 100 if trades else 0

    logging.info("========== RAPORT V21 ==========")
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
    logging.info("========== MEME HUNTER AI %s ==========", VERSION)
    logging.info("KRAKEN FUTURES | DIAGNOSTIC PAPER TRADING")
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

        logging.info("CONTRACTE MEME: %s", len(instruments))

        last_scan = 0
        last_report = 0

        while True:
            current_time = time.monotonic()

            manage_positions(exchange)

            if current_time - last_scan >= SCAN_INTERVAL:
                logging.info("========== SCANARE DIAGNOSTIC V21 ==========")

                for item in instruments:
                    market = next(
                        (
                            m for m in exchange.markets.values()
                            if m.get("id") == item.get("symbol")
                        ),
                        None
                    )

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

                        signal = data["signal"]

                        logging.info(
                            "ANALIZA %s | %s | RSI %.2f | EMA9 %s | EMA21 %s | VOLUM %.2fx | %s",
                            symbol,
                            signal,
                            data["rsi"],
                            fmt(data["fast"]),
                            fmt(data["slow"]),
                            data["volume"],
                            data["reason"]
                        )

                        quote = get_quote(exchange, symbol)

                        if not quote:
                            logging.info(
                                "RESPINS %s | COTATIE BID/ASK INDISPONIBILA",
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

                        if signal not in ("BUY", "SELL"):
                            continue

                        if symbol in positions:
                            if signal != positions[symbol]["side"]:
                                price = get_exit_price(
                                    positions[symbol], quote
                                )
                                close_position(
                                    symbol, price, "SEMNAL INVERS"
                                )
                            else:
                                logging.info(
                                    "%s | POZITIE EXISTENTA IN ACEEASI DIRECTIE",
                                    symbol
                                )
                        else:
                            open_position(
                                exchange, symbol, signal, quote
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
