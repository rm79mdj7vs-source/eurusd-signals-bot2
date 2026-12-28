import os
import time
import hmac
import hashlib
import logging
import threading
from urllib.parse import parse_qsl

from flask import Flask, request, jsonify, send_from_directory
from otcharts import Client

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, ContextTypes

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("OTCHARTS_API_KEY")
WEBAPP_URL = os.getenv("WEBAPP_URL")
PORT = int(os.getenv("PORT", "8080"))

PAIRS = {
    "EURUSD_otc": "EUR/USD OTC",
    "GBPUSD_otc": "GBP/USD OTC",
    "USDJPY_otc": "USD/JPY OTC",
    "AUDUSD_otc": "AUD/USD OTC",
    "BTCUSD_otc": "BTC/USD OTC",
}

PAIR_ALIASES = {
    "EUR/USD OTC": "EURUSD_otc",
    "GBP/USD OTC": "GBPUSD_otc",
    "USD/JPY OTC": "USDJPY_otc",
    "AUD/USD OTC": "AUDUSD_otc",
    "BTC/USD OTC": "BTCUSD_otc",
}

app = Flask(__name__)
client = Client()


@app.route("/")
def home():
    return send_from_directory(".", "web_app.html")


@app.route("/health")
def health():
    return jsonify({"status": "running"})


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

        check_string = "\n".join(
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
            check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        return hmac.compare_digest(
            calculated_hash,
            received_hash,
        )

    except Exception:
        logger.exception("Telegram validation failed")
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

    gains = [max(x, 0) for x in changes]
    losses = [abs(min(x, 0)) for x in changes]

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
    return 100 - 100 / (1 + rs)


def get_field(bar, field):
    if isinstance(bar, dict):
        return bar.get(field)

    return getattr(bar, field, None)


def analyze_pair(symbol):
    try:
        bars = client.candles(
            "otc",
            symbol,
            tf=60,
            limit=100,
        )

        if not bars or len(bars) < 50:
            return {
                "signal": "NO SIGNAL",
                "reason": "Not enough candle data",
            }

        closes = []

        for bar in bars:
            close = get_field(bar, "close")

            if close is not None:
                closes.append(float(close))

        if len(closes) < 50:
            return {
                "signal": "NO SIGNAL",
                "reason": "Invalid candle data",
            }

        price = closes[-1]

        e9 = ema(closes, 9)
        e21 = ema(closes, 21)
        e50 = ema(closes, 50)
        r = rsi(closes)

        if None in (e9, e21, e50, r):
            return {
                "signal": "NO SIGNAL",
                "reason": "Indicators unavailable",
            }

        bullish = 0
        bearish = 0

        bullish += int(e9 > e21)
        bearish += int(e9 < e21)

        bullish += int(e21 > e50)
        bearish += int(e21 < e50)

        bullish += int(price > e9)
        bearish += int(price < e9)

        bullish += int(r > 50)
        bearish += int(r < 50)

        if r >= 70 or r <= 30:
            signal = "NO SIGNAL"
            reason = "RSI extreme"
        elif bullish >= 4:
            signal = "BUY"
            reason = "Bullish trend"
        elif bearish >= 4:
            signal = "SELL"
            reason = "Bearish trend"
        else:
            signal = "NO SIGNAL"
            reason = "Market unclear"

        return {
            "signal": signal,
            "price": round(price, 5),
            "rsi": round(r, 2),
            "trend": "BULLISH" if bullish > bearish else "BEARISH",
            "reason": reason,
            "timeframe": "M1",
            "expiry": 30,
        }

    except Exception as error:
        logger.exception("OTCharts error")
        return {
            "signal": "ERROR",
            "reason": str(error),
        }


@app.route("/api/signal", methods=["POST"])
def get_signal():
    data = request.get_json(silent=True) or {}

    init_data = data.get("initData", "")
    pair = data.get("pair", "")

    if not verify_telegram_data(init_data):
        return jsonify({
            "signal": "ERROR",
            "reason": "Telegram validation failed",
        }), 401

    pair = PAIR_ALIASES.get(pair, pair)

    if pair not in PAIRS:
        return jsonify({
            "signal": "ERROR",
            "reason": "Invalid pair: " + str(pair),
        }), 400

    return jsonify(analyze_pair(pair))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[
        InlineKeyboardButton(
            "📊 Open Signal App",
            web_app=WebAppInfo(url=WEBAPP_URL),
        )
    ]]

    await update.message.reply_text(
        "🚀 OTC SIGNAL BOT\n\n"
        "Timeframe: M1\n"
        "Expiry: 30 Seconds\n\n"
        "Press below to open the app.",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


def run_flask():
    app.run(
        host="0.0.0.0",
        port=PORT,
        debug=False,
        use_reloader=False,
    )


def main():
    if not BOT_TOKEN or not API_KEY or not WEBAPP_URL:
        raise RuntimeError("Missing Railway environment variables")

    threading.Thread(
        target=run_flask,
        daemon=True,
    ).start()

    bot = Application.builder().token(BOT_TOKEN).build()
    bot.add_handler(CommandHandler("start", start))

    logger.info("Bot starting")
    bot.run_polling()


if __name__ == "__main__":
    main()
