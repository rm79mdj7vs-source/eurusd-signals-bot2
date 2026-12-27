import os
import logging
import asyncio
from datetime import datetime

from otcharts import Client
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes
)

# ================= SETTINGS =================

BOT_TOKEN = os.getenv("BOT_TOKEN")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

VENUE = "otc"
TIMEFRAME = 60

SYMBOLS = {
    "EUR/USD": "EURUSD_otc",
    "GBP/USD": "GBPUSD_otc",
    "USD/JPY": "USDJPY_otc",
    "AUD/USD": "AUDUSD_otc",
    "BTC/USD": "BTCUSD_otc"
}

EMA_FAST = 9
EMA_SLOW = 21
RSI_PERIOD = 14

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)

client = Client()


# ================= MENU =================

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


# ================= INDICATORS =================

def calculate_ema(values, period):
    if len(values) < period:
        return None

    ema = sum(values[:period]) / period
    multiplier = 2 / (period + 1)

    for value in values[period:]:
        ema = (value - ema) * multiplier + ema

    return ema


def calculate_rsi(values, period=14):
    if len(values) <= period:
        return None

    gains = []
    losses = []

    for i in range(1, len(values)):
        change = values[i] - values[i - 1]

        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


# ================= SIGNAL =================

def get_signal(pair):
    symbol = SYMBOLS[pair]

    try:
        candles = client.candles(
            VENUE,
            symbol,
            tf=TIMEFRAME,
            limit=100
        )

        if not candles or len(candles) < 30:
            return pair, "WAIT", None, "داتای کافی نینە"

        closes = [float(c.close) for c in candles]

        ema_fast = calculate_ema(closes, EMA_FAST)
        ema_slow = calculate_ema(closes, EMA_SLOW)
        rsi = calculate_rsi(closes, RSI_PERIOD)

        price = closes[-1]

        if ema_fast is None or ema_slow is None or rsi is None:
            return pair, "WAIT", price, "داتای کافی نینە"

        if ema_fast > ema_slow and 52 <= rsi <= 68:
            signal = "BUY"

        elif ema_fast < ema_slow and 32 <= rsi <= 48:
            signal = "SELL"

        else:
            signal = "WAIT"

        return pair, signal, price, f"EMA + RSI | RSI: {rsi:.1f}"

    except Exception as e:
        logging.exception("Signal error for %s", pair)
        return pair, "WAIT", None, "کێشە د API دا"


# ================= SIGNAL MESSAGE =================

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

    if price is None:
        price_text = "N/A"
    else:
        price_text = f"{price:.5f}"

    return (
        f"📊 {pair}\n\n"
        f"سیگناڵ: {emoji} {text}\n"
        f"نرخ: {price_text}\n"
        f"هۆکار: {reason}\n\n"
        f"⏱️ تایم فریم: 1 خولەک"
    )


# ================= START =================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "سڵاو! 🤖\n"
        "جفتێ دڤێت هەلبژێرە بۆ وەرگرتنا سیگناڵێ:",
        reply_markup=main_menu()
    )


# ================= BUTTONS =================

async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    data = query.data

    if data.startswith("pair_"):
        pair = data.replace("pair_", "", 1)

        if pair not in SYMBOLS:
            await query.message.reply_text("جفت نەهاتە دیتن.")
            return

        await query.message.reply_text("⏳ سیگناڵ دێ هێتە ئامادەکرن...")

        result = await asyncio.to_thread(get_signal, pair)
        pair, signal, price, reason = result

        await query.message.reply_text(
            format_signal(pair, signal, price, reason),
            reply_markup=main_menu()
        )

    elif data == "stats":
        await query.message.reply_text(
            "📊 ئامار\n"
            "بوت چالاکە.\n"
            "ئامارێ بردن و زەرەر هێشتا نەهاتە پشکنین.",
            reply_markup=main_menu()
        )

    elif data == "status":
        await query.message.reply_text(
            "🤖 دۆخێ بوت: چالاک\n"
            "📡 API: دەمێ سیگناڵێ داوا بکەی دێ هێتە پشکنین\n"
            "📈 جفت: 5",
            reply_markup=main_menu()
        )

    elif data == "menu":
        await query.message.reply_text(
            "جفتێ هەلبژێرە:",
            reply_markup=main_menu()
        )


# ================= RUN =================

def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN لە Railway Variables دا نینە")

    if not OTCHARTS_API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY لە Railway Variables دا نینە")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))

    logging.info("Bot started")

    app.run_polling()


if __name__ == "__main__":
    main()
