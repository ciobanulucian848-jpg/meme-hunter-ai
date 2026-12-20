
import time
import logging
import csv
import os
import ccxt
import pandas as pd

from datetime import datetime, timezone
from config import (
    SYMBOLS, TIMEFRAME, START_BALANCE,
    TRADE_AMOUNT, STOP_LOSS, TAKE_PROFIT
)
from strategy import generate_signal

SCAN_INTERVAL = 5
FEE_RATE = 0.0026
LOG_FILE = "trades.csv"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

exchange = ccxt.kraken({
    "enableRateLimit": True
})

balance = float(START_BALANCE)
positions = {}
last_candles = {}

total_trades = 0
wins = 0
losses = 0
total_profit = 0.0


def prepare_csv():
    if not os.path.exists(LOG_FILE):
        with open(LOG_FILE, "w", newline="") as file:
            writer = csv.writer(file)
            writer.writerow([
                "time", "symbol", "entry", "exit",
                "reason", "net_profit"
            ])


def save_trade(symbol, entry, price, reason, profit):
    with open(LOG_FILE, "a", newline="") as file:
        writer = csv.writer(file)
        writer.writerow([
            datetime.now(timezone.utc).isoformat(),
            symbol, entry, price, reason, round(profit, 6)
        ])


def get_price(symbol):
    ticker = exchange.fetch_ticker(symbol)
    return float(ticker["last"])


def close_position(symbol, price, reason):
    global balance, total_trades, wins, losses, total_profit

    position = positions[symbol]

    value = position["quantity"] * price
    exit_fee = value * FEE_RATE

    net_profit = (
        value
        - position["cost"]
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

    save_trade(
        symbol,
        position["entry"],
        price,
        reason,
        net_profit
    )

    logging.info(
        f"SELL SIMULAT | {symbol} | {reason} | "
        f"PROFIT NET: {net_profit:.4f} EUR"
    )

    del positions[symbol]

    logging.info(
        f"SOLD: {balance:.2f} EUR | "
        f"TRADES: {total_trades} | "
        f"WIN: {wins} | LOSS: {losses} | "
        f"TOTAL P/L: {total_profit:.4f} EUR"
    )


def check_position(symbol):
    if symbol not in positions:
        return

    price = get_price(symbol)
    position = positions[symbol]

    entry = position["entry"]
    stop = entry * (1 - STOP_LOSS / 100)
    target = entry * (1 + TAKE_PROFIT / 100)

    if price <= stop:
        close_position(symbol, price, "STOP LOSS")
    elif price >= target:
        close_position(symbol, price, "TAKE PROFIT")


def scan_symbol(symbol):
    global balance

    if symbol in positions:
        return

    candles = exchange.fetch_ohlcv(
        symbol,
        timeframe=TIMEFRAME,
        limit=100
    )

    data = pd.DataFrame(
        candles,
        columns=[
            "time", "open", "high",
            "low", "close", "volume"
        ]
    )

    data = data.iloc[:-1].copy()

    if len(data) < 30:
        return

    candle_time = data.iloc[-1]["time"]

    if last_candles.get(symbol) == candle_time:
        return

    last_candles[symbol] = candle_time

    signal = generate_signal(data)
    price = float(data.iloc[-1]["close"])

    logging.info(
        f"{symbol} | PRICE: {price:.6f} | SIGNAL: {signal}"
    )

    if signal != "BUY":
        return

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
        "cost": TRADE_AMOUNT,
        "entry_fee": entry_fee
    }

    logging.info(
        f"BUY SIMULAT | {symbol} | PRICE: {price:.6f}"
    )


prepare_csv()

logging.info("MEME HUNTER AI V4 PORNIT")
logging.info("MOD: SIMULARE MULTI-COIN")
logging.info(f"MONede: {SYMBOLS}")
logging.info(f"SOLD INITIAL: {balance:.2f} EUR")

while True:
    for symbol in SYMBOLS:
        try:
            check_position(symbol)
            scan_symbol(symbol)
        except Exception as error:
            logging.error(f"{symbol} | EROARE: {error}")

    time.sleep(SCAN_INTERVAL)
