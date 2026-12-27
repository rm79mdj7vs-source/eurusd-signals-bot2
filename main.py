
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
EXPIRY_SECONDS = 15

SYMBOLS = {
    "EURUSD_otc": "EUR/USD",
    "GBPUSD_otc": "GBP/USD",
    "USDJPY_otc": "USD/JPY",
    "AUDUSD_otc": "AUD/USD",
    "BTCUSD_otc": "BTC/USD",
}

client = Client()

prices = {
    symbol: deque(maxlen=500)
    for symbol in SYMBOLS
}

last_tick = {
    symbol: 0
    for symbol in SYMBOLS
}

def live_worker():
    while True:
        try:
            logging.info("Connecting to OTCharts live stream...")

            for tick in client.stream(VENUE, list(SYMBOLS.keys())):
                symbol = tick.symbol

                if symbol not in prices:
                    continue

                prices[symbol].append(
                    (time.time(), float(tick.price))
                )

                last_tick[symbol] = time.time()

        except Exception as e:
            logging.error(f"Stream error: {e}")
            time.sleep(5)

def get_signal(symbol):
    data = list(prices[symbol])

    if len(data) < 10:
        return "WAIT", "داتایێن زێدەتر پێدڤیە"

    now = time.time()

    if now - last_tick[symbol] > 3:
        return "WAIT", "داتایێن زەندە نەنوێن"

    recent = [
        p for t, p in data
        if now - t <= 15
    ]

    if len(recent) < 8:
        return "WAIT", "چاوەڕێی داتایێن نوێ بکە"

    start_price = recent[0]
    current_price = recent[-1]

    move = current_price - start_price

    ups = 0
    downs = 0

    for i in range(1, len(recent)):
        if recent[i] > recent[i - 1]:
            ups += 1
        elif recent[i] < recent[i - 1]:
            downs += 1

    total = ups + downs

    if total < 5:
        return "WAIT", "هێزا ئاراستەی بازارێ کێمە"

    up_ratio = ups / total
    down_ratio = downs / total

    if move > 0 and up_ratio >= 0.70:
        return "BUY", "ئاراستەیا بلندبوونێ بەهێزە"

    if move < 0 and down_ratio >= 0.70:
        return "SELL", "ئاراستەیا نزمبوونێ بەهێزە"

    return "WAIT", "ئاراستە نەڕوونە"

def main_menu():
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
        "📡 OTC SIGNAL BOT\n\n"
        "جوتا دروست بکە و سیگناڵێ ١٥ چرکەیی وەرگرە:",
        reply_markup=main_menu()
    )

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    choice = query.data

    if choice == "status":
        await query.message.reply_text(
            "Bot: Running\n"
            "API: Connected if live ticks are fresh"
        )
        return

    if choice == "stats":
        total = sum(len(v) for v in prices.values())

        await query.message.reply_text(
            f"Live ticks cached: {total}\n"
            f"Pairs: {len(SYMBOLS)}"
        )
        return

    if choice not in SYMBOLS:
        return

    signal, reason = get_signal(choice)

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
        f"Expiry: {EXPIRY_SECONDS} seconds\n"
        f"Reason: {reason}\n\n"
        f"⚠️ Signal is a prediction, not guaranteed profit."
    )

    await query.message.reply_text(text, reply_markup=main_menu())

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

    logging.info("Bot started")

    app.run_polling()

if __name__ == "__main__":
    main()
