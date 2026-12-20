
import pandas as pd


def calculate_rsi(data, period=14):
    delta = data.diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / period,
        adjust=False
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / period,
        adjust=False
    ).mean()

    rs = avg_gain / avg_loss.replace(0, 0.000001)

    return 100 - (100 / (1 + rs))


def generate_signal(data):
    data = data.copy()

    if len(data) < 30:
        return "WAIT"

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

    buy_signal = (
        current["EMA9"] > current["EMA21"]
        and previous["EMA9"] <= previous["EMA21"]
        and current["close"] > current["EMA9"]
        and 50 <= current["RSI"] <= 68
        and current["volume"] >= current["VOL_AVG"] * 0.8
    )

    sell_signal = (
        current["EMA9"] < current["EMA21"]
        or current["RSI"] < 45
    )

    if buy_signal:
        return "BUY"

    if sell_signal:
        return "SELL"

    return "WAIT"
