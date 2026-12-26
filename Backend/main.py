import asyncio
import contextlib
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import TypedDict, cast

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.routers import (
    accesses,
    admin,
    assistant,
    audio,
    auth,
    battery_colors,
    catalog_media,
    catalog_tuning,
    changes,
    devices,
    director,
    door_events,
    floor,
    foreman,
    foreman_warehouse,
    hik,
    home,
    instructions,
    order_drafts,
    order_insight,
    orders,
    people,
    personnel,
    print_agent,
    production,
    production_reads,
    shipments,
    stats,
    view_as,
    warehouse,
    websocket,
    workers,
)
from api.routers import (
    print as print_router,
)
from core import e2e_two_factor, http
from core.errors import DomainError
from core.label_layout_registry import refresh_label_layouts
from core.log_context import log_context
from core.logger import logger
from core.observability import init_sentry
from core.origin import CORS_ORIGINS, FOREIGN_ORIGIN_DETAIL, UNSAFE_METHODS, foreign_origin
from core.printer_registry import refresh_printers
from core.quarantine import QUARANTINE_BANNER, is_quarantined
from core.role_registry import refresh_roles
from core.security import (
    RequestReader,
    kiosk_gate_report,
    refresh_kiosk_settings,
    session_security_warnings,
)
from core.spec_registry import refresh_specs
from core.stealth import sees_hidden
from core.stealth_floor import PROBES, floor_mask, mask_body, refresh_hidden
from database.config import AsyncSessionLocal, get_db
from services import catalog_tuning_service, contact_losses, telegram_service
from services import changes as changes_service
from services.assistant import sweep_stale_answers
from services.health_service import floor_quiet as floor_quiet_read
from services.health_service import health_snapshot
from services.label_run import recover_after_restart as recover_label_runs
from services.printer_service import condition_poller, print_worker
from services.production_service import close_stale_bindings
from services.scheduler_service import scheduler, start_scheduler
from services.ws_manager import manager

# Initialised before the application is created, so startup errors are caught too.
init_sentry()


async def record_backend_start() -> None:
    """«ЗС-1a»: this start, kept for good, so a table's silence can be told from a deploy.

    A failure is a line: the plant works without it, a dead backend does not.
    """
    try:
        async with AsyncSessionLocal() as db:
            await contact_losses.record_start(db, changes_service.app_version())
    except Exception as exc:
        logger.warning("[CONTACT] This start of the backend was not recorded: %r", exc)


async def restamp_models_at_startup() -> None:
    """«Р-25h»: rewrite the confirmed battery models stamped by an older classifier.

    Its own task, so a model or two of restamping never holds up the boot or
    the health check; each model is its own transaction and safe beside a
    second process doing the same (`restamp_older_classifier`). A failure is
    a log line: the tables keep showing the old layers, nothing else breaks.
    """
    try:
        async with AsyncSessionLocal() as db:
            rewritten = await catalog_tuning_service.restamp_older_classifier(db)
        if rewritten:
            logger.info("[MODELS] Restamped by the current classifier: batteries %s", rewritten)
    except Exception:
        logger.exception("[MODELS] The start-up restamp of stored models failed")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info("[СИСТЕМА] Запуск фонових задач...")

    # «CI-2»: the e2e stack's 2FA delivery. Raises, and so stops the boot, when
    # the switch is on behind https or beside a bot token -- the plant has both.
    e2e_two_factor.check_at_startup()

    # The schema is prepared by prestart.sh (alembic upgrade head) before the app starts.
    # This used to be Base.metadata.create_all(): it only creates new tables and
    # cannot add columns to existing ones, so model changes silently never reached
    # production while the error was merely logged -- and the server came up with an
    # incompatible schema.

    # Permission bundles into the in-process registry, before the first request
    # can ask what anyone is allowed to do. A failure here is not fatal: the
    # registry keeps the map that shipped in the image (core/role_registry.py),
    # so a database that is up but has no `roles` table yet still lets the
    # director in to fix it.
    async with AsyncSessionLocal() as db:
        await refresh_roles(db)
        # The post labels beside them, same floor: until the first successful
        # read the seeded codes translate through ROLE_TRANSLATIONS and only
        # the director-typed posts render as slugs.
        await refresh_specs(db)
        # Printer cards, for the same reason and with the same floor: a failure
        # leaves the map that ships in the image, so the shop keeps printing on
        # this morning's geometry rather than not at all.
        await refresh_printers(db)
        # The saved label layouts («П-9»), same floor: a failed read leaves the map
        # empty and every label prints as the code lays it out.
        await refresh_label_layouts(db)
        # The tablet password, same trade again: until this read succeeds the
        # kiosk checks answer from TABLET_KIOSK_PASSWORD, and with that empty
        # every gate stays locked (M2-21a). The scheduler re-reads the row, so a
        # failed read here recovers without a restart.
        await refresh_kiosk_settings(db)

    # «Ю»: the release line, once per version («Сайт оновлено до версії …» in
    # the admin journal). A failure must not stop the boot: the plant works
    # without the line, a dead backend does not.
    async with AsyncSessionLocal() as db:
        try:
            if await changes_service.record_release(db):
                logger.info(
                    "[RELEASE] Version %s recorded in the journal", changes_service.app_version()
                )
        except Exception as exc:
            logger.warning("[RELEASE] The release line was not written: %s", exc)

    await record_backend_start()

    # The kiosk password binds the QR screen to the plant's own tablets. With
    # none in force every kiosk and station gate is locked (M2-21a, F9 + F18),
    # and the boot says so, as it says a flag refused in production: a line and
    # a locked gate, never a stopped backend.
    kiosk_report = kiosk_gate_report()
    if kiosk_report is not None:
        logger.log(*kiosk_report)

    # Said on every start, not once in a document: the settings that decide
    # how long an intercepted cookie is worth something are environment
    # variables, and nothing else reports what they are set to.
    for line in session_security_warnings():
        logger.warning(line)

    # Batch «О», item «О-9»: a floor left bound overnight is closed on the way
    # up. The 23:50 job has an hour of misfire grace for a restart that
    # straddles it; a server that was off all night has no misfire to catch,
    # and its first morning scans would be credited to whoever went home from
    # each table. Bindings younger than today's 06:00 are left alone, so a
    # deploy in the middle of a shift takes nobody's table away.
    async with AsyncSessionLocal() as db:
        try:
            stale = await close_stale_bindings(db)
            if stale:
                logger.info("[СИСТЕМА] Звільнено столів з минулої зміни: %s", stale)
        # A stale binding must not stop the boot: the floor still works
        # with yesterday's rows open, a dead backend does not.
        except Exception as exc:
            logger.warning("[СИСТЕМА] Столи минулої зміни не звільнено: %s", exc)

    # «ДР-1» (P-166 D9): a label run still `printing` belonged to the process
    # that just died with its print jobs. It becomes `stopped`, its label in
    # hand `unconfirmed`, and the table's card does the rest. Before the print
    # worker starts, so no run of this process can be mistaken for one.
    try:
        recovered = await recover_label_runs()
        if recovered:
            logger.info("[СИСТЕМА] Запусків друку, зупинених перезапуском: %s", recovered)
    except Exception as exc:
        logger.warning("[СИСТЕМА] Запуски друку після перезапуску не перевірено: %s", exc)

    # «ПМ-1a»: an assistant answer still `pending` from a process that died
    # under it is failed, so its thread takes questions again. A failure is a
    # line: the five-minute job tries again, a dead backend would not.
    try:
        await sweep_stale_answers()
    except Exception as exc:
        logger.warning("[SYSTEM] Stale assistant answers not swept at start-up: %s", exc)

    printer_task = asyncio.create_task(print_worker())
    condition_task: asyncio.Task[None] | None = None
    restamp_task: asyncio.Task[None] | None = None
    if is_quarantined():
        # «И-2a»: the warm standby's nightly start, or a laptop holding the
        # plant's `.env`. Neither may run the export, the backup or the slots,
        # nor open the floor's printers (core/quarantine.py) -- and neither
        # may come up quietly, so this is said at CRITICAL on every start.
        logger.critical(QUARANTINE_BANNER)
    else:
        # Batch «О», item «О-7»: what the Godex says about itself, read every
        # twenty seconds. Its own task and not a scheduler job, because it has
        # to share the per-printer device locks with the drain tasks above --
        # a second opener of a usblp node gets EBUSY, not a queue.
        condition_task = asyncio.create_task(condition_poller())
        start_scheduler()
        restamp_task = asyncio.create_task(restamp_models_at_startup())

    yield

    logger.info("[СИСТЕМА] Зупинка сервера...")
    if scheduler.running:
        scheduler.shutdown(wait=False)
    printer_task.cancel()
    if condition_task is not None:
        condition_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await printer_task
    if condition_task is not None:
        with contextlib.suppress(asyncio.CancelledError):
            await condition_task
    if restamp_task is not None and not restamp_task.done():
        restamp_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await restamp_task
    # A coalesced topic push may still be waiting out its 2 s window; cancel it
    # here rather than let the loop destroy a pending task on the way out.
    await manager.close_topics()
    # The shared outbound HTTP client (core/http.py) closes with the app.
    await http.aclose()


class SchemaPages(TypedDict):
    openapi_url: str | None
    docs_url: str | None
    redoc_url: str | None


def schema_pages(app_env: str) -> SchemaPages:
    """FastAPI's schema pages, off in production («M2-20l», 03.10.2026).

    `/openapi.json` is the whole route map with every parameter and every
    model — a developer's tool, and a reader's map of what to try. nginx never
    proxied it and nothing on the plant reads it; the port is bound to
    127.0.0.1, so this closes the last door, a shell on the server itself.
    """
    if app_env.lower() == "production":
        return {"openapi_url": None, "docs_url": None, "redoc_url": None}
    return {"openapi_url": "/openapi.json", "docs_url": "/docs", "redoc_url": "/redoc"}


app = FastAPI(title="Prometheya API", lifespan=lifespan, **schema_pages(os.getenv("APP_ENV", "")))


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error(f"Необроблена помилка сервера: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"detail": "Внутрішня помилка сервера. Команда вже сповіщена."},
    )


