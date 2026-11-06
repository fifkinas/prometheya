"""The 08:45 stock forecast (split out of scheduler_service).

Registered in scheduler_service under job_guard. Since «АВ-3» the list of what
runs short is `stock_alerts`, read by the 08:45 message and by the director's
evening digest alike; the 08:45 message itself is unchanged, word for word.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.logger import logger
from core.permissions import Permission
from core.timeutils import now_kyiv
from database.config import AsyncSessionLocal
from database.models import Material, MaterialTransaction
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission
from services.telegram_service import escape_html, notify_chats

# A material that lasts this many days or fewer at last week's pace is short.
STOCK_DAYS_AHEAD = Decimal(3)


@dataclass(frozen=True)
class StockAlert:
    """One material that runs out within `STOCK_DAYS_AHEAD` days, or is out.

    `days_left` is None for a material at zero that nobody used last week:
    there is no pace to divide by, and it is out all the same.
    """

    name: str
    unit: str
    stock: Decimal
    days_left: Decimal | None
    daily_usage: Decimal


async def weekly_consumption(db: AsyncSession, since: datetime) -> dict[int, Decimal]:
    """What each material was used up by since `since`: issued and written off, less returned.

    One aggregate for all materials instead of a query per material — this used
    to be a textbook N+1: a warehouse of 40 items meant 41 queries every
    morning, each of them reading material_transactions with no index.

    Two kinds of row are not use («Ж-4a»). A transfer's source leg is negative
    and nothing was used: the material only changed warehouse. A return is
    material coming back, so it nets against the issues: 10 taken and 4
    brought back is 6 used, not 10 — counting the 10 would call the warehouse
    short days early and send somebody to buy what is lying on the shelf. The
    net is floored at 0: a week with more returned than taken used nothing.
    """
    rows = await db.execute(
        select(MaterialTransaction.material_id, func.sum(MaterialTransaction.amount))
        .where(
            or_(
                and_(MaterialTransaction.amount < 0, MaterialTransaction.tx_type != "TRANSFER"),
                MaterialTransaction.tx_type == "RETURN",
            ),
            MaterialTransaction.timestamp >= since,
        )
        .group_by(MaterialTransaction.material_id)
    )
    return {material_id: max(Decimal(0), -Decimal(net or 0)) for material_id, net in rows.all()}


async def stock_alerts(db: AsyncSession, now: datetime | None = None) -> list[StockAlert]:
    """Every material short at last week's pace, in the order the table holds them."""
    materials = (await db.execute(select(Material))).scalars().all()
    if not materials:
        return []
    usage_by_material = await weekly_consumption(db, (now or now_kyiv()) - timedelta(days=7))
    alerts: list[StockAlert] = []
    for mat in materials:
        # Decimal(7), not 7.0: the quantities are Numeric now, and
        # Decimal / float is a TypeError rather than a rounding question.
        avg_daily_usage = usage_by_material.get(mat.id, Decimal(0)) / Decimal(7)
        if avg_daily_usage > 0:
            days_left = mat.current_stock / avg_daily_usage
            if days_left <= STOCK_DAYS_AHEAD:
                alerts.append(
                    StockAlert(mat.name, mat.unit, mat.current_stock, days_left, avg_daily_usage)
                )
        elif mat.current_stock <= 0:
            alerts.append(StockAlert(mat.name, mat.unit, mat.current_stock, None, avg_daily_usage))
    return alerts


def alert_line(alert: StockAlert) -> str:
    """The 08:45 message's paragraph for one material, exactly as it has always read.

    Both the name and the unit are typed in the warehouse panel, and this whole
    message goes out with parse_mode="HTML": one material called «Кабель <2.5>»
    would cost Telegram's 400, which is never retried, and the morning forecast
    would reach nobody. The quantities are Decimals the server formats.
    """
    name = escape_html(alert.name)
    unit = escape_html(alert.unit)
    if alert.days_left is None:
        return f"🚨 <b>{name}</b>: ПОВНІСТЮ ЗАКІНЧИВСЯ НА СКЛАДІ!"
    return (
        f"⚠️ <b>{name}</b>: Залишок {alert.stock:.1f} {unit}.\n"
        f"📉 Вистачить на <b>{alert.days_left:.1f} днів</b> (Витрата: {alert.daily_usage:.1f} {unit}/день)."
    )


async def analyze_stock_and_predict(db: AsyncSession | None = None) -> None:
    """🤖 AI analytics: how many days the materials last, and a warning to whoever buys them."""
    if db is not None:
        await _predict(db)
        return
    async with AsyncSessionLocal() as session:
        try:
            await _predict(session)
        except Exception as e:
            # Re-raised, like the export and the backup. job_guard turns an
            # escaping exception into a Sentry event and a Telegram message to
            # the director; a job that swallows its own defeats that, and a
            # silent failure of the stock forecast is indistinguishable from
            # "nothing is running low".
            logger.error(f"[AI ПРЕДИКТОР] Помилка аналітики складу: {e}", exc_info=True)
            raise


async def _predict(db: AsyncSession) -> None:
    alerts = [alert_line(alert) for alert in await stock_alerts(db)]
    if alerts:
        # The message says «Час робити закупівлі!», so the reader has
        # to be somebody who may act on the warehouse rather than only
        # look at it. MANAGE_WAREHOUSE is that right — VIEW_WAREHOUSE
        # is the reading half and would tell a foreman to go and buy
        # cable he cannot book in. Today: «Директор» and «Програміст»,
        # plus whatever storekeeper's bundle the director ticks it
        # into, which is the point of deriving it.
        #
        # It read `system_role == "super_admin"` until «Ж-1b»
        # (05.09.2026), a literal that named the director and the
        # shift supervisor because both wore the top bundle. The shift
        # supervisor is off it now and is deliberately NOT here: his
        # eleven rights include VIEW_WAREHOUSE and stop there — he
        # settles the working day, he does not order materials.
        recipients = await workers_with_permission(db, Permission.MANAGE_WAREHOUSE)
        chat_ids = await filter_chats(db, "low_stock", recipients)

        msg = "🤖 <b>AI ПРОГНОЗ СКЛАДУ</b> 🤖\n\nЧас робити закупівлі! Наступні матеріали критично закінчуються:\n\n"
        msg += "\n\n".join(alerts)
        msg += "\n\n<i>Згенеровано автоматично на основі аналізу витрат за останні 7 днів.</i>"

        await notify_chats(chat_ids, msg)
