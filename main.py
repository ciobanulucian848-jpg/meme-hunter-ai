
import os
import logging
import ccxt

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

def main():
    logging.info("========== MEME HUNTER AI V12 ==========")
    logging.info("KRAKEN FUTURES REAL")
    logging.info("MOD: READ ONLY - FARA ORDINE")

    api_key = os.getenv("KRAKEN_API_KEY")
    api_secret = os.getenv("KRAKEN_API_SECRET")

    if not api_key or not api_secret:
        logging.error("LIPSESC CHEILE API")
        return

    exchange = ccxt.krakenfutures({
        "apiKey": api_key,
        "secret": api_secret,
        "enableRateLimit": True,
        "timeout": 20000
    })

    try:
        exchange.load_markets()
        logging.info("PIETE FUTURES: OK")

        balance = exchange.fetch_balance()
        logging.info("AUTENTIFICARE: REUSITA")

        for currency, data in balance.items():
            if isinstance(data, dict):
                total = data.get("total")
                if total is not None and total != 0:
                    logging.info(f"SOLD {currency}: {total}")

        logging.info("ORDINE TRIMISE: 0")
        logging.info("VERIFICARE TERMINATA")

    except Exception as error:
        logging.error(f"EROARE: {type(error).__name__}: {error}")

if __name__ == "__main__":
    main()
