
import time
import logging
import ccxt
import pandas as pd

from config import (
    SYMBOLS, TIMEFRAME, START_BALANCE,
    TRADE_AMOUNT, STOP_LOSS, TAKE_PROFIT
)
from strategy import generate_signal

SCAN_INTERVAL = 10
FEE_RATE = 0.0026

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

exchange = ccxt.kraken({"enableRateLimit": True})

balance = float(START_BALANCE)
positions = {}
last_candles = {}

total_trades = 0
wins = 0
losses = 0
total_profit = 0.0

logging.info("MEME HUNTER AI V3 PORNIT")
logging.info("MOD: SIMULARE MULTI-COIN")
logging.info(f"MONede: {SYMBOLS}")
logging.info(f"SOLD INITIAL: {balance:.2f} EUR")


def run_symbol(symbol):
    global balance, total_trades, wins, losses, total_profit

    candles = exchange.fetch_ohlcv(
        symbol, timeframe=TIMEFRAME, limit=100
    )

    data = pd.DataFrame(
        candles,
        columns=["time", "open", "high", "low", "close", "volume"]
    )

    data = data.iloc[:-1].copy()

    if len(data) < 30:
        return

    candle_time = data.iloc[-1]["time"]

    if last_candles.get(symbol) == candle_time:
        return

    last_candles[symbol] = candle_time

    price = float(data.iloc[-1]["close"])
    signal = generate_signal(data)

    logging.info(
        f"{symbol} | PRICE: {price:.6f} | SIGNAL: {signal}"
    )

    position = positions.get(symbol)

    # BUY
    if position is None and signal == "BUY":

        entry_fee = TRADE_AMOUNT * FEE_RATE
        required = TRADE_AMOUNT + entry_fee

        if balance < required:
            logging.info(f"{symbol} | SOLD INSUFICIENT")
            return

        quantity = TRADE_AMOUNT / price

        balance -= required

        positions[symbol] = {
            "entry": price,
            "quantity": quantity,
            "entry_fee": entry_fee
        }

        logging.info(
            f"BUY SIMULAT | {symbol} | PRICE: {price:.6f}"
        )

    # SELL / STOP LOSS / TAKE PROFIT
    elif position is not None:

        entry = position["entry"]

        stop = entry * (1 - STOP_LOSS / 100)
        target = entry * (1 + TAKE_PROFIT / 100)

        reason = None

        if price <= stop:
            reason = "STOP LOSS"
        elif price >= target:
            reason = "TAKE PROFIT"
        elif signal == "SELL":
            reason = "SELL SIGNAL"

        if reason:

            value = position["quantity"] * price
            exit_fee = value * FEE_RATE

            net_profit = (
                value
                - TRADE_AMOUNT
                - position["entry_fee"]
                - exit_fee
            )

            balance += value - exit_fee

            total_trades += 1
            total_profit += net_profit

            if net_profit > 0:
                wins += 1
            else:
                losses += 1

            del positions[symbol]

            logging.info(
                f"SELL SIMULAT | {symbol} | {reason} | "
                f"PROFIT NET: {net_profit:.4f} EUR"
            )

            logging.info(
                f"SOLD: {balance:.2f} EUR | "
                f"TRADES: {total_trades} | "
                f"WIN: {wins} | LOSS: {losses} | "
                f"TOTAL P/L: {total_profit:.4f} EUR"
            )


while True:
    for symbol in SYMBOLS:
        try:
            run_symbol(symbol)
        except Exception as error:
            logging.error(f"{symbol} | EROARE: {error}")

    time.sleep(SCAN_INTERVAL)
