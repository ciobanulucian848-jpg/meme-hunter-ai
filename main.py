
import os
import json
import time
import logging
from datetime import datetime, timezone
from statistics import mean

import ccxt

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
FEE_RATE = 0.0005

STATE_FILE = os.getenv("BOT_STATE_FILE", "bot_state.json")

balance = INITIAL_BALANCE
realized_net = 0.0
positions = {}
trades = []


def save_state():
    state = {
        "balance": balance,
        "realized_net": realized_net,
        "positions": positions,
        "trades": trades,
        "initial_balance": INITIAL_BALANCE
    }

    temp_file = STATE_FILE + ".tmp"

    with open(temp_file, "w") as file:
        json.dump(state, file, indent=2)

    os.replace(temp_file, STATE_FILE)


def load_state():
    global balance, realized_net, positions, trades

    if not os.path.exists(STATE_FILE):
        logging.info("NU EXISTA ISTORIC VECHI. SOLD INITIAL: %.2f USD",
                     INITIAL_BALANCE)
        return

    try:
        with open(STATE_FILE, "r") as file:
            state = json.load(file)

        balance = float(state["balance"])
        realized_net = float(state["realized_net"])
        positions = state.get("positions", {})
        trades = state.get("trades", [])

        logging.info("STARE RESTAURATA DIN FISIER")
        logging.info("POZITII RESTAURATE: %s", len(positions))
        logging.info("TRANZACTII IN ISTORIC: %s", len(trades))

    except Exception as error:
        logging.error("NU POT CITI ISTORICUL: %s", error)
        logging.error("PORNIRE CU SOLD INITIAL")
        balance = INITIAL_BALANCE
        realized_net = 0.0
        positions = {}
        trades = []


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


def calculate_gross(position, price):
    if position["side"] == "BUY":
        return (price - position["entry"]) * position["quantity"]

    return (position["entry"] - price) * position["quantity"]


def unrealized_pnl(position, price):
    gross = calculate_gross(position, price)
    exit_fee = price * position["quantity"] * FEE_RATE

    return gross - exit_fee


def open_position(symbol, side, price):
    global balance, realized_net

    if len(positions) >= MAX_POSITIONS:
        return

    if symbol in positions or price <= 0:
        return

    equity = balance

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
        "symbol": symbol,
        "side": side,
        "entry": price,
        "quantity": quantity,
        "notional": notional,
        "entry_fee": entry_fee,
        "stop": stop,
        "target": target,
        "opened_at": datetime.now(timezone.utc).isoformat()
    }

    logging.info(
        "DESCHIDERE VIRTUALA %s | %s | INTRARE %s | SL %s | TP %s",
        side, symbol, fmt(price), fmt(stop), fmt(target)
    )

    save_state()


def close_position(symbol, price, reason):
    global balance, realized_net

    position = positions[symbol]

    gross = calculate_gross(position, price)
    exit_fee = price * position["quantity"] * FEE_RATE
    entry_fee = position["entry_fee"]

    net_trade = gross - entry_fee - exit_fee

    balance += gross - exit_fee
    realized_net += gross - exit_fee

    trades.append({
        "symbol": symbol,
        "side": position["side"],
        "entry": position["entry"],
        "exit": price,
        "gross": gross,
        "entry_fee": entry_fee,
        "exit_fee": exit_fee,
        "net": net_trade,
        "reason": reason,
        "closed_at": datetime.now(timezone.utc).isoformat()
    })

    logging.info(
        "INCHIDERE %s | %s | PROFIT NET %+.6f USD | %s",
        symbol, position["side"], net_trade, reason
    )

    del positions[symbol]
    save_state()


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


def get_equity(exchange):
    equity = balance

    for symbol, position in positions.items():
        try:
            ticker = exchange.fetch_ticker(symbol)
            price = ticker.get("last")

            if price and price > 0:
                equity += unrealized_pnl(position, price)

        except Exception as error:
            logging.warning("EQUITY %s: %s", symbol, error)

    return equity


def report(exchange):
    equity = get_equity(exchange)
    total_profit = equity - INITIAL_BALANCE

    wins = sum(1 for trade in trades if trade["net"] > 0)
    losses = sum(1 for trade in trades if trade["net"] < 0)

    win_rate = (
        wins / len(trades) * 100
        if trades else 0
    )

    logging.info("========== RAPORT V19 ==========")
    logging.info("SOLD DISPONIBIL: %.6f USD", balance)
    logging.info("PROFIT REALIZAT NET: %+.6f USD", realized_net)
    logging.info("EQUITY VIRTUAL: %.6f USD", equity)
    logging.info("PROFIT TOTAL NET: %+.6f USD", total_profit)
    logging.info("POZITII DESCHISE: %s", len(positions))
    logging.info("TRANZACTII INCHISE: %s", len(trades))
    logging.info("CASTIGATOARE: %s", wins)
    logging.info("PIERZATOARE: %s", losses)
    logging.info("RATA CASTIG: %.2f%%", win_rate)
    logging.info("ORDINE REALE: 0")

    save_state()


def main():
    logging.info("========== MEME HUNTER AI V19 ==========")
    logging.info("KRAKEN FUTURES | SIMULARE")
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
        load_state()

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
