import os
import logging
import requests
from telegram import Update
logging.info("NEW SMART BOT CODE RUNNING")
from telegram.ext import Application, CommandHandler, ContextTypes

TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("TWELVE_DATA_API_KEY")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("سڵاو! 🤖 بوتێ EUR/USD چالاکە.\n/sign​al بۆ سیگناڵ.")

async def signal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        url = "https://api.twelvedata.com/time_series"
        params = {
            "symbol": "EUR/USD",
            "interval": "5min",
            "outputsize": 30,
            "apikey": API_KEY
        }
        response = requests.get(url, params=params, timeout=15)
        data = response.json()

        if "values" not in data:
            await update.message.reply_text("نەشیا داتای بازاڕ بهێنمە. API Key و پەیوەندی بپشکنە.")
            return

        candles = data["values"]
        old = float(candles[5]["close"])
        new = float(candles[0]["close"])

        if new > old:
            result = "BUY 🟢"
        elif new < old:
            result = "SELL 🔴"
        else:
            result = "WAIT ⏳"

        await update.message.reply_text(
            f"EUR/USD\nسیگناڵ: {result}\n"
            f"نرخ: {new}\n"
            "⚠️ ئەڤە تەنها پێشبینییە، قازانج دڵنیایی نینە."
        )
    except Exception:
        await update.message.reply_text("کێشەیەک هەیە؛ دووبارە هەوڵ بدە.")

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("signal", signal))
    app.run_polling()

if __name__ == "__main__":
    main()
