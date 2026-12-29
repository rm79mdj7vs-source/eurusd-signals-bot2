import os
import logging
from typing import List, Dict, Any

from otcharts import Client
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, ContextTypes
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

# Check that these symbols are supported by your OTC chart-data provider.
PAIRS = [
    ("EUR/USD OTC", "EURUSD_otc"),
    ("GBP/USD OTC", "GBPUSD_otc"),
    ("USD/JPY OTC", "USDJPY_otc"),
    ("AUD/USD OTC", "AUDUSD_otc"),
    ("EUR/JPY OTC", "EURJPY_otc"),
    ("GBP/JPY OTC", "GBPJPY_otc"),
    ("USD/CHF OTC", "USDCHF_otc"),
    ("EUR/GBP OTC", "EURGBP_otc"),
    ("NZD/USD OTC", "NZDUSD_otc"),
    ("USD/CAD OTC", "USDCAD_otc"),
]

TIMEFRAME_SECONDS = 60  # M1
CANDLE_LIMIT = 220
EMA_FAST = 9
EMA_MID = 21
EMA_SLOW = 50
EMA_LONG = 200
RSI_PERIOD = 14

def pair_menu():
    buttons = []
    for label, symbol in PAIRS:
        buttons.append([InlineKeyboardButton(label, callback_data=f"pair:{symbol}")])
    buttons.append([InlineKeyboardButton("🔄 Refresh pair list", callback_data="menu")])
    return InlineKeyboardMarkup(buttons)

def main_menu(symbol=None):
    rows = [
        [InlineKeyboardButton("📊 Choose OTC pair", callback_data="menu")],
        [InlineKeyboardButton("🔄 Refresh signal", callback_data=f"signal:{symbol}" if symbol else "menu")],
        [InlineKeyboardButton("ℹ️ Help", callback_data="help")],
    ]
    return InlineKeyboardMarkup(rows)

def ema(values: List[float], period: int) -> float:
    if len(values) < period:
        raise ValueError("Not enough candles for EMA")
    k = 2 / (period + 1)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = value * k + result * (1 - k)
    return result

def rsi(values: List[float], period: int = 14) -> float:
    if len(values) < period + 1:
        raise ValueError("Not enough candles for RSI")
    gains, losses = [], []
    for i in range(1, period + 1):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    for i in range(period + 1, len(values)):
        change = values[i] - values[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(change, 0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0)) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

def macd_histogram(values: List[float]) -> float:
    if len(values) < 35:
        raise ValueError("Not enough candles for MACD")
    # Standard MACD: EMA12 - EMA26, with EMA9 signal line.
    macd_line = []
    for i in range(26, len(values) + 1):
        subset = values[:i]
        macd_line.append(ema(subset, 12) - ema(subset, 26))
    signal = ema(macd_line, 9)
    return macd_line[-1] - signal

def get_candles(symbol: str):
    # OTCharts library/API method may vary by provider version.
    client = Client(api_key=OTCHARTS_API_KEY) if OTCHARTS_API_KEY else Client()
    return client.candles("PocketOption", symbol, tf=TIMEFRAME_SECONDS, limit=CANDLE_LIMIT)

