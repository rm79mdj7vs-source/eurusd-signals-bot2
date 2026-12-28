import os
import hmac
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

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

        if not received_hash:
            return False

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(values.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            BOT_TOKEN.encode(),
            "sha256"
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            "sha256"
        ).hexdigest()

        return hmac.compare_digest(
            calculated_hash,
            received_hash
        )

    except Exception:
        logger.exception("Telegram verification error")
        return False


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

    gains = [max(x, 0) for x in recent]
    losses = [abs(min(x, 0)) for x in recent]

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

    closes = [
        float(bar.close)
        for bar in bars
    ]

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


@web.route("/api/signal", methods=["POST"])
def get_signal():
    data = request.get_json(silent=True) or {}

    init_data = data.get("initData", "")
    pair_name = data.get("pair", "")

    if not verify_telegram_data(init_data):
        return jsonify({
            "error": "Unauthorized"
        }), 401

    symbol = PAIRS.get(pair_name)

    if not symbol:
        return jsonify({
            "error": "Invalid pair"
        }), 400

    try:
        signal = analyze_pair(symbol)

        return jsonify({
            "signal": signal,
            "pair": pair_name
        })

    except Exception:
        logger.exception("Signal analysis failed")

        return jsonify({
            "error": "Analysis unavailable"
        }), 500


async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not WEBAPP_URL:
        await update.message.reply_text(
            "WEBAPP_URL is missing."
        )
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
        "📊 OTC SIGNAL\n\n"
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

    app.add_handler(
        CommandHandler("start", start)
    )

    logger.info("OTC Mini App Bot Started")

    app.run_polling()


if __name__ == "__main__":
    main()
