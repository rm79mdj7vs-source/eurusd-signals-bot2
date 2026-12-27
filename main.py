
import os
import time
import uuid
import logging
import threading
import sqlite3
from collections import deque
from datetime import datetime

from otcharts import Client
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes
)

# ============== SETTINGS ==============

VENUE = "otc"

SYMBOLS = {
    "EUR/USD": "EURUSD_otc",
    "GBP/USD": "GBPUSD_otc",
    "USD/JPY": "USDJPY_otc",
    "AUD/USD": "AUDUSD_otc",
    "BTC/USD": "BTCUSD_otc"
}

EMA_FAST = 9
EMA_SLOW = 21
RSI_PERIOD = 14
TEST_SECONDS = 5

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("OTCHARTS_API_KEY")
DB_PATH = os.getenv("SQLITE_PATH", "signals.db")

logging.basicConfig(level=logging.INFO)

client = None

if API_KEY:
    os.environ["OTCHARTS_API_KEY"] = API_KEY
    client = Client()

prices = {s: deque(maxlen=300) for s in SYMBOLS.values()}
live_prices = {}
last_tick_time = {}
current_minute = {}
current_candle_close = {}
pending_tests = []

lock = threading.Lock()
db_lock = threading.Lock()

# ============== DATABASE ==============

