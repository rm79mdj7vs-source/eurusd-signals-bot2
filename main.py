
import os
import logging
import threading
import time
from collections import deque

from otcharts import Client
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

BOT_TOKEN = os.getenv("BOT_TOKEN")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

VENUE = "otc"

SYMBOLS = {
    "EUR/USD": "EURUSD_otc",
    "GBP/USD": "GBPUSD_otc",
    "USD/JPY": "USDJPY_otc",
    "AUD/USD": "AUDUSD_otc",
    "BTC/USD": "BTCUSD_otc",
}

# Live prices stored in memory
prices = {pair: deque(maxlen=300) for pair in SYMBOLS}
last_tick = {pair: 0 for pair in SYMBOLS}
stream_status = "Starting"
lock = threading.Lock()

logging.basicConfig(level=logging.INFO)
client = Client()


def main_menu():
    keyboard = [
        [
            InlineKeyboardButton("💶 EUR/USD", callback_data="pair_EUR/USD"),
            InlineKeyboardButton("💷 GBP/USD", callback_data="pair_GBP/USD"),
        ],
        [
            InlineKeyboardButton("💴 USD/JPY", callback_data="pair_USD/JPY"),
            InlineKeyboardButton("🇦🇺 AUD/USD", callback_data="pair_AUD/USD"),
        ],
        [InlineKeyboardButton("₿ BTC/USD", callback_data="pair_BTC/USD")],
        [
            InlineKeyboardButton("📊 ئامار", callback_data="stats"),
            InlineKeyboardButton("🔄 دۆخ", callback_data="status"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def live_worker():
    global stream_status

    while True:
        try:
            stream_status = "Connecting"

            for tick in client.stream(VENUE, list(SYMBOLS.values())):
                pair = next(
                    (p for p, s in SYMBOLS.items() if s == tick.symbol),
                    None
                )

                if pair is None:
                    continue

                price = float(tick.price)
                tick_time = float(tick.time)

                with lock:
                    prices[pair].append((tick_time, price))
                    last_tick[pair] = time.time()

                stream_status = "LIVE"

        except Exception:
            logging.exception("Stream error")
            stream_status = "Reconnect"
            time.sleep(3)


def get_signal(pair):
    with lock:
        data = list(prices[pair])
        tick_age = time.time() - last_tick[pair]

    if len(data) < 10:
        return "WAIT", None, "Live ticks کافی نینن"

    if tick_age > 3:
        return "WAIT", data[-1][1], "داتای Live کۆنە"

    # Keep recent ticks only
    now = data[-1][0]
    recent = [(t, p) for t, p in data if now - t <= 8]

    if len(recent) < 8:
        return "WAIT", data[-1][1], "داتای کافی نینە"

    values = [p for t, p in recent]
    price = values[-1]

    # Ignore very small movements
    move = values[-1] - values[0]
    min_move = abs(price) * 0.00002

    if abs(move) < min_move:
        return "WAIT", price, "جوڵەیا بازارێ لاوازە"

    # Direction and short-term confirmation
    up_ticks = sum(values[i] > values[i - 1] for i in range(1, len(values)))
    down_ticks = sum(values[i] < values[i - 1] for i in range(1, len(values)))

    if move > 0 and up_ticks >= 6 and up_ticks > down_ticks * 1.5:
        return "BUY", price, "Live trend up"

    if move < 0 and down_ticks >= 6 and down_ticks > up_ticks * 1.5:
        return "SELL", price, "Live trend down"

    return "WAIT", price, "پشتڕاستکرنا ئاراستە نینە"


def format_signal(pair, signal, price, reason):
    if signal == "BUY":
        emoji = "🟢"
        label = "BUY / کڕین"
    elif signal == "SELL":
        emoji = "🔴"
        label = "SELL / فرۆتن"
    else:
        emoji = "⏳"
        label = "WAIT / چاڤەرێ بکە"

    price_text = "N/A" if price is None else str(price)

    return (
        f"📊 {pair}\n\n"
        f"سیگناڵ: {emoji} {label}\n"
        f"نرخ: {price_text}\n"
        f"Expiry: 5 Seconds\n"
        f"هۆکار: {reason}"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "جفتێ دڤێت هەلبژێرە بۆ سیگناڵێ ٥ چرکەیی:",
        reply_markup=main_menu(),
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data

    if data.startswith("pair_"):
        pair = data.replace("pair_", "", 1)

        if pair not in SYMBOLS:
            await query.message.reply_text("جفت نەهاتە دیتن.")
            return

        signal, price, reason = get_signal(pair)

        await query.message.reply_text(
            format_signal(pair, signal, price, reason),
            reply_markup=main_menu(),
        )

    elif data == "stats":
        await query.message.reply_text(
            "📊 ئامار\n"
            "سیگناڵان هێشتا نەهاتنە تاقیکرن.",
            reply_markup=main_menu(),
        )

    elif data == "status":
        await query.message.reply_text(
            f"🤖 Bot: Running\n"
            f"📡 Stream: {stream_status}\n"
            f"📈 Pairs: {len(SYMBOLS)}\n"
            f"⏱ Expiry: 5 Seconds",
            reply_markup=main_menu(),
        )


def main():
    if not BOT_TOKEN or not OTCHARTS_API_KEY:
        raise RuntimeError("Missing BOT_TOKEN or OTCHARTS_API_KEY")

    threading.Thread(target=live_worker, daemon=True).start()

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))

    logging.info("Bot started")
    app.run_polling()


if __name__ == "__main__":
    main()