# What the database refuses, said in Ukrainian.
#
# The schema gained unique and CHECK constraints so that the rules hold against
# anything that writes to it, not only against the one code path that happens to
# check them. Without this handler, hitting one produces the generic 500 above --
# a person is told "internal error" for something they could have corrected
# themselves, and the actual reason is only in the log.
#
# The keys are constraint names, so a constraint added without a message here
# still gets the sensible fallback rather than a 500.
CONSTRAINT_MESSAGES = {
    "uq_shifts_foreman_date": "Зміна цього бригадира на цю дату вже існує",
    "uq_attendances_shift_worker": "Цей працівник уже є в табелі цієї зміни",
    "uq_specializations_code": "Така посада вже існує",
    "ck_specializations_code_slug": "Код посади має бути латиницею (a-z, цифри, підкреслення)",
    "ix_materials_name": "Матеріал з такою назвою вже існує",
    "ix_workers_unique_code": "Працівник з таким номером уже існує",
    "workers_phone_key": "Цей номер телефону вже зареєстровано",
    "workers_email_key": "Ця пошта вже зареєстрована",
    "ck_materials_stock_non_negative": "Недостатньо матеріалу на складі",
    "ck_attendances_hours": "Годин має бути від 0 до 24",
    "ck_attendances_minutes": "Хвилин має бути від 0 до 59",
    "ck_work_logs_amount": "Кількість виробітку не може бути від'ємною",
    "ck_work_logs_defect_fields": "Причину і етап вказують лише для браку",
    "uq_defect_reasons_code": "Така причина браку вже існує",
    "ck_print_logs_amount": "Кількість етикеток не може бути від'ємною",
    "ck_print_logs_trainee": "Друк для стажера має вказувати його номер",
    "ck_battery_specs_quantity_non_negative": "Норма витрати не може бути від'ємною",
    "ck_material_transactions_tx_type": (
        "Невідомий тип складської операції - лише прихід, видача, повернення, "
        "переміщення або списання"
    ),
    "ck_shifts_status": "Невідомий статус зміни",
    # «Х-10»: the date's management correction.
    "uq_shifts_management_date": (
        "Корекція керівництва на цю дату вже існує - оновіть сторінку і повторіть"
    ),
    "ck_shifts_management_shape": ("Корекція керівництва не має бригадира і не буває чернеткою"),
    "ck_workers_employment_kind": ("Оформлення має бути «офіційно», «неофіційно» або «стажер»"),
    "ck_workers_internship_dates": "Стажування не може закінчитися раніше, ніж почалося",
    "ck_workers_permission_overlap": "Право не може бути водночас наданим і знятим",
    # «К-N16»: the archive card says why somebody left, and says it only about
    # somebody who is in the archive.
    # «Ш-6» added the third, the card typed twice.
    "ck_workers_archive_reason": (
        "Причина архівації - «звільнено», «не пройшов стажування» або «дубль реєстрації»"
    ),
    "ck_workers_archive_reason_archived": (
        "Причину архівації вказують лише для архівованого працівника"
    ),
    # ck_workers_system_role became fk_workers_system_role in f2a6c9b4d817 —
    # the closed set of roles moved out of the code and into `roles`.
    "fk_workers_system_role": "Невідома роль користувача",
    "fk_specializations_default_role_code": "Невідомий набір прав для посади",
    "uq_roles_code": "Набір прав із таким кодом уже існує",
    "ck_roles_rank": "Рівень набору прав має бути від 0 до 6",
    "uq_role_permissions_role_perm": "Це право вже входить у набір",
    "uq_attendance_resets_worker_date": "Явку цього працівника за цю дату вже скинуто",
    "ck_attendance_history_action": "Невідомий тип запису в історії явки",
    "ck_worker_journal_action": "Невідомий тип запису в журналі працівника",
    "ck_worker_requests_kind": "Невідомий тип запиту",
    "ck_worker_requests_status": "Невідомий статус запиту",
    "ck_worker_requests_dispute_date": "Оскарження мусить називати день, інші запити - ні",
    "ck_worker_requests_resolved": "Запит або відкритий, або закритий із підписом",
    "uq_worker_requests_open_kind": "У вас вже є відкритий запит цього типу",
    "uq_worker_requests_open_dispute": "Щодо цього дня вже є відкрите оскарження",
    # «ЗК-1» (P-180): the written kinds, «Прочитано», the hand-over and the files.
    "ck_worker_requests_message": "Напишіть текст - тоді звернення можна надіслати.",
    "ck_worker_requests_answer_words": "Без тексту відповіді звернення не закривається.",
    "ck_worker_requests_seen": "Позначка «Прочитано» має і час, і того, хто прочитав",
    "ck_worker_requests_handed": "Передати можна лише звернення про оплату, інше або помилку",
    "ck_worker_request_files_kind": "До звернення можна додати лише фото або відео",
    "ck_worker_request_files_type": "Такий тип файлу до звернення не приймається",
    "ck_worker_request_files_bytes": "Порожній файл не додається до звернення",
    "uq_worker_request_files_path": "Цей файл уже записано - надішліть його ще раз",
    "fk_worker_request_files_request_id": "Звернення не знайдено - файл не додано",
    "uq_day_exports_date_revision": "Цю ревізію звіту за день уже створено",
    "ck_day_exports_revision_positive": "Номер ревізії звіту має починатися з 1",
    "uq_printers_code": "Принтер із таким кодом уже існує",
    "ck_printers_width": "Ширина наклейки має бути від 1 до 110 мм",
    "ck_printers_height": "Висота наклейки має бути від 1 до 300 мм",
    "ck_printers_gap": "Проміжок між наклейками має бути від 0 до 20 мм",
    "ck_printers_darkness": "Насиченість друку має бути від 0 до 20",
    "ck_printers_speed": "Швидкість друку має бути від 1 до 10",
    "uq_label_kinds_code": "Такий тип наклейки вже існує",
    "fk_label_kinds_printer_code": "Невідомий принтер для цього типу наклейки",
    "ck_battery_configs_units_per_box": "Кількість у коробці має бути більшою за нуль "
    "або порожньою",
    "ck_battery_configs_weight": "Вага - саме число, наприклад «1,95». "
    "Одиниця виміру вибирається поруч окремо",
    "ck_battery_configs_weight_unit": "Разом із вагою треба вибрати одиницю виміру",
    "fk_battery_configs_weight_unit": "Такої одиниці виміру немає в довіднику",
    "uq_weight_units_code": "Така одиниця виміру вже є",
    "ck_weight_units_code": "Одиниця виміру - до 12 символів без пробілів",
    "uq_battery_label_lines_battery_position": "Два рядки наклейки не можуть стояти "
    "на одному місці",
    "ck_battery_label_lines_no_newlines": "Рядок наклейки не може містити переносу рядка",
    # The battery constructor («Ж-1»). The article is the join key of every
    # report, so most of these refuse a value that would make one card into
    # two — and each sentence names the field the director has to go back to,
    # because the card form has three sections and «неправильне значення»
    # would leave him hunting through all of them.
    "ck_battery_configs_weight_gross": "Вага брутто - число, до трьох знаків після коми",
    "ck_battery_configs_weight_box": "Вага коробки - число, до трьох знаків після коми",
    "ck_battery_configs_cells_series": "Кількість послідовних груп (S) - від 1 до 99",
    "ck_battery_configs_cells_parallel": "Кількість паралельних елементів (P) - від 1 до 99",
    "ck_battery_configs_form_factor": "Форм-фактор у картці - 3-8 великих латинських літер "
    "і цифр, наприклад «21700» або «SHP320»",
    "ck_battery_configs_revision": "Ревізія - від 01 до 99",
    "ck_battery_configs_norm_weld": "Норма зварювання має бути більшою за нуль або порожньою",
    "ck_battery_configs_text_no_newlines": "Опис картки не може містити перенос рядка",
    "ck_battery_configs_wire_length": "Довжина силового проводу має бути більшою за нуль "
    "або порожньою",
    "ck_battery_configs_balancer_length": "Довжина балансира має бути більшою за нуль "
    "або порожньою",
    # Unreachable from the card form, whose payload validator refuses a half
    # set first; here for a script or a psql session.
    "ck_battery_configs_parts_together": "Частини артикула - S, P, форм-фактор, елемент "
    "і ревізія - заповнюються разом. Заповніть усі або очистіть їх",
    # `normalise_name` and `NAME_MAX` say the same before any write («Ж-1e»).
    "ck_battery_configs_name_shape": "Артикул - від 1 до 48 символів в один рядок, без "
    "пробілів на початку, в кінці й двох поспіль",
    "fk_battery_configs_cell": "Такого елемента немає в довіднику",
    # A unique INDEX rather than a named constraint, like ix_materials_name
    # above: the effect for the director is identical and the index is already
    # there.
    "ix_battery_configs_name": "Батарея з таким артикулом уже є",
    # «Ж-8»: the colour groups and a card's own colour.
    "ck_battery_color_groups_color": "Колір групи задається як #rrggbb",
    "ck_battery_color_groups_name_not_blank": "Назва колірної групи не може бути порожньою",
    "uq_battery_color_groups_name": "Колірна група з такою назвою вже є",
    "ck_battery_configs_color_override": "Свій колір картки задається як #rrggbb",
    # «Ж-1f»: the card's own layout for its article on the stickers.
    "ck_battery_configs_label_title_break": "Артикул переноситься на другий рядок після "
    "1-7-го слова, або оберіть «Автоматично»",
    "ck_battery_configs_label_title_font": "Дрібніший шрифт артикула - B або C, або оберіть "
    "«Автоматично»",
    "fk_battery_configs_color_group": (
        "Такої колірної групи вже немає - оновіть сторінку і виберіть групу ще раз"
    ),
    "uq_cell_manufacturers_code": "Виробник елементів із таким кодом уже є",
    "uq_cell_manufacturers_name": "Такий виробник елементів уже є в довіднику",
    "ck_cell_manufacturers_code_slug": "Код виробника має бути латиницею "
    "(a-z, цифри, підкреслення)",
    "ck_cell_manufacturers_name_not_blank": "Назва виробника не може бути порожньою "
    "або містити перенос рядка",
    "uq_battery_cells_code": "Елемент із таким кодом уже є в довіднику",
    "ck_battery_cells_code": "Код елемента - до 7 великих латинських літер і цифр, "
    "наприклад «EVE50E»",
    "ck_battery_cells_form_factor": "Форм-фактор - 3-8 великих латинських літер і цифр, "
    "наприклад «21700» або «SHP320»",
    "ck_battery_cells_capacity": "Ємність елемента - ціле число мАг, більше за нуль",
    "ck_battery_cells_voltage": "Напруга елемента - ціле число мВ, більше за нуль",
    "ck_battery_cells_discharge": "Струмовіддача елемента - ціле число мА, більше за нуль",
    "fk_battery_cells_manufacturer": "Такого виробника елементів немає в довіднику",
    "fk_battery_cells_material": "Такого матеріалу немає на складі",
    "uq_material_kinds_code": "Вид комплектуючих із таким кодом уже є",
    "ck_material_kinds_code_slug": "Код виду комплектуючих має бути латиницею "
    "(a-z, цифри, підкреслення)",
    "fk_materials_kind": "Такого виду комплектуючих немає в довіднику",
    "fk_battery_specs_battery": "Картки батареї для цієї специфікації не існує",
    # The one natural key of a bill of material since «Ж-4e» — the card
    # editor and the warehouse's `/specs` both write against it.
    "uq_battery_specs_battery_material": "Для цієї батареї такий матеріал уже є у специфікації",
    "fk_battery_role_bonuses_battery": "Картки батареї для цієї надбавки не існує",
    "fk_battery_role_bonuses_specialization": "Такої посади немає в довіднику",
    "uq_battery_role_bonuses_battery_role": "Надбавка для цієї посади в цій картці вже задана",
    "ck_battery_role_bonuses_amount": "Надбавка за одиницю понад норму має бути більшою за нуль",
    "fk_battery_renames_battery": "Такої батареї немає в каталозі",
    "fk_battery_renames_worker": "Такого працівника немає",
    "ck_battery_renames_differ": "Нова назва збігається зі старою",
    # The catalogue's pictures and 3D models («Ж-2»). Only a director reaches
    # this table, and he reaches it by dropping a file on a card, so each
    # sentence names the card he has to go back to rather than the column.
    "ck_catalog_media_one_owner": "Файл належить одній картці: батареї, елементу або матеріалу",
    "ck_catalog_media_kind": "Сюди завантажують або фото, або 3D-модель",
    "ck_catalog_media_encoding": "Невідомий спосіб стиснення файлу",
    "ck_catalog_media_byte_size": "Файл порожній - завантаження обірвалося, спробуйте ще раз",
    "ck_catalog_media_sha256": "Контрольна сума файлу пошкоджена - завантажте файл заново",
    # A second photo for the same card is not an error the director made twice:
    # it is the browser sending the upload again, so the sentence points at the
    # replace button rather than telling him he already has one.
    "uq_catalog_media_battery_kind": "У цієї батареї такий файл уже є - натисніть «Замінити»",
    "uq_catalog_media_cell_kind": "У цього елемента такий файл уже є - натисніть «Замінити»",
    "uq_catalog_media_material_kind": "У цього матеріалу такий файл уже є - натисніть «Замінити»",
    "uq_radio_stations_name": "Станція з такою назвою вже є у списку",
    # Nobody can reach this from the panel — there is one settings row and
    # the service upserts id=1. It is here because a constraint without a
    # sentence is a 500 waiting for whoever writes the second way in.
    "ck_audio_settings_singleton": "Налаштування звуку зберігаються одним записом",
    "ck_audio_settings_duck_percent": "Приглушення радіо має бути від 0 до 100 відсотків",
    "ck_audio_settings_announce_gain": "Гучність оголошень має бути від 100 до 300 відсотків",
    "ck_audio_settings_speech_tempo": "Темп мовлення має бути від 60 до 110 відсотків",
    "ck_announcement_slots_gain": "Гучність оголошення має бути від 100 до 300 відсотків",
    # «К-N12»: a slot may be read at its own pace, or at nobody's in particular.
    "ck_announcement_slots_tempo": (
        "Темп мовлення цього оголошення - від 60 до 110 %, або порожньо (як загальний)"
    ),
    "ck_announcement_slots_audio_source": (
        "Запис оголошення буває або синтезований, або завантажений"
    ),
    # «ОГ-1»: the journal of plays. The server alone writes it; a constraint
    # without a sentence is a 500 waiting for whoever writes the second way in.
    "ck_announcement_plays_source": "Оголошення звучить або за розкладом, або вручну",
    "ck_announcement_plays_error_iff_failed": (
        "Причина помилки записується лише для невдалого відтворення"
    ),
    "fk_announcement_plays_slot": "Оголошення не знайдено",
    # Same shape as the audio singleton: one row, upserted by the service.
    "ck_kiosk_settings_singleton": "Пароль планшетів зберігається одним записом",
    "ck_payroll_settings_singleton": "Ставки ЗП зберігаються одним записом",
    # «Щ»: the rates list.
    "ck_pay_rate_amounts_amount": "Ставка має бути більшою за нуль",
    "ck_worker_pay_rates_amount": "Ставка має бути більшою за нуль",
    "uq_pay_rates_label": "Ставка з такою назвою вже є",
    "uq_pay_rate_amounts_from": "На цю дату сума для цієї ставки вже задана",
    "uq_worker_pay_rates_from": "На цю дату особиста ставка вже задана",
    # «Ж-9»: «Оформлення» by date.
    "ck_worker_employment_kinds_kind": (
        "Оформлення буває лише «Офіційно», «Неофіційно» або «Стажер» - оберіть зі списку"
    ),
    "uq_worker_employment_kinds_from": "На цю дату оформлення вже записано",
    "fk_pay_rate_amounts_rate_id": "Ставку не знайдено - оновіть сторінку",
    "fk_payroll_settings_default_pay_rate_id": "Типова ставка має бути зі списку ставок",
    "fk_specializations_pay_rate_id": "Посада має стояти на ставці зі списку",
    # «ПР-1»: the three numbers of the premium, each typed into a field on
    # «Оплати → Премії → Налаштування», so each sentence gives its bounds.
    "ck_payroll_settings_bonus_threshold": (
        "«Премія від» - від 100 до 200 % норми. Введіть ціле число відсотків"
    ),
    "ck_payroll_settings_premium_coefficient": "Коефіцієнт премії - від 1,00 до 3,00",
    "ck_export_settings_singleton": "Розклад вивантаження зберігається одним записом",
    # «К-N1»: the pause is a closed range, an end needs a start.
    "ck_export_settings_skip_range": "Кінець паузи не може бути раніше за її початок",
    # «К-N17»: the coarse switch over one person's notifications. The per-kind
    # list beside it has no CHECK — a kind code is a catalogue entry, not a
    # schema value.
    "ck_worker_notification_prefs_mode": "Режим сповіщень - «усі», «лише важливі» або «вимкнено»",
    # «Ш-5», the retention windows: a row per kind somebody chose, NULL is
    # «назавжди». The per-kind floors are the registry's and refused by the
    # service in the kind's own words; this is the one range the table holds.
    "ck_retention_windows_days": "Вікно зберігання - від 1 до 3650 днів або назавжди",
    # These are floors under `services/trainee_promotions.py` rather than
    # anything a foreman can type: the tablet sends a post code and the row is
    # filled in by the nightly pass. They are here because a half-closed
    # promotion — resolved with nobody's name on it — is a person who is
    # neither promoted nor on anybody's list, and a 500 is the worst way to
    # learn that a second writer got it wrong. The first sentence was reworded
    # by «К-N16» (d8f1a3c5e580): a failed trial ends in no post at all, so the
    # post is asked for only where there is one to name.
    # «Э-2» (a4c7e2f9b318) widened it once more: an extended trial names no
    # post either, and says by how many days instead.
    "ck_trainee_promotions_resolved": (
        "Стажування закривають разом: хто, коли і результат; посаду вказують, "
        "якщо стажера підвищено, а кількість днів - якщо стажування продовжено"
    ),
    "ck_trainee_promotions_outcome": "Невідомий результат стажування",
    # Zero is a legal count since «Э-3» (the early end with no marked day).
    "ck_trainee_promotions_days": "Кількість відмічених днів стажування не може бути від'ємною",
    "ck_trainee_promotions_extended_days": "Продовження - від 1 до 60 днів",
    # «Э-1»: the post's own length of a trial, «Довідник посад».
    "ck_specializations_trainee_days": "Днів стажування - від 1 до 60",
    # The nightly pass inserts ON CONFLICT DO NOTHING, so only a second writer
    # racing it reaches this; the sentence keeps that from being a 500.
    "uq_trainee_promotions_open": "У цього стажера вже є відкрите питання про посаду",
    # The order's number is the service's (ORD-{id:05d}); the index is the
    # baseline's, and this sentence is for the race between two placements.
    "ix_production_orders_order_number": "Замовлення з таким номером уже існує",
    # The rule the payments feature rests on: a day is paid once. The service
    # names the days when it can (it inserts ON CONFLICT and reads back what
    # landed); this is the sentence for the race it cannot name — two people
    # pressing «Оплатити зараз» on the same person in the same second.
    # Partial since «Ш-6»: a voided line no longer counts, so this is the race
    # between two LIVE receipts for one day.
    "uq_paid_days_worker_date_live": "Цей день уже оплачено - оновіть сторінку",
    "ck_paid_days_hours": "День без годин оплатити не можна",
    "ck_paid_days_amount": "Сума оплати не може бути відʼємною",
    "ck_payouts_total": "Сума оплати не може бути відʼємною",
    "ck_payouts_rates": "У квитанції ставки задаються обидві або жодна, кожна більша за нуль",
    # «Ш-6»: a voided mark says which of the two reset buttons removed it.
    "ck_voided_attendances_reason": (
        "Скинута відмітка - це скидання явки людини чи всім за день, об'єднання дублів "
        "або видалення порожньої картки"
    ),
    # «ДЛ-1b»: the tombstone of a removed card and the pairs said to be two people.
    "ck_worker_removals_kind": "Картку видаляють лише об'єднанням дублів або як порожню",
    "ck_worker_removals_code": (
        "Табельний номер видаленої картки або не записують зовсім, або записують не порожнім"
    ),
    # A foreman's save that waited behind a merge and then met the duplicate's
    # card gone (window 4 of `tests/test_concurrency.py`): never a bare 500.
    "attendances_worker_id_fkey": (
        "Картку цієї людини щойно об’єднано з іншою або видалено - оновіть сторінку"
    ),
    "ck_worker_removals_kept": "Порожня картка не має картки, з якою її об'єднано",
    "uq_worker_removals_code": (
        "Цей табельний номер належав видаленій картці і більше не видається - оберіть інший"
    ),
    "fk_worker_removals_kept": (
        "Картку, яка залишається після об'єднання, не знайдено - оновіть сторінку і повторіть"
    ),
    "fk_worker_removals_removed_by": (
        "Вашу картку не знайдено - увійдіть ще раз і повторіть видалення картки"
    ),
    "ck_worker_distinct_pairs_order": "Пару карток записують меншим номером картки першим",
    "uq_worker_distinct_pairs": "Ці дві картки вже позначено як різних людей",
    "fk_worker_distinct_pairs_a": "Однієї з двох карток уже немає - оновіть сторінку",
    "fk_worker_distinct_pairs_b": "Однієї з двох карток уже немає - оновіть сторінку",
    "fk_worker_distinct_pairs_created_by": (
        "Вашу картку не знайдено - увійдіть ще раз і збережіть картку повторно"
    ),
    # The scanned shop floor, a3f7d1c5e982. The stations send codes, never
    # free text, so most of these are floors under the service rather than
    # sentences a worker will meet; the two open-binding uniques and the
    # per-pass unique are the exceptions — each is the race a service check
    # cannot see (two phones on one sticker in the same second, one label
    # scanned twice at once), and the sentence is what the loser reads. The
    # three foreign keys are the ones normal use trips over.
    "ck_production_settings_singleton": "Налаштування виробництва зберігаються одним рядком",
    "fk_production_settings_current_battery": (
        "Такої батареї немає в довіднику - виберіть картку зі списку"
    ),
    "uq_workplaces_code": "Стіл із таким кодом уже існує",
    "ck_workplaces_code": "Код столу - латиниця, цифри й підкреслення, до 16 символів",
    "ck_workplaces_station_kind": "Невідомий етап столу",
    "ck_workplaces_first_on": (
        "Увімкнений стіл має пам'ятати, коли його ввімкнули вперше - увімкніть стіл ще раз"
    ),
    # «О-5»: the hall plan. The service validates every item before the row is
    # written, so these are the backstop for a write that went round it.
    "uq_canvas_documents_key": "Така схема вже існує",
    "ck_canvas_documents_key": "Ключ схеми - латиниця, цифри й підкреслення, до 32 символів",
    "ck_canvas_documents_items": "Схема має бути списком елементів",
    "ck_canvas_documents_version": "Версія схеми починається з 1",
    "ck_canvas_documents_hall_no_paper": (
        "На схемі залу немає заготовок: кожен стіл на схемі - справжній стіл. "
        "Оновіть сторінку й додайте стіл кнопкою «Стіл»"
    ),
    # «П-9»: the label editor's versions. The service validates every template
    # and serialises the saves of one key, so these are the backstop.
    "uq_label_layouts_version": (
        "Таку версію макета вже збережено - відкрийте макет заново і збережіть ще раз"
    ),
    "uq_label_layouts_active": (
        "Для цього рулону вже друкується інша версія макета - відкрийте макет заново"
    ),
    "ck_label_layouts_kind": "Код виду наклейки - латиниця, цифри й підкреслення, до 32 символів",
    "ck_label_layouts_roll": "Розміри рулону мають бути більші за нуль",
    "ck_label_layouts_version": "Версія макета починається з 1",
    "ck_label_layouts_items": "Макет має бути списком полів",
    "uq_workplace_bindings_open_wp": (
        "За цим столом уже хтось закріплений - спершу звільніть місце"
    ),
    "uq_workplace_bindings_open_worker": (
        "Ви вже закріплені за іншим столом - звільніть його або скануйте новий"
    ),
    "ck_workplace_bindings_release": "Звільнення столу має називати причину, а незвільнене - ні",
    # «СК-24», «СК-25» (f6a2c9e4b718): the session's proof and its position.
    "ck_worker_sessions_proved": "Стіл доказу присутності записується лише разом із часом",
    "ck_worker_sessions_geo_state": "Невідомий стан геопозиції",
    "ck_worker_sessions_geo_point": (
        "Геопозиція має бути точкою на карті з невід'ємною точністю, "
        "і лише коли її вдалося визначити"
    ),
    "ck_workplace_bindings_reason": "Невідома причина звільнення столу",
    "uq_battery_units_serial": "Виріб із таким номером уже створено",
    "ck_battery_units_serial": "Номер виробу - рівно 10 цифр",
    "ck_battery_units_stage": "Невідомий етап виробу",
    "ck_battery_units_rework_pass": "Виріб можна відправити на переробку не більше восьми разів",
    "ck_battery_units_defect_fields": "Причину й етап браку вказують лише для бракованого виробу",
    "fk_battery_units_battery": (
        "У цієї батареї вже є вироби зі сканами - картку не можна видалити, "
        "лише зняти з виробництва"
    ),
    "ck_stage_events_stage": "Невідомий етап сканування",
    "ck_stage_events_source": "Невідоме джерело сканування",
    "ck_stage_events_pass": "Номер проходу має бути від 1 до 9",
    "uq_stage_events_unit_stage_pass": "Цей етап для цього номера вже відсканований",
    "ck_stage_events_defect_fields": "Причину браку вказують лише для результату «Брак»",
    "fk_stage_events_unit": (
        "Виріб зі сканами не можна видалити - сканування зберігаються назавжди"
    ),
    "fk_stage_events_workplace": "Такого столу немає - перевірте код на наклейці",
    # «КЯ-4»: a scan credited to somebody else by hand.
    "ck_stage_event_corrections_reason": "Причина виправлення - щонайменше 5 символів",
    "fk_stage_event_corrections_event": (
        "Сканування з виправленням обліку не можна видалити - виправлення зберігаються назавжди"
    ),
    "fk_stage_event_corrections_from_worker": "Такої людини немає",
    "fk_stage_event_corrections_to_worker": "Такої людини немає",
    "fk_stage_event_corrections_corrected_by": "Такої людини немає",
    # «КЯ-14»: «Змінити виріб» — a pack moved to another article by hand.
    "ck_unit_corrections_reason": "Причина зміни виробу - щонайменше 5 символів",
    "fk_unit_corrections_unit": (
        "Виріб зі зміною виробу не можна видалити - записи про зміну зберігаються назавжди"
    ),
    "fk_unit_corrections_from_battery": "Такої батареї немає в довіднику - оновіть сторінку",
    "fk_unit_corrections_to_battery": "Такої батареї немає в довіднику - оновіть сторінку",
    "fk_unit_corrections_corrected_by": "Такої людини немає - оновіть сторінку",
    # «КЯ-12»: «Скинути баланс з дати…».
    "ck_norm_balance_resets_reason": ("Напишіть причину скидання балансу - щонайменше 3 символи"),
    "ck_norm_balance_resets_from": (
        "Скинути баланс можна з дати не пізніше завтрашньої - виберіть іншу дату"
    ),
    "fk_norm_balance_resets_worker": "Такої людини немає - оновіть сторінку",
    "fk_norm_balance_resets_by": "Такої людини немає - оновіть сторінку",
    # «ПР-1»: the premium's receipts. The service names the days and the
    # bounds first; these sentences are for the race it cannot see and for a
    # write that bypassed it.
    "uq_premium_paid_days_worker_day_live": "Цей день уже оплачено премією",
    "ck_premium_paid_days_hours": "Годин у дні премії не може бути менше нуля",
    "ck_premium_paid_days_rate": "Ставка дня премії має бути більшою за нуль",
    "fk_premium_paid_days_payout": "Квитанцію премії не знайдено - оновіть сторінку",
    "fk_premium_paid_days_worker": (
        "Ця людина має оплачені дні премії - картку не видаляють, її архівують"
    ),
    "ck_premium_payouts_dates": "Кінець періоду премії не може бути раніше за його початок",
    "ck_premium_payouts_amount": "Сума премії не може бути відʼємною",
    "ck_premium_payouts_coefficient": "Коефіцієнт премії - від 1,00 до 3,00",
    "ck_premium_payouts_days": "Премію не виплачують за період без днів з нормою",
    "ck_premium_payouts_void": "Анулювання премії потребує причини - щонайменше 3 символи",
    "fk_premium_payouts_worker": (
        "Ця людина має квитанції премії - картку не видаляють, її архівують"
    ),
    "fk_premium_payouts_paid_by": "Такої людини немає - оновіть сторінку",
    "fk_premium_payouts_voided_by": "Такої людини немає - оновіть сторінку",
    # «КЯ-18»: a battery's norms as dated rows.
    "ck_battery_norms_task": "Невідомий етап для норми батареї - оновіть сторінку",
    "ck_battery_norms_norm": "Норма має бути більшою за нуль",
    "ck_battery_norms_soldering": "Норму паяння не можна лишити порожньою - вкажіть число",
    "ck_battery_norms_valid_from": (
        "Дата «діє з» не може бути пізнішою за сьогодні - виберіть сьогодні або минулу дату"
    ),
    "uq_battery_norms_from": "Норму з цієї дати вже записано - оновіть сторінку і спробуйте ще раз",
    "fk_battery_norms_battery": (
        "Батареї немає в довіднику, або за нею вже записано норми - оновіть сторінку"
    ),
    "fk_battery_norms_set_by": "Такої людини немає - оновіть сторінку",
    # Batch «П»: a printed label is a blank until somebody scans it on a pack
    # («П-1»), and one nobody used is thrown away and later erased («П-8»).
    "ck_battery_units_discarded_fields": (
        "Дату й ім'я списання вказують лише для викинутої етикетки, і завжди разом"
    ),
    "uq_erased_labels_serial": "Такий номер уже стерто",
    "ck_erased_labels_serial": "Стерта етикетка має номер рівно з 10 цифр",
    "ck_erased_labels_order": ("Дати стертої етикетки йдуть по порядку: друк, викидання, стирання"),
    "ck_erased_labels_reprints": "Кількість передруків стертої етикетки не може бути від'ємною",
    "fk_erased_labels_battery": (
        "У цієї батареї є стерті етикетки - картку не можна видалити, лише зняти з виробництва"
    ),
    # «КЯ-2»: every refused scan, kept. The service writes these rows itself
    # and never raises, so a person reads these only if that rule is broken.
    "ck_scan_refusals_route": "Невідомі двері сканування для запису відмови",
    "ck_scan_refusals_reason": "Невідомий клас відмови сканування",
    "ck_scan_refusals_serial": "Номер виробу у відмові - рівно 10 цифр",
    "ck_scan_refusals_one_text": "Відмова зберігає або номер виробу, або відсканований текст",
    "ck_scan_refusals_source": "Невідоме джерело сканування у відмові",
    "ck_scan_refusals_http_status": "Код відповіді відмови - лише від 400 до 499",
    "uq_scan_refusals_client_id": "Цю відмову сканування вже записано",
    "uq_stage_events_client_id": "Це сканування вже записано",
    "fk_scan_refusals_workplace": "Такого столу немає - відмову не записано",
    "fk_scan_refusals_worker": "Такої людини немає - відмову не записано",
    # «Ж-15c»: the person a line of the action journal is about.
    "fk_admin_action_logs_subject_worker": ("Рядок журналу посилається на людину, якої вже немає."),
    "fk_scan_refusals_unit": "Такого виробу немає - відмову не записано",
    # «З-11», the instructions. The five CHECK sentences are the plan's; the
    # foreign keys are what a race with a deleted post, card or instruction
    # trips over.
    "ck_instructions_kind": "Невідомий тип інструкції. Оберіть один зі списку.",
    "ck_instructions_scope": (
        "Інструкція має належати посаді або виробу - інакше її ніхто не знайде."
    ),
    "ck_instructions_title_not_blank": "Назва інструкції порожня. Напишіть, про що вона.",
    "ck_instruction_media_kind": (
        "Такий тип вкладення не підтримується: фото, відео або 3D-модель."
    ),
    "ck_instruction_media_bytes": "Файл більший за 50 МБ. Стисніть відео або заріжте зайве.",
    "fk_instructions_spec": "Такої посади немає в довіднику - оберіть посаду зі списку",
    "fk_instructions_battery": "Такої батареї немає в довіднику - виберіть картку зі списку",
    "fk_instruction_media_instruction": "Інструкцію вже видалено - оновіть сторінку",
    # «З-5b», the table PIN: the plan's sentence.
    "ck_workers_station_pin_pair": (
        "Пароль для входу за столом збережено неповно. Задайте пароль заново у картці працівника."
    ),
    # «СК-45», the door from home: the password, its date and its chat together;
    # the session rows; the plant's one switch.
    "ck_workers_home_password_whole": (
        "Пароль для входу з дому збережено неповно. Задайте його ще раз у «Мій профіль» → "
        "«Вхід з дому»."
    ),
    # «СК-52»: a password's date stands only beside a password.
    "ck_workers_password_stamp_needs_password": "Дата пароля не може стояти без пароля.",
    "ck_home_sessions_expires_after_birth": "Вхід з дому не може закінчитися раніше, ніж почався",
    "ck_home_sessions_revoked_reason": "Завершений вхід з дому має назвати причину",
    "uq_home_sessions_jti": "Такий вхід з дому вже записано - увійдіть ще раз",
    "fk_home_sessions_worker_id": "Працівника вже видалено - вхід з дому не записано",
    "ck_auth_settings_singleton": "Налаштування входу зберігаються одним записом",
    # Batch «М»: the printer that stands at a table instead of in the server
    # room, the PC that owns it, and the record of every print run. Two of
    # these are read by an installer standing at a station rather than by a
    # director at a desk, so they name the file or the button to go to next.
    "ck_printers_transport": "Спосіб підключення принтера - «usb», «agent» або «tcp»",
    "ck_printers_tcp_address": "Адреса потрібна мережевому принтеру і лише йому",
    "uq_printers_address": "Цю адресу вже має інший принтер",
    # «Т-1»: the badge. The service revokes the old badge before it writes the
    # new one, so the partial unique answers only two presses at once.
    "uq_worker_badges_open": (
        "У цієї людини вже є чинний бейдж - новий щойно видали. Оновіть картку."
    ),
    "uq_worker_badges_token_hash": "Такий бейдж уже існує - видайте ще раз",
    "ck_worker_badges_revoked_reason": "Причина згасання бейджа - lost, reissued або archived",
    "ck_worker_badges_revoked_pair": "Згаслий бейдж має час і причину, чинний - жодного",
    # «СК-30»: a phone. The service inserts against both uniques with ON CONFLICT,
    # so they answer only a race the service did not expect.
    "uq_worker_devices_token_hash": "Цей телефон уже записано - відскануйте код ще раз",
    "uq_worker_devices_one_first": (
        "Перший телефон цієї людини вже прив'язано - відскануйте код ще раз"
    ),
    "ck_worker_devices_trusted_pair": "Підтверджений телефон має час і того, хто підтвердив",
    "ck_worker_devices_trusted_by": (
        "Телефон підтверджує перший вхід, Telegram, старий телефон або керівник"
    ),
    "ck_worker_devices_revoked_pair": "Забутий телефон має час і причину, чинний - жодного",
    # «СК-35»: ON DELETE SET NULL, so it answers only a write naming a phone that is gone.
    "fk_workers_tg_bound_device_id": (
        "Телефона, з якого підключено Telegram, уже немає - підключіть Telegram ще раз"
    ),
    # «Т-2b»: the table tablet's heartbeat row. The beat is an upsert, so the
    # unique answers only two pages that made the same id.
    "uq_station_tablets_device": "Цей планшет уже записано - оновіть сторінку «Пристрої»",
    "fk_station_tablets_workplace": "Такого столу немає - оновіть сторінку столу",
    "ck_station_tablets_battery": "Заряд планшета - від 0 до 100 відсотків",
    "ck_station_tablets_unplugged_pair": (
        "«Не заряджається з» буває лише в планшета, відключеного від живлення"
    ),
    # «СК-4»: the pilot's two numbers kept in the tablet's row.
    "ck_station_tablets_battery_min": "Найменший заряд за день - від 0 до 100 відсотків",
    "ck_station_tablets_beats_missed": "Пропущених сигналів планшета не може бути менше нуля",
    # «ЗС-1a»: the devices' contact by day and the lost connections. The server
    # alone writes them, after the beat; the sentences are for a second way in.
    "ck_station_contact_days_kind": "Пристрій столу - це планшет або комп'ютер",
    "ck_station_contact_days_beats": "День зв'язку пристрою має хоча б один сигнал",
    "ck_station_contact_days_order": "Останній сигнал пристрою не може бути раніше першого",
    "ck_station_contact_days_counts": (
        "Кількість запусків сторінки і втрачених записів не може бути менше нуля"
    ),
    "ck_station_contact_days_rssi": "Сигнал Wi-Fi планшета - від -120 до 0 дБм",
    "fk_station_contact_days_workplace": "Такого столу немає - оновіть сторінку столу",
    "uq_station_contact_losses_client": "Цей обрив зв'язку вже записано",
    "uq_station_contact_losses_server": "Це мовчання пристрою вже записано",
    "ck_station_contact_losses_kind": "Пристрій столу - це планшет або комп'ютер",
    "ck_station_contact_losses_table": "Обрив зв'язку записується лише для пристрою за столом",
    "ck_station_contact_losses_order": "Обрив зв'язку не може закінчитися раніше, ніж почався",
    "ck_station_contact_losses_cause": (
        "Причина обриву - мережа, сервер, сторінка спала, перезапуск, "
        "екран вимкнено за планом або невідомо"
    ),
    "ck_station_contact_losses_source": "Обрив записує або сторінка столу, або сервер",
    "ck_station_contact_losses_cause_source": (
        "Мережу, сервер і сон сторінки називає сторінка столу, решту причин - сервер"
    ),
    "ck_station_contact_losses_client_iff_page": (
        "Номер запису має лише обрив, який записала сторінка столу"
    ),
    "ck_station_contact_losses_battery": "Заряд планшета - від 0 до 100 відсотків",
    "ck_station_contact_losses_ap": (
        "Адреса точки Wi-Fi - шість пар малих літер і цифр через двокрапку, "
        "наприклад 5c:62:8b:0a:1f:e2"
    ),
    "fk_station_contact_losses_workplace": "Такого столу немає - оновіть сторінку столу",
    # «Т-13a»: when the tablets' screens are on, one row for all of them.
    "ck_tablet_screen_settings_singleton": "Розклад екранів планшетів зберігається одним записом",
    "ck_tablet_screen_settings_hours": (
        "Екрани вмикаються раніше, ніж вимикаються, в межах одного дня - нічної зміни немає"
    ),
    "ck_tablet_screen_settings_override": "Вручну екрани можна лише ввімкнути або вимкнути",
    "ck_tablet_screen_settings_until": "Час «до» буває лише в ручного ввімкнення чи вимкнення",
    "ck_tablet_screen_settings_weekdays": "Робочі дні екранів - лише дні від понеділка до неділі",
    "fk_tablet_screen_settings_updated_by": (
        "Людини, яка змінила розклад екранів, уже немає - оновіть сторінку «Пристрої»"
    ),
    # «Т-14», P-154 D5: the shell's service PIN, its record only.
    "ck_tablet_shell_settings_singleton": "Сервісний PIN планшетів зберігається одним записом",
    "ck_tablet_shell_settings_pin_whole": (
        "Запис сервісного PIN буває лише цілим: сіль, відбиток, кількість кроків і час разом"
    ),
    "ck_tablet_shell_settings_pin_rounds": (
        "Кількість кроків сервісного PIN - від 600 000 до 2 000 000"
    ),
    "fk_tablet_shell_settings_pin_set_by": (
        "Людини, яка встановила сервісний PIN, уже немає - оновіть сторінку «Пристрої»"
    ),
    "uq_print_agents_key_hash": "Такий ключ агента вже зареєстровано",
    "ck_print_agents_key_hash_len": "Ключ агента зберігається як хеш із 64 символів",
    "ck_print_agents_enrolled_pair": (
        "Зареєстрований агент має ключ і дату реєстрації разом, незареєстрований - жодного"
    ),
    "ck_print_agents_revoked_pair": (
        "Відкликання агента має називати, хто відкликав, а чинний агент - ні"
    ),
    # Batch «С» («С-2», 27.09.2026): the PC is the row, and every device on it
    # is a row. The link from a printer to its PC is RESTRICT, so forgetting a
    # PC names the step that comes first.
    "fk_printers_agent": (
        "До цього ПК прикріплено принтер - спершу відʼєднайте принтер, потім забудьте ПК"
    ),
    "ck_printers_agent_transport": (
        "До ПК столу прикріплюють лише принтер, що друкує через агент, а не принтер сервера"
    ),
    "uq_station_devices_agent_key": "Цей пристрій на цьому ПК уже записано",
    "uq_station_devices_printer": "Цю картку принтера вже прикріплено до іншого пристрою",
    "ck_station_devices_kind": "Вид пристрою: принтер, сканер, клавіатура, монітор або інший",
    "ck_station_devices_absent_pair": ("Відсутній пристрій має час зникнення, присутній - ні"),
    "ck_station_devices_printer_kind": "Прикріпити до картки принтера можна лише принтер",
    "fk_station_devices_agent": "Такого ПК немає - оновіть сторінку «Пристрої»",
    "fk_station_devices_printer": "Такої картки принтера немає - оновіть сторінку",
    # «ПГ-6b» (P-175 D11): the attempts to update a PC's agent, and the PC the
    # new version goes to first.
    "fk_agent_updates_agent": "Такого ПК немає - оновіть сторінку «Пристрої»",
    "ck_agent_updates_by": "Оновлення агента починає або сервер сам, або кнопка «Оновити зараз»",
    "ck_agent_updates_state": "Невідомий стан оновлення агента - оновіть сторінку «Пристрої»",
    "uq_agent_updates_one_open": (
        "Оновлення агента на цьому ПК уже триває - зачекайте, поки воно закінчиться"
    ),
    "fk_production_settings_agent_canary": (
        "Такого ПК немає - оновіть сторінку «Пристрої» і виберіть ПК знову"
    ),
    "fk_workplaces_printer": "Такого принтера немає - оберіть принтер зі списку",
    "ck_label_runs_requested": "За один запуск друкують від 1 до 200 етикеток",
    "ck_label_runs_printed": "Надрукованих етикеток не може бути більше, ніж замовлених",
    "ck_label_runs_source": "Невідоме джерело друку",
    # «ДР-1»: a run's state and every numbered label of it.
    "ck_label_runs_state": "Невідомий стан запуску друку",
    "ck_label_runs_confirm_mode": "Невідомий спосіб підтвердження друку",
    "ck_label_run_items_position": "Номер наклейки в запуску - від 1 до 200",
    "ck_label_run_items_state": "Невідомий стан наклейки в запуску",
    "ck_label_run_items_confirmed_by": (
        "Підтвердити можна лише надруковану наклейку, і лише принтером, людиною чи скануванням"
    ),
    "uq_label_run_items_run_serial": "Цей номер уже є в цьому запуску друку",
    # Batch «О», item «О-7»: the state the Godex reports about itself. Both
    # sentences are read in the printer card, so they name the field rather than
    # the code -- a director editing a row has no reason to know the literals.
    "ck_printers_last_condition": "Невідомий стан принтера",
    "ck_printers_condition_pair": ("Стан принтера записують разом із часом, коли його прочитали"),
    # «НЛ-1a»: the control «Вид наклейок» on the printer card.
    "ck_printers_print_mode": (
        "Вид наклейок - «Шрифт принтера» (text) або «Малюнок (рівні поля)» (picture)"
    ),
    # Batch «Р», items «Р-15», «Р-16» and «Р-20»: who may assign a post, what a
    # bundle opens in the panel, and which group a post belongs to. The first
    # two are read by a foreman on a phone, so they name the screen to go to
    # rather than the column that refused.
    "ck_post_deletion_requests_status": "Невідомий стан запиту на видалення посади",
    "uq_post_deletion_requests_open": "Запит на видалення цієї посади вже відкрито",
    "fk_post_deletion_requests_worker": "Такого працівника немає - оновіть сторінку",
    "ck_specializations_group": (
        "Група посади - паяльщики, зварники, різноробочі, фідери, керівництво або «Інше»"
    ),
    "ck_specializations_group_default_in_a_group": (
        "Посадою за замовчуванням може бути лише посада, якій задано групу"
    ),
    "uq_specializations_group_default": (
        "У цій групі вже є посада за замовчуванням - спершу зніміть позначку з неї"
    ),
    # Batch «Р», items «Р-18», «Р-19» and «Р-25»: the idle threshold, a card's
    # sticker size and who confirmed a catalogue file. The threshold is typed
    # into a number field, so its sentence gives both bounds; the other two are
    # floors under code that only ever writes the known literals.
    "ck_production_settings_idle_after": "Поріг простою - від 15 хвилин до 8 годин",
    # «АВ-1»: the three numbers of «Сигнали якості», each typed into a field, so
    # each sentence gives its bounds. The signals' table is written by the server
    # alone; its keys answer a card or a table deleted under a signal being kept.
    "ck_production_settings_defect_alert_percent": (
        "Поріг частки браку - від 1 до 50 %. Введіть ціле число відсотків"
    ),
    "ck_production_settings_defect_alert_window": (
        "Період для частки браку - від 1 до 31 дня. Введіть ціле число днів"
    ),
    "ck_production_settings_refusal_streak": (
        "Відмов поспіль для сигналу - від 2 до 10. Введіть ціле число"
    ),
    "ck_quality_alerts_kind": "Невідомий вид сигналу якості",
    "ck_quality_alerts_recipients": "Кількість отримувачів сигналу не може бути від'ємною",
    "fk_quality_alerts_worker": "Такого працівника немає - оновіть сторінку",
    "fk_quality_alerts_battery": "Такої батареї немає в каталозі - оновіть сторінку",
    "fk_quality_alerts_workplace": "Такого столу немає - оновіть сторінку",
    # «ТГ-1»: typed into two fields on «Система», so each sentence gives its bounds.
    "ck_production_settings_shift_start": (
        "Початок зміни - від 06:00 до 18:59, з точністю до хвилини"
    ),
    "ck_production_settings_seat_notice": (
        "Повідомляти про стіл можна за 5-240 хвилин до початку зміни"
    ),
    "ck_production_settings_seat_notice_window": (
        "Повідомлення про стіл не може йти раніше 06:00 - зменшіть хвилини або змініть початок зміни"
    ),
    "ck_battery_configs_preferred_label_kind": "Невідомий розмір наклейки батареї",
    "ck_catalog_media_confirmed": "Підтвердження файлу записують разом - час і ім'я",
    # «Р-25» (designed 03.10.2026): a large model on its way to a card. The
    # upload route replaces a card's old job, so the three uniques answer only
    # a race; the CHECKs are floors under the worker and the routes.
    "ck_catalog_media_jobs_one_owner": (
        "Завдання належить одній картці: батареї, елементу або матеріалу"
    ),
    "ck_catalog_media_jobs_status": "Стан завдання - queued, processing, ready або failed",
    "ck_catalog_media_jobs_size_in": "Файл порожній - завантаження обірвалося, спробуйте ще раз",
    "ck_catalog_media_jobs_result": "Готове завдання має результат, інші - ні",
    "ck_catalog_media_jobs_finished": "Час завершення має лише готове або невдале завдання",
    "uq_catalog_media_jobs_battery": (
        "Для цієї картки вже є модель у черзі або на підтвердженні - "
        "спершу підтвердіть або видаліть її"
    ),
    "uq_catalog_media_jobs_cell": (
        "Для цієї картки вже є модель у черзі або на підтвердженні - "
        "спершу підтвердіть або видаліть її"
    ),
    "uq_catalog_media_jobs_material": (
        "Для цієї картки вже є модель у черзі або на підтвердженні - "
        "спершу підтвердіть або видаліть її"
    ),
    # «Р-25g-a»: names and layers of a model's parts as data.
    "ck_part_rules_scope": (
        "Правило діє або на весь завод (без картки), або на одну картку батареї - не на обидва"
    ),
    "ck_part_rules_match_kind": "Правило шукає деталь за назвою, за виглядом або за однією деталлю",
    "ck_part_rules_card_only_kinds": (
        "За виглядом [Color …] або за однією деталлю правило діє лише для цього виробу, "
        "не на весь завод"
    ),
    "ck_part_rules_match_key": "Правило не каже, яку деталь змінює - оновіть сторінку",
    "ck_part_rules_media_sha": (
        "Правило на одну деталь пишеться разом із файлом моделі, і лише воно - оновіть сторінку"
    ),
    "ck_part_rules_layer_code": "Такого шару немає - оберіть один із дев'яти",
    "ck_part_rules_name_uk": "Назва деталі - від 1 до 60 символів",
    "ck_part_rules_state": "Правило або чернетка, або показане на столах",
    "ck_part_rules_retired": "Зняття правила записують разом - час і ім'я",
    "uq_part_rules_key": "Цю деталь щойно змінив хтось інший - оновіть сторінку",
    "ck_layer_labels_code": "Такого шару немає - підписують лише дев'ять шарів",
    "ck_layer_labels_label": "Підпис шару - від 1 до 40 символів",
    "ck_catalog_stage_views_stage": "Вигляд буває лише для етапів Збірка, Зварювання, Паяння, ВТК",
    "ck_catalog_stage_views_layers": (
        "У вигляді етапу кожен шар показано, фоном або сховано - і лише дев'ять шарів"
    ),
    "uq_catalog_stage_views_battery_stage": (
        "Для цього етапу вигляд уже є - збережіть його замість нового"
    ),
    # Batch «Р», item «Р-22»: how a day two foremen marked differently is
    # settled. The card offers only the two rules and a reorderable list of the
    # four reasons, so these are floors under it, worded for the person who
    # reads them anyway.
    "ck_merge_settings_singleton": "Правила злиття явки зберігаються одним рядком",
    "ck_merge_settings_hours_rule": "Правило годин при розбіжності - менше або більше",
    "ck_merge_settings_absence_order": (
        "Порядок відсутностей має містити всі чотири причини по одному разу"
    ),
    # Batch «У» (02.10.2026): the partner's post and the orders from Dnipro.
    # The form offers only what these allow, so they are floors under it.
    "ck_roles_external_not_builtin": (
        "Вбудований набір прав не може бути набором зовнішнього партнера"
    ),
    "ck_production_orders_status": "Стан замовлення - placed, shipped або cancelled",
    "ck_production_orders_stock_status": "Відповідь складу - ok, short або unknown",
    "ck_production_orders_shipped_fields": (
        "Відвантажене замовлення має час відвантаження, інше - ні"
    ),
    "ck_production_orders_cancelled_fields": "Скасоване замовлення має час скасування, інше - ні",
    "uq_production_order_items_order_battery": (
        "Цей виріб уже є в замовленні - змініть кількість у його рядку"
    ),
    "ck_production_order_items_quantity": "Кількість у позиції - від 1 до 100 000",
    "fk_production_order_items_battery": (
        "Цей виріб є в замовленнях - картку не можна видалити, лише вивести з виробництва"
    ),
    "uq_production_order_revisions_order_revision": (
        "Замовлення щойно змінив хтось інший - оновіть сторінку й виправте ще раз"
    ),
    "ck_production_order_revisions_revision": "Номер зміни замовлення не буває від'ємним",
    "ck_production_order_files_kind": "Файл замовлення - накладна, ТТН або інший",
    "ck_production_order_files_size": "Файл більший за 10 МБ. Зменшіть його й завантажте знову.",
    "ck_production_order_files_void": (
        "Прибрати можна лише файл ТТН відправки, і лише з причиною. Вкажіть причину й повторіть"
    ),
    # «ЗВ-6»: a truck is a row and carries its waybill. The acts check first; these are floors.
    "ck_production_order_files_waybill_truck": (
        "Файл ТТН належить відправці, інші файли - замовленню"
    ),
    "uq_production_order_trucks_order_number": (
        "Відправку з таким номером уже записано - оновіть сторінку замовлення і повторіть"
    ),
    "uq_production_order_trucks_id_order": "Ця відправка вже існує - оновіть сторінку замовлення",
    "ck_production_order_trucks_number": "Номер відправки починається з 1",
    "ck_production_order_trucks_waybill": (
        "Номер ТТН не може бути порожнім - впишіть його або приберіть"
    ),
    "ck_production_settings_pick_mode": "Режим вибору на збиранні - both або order",
    # «ДР-7»: the number a run by order offers first.
    "ck_production_settings_label_run_default_quantity": (
        "Кількість етикеток спочатку - від 1 до 200."
    ),
    # «ЗВ-0a»: the stage an order shipped by; «ЗВ-5»: each order's own ticks
    # (the plant-wide CHECK left with its columns in «ЗВ-5c»).
    "ck_production_orders_shipped_stage": "Невідомий етап відвантаження.",
    "ck_production_orders_route_not_empty": "Позначте хоча б один етап зі сканером",
    # «У-9b»: one press, one order. The service reads the token first; this is the floor.
    "uq_production_orders_client_token": "Це замовлення вже розміщено - оновіть список",
    # «ЗВ-9»: a close by hand, the kinds of a cancel, the archive. The acts
    # check first; these are floors.
    "ck_production_orders_closed_short": (
        "Вручну закривають лише замовлення, за яким уже відправляли, і з причиною закриття"
    ),
    "ck_production_orders_cancel_kind": (
        "Причина скасування: помилка, відмова клієнта, заміна або інше, і лише "
        "у скасованого замовлення"
    ),
    "ck_production_orders_archived": "В архів кладуть закрите або скасоване замовлення",
    # «ЗВ-8»: an order begun and not placed. The form saves it on its own.
    "uq_production_order_drafts_owner_token": (
        "Цю чернетку щойно збережено в іншому вікні. Оновіть список чернеток"
    ),
    "ck_production_order_drafts_payload_object": (
        "Чернетку не збережено: оновіть сторінку і спробуйте ще раз"
    ),
    "ck_production_order_drafts_token": (
        "Чернетка не має ключа: відкрийте нове замовлення ще раз і повторіть"
    ),
    # «ЗВ-1»: shipments per article. The act checks each first; these are floors.
    "uq_production_order_items_id_order": (
        "Цей рядок замовлення вже існує - оновіть сторінку замовлення"
    ),
    "ck_production_order_shipments_quantity": "Кількість у відправці - від 1 до 100 000",
    "ck_production_order_shipments_void": "Скасування відправки потребує причини",
    "fk_production_order_shipments_item": (
        "Цього виробу немає в замовленні, або для нього вже є відправки - "
        "оновіть сторінку замовлення"
    ),
    "ck_warehouse_settings_singleton": "Налаштування складу зберігаються одним рядком",
    # Batch «ХК» (17.10.2026): the staff mirrored into the Hik-Connect portal.
    # Only the reconciler and the card's link write these rows, so they are
    # floors under them, worded for whoever reads one anyway.
    "ck_hik_persons_status": "Стан запису Hik-Connect невідомий",
    "uq_hik_persons_worker": "Ця людина вже має запис у Hik-Connect",
    "uq_hik_persons_code": "Цей ідентифікатор Hik-Connect уже належить іншому запису",
    "uq_hik_persons_person_id": "Ця особа порталу Hik-Connect уже належить іншому запису",
    "ck_hik_persons_revoked_via": "Спосіб зняття доступу Hik-Connect невідомий",
    "fk_hik_persons_worker": (
        "Людина має запис у Hik-Connect - людей не видаляють, архівуйте з причиною"
    ),
    "ck_hik_settings_singleton": "Налаштування Hik-Connect зберігаються одним рядком",
    # «ХК-6 / ХК-7» (18.10.2026): the door's events, the day at work, the breaks.
    # Only the parser, the recompute and the breaks card write them.
    "ck_door_events_source": "Джерело події прохідної - вебхук, опитування, імпорт або вручну",
    "ck_door_events_direction": "Напрямок проходу - вхід, вихід або невідомо",
    "ck_door_events_payload_size": "Запис події прохідної завеликий - до 4 КБ",
    "uq_door_events_source_external": "Ця подія прохідної вже збережена",
    "fk_door_events_worker": (
        "Людина має події прохідної - людей не видаляють, архівуйте з причиною"
    ),
    "uq_presence_days_worker_day": "День присутності цієї людини вже пораховано",
    "ck_presence_days_status": "Стан дня присутності - на заводі, закрито або без виходу",
    "fk_presence_days_worker": (
        "Людина має дні присутності - людей не видаляють, архівуйте з причиною"
    ),
    "ck_work_breaks_span": "Кінець перерви має бути пізніше за початок",
    "ck_work_breaks_days": "Оберіть хоча б один день тижня",
    "ck_work_breaks_retired": "Перерву не можна зняти раніше, ніж вона почала діяти",
    "ck_salary_report_runs_kind": (
        "Розрахунок зарплати буває лише загальною відомістю або відомістю однієї особи"
    ),
    # «Ж-4a» (23.10.2026): several warehouses, a shelf per material on each,
    # and a ledger that names the warehouse, who recorded and who took.
    "uq_warehouses_name": "Склад з такою назвою вже є",
    "ck_warehouses_name_not_blank": "Назва складу не може бути порожньою",
    "ck_warehouses_default_active": (
        "Основний склад не можна вимкнути - спершу зробіть основним інший"
    ),
    "uq_warehouses_default": "Основний склад може бути лише один",
    "uq_material_stocks_pair": "Цей матеріал уже має полицю на цьому складі",
    "ck_material_stocks_non_negative": "Недостатньо матеріалу на цьому складі",
    "fk_material_stocks_warehouse": (
        "На складі є полиці з матеріалом - склади не видаляють, його можна вимкнути"
    ),
    "fk_material_transactions_warehouse": (
        "Склад має історію рухів - склади не видаляють, його можна вимкнути"
    ),
    "ck_material_transactions_return_counterparty": "Вкажіть, хто повертає",
    # The four keys below never refuse a delete (CASCADE / SET NULL); they
    # refuse an INSERT that names a card deleted after the service resolved it
    # — a race of milliseconds, still a sentence rather than a 500.
    "fk_warehouses_keeper": "Комірника не знайдено - оновіть список і оберіть його ще раз",
    "fk_material_stocks_material": "Матеріал не знайдено - оновіть сторінку й оберіть його ще раз",
    "fk_material_transactions_actor": (
        "Вашу картку не знайдено - увійдіть ще раз і повторіть запис"
    ),
    "fk_material_transactions_counterparty": (
        "Людину не знайдено - оновіть список і оберіть її ще раз"
    ),
    "fk_material_transactions_order": (
        "Замовлення не знайдено - оновіть список і оберіть його ще раз"
    ),
    "fk_material_transactions_unit": "Виріб не знайдено - відскануйте його ще раз",
    "ck_material_transactions_transfer_group": (
        "Переміщення записується двома рядками з одним номером - запишіть його ще раз"
    ),
    # «И-5b» (23.10.2026): the registry «Доступи» and the leaver's checklist.
    # Only `services/shared_accesses.py` and `services/offboarding.py` write them.
    "uq_shared_accesses_name": "Доступ з такою назвою вже є",
    "ck_shared_accesses_name_not_blank": "Назва доступу не може бути порожньою",
    "ck_shared_accesses_kind": (
        "Вид доступу - пошта, сервіс, пристрій, ключ або обліковий запис на сайті"
    ),
    "ck_shared_accesses_rotation": (
        "Як закривати доступ - через Google, вручну змінити пароль або забрати"
    ),
    "fk_shared_accesses_owner": (
        "Назвіть відповідального за цей доступ - оновіть список людей і оберіть його ще раз"
    ),
    # «И-5f»: who changed the password last points at a person that exists.
    "fk_shared_accesses_rotated_by": "Людину, яка змінила пароль, не знайдено - оновіть сторінку",
    "uq_shared_access_holder_open": "Ця людина вже тримає цей доступ",
    "ck_shared_access_holders_span": "Тримача не можна закрити раніше, ніж йому дали доступ",
    "fk_shared_access_holders_access": "Доступ не знайдено - оновіть сторінку і повторіть",
    "fk_shared_access_holders_worker": (
        "Людину, якій дають доступ, не знайдено - оновіть список і оберіть її ще раз"
    ),
    "fk_shared_access_holders_granted_by": (
        "Вашу картку не знайдено - увійдіть ще раз і повторіть"
    ),
    "ck_offboardings_status": "Список офбордингу буває відкритим, закритим або скасованим",
    "ck_offboardings_closed": "Закритий список офбордингу має час закриття, відкритий - ні",
    "uq_offboardings_open": "У цієї людини вже є відкритий список офбордингу",
    "fk_offboardings_worker": (
        "Людина має список офбордингу - людей не видаляють, архівуйте з причиною"
    ),
    "ck_offboarding_steps_kind": "Невідомий вид кроку офбордингу",
    "ck_offboarding_steps_status": "Крок буває відкритим, виконаним або пропущеним",
    "ck_offboarding_step_skip_note": "Поясніть, чому крок пропущено",
    "ck_offboarding_steps_done": "Закритий крок має час виконання, відкритий - ні",
    "ck_offboarding_steps_access": "Крок про доступ має назвати доступ, інші кроки - ні",
    "fk_offboarding_steps_offboarding": (
        "Список офбордингу не знайдено - оновіть сторінку і повторіть"
    ),
    "fk_offboarding_steps_access": "Доступ не знайдено - оновіть сторінку і повторіть",
    "fk_offboarding_steps_assignee": (
        "Відповідального за крок не знайдено - оновіть сторінку і повторіть"
    ),
    "fk_offboarding_steps_done_by": "Вашу картку не знайдено - увійдіть ще раз і повторіть",
    # «И-5c» (24.10.2026, f7c2a9d4b815): the Google account a Workspace rotation acts on.
    "ck_shared_accesses_api_google_address": (
        "Для автоматичної зміни пароля вкажіть адресу акаунта Google"
    ),
    "ck_shared_accesses_address_format": "Адреса акаунта має вигляд name@domain",
    # «M2-27» (23.10.2026): the rule above made schema-wide. The keys below are
    # CASCADE or SET NULL, so they never refuse a delete; each refuses an
    # INSERT naming a row deleted between the service's lookup and the write,
    # and the sentence names the row that went and what to do next.
    # A label run at the assembly table (`created_by_id` is whoever holds it).
    "fk_battery_units_created_by": (
        "Людину, закріплену за столом складання, не знайдено - "
        "прив'яжіться до столу ще раз і повторіть друк"
    ),
    "fk_battery_units_order": (
        "Замовлення, під яке друкуються наклейки, не знайдено - "
        "оновіть список замовлень і оберіть його ще раз"
    ),
    # A photo or a 3D model hung on a battery card, a cell or a material.
    "fk_catalog_media_battery": (
        "Картку батареї, до якої додається файл, не знайдено - "
        "оновіть каталог і завантажте файл ще раз"
    ),
    "fk_catalog_media_cell": (
        "Елемент, до якого додається файл, не знайдено - "
        "оновіть довідник елементів і завантажте файл ще раз"
    ),
    "fk_catalog_media_material": (
        "Матеріал, до якого додається файл, не знайдено - "
        "оновіть список матеріалів і завантажте файл ще раз"
    ),
    # An uploaded model export waiting for compression and «Підтвердити».
    "fk_catalog_media_jobs_battery": (
        "Картку батареї, для якої завантажується модель, не знайдено - "
        "оновіть каталог і завантажте модель ще раз"
    ),
    "fk_catalog_media_jobs_cell": (
        "Елемент, для якого завантажується модель, не знайдено - "
        "оновіть довідник елементів і завантажте модель ще раз"
    ),
    "fk_catalog_media_jobs_material": (
        "Матеріал, для якого завантажується модель, не знайдено - "
        "оновіть список матеріалів і завантажте модель ще раз"
    ),
    "fk_catalog_media_jobs_uploader": (
        "Вашу картку не знайдено - увійдіть ще раз і завантажте модель повторно"
    ),
    "fk_part_rules_battery": "Батарею, для якої пишеться правило, не знайдено - оновіть сторінку",
    "fk_catalog_stage_views_battery": (
        "Батарею, для якої зберігається вигляд, не знайдено - оновіть сторінку"
    ),
    # The tombstone of a label erased for good keeps who printed it.
    "fk_erased_labels_printed_by": (
        "Людину, яка надрукувала цю наклейку, не знайдено - оновіть сторінку і повторіть стирання"
    ),
    # One press of a print button.
    "fk_label_runs_workplace": (
        "Стіл, з якого надіслано друк, не знайдено - оновіть сторінку столу і надрукуйте ще раз"
    ),
    "fk_label_runs_actor": "Вашу картку не знайдено - увійдіть ще раз і повторіть друк",
    "fk_label_runs_parent": "Запуск друку, який передруковують, не знайдено - оновіть сторінку",
    "fk_label_runs_battery": (
        "Виріб, для якого друкують наклейки, не знайдено - оновіть сторінку столу"
    ),
    "fk_label_runs_order": (
        "Замовлення, за яким друкують наклейки, не знайдено - оновіть сторінку столу"
    ),
    "fk_label_run_items_run": "Запуск друку не знайдено - оновіть сторінку столу",
    # «Ставки зарплати»: who added, re-priced or wrote off a rate.
    "fk_pay_rate_amounts_set_by_id": (
        "Вашу картку не знайдено - увійдіть ще раз і збережіть суму ставки повторно"
    ),
    "fk_pay_rates_created_by_id": (
        "Вашу картку не знайдено - увійдіть ще раз і додайте ставку повторно"
    ),
    "fk_pay_rates_retired_by_id": (
        "Вашу картку не знайдено - увійдіть ще раз і спишіть ставку повторно"
    ),
    # An order from the customer, its articles, its files and its corrections.
    "fk_production_orders_placed_by": (
        "Вашу картку не знайдено - увійдіть ще раз і створіть замовлення повторно"
    ),
    "fk_production_orders_archived_by": (
        "Вашу картку не знайдено. Увійдіть ще раз і покладіть замовлення в архів повторно"
    ),
    "fk_production_order_drafts_owner": (
        "Вашу картку не знайдено. Увійдіть ще раз і збережіть чернетку повторно"
    ),
    "fk_production_order_items_order": (
        "Замовлення, у яке записуються вироби, не знайдено - оновіть список замовлень і повторіть"
    ),
    "fk_production_order_files_order": (
        "Замовлення, до якого додається файл, не знайдено - "
        "оновіть список замовлень і додайте файл ще раз"
    ),
    "fk_production_order_revisions_order": (
        "Замовлення, яке ви виправляєте, не знайдено - "
        "оновіть список замовлень і повторіть виправлення"
    ),
    "fk_production_order_revisions_changed_by": (
        "Вашу картку не знайдено - увійдіть ще раз і повторіть виправлення замовлення"
    ),
    "fk_production_order_shipments_order": (
        "Замовлення, за яким відправляєте, не знайдено - оновіть список замовлень і повторіть"
    ),
    "fk_production_order_shipments_shipped_by": (
        "Вашу картку не знайдено - увійдіть ще раз і повторіть відправку"
    ),
    "fk_production_order_shipments_voided_by": (
        "Вашу картку не знайдено - увійдіть ще раз і повторіть скасування відправки"
    ),
    "fk_production_order_trucks_order": (
        "Замовлення, за яким відправляєте, не знайдено - оновіть список замовлень і повторіть"
    ),
    "fk_production_order_shipments_truck": (
        "Відправку не знайдено в цьому замовленні - оновіть сторінку замовлення і повторіть"
    ),
    "fk_production_order_files_truck": (
        "Відправку не знайдено в цьому замовленні - оновіть сторінку замовлення "
        "і додайте файл ще раз"
    ),
    # The rights matrix: a tick on a bundle another director just deleted.
    "fk_role_permissions_role_code": (
        "Набір прав, якому вмикається це право, щойно видалено - оновіть сторінку і повторіть"
    ),
    # A per-person pay sheet («Ж-6») names the person it was made for.
    "fk_salary_report_runs_worker_id": (
        "Людину, для якої формується відомість, не знайдено - оновіть список і оберіть її ще раз"
    ),
    # A scan credited to whoever is bound to the table.
    "fk_stage_events_worker": (
        "Людину, закріплену за цим столом, не знайдено - "
        "прив'яжіться до столу ще раз і відскануйте виріб повторно"
    ),
    # A person's own settings, photo and personal rate.
    "fk_worker_notification_prefs_worker_id": (
        "Вашу картку не знайдено - увійдіть ще раз і збережіть налаштування сповіщень повторно"
    ),
    "fk_worker_ui_settings_worker_id": (
        "Вашу картку не знайдено - увійдіть ще раз і збережіть налаштування повторно"
    ),
    "fk_worker_photos_worker_id": (
        "Картку людини, якій додається фото, не знайдено - "
        "оновіть сторінку і завантажте фото ще раз"
    ),
    "fk_worker_pay_rates_worker_id": (
        "Картку людини, якій задається особиста ставка, не знайдено - оновіть сторінку і повторіть"
    ),
    "fk_worker_pay_rates_set_by_id": (
        "Вашу картку не знайдено - увійдіть ще раз і збережіть особисту ставку повторно"
    ),
    "fk_worker_employment_kinds_worker_id": (
        "Картку людини, якій записується оформлення, не знайдено - оновіть сторінку і повторіть"
    ),
    "fk_worker_employment_kinds_set_by_id": (
        "Вашу картку не знайдено - увійдіть ще раз і збережіть оформлення повторно"
    ),
    # Who stands at which table: a phone's own scan or a foreman's «Посадити».
    "fk_workplace_bindings_worker": (
        "Картку людини, яку закріплюють за столом, не знайдено - "
        "оновіть сторінку і закріпіть її ще раз"
    ),
    "fk_workplace_bindings_bound_by": (
        "Вашу картку не знайдено - увійдіть ще раз і посадіть людину за стіл повторно"
    ),
    "fk_workplace_bindings_workplace": (
        "Стіл, за який закріплюють людину, не знайдено - оновіть сторінку столу і повторіть"
    ),
    # «ПМ-1a»: the panel's assistant.
    "fk_assistant_threads_worker_id": "Картку людини не знайдено - розмову не створено",
    "ck_assistant_threads_title": "Розмова без назви - напишіть питання",
    "fk_assistant_messages_thread_id": "Розмову не знайдено - оновіть сторінку",
    "ck_assistant_messages_role": "Повідомлення може бути лише питанням або відповіддю",
    "ck_assistant_messages_status": "Невідомий стан відповіді",
    "ck_assistant_messages_question": "Питання порожнє або довше за 2000 символів",
    "ck_assistant_messages_answer": "Відповідь записано не повністю - спробуйте ще раз",
    "ck_assistant_messages_error": "Невідома причина помилки відповіді",
    "ck_assistant_messages_tokens": "Кількість токенів не може бути від'ємною",
    "ck_assistant_usage_days_counts": "Лічильник асистента не може бути від'ємним",
    "ck_assistant_settings_singleton": "Налаштування асистента зберігаються одним рядком",
    "ck_assistant_settings_model": "Модель асистента записується як назва моделі сервісу",
    "ck_assistant_settings_questions": "Питань на людину за день - від 1 до 1000",
    "ck_assistant_settings_budget": "Бюджет токенів на місяць - від 1 000 до 10 000 000 000",
    "ck_assistant_settings_keep_days": "Зберігати розмови - від 1 до 3650 днів",
    "ck_assistant_settings_price": "Ціна за мільйон токенів має бути більшою за нуль",
    # «ПМ-2b»: the internet search.
    "ck_assistant_messages_source": "«Де шукати» може бути лише «У панелі» або «В інтернеті»",
    "ck_assistant_messages_web_searches": "Кількість пошуків не може бути від'ємною",
    "ck_assistant_messages_sources": "Під відповіддю може бути від 1 до 8 джерел",
    "ck_assistant_usage_days_web_searches": "Лічильник пошуків не може бути від'ємним",
    "ck_assistant_settings_web_searches": "Пошуків на день, увесь завод - від 1 до 500",
    "ck_assistant_settings_search_price": "Ціна за 1000 пошуків має бути більшою за нуль",
    # «ПМ-2e»: the model and the level of thought.
    "ck_assistant_settings_public_models": (
        "«Моделі для всіх» - лише назви моделей сервісу через кому"
    ),
    "ck_assistant_settings_public_effort": (
        "«Найвищий рівень для всіх» - один із рівнів роздумів зі списку"
    ),
    "ck_assistant_messages_effort": (
        "Рівень роздумів записується лише на відповідь асистента, разом із моделлю"
    ),
    # «ПМ-3»: the presets, the models with their prices, the money.
    "ck_assistant_messages_preset": (
        "Набір записується лише на відповідь асистента: «Повсякденні задачі», "
        "«Інженерні рішення» або «Найскладніші задачі»"
    ),
    "ck_assistant_messages_cost": (
        "Ціна записується лише на відповідь асистента і не може бути від'ємною"
    ),
    "ck_assistant_usage_days_cost": "Витрати асистента за день не можуть бути від'ємними",
    "ck_assistant_settings_usd_limit": "Ліміт на місяць - від 1 до 100 000 доларів",
    "ck_assistant_settings_hardest": "Найскладніших задач за день - від 1 до 1000",
    "ck_assistant_models_id": "Назва моделі має бути такою, як її пише сервіс: claude-…",
    "ck_assistant_models_family": "Модель асистента має бути з родини Sonnet, Opus або Fable",
    "ck_assistant_models_name": "У моделі асистента має бути назва",
    "ck_assistant_models_prices": (
        "Ціни моделі вказуються всі чотири: вхід і вихід більші за нуль, кеш не від'ємний"
    ),
    "ck_assistant_models_current_priced": (
        "Набір не може перейти на модель без цін: спершу вкажіть ціни"
    ),
    "uq_assistant_models_current_family": (
        "Набір уже перейшов на іншу модель цієї родини. Оновіть сторінку і спробуйте ще раз"
    ),
}


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    # Services state what went wrong in domain terms (core/errors.py); this is
    # the one place that decides how that reads over HTTP.
    #
    # `code` travels beside `detail`, never instead of it: every client that
    # only knows how to show a sentence keeps working, and the one that wants
    # to offer a way out of the refusal has something stable to branch on.
    #
    # `extra` is a refusal's own facts for the screen that answers it (the
    # promotion step, «Х-4»). It is merged after, and never over, the two keys
    # above: a refusal cannot rewrite its own sentence through it.
    body: dict[str, object] = {"detail": exc.detail}
    if exc.code:
        body["code"] = exc.code
    for key, value in (getattr(exc, "extra", None) or {}).items():
        body.setdefault(key, value)
    return JSONResponse(status_code=exc.status_code, content=body)


