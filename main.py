
import time
import logging
import ccxt
import pandas as pd

# MEME HUNTER AI V10
# FUTURES SIMULATOR - NO REAL ORDERS

START_BALANCE = 20.0
LEVERAGE = 10
MAX_POSITIONS = 5
MARGIN_PERCENT = 0.10

STOP_LOSS = 0.015
TAKE_PROFIT = 0.03
FEE_RATE = 0.0006
TIMEFRAME = "1m"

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
realized_pnl = 0.0
closed_trades = 0
winning_trades = 0
losing_trades = 0


def get_signal(symbol):
    candles = exchange.fetch_ohlcv(
        symbol, TIMEFRAME, limit=60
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

    # Folosim lumanarea inchisa
    previous = df.iloc[-3]
    current = df.iloc[-2]

    if pd.isna(current["rsi"]):
        return "WAIT", float(current["close"])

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


def unrealized_pnl(pos, price):
    if pos["side"] == "LONG":
        change = (price - pos["entry"]) / pos["entry"]
    else:
        change = (pos["entry"] - price) / pos["entry"]

    return change * pos["notional"]


def close_position(symbol, price, reason):
    global balance, realized_pnl
    global closed_trades, winning_trades, losing_trades

    pos = positions[symbol]

    pnl = unrealized_pnl(pos, price)
    exit_fee = pos["notional"] * FEE_RATE

    net_pnl = pnl - pos["entry_fee"] - exit_fee

    balance += pos["margin"] + pnl - exit_fee
    realized_pnl += net_pnl
    closed_trades += 1

    if net_pnl > 0:
        winning_trades += 1
    else:
        losing_trades += 1

    logging.info(
        f"INCHIDERE {symbol} | {reason} | "
        f"PNL NET: {net_pnl:.4f} EUR"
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

    if margin <= 0 or balance < margin + entry_fee:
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

    pnl = unrealized_pnl(pos, price)
    change = pnl / pos["notional"]

    if change <= -STOP_LOSS:
        close_position(symbol, price, "STOP LOSS")

    elif change >= TAKE_PROFIT:
        close_position(symbol, price, "TAKE PROFIT")

    elif (
        (pos["side"] == "LONG" and signal == "SHORT")
        or (pos["side"] == "SHORT" and signal == "LONG")
    ):
        close_position(symbol, price, "SEMNAL INVERS")


def report():
    unrealized = 0.0
    locked_margin = 0.0
    estimated_exit_fees = 0.0

    for symbol, pos in positions.items():
        try:
            price = exchange.fetch_ticker(symbol)["last"]

            if price is None:
                continue

            unrealized += unrealized_pnl(pos, price)
            locked_margin += pos["margin"]
            estimated_exit_fees += pos["notional"] * FEE_RATE

        except Exception as error:
            logging.warning(
                f"RAPORT PRET {symbol}: {type(error).__name__}"
            )

    equity = (
        balance
        + locked_margin
        + unrealized
        - estimated_exit_fees
    )

    logging.info("========== RAPORT V10 ==========")
    logging.info(f"SOLD DISPONIBIL: {balance:.4f} EUR")
    logging.info(f"MARJA BLOCATA: {locked_margin:.4f} EUR")
    logging.info(f"PNL NEREALIZAT: {unrealized:.4f} EUR")
    logging.info(f"PNL REALIZAT NET: {realized_pnl:.4f} EUR")
    logging.info(f"CAPITAL TOTAL ESTIMAT: {equity:.4f} EUR")
    logging.info(f"POZITII DESCHISE: {len(positions)}")
    logging.info(f"TRANZACTII INCHISE: {closed_trades}")
    logging.info(f"CASTIGATOARE: {winning_trades}")
    logging.info(f"PIERZATOARE: {losing_trades}")
    logging.info("ORDINE REALE: DEZACTIVATE")


def main():
    exchange.load_markets()

    logging.info("========== MEME HUNTER AI V10 ==========")
    logging.info("MOD: SIMULARE FUTURES")
    logging.info(f"SOLD INITIAL: {START_BALANCE} EUR")
    logging.info(f"LEVIER SIMULAT: {LEVERAGE}x")
    logging.info(f"MAXIM POZITII: {MAX_POSITIONS}")
    logging.info("ORDINE REALE: DEZACTIVATE")

    while True:
        for symbol in SYMBOLS:
            try:
                signal, price = get_signal(symbol)

                if symbol in positions:
                    check_position(symbol, price, signal)

                elif signal in ("LONG", "SHORT"):
                    open_position(symbol, signal, price)

                logging.info(
                    f"{symbol} | PRET: {price} | SEMNAL: {signal}"
                )

            except Exception as error:
                logging.error(
                    f"{symbol} | {type(error).__name__}: {error}"
                )

        try:
            report()
        except Exception as error:
            logging.error(f"RAPORT: {error}")

        time.sleep(60)


if __name__ == "__main__":
    main()
