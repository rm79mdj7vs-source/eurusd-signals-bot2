import os
import logging
import threading
from datetime import datetime, timezone

from flask import Flask, jsonify, send_from_directory, request
from otcharts import Client
from telegram import Update, ReplyKeyboardMarkup, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, ContextTypes

# -------------------- Configuration --------------------
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY", "").strip()

# API Lite on Pocket Option OTC allows up to five instruments.
PAIRS = {
    "EUR/USD OTC": "EURUSD_otc",
    "GBP/USD OTC": "GBPUSD_otc",
    "USD/JPY OTC": "USDJPY_otc",
    "AUD/USD OTC": "AUDUSD_otc",
    "EUR/JPY OTC": "EURJPY_otc",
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("gpt_trade_otc")

app = Flask(__name__, static_folder=".", static_url_path="")
_client = None
_client_lock = threading.Lock()


def otc_client():
    global _client
    if not OTCHARTS_API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY is missing in Railway Variables.")
    with _client_lock:
        if _client is None:
            # Client reads OTCHARTS_API_KEY from the environment.
            _client = Client()
        return _client


def value(bar, name):
    if isinstance(bar, dict):
        return bar.get(name)
    return getattr(bar, name, None)


def ema(values, period):
    if len(values) < period:
        return None
    alpha = 2.0 / (period + 1)
    result = sum(values[:period]) / period
    for item in values[period:]:
        result = item * alpha + result * (1 - alpha)
    return result


def rsi(values, period=14):
    if len(values) <= period:
        return None
    gains, losses = [], []
    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def macd(values, fast_period=12, slow_period=26, signal_period=9):
    if len(values) < slow_period + signal_period:
        return None, None
    fast_values, slow_values = [], []
    for end in range(1, len(values) + 1):
        fast_values.append(ema(values[:end], fast_period))
        slow_values.append(ema(values[:end], slow_period))
    line = [f - s for f, s in zip(fast_values, slow_values) if f is not None and s is not None]
    if len(line) < signal_period:
        return None, None
    return line[-1], ema(line, signal_period)


def get_candles(symbol, timeframe):
    client = otc_client()
    # OTCharts Python client: venue='otc' is the Pocket Option OTC book.
    bars = list(client.candles("otc", symbol, tf=timeframe, limit=260))
    if len(bars) < 60:
        raise RuntimeError(f"Not enough candle history returned ({len(bars)} bars).")
    return bars


def analyze(pair_label, timeframe_label):
    if pair_label not in PAIRS:
        raise ValueError("Unknown OTC pair.")
    if timeframe_label not in TIMEFRAMES:
        raise ValueError("Unsupported timeframe.")

    bars = get_candles(PAIRS[pair_label], TIMEFRAMES[timeframe_label])
    # The final candle may still be forming; use only closed candles.
    closed = bars[:-1]
    closes = [float(value(bar, "close")) for bar in closed]
    highs = [float(value(bar, "high")) for bar in closed]
    lows = [float(value(bar, "low")) for bar in closed]

    fast = ema(closes, 50)
    slow = ema(closes, 200)
    ema20 = ema(closes, 20)
    current = closes[-1]
    previous = closes[-2]
    momentum = current - closes[-4]
    current_rsi = rsi(closes, 14)
    macd_line, macd_signal = macd(closes)

    checks = [
        ("EMA 50 above EMA 200", fast is not None and slow is not None and fast > slow,
         fast is not None and slow is not None and fast < slow),
        ("Price above EMA 50", fast is not None and current > fast,
         fast is not None and current < fast),
        ("Price above EMA 20", ema20 is not None and current > ema20,
         ema20 is not None and current < ema20),
        ("RSI momentum", current_rsi is not None and 50 < current_rsi < 70,
         current_rsi is not None and 30 < current_rsi < 50),
        ("Recent momentum", momentum > 0, momentum < 0),
        ("Last candle direction", current > previous, current < previous),
        ("Price near recent high/low", current >= max(highs[-10:]),
         current <= min(lows[-10:])),
        ("Short trend confirmation", closes[-1] > closes[-5],
         closes[-1] < closes[-5]),
        ("MACD confirmation", macd_line is not None and macd_signal is not None and macd_line > macd_signal,
         macd_line is not None and macd_signal is not None and macd_line < macd_signal),
    ]
    buy_score = sum(1 for _, buy, _ in checks if buy)
    sell_score = sum(1 for _, _, sell in checks if sell)

    if buy_score >= 6 and buy_score - sell_score >= 3 and current_rsi is not None and current_rsi < 75:
        signal = "BUY"
    elif sell_score >= 6 and sell_score - buy_score >= 3 and current_rsi is not None and current_rsi > 25:
        signal = "SELL"
    else:
        signal = "WAIT"

    # Confirm the signal against one higher timeframe before issuing BUY/SELL.
    higher_tf = {"S5": 60, "S15": 60, "S30": 60, "M1": 300, "M5": 900, "M15": 1800, "M30": 1800}[timeframe_label]
    higher_bars = get_candles(PAIRS[pair_label], higher_tf)
    higher_closes = [float(value(bar, "close")) for bar in higher_bars[:-1]]
    higher_ema20 = ema(higher_closes, 20)
    higher_ema50 = ema(higher_closes, 50)
    higher_rsi = rsi(higher_closes, 14)
    if higher_ema20 is None or higher_ema50 is None or higher_rsi is None:
        higher_direction = "WAIT"
    elif higher_ema20 > higher_ema50 and higher_closes[-1] > higher_ema20 and higher_rsi > 50:
        higher_direction = "BUY"
    elif higher_ema20 < higher_ema50 and higher_closes[-1] < higher_ema20 and higher_rsi < 50:
        higher_direction = "SELL"
    else:
        higher_direction = "WAIT"

    # Always return a directional label (BUY or SELL), using the stronger score
    # and higher-timeframe trend as a tie-breaker. Strength is a technical score,
    # not a probability or guarantee of profit.
    if higher_direction in ("BUY", "SELL") and signal != higher_direction:
        signal = higher_direction
    elif signal == "WAIT":
        if buy_score > sell_score:
            signal = "BUY"
        elif sell_score > buy_score:
            signal = "SELL"
        elif momentum >= 0:
            signal = "BUY"
        else:
            signal = "SELL"

    strength = max(buy_score, sell_score) * 100 // len(checks)
    checklist = [
        {"name": name, "buy": bool(buy), "sell": bool(sell)}
        for name, buy, sell in checks
    ]
    return {
        "ok": True,
        "pair": pair_label,
        "symbol": PAIRS[pair_label],
        "timeframe": timeframe_label,
        "confirmation_timeframe": next((label for label, seconds in TIMEFRAMES.items() if seconds == higher_tf), "M30"),
        "higher_timeframe_direction": higher_direction,
        "signal": signal,
        "strength": strength,
        "price": current,
        "ema20": ema20,
        "ema50": fast,
        "ema200": slow,
        "rsi": current_rsi,
        "macd": macd_line,
        "macd_signal": macd_signal,
        "buy_score": buy_score,
        "sell_score": sell_score,
        "checklist": checklist,
        "candle_time": value(closed[-1], "time"),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "notice": "Technical prediction only. Not a guaranteed result or financial advice."
    }


@app.get("/")
def dashboard():
    return send_from_directory(".", "index.html")


@app.get("/health")
def health():
    return jsonify({"status": "running", "telegram_configured": bool(BOT_TOKEN),
                    "otcharts_configured": bool(OTCHARTS_API_KEY)})


@app.get("/api/signal")
def api_signal():
    pair = request.args.get("pair", "EUR/USD OTC")
    timeframe = request.args.get("tf", "M1")
    try:
        return jsonify(analyze(pair, timeframe))
    except Exception as exc:
        logger.exception("Signal request failed")
        return jsonify({"ok": False, "error": str(exc)}), 502


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [["/signal", "/pairs"], ["/help"]]
    await update.message.reply_text(
        "GPT TRADE OTC is running. Use /signal PAIR TIMEFRAME, e.g. /signal EUR/USD OTC M1.",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
    )
    dashboard = InlineKeyboardMarkup([[InlineKeyboardButton(
        "Open OTC Dashboard", url="https://sparkling-unity-production-8edae5c7.up.railway.app"
    )]])
    await update.message.reply_text("Open the dashboard to choose a pair and timeframe:", reply_markup=dashboard)


async def pairs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Available OTC pairs:\n" + "\n".join(PAIRS.keys()))


async def signal_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pair = "EUR/USD OTC"
    timeframe = "M1"
    args = [item.upper() for item in context.args]
    for item in args:
        if item in TIMEFRAMES:
            timeframe = item
            break
    requested = " ".join(item for item in args if item not in TIMEFRAMES)
    for label, symbol in PAIRS.items():
        if label.upper() in requested or symbol.upper() in requested:
            pair = label
            break
    try:
        result = analyze(pair, timeframe)
        rsi_value = result["rsi"]
        rsi_text = f"{rsi_value:.2f}" if rsi_value is not None else "N/A"
        text = (
            f"{result['pair']} · {result['timeframe']}\n"
            f"Signal: {result['signal']}\n"
            f"Strength: {result['strength']}%\n"
            f"Price: {result['price']}\n"
            f"RSI: {rsi_text}\n"
            + (f"MACD: {result['macd']:.6f} / Signal: {result['macd_signal']:.6f}\n" if result["macd"] is not None and result["macd_signal"] is not None else "MACD: N/A\n")
            + f"BUY / SELL score: {result['buy_score']} / {result['sell_score']}\n\n"
            "Technical prediction only — profit is not guaranteed."
        )
        dashboard = InlineKeyboardMarkup([[InlineKeyboardButton(
            "Open Dashboard", url="https://sparkling-unity-production-8edae5c7.up.railway.app"
        )]])
        await update.message.reply_text(text, reply_markup=dashboard)
    except Exception as exc:
        logger.exception("Telegram signal failed")
        await update.message.reply_text(f"Could not get a signal: {exc}")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "/start - Open bot and dashboard link\n/pairs - List available OTC pairs\n"
        "/signal - Get EUR/USD OTC M1 signal\n"
        "Choose pair/timeframe: /signal EUR/USD OTC M1\n"
        "Examples: /signal GBP/USD OTC M5, /signal USD/JPY OTC S15"
    )


def run_web():
    port = int(os.getenv("PORT", "8080"))
    app.run(host="0.0.0.0", port=port, use_reloader=False, threaded=True)


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing in Railway Variables.")
    if not OTCHARTS_API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY is missing in Railway Variables.")

    # Run Flask in a single background thread; Telegram polling runs once.
    threading.Thread(target=run_web, name="dashboard", daemon=True).start()

    application = Application.builder().token(BOT_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("pairs", pairs_command))
    application.add_handler(CommandHandler("signal", signal_command))
    application.add_handler(CommandHandler("help", help_command))

    logger.info("GPT TRADE OTC bot and dashboard starting")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
