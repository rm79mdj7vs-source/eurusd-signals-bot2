
import os
import logging
import threading
import time
from collections import deque

from otcharts import Client
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes
)

# SETTINGS
VENUE = "otc"

SYMBOLS = [
    "EURUSD_otc",
    "GBPUSD_otc",
    "USDJPY_otc",
    "AUDUSD_otc",
    "BTCUSD_otc"
]

EMA_FAST = 9
EMA_SLOW = 21
RSI_PERIOD = 14

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("OTCHARTS_API_KEY")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

client = Client()

prices = {
    symbol: deque(maxlen=300)
    for symbol in SYMBOLS
}

live_prices = {}
last_tick_time = {}
lock = threading.Lock()


def ema(values, period):
    if len(values) < period:
        return None

    result = sum(values[:period]) / period
    multiplier = 2 / (period + 1)

    for price in values[period:]:
        result = (
            price * multiplier
            + result * (1 - multiplier)
        )

    return result


def calculate_rsi(values, period=14):
    if len(values) < period + 1:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(len(values) - period, len(values))
    ]

    gains = [x for x in changes if x > 0]
    losses = [-x for x in changes if x < 0]

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def get_signal(symbol):
    with lock:
        data = list(prices[symbol])
        live = live_prices.get(symbol)
        tick_time = last_tick_time.get(symbol)

    if live is None or tick_time is None:
        return "WAIT", "داتایێن بازارێ نینن"

    if time.time() - tick_time > 15:
        return "WAIT", "داتایێن بازارێ کەڤنە"

    if len(data) < 30:
        return "WAIT", "داتایێن کەمە"

    fast = ema(data, EMA_FAST)
    slow = ema(data, EMA_SLOW)
    rsi = calculate_rsi(data, RSI_PERIOD)

    if fast is None or slow is None or rsi is None:
        return "WAIT", "داتایێن پێدڤی نینن"

    if fast > slow and 52 <= rsi <= 68 and live > data[-1]:
        return "BUY", f"EMA و RSI پشتەڤانی BUY دکەن | RSI {rsi:.1f}"

    if fast < slow and 32 <= rsi <= 48 and live < data[-1]:
        return "SELL", f"EMA و RSI پشتەڤانی SELL دکەن | RSI {rsi:.1f}"

    return "WAIT", f"سیگناڵێ ڕوون نینە | RSI {rsi:.1f}"


def stream_prices():
    while True:
        try:
            logging.info("Connecting to OTC stream")

            for tick in client.stream(VENUE, SYMBOLS):
                symbol = tick.symbol
                price = float(tick.price)

                if symbol not in SYMBOLS:
                    continue

                with lock:
                    live_prices[symbol] = price
                    last_tick_time[symbol] = time.time()

        except Exception as e:
            logging.error(f"Stream error: {e}")
            time.sleep(15)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 OTC Signal Bot چالاکە\n"
        "بۆ سیگناڵ: /signal\n"
        "بۆ لیستا جوتان: /pairs"
    )


async def signal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    messages = []

    for symbol in SYMBOLS:
        action, reason = get_signal(symbol)

        with lock:
            price = live_prices.get(symbol)

        price_text = f"{price:.5f}" if price else "N/A"

        messages.append(
            f"{symbol}\n"
            f"Signal: {action}\n"
            f"Price: {price_text}\n"
            f"Reason: {reason}"
        )

    await update.message.reply_text(
        "\n\n".join(messages)
        + "\n\n⚠️ ئەڤە پێشبینییە، قازانج دڵنیایی نینە."
    )


async def pairs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "جوتێن دراڤێ:\n" + "\n".join(SYMBOLS)
    )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")

    if not API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY missing")

    os.environ["OTCHARTS_API_KEY"] = API_KEY

    logging.info("Loading OTC candle history")

    for symbol in SYMBOLS:
        try:
            candles = client.candles(
                VENUE,
                symbol,
                tf=60,
                limit=100
            )

            for candle in candles:
                with lock:
                    prices[symbol].append(float(candle.close))

            logging.info(f"Loaded history: {symbol}")

        except Exception as e:
            logging.error(f"History error {symbol}: {e}")

    threading.Thread(
        target=stream_prices,
        daemon=True
    ).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("signal", signal))
    app.add_handler(CommandHandler("pairs", pairs))

    logging.info("OTC BOT STARTED")

    app.run_polling()


if __name__ == "__main__":
    main()
