
import pandas as pd


def calculate_rsi(data, period=14):
    delta = data.diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.rolling(period).mean()
    avg_loss = loss.rolling(period).mean()

    rs = avg_gain / avg_loss.replace(0, 0.000001)

    return 100 - (100 / (1 + rs))


def generate_signal(data):
    data = data.copy()

    data["EMA9"] = data["close"].ewm(
        span=9, adjust=False
    ).mean()

    data["EMA21"] = data["close"].ewm(
        span=21, adjust=False
    ).mean()

    data["RSI"] = calculate_rsi(data["close"])

    data["VOL_AVG"] = data["volume"].rolling(20).mean()

    previous = data.iloc[-2]
    current = data.iloc[-1]

    if pd.isna(current["RSI"]) or pd.isna(current["VOL_AVG"]):
        return "WAIT"

    # BUY: trend ascendent + RSI + volum
    buy_signal = (
        current["EMA9"] > current["EMA21"]
        and current["close"] > current["EMA9"]
        and 52 <= current["RSI"] <= 70
        and current["volume"] >= current["VOL_AVG"] * 0.8
    )

    # SELL: trend slabit sau inversat
    sell_signal = (
        current["EMA9"] < current["EMA21"]
        or current["RSI"] < 45
    )

    if buy_signal:
        return "BUY"

    if sell_signal:
        return "SELL"

    return "WAIT"
