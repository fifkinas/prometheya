"""
Єдина точка роботи з часом.

Контейнер живе в TZ=Europe/Kyiv, а колонки в базі мають тип timestamptz.
Через це наївний datetime.now() у порівняннях із timestamptz зсував вікна
вибірки на 2-3 години, а datetime.min поруч з aware-значенням валив sorted()
з TypeError. Усі нові розрахунки часу мають іти через ці функції.
"""

from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo

KYIV_TZ = ZoneInfo("Europe/Kyiv")

# Aware-межа для сортування записів без часу подання.
EPOCH = datetime.min.replace(tzinfo=ZoneInfo("UTC"))


def now_kyiv() -> datetime:
    """Поточний момент із часовим поясом заводу."""
    return datetime.now(KYIV_TZ)


def today_kyiv() -> date:
    """Сьогоднішня дата за київським часом (а не за часом процесу)."""
    return datetime.now(KYIV_TZ).date()


def start_of_day_kyiv(day: date | None = None) -> datetime:
    """Опівніч указаної доби як aware-значення — придатне для порівняння з timestamptz."""
    target = day or today_kyiv()
    return datetime(target.year, target.month, target.day, tzinfo=KYIV_TZ)


def days_ago_start(days: int) -> datetime:
    """Опівніч доби, що була N днів тому."""
    return start_of_day_kyiv(today_kyiv() - timedelta(days=days))


def to_kyiv(dt: datetime | None) -> datetime | None:
    """Переводить значення з бази в київський час; наївне вважає UTC."""
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    return dt.astimezone(KYIV_TZ)


def as_aware(dt: datetime | None) -> datetime:
    """Значення для сортування: None перетворюється на найранішу можливу мітку."""
    return to_kyiv(dt) or EPOCH


def content_disposition(filename: str) -> dict[str, str]:
    """
    Заголовок вивантаження файлу з українською назвою.

    HTTP-заголовки кодуються latin-1, тому кирилиця в filename валила відповідь
    з UnicodeEncodeError (звіти взагалі не вивантажувалися). За RFC 5987 віддаємо
    ASCII-запасний варіант плюс filename* у відсотковому кодуванні UTF-8.
    """
    import re
    from urllib.parse import quote

    stripped = filename.encode("ascii", "ignore").decode("ascii")
    # Якщо після відкидання кирилиці не лишилось нічого змістовного
    # (напр. «Звіт_2026-08-06.xlsx» -> «__2026-08-06.xlsx»), беремо родову назву.
    if not re.search(r"[A-Za-z0-9]", stripped.rsplit(".", 1)[0]):
        suffix = filename.rsplit(".", 1)[-1] if "." in filename else "xlsx"
        stripped = f"report.{suffix}"

    quoted = quote(filename, safe="")
    return {"Content-Disposition": f"attachment; filename=\"{stripped}\"; filename*=UTF-8''{quoted}"}
