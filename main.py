
import os
import time
import threading
import logging
from collections import deque

from otcharts import Client
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
OTCHARTS_API_KEY = os.getenv("OTCHARTS_API_KEY")

VENUE = "otc"
EXPIRY = 15

SYMBOLS = {
    "EURUSD_otc": "EUR/USD",
    "GBPUSD_otc": "GBP/USD",
    "USDJPY_otc": "USD/JPY",
    "AUDUSD_otc": "AUD/USD",
    "BTCUSD_otc": "BTC/USD",
}

client = Client()

prices = {s: deque(maxlen=1500) for s in SYMBOLS}
last_tick = {s: 0 for s in SYMBOLS}

lock = threading.Lock()

stats = {
    "wins": 0,
    "losses": 0,
    "draws": 0,
    "buy": 0,
    "sell": 0,
    "wait": 0,
    "total": 0,
}


# LIVE DATA
def live_worker():
    while True:
        try:
            logging.info("Connecting OTCharts stream")

            for tick in client.stream(VENUE, list(SYMBOLS.keys())):
                symbol = tick.symbol

                if symbol not in SYMBOLS:
                    continue

                now = time.time()
                price = float(tick.price)

                with lock:
                    prices[symbol].append((now, price))
                    last_tick[symbol] = now

        except Exception as e:
            logging.error(f"Stream error: {e}")
            time.sleep(5)


# EMA
def ema(values, period):
    if len(values) < period:
        return None

    result = values[0]
    multiplier = 2 / (period + 1)

    for value in values[1:]:
        result = value * multiplier + result * (1 - multiplier)

    return result


# RSI
def rsi(values, period=7):
    if len(values) < period + 1:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = sum(max(x, 0) for x in changes[-period:]) / period
    losses = sum(max(-x, 0) for x in changes[-period:]) / period

    if losses == 0:
        return 100

    rs = gains / losses
    return 100 - (100 / (1 + rs))


# STRONG SIGNAL ENGINE
def get_signal(symbol):
    now = time.time()

    with lock:
        data = list(prices[symbol])
        last_time = last_tick[symbol]

    if len(data) < 30:
        return "WAIT", "داتایێن پێدڤی کێمن", 0

    if now - last_time > 3:
        return "WAIT", "داتایێن Live نوو نینن", 0

    recent = [
        p for t, p in data
        if now - t <= 30
    ]

    if len(recent) < 20:
        return "WAIT", "بازار هێشتا دپشکنینێ دایە", 0

    current = recent[-1]

    fast = ema(recent[-15:], 5)
    slow = ema(recent[-30:], 10)

    momentum_short = recent[-1] - recent[-5]
    momentum_medium = recent[-1] - recent[-10]

    strength = rsi(recent[-15:], 7)

    if fast is None or slow is None or strength is None:
        return "WAIT", "داتایێن پێدڤی کێمن", 0

    ups = 0
    downs = 0

    for i in range(1, len(recent)):
        if recent[i] > recent[i - 1]:
            ups += 1
        elif recent[i] < recent[i - 1]:
            downs += 1

    total = ups + downs

    if total < 10:
        return "WAIT", "جوڵەیا بازارێ کێمە", 0

    up_ratio = ups / total
    down_ratio = downs / total

    buy_score = 0
    sell_score = 0

    # TREND
    if fast > slow:
        buy_score += 1

    if fast < slow:
        sell_score += 1

    # MOMENTUM
    if momentum_short > 0 and momentum_medium > 0:
        buy_score += 1

    if momentum_short < 0 and momentum_medium < 0:
        sell_score += 1

    # TICK FLOW
    if up_ratio >= 0.60:
        buy_score += 1

    if down_ratio >= 0.60:
        sell_score += 1

    # RSI
    if 52 <= strength <= 72:
        buy_score += 1

    if 28 <= strength <= 48:
        sell_score += 1

    # STRONG BUY
    if (
        buy_score >= 3
        and buy_score > sell_score
        and fast > slow
        and momentum_short > 0
        and momentum_medium > 0
    ):
        return "BUY", "Strong bullish momentum", buy_score

    # STRONG SELL
    if (
        sell_score >= 3
        and sell_score > buy_score
        and fast < slow
        and momentum_short < 0
        and momentum_medium < 0
    ):
        return "SELL", "Strong bearish momentum", sell_score

    return "WAIT", "نیشانەکان بەهێز نینن", max(buy_score, sell_score)


