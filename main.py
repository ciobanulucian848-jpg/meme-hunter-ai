
import time
import logging
import ccxt
import pandas as pd

from config import (
    SYMBOL, TIMEFRAME, START_BALANCE,
    TRADE_AMOUNT, STOP_LOSS, TAKE_PROFIT
)
from strategy import generate_signal

# CONFIGURARE
SCAN_INTERVAL = 10
FEE_RATE = 0.0026  # comision estimativ 0.26% / ordin

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

exchange = ccxt.kraken({"enableRateLimit": True})

balance = float(START_BALANCE)
position = None
last_candle = None

total_trades = 0
winning_trades = 0
losing_trades = 0
total_profit = 0.0

logging.info("MEME HUNTER AI V2 PORNIT")
logging.info("MOD: SIMULARE")
logging.info(f"SOLD INITIAL: {balance:.2f} EUR")


def run_bot():
    global balance, position, last_candle
    global total_trades, winning_trades
    global losing_trades, total_profit

    candles = exchange.fetch_ohlcv(
        SYMBOL, timeframe=TIMEFRAME, limit=100
    )

    data = pd.DataFrame(
        candles,
        columns=["time", "open", "high", "low", "close", "volume"]
    )

    # Doar lumânări închise
    data = data.iloc[:-1].copy()

    if len(data) < 30:
        return

    candle_time = data.iloc[-1]["time"]

    if candle_time == last_candle:
        return

    last_candle = candle_time

    price = float(data.iloc[-1]["close"])
    signal = generate_signal(data)

    logging.info(
        f"BTC/USD: {price:.2f} | SIGNAL: {signal}"
    )

    # INTRARE
    if position is None and signal == "BUY":

        if balance >= TRADE_AMOUNT:

            quantity = TRADE_AMOUNT / price
            entry_fee = TRADE_AMOUNT * FEE_RATE

            if balance < TRADE_AMOUNT + entry_fee:
                return

            balance -= TRADE_AMOUNT + entry_fee

            position = {
                "price": price,
                "quantity": quantity,
                "fee": entry_fee
            }

            logging.info(
                f"BUY SIMULAT | PRET: {price:.2f}"
            )

    # IEȘIRE
    elif position is not None:

        entry = position["price"]

        stop = entry * (1 - STOP_LOSS / 100)
        target = entry * (1 + TAKE_PROFIT / 100)

        if (
            price <= stop
            or price >= target
            or signal == "SELL"
        ):

            value = position["quantity"] * price
            exit_fee = value * FEE_RATE

            net_profit = (
                value - TRADE_AMOUNT
                - position["fee"] - exit_fee
            )

            balance += value - exit_fee

            total_trades += 1
            total_profit += net_profit

            if net_profit > 0:
                winning_trades += 1
            else:
                losing_trades += 1

            logging.info(
                f"SELL SIMULAT | PROFIT NET: {net_profit:.4f} EUR"
            )

            logging.info(
                f"SOLD: {balance:.2f} EUR | "
                f"TRADES: {total_trades} | "
                f"WIN: {winning_trades} | "
                f"LOSS: {losing_trades} | "
                f"TOTAL P/L: {total_profit:.4f} EUR"
            )

            position = None


while True:
    try:
        run_bot()
        time.sleep(SCAN_INTERVAL)

    except Exception as error:
        logging.error(f"EROARE: {error}")
        time.sleep(30)
