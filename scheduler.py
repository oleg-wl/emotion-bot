"""Генерация случайного расписания напоминаний."""

import os
import random
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WINDOW_START_MIN = 10 * 60  # 10:00
WINDOW_END_MIN = 22 * 60    # 22:00
MIN_GAP_MIN = 3 * 60        # минимум 3 часа между напоминаниями
DAYS_IN_RUN = 7


def get_timezone():
    name = os.environ.get("TIMEZONE", "UTC")
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise SystemExit(f"Неизвестный часовой пояс TIMEZONE={name!r}") from exc


def generate_daily_slots(day, tz, rng=None):
    """Три случайных момента в течение дня с интервалом не менее 3 часов."""
    rng = rng or random
    low = WINDOW_START_MIN
    high = WINDOW_END_MIN

    for _ in range(1000):
        minutes = sorted(rng.sample(range(low, high + 1), 3))
        if (
            minutes[1] - minutes[0] >= MIN_GAP_MIN
            and minutes[2] - minutes[1] >= MIN_GAP_MIN
        ):
            break
    else:
        # Теоретически недостижимо, но оставляем детерминированный запасной вариант.
        minutes = [low, low + MIN_GAP_MIN, low + 2 * MIN_GAP_MIN]

    slots = []
    for m in minutes:
        hour, minute = divmod(m, 60)
        slots.append(datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz))
    return slots


def generate_week_slots(start_date, tz, days=DAYS_IN_RUN, rng=None):
    """Расписание на несколько дней, начиная с start_date (включительно)."""
    slots = []
    for offset in range(days):
        day = start_date + timedelta(days=offset)
        slots.extend(generate_daily_slots(day, tz, rng))
    return slots