# MENU
def menu():
    keyboard = [
        [
            InlineKeyboardButton("🌍 EUR/USD", callback_data="EURUSD_otc"),
            InlineKeyboardButton("💷 GBP/USD", callback_data="GBPUSD_otc"),
        ],
        [
            InlineKeyboardButton("💴 USD/JPY", callback_data="USDJPY_otc"),
            InlineKeyboardButton("🇦🇺 AUD/USD", callback_data="AUDUSD_otc"),
        ],
        [
            InlineKeyboardButton("₿ BTC/USD", callback_data="BTCUSD_otc"),
        ],
        [
            InlineKeyboardButton("📊 Statistics", callback_data="stats"),
            InlineKeyboardButton("🔌 Status", callback_data="status"),
        ],
    ]

    return InlineKeyboardMarkup(keyboard)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "╔════════════════════╗\n"
        "     🧠 STRONG SIGNAL BOT\n"
        "╚════════════════════╝\n\n"
        "📡 Live OTC Data\n"
        "⏱ Expiry: 15 Seconds\n"
        "🎯 Strong Signal Mode\n\n"
        "جوتەکێ هەلبژێرە:",
        reply_markup=menu()
    )


# CHECK RESULT AFTER EXPIRY
async def evaluate_signal(symbol, signal, entry_price, context):
    await asyncio.sleep(EXPIRY)

    with lock:
        data = list(prices[symbol])
        last_time = last_tick[symbol]

    if not data or time.time() - last_time > 3:
        return

    exit_price = data[-1][1]

    with lock:
        stats["total"] += 1

        if signal == "BUY":
            if exit_price > entry_price:
                stats["wins"] += 1
            elif exit_price < entry_price:
                stats["losses"] += 1
            else:
                stats["draws"] += 1

        elif signal == "SELL":
            if exit_price < entry_price:
                stats["wins"] += 1
            elif exit_price > entry_price:
                stats["losses"] += 1
            else:
                stats["draws"] += 1


# BUTTON HANDLER
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    choice = query.data

    if choice == "status":
        with lock:
            fresh = sum(
                1 for s in SYMBOLS
                if time.time() - last_tick[s] <= 3
            )

        await query.message.reply_text(
            f"🔌 STATUS\n\n"
            f"Bot: Running\n"
            f"Live pairs: {fresh}/5\n"
            f"Expiry: 15 sec",
            reply_markup=menu()
        )
        return

    if choice == "stats":
        with lock:
            wins = stats["wins"]
            losses = stats["losses"]
            draws = stats["draws"]
            total = stats["total"]
            buy = stats["buy"]
            sell = stats["sell"]
            wait = stats["wait"]

        decided = wins + losses
        accuracy = wins / decided * 100 if decided else 0

        await query.message.reply_text(
            "📊 STRONG SIGNAL STATS\n\n"
            f"🟢 Wins: {wins}\n"
            f"🔴 Losses: {losses}\n"
            f"⚪ Draws: {draws}\n"
            f"🎯 Win rate: {accuracy:.1f}%\n"
            f"📈 Evaluated: {total}\n\n"
            f"BUY: {buy}\n"
            f"SELL: {sell}\n"
            f"WAIT: {wait}\n\n"
            "Expiry: 15 sec",
            reply_markup=menu()
        )
        return

    if choice not in SYMBOLS:
        return

    signal, reason, score = get_signal(choice)

    with lock:
        data = list(prices[choice])

        if signal == "BUY":
            stats["buy"] += 1
        elif signal == "SELL":
            stats["sell"] += 1
        else:
            stats["wait"] += 1

    price = data[-1][1] if data else "N/A"

    emoji = "🟢" if signal == "BUY" else "🔴" if signal == "SELL" else "🟡"

    text = (
        "╔════════════════════╗\n"
        f"       📊 {SYMBOLS[choice]}\n"
        "╚════════════════════╝\n\n"
        f"Signal: {emoji} {signal}\n"
        f"Price: {price}\n"
        f"Expiry: {EXPIRY} sec\n"
        f"Strength Score: {score}/4\n"
        f"Reason: {reason}\n"
    )

    await query.message.reply_text(text, reply_markup=menu())

    if signal in ("BUY", "SELL") and data:
        import asyncio
        asyncio.create_task(
            evaluate_signal(choice, signal, price, context)
        )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")

    if not OTCHARTS_API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY missing")

    threading.Thread(target=live_worker, daemon=True).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))

    logging.info("STRONG SIGNAL BOT STARTED")
    app.run_polling()


if __name__ == "__main__":
    main()
