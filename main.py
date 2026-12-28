
import os
import hmac
import hashlib
import logging
import threading
import time
from urllib.parse import parse_qsl

from flask import Flask, request, jsonify, send_from_directory
from otcharts import Client

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("OTCHARTS_API_KEY")
WEBAPP_URL = os.getenv("WEBAPP_URL")
PORT = int(os.getenv("PORT", "8080"))

PAIRS = {
    "EUR/USD OTC": "EURUSD_otc",
    "GBP/USD OTC": "GBPUSD_otc",
    "USD/JPY OTC": "USDJPY_otc",
    "AUD/USD OTC": "AUDUSD_otc",
    "BTC/USD OTC": "BTCUSD_otc",
}

web = Flask(__name__)


@web.route("/")
def home():
    return send_from_directory(".", "web_app.html")


def verify_telegram_data(init_data):
    if not BOT_TOKEN or not init_data:
        return False

    try:
        values = dict(parse_qsl(init_data))
        received_hash = values.pop("hash", None)
        auth_date = int(values.get("auth_date", "0"))

        if not received_hash:
            return False

        # Reject old Telegram WebApp data
        if abs(time.time() - auth_date) > 86400:
            return False

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(values.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            BOT_TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        return hmac.compare_digest(
            calculated_hash,
            received_hash
        )

    except Exception:
        logger.exception("Telegram verification failed")
        return False


def ema(values, period):
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)
    result = sum(values[:period]) / period

    for value in values[period:]:
        result = value * multiplier + result * (1 - multiplier)

    return result


def rsi(values, period=14):
    if len(values) <= period:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    recent = changes[-period:]

    gains = [max(x, 0) for x in recent]
    losses = [abs(min(x, 0)) for x in recent]

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def macd(values):
    if len(values) < 35:
        return None, None

    fast = []
    slow = []

    for i in range(1, len(values) + 1):
        fast.append(ema(values[:i], 12))
        slow.append(ema(values[:i], 26))

    macd_line = [
        fast[i] - slow[i]
        for i in range(len(values))
        if fast[i] is not None and slow[i] is not None
    ]

    if len(macd_line) < 9:
        return None, None

    signal_line = ema(macd_line, 9)

    return macd_line[-1], signal_line


def analyze_pair(symbol):
    client = Client()

    bars = client.candles(
        "otc",
        symbol,
        tf=60,
        limit=100
    )

    if not bars or len(bars) < 50:
        return {
            "signal": "NO SIGNAL",
            "reason": "Not enough candles"
        }

    bars = sorted(bars, key=lambda bar: bar.time)

    closes = [float(bar.close) for bar in bars]

    latest_time = int(bars[-1].time)
    current_price = closes[-1]

    # Avoid using a very old candle as a live signal
     candle_age = abs(time.time() - (latest_time - 7200))

    if candle_age > 180:
        return {
            "signal": "NO SIGNAL",
            "reason": "Market data is old",
            "price": current_price,
            "candle_time": latest_time
        }

    ema9 = ema(closes, 9)
    ema21 = ema(closes, 21)
    ema50 = ema(closes, 50)
    rsi_value = rsi(closes, 14)
    macd_value, macd_signal = macd(closes)

    if any(
        value is None
        for value in [
            ema9, ema21, ema50,
            rsi_value, macd_value, macd_signal
        ]
    ):
        return {
            "signal": "NO SIGNAL",
            "reason": "Indicators warming up",
            "price": current_price
        }

    bullish = 0
    bearish = 0

    # Trend confirmation
    if ema9 > ema21 and ema21 > ema50:
        bullish += 1

    if ema9 < ema21 and ema21 < ema50:
        bearish += 1

    # Momentum confirmation
    if macd_value > macd_signal:
        bullish += 1

    if macd_value < macd_signal:
        bearish += 1

    # RSI filter
    if 52 <= rsi_value <= 68:
        bullish += 1

    if 32 <= rsi_value <= 48:
        bearish += 1

    # Latest candle confirmation
    if closes[-1] > closes[-2]:
        bullish += 1

    if closes[-1] < closes[-2]:
        bearish += 1

    signal = "NO SIGNAL"

    if bullish >= 3 and ema9 > ema21 and rsi_value > 50:
        signal = "BUY"

    elif bearish >= 3 and ema9 < ema21 and rsi_value < 50:
        signal = "SELL"

    return {
        "signal": signal,
        "price": current_price,
        "candle_time": latest_time,
        "rsi": round(rsi_value, 2),
        "trend": "UP" if ema9 > ema21 else "DOWN",
        "reason": "Confirmed" if signal != "NO SIGNAL" else "Weak market"
    }


@web.route("/api/signal", methods=["POST"])
def get_signal():
    data = request.get_json(silent=True) or {}

    init_data = data.get("initData", "")
    pair_name = data.get("pair", "")

    if not verify_telegram_data(init_data):
        return jsonify({"error": "Unauthorized"}), 401

    symbol = PAIRS.get(pair_name)

    if not symbol:
        return jsonify({"error": "Invalid pair"}), 400

    try:
        result = analyze_pair(symbol)
        result["pair"] = pair_name
        return jsonify(result)

    except Exception:
        logger.exception("Signal analysis failed")
        return jsonify({
            "error": "API analysis failed"
        }), 500


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not WEBAPP_URL:
        await update.message.reply_text("WEBAPP_URL is missing.")
        return

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📊 Open Signal App",
                web_app=WebAppInfo(url=WEBAPP_URL)
            )
        ]
    ])

    await update.message.reply_text(
        "📊 OTC SIGNAL PRO V2\n\n"
        "دوگمەی خوارێ دابگرە بۆ کردنەڤەیا ئەپێ.",
        reply_markup=keyboard
    )


def run_web():
    web.run(
        host="0.0.0.0",
        port=PORT,
        use_reloader=False
    )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    if not API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY is missing")

    if not WEBAPP_URL:
        raise RuntimeError("WEBAPP_URL is missing")

    threading.Thread(
        target=run_web,
        daemon=True
    ).start()

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))

    logger.info("OTC SIGNAL PRO V2 started")
    app.run_polling()


if __name__ == "__main__":
    main()