def init_db():
    with db_lock:
        conn = sqlite3.connect(DB_PATH)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS signals (
            id TEXT PRIMARY KEY,
            created_at TEXT,
            symbol TEXT,
            direction TEXT,
            entry REAL,
            final REAL,
            result TEXT,
            status TEXT
        )
        """)
        conn.commit()
        conn.close()


def save_signal(signal_id, symbol, direction, entry):
    with db_lock:
        conn = sqlite3.connect(DB_PATH)
        conn.execute("""
        INSERT INTO signals
        VALUES (?, ?, ?, ?, ?, NULL, NULL, 'PENDING')
        """, (
            signal_id,
            datetime.utcnow().isoformat(),
            symbol,
            direction,
            entry
        ))
        conn.commit()
        conn.close()


def update_signal(signal_id, final, result):
    with db_lock:
        conn = sqlite3.connect(DB_PATH)
        conn.execute("""
        UPDATE signals
        SET final=?, result=?, status='DONE'
        WHERE id=?
        """, (final, result, signal_id))
        conn.commit()
        conn.close()


def get_stats():
    with db_lock:
        conn = sqlite3.connect(DB_PATH)
        rows = conn.execute("""
        SELECT symbol, result, COUNT(*)
        FROM signals
        WHERE status='DONE'
        GROUP BY symbol, result
        """).fetchall()
        conn.close()

    stats = {
        s: {"WIN": 0, "LOSS": 0, "TIE": 0}
        for s in SYMBOLS
    }

    for symbol, result, count in rows:
        if symbol in stats and result in stats[symbol]:
            stats[symbol][result] = count

    return stats


# ============== INDICATORS ==============

def ema(values, period):
    if len(values) < period:
        return None

    result = sum(values[:period]) / period
    multiplier = 2 / (period + 1)

    for value in values[period:]:
        result = value * multiplier + result * (1 - multiplier)

    return result


def rsi(values, period=14):
    if len(values) <= period:
        return None

    gains = []
    losses = []

    for i in range(1, period + 1):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(abs(min(change, 0)))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    for i in range(period + 1, len(values)):
        change = values[i] - values[i - 1]

        avg_gain = (avg_gain * (period - 1) + max(change, 0)) / period
        avg_loss = (avg_loss * (period - 1) + abs(min(change, 0))) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


# ============== SIGNAL ==============

def get_signal(symbol):
    with lock:
        data = list(prices[symbol])
        price = live_prices.get(symbol)
        tick_time = last_tick_time.get(symbol)

    if price is None:
        return "WAIT", None, "No live price"

    if tick_time is None or time.time() - tick_time > 15:
        return "WAIT", price, "Live data stale"

    if len(data) < 30:
        return "WAIT", price, "Not enough candles"

    fast = ema(data, EMA_FAST)
    slow = ema(data, EMA_SLOW)
    rsi_value = rsi(data, RSI_PERIOD)

    if fast is None or slow is None or rsi_value is None:
        return "WAIT", price, "Indicators unavailable"

    if fast > slow and rsi_value > 50:
        return "BUY", price, "Bullish"

    if fast < slow and rsi_value < 50:
        return "SELL", price, "Bearish"

    return "WAIT", price, "No clear signal"


# ============== HISTORY ==============

def load_history():
    if not client:
        logging.error("API key missing")
        return

    for symbol in SYMBOLS.values():
        try:
            candles = client.candles(
                VENUE,
                symbol,
                tf=60,
                limit=100
            )

            with lock:
                for candle in candles:
                    prices[symbol].append(float(candle["close"]))

            logging.info("History loaded: %s", symbol)

        except Exception as e:
            logging.error("History error %s: %s", symbol, e)


# ============== LIVE STREAM ==============

def stream_prices():
    if not client:
        return

    while True:
        try:
            logging.info("Connecting OTC stream")

            for tick in client.stream(VENUE, list(SYMBOLS.values())):
                symbol = tick.get("symbol")
                price = tick.get("price")

                if symbol not in prices or price is None:
                    continue

                price = float(price)
                now = time.time()
                minute = int(now // 60)

                with lock:
                    live_prices[symbol] = price
                    last_tick_time[symbol] = now

                    if symbol not in current_minute:
                        current_minute[symbol] = minute
                        current_candle_close[symbol] = price

                    elif minute != current_minute[symbol]:
                        prices[symbol].append(current_candle_close[symbol])
                        current_minute[symbol] = minute
                        current_candle_close[symbol] = price

                    else:
                        current_candle_close[symbol] = price

        except Exception as e:
            logging.error("Stream error: %s", e)
            time.sleep(15)


# ============== RESULT TEST ==============

def test_worker():
    while True:
        now = time.time()

        with lock:
            ready = [
                x for x in pending_tests
                if now >= x["finish_time"]
            ]

            for item in ready:
                pending_tests.remove(item)

        for item in ready:
            with lock:
                final_price = live_prices.get(item["symbol"])

            if final_price is None:
                result = "TIE"

            elif item["direction"] == "BUY":
                if final_price > item["entry"]:
                    result = "WIN"
                elif final_price < item["entry"]:
                    result = "LOSS"
                else:
                    result = "TIE"

            else:
                if final_price < item["entry"]:
                    result = "WIN"
                elif final_price > item["entry"]:
                    result = "LOSS"
                else:
                    result = "TIE"

            update_signal(item["id"], final_price, result)

            logging.info(
                "RESULT %s %s %s",
                item["symbol"],
                item["direction"],
                result
            )

        time.sleep(0.5)


# ============== MENU ==============

def main_menu():
    keyboard = [
        [
            InlineKeyboardButton("EUR/USD", callback_data="pair_EUR/USD"),
            InlineKeyboardButton("GBP/USD", callback_data="pair_GBP/USD")
        ],
        [
            InlineKeyboardButton("USD/JPY", callback_data="pair_USD/JPY"),
            InlineKeyboardButton("AUD/USD", callback_data="pair_AUD/USD")
        ],
        [
            InlineKeyboardButton("BTC/USD", callback_data="pair_BTC/USD")
        ],
        [
            InlineKeyboardButton("📊 Stats", callback_data="stats"),
            InlineKeyboardButton("🔄 Status", callback_data="status")
        ]
    ]

    return InlineKeyboardMarkup(keyboard)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 OTC Signal Bot\n\n"
        "Pair ـێ دڤێت هەلبژێرە:",
        reply_markup=main_menu()
    )


# ============== BUTTON HANDLER ==============

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data

    if data.startswith("pair_"):
        pair = data.replace("pair_", "", 1)
        symbol = SYMBOLS.get(pair)

        if not symbol:
            await query.edit_message_text("Pair نینە.")
            return

        direction, price, reason = get_signal(symbol)

        if direction in ["BUY", "SELL"] and price is not None:
            signal_id = str(uuid.uuid4())

            save_signal(signal_id, pair, direction, price)

            with lock:
                pending_tests.append({
                    "id": signal_id,
                    "symbol": symbol,
                    "direction": direction,
                    "entry": price,
                    "finish_time": time.time() + TEST_SECONDS
                })

        await query.edit_message_text(
            f"📊 {pair}\n\n"
            f"Signal: {direction}\n"
            f"Price: {price}\n"
            f"Reason: {reason}\n\n"
            "بۆ Pair ـێ دی دوگمەیا Menu دکەڤە.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⬅️ Menu", callback_data="menu")]
            ])
        )

    elif data == "stats":
        stats = get_stats()
        output = ["📊 SIGNAL STATISTICS\n"]

        total_win = 0
        total_loss = 0
        total_tie = 0

        for pair in SYMBOLS:
            values = stats[pair]
            wins = values["WIN"]
            losses = values["LOSS"]
            ties = values["TIE"]

            total = wins + losses
            rate = wins / total * 100 if total else 0

            total_win += wins
            total_loss += losses
            total_tie += ties

            output.append(
                f"{pair}\n"
                f"WIN: {wins}\n"
                f"LOSS: {losses}\n"
                f"TIE: {ties}\n"
                f"Win Rate: {rate:.2f}%\n"
            )

        total = total_win + total_loss
        rate = total_win / total * 100 if total else 0

        output.append(
            f"OVERALL\nWIN: {total_win}\n"
            f"LOSS: {total_loss}\n"
            f"TIE: {total_tie}\n"
            f"Win Rate: {rate:.2f}%"
        )

        await query.edit_message_text(
            "\n".join(output),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⬅️ Menu", callback_data="menu")]
            ])
        )

    elif data == "status":
        live = 0

        with lock:
            for symbol in SYMBOLS.values():
                tick = last_tick_time.get(symbol)

                if tick and time.time() - tick <= 15:
                    live += 1

        state = "LIVE" if live == len(SYMBOLS) else (
            "PARTIAL" if live > 0 else "NO LIVE DATA"
        )

        await query.edit_message_text(
            f"Bot: Running\nAPI: {state}\nLive pairs: {live}/{len(SYMBOLS)}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⬅️ Menu", callback_data="menu")]
            ])
        )

    elif data == "menu":
        await query.edit_message_text(
            "Pair ـێ دڤێت هەلبژێرە:",
            reply_markup=main_menu()
        )


# ============== MAIN ==============

def main():
    init_db()

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")

    if not API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY missing")

    load_history()

    threading.Thread(
        target=stream_prices,
        daemon=True
    ).start()

    threading.Thread(
        target=test_worker,
        daemon=True
    ).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))

    logging.info("OTC BOT STARTED")

    app.run_polling()


if __name__ == "__main__":
    main()
