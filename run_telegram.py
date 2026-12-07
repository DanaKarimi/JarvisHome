import tempfile
from pathlib import Path
import httpx
from telegram import BotCommand, Update
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters
from telegram.request import HTTPXRequest
from adapters.telegram_adapter import TelegramAdapter
from config.settings import settings
from core.logger import jarvis_logger
from core.orchestrator import JarvisOrchestrator


DEFAULT_BOT_COMMANDS = [
    BotCommand("tasks", "List your active tasks"),
    BotCommand("board", "View the Shared Family Board"),
    BotCommand("trace", "X-Ray Mind: inspect latest decision trace"),
    BotCommand("dnd", "Toggle Focus/DND mode (/dnd on | /dnd off)"),
    BotCommand("approvals", "List pending RED-light approval requests"),
]


async def safe_register_bot_commands(app: Application) -> None:
    """
    Registers Telegram menu commands inside a try/except block so a rate-limit
    (`telegram.error.RetryAfter` / Flood control exceeded) logs a warning and NEVER aborts startup.
    """
    try:
        await app.bot.set_my_commands(DEFAULT_BOT_COMMANDS)
        jarvis_logger.debug("Registered Telegram bot menu commands")
    except Exception as exc:
        jarvis_logger.bind(error=str(exc)).warning(
            "Skipping set_my_commands due to rate-limit or network error; continuing bot startup"
        )


def build_ipv4_httpx_request() -> HTTPXRequest:
    """
    Forces IPv4 (`local_address="0.0.0.0"`) via httpx.AsyncHTTPTransport so Python never hangs
    on broken IPv6 routes when connecting to api.telegram.org.
    Uses 30.0s timeouts across connect/read/write/pool to tolerate cellular/VPN latency spikes.
    """
    return HTTPXRequest(
        connect_timeout=30.0,
        read_timeout=30.0,
        write_timeout=30.0,
        pool_timeout=30.0,
        httpx_kwargs={
            "transport": httpx.AsyncHTTPTransport(local_address="0.0.0.0"),
        },
    )


def build_telegram_application(
    adapter: TelegramAdapter | None = None,
    token: str | None = None,
) -> Application:
    bot_token = (token or settings.TELEGRAM_BOT_TOKEN or "").strip()
    if not bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured in .env or settings.")

    tg_adapter = adapter or TelegramAdapter(orchestrator=JarvisOrchestrator())

    async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.effective_user or not update.message:
            return
        tid = update.effective_user.id
        text = update.message.text or update.message.caption or ""
        attachments: list[Path] = []

        try:
            if update.message.voice:
                tg_file = await update.message.voice.get_file()
                tmp = Path(tempfile.gettempdir()) / f"tg_voice_{update.message.voice.file_unique_id}.ogg"
                await tg_file.download_to_drive(custom_path=str(tmp))
                attachments.append(tmp)
            elif update.message.document:
                tg_file = await update.message.document.get_file()
                fname = update.message.document.file_name or "document.pdf"
                tmp = Path(tempfile.gettempdir()) / f"tg_doc_{fname}"
                await tg_file.download_to_drive(custom_path=str(tmp))
                attachments.append(tmp)

            rendered = tg_adapter.handle_telegram_message(
                telegram_id=tid,
                text=text,
                attachments=attachments,
            )
            await update.message.reply_text(
                rendered["text"],
                reply_markup=rendered["reply_markup"],
            )
        except PermissionError as exc:
            await update.message.reply_text(f"Access denied: {exc}")

    async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.callback_query or not update.effective_user:
            return
        query = update.callback_query
        await query.answer()
        try:
            res = tg_adapter.handle_approval_callback(
                telegram_id=update.effective_user.id,
                callback_data=query.data or "",
            )
            await query.edit_message_text(res["message"])
        except PermissionError as exc:
            await query.edit_message_text(f"Unauthorized: {exc}")

    app = (
        Application.builder()
        .token(bot_token)
        .request(build_ipv4_httpx_request())
        .get_updates_request(build_ipv4_httpx_request())
        .build()
    )
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.ALL, on_message))
    return app


if __name__ == "__main__":
    jarvis_logger.info("Starting Jarvis Telegram Bot Bridge...")
    application = build_telegram_application()
    application.run_polling(bootstrap_retries=0)
