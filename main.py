
import os
import time
import asyncio
import threading
import logging
from collections import deque

from otcharts import Client
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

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

prices = {s: deque(maxlen=1000) for s in SYMBOLS}
last_tick = {s: 0 for s in SYMBOLS}

lock = threading.Lock()

stats = {
    "total": 0,
    "wins": 0,
    "losses": 0,
    "draws": 0,
    "buy": 0,
    "sell": 0,
    "wait": 0,
}


# LIVE DATA
def live_worker():
    while True:
        try:
            logging.info("Connecting to OTCharts stream")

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

    multiplier = 2 / (period + 1)
    result = values[0]

    for value in values[1:]:
        result = value * multiplier + result * (1 - multiplier)

    return result


# SIGNAL ENGINE
def get_signal(symbol):
    now = time.time()

    with lock:
        data = list(prices[symbol])
        last_time = last_tick[symbol]

    if len(data) < 20:
        return "WAIT", "داتایێن پێدڤی کێمن"

    if now - last_time > 3:
        return "WAIT", "داتایێن Live نوو نینن"

    recent = [
        price for timestamp, price in data
        if now - timestamp <= 30
    ]

    if len(recent) < 12:
        return "WAIT", "چاوەڕێی داتایێن زێدەتر بکە"

    fast = ema(recent[-10:], 5)
    slow = ema(recent[-20:], 10)

    if fast is None or slow is None:
        return "WAIT", "داتایێن کێمن"

    short_move = recent[-1] - recent[-5]
    medium_move = recent[-1] - recent[-10]

    ups = 0
    downs = 0

    for i in range(1, len(recent)):
        if recent[i] > recent[i - 1]:
            ups += 1
        elif recent[i] < recent[i - 1]:
            downs += 1

    total = ups + downs

    if total < 8:
        return "WAIT", "جوڵەیا بازارێ کێمە"

    up_ratio = ups / total
    down_ratio = downs / total

    buy_score = 0
    sell_score = 0

    if fast > slow:
        buy_score += 1

    if fast < slow:
        sell_score += 1

    if short_move > 0 and medium_move > 0:
        buy_score += 1

    if short_move < 0 and medium_move < 0:
        sell_score += 1

    if up_ratio >= 0.55:
        buy_score += 1

    if down_ratio >= 0.55:
        sell_score += 1

    if abs(medium_move) == 0:
        return "WAIT", "بازار بێ جوڵەیە"

    if buy_score >= 2 and buy_score > sell_score:
        return "BUY", "هێزا بلندبوونێ پشتراست بوو"

    if sell_score >= 2 and sell_score > buy_score:
        return "SELL", "هێزا نزمبوونێ پشتراست بوو"

    return "WAIT", "نیشانەکان یەکگرتوو نینن"


# MENU BUTTONS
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
        [
            InlineKeyboardButton("🔄 Refresh Menu", callback_data="refresh"),
        ],
    ]

    return InlineKeyboardMarkup(keyboard)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "╔══════════════════╗\n"
        "     🧠 SMART OTC BOT\n"
        "╚══════════════════╝\n\n"
        "📌 جوتەکێ هەلبژێرە\n"
        "⏱ Expiry: 15 seconds\n"
        "📡 Live Market Data",
        reply_markup=menu()
    )


# EVALUATE SIGNAL AFTER 15 SEC
async def evaluate_signal(symbol, signal, entry_price):
    await asyncio.sleep(EXPIRY)

    with lock:
        data = list(prices[symbol])
        last_time = last_tick[symbol]

    if not data or time.time() - last_time > 3:
        logging.warning("Could not evaluate signal: stale price")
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


# CALLBACKS
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    choice = query.data

    if choice == "refresh":
        await query.message.reply_text(
            "🧠 SMART OTC BOT\n\n"
            "جوتەکێ هەلبژێرە:",
            reply_markup=menu()
        )
        return

    if choice == "status":
        with lock:
            fresh = sum(
                1 for s in SYMBOLS
                if time.time() - last_tick[s] <= 3
            )

        await query.message.reply_text(
            f"🔌 BOT STATUS\n\n"
            f"Bot: Running\n"
            f"Live pairs: {fresh}/5\n"
            f"Expiry: 15 sec",
            reply_markup=menu()
        )
        return

    if choice == "stats":
        with lock:
            total = stats["total"]
            wins = stats["wins"]
            losses = stats["losses"]
            draws = stats["draws"]
            buy = stats["buy"]
            sell = stats["sell"]
            wait = stats["wait"]

        decided = wins + losses

        accuracy = (
            wins / decided * 100
            if decided else 0
        )

        await query.message.reply_text(
            "📊 SIGNAL STATISTICS\n\n"
            f"📌 Total evaluated: {total}\n"
            f"🟢 Wins: {wins}\n"
            f"🔴 Losses: {losses}\n"
            f"⚪ Draws: {draws}\n"
            f"🎯 Win rate: {accuracy:.1f}%\n\n"
            f"🟢 BUY signals: {buy}\n"
            f"🔴 SELL signals: {sell}\n"
            f"🟡 WAIT signals: {wait}\n\n"
            "⏱ Evaluation: 15 seconds",
            reply_markup=menu()
        )
        return

    if choice not in SYMBOLS:
        return

    signal, reason = get_signal(choice)

    with lock:
        data = list(prices[choice])
        if signal == "BUY":
            stats["buy"] += 1
        elif signal == "SELL":
            stats["sell"] += 1
        else:
            stats["wait"] += 1

    price = data[-1][1] if data else "N/A"

    if signal == "BUY":
        emoji = "🟢"
    elif signal == "SELL":
        emoji = "🔴"
    else:
        emoji = "🟡"

    text = (
        "╔══════════════════╗\n"
        f"   📊 {SYMBOLS[choice]}\n"
        "╚══════════════════╝\n\n"
        f"Signal: {emoji} {signal}\n"
        f"Price: {price}\n"
        f"Expiry: {EXPIRY} sec\n"
        f"Reason: {reason}\n\n"
        "📡 Live OTCharts Data"
    )

    await query.message.reply_text(text, reply_markup=menu())

    if signal in ("BUY", "SELL") and data:
        asyncio.create_task(
            evaluate_signal(choice, signal, price)
        )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")

    if not OTCHARTS_API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY missing")

    threading.Thread(
        target=live_worker,
        daemon=True
    ).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))

    logging.info("SMART OTC BOT STARTED")

    app.run_polling()


if __name__ == "__main__":
    main()
