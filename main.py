
import os
import logging
import asyncio
import requests
from threading import Thread
from flask import Flask, jsonify, send_from_directory
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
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
    "EUR/JPY OTC": "EURJPY_otc",
    "GBP/JPY OTC": "GBPJPY_otc",
    "USD/CHF OTC": "USDCHF_otc",
    "EUR/GBP OTC": "EURGBP_otc",
    "NZD/USD OTC": "NZDUSD_otc",
    "USD/CAD OTC": "USDCAD_otc",
}

TIMEFRAMES = {
    "S5": 5,
    "S15": 15,
    "S30": 30,
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
}

DEFAULT_PAIR = "EUR/USD OTC"
DEFAULT_TF = "M1"

# -----------------------------
# OTC DATA
# -----------------------------

def get_candles(pair, timeframe):
    if not API_KEY:
        raise ValueError("OTCHARTS_API_KEY is missing")

    if pair not in PAIRS:
        raise ValueError("Unknown OTC pair")

    if timeframe not in TIMEFRAMES:
        raise ValueError("Unsupported timeframe")

    response = requests.get(
        "https://otcharts.com/v1/candles",
        params={
            "venue": "otc",
            "symbol": PAIRS[pair],
            "tf": TIMEFRAMES[timeframe],
            "limit": 300,
        },
        headers={
            "Authorization": f"Bearer {API_KEY}"
        },
        timeout=25,
    )

    response.raise_for_status()
    data = response.json()
    candles = data.get("candles", [])

    if len(candles) < 220:
        raise ValueError(
            f"Not enough candles: {len(candles)}"
        )

    return candles


# -----------------------------
# TECHNICAL ANALYSIS
# -----------------------------

def ema(values, period):
    multiplier = 2 / (period + 1)
    result = values[0]

    for value in values[1:]:
        result = (
            value * multiplier
            + result * (1 - multiplier)
        )

    return result


def calculate_rsi(values, period=14):
    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    recent = changes[-period:]

    gains = [
        max(change, 0) for change in recent
    ]
    losses = [
        abs(min(change, 0)) for change in recent
    ]

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def analyze(pair, timeframe):
    candles = get_candles(pair, timeframe)

    # Ignore the candle still forming
    closed = candles[:-1]

    closes = [float(c["close"]) for c in closed]
    highs = [float(c["high"]) for c in closed]
    lows = [float(c["low"]) for c in closed]

    fast = ema(closes[-100:], 50)
    slow = ema(closes[-220:], 200)
    price = closes[-1]

    rsi = calculate_rsi(closes)
    momentum = price - closes[-4]

    recent_high = max(highs[-20:])
    recent_low = min(lows[-20:])

    checks = {
        "Trend": fast > slow,
        "EMA 50/200": price > fast,
        "Momentum": momentum > 0,
        "RSI": 50 < rsi < 70,
        "Timeframe Move": closes[-1] > closes[-2],
        "Price Level": price > (recent_high + recent_low) / 2,
        "Market Data": True,
        "Candle Confirmation": closes[-1] > closes[-2],
    }

    buy_score = sum(checks.values())
    sell_score = len(checks) - buy_score

    if buy_score >= 6:
        signal = "BUY"
    elif sell_score >= 6:
        signal = "SELL"
    else:
        signal = "WAIT"

    return {
        "pair": pair,
        "timeframe": timeframe,
        "signal": signal,
        "price": price,
        "rsi": round(rsi, 2),
        "ema50": round(fast, 6),
        "ema200": round(slow, 6),
        "buy_score": buy_score,
        "sell_score": sell_score,
        "checks": {
            key: bool(value)
            for key, value in checks.items()
        },
        "candle_time": closed[-1]["time"],
    }


# -----------------------------
# TELEGRAM BOT
# -----------------------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        ["/signal", "/pairs"],
        ["/help"],
    ]

    await update.message.reply_text(
        "🤖 GPT TRADE OTC\n\n"
        "Welcome!\n"
        "Pocket Option OTC signal system.\n\n"
        "Use /signal to get a signal.\n"
        "Use /pairs to see available pairs.",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            resize_keyboard=True
        ),
    )


async def pairs_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    message = "📊 AVAILABLE OTC PAIRS\n\n"

    for pair in PAIRS:
        message += f"• {pair}\n"

    await update.message.reply_text(message)


async def signal_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    pair = DEFAULT_PAIR
    timeframe = DEFAULT_TF

    if len(context.args) >= 1:
        symbol = context.args[0].upper()

        for name, code in PAIRS.items():
            if symbol == code.upper():
                pair = name
                break

    if len(context.args) >= 2:
        timeframe = context.args[1].upper()

    await update.message.reply_text(
        f"⏳ Analyzing {pair} ({timeframe})..."
    )

    try:
        result = await asyncio.to_thread(
            analyze, pair, timeframe
        )

        message = (
            f"🤖 GPT TRADE OTC\n\n"
            f"Pair: {result['pair']}\n"
            f"Timeframe: {result['timeframe']}\n"
            f"Signal: {result['signal']}\n"
            f"Price: {result['price']}\n"
            f"RSI: {result['rsi']}\n"
            f"EMA 50: {result['ema50']}\n"
            f"EMA 200: {result['ema200']}\n\n"
            f"BUY checks: {result['buy_score']}/8\n"
            f"SELL checks: {result['sell_score']}/8"
        )

        await update.message.reply_text(message)

    except Exception as error:
        logger.exception("Signal error")
        await update.message.reply_text(
            f"⚠️ Data error: {str(error)}"
        )


async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    await update.message.reply_text(
        "/start - Start bot\n"
        "/pairs - Show OTC pairs\n"
        "/signal - Analyze default pair\n\n"
        "Example:\n"
        "/signal EURUSD_otc M1"
    )


# -----------------------------
# WEB DASHBOARD
# -----------------------------

dashboard = Flask(
    __name__,
    static_folder=".",
    static_url_path=""
)


@dashboard.route("/")
def home():
    return send_from_directory(".", "index.html")


@dashboard.route("/health")
def health():
    return jsonify({
        "status": "running",
        "dashboard": "GPT TRADE OTC"
    })


@dashboard.route("/api/signal")
def dashboard_signal():
    from flask import request

    pair = request.args.get("pair", DEFAULT_PAIR)
    timeframe = request.args.get("tf", DEFAULT_TF)

    try:
        result = analyze(pair, timeframe)
        return jsonify(result)

    except Exception as error:
        logger.exception("Dashboard error")
        return jsonify({
            "error": str(error),
            "signal": "WAIT"
        }), 400


def run_dashboard():
    port = int(os.getenv("PORT", "8080"))

    dashboard.run(
        host="0.0.0.0",
        port=port,
        use_reloader=False,
        threaded=True
    )


# -----------------------------
# START EVERYTHING
# -----------------------------

def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    if not API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY is missing")

    Thread(
        target=run_dashboard,
        daemon=True
    ).start()

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )
    application.add_handler(
        CommandHandler("pairs", pairs_command)
    )
    application.add_handler(
        CommandHandler("signal", signal_command)
    )
    application.add_handler(
        CommandHandler("help", help_command)
    )

    logger.info("GPT TRADE OTC starting")

    application.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
