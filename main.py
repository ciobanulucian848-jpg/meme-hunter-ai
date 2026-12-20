
import os
import time
import logging
import ccxt
from statistics import mean

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

SCAN_INTERVAL = 60
INITIAL_BALANCE = 20.0
MAX_POSITIONS = 3
POSITION_SIZE = 0.10
STOP_LOSS = 0.015
TAKE_PROFIT = 0.03

# Comision estimativ, nu tariful confirmat al contului Kraken
FEE_RATE = 0.0005

balance = INITIAL_BALANCE
positions = {}
realized_net = 0.0
closed_trades = 0


def fmt(value):
    return f"{value:.12g}"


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

    if fast > slow and 50 <= rsi <= 68 and volume_ratio >= 0.8:
        signal = "BUY"
    elif fast < slow and rsi >= 45:
        signal = "SELL"

    return {
        "signal": signal,
        "rsi": rsi,
        "volume": volume_ratio
    }


def unrealized_pnl(position, price):
    if position["side"] == "BUY":
        gross = (price - position["entry"]) * position["quantity"]
    else:
        gross = (position["entry"] - price) * position["quantity"]

    exit_fee = price * position["quantity"] * FEE_RATE

    return gross - exit_fee


def close_position(symbol, price, reason):
    global balance, realized_net, closed_trades

    position = positions[symbol]

    if position["side"] == "BUY":
        gross = (price - position["entry"]) * position["quantity"]
    else:
        gross = (position["entry"] - price) * position["quantity"]

    exit_fee = price * position["quantity"] * FEE_RATE
    net = gross - exit_fee

    balance += net
    realized_net += net
    closed_trades += 1

    logging.info(
        "INCHIDERE %s | %s | PRET %s | PROFIT NET %+.6f USD | %s",
        symbol,
        position["side"],
        fmt(price),
        net,
        reason
    )

    del positions[symbol]


def manage_positions(exchange):
    for symbol in list(positions.keys()):
        position = positions[symbol]

        try:
            ticker = exchange.fetch_ticker(symbol)
            price = ticker.get("last")

            if not price or price <= 0:
                continue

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


def open_position(symbol, side, price):
    global balance, realized_net

    if len(positions) >= MAX_POSITIONS:
        return

    if symbol in positions or price <= 0:
        return

    equity = get_equity()
    notional = equity * POSITION_SIZE

    if notional <= 0:
        return

    quantity = notional / price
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
    realized_net -= entry_fee

    positions[symbol] = {
        "side": side,
        "entry": price,
        "quantity": quantity,
        "notional": notional,
        "entry_fee": entry_fee,
        "stop": stop,
        "target": target
    }

    logging.info(
        "DESCHIDERE VIRTUALA %s | %s | INTRARE %s | SL %s | TP %s | TAXA %.6f",
        side,
        symbol,
        fmt(price),
        fmt(stop),
        fmt(target),
        entry_fee
    )


def get_equity():
    equity = balance

    for position in positions.values():
        try:
            ticker = exchange.fetch_ticker(position["symbol"])
            price = ticker.get("last")

            if price and price > 0:
                equity += unrealized_pnl(position, price)
        except Exception:
            pass

    return equity


def report(exchange):
    global balance

    equity = balance
    unrealized = 0.0

    for symbol, position in positions.items():
        try:
            ticker = exchange.fetch_ticker(symbol)
            price = ticker.get("last")

            if not price or price <= 0:
                continue

            pnl = unrealized_pnl(position, price)
            unrealized += pnl

        except Exception as error:
            logging.warning("RAPORT %s: %s", symbol, error)

    equity += unrealized

    logging.info("========== RAPORT V18 ==========")
    logging.info("SOLD DISPONIBIL: %.6f USD", balance)
    logging.info("PROFIT REALIZAT NET: %+.6f USD", realized_net)
    logging.info("PROFIT NEREALIZAT NET: %+.6f USD", unrealized)
    logging.info("EQUITY VIRTUAL: %.6f USD", equity)
    logging.info("PROFIT TOTAL NET: %+.6f USD", equity - INITIAL_BALANCE)
    logging.info("TRANZACTII INCHISE: %s", closed_trades)
    logging.info("POZITII DESCHISE: %s", len(positions))
    logging.info("ORDINE REALE: 0")


def main():
    global exchange

    logging.info("========== MEME HUNTER AI V18 ==========")
    logging.info("KRAKEN FUTURES | SIMULARE")
    logging.info("COMISIOANE ESTIMATE: %.3f%% PE SENS", FEE_RATE * 100)
    logging.info("ORDINE REALE DEZACTIVATE")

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

        result = exchange.public_get_instruments()

        instruments = [
            item for item in result.get("instruments", [])
            if item.get("category") == "Meme"
            and item.get("tradeable", True)
            and not item.get("isExpired")
            and not item.get("suspended")
        ]

        logging.info("CONTRACTE MEME: %s", len(instruments))
        logging.info("SOLD INITIAL VIRTUAL: %.2f USD", balance)

        while True:
            start = time.time()

            manage_positions(exchange)

            for item in instruments:
                market = next(
                    (
                        m for m in exchange.markets.values()
                        if m.get("id") == item.get("symbol")
                    ),
                    None
                )

                if not market:
                    continue

                symbol = market["symbol"]

                try:
                    data = get_signal(exchange, symbol)

                    if not data:
                        continue

                    signal = data["signal"]

                    if signal in ("BUY", "SELL"):
                        ticker = exchange.fetch_ticker(symbol)
                        price = ticker.get("last")

                        if not price or price <= 0:
                            continue

                        if symbol in positions:
                            if signal != positions[symbol]["side"]:
                                close_position(
                                    symbol,
                                    price,
                                    "SEMNAL INVERS"
                                )
                        else:
                            open_position(symbol, signal, price)

                except Exception as error:
                    logging.warning("%s | %s", symbol, error)

            report(exchange)

            elapsed = time.time() - start
            wait = max(1, SCAN_INTERVAL - int(elapsed))

            logging.info("URMATOAREA SCANARE IN %s SECUNDE", wait)
            time.sleep(wait)

    except Exception as error:
        logging.error(
            "EROARE GENERALA: %s: %s",
            type(error).__name__,
            error
        )


if __name__ == "__main__":
    main()
