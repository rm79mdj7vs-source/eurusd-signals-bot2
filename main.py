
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
log = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

# Settings
VENUE = "otc"
TIMEFRAME = 60       # M1 = 60 seconds
EXPIRY = 30         # 30 seconds
EMA_FAST = 9
EMA_SLOW = 21
RSI_PERIOD = 14

PAIRS = {
    "EURUSD_otc": "EUR/USD",
    "GBPUSD_otc": "GBP/USD",
    "USDJPY_otc": "USD/JPY",
    "AUDUSD_otc": "AUD/USD",
    "BTCUSD_otc": "BTC/USD",
}

client = Client()

stats = {
    "BUY": 0,
    "SELL": 0,
    "WAIT": 0,
}


def ema(values, period):
    multiplier = 2 / (period + 1)
    result = values[0]

    for value in values[1:]:
        result = value * multiplier + result * (1 - multiplier)

    return result


def calculate_rsi(values, period=14):
    if len(values) < period + 1:
        return 50.0

    changes = [
        values[i] - values[i - 1]
        for i in range(len(values) - period, len(values))
    ]

    gains = [max(change, 0) for change in changes]
    losses = [max(-change, 0) for change in changes]

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def analyze(symbol):
    bars = client.candles(
        VENUE,
        symbol,
        tf=TIMEFRAME,
        limit=100
    )

    if len(bars) < 30:
        return "WAIT", None, "داتای کافی نینە"

    # Ignore the latest candle because it may still be forming
    closed_bars = bars[:-1]
    closes = [float(bar.close) for bar in closed_bars]

    current_price = float(bars[-1].close)

    fast = ema(closes[-EMA_FAST:], EMA_FAST)
    slow = ema(closes[-EMA_SLOW:], EMA_SLOW)
    rsi_value = calculate_rsi(closes, RSI_PERIOD)

    last_close = closes[-1]
    previous_close = closes[-2]

    bullish = (
        fast > slow
        and last_close > fast
        and last_close > previous_close
    )

    bearish = (
        fast < slow
        and last_close < fast
        and last_close < previous_close
    )

    # Strong signal filters
    if bullish and 52 <= rsi_value <= 68:
        return "BUY", current_price, f"Trend صعودی | RSI {rsi_value:.1f}"

    if bearish and 32 <= rsi_value <= 48:
        return "SELL", current_price, f"Trend نزولی | RSI {rsi_value:.1f}"

    return "WAIT", current_price, f"سیگناڵێ Strong نینە | RSI {rsi_value:.1f}"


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
            InlineKeyboardButton("🟢 Status", callback_data="status"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 OTC STRONG SIGNAL BOT\n\n"
        "⏱ Timeframe: M1\n"
        "⌛ Expiry: 30 Seconds\n"
        "📡 OTC Market Data\n\n"
        "جوتا هەلبژێرە:",
        reply_markup=menu(),
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data

    if data == "stats":
        await query.edit_message_text(
            "📊 SIGNAL STATS\n\n"
            f"🟢 BUY: {stats['BUY']}\n"
            f"🔴 SELL: {stats['SELL']}\n"
            f"⏳ WAIT: {stats['WAIT']}\n\n"
            "ئەم ژمارانە سیگناڵان دژمێرن، نە قازانج.",
            reply_markup=menu(),
        )
        return

    if data == "status":
        await query.edit_message_text(
            "🟢 BOT STATUS\n\n"
            "Bot: Running\n"
            "API: OTCharts\n"
            "Market: OTC\n"
            "Timeframe: M1\n"
            "Expiry: 30 sec\n"
            "Strategy: Strong Signal",
            reply_markup=menu(),
        )
        return

    if data not in PAIRS:
        return

    pair = PAIRS[data]

    await query.edit_message_text(
        f"⏳ شیکارکرنا {pair} ...\n"
        "M1 داتای بازار دێ هێنە."
    )

    try:
        signal, price, reason = analyze(data)
        stats[signal] += 1

        if signal == "BUY":
            icon = "🟢"
            action = "کڕین"
        elif signal == "SELL":
            icon = "🔴"
            action = "فرۆتن"
        else:
            icon = "⏳"
            action = "چاڤەرێکرن"

        message = (
            f"📊 {pair} OTC\n\n"
            f"{icon} Signal: {signal}\n"
            f"📍 Action: {action}\n"
            f"💰 Price: {price if price is not None else 'N/A'}\n\n"
            f"⏱ Timeframe: M1\n"
            f"⌛ Expiry: {EXPIRY} sec\n\n"
            f"🧠 Reason: {reason}"
        )

        await query.edit_message_text(
            message,
            reply_markup=menu(),
        )

    except Exception:
        log.exception("Signal API error")
        await query.edit_message_text(
            "⚠️ API Error\n\n"
            "داتای بازار نەهاتە. API Key و Symbol چێک بکە.",
            reply_markup=menu(),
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
