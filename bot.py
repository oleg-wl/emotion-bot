"""Телеграм-бот для отслеживания эмоционального интеллекта."""

import os
from datetime import datetime, timedelta, timezone

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import api
import database
import scheduler

WELCOME = (
    "Привет! Я бот для отслеживания эмоционального интеллекта.\n\n"
    "Каждый день в течение недели я буду присылать три напоминания в случайное время "
    "(с 10:00 до 22:00) с вопросом о твоих эмоциях.\n\n"
    "Команды:\n"
    "/start — это описание\n"
    "/run — запустить неделю напоминаний\n"
    "/podskazka — список основных эмоций\n"
    "/status — последние ответы и пропущенные напоминания\n"
    "/stop — остановить напоминания\n"
    "/api — получить API-токен для доступа к своим ответам"
)

QUESTION = "Какие эмоции ты сейчас чувствуешь?"
EMOTION_SAVED = "Записал(а) эмоцию. Почему? Кратко опиши причину."
REASON_SAVED = "Спасибо! Эмоция и причина сохранены."
STOP_TEXT = "Расписание остановлено. Больше напоминаний не будет. Историю можно посмотреть через /status."

PODSKAZKA = (
    "Эмоции из книги «Эмоциональный интеллект в сложных коммуникациях»:\n"
    "• страх\n"
    "• гнев\n"
    "• печаль\n"
    "• радость"
)

# Состояние диалога (в памяти процесса):
#   ACTIVE_REMINDER[chat_id] -> id напоминания, на которое сейчас отвечают
#   PENDING_REASON[chat_id]  -> id ответа, ждущего причину
ACTIVE_REMINDER = {}
PENDING_REASON = {}


