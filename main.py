
import os
import logging
import ccxt

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)

API_KEY = os.getenv("KRAKEN_FUTURES_API_KEY")
API_SECRET = os.getenv("KRAKEN_FUTURES_API_SECRET")


def main():
    logging.info("MEME HUNTER AI V8")
    logging.info("KRAKEN FUTURES CONNECTION TEST")
    logging.info("MODE: READ ONLY - NO REAL ORDERS")

    if not API_KEY or not API_SECRET:
        logging.error("LIPSESC VARIABILELE API FUTURES")
        return

    exchange = ccxt.krakenfutures({
        "apiKey": API_KEY,
        "secret": API_SECRET,
        "enableRateLimit": True,
        "timeout": 20000
    })

    try:
        exchange.load_markets()
        logging.info("PIETE FUTURES: OK")

        balance = exchange.fetch_balance()
        logging.info("AUTENTIFICARE API: REUSITA")
        logging.info("SOLD FUTURES: DATE PRIMITE")

        try:
            positions = exchange.fetch_positions()
            logging.info(
                f"POZITII EXISTENTE: {len(positions)}"
            )
        except Exception as error:
            logging.warning(
                f"VERIFICARE POZITII: {type(error).__name__}"
            )

        logging.info("TEST TERMINAT CU SUCCES")
        logging.info("NU S-AU PLASAT ORDINE")

    except ccxt.AuthenticationError:
        logging.error("EROARE: API KEY SAU SECRET INVALID")
    except ccxt.NetworkError as error:
        logging.error(f"EROARE RETEA: {error}")
    except Exception as error:
        logging.error(
            f"EROARE: {type(error).__name__}: {error}"
        )


if __name__ == "__main__":
    main()
