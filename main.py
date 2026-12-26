
import os
import logging
import threading
import time
from collections import deque

from otcharts import Client
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("OTCHARTS_API_KEY")

VENUE = "otc"

SYMBOLS = [
    "EURUSD_otc",
    "GBPUSD_otc",
    "USDJPY_otc",
    "AUDUSD_otc",
    "BTCUSD_otc",
]

TIMEFRAME = 60
HISTORY_LIMIT = 100

EMA_FAST = 9
EMA_SLOW = 21
RSI_PERIOD = 14

MAX_TICK_AGE = 20

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

log = logging.getLogger("OTC_SMART_BOT")

prices = {
    symbol: deque(maxlen=300)
    for symbol in SYMBOLS
}

live_prices = {}
last_tick_time = {}
current_candles = {}

data_lock = threading.Lock()


# =========================
# EMA
# =========================

def ema_series(values, period):

    if len(values) < period:
        return []

    k = 2 / (period + 1)

    result = sum(values[:period]) / period
    output = [result]

    for value in values[period:]:

        result = (
            value * k
            + result * (1 - k)
        )

        output.append(result)

    return output


def ema(values, period):

    series = ema_series(values, period)

    if not series:
        return None

    return series[-1]


# =========================
# RSI
# =========================

def rsi(values, period=14):

    if len(values) < period + 1:
        return None

    gains = []
    losses = []

    for i in range(1, len(values)):

        change = values[i] - values[i - 1]

        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):

        avg_gain = (
            avg_gain * (period - 1)
            + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1)
            + losses[i]
        ) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss

    return 100 - (100 / (1 + rs))


# =========================
# Load Historical Candles
# =========================

def load_history():

    client = Client()

    log.info("Loading OTC candle history")

    for symbol in SYMBOLS:

        try:

            candles = client.candles(
                VENUE,
                symbol,
                tf=TIMEFRAME,
                limit=HISTORY_LIMIT
            )

            closes = [
                float(candle.close)
                for candle in candles
            ]

            if len(closes) < 30:

                raise RuntimeError(
                    f"Not enough candles for {symbol}"
                )

            with data_lock:

                prices[symbol].clear()

                prices[symbol].extend(closes)

            log.info(
                "Loaded %s candles for %s",
                len(closes),
                symbol
            )

        except Exception:

            log.exception(
                "History loading failed for %s",
                symbol
            )

            raise


# =========================
# Live Candle Builder
# =========================

def update_live_candle(symbol, price):

    now = int(time.time())

    minute = now // 60 * 60

    with data_lock:

        live_prices[symbol] = price
        last_tick_time[symbol] = now

        candle = current_candles.get(symbol)

        if candle is None:

            current_candles[symbol] = {
                "time": minute,
                "open": price,
                "high": price,
                "low": price,
                "close": price,
            }

            return

        if candle["time"] != minute:

            prices[symbol].append(
                candle["close"]
            )

            current_candles[symbol] = {
                "time": minute,
                "open": price,
                "high": price,
                "low": price,
                "close": price,
            }

            return

        candle["high"] = max(
            candle["high"],
            price
        )

        candle["low"] = min(
            candle["low"],
            price
        )

        candle["close"] = price


# =========================
# OTC Stream
# =========================

def stream_prices():

    client = Client()

    while True:

        try:

            log.info("Connecting to OTC live stream")

            for tick in client.stream(
                VENUE,
                SYMBOLS
            ):

                symbol = tick.symbol
                price = float(tick.price)

                if symbol not in prices:
                    continue

                if price <= 0:
                    continue

                update_live_candle(
                    symbol,
                    price
                )

        except Exception:

            log.exception(
                "OTC stream disconnected"
            )

            time.sleep(10)


# =========================
# Signal Engine
# =========================

