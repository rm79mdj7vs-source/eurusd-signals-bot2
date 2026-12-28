import os
import time
import hmac
import hashlib
import logging
import threading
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

# ================= SETTINGS =================

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("OTCHARTS_API_KEY")
WEBAPP_URL = os.getenv("WEBAPP_URL")
PORT = int(os.getenv("PORT", "8080"))

VENUE = "otc"
TIMEFRAME = 60
EXPIRY = 30

PAIRS = {
    "EURUSD_otc": "EUR/USD OTC",
    "GBPUSD_otc": "GBP/USD OTC",
    "USDJPY_otc": "USD/JPY OTC",
    "AUDUSD_otc": "AUD/USD OTC",
    "BTCUSD_otc": "BTC/USD OTC",
}

app = Flask(__name__)
client = Client()


# ================= WEB APP =================

@app.route("/")
def home():
    return send_from_directory(".", "web_app.html")


@app.route("/health")
def health():
    return jsonify({
        "status": "running",
        "api_key": bool(API_KEY),
    })


# ================= TELEGRAM DATA CHECK =================

def verify_telegram_data(init_data):
    if not BOT_TOKEN or not init_data:
        return False

    try:
        data = dict(parse_qsl(init_data))
        received_hash = data.pop("hash", None)

        if not received_hash:
            return False

        auth_date = int(data.get("auth_date", "0"))

        if time.time() - auth_date > 86400:
            return False

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(data.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            BOT_TOKEN.encode(),
            hashlib.sha256,
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        return hmac.compare_digest(
            calculated_hash,
            received_hash,
        )

    except Exception:
        logger.exception("Telegram validation error")
        return False


# ================= INDICATORS =================

def ema(values, period):
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)
    result = sum(values[:period]) / period

    for value in values[period:]:
        result = (value * multiplier) + (
            result * (1 - multiplier)
        )

    return result


def rsi(values, period=14):
    if len(values) <= period:
        return None

    gains = []
    losses = []

    for i in range(1, len(values)):
        change = values[i] - values[i - 1]

        gains.append(max(change, 0))
        losses.append(abs(min(change, 0)))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss

    return 100 - (100 / (1 + rs))


# ================= CANDLE DATA =================

def get_value(bar, name):
    if isinstance(bar, dict):
        return bar.get(name)

    return getattr(bar, name, None)


def get_timestamp(value):
    if value is None:
        return None

    if hasattr(value, "timestamp"):
        return value.timestamp()

    try:
        return float(value)
    except (ValueError, TypeError):
        pass

    try:
        from datetime import datetime

        return datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        ).timestamp()

    except Exception:
        return None


# ================= SIGNAL ANALYSIS =================

def analyze_pair(symbol):
    if not API_KEY:
        return {
            "signal": "ERROR",
            "reason": "OTCHARTS_API_KEY is missing",
        }

    try:
        bars = client.candles(
            VENUE,
            symbol,
            tf=TIMEFRAME,
            limit=100,
        )

        if not bars or len(bars) < 50:
            return {
                "signal": "NO SIGNAL",
                "reason": "Not enough candle data",
            }

        bars = sorted(
            bars,
            key=lambda bar: get_timestamp(
                get_value(bar, "time")
            ) or 0,
        )

        closes = []

        for bar in bars:
            close = get_value(bar, "close")

            if close is not None:
                closes.append(float(close))

        if len(closes) < 50:
            return {
                "signal": "NO SIGNAL",
                "reason": "Invalid candle data",
            }

        price = closes[-1]

        ema9 = ema(closes, 9)
        ema21 = ema(closes, 21)
        ema50 = ema(closes, 50)
        rsi14 = rsi(closes, 14)

        if None in (ema9, ema21, ema50, rsi14):
            return {
                "signal": "NO SIGNAL",
                "reason": "Indicators unavailable",
            }

        bullish = 0
        bearish = 0

        if ema9 > ema21:
            bullish += 1
        else:
            bearish += 1

        if ema21 > ema50:
            bullish += 1
        else:
            bearish += 1

        if price > ema9:
            bullish += 1
        else:
            bearish += 1

        if rsi14 > 50:
            bullish += 1
        else:
            bearish += 1

        if rsi14 > 70 or rsi14 < 30:
            signal = "NO SIGNAL"
            reason = "RSI extreme - wait"
        elif bullish >= 4:
            signal = "BUY"
            reason = "Bullish trend confirmation"
        elif bearish >= 4:
            signal = "SELL"
            reason = "Bearish trend confirmation"
        else:
            signal = "NO SIGNAL"
            reason = "Market direction unclear"

        return {
            "signal": signal,
            "price": round(price, 5),
            "rsi": round(rsi14, 2),
            "trend": (
                "BULLISH"
                if bullish > bearish
                else "BEARISH"
                if bearish > bullish
                else "NEUTRAL"
            ),
            "reason": reason,
            "timeframe": "M1",
            "expiry": EXPIRY,
        }

    except Exception as error:
        logger.exception("OTCharts analysis failed")

        return {
            "signal": "ERROR",
            "reason": str(error),
        }


# ================= API =================

@app.route("/api/signal", methods=["POST"])
def get_signal():
    try:
        data = request.get_json(silent=True) or {}

        init_data = data.get("initData", "")
        pair = data.get("pair", "")

        if not verify_telegram_data(init_data):
            return jsonify({
                "signal": "ERROR",
                "reason": "Telegram validation failed",
            }), 401

        if pair not in PAIRS:
            return jsonify({
                "signal": "ERROR",
                "reason": "Invalid pair",
            }), 400

        result = analyze_pair(pair)

        return jsonify(result)

    except Exception:
        logger.exception("Signal API failed")

        return jsonify({
            "signal": "ERROR",
            "reason": "Internal server error",
        }), 500


# ================= TELEGRAM BOT =================

async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    keyboard = [
        [
            InlineKeyboardButton(
                "📊 Open Signal App",
                web_app=WebAppInfo(url=WEBAPP_URL),
            )
        ]
    ]

    await update.message.reply_text(
        "🚀 OTC SIGNAL BOT\n\n"
        "📈 Timeframe: M1\n"
        "⏱ Expiry: 30 Seconds\n"
        "💹 Select pair inside the app\n\n"
        "Press the button below:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ================= START SERVER =================

def run_flask():
    app.run(
        host="0.0.0.0",
        port=PORT,
        debug=False,
        use_reloader=False,
    )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    if not API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY is missing")

    if not WEBAPP_URL:
        raise RuntimeError("WEBAPP_URL is missing")

    threading.Thread(
        target=run_flask,
        daemon=True,
    ).start()

    bot = Application.builder().token(BOT_TOKEN).build()

    bot.add_handler(CommandHandler("start", start))

    logger.info("Bot starting...")

    bot.run_polling()


if __name__ == "__main__":
    main()
