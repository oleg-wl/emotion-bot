"""Телеграм-бот для отслеживания эмоционального интеллекта."""

import os
from datetime import datetime, timedelta, timezone

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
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
    "/schedule — меню расписания (неделя/2 недели/месяц)\n"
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


def schedule_run(context, chat_id, days):
    """Создаёт серию напоминаний на days дней. Возвращает (start_date, end_date)."""
    db = context.bot_data["db"]
    tz = context.bot_data["tz"]

    cancel_chat_jobs(context.application.job_queue, chat_id)
    ACTIVE_REMINDER.pop(chat_id, None)
    PENDING_REASON.pop(chat_id, None)

    today = datetime.now(tz).date()
    start_date = today + timedelta(days=1)
    end_date = start_date + timedelta(days=days - 1)

    run_id = db.start_run(chat_id, start_date, end_date)
    for slot in scheduler.generate_week_slots(start_date, tz, days=days):
        when = slot.astimezone(timezone.utc)
        reminder_id = db.create_reminder(chat_id, run_id, when.isoformat())
        context.application.job_queue.run_once(
            send_reminder,
            when=when,
            data={"chat_id": chat_id, "reminder_id": reminder_id},
            name=f"reminder_{reminder_id}",
        )
    return start_date, end_date


def stop_schedule(context, chat_id):
    """Останавливает расписание и отменяет задания чата."""
    db = context.bot_data["db"]
    cancel_chat_jobs(context.application.job_queue, chat_id)
    ACTIVE_REMINDER.pop(chat_id, None)
    PENDING_REASON.pop(chat_id, None)
    db.stop_run(chat_id)


def schedule_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("1 неделя", callback_data="sch:7"),
            InlineKeyboardButton("2 недели", callback_data="sch:14"),
            InlineKeyboardButton("1 месяц", callback_data="sch:30"),
        ],
        [
            InlineKeyboardButton("🔁 Повторить последнюю", callback_data="sch:repeat"),
            InlineKeyboardButton("⏹ Стоп", callback_data="sch:stop"),
        ],
    ])


async def run_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None:
        return
    chat_id = update.effective_chat.id
    start_date, end_date = schedule_run(context, chat_id, scheduler.DAYS_IN_RUN)
    await update.message.reply_text(
        f"Готово! С {start_date:%d.%m.%Y} по {end_date:%d.%m.%Y} "
        "буду присылать по три напоминания в день (с 10:00 до 22:00)."
    )


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None:
        return
    stop_schedule(context, update.effective_chat.id)
    await update.message.reply_text(STOP_TEXT)


async def schedule_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Выберите длительность расписания:",
        reply_markup=schedule_keyboard(),
    )


async def schedule_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    chat_id = update.effective_chat.id
    data = query.data

    if data == "sch:stop":
        stop_schedule(context, chat_id)
        await query.edit_message_text(STOP_TEXT)
        return

    if data == "sch:repeat":
        days = context.bot_data["db"].get_last_run_days(chat_id)
        if not days:
            await query.edit_message_text("Предыдущей серии нет. Выберите длительность.")
            return
    else:
        days = int(data.split(":")[1])

    start_date, end_date = schedule_run(context, chat_id, days)
    await query.edit_message_text(
        f"Готово! С {start_date:%d.%m.%Y} по {end_date:%d.%m.%Y} "
        f"({days} дн.) буду присылать по три напоминания в день (с 10:00 до 22:00)."
    )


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


COMMANDS = [
    BotCommand("start", "описание и помощь"),
    BotCommand("run", "запустить неделю напоминаний"),
    BotCommand("schedule", "меню расписания"),
    BotCommand("podskazka", "список основных эмоций"),
    BotCommand("status", "последние ответы и пропуски"),
    BotCommand("stop", "остановить напоминания"),
    BotCommand("api", "получить API-токен"),
]


async def reschedule_pending(application: Application) -> None:
    """Восстанавливает напоминания и регистрирует меню команд."""
    await application.bot.set_my_commands(COMMANDS)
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
    application.add_handler(CommandHandler("schedule", schedule_command))
    application.add_handler(CallbackQueryHandler(schedule_callback, pattern="^sch:"))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
    )

    application.post_init = reschedule_pending
    application.run_polling()


if __name__ == "__main__":
    main()

