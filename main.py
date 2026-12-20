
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

def scan(exchange, instruments):
    opportunities = []

    for item in instruments:
        market_id = item.get("symbol")

        market = next(
            (
                m for m in exchange.markets.values()
                if m.get("id") == market_id
            ),
            None
        )

        if not market:
            continue

        symbol = market["symbol"]

        try:
            candles = exchange.fetch_ohlcv(
                symbol,
                timeframe="5m",
                limit=100
            )

            if not candles or len(candles) < 30:
                continue

            closes = [c[4] for c in candles[:-1]]
            volumes = [c[5] for c in candles[:-1]]

            price = closes[-1]
            ema9 = ema(closes[-30:], 9)
            ema21 = ema(closes[-30:], 21)
            rsi = calculate_rsi(closes)

            current_volume = volumes[-1]
            average_volume = mean(volumes[-21:-1])

            volume_ratio = (
                current_volume / average_volume
                if average_volume > 0 else 0
            )

            signal = "WAIT"

            if (
                ema9 > ema21
                and 50 <= rsi <= 68
                and volume_ratio >= 0.8
            ):
                signal = "BUY"

            elif ema9 < ema21 and rsi >= 45:
                signal = "SELL"

            opportunities.append({
                "symbol": symbol,
                "price": price,
                "rsi": rsi,
                "volume": volume_ratio,
                "signal": signal
            })

        except Exception as error:
            logging.warning("%s | %s", symbol, error)

    opportunities.sort(
        key=lambda x: x["volume"],
        reverse=True
    )

    logging.info("========== REZULTATE SCANARE ==========")

    for item in opportunities[:5]:
        logging.info(
            "%s | %s | PRET %.8f | RSI %.2f | VOLUM %.2fx",
            item["signal"],
            item["symbol"],
            item["price"],
            item["rsi"],
            item["volume"]
        )

    logging.info("CONTRACTE ANALIZATE: %s", len(opportunities))
    logging.info("ORDINE REALE: 0")

def main():
    logging.info("========== MEME HUNTER AI V16 ==========")
    logging.info("KRAKEN FUTURES | READ ONLY")
    logging.info("SCANARE CONTINUA | INTERVAL 60 SECUNDE")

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

        while True:
            start = time.time()

            try:
                scan(exchange, instruments)
            except Exception as error:
                logging.error("EROARE SCANARE: %s", error)

            elapsed = time.time() - start
            wait = max(1, SCAN_INTERVAL - int(elapsed))

            logging.info("URMATOAREA SCANARE IN %s SECUNDE", wait)
            time.sleep(wait)

    except Exception as error:
        logging.error("EROARE GENERALA: %s", error)

if __name__ == "__main__":
    main()
