import pandas as pd

def calculate_rsi(data, period=14):
    delta = data.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.rolling(period).mean()
    avg_loss = loss.rolling(period).mean()

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def generate_signal(data):
    data["EMA9"] = data["close"].ewm(span=9).mean()
    data["EMA21"] = data["close"].ewm(span=21).mean()
    data["RSI"] = calculate_rsi(data["close"])

    previous = data.iloc[-2]
    current = data.iloc[-1]

    if previous["EMA9"] <= previous["EMA21"] and current["EMA9"] > current["EMA21"] and current["RSI"] > 50:
        return "BUY"

    if previous["EMA9"] >= previous["EMA21"] and current["EMA9"] < current["EMA21"] and current["RSI"] < 50:
        return "SELL"

    return "WAIT"
