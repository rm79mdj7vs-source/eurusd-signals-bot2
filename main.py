
import os
import time
import asyncio
import logging

from otcharts import Client
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

VENUE = "otc"
TIMEFRAME = 60
EXPIRY = 30
COOLDOWN = 30

SYMBOLS = [
    "EURUSD_otc",
    "GBPUSD_otc",
    "USDJPY_otc",
    "AUDUSD_otc",
    "BTCUSD_otc",
]

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

client = Client()


def ema(values, period):
    alpha = 2 / (period + 1)
    result = values[0]

    for value in values[1:]:
        result = alpha * value + (1 - alpha) * result
    return result


def analyze(symbol):
    candles = client.candles(
        VENUE,
        symbol,
        tf=TIMEFRAME,
        limit=100,
    )

    if not candles or len(candles) < 60:
        return None

    bars = candles[:-1]
    closes = [float(c.close) for c in bars]

    fast = ema(closes[-30:], 9)
    slow = ema(closes[-60:], 21)

    price = closes[-1]
    momentum = closes[-1] - closes[-4]

    if fast > slow and price > fast and momentum > 0:
        direction = "BUY"

    elif fast < slow and price < fast and momentum < 0:
        direction = "SELL"

    else:
        return None

    return {
        "symbol": symbol,
        "direction": direction,
        "price": price,
    }


def get_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "🟢 BUY",
                callback_data="check_buy",
            ),
            InlineKeyboardButton(
                "🔴 SELL",
                callback_data="check_sell",
            ),
        ],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📊 OTC Signal Bot\n\n"
        "M1 | Expiry 30 Seconds\n"
        "دوگمەیێ بگرە بۆ چێکرنا بازارێ.",
        reply_markup=get_keyboard(),
    )


async def button_click(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    await query.answer()

    now = time.time()
    last = context.user_data.get("last_check", 0)

    if now - last < COOLDOWN:
        await query.message.reply_text(
            "⏳ کەمەکێ چاوەڕێ بکە و دووبارە تاقی بکە."
        )
        return

    context.user_data["last_check"] = now

    await query.message.reply_text(
        "🔍 بازار دچێکەم... کەمەکێ چاوەڕێ بکە."
    )

    results = []

    for symbol in SYMBOLS:
        try:
            signal = await asyncio.to_thread(analyze, symbol)

            if signal:
                results.append(signal)

        except Exception as error:
            logger.error("%s: %s", symbol, error)

    if not results:
        await query.message.reply_text(
            "⏳ نوکە سیگناڵا بەهێز نینە. دەمێ دی تاقی بکە."
        )
        return

    signal = results[0]

    if signal["direction"] == "BUY":
        action = "🟢 BUY بکە"
    else:
        action = "🔴 SELL بکە"

    message = (
        "━━━━━━━━━━━━━━━━━━\n"
        "🚨 سیگناڵێ بەهێز\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"💱 Pair: {signal['symbol']}\n"
        f"📢 {action}\n"
        f"💰 Price: {signal['price']}\n"
        "📊 Timeframe: M1\n"
        "⏳ Expiry: 30 Seconds\n\n"
        "━━━━━━━━━━━━━━━━━━"
    )

    await query.message.reply_text(
        message,
        reply_markup=get_keyboard(),
    )


async def post_init(application):
    logger.info("Button signal bot started")


def main():
    if not BOT_TOKEN or not OTCHARTS_API_KEY:
        raise RuntimeError("Missing API or Telegram token")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_click))

    app.run_polling()


if __name__ == "__main__":
    main()
