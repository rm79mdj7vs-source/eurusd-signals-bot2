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

VENUE = "otc"
SYMBOLS = [
    "EURUSD_otc",
    "GBPUSD_otc",
    "USDJPY_otc",
    "AUDUSD_otc",
    "BTCUSD_otc",
]

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("OTC_BOT")

# Closed 1-minute candles
prices = {s: deque(maxlen=300) for s in SYMBOLS}

live_prices = {}
last_tick_time = {}

# Current candle built from live ticks
current_candles = {}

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

    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def load_history():
    client = Client()

    log.info("Loading candle history")

    for symbol in SYMBOLS:
        candles = client.candles(
            VENUE,
            symbol,
            tf=60,
            limit=100
        )

        with data_lock:
            prices[symbol].clear()

            for candle in candles:
                prices[symbol].append(float(candle.close))

        log.info(
            "Loaded %s candles for %s",
            len(prices[symbol]),
            symbol
        )


def update_live_candle(symbol, price):
    now = int(time.time())
    minute = now // 60 * 60

    with data_lock:
        live_prices[symbol] = price
        last_tick_time[symbol] = now

        candle = current_candles.get(symbol)

        if candle is None:
            current_candles[symbol] = {
                "time": minute,
                "open": price,
                "high": price,
                "low": price,
                "close": price,
            }
            return

        if candle["time"] != minute:
            prices[symbol].append(candle["close"])

            current_candles[symbol] = {
                "time": minute,
                "open": price,
                "high": price,
                "low": price,
                "close": price,
            }
            return

        candle["high"] = max(candle["high"], price)
        candle["low"] = min(candle["low"], price)
        candle["close"] = price


def stream_prices():
    client = Client()

    while True:
        try:
            log.info("Connecting OTC live stream")

            for tick in client.stream(VENUE, SYMBOLS):
                symbol = tick.symbol
                price = float(tick.price)

                if symbol not in prices:
                    continue

                update_live_candle(symbol, price)

        except Exception as e:
            log.error("Stream error: %s", e)
            time.sleep(10)


def get_signal(symbol):
    with data_lock:
        price = live_prices.get(symbol)
        tick_time = last_tick_time.get(symbol)
        values = list(prices[symbol])

    if price is None or tick_time is None:
        return "WAIT", None, "Waiting for live data"

    if time.time() - tick_time > 15:
        return "WAIT", price, "Live data is stale"

    if len(values) < 30:
        return "WAIT", price, "Not enough closed candles"

    fast = ema(values, 9)
    slow = ema(values, 21)
    strength = rsi(values, 14)

    if fast is None or slow is None or strength is None:
        return "WAIT", price, "Indicators not ready"

    last_close = values[-1]

    if fast > slow and 52 < strength < 68 and price > last_close:
        return "BUY", price, "Closed candle EMA + RSI + live price"

    if fast < slow and 32 < strength < 48 and price < last_close:
        return "SELL", price, "Closed candle EMA + RSI + live price"

    return "WAIT", price, "No strong confirmation"


def monitor_market():
    while True:
        try:
            for symbol in SYMBOLS:
                side, price, reason = get_signal(symbol)

                log.info(
                    "%s | %s | %s | %s",
                    symbol,
                    side,
                    price,
                    reason
                )

        except Exception as e:
            log.error("Monitor error: %s", e)

        time.sleep(5)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "OTC Multi Pair Bot is running.\n"
        "Checking market every 5 seconds.\n"
        "Using closed 1-minute candle confirmation.\n"
        "Use /signal to check all pairs."
    )


async def signal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    messages = []

    for symbol in SYMBOLS:
        side, price, reason = get_signal(symbol)

        emoji = (
            "🟢" if side == "BUY"
            else "🔴" if side == "SELL"
            else "⏳"
        )

        price_text = f"{price:.5f}" if price else "Unavailable"

        messages.append(
            f"{symbol}\n"
            f"Signal: {side} {emoji}\n"
            f"Price: {price_text}\n"
            f"Reason: {reason}"
        )

    message = "\n\n".join(messages)

    message += (
        "\n\n⚠️ Prediction only. "
        "Profit is not guaranteed."
    )

    await update.message.reply_text(message)


def main():
    if not BOT_TOKEN or not API_KEY:
        raise RuntimeError(
            "BOT_TOKEN and OTCHARTS_API_KEY must be set"
        )

    os.environ["OTCHARTS_API_KEY"] = API_KEY

    load_history()

    threading.Thread(
        target=stream_prices,
        daemon=True
    ).start()

    threading.Thread(
        target=monitor_market,
        daemon=True
    ).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("signal", signal))

    log.info("OTC MULTI PAIR BOT STARTED")

    app.run_polling()


if __name__ == "__main__":
    main()
