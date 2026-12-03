import asyncio
import logging
import os
from typing import List, Tuple
from urllib.parse import urlparse

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from db import Database
from epub_builder import build_epub

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
DAILY_CHAPTER_CAP = 1000
STEP_TIMEOUT_SECONDS = 600  # 10 minutes

WAITING_DOWNLOAD_URL, WAITING_LOGIN_LINK = range(2)
db = Database()


def is_valid_wtr_lab_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
        host = (parsed.netloc or "").lower()
        return parsed.scheme in ("http", "https") and (
            host == "wtr-lab.com" or host.endswith(".wtr-lab.com")
        )
    except Exception:
        return False


async def fetch_novel_outline(url: str) -> Tuple[str, List[Tuple[int, str]]]:
    await asyncio.sleep(0.2)
    return "Sample WTR Novel", [(1, "Chapter 1: Beginning"), (2, "Chapter 2: Awakening")]


async def fetch_single_chapter(url: str, chapter_index: int, chapter_title: str) -> str:
    await asyncio.sleep(0.2)
    return f"<p>Content for {chapter_title} from {url}.</p>"


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    text = (
        "📚 *Personal WTR-Lab EPUB Downloader*\n\n"
        "Runs on this server. Tasks are stored in a local SQLite database.\n\n"
        "*Commands*\n"
        "/download — queue a wtr-lab.com novel for `.epub`\n"
        "/login — magic-link login (if shared session is logged out)\n"
        "/queue — global wait list\n"
        "/tasks — recent tasks\n"
        "/mytasks — your tasks only\n"
        "/continue — re-queue your latest failed/cancelled task\n"
        "/cancel — cancel your pending/running tasks\n"
        "/status — worker status\n"
        "/cap — show daily chapter limit\n\n"
        f"• Up to {DAILY_CHAPTER_CAP} new chapters/day from site (cached chapters on server are free)\n"
        "• Chat steps (`/download`, `/login`) expire after 10 minutes\n"
        "• Only links from `wtr-lab.com` are accepted."
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def cap_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    user_id = update.effective_user.id
    used = db.get_daily_used(user_id)
    remaining = max(0, DAILY_CHAPTER_CAP - used)
    await update.message.reply_text(
        f"📊 *Daily Chapter Limit*\n"
        f"• Limit: `{DAILY_CHAPTER_CAP}` new chapters/day\n"
        f"• Used today: `{used}`\n"
        f"• Remaining today: `{remaining}`\n"
        f"• Cached chapters already on server: `Free (0 cap)`",
        parse_mode="Markdown",
    )


async def queue_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    items = db.get_queue()
    if not items:
        await update.message.reply_text("📭 Queue is currently empty.")
        return
    lines = ["🕒 *Global Queue*"]
    for idx, item in enumerate(items, start=1):
        lines.append(
            f"{idx}. Task #{item['id']} — `{item['status']}` "
            f"({item['fetched_chapters']}/{item['total_chapters'] or '?'})"
        )
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def tasks_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    rows = db.get_recent_tasks(10)
    if not rows:
        await update.message.reply_text("No tasks found.")
        return
    lines = ["📋 *Recent Tasks*"]
    for r in rows:
        lines.append(
            f"• #{r['id']} — `{r['status']}` ({r['fetched_chapters']}/{r['total_chapters'] or '?'})"
        )
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def mytasks_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    user_id = update.effective_user.id
    rows = db.get_user_tasks(user_id, 10)
    if not rows:
        await update.message.reply_text("Aapka abhi koi task nahi hai.")
        return
    lines = ["👤 *Your Tasks*"]
    for r in rows:
        lines.append(
            f"• #{r['id']} — `{r['status']}` ({r['fetched_chapters']}/{r['total_chapters'] or '?'})"
        )
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def continue_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    user_id = update.effective_user.id
    task_id = db.requeue_latest_failed(user_id)
    if task_id:
        await update.message.reply_text(f"♻️ Task #{task_id} re-queued.")
    else:
        await update.message.reply_text("Koi failed ya cancelled task nahi mila re-queue karne ke liye.")


async def cancel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    user_id = update.effective_user.id
    count = db.cancel_user_tasks(user_id)
    await update.message.reply_text(f"🛑 Cancelled `{count}` pending/running task(s).", parse_mode="Markdown")


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    worker_running = bool(context.bot_data.get("worker_alive"))
    q_len = len(db.get_queue())
    await update.message.reply_text(
        f"⚙️ *Worker Status*\n• Worker: `{'Online' if worker_running else 'Starting'}`\n• Active/Queued: `{q_len}`",
        parse_mode="Markdown",
    )


async def step_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update and update.effective_message:
        await update.effective_message.reply_text("⏳ Step timed out after 10 minutes. Command dobara bhejein.")
    return ConversationHandler.END


async def download_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not update.message:
        return ConversationHandler.END
    await update.message.reply_text(
        "🔗 `wtr-lab.com` novel ka link bhejein (10 minutes mein expire hoga):",
        parse_mode="Markdown",
    )
    return WAITING_DOWNLOAD_URL


async def download_receive_url(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not update.message or not update.effective_user:
        return ConversationHandler.END
    url = (update.message.text or "").strip()
    if not is_valid_wtr_lab_url(url):
        await update.message.reply_text(
            "❌ Sirf `wtr-lab.com` ka valid URL bhejein ya `/cancel` karein.",
            parse_mode="Markdown",
        )
        return WAITING_DOWNLOAD_URL

    user_id = update.effective_user.id
    task_id = db.create_task(user_id=user_id, url=url)
    await update.message.reply_text(
        f"✅ Task *#{task_id}* queue mein add ho gaya hai. Complete hone par `.epub` bhej diya jayega.",
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def login_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not update.message:
        return ConversationHandler.END
    await update.message.reply_text("🔑 Magic-link URL bhejein (10 minutes mein expire hoga):")
    return WAITING_LOGIN_LINK


async def login_receive_link(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not update.message:
        return ConversationHandler.END
    link = (update.message.text or "").strip()
    if not link.startswith(("http://", "https://")):
        await update.message.reply_text("❌ Valid URL bhejein.")
        return WAITING_LOGIN_LINK
    context.bot_data["magic_link_set"] = True
    await update.message.reply_text("✅ Magic-link session update kar diya gaya hai.")
    return ConversationHandler.END


async def worker_loop(app: Application) -> None:
    app.bot_data["worker_alive"] = True
    while True:
        task_id = None
        user_id = None
        try:
            task = db.pop_next_queued_task()
            if not task:
                await asyncio.sleep(2)
                continue

            task_id = task["id"]
            user_id = task["user_id"]
            url = task["url"]

            novel_title, chapter_list = await fetch_novel_outline(url)
            total_chapters = len(chapter_list)
            db.update_task_progress(task_id, 0, total_chapters, 0, novel_title=novel_title)

            compiled_chapters: List[Tuple[int, str, str]] = []
            new_fetched_today = 0

            for idx, ch_title in chapter_list:
                if db.is_task_cancelled(task_id):
                    break

                cached = db.get_cached_chapter(url, idx)
                if cached:
                    compiled_chapters.append((idx, cached["title"], cached["content_html"]))
                else:
                    already_used = db.get_daily_used(user_id) + new_fetched_today
                    if already_used >= DAILY_CHAPTER_CAP:
                        raise RuntimeError(f"Daily chapter limit ({DAILY_CHAPTER_CAP}) reached.")

                    html_body = await fetch_single_chapter(url, idx, ch_title)
                    db.save_chapter(url, idx, ch_title, html_body)
                    new_fetched_today += 1
                    compiled_chapters.append((idx, ch_title, html_body))

                db.update_task_progress(
                    task_id=task_id,
                    fetched_chapters=len(compiled_chapters),
                    total_chapters=total_chapters,
                    last_chapter_index=idx,
                )

            db.add_daily_used(user_id, new_fetched_today)

            if db.is_task_cancelled(task_id):
                db.finish_task(task_id, "cancelled", error_msg="Cancelled by user.")
                continue

            epub_path = build_epub(novel_title=novel_title, chapters=compiled_chapters)
            db.finish_task(task_id, "completed", epub_path=epub_path)

            with open(epub_path, "rb") as f:
                await app.bot.send_document(
                    chat_id=user_id,
                    document=f,
                    filename=os.path.basename(epub_path),
                    caption=f"📖 *{novel_title}* (`{len(compiled_chapters)}` chapters) ready!",
                    parse_mode="Markdown",
                )

        except Exception as exc:
            logger.exception("Task failed: %s", exc)
            if task_id is not None:
                db.finish_task(task_id, "failed", error_msg=str(exc))
                if user_id is not None:
                    try:
                        await app.bot.send_message(
                            chat_id=user_id,
                            text=f"❌ Task #{task_id} failed: `{exc}`\nUse `/continue` to retry.",
                            parse_mode="Markdown",
                        )
                    except Exception:
                        pass


async def post_init(app: Application) -> None:
    app.bot_data["worker_task"] = asyncio.create_task(worker_loop(app))


async def post_shutdown(app: Application) -> None:
    wt = app.bot_data.get("worker_task")
    if wt:
        wt.cancel()


def main() -> None:
    if BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
        raise RuntimeError("BOT_TOKEN environment variable set karein.")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler("download", download_start),
            CommandHandler("login", login_start),
        ],
        states={
            WAITING_DOWNLOAD_URL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, download_receive_url),
                ConversationHandler.TIMEOUT: [MessageHandler(filters.ALL, step_timeout)],
            ],
            WAITING_LOGIN_LINK: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, login_receive_link),
                ConversationHandler.TIMEOUT: [MessageHandler(filters.ALL, step_timeout)],
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_cmd)],
        conversation_timeout=STEP_TIMEOUT_SECONDS,
    )

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("cap", cap_cmd))
    app.add_handler(CommandHandler("queue", queue_cmd))
    app.add_handler(CommandHandler("tasks", tasks_cmd))
    app.add_handler(CommandHandler("mytasks", mytasks_cmd))
    app.add_handler(CommandHandler("continue", continue_cmd))
    app.add_handler(CommandHandler("cancel", cancel_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(conv_handler)

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
    
