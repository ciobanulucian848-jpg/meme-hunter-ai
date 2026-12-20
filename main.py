
import time
import logging
import ccxt
import pandas as pd

# MEME HUNTER AI V9
# SIMULARE - FARA ORDINE REALE

START_BALANCE = 20.0
LEVERAGE = 10
MAX_POSITIONS = 5
MARGIN_PERCENT = 0.10
STOP_LOSS = 0.015
TAKE_PROFIT = 0.03
FEE_RATE = 0.0006

SYMBOLS = [
    "BTC/EUR",
    "ETH/EUR",
    "SOL/EUR",
    "XRP/EUR",
    "DOGE/EUR"
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

exchange = ccxt.kraken({
    "enableRateLimit": True,
    "timeout": 20000
})

balance = START_BALANCE
positions = {}


def get_signal(symbol):
    candles = exchange.fetch_ohlcv(
        symbol, "1m", limit=60
    )

    df = pd.DataFrame(
        candles,
        columns=[
            "time", "open", "high",
            "low", "close", "volume"
        ]
    )

    df["ema9"] = df["close"].ewm(
        span=9, adjust=False
    ).mean()

    df["ema21"] = df["close"].ewm(
        span=21, adjust=False
    ).mean()

    delta = df["close"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / 14, adjust=False
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / 14, adjust=False
    ).mean()

    rs = avg_gain / avg_loss.replace(0, 0.000001)
    df["rsi"] = 100 - (100 / (1 + rs))

    previous = df.iloc[-2]
    current = df.iloc[-1]

    if (
        previous["ema9"] <= previous["ema21"]
        and current["ema9"] > current["ema21"]
        and 50 <= current["rsi"] <= 68
    ):
        return "LONG", float(current["close"])

    if (
        previous["ema9"] >= previous["ema21"]
        and current["ema9"] < current["ema21"]
    ):
        return "SHORT", float(current["close"])

    return "WAIT", float(current["close"])


def close_position(symbol, price, reason):
    global balance

    pos = positions[symbol]

    if pos["side"] == "LONG":
        pnl = (
            (price - pos["entry"]) / pos["entry"]
        ) * pos["notional"]
    else:
        pnl = (
            (pos["entry"] - price) / pos["entry"]
        ) * pos["notional"]

    exit_fee = pos["notional"] * FEE_RATE
    net_pnl = pnl - pos["entry_fee"] - exit_fee

    balance += pos["margin"] + pnl - exit_fee

    logging.info(
        f"INCHIDERE {symbol} | {reason} | "
        f"PROFIT NET: {net_pnl:.4f} EUR"
    )

    del positions[symbol]


def open_position(symbol, side, price):
    global balance

    if symbol in positions:
        return

    if len(positions) >= MAX_POSITIONS:
        return

    margin = balance * MARGIN_PERCENT
    notional = margin * LEVERAGE
    entry_fee = notional * FEE_RATE

    if balance < margin + entry_fee or margin <= 0:
        return

    balance -= margin + entry_fee

    positions[symbol] = {
        "side": side,
        "entry": price,
        "margin": margin,
        "notional": notional,
        "entry_fee": entry_fee
    }

    logging.info(
        f"DESCHIDERE {side} {symbol} | "
        f"PRET: {price} | MARJA: {margin:.2f} EUR | "
        f"EXPUNERE: {notional:.2f} EUR"
    )


def check_position(symbol, price, signal):
    pos = positions[symbol]

    if pos["side"] == "LONG":
        change = (price - pos["entry"]) / pos["entry"]
    else:
        change = (pos["entry"] - price) / pos["entry"]

    if change <= -STOP_LOSS:
        close_position(symbol, price, "STOP LOSS")

    elif change >= TAKE_PROFIT:
        close_position(symbol, price, "TAKE PROFIT")

    elif (
        (pos["side"] == "LONG" and signal == "SHORT")
        or (pos["side"] == "SHORT" and signal == "LONG")
    ):
        close_position(symbol, price, "SEMNAL INVERS")


def main():
    logging.info("========== MEME HUNTER AI V9 ==========")
    logging.info("MOD: SIMULARE FUTURES")
    logging.info("SOLD INITIAL: 20 EUR")
    logging.info("LEVIER SIMULAT: 10x")
    logging.info("MAXIM 5 POZITII")
    logging.info("ORDINE REALE: DEZACTIVATE")

    exchange.load_markets()

    while True:
        for symbol in SYMBOLS:
            try:
                signal, price = get_signal(symbol)

                if symbol in positions:
                    check_position(symbol, price, signal)

                elif signal in ("LONG", "SHORT"):
                    open_position(symbol, signal, price)

                logging.info(
                    f"{symbol} | PRET: {price} | "
                    f"SEMNAL: {signal}"
                )

            except Exception as error:
                logging.error(
                    f"{symbol} | {type(error).__name__}: {error}"
                )

        unrealized = 0.0

        for symbol, pos in positions.items():
            try:
                price = exchange.fetch_ticker(symbol)["last"]

                if pos["side"] == "LONG":
                    change = (price - pos["entry"]) / pos["entry"]
                else:
                    change = (pos["entry"] - price) / pos["entry"]

                unrealized += change * pos["notional"]

            except Exception:
                pass

        logging.info(
            f"RAPORT | SOLD: {balance:.2f} EUR | "
            f"POZITII: {len(positions)} | "
            f"PNL NEREALIZAT: {unrealized:.4f} EUR"
        )

        time.sleep(60)


if __name__ == "__main__":
    main()
