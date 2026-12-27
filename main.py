
import os
import logging
import threading
import time
from collections import deque

from otcharts import Client
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# SETTINGS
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

client = None

if API_KEY:
    os.environ["OTCHARTS_API_KEY"] = API_KEY
    try:
        client = Client()
        logging.info("OTCharts client initialized")
    except Exception as e:
        logging.error(f"API client error: {e}")

prices = {s: deque(maxlen=300) for s in SYMBOLS}
live_prices = {}
last_tick_time = {}
current_minute = {}
current_candle_close = {}

lock = threading.Lock()

pending_tests = []
test_results = {
    "WIN": 0,
    "LOSS": 0,
    "TIE": 0
}


def ema(values, period):
    if len(values) < period:
        return None

    result = sum(values[:period]) / period
    multiplier = 2 / (period + 1)

    for price in values[period:]:
        result = price * multiplier + result * (1 - multiplier)

    return result


def calculate_rsi(values, period=14):
    if len(values) < period + 1:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(len(values) - period, len(values))
    ]

    gains = [x for x in changes if x > 0]
    losses = [-x for x in changes if x < 0]

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def get_signal(symbol):
    with lock:
        data = list(prices[symbol])
        live = live_prices.get(symbol)
        tick_time = last_tick_time.get(symbol)

    if not client:
        return "WAIT", "API چالاک نینە"

    if live is None or tick_time is None:
        return "WAIT", "چاڤەرێ داتایێن بازارێ"

    if time.time() - tick_time > 15:
        return "WAIT", "داتایێن بازارێ کەڤنە"

    if len(data) < 30:
        return "WAIT", "داتایێن کاندڵان کەمە"

    fast = ema(data, EMA_FAST)
    slow = ema(data, EMA_SLOW)
    rsi = calculate_rsi(data, RSI_PERIOD)

    if fast is None or slow is None or rsi is None:
        return "WAIT", "داتایێن پێدڤی نینن"

    last_close = data[-1]

    if fast > slow and 52 <= rsi <= 68 and live > last_close:
        return "BUY", f"EMA + RSI | RSI {rsi:.1f}"

    if fast < slow and 32 <= rsi <= 48 and live < last_close:
        return "SELL", f"EMA + RSI | RSI {rsi:.1f}"

    return "WAIT", f"سیگناڵێ ڕوون نینە | RSI {rsi:.1f}"


def load_history():
    if not client:
        logging.warning("API not configured")
        return

    for symbol in SYMBOLS:
        try:
            candles = client.candles(
                VENUE, symbol, tf=60, limit=100
            )

            loaded = [float(candle.close) for candle in candles]

            with lock:
                prices[symbol].extend(loaded)

            logging.info(f"Loaded {len(loaded)} candles for {symbol}")

        except Exception as e:
            logging.error(f"History error {symbol}: {e}")


def stream_prices():
    if not client:
        return

    while True:
        try:
            logging.info("Connecting to OTC stream")

            for tick in client.stream(VENUE, SYMBOLS):
                symbol = tick.symbol
                price = float(tick.price)

                if symbol not in SYMBOLS:
                    continue

                minute = int(time.time() // 60)

                with lock:
                    live_prices[symbol] = price
                    last_tick_time[symbol] = time.time()

                    previous_minute = current_minute.get(symbol)

                    if previous_minute is None:
                        current_minute[symbol] = minute
                        current_candle_close[symbol] = price

                    elif minute != previous_minute:
                        previous_close = current_candle_close.get(symbol)

                        if previous_close is not None:
                            prices[symbol].append(previous_close)

                        current_minute[symbol] = minute
                        current_candle_close[symbol] = price

                    else:
                        current_candle_close[symbol] = price

        except Exception as e:
            logging.error(f"Stream error: {e}")
            time.sleep(15)


def test_worker():
    while True:
        now = time.time()
        finished = []

        with lock:
            for item in pending_tests[:]:
                if now >= item["finish_at"]:
                    symbol = item["symbol"]
                    final_price = live_prices.get(symbol)

                    if final_price is None:
                        continue

                    entry = item["entry"]
                    direction = item["direction"]

                    if final_price == entry:
                        result = "TIE"
                    elif direction == "BUY":
                        result = "WIN" if final_price > entry else "LOSS"
                    else:
                        result = "WIN" if final_price < entry else "LOSS"

                    test_results[result] += 1

                    finished.append(
                        f'{symbol} {direction}: {result} '
                        f'({entry} -> {final_price})'
                    )

                    pending_tests.remove(item)

        for message in finished:
            logging.info("5s TEST RESULT: " + message)

        time.sleep(0.2)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 OTC Signal Bot چالاکە\n"
        "سیگناڵ بۆ یارمەتییا تریدکرنێ.\n\n"
        "/signal - سیگناڵ\n"
        "/pairs - جوتێن دراڤێ\n"
        "/status - دۆخێ بوت\n"
        "/stats - ئامارێن تاقیکرنێ"
    )


async def signal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    messages = []

    for symbol in SYMBOLS:
        action, reason = get_signal(symbol)

        with lock:
            price = live_prices.get(symbol)

            if action in ("BUY", "SELL") and price is not None:
                pending_tests.append({
                    "symbol": symbol,
                    "direction": action,
                    "entry": price,
                    "start_at": time.time(),
                    "finish_at": time.time() + TEST_SECONDS
                })

        price_text = f"{price:.5f}" if price else "N/A"

        messages.append(
            f"{symbol}\n"
            f"Signal: {action}\n"
            f"Price: {price_text}\n"
            f"Reason: {reason}"
        )

    await update.message.reply_text("\n\n".join(messages))


async def pairs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "جوتێن دراڤێ:\n" + "\n".join(SYMBOLS)
    )


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    now = time.time()

    with lock:
        live_symbols = [
            symbol for symbol in SYMBOLS
            if symbol in last_tick_time
            and now - last_tick_time[symbol] < 15
            and symbol in live_prices
        ]

        waiting_symbols = [
            symbol for symbol in SYMBOLS
            if symbol not in live_symbols
        ]

    if not client:
        api_status = "NOT CONFIGURED"
    elif len(live_symbols) == len(SYMBOLS):
        api_status = "LIVE"
    elif len(live_symbols) > 0:
        api_status = "PARTIAL"
    else:
        api_status = "NO LIVE DATA"

    message = (
        "🤖 BOT STATUS\n\n"
        "Bot: Running\n"
        f"API: {api_status}\n"
        f"Live pairs: {len(live_symbols)}/{len(SYMBOLS)}\n\n"
        "LIVE PAIRS:\n"
    )

    message += (
        "\n".join(live_symbols)
        if live_symbols
        else "No live pairs"
    )

    if waiting_symbols:
        message += "\n\nWAITING PAIRS:\n"
        message += "\n".join(waiting_symbols)

    await update.message.reply_text(message)


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with lock:
        wins = test_results["WIN"]
        losses = test_results["LOSS"]
        ties = test_results["TIE"]
        total = wins + losses + ties

    win_rate = (wins / (wins + losses) * 100) if wins + losses else 0

    await update.message.reply_text(
        "5s Signal Test Stats\n"
        f"Total: {total}\n"
        f"WIN: {wins}\n"
        f"LOSS: {losses}\n"
        f"TIE: {ties}\n"
        f"Win Rate: {win_rate:.1f}%"
    )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing in Railway Variables")

    if client:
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
    app.add_handler(CommandHandler("signal", signal))
    app.add_handler(CommandHandler("pairs", pairs))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("stats", stats))

    logging.info("OTC SIGNAL BOT STARTED")
    app.run_polling()


if __name__ == "__main__":
    main()
