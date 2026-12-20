import time
import logging
import ccxt
import pandas as pd

from config import (
    SYMBOL, TIMEFRAME, START_BALANCE,
    TRADE_AMOUNT, STOP_LOSS, TAKE_PROFIT
)
from strategy import generate_signal

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

exchange = ccxt.kraken({"enableRateLimit": True})

balance = START_BALANCE
position = None
last_candle = None

logging.info("MEME HUNTER AI PORNIT")
logging.info("MOD: SIMULARE")
logging.info(f"SOLD VIRTUAL: {balance} EUR")


def run_bot():
    global balance, position, last_candle

    candles = exchange.fetch_ohlcv(
        SYMBOL, timeframe=TIMEFRAME, limit=100
    )

    data = pd.DataFrame(
        candles,
        columns=["time", "open", "high", "low", "close", "volume"]
    )

    # Folosim doar lumânările închise
    data = data.iloc[:-1].copy()

    if len(data) < 30:
        return

    candle_time = data.iloc[-1]["time"]

    if candle_time == last_candle:
        return

    last_candle = candle_time

    price = float(data.iloc[-1]["close"])
    signal = generate_signal(data)

    logging.info(f"BTC/USD: {price} | Semnal: {signal}")

    if position is None and signal == "BUY":
        if balance >= TRADE_AMOUNT:
            quantity = TRADE_AMOUNT / price
            balance -= TRADE_AMOUNT
            position = {
                "price": price,
                "quantity": quantity
            }
            logging.info("SIMULARE: CUMPARARE")

    elif position is not None:
        entry = position["price"]

        stop = entry * (1 - STOP_LOSS / 100)
        target = entry * (1 + TAKE_PROFIT / 100)

        if price <= stop or price >= target or signal == "SELL":
            value = position["quantity"] * price
            profit = value - TRADE_AMOUNT
            balance += value
            position = None

            logging.info(f"POZITIE INCHISA | Profit: {profit:.4f} EUR")
            logging.info(f"SOLD: {balance:.2f} EUR")


while True:
    try:
        run_bot()
        time.sleep(30)
    except Exception as error:
        logging.error(f"Eroare: {error}")
        time.sleep(60)
