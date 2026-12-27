
import os
import time
import uuid
import csv
import logging
import threading
import sqlite3
from collections import deque
from datetime import datetime

from otcharts import Client
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# ================= SETTINGS =================

VENUE = "otc"

SYMBOLS = [
    "EURUSD_otc",
    "GBPUSD_otc",
    "USDJPY_otc",
    "AUDUSD_otc",
    "BTCUSD_otc"
]

EMA_FAST = 9
EMA_SLOW = 21
RSI_PERIOD = 14
TEST_SECONDS = 5

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("OTCHARTS_API_KEY")

DB_PATH = os.getenv("SQLITE_PATH", "signals.db")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

client = None

if API_KEY:
    os.environ["OTCHARTS_API_KEY"] = API_KEY
    client = Client()

prices = {s: deque(maxlen=300) for s in SYMBOLS}
live_prices = {}
last_tick_time = {}
current_minute = {}
current_candle_close = {}
pending_tests = []

lock = threading.Lock()
db_lock = threading.Lock()

# ================= DATABASE =================

def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db_lock:
        conn = db()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS signals (
                id TEXT PRIMARY KEY,
                created_at TEXT,
                symbol TEXT,
                direction TEXT,
                entry_price REAL,
                final_price REAL,
                result TEXT,
                status TEXT
            )
        """)
        conn.commit()
        conn.close()

def save_signal(signal_id, symbol, direction, entry):
    with db_lock:
        conn = db()
        conn.execute("""
            INSERT INTO signals
            (id, created_at, symbol, direction,
             entry_price, final_price, result, status)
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

def update_signal(signal_id, final_price, result):
    with db_lock:
        conn = db()
        conn.execute("""
            UPDATE signals
            SET final_price=?, result=?, status='DONE'
            WHERE id=?
        """, (final_price, result, signal_id))
        conn.commit()
        conn.close()

def get_stats():
    with db_lock:
        conn = db()
        rows = conn.execute("""
            SELECT symbol, result, COUNT(*) AS count
            FROM signals
            WHERE status='DONE'
            GROUP BY symbol, result
        """).fetchall()
        conn.close()

    data = {
        s: {"WIN": 0, "LOSS": 0, "TIE": 0}
        for s in SYMBOLS
    }

    for row in rows:
        if row["symbol"] in data and row["result"] in data[row["symbol"]]:
            data[row["symbol"]][row["result"]] = row["count"]

    return data

def get_history(limit=15):
    with db_lock:
        conn = db()
        rows = conn.execute("""
            SELECT created_at, symbol, direction,
                   entry_price, final_price, result
            FROM signals
            WHERE status='DONE'
            ORDER BY created_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
        conn.close()
    return rows

# ================= INDICATORS =================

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

# ================= SIGNAL =================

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

# ================= HISTORY =================

def load_history():
    if not client:
        logging.error("API key missing")
        return

    for symbol in SYMBOLS:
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

            logging.info("History loaded %s", symbol)

        except Exception as e:
            logging.error("History error %s: %s", symbol, e)

# ================= STREAM =================

def stream_prices():
    if not client:
        return

    while True:
        try:
            logging.info("Connecting OTC stream")

            for tick in client.stream(VENUE, SYMBOLS):
                symbol = tick.get("symbol")
                price = tick.get("price")

                if symbol not in SYMBOLS or price is None:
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

# ================= RESULT TEST =================

def test_worker():
    while True:
        now = time.time()

        with lock:
            ready = [x for x in pending_tests if now >= x["finish_time"]]

            for item in ready:
                pending_tests.remove(item)

        for item in ready:
            with lock:
                final_price = live_prices.get(item["symbol"])

            if final_price is None:
                result = "TIE"

            elif item["direction"] == "BUY":
                result = "WIN" if final_price > item["entry"] else (
                    "LOSS" if final_price < item["entry"] else "TIE"
                )

            else:
                result = "WIN" if final_price < item["entry"] else (
                    "LOSS" if final_price > item["entry"] else "TIE"
                )

            update_signal(item["id"], final_price, result)

            logging.info(
                "RESULT %s %s %s",
                item["symbol"],
                item["direction"],
                result
            )

        time.sleep(0.5)

# ================= TELEGRAM =================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 OTC Bot چالاکە\n\n"
        "/signal - سیگناڵ\n"
        "/pairs - Pair\n"
        "/status - دۆخ\n"
        "/stats - ئامار\n"
        "/history - سیگناڵێن دوماهیک"
    )

async def signal_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    output = []

    for symbol in SYMBOLS:
        direction, price, reason = get_signal(symbol)

        output.append(
            f"{symbol}\nSignal: {direction}\n"
            f"Price: {price}\nReason: {reason}\n"
        )

        if direction in ["BUY", "SELL"] and price is not None:
            signal_id = str(uuid.uuid4())

            save_signal(signal_id, symbol, direction, price)

            with lock:
                pending_tests.append({
                    "id": signal_id,
                    "symbol": symbol,
                    "direction": direction,
                    "entry": price,
                    "finish_time": time.time() + TEST_SECONDS
                })

    await update.message.reply_text("\n".join(output))

async def pairs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("\n".join(SYMBOLS))

async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    live = 0

    with lock:
        for symbol in SYMBOLS:
            tick = last_tick_time.get(symbol)
            if tick and time.time() - tick <= 15:
                live += 1

    state = "LIVE" if live == len(SYMBOLS) else (
        "PARTIAL" if live > 0 else "NO LIVE DATA"
    )

    await update.message.reply_text(
        f"Bot: Running\nAPI: {state}\nLive pairs: {live}/{len(SYMBOLS)}"
    )

async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = get_stats()
    output = ["📊 SIGNAL STATISTICS\n"]

    total_win = 0
    total_loss = 0
    total_tie = 0

    for symbol in SYMBOLS:
        wins = data[symbol]["WIN"]
        losses = data[symbol]["LOSS"]
        ties = data[symbol]["TIE"]

        count = wins + losses
        rate = wins / count * 100 if count else 0

        total_win += wins
        total_loss += losses
        total_tie += ties

        output.append(
            f"{symbol}\nWIN: {wins}\nLOSS: {losses}\n"
            f"TIE: {ties}\nWin Rate: {rate:.2f}%\n"
        )

    count = total_win + total_loss
    rate = total_win / count * 100 if count else 0

    output.append(
        f"OVERALL\nWIN: {total_win}\nLOSS: {total_loss}\n"
        f"TIE: {total_tie}\nWin Rate: {rate:.2f}%"
    )

    await update.message.reply_text("\n".join(output))

async def history_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = get_history()

    if not rows:
        await update.message.reply_text("هیچ سیگناڵێ تۆمار نەبوویە.")
        return

    output = ["📜 LAST SIGNALS\n"]

    for row in rows:
        output.append(
            f"{row['symbol']} {row['direction']}\n"
            f"Entry: {row['entry_price']}\n"
            f"Final: {row['final_price']}\n"
            f"Result: {row['result']}\n"
        )

    await update.message.reply_text("\n".join(output))

# ================= MAIN =================

def main():
    init_db()

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")

    if not API_KEY:
        raise RuntimeError("OTCHARTS_API_KEY missing")

    load_history()

    threading.Thread(target=stream_prices, daemon=True).start()
    threading.Thread(target=test_worker, daemon=True).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("signal", signal_command))
    app.add_handler(CommandHandler("pairs", pairs_command))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("history", history_command))

    logging.info("OTC BOT STARTED")
    app.run_polling()

if __name__ == "__main__":
    main()
