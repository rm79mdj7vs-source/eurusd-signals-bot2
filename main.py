
import os
import logging
import asyncio

from otcharts import Client
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("OTCHARTS_API_KEY")

PAIRS = {
    "EUR/USD OTC": "EURUSD_otc",
    "GBP/USD OTC": "GBPUSD_otc",
    "USD/JPY OTC": "USDJPY_otc",
    "AUD/USD OTC": "AUDUSD_otc",
    "BTC/USD OTC": "BTCUSD_otc",
}


def get_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"📊 {name}",
                callback_data=f"PAIR:{name}"
            )
        ]
        for name in PAIRS
    ])


def calculate_ema(values, period):
    multiplier = 2 / (period + 1)
    ema = values[0]

    for value in values[1:]:
        ema = value * multiplier + ema * (1 - multiplier)

    return ema


def calculate_rsi(values, period=14):
    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    recent = changes[-period:]

    gains = [max(change, 0) for change in recent]
    losses = [abs(min(change, 0)) for change in recent]

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def analyze_pair(symbol):
    client = Client()

    bars = client.candles(
        "otc",
        symbol,
        tf=60,
        limit=100
    )

    if not bars or len(bars) < 30:
        return None

    closes = [float(bar.close) for bar in bars]

    ema9 = calculate_ema(closes, 9)
    ema21 = calculate_ema(closes, 21)
    rsi = calculate_rsi(closes)

    if (
        ema9 > ema21
        and 52 <= rsi <= 68
        and closes[-1] > closes[-2]
    ):
        return "BUY"

    if (
        ema9 < ema21
        and 32 <= rsi <= 48
        and closes[-1] < closes[-2]
    ):
        return "SELL"

    return None


async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    await update.message.reply_text(
        "جوتەکێ هەڵبژێرە:",
        reply_markup=get_keyboard()
    )


async def pair_selected(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    pair_name = query.data.replace("PAIR:", "")
    symbol = PAIRS.get(pair_name)

    if not symbol:
        return

    try:
        signal = await asyncio.to_thread(
            analyze_pair,
            symbol
        )

        if signal in ("BUY", "SELL"):
            await query.message.reply_text(signal)

    except Exception:
        logger.exception(
            "Signal analysis failed for %s",
            pair_name
        )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    if not API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY is missing")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))

    app.add_handler(
        CallbackQueryHandler(
            pair_selected,
            pattern=r"^PAIR:"
        )
    )

    logger.info("Bot started")
    app.run_polling()


if __name__ == "__main__":
    main()
