
import os
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)
from otcharts import Client

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

PAIRS = {
    "EURUSD_otc": "EUR/USD",
    "GBPUSD_otc": "GBP/USD",
    "USDJPY_otc": "USD/JPY",
    "AUDUSD_otc": "AUD/USD",
    "BTCUSD_otc": "BTC/USD",
}

TF = 60
EXPIRY = 15

client = Client()

stats = {"BUY": 0, "SELL": 0, "WAIT": 0}


def rsi(values, period=14):
    if len(values) <= period:
        return 50

    gains = []
    losses = []

    for i in range(1, period + 1):
        change = values[-period - 1 + i] - values[-period - 2 + i]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100

    return 100 - (100 / (1 + avg_gain / avg_loss))


def ema(values, period):
    multiplier = 2 / (period + 1)
    result = values[0]

    for value in values[1:]:
        result = (value * multiplier) + (result * (1 - multiplier))

    return result


def analyze(symbol):
    bars = client.candles("otc", symbol, tf=TF, limit=100)

    if len(bars) < 30:
        return "WAIT", None, "داتای کافی نینە"

    # Last candle may still be forming; analyze closed candles only.
    closed = bars[:-1]
    closes = [float(bar.close) for bar in closed]

    price = float(bars[-1].close)

    fast = ema(closes[-9:], 9)
    slow = ema(closes[-21:], 21)
    rsi_value = rsi(closes, 14)

    last = closes[-1]
    previous = closes[-2]

    bullish = fast > slow and last > fast and last > previous
    bearish = fast < slow and last < fast and last < previous

    if bullish and 52 <= rsi_value <= 68:
        return "BUY", price, f"Trend صعودی | RSI {rsi_value:.1f}"

    if bearish and 32 <= rsi_value <= 48:
        return "SELL", price, f"Trend نزولی | RSI {rsi_value:.1f}"

    return "WAIT", price, f"فلتەرێ Strong | RSI {rsi_value:.1f}"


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
        [InlineKeyboardButton("BTC/USD", callback_data="BTCUSD_otc")],
        [
            InlineKeyboardButton("📊 Stats", callback_data="stats"),
            InlineKeyboardButton("🟢 Status", callback_data="status"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 OTC STRONG SIGNAL BOT\n\n"
        "⏱ Timeframe: M1\n"
        "⌛ Expiry: 15 sec\n\n"
        "جوتا هەلبژێرە:",
        reply_markup=main_menu(),
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data

    if data == "stats":
        message = (
            "📊 SIGNAL STATS\n\n"
            f"BUY: {stats['BUY']}\n"
            f"SELL: {stats['SELL']}\n"
            f"WAIT: {stats['WAIT']}"
        )
        await query.edit_message_text(message, reply_markup=main_menu())
        return

    if data == "status":
        await query.edit_message_text(
            "🟢 BOT RUNNING\n"
            "📡 OTCharts API\n"
            "⏱ M1\n"
            "⌛ 15 sec expiry\n"
            "📈 Strong Signal Mode",
            reply_markup=main_menu(),
        )
        return

    if data not in PAIRS:
        return

    symbol = data
    pair_name = PAIRS[symbol]

    await query.edit_message_text(
        f"⏳ شیکارکرنا {pair_name} ...\n"
        "M1 candles دێ هێنە."
    )

    try:
        signal, price, reason = analyze(symbol)
        stats[signal] += 1

        message = (
            f"📊 {pair_name} OTC\n\n"
            f"📡 Signal: {signal}\n"
            f"💰 Price: {price if price is not None else 'N/A'}\n"
            f"⏱ Timeframe: M1\n"
            f"⌛ Expiry: {EXPIRY} sec\n\n"
            f"🧠 Reason: {reason}"
        )

        await query.edit_message_text(
            message,
            reply_markup=main_menu(),
        )

    except Exception as e:
        logging.exception("Signal error")
        await query.edit_message_text(
            f"⚠️ API error\n\n{str(e)[:300]}",
            reply_markup=main_menu(),
        )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    if not OTCHARTS_API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY is missing")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