def load_env(path=".env"):
    """Загружает переменные из .env без внешних зависимостей."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)


def utcnow():
    return datetime.now(timezone.utc)


def parse_iso(value):
    return datetime.fromisoformat(value)


def cancel_chat_jobs(job_queue, chat_id):
    for job in job_queue.jobs():
        data = job.data
        if isinstance(data, dict) and data.get("chat_id") == chat_id:
            job.schedule_removal()


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(WELCOME)


async def podskazka_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(PODSKAZKA)


async def run_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None:
        return
    db = context.bot_data["db"]
    tz = context.bot_data["tz"]
    chat_id = update.effective_chat.id

    # Сбрасываем предыдущее расписание и состояние диалога.
    cancel_chat_jobs(context.application.job_queue, chat_id)
    ACTIVE_REMINDER.pop(chat_id, None)
    PENDING_REASON.pop(chat_id, None)

    today = datetime.now(tz).date()
    start_date = today + timedelta(days=1)
    end_date = start_date + timedelta(days=scheduler.DAYS_IN_RUN - 1)

    run_id = db.start_run(chat_id, start_date, end_date)
    for slot in scheduler.generate_week_slots(start_date, tz):
        when = slot.astimezone(timezone.utc)
        reminder_id = db.create_reminder(chat_id, run_id, when.isoformat())
        context.application.job_queue.run_once(
            send_reminder,
            when=when,
            data={"chat_id": chat_id, "reminder_id": reminder_id},
            name=f"reminder_{reminder_id}",
        )

    await update.message.reply_text(
        f"Готово! С {start_date:%d.%m.%Y} по {end_date:%d.%m.%Y} "
        "буду присылать по три напоминания в день (с 10:00 до 22:00)."
    )


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None:
        return
    db = context.bot_data["db"]
    chat_id = update.effective_chat.id

    cancel_chat_jobs(context.application.job_queue, chat_id)
    ACTIVE_REMINDER.pop(chat_id, None)
    PENDING_REASON.pop(chat_id, None)
    db.stop_run(chat_id)

    await update.message.reply_text(STOP_TEXT)


async def api_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None:
        return
    db = context.bot_data["db"]
    chat_id = update.effective_chat.id
    token = db.get_or_create_api_token(chat_id)
    base = context.bot_data.get("api_base", "http://localhost:8080")
    await update.message.reply_text(
        "Ваш API-токен для доступа к своим ответам:\n\n"
        f"{token}\n\n"
        "Пример запроса:\n"
        f'curl -H "Authorization: Bearer {token}" {base}/responses\n\n'
        "Токен привязан к вашему чату и даёт доступ только к вашим записям. "
        "Храните его в секрете."
    )


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None:
        return
    db = context.bot_data["db"]
    tz = context.bot_data["tz"]
    chat_id = update.effective_chat.id

    parts = []

    rows = db.get_last_responses(chat_id, 3)
    if rows:
        parts.append("Последние ответы:")
        for row in rows:
            ts = parse_iso(row["created_at"]).astimezone(tz).strftime("%d.%m.%Y %H:%M")
            reason = row["reason"] if row["reason"] else "—"
            parts.append(f"{ts}\n  Эмоция: {row['emotion']}\n  Причина: {reason}")
    else:
        parts.append("Ответов пока нет.")

    missed = db.get_missed_reminders(chat_id, utcnow().isoformat())
    if missed:
        first = missed[0]
        ts = parse_iso(first["scheduled_at"]).astimezone(tz).strftime("%d.%m.%Y %H:%M")
        ACTIVE_REMINDER[chat_id] = first["id"]
        parts.append(f"Есть пропущенное напоминание ({ts}).")
        parts.append(QUESTION)
    else:
        parts.append("Пропущенных напоминаний нет.")

    await update.message.reply_text("\n\n".join(parts))


async def send_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.bot_data["db"]
    data = context.job.data
    chat_id = data["chat_id"]
    reminder_id = data["reminder_id"]

    ACTIVE_REMINDER.pop(chat_id, None)
    PENDING_REASON.pop(chat_id, None)
    db.mark_sent(reminder_id, utcnow().isoformat())
    await context.bot.send_message(chat_id, QUESTION)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None or update.message is None:
        return
    db = context.bot_data["db"]
    chat_id = update.effective_chat.id
    text = update.message.text.strip()

    pending_response_id = PENDING_REASON.get(chat_id)
    if pending_response_id is not None:
        db.save_reason(pending_response_id, text)
        PENDING_REASON.pop(chat_id, None)
        await update.message.reply_text(REASON_SAVED)
        return

    reminder_id = ACTIVE_REMINDER.pop(chat_id, None)
    if reminder_id is None:
        reminder_id = db.get_latest_unanswered_reminder_id(chat_id, utcnow().isoformat())

    response_id = db.save_emotion(chat_id, reminder_id, text)
    PENDING_REASON[chat_id] = response_id
    await update.message.reply_text(EMOTION_SAVED)


async def reschedule_pending(application: Application) -> None:
    """После перезапуска восстанавливает будущие напоминания."""
    db = application.bot_data["db"]
    now = utcnow()
    for reminder in db.get_pending_reminders():
        when = parse_iso(reminder["scheduled_at"])
        if when <= now:
            continue
        application.job_queue.run_once(
            send_reminder,
            when=when,
            data={"chat_id": reminder["chat_id"], "reminder_id": reminder["id"]},
            name=f"reminder_{reminder['id']}",
        )


def main() -> None:
    load_env()

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit(
            "TELEGRAM_BOT_TOKEN не задан. Укажите его в переменной окружения "
            "или в файле .env."
        )

    db = database.Database(os.environ.get("DATABASE_PATH", "emotions.db"))
    tz = scheduler.get_timezone()

    application = Application.builder().token(token).build()
    application.bot_data["db"] = db
    application.bot_data["tz"] = tz
    application.bot_data["api_base"] = os.environ.get("API_PUBLIC_URL", "http://localhost:8080")

    api.start_api(
        db,
        os.environ.get("API_HOST", "0.0.0.0"),
        int(os.environ.get("API_PORT", "8080")),
        os.environ.get("API_CERT"),
        os.environ.get("API_KEY"),
    )

    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("run", run_command))
    application.add_handler(CommandHandler("podskazka", podskazka_command))
    application.add_handler(CommandHandler("status", status_command))
    application.add_handler(CommandHandler("stop", stop_command))
    application.add_handler(CommandHandler("api", api_command))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
    )

    application.post_init = reschedule_pending
    application.run_polling()


if __name__ == "__main__":
    main()