def get_signal(symbol):

    with data_lock:

        price = live_prices.get(symbol)

        tick_time = last_tick_time.get(
            symbol
        )

        values = list(
            prices[symbol]
        )

        candle = current_candles.get(
            symbol
        )

        candle_open = (
            candle["open"]
            if candle
            else None
        )

    if price is None:

        return (
            "WAIT",
            None,
            "Waiting for live price"
        )

    if tick_time is None:

        return (
            "WAIT",
            price,
            "Waiting for tick"
        )

    if time.time() - tick_time > MAX_TICK_AGE:

        return (
            "WAIT",
            price,
            "Live price is stale"
        )

    if len(values) < 30:

        return (
            "WAIT",
            price,
            "Not enough candles"
        )

    fast_series = ema_series(
        values,
        EMA_FAST
    )

    slow = ema(
        values,
        EMA_SLOW
    )

    strength = rsi(
        values,
        RSI_PERIOD
    )

    if (
        not fast_series
        or slow is None
        or strength is None
    ):

        return (
            "WAIT",
            price,
            "Indicators not ready"
        )

    fast = fast_series[-1]

    if len(fast_series) < 2:

        return (
            "WAIT",
            price,
            "Trend not ready"
        )

    previous_fast = fast_series[-2]

    last_close = values[-1]

    # BUY confirmation

    buy_conditions = (

        fast > slow

        and fast > previous_fast

        and 52 < strength < 67

        and price > last_close

        and candle_open is not None

        and price > candle_open
    )

    # SELL confirmation

    sell_conditions = (

        fast < slow

        and fast < previous_fast

        and 33 < strength < 48

        and price < last_close

        and candle_open is not None

        and price < candle_open
    )

    if buy_conditions:

        return (
            "BUY",
            price,
            "EMA trend + RSI + live candle confirmation"
        )

    if sell_conditions:

        return (
            "SELL",
            price,
            "EMA trend + RSI + live candle confirmation"
        )

    return (
        "WAIT",
        price,
        "No strong confirmation"
    )


# =========================
# Market Monitor
# =========================

def monitor_market():

    while True:

        try:

            for symbol in SYMBOLS:

                side, price, reason = get_signal(
                    symbol
                )

                log.info(
                    "%s | %s | %s | %s",
                    symbol,
                    side,
                    price,
                    reason
                )

        except Exception:

            log.exception(
                "Market monitor error"
            )

        time.sleep(5)


# =========================
# Telegram Commands
# =========================

async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    await update.message.reply_text(

        "OTC SMART BOT is running.\n\n"

        "Market: Pocket Option OTC\n"

        "Pairs: 5\n"

        "Indicators: EMA 9/21 + RSI 14\n\n"

        "Use /signal to check all pairs.\n\n"

        "Prediction only. Profit is not guaranteed."
    )


async def signal(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    messages = []

    for symbol in SYMBOLS:

        side, price, reason = get_signal(
            symbol
        )

        emoji = (

            "🟢" if side == "BUY"

            else "🔴" if side == "SELL"

            else "⏳"
        )

        price_text = (

            f"{price:.5f}"

            if price is not None

            else "Unavailable"
        )

        messages.append(

            f"{symbol}\n"

            f"Signal: {side} {emoji}\n"

            f"Price: {price_text}\n"

            f"Reason: {reason}"
        )

    message = "\n\n".join(
        messages
    )

    message += (

        "\n\n⚠️ Prediction only. "

        "Profit is not guaranteed."
    )

    await update.message.reply_text(
        message
    )


# =========================
# Main
# =========================

def main():

    if not BOT_TOKEN:

        raise RuntimeError(
            "BOT_TOKEN missing"
        )

    if not API_KEY:

        raise RuntimeError(
            "OTCHARTS_API_KEY missing"
        )

    os.environ[
        "OTCHARTS_API_KEY"
    ] = API_KEY

    load_history()

    threading.Thread(
        target=stream_prices,
        daemon=True
    ).start()

    threading.Thread(
        target=monitor_market,
        daemon=True
    ).start()

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    app.add_handler(
        CommandHandler("start", start)
    )

    app.add_handler(
        CommandHandler("signal", signal)
    )

    log.info(
        "OTC SMART BOT STARTED"
    )

    app.run_polling()


if __name__ == "__main__":

    main()
