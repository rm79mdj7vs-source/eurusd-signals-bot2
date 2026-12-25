import os
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

TOKEN = os.getenv("BOT_TOKEN")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "سڵاو! 🤖 بوتێ سیگناڵێ EUR/USD چالاکە.\n\n"
        "/signal - وەرگرتنا سیگناڵ"
    )

async def signal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "EUR/USD\n"
        "سیگناڵ: WAIT ⏳\n"
        "بازار پێدڤی بە چاڤەرێکرنێ هەیە.\n"
        "⚠️ ئەڤ بوتە پێشبینیە، قازانجێ دڵنیایی نینە."
    )

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("signal", signal))
    app.run_polling()

if __name__ == "__main__":
    main()
