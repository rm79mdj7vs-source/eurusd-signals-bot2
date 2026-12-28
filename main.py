
import os
import time
import logging
import asyncio

from otcharts import Client
from telegram.ext import Application, CommandHandler

# SETTINGS
BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

VENUE = "otc"
TIMEFRAME = 300
EXPIRY = 5
SCAN_SECONDS = 10
COOLDOWN = 300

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

last_signal = {}
last_candle = {}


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

    if len(candles) < 50:
        return None

    # Exclude the still-forming candle
    bars = candles[:-1]
    closes = [float(bar.close) for bar in bars]

    fast = ema(closes[-30:], 9)
    slow = ema(closes[-60:], 21)

    recent = closes[-5:]
    previous = closes[-6]

    momentum = recent[-1] - previous

    # Strong BUY filter
    if (
        fast > slow
        and recent[-1] > fast
        and momentum > 0
        and all(recent[i] >= recent[i - 1]
                for i in range(1, len(recent)))
    ):
        direction = "BUY"

    # Strong SELL filter
    elif (
        fast < slow
        and recent[-1] < fast
        and momentum < 0
        and all(recent[i] <= recent[i - 1]
                for i in range(1, len(recent)))
    ):
        direction = "SELL"

    else:
        return None

    candle_time = bars[-1].time

    if last_candle.get(symbol) == candle_time:
        return None

    last_candle[symbol] = candle_time

    return {
        "symbol": symbol,
        "direction": direction,
        "price": recent[-1],
        "time": candle_time,
    }


async def start(update, context):
    await update.message.reply_text(
        "Bot started. Strong BUY / SELL alerts enabled."
    )


async def scan(context):
    for symbol in SYMBOLS:
        try:
            signal = await asyncio.to_thread(
                analyze,
                symbol,
            )

            if not signal:
                continue

            now = time.time()

            if now - last_signal.get(symbol, 0) < COOLDOWN:
                continue

            last_signal[symbol] = now

            direction = signal["direction"]

            if direction == "BUY":
                action = "🟢 BUY بکە"
            else:
                action = "🔴 SELL بکە"

            message = (
                "━━━━━━━━━━━━━━━━━━\n"
                "🚨 سیگناڵێ بەهێز\n"
                "━━━━━━━━━━━━━━━━━━\n\n"
                f"💱 Pair: {symbol}\n\n"
                f"📢 {action}\n\n"
                f"💰 Price: {signal['price']}\n"
                "📊 Timeframe: M5\n"
                "⏳ Expiry: 5 Seconds\n\n"
                "━━━━━━━━━━━━━━━━━━"
            )

            await context.bot.send_message(
                chat_id=CHAT_ID,
                text=message,
            )

        except Exception as error:
            logger.error("%s: %s", symbol, error)


async def post_init(application):
    application.job_queue.run_repeating(
        scan,
        interval=SCAN_SECONDS,
        first=10,
    )


def main():
    if not BOT_TOKEN or not CHAT_ID or not OTCHARTS_API_KEY:
        raise RuntimeError("Missing Railway environment variables")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", start))

    app.run_polling()


if __name__ == "__main__":
    main()