@app.exception_handler(IntegrityError)
async def integrity_error_handler(request: Request, exc: IntegrityError) -> JSONResponse:
    # psycopg reports which constraint failed; SQLAlchemy wraps the driver error
    # in .orig. Anything else (a driver without diagnostics, a wrapped error we
    # do not recognise) falls through to the generic message.
    name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None) or ""
    detail = CONSTRAINT_MESSAGES.get(name, "Дані не відповідають правилам системи")
    # 422 for "this value is wrong", 409 for "this already exists".
    status = 422 if name.startswith("ck_") else 409
    logger.warning(f"[БД] Порушення обмеження {name or '?'}: {exc.orig}")
    return JSONResponse(status_code=status, content={"detail": detail})


@app.middleware("http")
async def mask_hidden_doers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    # «Ж-15c»: the floor on the wire (core/stealth_floor.py says what it masks
    # and what it leaves). Declared first so it sits innermost: it reads the
    # bytes a route answered, before anything outside could compress them.
    if request.url.path in PROBES:
        return await call_next(request)
    # Before the route, while this request holds no connection of the pool yet.
    await refresh_hidden()
    response = await call_next(request)
    kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if kind != "application/json":
        return response
    reader: RequestReader | None = getattr(request.state, "reader", None)
    if sees_hidden(reader):
        return response
    mask = await floor_mask(reader)
    if mask.idle:
        return response
    chunks = [chunk async for chunk in cast(StreamingResponse, response).body_iterator]
    body = b"".join(chunk.encode() if isinstance(chunk, str) else bytes(chunk) for chunk in chunks)
    masked = mask_body(body, mask, status=response.status_code, path=request.url.path)
    answer = Response(content=masked, status_code=response.status_code)
    # The route's own headers in their order, every `Set-Cookie` among them.
    answer.raw_headers = [
        (key, str(len(masked)).encode() if key == b"content-length" else value)
        for key, value in response.raw_headers
    ]
    return answer