def analyze(symbol: str) -> Dict[str, Any]:
    candles = get_candles(symbol)
    if not candles or len(candles) < 205:
        return {"signal": "WAIT", "reason": "Not enough candle data", "price": None, "score": 0}

    # Expected candle fields: open, high, low, close. Accept dicts or objects.
    def field(c, key):
        return c[key] if isinstance(c, dict) else getattr(c, key)

    closes = [float(field(c, "close")) for c in candles]
    opens = [float(field(c, "open")) for c in candles]
    highs = [float(field(c, "high")) for c in candles]
    lows = [float(field(c, "low")) for c in candles]

    e9 = ema(closes, EMA_FAST)
    e21 = ema(closes, EMA_MID)
    e50 = ema(closes, EMA_SLOW)
    e200 = ema(closes, EMA_LONG)
    r = rsi(closes, RSI_PERIOD)
    m = macd_histogram(closes)
    last_close, last_open = closes[-1], opens[-1]

    buy_score = 0
    sell_score = 0
    reasons = []

    if e9 > e21: buy_score += 1; reasons.append("EMA9 > EMA21")
    elif e9 < e21: sell_score += 1; reasons.append("EMA9 < EMA21")

    if e21 > e50 > e200: buy_score += 2; reasons.append("Trend up (EMA21/50/200)")
    elif e21 < e50 < e200: sell_score += 2; reasons.append("Trend down (EMA21/50/200)")

    if m > 0: buy_score += 1; reasons.append("MACD positive")
    elif m < 0: sell_score += 1; reasons.append("MACD negative")

    if 52 <= r <= 68: buy_score += 1; reasons.append(f"RSI bullish ({r:.1f})")
    elif 32 <= r <= 48: sell_score += 1; reasons.append(f"RSI bearish ({r:.1f})")
    elif r > 72: reasons.append(f"RSI overbought ({r:.1f}) — filter")
    elif r < 28: reasons.append(f"RSI oversold ({r:.1f}) — filter")

    if last_close > last_open: buy_score += 1; reasons.append("Last candle bullish")
    elif last_close < last_open: sell_score += 1; reasons.append("Last candle bearish")

    # Conservative agreement filter: require score 5+ and at least 2 points edge.
    if buy_score >= 5 and buy_score >= sell_score + 2:
        signal = "BUY 🟢"
    elif sell_score >= 5 and sell_score >= buy_score + 2:
        signal = "SELL 🔴"
    else:
        signal = "WAIT ⏳"

    return {
        "signal": signal,
        "reason": " | ".join(reasons) if reasons else "No clear trend",
        "price": last_close,
        "score": f"BUY {buy_score}/6 • SELL {sell_score}/6",
        "rsi": r,
        "ema9": e9,
        "ema21": e21,
        "ema50": e50,
        "ema200": e200,
        "macd": m,
    }

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 OTC MULTI-PAIR SIGNAL BOT\\n\\nChoose a pair to analyze on M1 (1-minute candles).",
        reply_markup=pair_menu()
    )

async def pairs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Choose an OTC pair:", reply_markup=pair_menu())

async def signal_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.args:
        symbol = context.args[0].upper()
        if not any(s.upper() == symbol for _, s in PAIRS):
            await update.message.reply_text("Unknown pair. Use /pairs to select a supported pair.")
            return
        await send_signal(update.message, symbol)
    else:
        await update.message.reply_text("Choose a pair:", reply_markup=pair_menu())

async def send_signal(message, symbol: str):
    label = next((name for name, s in PAIRS if s == symbol), symbol)
    try:
        result = analyze(symbol)
        text = (
            f"📈 {label}\\n"
            f"⏱ Timeframe: M1 (1 minute)\\n"
            f"🎯 Signal: {result['signal']}\\n"
            f"💵 Price: {result['price'] if result['price'] is not None else 'N/A'}\\n"
            f"📊 Strength: {result['score']}\\n"
            f"🧠 RSI: {result.get('rsi', 0):.1f}\\n"
            f"📌 Analysis: {result['reason']}\\n\\n"
            "Signals are technical estimates, not guaranteed outcomes."
        )
        await message.reply_text(text, reply_markup=main_menu(symbol))
    except Exception as e:
        logger.exception("Signal error for %s", symbol)
        await message.reply_text(
            f"⚠️ Could not load data for {label}.\\n"
            f"Provider/API may not support this OTC symbol or its method may differ.\\n"
            f"Error: {str(e)[:250]}",
            reply_markup=main_menu(symbol)
        )

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == "menu":
        await query.edit_message_text("Choose an OTC pair:", reply_markup=pair_menu())
    elif data == "help":
        await query.edit_message_text(
            "Commands:\\n/start — start bot\\n/pairs — choose pair\\n/signal — choose pair\\n"
            "/signal EURUSD_otc — analyze one pair\\n\\nTimeframe: M1. "
            "BUY/SELL are indicator-based estimates; WAIT means no strong agreement.",
            reply_markup=main_menu()
        )
    elif data.startswith("pair:"):
        symbol = data.split(":", 1)[1]
        await query.edit_message_text(f"Analyzing {symbol}…")
        await send_signal(query.message, symbol)
    elif data.startswith("signal:"):
        symbol = data.split(":", 1)[1]
        await query.edit_message_text(f"Refreshing {symbol}…")
        await send_signal(query.message, symbol)

def main():
    if not BOT_TOKEN:
        raise RuntimeError("Missing BOT_TOKEN Railway environment variable")
    if not OTCHARTS_API_KEY:
        logger.warning("OTCHARTS_API_KEY is not set; provider may reject requests")
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("pairs", pairs_command))
    app.add_handler(CommandHandler("signal", signal_command))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
