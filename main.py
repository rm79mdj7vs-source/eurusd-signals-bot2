
import os
import time
import asyncio
import logging

from otcharts import Client
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)

# ========== SETTINGS ==========

BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

VENUE = "otc"

# M1 = 60 seconds
TIMEFRAME = 60

# Expiry = 30 seconds
EXPIRY = 30

# Request candles once every 60 seconds
SCAN_SECONDS = 60

# Avoid repeated signals
COOLDOWN_SECONDS = 180

SYMBOLS = [
    "EURUSD_otc",
    "GBPUSD_otc",
    "USDJPY_otc",
    "AUDUSD_otc",
    "BTCUSD_otc",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

logger = logging.getLogger(__name__)

client = Client()

last_signal_time = {}
last_candle_signal = {}


# ========== EMA ==========

def calculate_ema(values, period):
    alpha = 2 / (period + 1)
    result = values[0]

    for value in values[1:]:
        result = alpha * value + (1 - alpha) * result

    return result


# ========== ANALYSIS ==========

def analyze_market(symbol):

    candles = client.candles(
        VENUE,
        symbol,
        tf=TIMEFRAME,
        limit=100,
    )

    if not candles or len(candles) < 60:
        return None

    # Use closed candles only
    bars = candles[:-1]

    closes = [float(c.close) for c in bars]

    fast = calculate_ema(closes[-30:], 9)
    slow = calculate_ema(closes[-60:], 21)

    price = closes[-1]

    momentum = closes[-1] - closes[-4]

    # BUY
    if (
        fast > slow
        and price > fast
        and momentum > 0
    ):
        direction = "BUY"

    # SELL
    elif (
        fast < slow
        and price < fast
        and momentum < 0
    ):
        direction = "SELL"

    else:
        return None

    candle_time = bars[-1].time

    # No duplicate signal on same candle
    if last_candle_signal.get(symbol) == candle_time:
        return None

    last_candle_signal[symbol] = candle_time

    return {
        "symbol": symbol,
        "direction": direction,
        "price": price,
        "candle_time": candle_time,
    }


# ========== TELEGRAM ==========

async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    await update.message.reply_text(
        "Bot is running.\n"
        "M1 | Expiry 30 seconds\n"
        "Automatic BUY / SELL signals enabled."
    )


async def send_signal(context, signal):

    symbol = signal["symbol"]

    now = time.time()

    if now - last_signal_time.get(symbol, 0) < COOLDOWN_SECONDS:
        return

    last_signal_time[symbol] = now

    if signal["direction"] == "BUY":
        action = "🟢 BUY بکە"
    else:
        action = "🔴 SELL بکە"

    message = (
        "━━━━━━━━━━━━━━━━━━\n"
        "🚨 OTC SIGNAL\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"💱 Pair: {symbol}\n"
        f"📢 {action}\n"
        f"💰 Price: {signal['price']}\n\n"
        "📊 Timeframe: M1\n"
        "⏳ Expiry: 30 Seconds\n"
        "━━━━━━━━━━━━━━━━━━"
    )

    await context.bot.send_message(
        chat_id=CHAT_ID,
        text=message,
    )


# ========== SCAN ==========

async def scan_market(context):

    for symbol in SYMBOLS:

        try:
            signal = await asyncio.to_thread(
                analyze_market,
                symbol,
            )

            if signal:
                logger.info(
                    "%s SIGNAL: %s",
                    symbol,
                    signal["direction"],
                )

                await send_signal(context, signal)

        except Exception as error:
            logger.error(
                "Market error %s: %s",
                symbol,
                error,
            )


# ========== START ==========

async def post_init(application):

    application.job_queue.run_repeating(
        scan_market,
        interval=SCAN_SECONDS,
        first=10,
        name="market_scan",
    )

    logger.info("Automatic M1 signal scanner started")


def main():

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")

    if not CHAT_ID:
        raise RuntimeError("CHAT_ID missing")

    if not OTCHARTS_API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY missing")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", start))

    logger.info("Bot starting")

    app.run_polling()


if __name__ == "__main__":
    main()
