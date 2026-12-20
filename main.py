
import os
import logging
import ccxt

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

def main():
    logging.info("========== MEME HUNTER AI V14 ==========")
    logging.info("KRAKEN FUTURES")
    logging.info("READ ONLY - FARA ORDINE")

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

        result = exchange.privateGetTradingInstruments()
        instruments = result.get("instruments", [])

        logging.info("PIETE ACCESIBILE: %s", len(instruments))

        for item in instruments:
            if not item.get("tradeable", True):
                continue

            if item.get("isExpired") or item.get("suspended"):
                continue

            symbol = item.get("symbol")
            minimum = item.get("minimumTradeSize")
            category = item.get("category")
            margins = item.get("marginLevels") or []

            initial_margin = None
            maintenance_margin = None

            if margins:
                initial_margin = margins[0].get("initialMargin")
                maintenance_margin = margins[0].get(
                    "maintenanceMargin"
                )

            logging.info(
                "PIATA: %s | MINIM: %s | MARJA INITIALA: %s | "
                "MARJA MENTINERE: %s | CATEGORIE: %s",
                symbol,
                minimum,
                initial_margin,
                maintenance_margin,
                category
            )

        balance = exchange.fetch_balance()

        logging.info("AUTENTIFICARE: OK")

        for currency, data in balance.items():
            if isinstance(data, dict):
                total = data.get("total")
                if total:
                    logging.info("SOLD %s: %s", currency, total)

        logging.info("ORDINE TRIMISE: 0")
        logging.info("V14 TERMINAT")

    except Exception as error:
        logging.error(
            "EROARE: %s: %s",
            type(error).__name__,
            error
        )

if __name__ == "__main__":
    main()
