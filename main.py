
import os
import logging
import threading
import time
from collections import deque

import requests
from otcharts import Client
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("OTCHARTS_API_KEY")

PAIR = "EURUSD_otc"
VENUE = "otc"

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logging.info("OTC LIVE SMART BOT STARTED")

prices = deque(maxlen=100)
latest_price = None
last_tick_time = 0
lock = threading.Lock()


def live_reader():
    global latest_price, last_tick_time

    while True:
        try:
            otc = Client(api_key=API_KEY)

            logging.info("Connecting to Pocket Option OTC stream")

            for tick in otc.stream(VENUE, PAIR):
                with lock:
                    latest_price = tick.price
                    last_tick_time = tick.time
                    prices.append(tick.price)

        except Exception as e:
            logging.error("Stream error: %s", e)
            time.sleep(5)


def ema(values, period):
    if len(values) < period:
        return None

    result = sum(values[:period]) / period
    multiplier = 2 / (period + 1)

    for value in values[period:]:
        result = (value - result) * multiplier + result

    return result


def calculate_rsi(values, period=14):
    if len(values) < period + 1:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(len(values) - period, len(values))
    ]

    gains = sum(max(x, 0) for x in changes) / period
    losses = sum(max(-x, 0) for x in changes) / period

    if losses == 0:
        return 100

    return 100 - (100 / (1 + gains / losses))


def analyze():
    with lock:
        data = list(prices)
        price = latest_price
        tick_time = last_tick_time

    if price is None or len(data) < 30:
        return "WAIT", price, None, "داتای Live هێشتا کەمە"

    fast = ema(data, 9)
    slow = ema(data, 21)
    rsi = calculate_rsi(data)

    if fast is None or slow is None or rsi is None:
        return "WAIT", price, rsi, "داتای پێویست کەمە"

    if fast > slow and 50 < rsi < 68:
        signal = "BUY 🟢"

    elif fast < slow and 32 < rsi < 50:
        signal = "SELL 🔴"

    else:
        signal = "WAIT ⏳"

    return signal, price, rsi, tick_time


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 بوتی OTC Live چالاکە!\n"
        "/signal بۆ سیگناڵ"
    )


async def signal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    result, price, rsi, tick_time = analyze()

    if price is None:
        await update.message.reply_text(
            "⏳ چاڤەرێ داتای Live بکە"
        )
        return

    if isinstance(tick_time, (int, float)):
        age = time.time() - tick_time
        if age > 20:
            result = "WAIT ⏳"
            freshness = "⚠️ داتای Live کۆنە"
        else:
            freshness = "🟢 داتای Live"
    else:
        freshness = "⚠️ کاتی داتا نادیارە"

    text = (
        f"EUR/USD OTC\n"
        f"سیگناڵ: {result}\n"
        f"نرخ: {price}\n"
        f"RSI: {rsi if rsi is not None else 'N/A'}\n"
        f"{freshness}\n"
        f"⚠️ سیگناڵ پێشبینییە، قازانج دڵنیایی نییە."
    )

    await update.message.reply_text(text)


def main():
    if not BOT_TOKEN or not API_KEY:
        raise RuntimeError(
            "BOT_TOKEN or OTCHARTS_API_KEY missing"
        )

    thread = threading.Thread(
        target=live_reader,
        daemon=True
    )
    thread.start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("signal", signal))

    app.run_polling()


if __name__ == "__main__":
    main()