@app.middleware("http")
async def refuse_foreign_writes(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    # «M2-20e»: a write made by a page of another site is refused before any
    # route runs (core/origin.py says why and what passes). Declared first so
    # it sits innermost: the refusal still gets the headers and the request id
    # the two middlewares below add.
    if request.method in UNSAFE_METHODS and foreign_origin(
        request.headers.get("origin"), request.headers.get("host")
    ):
        logger.warning(
            "[ORIGIN] Відмовлено %s %s: Origin %s, Host %s",
            request.method,
            request.url.path,
            request.headers.get("origin"),
            request.headers.get("host"),
        )
        return JSONResponse(status_code=403, content={"detail": FOREIGN_ORIGIN_DETAIL})
    return await call_next(request)


@app.middleware("http")
async def security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    # Baseline browser hardening on every answer, including error pages.
    # HSTS and CSP are added by nginx in the TLS server (nginx-ssl.conf) —
    # they only make sense on the https origin.
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.middleware("http")
async def tag_request_logs(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    # Every line this request logs carries the same 8-hex tag (F-2), and the
    # client gets it back in X-Request-ID — a screenshot of a failing tablet
    # can be matched to the exact backend lines it produced.
    request_id = uuid.uuid4().hex[:8]
    token = log_context.set(f"req:{request_id}")
    try:
        response = await call_next(request)
    finally:
        log_context.reset(token)
    response.headers["X-Request-ID"] = request_id
    return response


# FRONTEND_URL is what every Telegram link points at. Telegram validates
# inline-button URLs and refuses private hosts (BUTTON_URL_INVALID) — and it
# refuses the WHOLE message, so «Бригадир зберіг звіт» disappeared together
# with its «Відхилити» button and nobody knew why. Logging in no longer
# depends on it (the 2FA buttons are callbacks), but this stays loud: the
# .env is rebuilt from GitHub secrets on every deploy, so a hand-edit on the
# server does not survive and the value can only be fixed in one place.
if not telegram_service.public_button_url():
    logger.critical(
        f"[TG] FRONTEND_URL={os.getenv('FRONTEND_URL') or '(порожній)'} - Telegram не прийме "
        "кнопки-посилання з такою адресою. Задайте публічний домен у секреті GitHub FRONTEND_URL."
    )

# Said once at boot rather than once a minute by the job itself. Without this
# URL nothing outside the factory is watching, and the way that is discovered
# is an outage nobody hears about — which is the whole of finding C-3.
if not os.getenv("HEARTBEAT_URL", "").strip():
    logger.warning(
        "[HEARTBEAT] HEARTBEAT_URL не задано - ззовні за сервером ніхто не стежить. "
        "Якщо завод втратить мережу або живлення, про це ніхто не дізнається. "
        "Налаштування: docs/monitoring.md"
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    # Narrowed to what the frontend sends («M2-20e»): its client sets
    # Content-Type and, on a scanned code's check, the position («СК-33»), and
    # every other header a browser adds is safelisted.
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-Geo"],
)

app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(websocket.router)
app.include_router(print_router.router)
app.include_router(foreman.router)
# «Ж-4b»: «Склад» on the foreman panel -- take, return, «Мої рухи». Its own
# router under /api/v1/foreman/warehouse, see api/routers/foreman_warehouse.py.
app.include_router(foreman_warehouse.router)
app.include_router(director.router)
app.include_router(stats.router)
app.include_router(workers.router)
app.include_router(audio.router)
app.include_router(warehouse.router, prefix="/api/v1/director")
# Before catalog_media: `POST /part-rules/{id}/retire` has the shape of its
# `POST /{owner_kind}/{owner_id}/{kind}`, and the first match answers.
app.include_router(catalog_tuning.router)
app.include_router(catalog_media.router)
app.include_router(instructions.router)
app.include_router(production.router)
app.include_router(production_reads.router)
# «М-1»: the three routes a station's print agent speaks. Its own router rather
# than a corner of the production one, because its caller is neither a person
# nor a station screen -- it is a program on a shop-floor PC, and every route it
# may reach should be visible in one file.
app.include_router(print_agent.router)
# «С-2»: the «Пристрої» page -- every station PC and what hangs on it. Its own
# router under the /admin prefix, see api/routers/devices.py.
app.include_router(devices.router)
# «К-N15»: entering and leaving «режим перегляду очима іншого». Its own router
# under the /admin prefix — see api/routers/view_as.py.
app.include_router(view_as.router)
# «У-2»: the orders from Dnipro -- placed, corrected, shipped, with their papers.
# Its own router under /api/v1/orders, see api/routers/orders.py.
app.include_router(orders.router)
# «ЗВ-8»: the orders begun and not placed, each person's own.
app.include_router(order_drafts.router)
# «ЗВ-10», «ЗВ-11»: «Відвантаження»: every truck of every order, and the
# correction of one, under /api/v1/shipments.
app.include_router(shipments.router)
# «ЗВ-13», «ЗВ-14»: the trend and the battery page, under /api/v1/order-insight.
app.include_router(order_insight.router)
# «И-6»: «Розподіл персоналу», the board for rank 5 and up. Its own router
# under /api/v1/personnel, see api/routers/personnel.py.
app.include_router(personnel.router)
# «Ю»: «Нововведення» -- the list, «Прочитано» and the director's workbook,
# one file for all of them, see api/routers/changes.py.
app.include_router(changes.router)
# «ХК-3»: the «Hik-Connect» card in «Система». Its own router under
# /api/v1/director/hik, see api/routers/hik.py.
app.include_router(hik.router)
# «ХК-6» / «ХК-7»: «Прохідна» under /api/v1/hik/events (the webhook is the one
# unauthenticated POST) and the plant's breaks under /api/v1/director/work-breaks.
app.include_router(door_events.router)
app.include_router(door_events.breaks_router)
# «И-5b»: «Доступи та офбординг» on «Система» -- the registry of shared
# credentials and the leaver's checklist, under /api/v1/accesses.
app.include_router(accesses.router)
# «Ж-8»: the battery colour groups under /api/v1/director/battery-colors.
app.include_router(battery_colors.router)
# «Р-27» pass 3: the person card — the drawer, the page and the phone's «Профіль».
app.include_router(people.router)
# «СК-45»: the door from home and its read-only cabinet, under /api/v1/home.
app.include_router(home.router)
# «ЗВ-4»: the order partner's read of the floor, under /api/v1/floor.
app.include_router(floor.router)
# «ПМ-1a»: the panel's assistant under /api/v1/assistant -- off without a key.
app.include_router(assistant.router)


@app.get("/")
def health_check() -> dict[str, str]:
    """
    Liveness only: the process is up and answering HTTP.

    Deliberately touches nothing. Something has to answer while the database
    is still starting, and nginx needs a cheap target. What is actually
    WORKING is `/health` below — that is what the deploy gate and the outside
    watchdog ask.
    """
    return {"status": "online"}


@app.get("/health")
async def health() -> Response:
    """
    What is actually up: the database, Redis, and the scheduler.

    `GET /` answers {"status": "online"} without touching any of them, which
    made it useless as a gate — a deploy would count itself successful against
    a dead database just as happily as against a live one, and did not notice
    that the whole plant was offline on 24.08.2026.

    All three are load-bearing, so any one of them failing is 503:
      - the database is the work;
      - Redis holds the login sessions, so without it no QR pairs and nobody
        signs in, even though the rate limiter deliberately fails open;
      - the scheduler is the 17:40 export.

    The body names components and says ok or fail, never why. This is
    reachable from the internet, and a driver's error text describes the
    inside of the machine to a stranger. The reason goes to the log.

    `routes` is the deploy's second check -- every router came up. It read
    `/openapi.json` until «M2-20l» (03.10.2026) turned the schema pages off in
    production; a count says nothing a stranger can use, the map did.

    Under `QUARANTINE=1` («И-2a») the scheduler is off on purpose, so it is
    reported as «quarantine» and does not count: the standby's nightly
    rehearsal asks this route whether the restored stack answers, and a stack
    that cannot start its scheduler by design is healthy by design. The word
    stays in the body so nobody mistakes such a box for the plant.
    """
    checks = await health_snapshot()
    rendered = {name: "ok" if passed else "fail" for name, passed in checks.items()}
    if is_quarantined():
        checks.pop("scheduler", None)
        rendered["scheduler"] = "quarantine"
    healthy = all(checks.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={
            "status": "ok" if healthy else "fail",
            "checks": rendered,
            "routes": api_route_count(),
        },
    )


@app.get("/api/v1/health/floor-quiet")
async def floor_quiet(db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    """Whether the floor is between scans -- the deploy waits for it («СК-20», D10-2).

    No gate, like `/health`: the deploy step asks it on the plant's own
    loopback, before the swap, and fails open on any answer but `quiet`
    (`.github/workflows/deploy.yml`, `docs/monitoring.md`). The body is
    `{"quiet": true|false}` and nothing else; the detail goes to the log.
    The port is published as `127.0.0.1:8000:8000` (`docker-compose.yml`) and
    nginx answers 404 for this path, so it is reachable only on the host.

    Deliberately NO loopback check on `request.client.host`: the backend runs
    in a container, and the deploy's curl to the published port arrives from
    the Docker bridge gateway, not from 127.0.0.1 -- such a check would
    silently disable the fail-open deploy wait.
    """
    read = await floor_quiet_read(db)
    logger.info(
        "[HEALTH] floor-quiet: quiet=%s, last scan %s, %s s ago",
        read["quiet"],
        read["last_scan_at"],
        read["seconds_since"],
    )
    return {"quiet": read["quiet"]}


def api_route_count() -> int:
    """How many `/api/v1` paths are mounted.

    From the schema FastAPI builds in memory: `app.openapi()` works with the
    schema pages off and caches what it built, so this is one walk per process.
    """
    return sum(1 for path in app.openapi()["paths"] if path.startswith("/api/v1/"))
