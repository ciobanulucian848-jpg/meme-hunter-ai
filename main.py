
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

balance = INITIAL_BALANCE
positions = {}
closed_trades = 0
total_profit = 0.0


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

    if len(closes) < 30:
        return None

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


def close_position(symbol, price, reason):
    global balance, closed_trades, total_profit

    position = positions[symbol]

    if position["side"] == "BUY":
        pnl = (price - position["entry"]) * position["quantity"]
    else:
        pnl = (position["entry"] - price) * position["quantity"]

    balance += pnl
    total_profit += pnl
    closed_trades += 1

    logging.info(
        "INCHIDERE %s | %s | PRET %.8f | REZULTAT %+.4f USD | %s",
        symbol,
        position["side"],
        price,
        pnl,
        reason
    )

    del positions[symbol]


def manage_positions(exchange):
    for symbol in list(positions.keys()):
        position = positions[symbol]

        try:
            ticker = exchange.fetch_ticker(symbol)
            price = ticker.get("last")

            if not price:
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
    global balance

    if len(positions) >= MAX_POSITIONS:
        return

    if symbol in positions or balance <= 0:
        return

    notional = balance * POSITION_SIZE

    if price <= 0:
        return

    quantity = notional / price

    if side == "BUY":
        stop = price * (1 - STOP_LOSS)
        target = price * (1 + TAKE_PROFIT)
    else:
        stop = price * (1 + STOP_LOSS)
        target = price * (1 - TAKE_PROFIT)

    positions[symbol] = {
        "side": side,
        "entry": price,
        "quantity": quantity,
        "stop": stop,
        "target": target
    }

    logging.info(
        "DESCHIDERE VIRTUALA %s | %s | INTRARE %.8f | SL %.8f | TP %.8f",
        side,
        symbol,
        price,
        stop,
        target
    )


def main():
    logging.info("========== MEME HUNTER AI V17 ==========")
    logging.info("KRAKEN FUTURES | SIMULARE")
    logging.info("ORDINE REALE: DEZACTIVATE")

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
        logging.info("SOLD VIRTUAL INITIAL: %.2f USD", balance)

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

                        if not price:
                            continue

                        if symbol in positions:
                            old_side = positions[symbol]["side"]

                            if signal != old_side:
                                close_position(
                                    symbol,
                                    price,
                                    "SEMNAL INVERS"
                                )
                        else:
                            open_position(symbol, signal, price)

                except Exception as error:
                    logging.warning("%s | %s", symbol, error)

            logging.info("========== RAPORT VIRTUAL ==========")
            logging.info("SOLD VIRTUAL: %.4f USD", balance)
            logging.info("PROFIT REALIZAT: %+.4f USD", total_profit)
            logging.info("TRANZACTII INCHISE: %s", closed_trades)
            logging.info("POZITII DESCHISE: %s", len(positions))
            logging.info("ORDINE REALE: 0")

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
