
import os
import time
import threading
import logging
from collections import deque

from otcharts import Client
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

VENUE = "otc"
EXPIRY = 15

SYMBOLS = {
    "EURUSD_otc": "EUR/USD",
    "GBPUSD_otc": "GBP/USD",
    "USDJPY_otc": "USD/JPY",
    "AUDUSD_otc": "AUD/USD",
    "BTCUSD_otc": "BTC/USD",
}

client = Client()

prices = {
    symbol: deque(maxlen=1000)
    for symbol in SYMBOLS
}

last_tick = {
    symbol: 0
    for symbol in SYMBOLS
}

lock = threading.Lock()


# LIVE STREAM
def live_worker():
    while True:
        try:
            logging.info("Connecting to OTCharts stream")

            for tick in client.stream(VENUE, list(SYMBOLS.keys())):
                symbol = tick.symbol

                if symbol not in SYMBOLS:
                    continue

                price = float(tick.price)
                now = time.time()

                with lock:
                    prices[symbol].append((now, price))
                    last_tick[symbol] = now

        except Exception as e:
            logging.error(f"Live stream error: {e}")
            time.sleep(5)


# EMA
def ema(values, period):
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)
    result = values[0]

    for value in values[1:]:
        result = (value * multiplier) + (
            result * (1 - multiplier)
        )

    return result


# SMART SIGNAL
def get_signal(symbol):
    now = time.time()

    with lock:
        data = list(prices[symbol])
        last_time = last_tick[symbol]

    if len(data) < 20:
        return "WAIT", "داتایێن پێدڤی کێمن"

    if now - last_time > 3:
        return "WAIT", "داتایێن Live نوو نینن"

    recent = [
        price
        for timestamp, price in data
        if now - timestamp <= 30
    ]

    if len(recent) < 12:
        return "WAIT", "چاوەڕێی داتایێن زێدەتر بکە"

    current = recent[-1]

    # Short and medium trend
    ema_fast = ema(recent[-10:], 5)
    ema_slow = ema(recent[-20:], 10)

    if ema_fast is None or ema_slow is None:
        return "WAIT", "داتایێن پێدڤی کێمن"

    # Recent momentum
    short_move = recent[-1] - recent[-5]
    medium_move = recent[-1] - recent[-10]

    # Tick direction
    ups = 0
    downs = 0

    for i in range(1, len(recent)):
        if recent[i] > recent[i - 1]:
            ups += 1
        elif recent[i] < recent[i - 1]:
            downs += 1

    total = ups + downs

    if total < 8:
        return "WAIT", "جوڵەیا بازارێ کێمە"

    up_ratio = ups / total
    down_ratio = downs / total

    buy_score = 0
    sell_score = 0

    # Trend
    if ema_fast > ema_slow:
        buy_score += 1

    if ema_fast < ema_slow:
        sell_score += 1

    # Momentum
    if short_move > 0 and medium_move > 0:
        buy_score += 1

    if short_move < 0 and medium_move < 0:
        sell_score += 1

    # Tick confirmation
    if up_ratio >= 0.55:
        buy_score += 1

    if down_ratio >= 0.55:
        sell_score += 1

    # Avoid flat market
    movement = abs(medium_move)

    if movement == 0:
        return "WAIT", "بازار بێ جوڵەیە"

    # Moderate filter
    if buy_score >= 2 and buy_score > sell_score:
        return "BUY", "هێزا بلندبوونێ پشتراست بوو"

    if sell_score >= 2 and sell_score > buy_score:
        return "SELL", "هێزا نزمبوونێ پشتراست بوو"

    return "WAIT", "نیشانەکان هێشتا یەکگرتوو نینن"


# MENU
def menu():
    keyboard = [
        [
            InlineKeyboardButton("EUR/USD", callback_data="EURUSD_otc"),
            InlineKeyboardButton("GBP/USD", callback_data="GBPUSD_otc"),
        ],
        [
            InlineKeyboardButton("USD/JPY", callback_data="USDJPY_otc"),
            InlineKeyboardButton("AUD/USD", callback_data="AUDUSD_otc"),
        ],
        [
            InlineKeyboardButton("BTC/USD", callback_data="BTCUSD_otc"),
        ],
        [
            InlineKeyboardButton("📊 Stats", callback_data="stats"),
            InlineKeyboardButton("🔌 Status", callback_data="status"),
        ],
    ]

    return InlineKeyboardMarkup(keyboard)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🧠 SMART OTC SIGNAL BOT\n\n"
        "جوتەکێ هەلبژێرە بۆ سیگناڵێ ١٥ چرکەیی:",
        reply_markup=menu()
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    choice = query.data

    if choice == "status":
        with lock:
            fresh = sum(
                1 for symbol in SYMBOLS
                if time.time() - last_tick[symbol] <= 3
            )

        await query.message.reply_text(
            f"Bot: Running\n"
            f"Live pairs: {fresh}/{len(SYMBOLS)}"
        )
        return

    if choice == "stats":
        with lock:
            total = sum(len(v) for v in prices.values())

        await query.message.reply_text(
            f"Cached live ticks: {total}\n"
            f"Pairs: {len(SYMBOLS)}"
        )
        return

    if choice not in SYMBOLS:
        return

    signal, reason = get_signal(choice)

    with lock:
        data = list(prices[choice])

    price = data[-1][1] if data else "N/A"

    if signal == "BUY":
        emoji = "🟢"
    elif signal == "SELL":
        emoji = "🔴"
    else:
        emoji = "🟡"

    text = (
        f"📊 {SYMBOLS[choice]}\n\n"
        f"Signal: {emoji} {signal}\n"
        f"Price: {price}\n"
        f"Expiry: {EXPIRY} seconds\n"
        f"Reason: {reason}\n"
    )

    await query.message.reply_text(text, reply_markup=menu())


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")

    if not OTCHARTS_API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY missing")

    threading.Thread(
        target=live_worker,
        daemon=True
    ).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))

    logging.info("Smart bot starting")

    app.run_polling()


if __name__ == "__main__":
    main()
