
import time
import logging
import csv
import os
import ccxt
import pandas as pd

from datetime import datetime, timezone
from config import (
    SYMBOLS, TIMEFRAME, START_BALANCE,
    STOP_LOSS, TAKE_PROFIT
)
from strategy import generate_signal

SCAN_INTERVAL = 5
REPORT_INTERVAL = 60
FEE_RATE = 0.0026
RISK_PERCENT = 0.20
MAX_POSITIONS = 5
LOG_FILE = "trades.csv"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

exchange = ccxt.kraken({"enableRateLimit": True})

balance = float(START_BALANCE)
initial_balance = balance
positions = {}
last_candles = {}

total_trades = 0
wins = 0
losses = 0
total_profit = 0.0
last_report = time.time()


def prepare_csv():
    if not os.path.exists(LOG_FILE):
        with open(LOG_FILE, "w", newline="") as file:
            csv.writer(file).writerow([
                "time", "symbol", "entry", "exit",
                "amount", "reason", "net_profit"
            ])


def save_trade(symbol, entry, price, amount, reason, profit):
    with open(LOG_FILE, "a", newline="") as file:
        csv.writer(file).writerow([
            datetime.now(timezone.utc).isoformat(),
            symbol, entry, price, amount, reason,
            round(profit, 6)
        ])


def get_price(symbol):
    return float(exchange.fetch_ticker(symbol)["last"])


def close_position(symbol, price, reason):
    global balance, total_trades, wins, losses, total_profit

    position = positions[symbol]
    value = position["quantity"] * price
    exit_fee = value * FEE_RATE

    net_profit = (
        value - position["cost"]
        - position["entry_fee"] - exit_fee
    )

    balance += value - exit_fee
    total_trades += 1
    total_profit += net_profit

    if net_profit > 0:
        wins += 1
    else:
        losses += 1

    save_trade(
        symbol, position["entry"], price,
        position["cost"], reason, net_profit
    )

    logging.info(
        f"SELL SIMULAT | {symbol} | {reason} | "
        f"PROFIT NET: {net_profit:.4f} EUR"
    )

    del positions[symbol]


def check_position(symbol):
    if symbol not in positions:
        return

    price = get_price(symbol)
    position = positions[symbol]

    stop = position["entry"] * (1 - STOP_LOSS / 100)
    target = position["entry"] * (1 + TAKE_PROFIT / 100)

    if price <= stop:
        close_position(symbol, price, "STOP LOSS")
    elif price >= target:
        close_position(symbol, price, "TAKE PROFIT")


def scan_symbol(symbol):
    global balance

    if symbol in positions:
        return

    if len(positions) >= MAX_POSITIONS:
        return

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

    signal = generate_signal(data)
    price = float(data.iloc[-1]["close"])

    logging.info(
        f"{symbol} | PRICE: {price:.6f} | SIGNAL: {signal}"
    )

    if signal != "BUY":
        return

    trade_amount = balance * RISK_PERCENT
    entry_fee = trade_amount * FEE_RATE
    required = trade_amount + entry_fee

    if trade_amount <= 0 or balance < required:
        logging.info(f"{symbol} | SOLD INSUFICIENT")
        return

    quantity = trade_amount / price
    balance -= required

    positions[symbol] = {
        "entry": price,
        "quantity": quantity,
        "cost": trade_amount,
        "entry_fee": entry_fee
    }

    logging.info(
        f"BUY SIMULAT | {symbol} | "
        f"SUMA: {trade_amount:.2f} EUR | "
        f"PRICE: {price:.6f}"
    )


def report():
    open_value = 0.0
    unrealized_profit = 0.0

    for symbol, position in positions.items():
        try:
            price = get_price(symbol)
            value = position["quantity"] * price
            open_value += value

            unrealized_profit += (
                value - position["cost"]
                - position["entry_fee"]
                - value * FEE_RATE
            )
        except Exception as error:
            logging.error(f"RAPORT {symbol} | {error}")

    total_equity = balance + open_value
    total_pl = total_profit + unrealized_profit
    win_rate = wins / total_trades * 100 if total_trades else 0

    logging.info("========== RAPORT V7 ==========")
    logging.info(f"SOLD DISPONIBIL: {balance:.2f} EUR")
    logging.info(f"POZITII DESCHISE: {len(positions)}")
    logging.info(f"VALOARE POZITII: {open_value:.2f} EUR")
    logging.info(f"PORTOFOLIU TOTAL: {total_equity:.2f} EUR")
    logging.info(f"PROFIT NET TOTAL: {total_pl:.4f} EUR")
    logging.info(
        f"TRADES: {total_trades} | WIN: {wins} | LOSS: {losses}"
    )
    logging.info(f"WIN RATE: {win_rate:.2f}%")
    logging.info("================================")


prepare_csv()

logging.info("MEME HUNTER AI V7 PORNIT")
logging.info("MOD: SIMULARE COMPOUNDING")
logging.info(f"MONede: {SYMBOLS}")
logging.info(f"SOLD INITIAL: {balance:.2f} EUR")

while True:
    for symbol in SYMBOLS:
        try:
            check_position(symbol)
            scan_symbol(symbol)
        except Exception as error:
            logging.error(f"{symbol} | EROARE: {error}")

    if time.time() - last_report >= REPORT_INTERVAL:
        report()
        last_report = time.time()

    time.sleep(SCAN_INTERVAL)
