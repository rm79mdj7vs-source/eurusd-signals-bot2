
import os
import logging
import threading
import time
from collections import deque

from otcharts import Client
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("OTCHARTS_API_KEY")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("OTC_BOT")

SYMBOL = "EURUSD_otc"
VENUE = "otc"

prices = deque(maxlen=300)
live_price = None
last_tick_time = 0
data_lock = threading.Lock()


def ema(values, period):
    if len(values) < period:
        return None

    k = 2 / (period + 1)
    result = values[0]

    for value in values[1:]:
        result = value * k + result * (1 - k)

    return result


def rsi(values, period=14):
    if len(values) < period + 1:
        return None

    gains = []
    losses = []

    for i in range(-period, 0):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100

    return 100 - (100 / (1 + avg_gain / avg_loss))


def stream_prices():
    global live_price, last_tick_time

    client = Client()

    while True:
        try:
            log.info("Connecting to Pocket Option OTC live stream")

            for tick in client.stream(VENUE, SYMBOL):
                with data_lock:
                    live_price = float(tick.price)
                    last_tick_time = time.time()

        except Exception as e:
            log.error("Stream error: %s", e)
            time.sleep(10)


def get_signal():
    with data_lock:
        price = live_price
        tick_time = last_tick_time
        values = list(prices)

    if price is None or time.time() - tick_time > 15:
        return "WAIT", None, "Live data is stale"

    if len(values) < 30:
        return "WAIT", price, "Not enough candle history"

    values[-1] = price

    fast = ema(values, 9)
    slow = ema(values, 21)
    strength = rsi(values, 14)

    if fast is None or slow is None or strength is None:
        return "WAIT", price, "Indicators not ready"

    if fast > slow and 52 < strength < 68:
        return "BUY", price, "EMA trend + RSI confirmation"

    if fast < slow and 32 < strength < 48:
        return "SELL", price, "EMA trend + RSI confirmation"

    return "WAIT", price, "Weak or mixed market"


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 EUR/USD OTC Smart Bot is running.\n"
        "Use /signal to check the signal.\n"
        "Signals are predictions, not guaranteed profit."
    )


async def signal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    side, price, reason = get_signal()

    if side == "BUY":
        emoji = "🟢"
    elif side == "SELL":
        emoji = "🔴"
    else:
        emoji = "⏳"

    if price is None:
        price_text = "Live price unavailable"
    else:
        price_text = f"{price:.5f}"

    message = (
        "EUR/USD OTC\n"
        f"Signal: {side} {emoji}\n"
        f"Live Price: {price_text}\n"
        f"Reason: {reason}\n\n"
        "⚠️ Prediction only. Profit is not guaranteed."
    )

    await update.message.reply_text(message)


def main():
    if not BOT_TOKEN or not API_KEY:
        raise RuntimeError(
            "BOT_TOKEN and OTCHARTS_API_KEY must be set in Railway Variables"
        )

    os.environ["OTCHARTS_API_KEY"] = API_KEY

    client = Client()

    log.info("Loading candle history...")
    candles = client.candles(VENUE, SYMBOL, tf=60, limit=100)

    for candle in candles:
        prices.append(float(candle.close))

    log.info("Loaded %s candles", len(prices))

    threading.Thread(
        target=stream_prices,
        daemon=True
    ).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("signal", signal))

    log.info("SMART OTC TELEGRAM BOT STARTED")
    app.run_polling()


if __name__ == "__main__":
    main()
