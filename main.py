import os
import logging
import asyncio
import time
from collections import deque

from otcharts import Client
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes
)

BOT_TOKEN = os.getenv("BOT_TOKEN")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

VENUE = "otc"

SYMBOLS = {
    "EUR/USD": "EURUSD_otc",
    "GBP/USD": "GBPUSD_otc",
    "USD/JPY": "USDJPY_otc",
    "AUD/USD": "AUDUSD_otc",
    "BTC/USD": "BTCUSD_otc"
}

logging.basicConfig(level=logging.INFO)
client = Client()


def main_menu():
    keyboard = [
        [
            InlineKeyboardButton("💶 EUR/USD", callback_data="pair_EUR/USD"),
            InlineKeyboardButton("💷 GBP/USD", callback_data="pair_GBP/USD")
        ],
        [
            InlineKeyboardButton("💴 USD/JPY", callback_data="pair_USD/JPY"),
            InlineKeyboardButton("🇦🇺 AUD/USD", callback_data="pair_AUD/USD")
        ],
        [
            InlineKeyboardButton("₿ BTC/USD", callback_data="pair_BTC/USD")
        ],
        [
            InlineKeyboardButton("📊 ئامار", callback_data="stats"),
            InlineKeyboardButton("🔄 دۆخ", callback_data="status")
        ]
    ]
    return InlineKeyboardMarkup(keyboard)


def get_live_signal(pair):
    symbol = SYMBOLS[pair]
    prices = deque()
    start = time.time()

    try:
        for tick in client.stream(VENUE, symbol):
            now = time.time()
            prices.append((now, float(tick.price)))

            while prices and now - prices[0][0] > 5:
                prices.popleft()

            if now - start >= 5 and len(prices) >= 3:
                break

        if len(prices) < 3:
            return pair, "WAIT", None, "داتای Live کافی نینە"

        first_price = prices[0][1]
        last_price = prices[-1][1]

        change = last_price - first_price

        if change > 0:
            signal = "BUY"
        elif change < 0:
            signal = "SELL"
        else:
            signal = "WAIT"

        return pair, signal, last_price, f"Live 5s | Change: {change}"

    except Exception:
        logging.exception("Live signal error")
        return pair, "WAIT", None, "کێشە د API دا"


def format_signal(pair, signal, price, reason):
    if signal == "BUY":
        emoji = "🟢"
        text = "BUY / کڕین"
    elif signal == "SELL":
        emoji = "🔴"
        text = "SELL / فرۆتن"
    else:
        emoji = "⏳"
        text = "WAIT / چاڤەرێ بکە"

    price_text = "N/A" if price is None else str(price)

    return (
        f"📊 {pair}\n\n"
        f"سیگناڵ: {emoji} {text}\n"
        f"نرخ: {price_text}\n"
        f"Expiry: 5 Seconds\n"
        f"هۆکار: {reason}"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "جفتێ دڤێت هەلبژێرە بۆ سیگناڵێ ٥ چرکەیی:",
        reply_markup=main_menu()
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

        await query.message.reply_text("⏳ داتایێ Live دپشکنم...")

        result = await asyncio.to_thread(get_live_signal, pair)
        pair, signal, price, reason = result

        await query.message.reply_text(
            format_signal(pair, signal, price, reason),
            reply_markup=main_menu()
        )

    elif data == "stats":
        await query.message.reply_text(
            "📊 ئامار\n"
            "سیگناڵان هێشتا نەهاتنە تاقیکرن.",
            reply_markup=main_menu()
        )

    elif data == "status":
        await query.message.reply_text(
            "🤖 Bot: Running\n"
            "📡 API: Live stream\n"
            "📈 Pairs: 5\n"
            "⏱️ Expiry: 5 Seconds",
            reply_markup=main_menu()
        )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")

    if not OTCHARTS_API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY missing")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))

    logging.info("Bot started")
    app.run_polling()


if __name__ == "__main__":
    main()
