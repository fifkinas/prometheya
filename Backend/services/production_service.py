"""The shop floor's QR book-keeping, the writing half («З-4», 11.09.2026).

Every assembled battery carries a ten-digit serial (`core/serials.py`), and
every station scan moves it one stage along: assembled, welded, soldered, then
the testing table's verdict. This module is everything that writes those
facts, plus the reads the station and the phone need to decide what to show
before they write. The dashboard, the reconciliation with the foreman's book
and the norms live in the other half (`services/norms_service.py` and the
board router), and read what this one writes.

**Who a scan credits.** The open binding on that table at the moment of the
scan, and nobody else. Nobody bound means the event is still written with
`worker_id = NULL` — refusing it would teach people to skip scanning — and the
station says so in a sentence that names the repair. There is no retro-credit:
a worker who binds at 10:05 does not collect the 10:00 scans. The dashboard
counts the unattributed ones so the brigadier fixes the stand within the hour.

**One transition table.** `_next_stage` is the whole of the rule, written once,
with the contract's refusal sentences. The duplicate check before an insert is
the friendly half (it names the time and the person); the partial unique index
`uq_stage_events_unit_stage_pass` is the race backstop, and a collision on it
answers the same sentence.

**Signals after commit.** `ws_manager.manager.notify_topic` is called only
after the write has committed, never for a write that rolled back: a station
that refetches on a signal for a change that does not exist shows stale data
under a fresh timestamp.

Refusals are `core.errors` domain errors (the house mapping in `main.py` turns
them into `{"detail": ...}` with their status); the printer's own refusals
arrive from `services.unit_labels` as HTTPException and pass through.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from typing import Any, Literal, NamedTuple

from fastapi import HTTPException
from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core import table_order
from core.battery_colors import color_of
from core.credit import charged_scan, debit_times
from core.defects import DEFECT_STAGES, PRODUCER_EVENT, QC_STAGE, clean_reason, producer_stage
from core.errors import (
    ConflictError,
    DomainError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from core.logger import logger
from core.plural import plural
from core.print_roles import ProductionRole
from core.printer_registry import PrinterRecord, printer_for, printer_for_kind
from core.route import (
    FULL_ROUTE,
    KIND_STAGE,
    KIND_WORDS,
    STAGE_RANK,
    UNIT_STAGE_WORDS,
    Route,
)
from core.schemas import post_label
from core.serials import ALL_ZERO_SERIAL, BAD_CHECK_DIGIT, SERIAL_RE, serial_is_wellformed
from core.serials import mint_serial as _mint_serial
from core.stealth import is_masked_for, is_unknown_to, mask_person, stealth_mask
from core.timeutils import KYIV_TZ, now_kyiv, start_of_day_kyiv, to_kyiv, today_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    AdminActionLog,
    BatteryCell,
    BatteryConfig,
    BatteryUnit,
    CellManufacturer,
    DefectReason,
    ErasedLabel,
    LabelRun,
    PaidDay,
    Payout,
    Printer,
    ProductionOrder,
    ProductionOrderItem,
    ProductionSettings,
    ScanRefusal,
    Specialization,
    StageEvent,
    StageEventCorrection,
    TaskType,
    UnitCorrection,
    Worker,
    WorkerPhoto,
    WorkerSession,
    Workplace,
    WorkplaceBinding,
)
from services import (
    catalog_media_service,
    credit_reads,
    day_plan,
    exported_day,
    label_run,
    norms_service,
    order_made,
    premium,
    presence,
    printer_service,
    production_reads,
    quality_alerts,
    scan_replay,
    scan_write_off,
    station_day,
    station_tablets,
    tablet_screen,
    unit_labels,
    warehouse_ledger,
    worker_journal,
)

# One wording for «this post is out of use», shared with the post dictionary:
# a foreman narrowing a table to a retired post must read the same sentence
# HR reads when assigning it to a person.
from services.admin_posts import RETIRED_POST
from services.defect_service import get_defect_reasons
from services.foreman_service import on_the_floor_today, print_reach_of, reaches
from services.label_render import TitleSetting
from services.order_route import unit_route
from services.post_roles import post_trade, post_trades
from services.print_agent_service import (
    agent_and_state,
    not_ready_detail,
    not_ready_folded,
    not_ready_short,
)
from services.printer_service import (
    PROBE_SERIAL,
    PROBE_UNREACHABLE,
    TRANSPORT_AGENT,
    TRANSPORT_TCP,
    network_probe,
    unreachable_sentence,
)
from services.spec_order import sort_workers
from services.station_pin import STATION_SESSION_LABEL
from services.workplace_qr import PAGE_SIZE, page_count, render_qr_card, render_qr_sheet
from services.ws_manager import manager

ScanSource = Literal["station", "handheld", "manual"]
Verdict = Literal["ok", "defect"]

# The journal's type for every production decision a person makes from the
# panel. Outside journal_policy.COSMETIC_ACTIONS, so it is kept forever and
# needs no registration: who set the current article or scrapped a pack is
# exactly what an audit asks.
JOURNAL_ACTION = "Виробництво"

# How many labels one press may ask for. The contract's bound; a roll holds a
# few hundred and a typo of 2000 must not empty it.
# The hour the first shift starts. A binding older than this on the day the
# backend comes up belongs to a shift that has ended.
SHIFT_STARTS_HOUR = 6
MAX_UNITS_PER_RUN = 200

# The idle threshold's bounds («Р-18», owner 20.09.2026: «два часа» by
# default; the floor 15 since «АВ-2»). The same numbers as
# `ck_production_settings_idle_after`; checked here first so a foreman typing
# 10 reads the range and the repair, not the constraint's name.
IDLE_MIN_MINUTES = 15
IDLE_MAX_MINUTES = 480

# «АВ-1»: the bounds of «Сигнали якості», the same numbers as the three
# `ck_production_settings_*` checks of bb9d82922acd.
DEFECT_ALERT_PERCENT_RANGE = (1, 50)
DEFECT_ALERT_WINDOW_RANGE = (1, 31)
REFUSAL_STREAK_RANGE = (2, 10)

# The stages that are a person's own work at a table. A reprint is a print, not
# a scan -- a label replaced at welding says nothing about whether anybody is
# welding -- so it never resets the idle clock. A packing scan («ЗВ-3») is the
# packer's own work at the table: no norm, but a packer who scans is not idle.
_WORK_STAGES = ("assembled", "welded", "soldered", "tested_ok", "tested_defect", "packed")

# Where a table's QR points when PUBLIC_BASE_URL is unset. The sticker is scanned
# by a phone camera, so it has to be the address the phones actually open.
DEFAULT_PUBLIC_BASE_URL = "https://svarog.net.ua"

# The audit row a table sticker leaves («М-4», 17.09.2026). There is no printer
# code to record: the panel renders a PNG and hands it to the browser, and the
# office printer that takes it from there is a machine this system has never
# heard of — so the column names the browser, which is the last thing we know.
WORKPLACE_QR_KIND = "workplace_qr"
WORKPLACE_QR_PRINTER = "browser"

# The stages a plain scan records, by the kind of table it happens at. Assembly
# joined them with the batch «П-1» (20.09.2026): a printed label is a blank
# until somebody scans it on a filled holder, and that scan is what «зібрано»
# counts from then on.
_SCAN_STAGE = {"assembly": "assembled", "welding": "welded", "soldering": "soldered"}

# «КЯ-1»: the stages a work table may name for a defect it finds -- its own and
# the ones before it, because a pack reaches a bench only through those. That
# premise holds only for a pack the table can hold, so `_floor_defect` refuses
# one already past it and a stage the pack has not reached yet. The
# default is the stage before this table, what the person received (assembly
# has none before it, so its own).
_FLOOR_DEFECT_STAGES: dict[str, tuple[str, ...]] = {
    "assembly": (TaskType.ASSEMBLY.value,),
    "welding": (TaskType.ASSEMBLY.value, TaskType.WELDING.value),
    "soldering": (TaskType.ASSEMBLY.value, TaskType.WELDING.value, TaskType.SOLDERING.value),
}
_FLOOR_DEFECT_DEFAULT: dict[str, str] = {
    "assembly": TaskType.ASSEMBLY.value,
    "welding": TaskType.ASSEMBLY.value,
    "soldering": TaskType.WELDING.value,
}
# The work stages of one pass in line order, read off `_SCAN_STAGE` so the line
# is written once: what «reached» and «past this table» are measured against.
_PASS_ORDER: tuple[str, ...] = tuple(_SCAN_STAGE.values())

# The workplace code rule, the same regex as ck_workplaces_code. Checked here
# first because a code past 16 characters would reach Postgres as a
# truncation error, not a CHECK violation, and answer 500.
_WORKPLACE_CODE_RE = re.compile(r"[0-9a-z_]{1,16}")
_STATION_KINDS = ("assembly", "welding", "soldering", "testing", "packing")
_LABEL_MAX = 80

# The admin's word for each kind, for the journal — never the English code.
# The task names work_logs already stores, and «ВТК» for the testing table:
# the same words the station screens show (stageLabels.ts).
# One vocabulary since «ЗВ-0a»: `core.route` holds it, and its test holds it to these.
_KIND_LABELS = KIND_WORDS

# --- The contract's sentences (verbatim; the frontend shows `detail` as is) ---

UNATTRIBUTED_MESSAGE = (
    "Стіл не закріплений - виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном."
)
NOT_WELDED = "Цей виріб ще не зварений. Спершу зварювання."
NOT_SOLDERED = "Цей виріб ще не пройшов паяння - відправте його на ділянку паяння."
# «ЗВ-3»: the packing table with «ВТК» ticked before it takes only a checked pack.
NOT_TESTED = "Цей виріб ще не пройшов ВТК - спершу ВТК, потім пакування."
# A packing table gives no verdict and puts nothing aside: a bad pack goes back to «ВТК».
NO_DEFECT_AT_PACKING = (
    "На столі пакування брак не записують - віднесіть виріб на стіл ВТК, там його перевірять."
)
ALREADY_READY = "Цей виріб уже готовий. Для повторної перевірки скануйте на столі ВТК."
IN_DEFECT = "Виріб у браку. Бригадир відкриває його на повторний прохід."
SCRAPPED = "Виріб списаний - сканування не зараховується."
# Batch «П-1» (20.09.2026): what a blank and the assembly table say to each
# other. A label nobody scanned on a pack is paper, so every refusal names the
# repair — walk to the assembly table, or look at the label again.
NOT_ASSEMBLED = (
    "Цей номер ще не зібрано: етикетку надруковано, але на столі збирання її не сканували. "
    "Відскануйте пакет на столі збирання - і поверніться сюди. "
    "Якщо номер набрано помилково - перевірте етикетку."
)
PAST_ASSEMBLY = (
    "Цей пакет уже зібрано - він пішов далі по лінії. "
    "На столі збирання сканують лише щойно наклеєну етикетку. "
    "Якщо номер набрано помилково - перевірте етикетку."
)
DEFECT_AT_ASSEMBLY = (
    "Цей пакет у браку. На столі збирання його не сканують - бригадир відкриває його "
    "на повторний прохід, і тоді він повертається сюди."
)
# The assembly duplicate. Unlike the welding and soldering one it carries a date
# as well as a time: an assembled pack can stand on a rack for weeks, and a
# bare «о 14:32» would name a moment nobody can place.
ASSEMBLED_ALREADY = (
    "Цей пакет зібрали {date} о {time}, {name}. "
    "Якщо це інший акумулятор - скануйте його власну етикетку."
)
# What «{name}» reads when nobody held the table at the moment of that scan.
UNBOUND_SCANNER = "стіл не був закріплений"
DEFECT_ON_A_BLANK = (
    "Номер {serial} - ще не зібраний пакет: етикетку надруковано, але на столі збирання "
    "її не сканували. Брак ставлять на зібраний пакет; "
    "якщо номер набрано помилково - перевірте етикетку."
)
# Batch «П-8» (20.09.2026), the two ends of a thrown-away label. The soft one
# names the panel that takes the number back; the hard one says it is gone for
# good and sends the person for a new sticker, because nothing restores it.
DISCARDED_SERIAL = (
    "Етикетку {serial} викинуто {date} ({name}). Якщо пакет справжній, бригадир поверне "
    "номер у панелі: Столи → Надруковано етикеток → Викинуті."
)
ERASED_SERIAL = (
    "Етикетку {serial} стерто назавжди {date} ({name}). Цього номера більше немає - "
    "візьміть на столі збирання нову етикетку для цього пакета."
)
DUPLICATE_SCAN = (
    "Цей номер уже відсканований на цьому етапі о {time}, {name}. "
    "Якщо це інший акумулятор - скануйте його власну етикетку; "
    "якщо цей пішов на переробку - бригадир відкриває його на повторний прохід."
)
UNKNOWN_SCANNER = "невідомо ким"
MALFORMED_SERIAL = "Номер виробу - рівно 10 цифр. Відскануйте етикетку ще раз."
UNKNOWN_SERIAL = "Виріб з номером {serial} не знайдено. Перевірте етикетку."
# «Р-27p» (P-163 D4): the printer's test label (`ALL_ZERO_SERIAL`) scanned at a
# table. Not a refusal: the scanner read it and the screen answered, which is
# all a person scanning it wants to know.
SCANNER_WORKS = "Сканер працює. Це тестова етикетка принтера - виробу за нею немає."
UNKNOWN_WORKPLACE = "Стіл «{code}» не знайдено. Перевірте QR на столі."
INACTIVE_WORKPLACE = "Стіл «{label}» вимкнено. Попросіть керівника зміни увімкнути його."
# Seating somebody else («Р-18»). One sentence for every reason a person cannot
# be seated today -- archived, not started yet, or hidden -- because naming the
# reason would name a hidden person to whoever typed their number.
SEAT_NOBODY = (
    "Цього працівника немає серед тих, кого можна посадити сьогодні. "
    "Оновіть список і оберіть людину з нього."
)
TABLE_ALREADY_FREE = "За столом «{label}» уже нікого немає."
IDLE_OUT_OF_RANGE = "Поріг простою - від 15 хвилин до 8 годин. Введіть число хвилин від 15 до 480."
DEFECT_ALERT_PERCENT_OUT_OF_RANGE = (
    "Поріг частки браку - від 1 до 50 %. Введіть ціле число відсотків."
)
DEFECT_ALERT_WINDOW_OUT_OF_RANGE = (
    "Період для частки браку - від 1 до 31 дня. Введіть ціле число днів."
)
REFUSAL_STREAK_OUT_OF_RANGE = "Відмов поспіль для сигналу - від 2 до 10. Введіть ціле число."
RETIRED_NO_STICKER = "Стіл вимкнено - наклейка не друкується."
# «Я-19» D1/D9: what may change on a table, and when.
CODE_FROZEN = (
    "Стіл {code} уже працював - його код надруковано на наклейці й записано в скануваннях, "
    "тож змінити його не можна."
)
CODE_TAKEN_BY = "Код «{code}» уже має стіл «{label}» - оберіть інший код."
STAGE_UNDER_SOMEBODY = "За столом працює {name}. Звільніть стіл - тоді етап можна змінити."
PRINTER_TAKEN_OFF = "Принтер «{label}» знято зі столу: друкує лише стіл збирання."
NO_STAGES_HERE = "На цьому столі не сканують етапи - це стіл «{label}»."
NO_CURRENT_BATTERY = (
    "Поточний виріб не вибрано. "
    "Виберіть батарею зі списку або попросіть керівника зміни встановити поточну."
)

# Copies of CONSTRAINT_MESSAGES lines (main.py), for the places this module
# must refuse before the database would: main.py cannot be imported from here.
NO_SUCH_BATTERY = "Такої батареї немає в довіднику - виберіть картку зі списку"
ALREADY_PASSED = "Цей етап для цього номера вже відсканований"
WORKPLACE_CODE_RULE = "Код столу - латиниця, цифри й підкреслення, до 16 символів"
UNKNOWN_STATION_KIND = "Невідомий етап столу"

# --- Sentences this lane wrote (reported to the owner as NEW COPY) ---

# «СК-22» (30.10.2026): the ready verdict twice at the testing table. A packer scans a pack before
# boxing it and a tester after the decision, so a second beep within minutes
# is the same pack scanned again, not a second test.
READY_REPEAT_MINUTES = 10
# The journal line of a queued scan paid by the binding at its bench time («СК-20»).
SYSTEM_ACTOR = "Система"
CREDIT_BY_BINDING = (
    "Скан {serial} зараховано {name} за прив'язкою на {at}; пристрій надіслав о {sent}; "
    "за столом зараз {now}"
)
NOBODY_AT_TABLE = "нікого"
# «СК-20c» («В-65» ★ a): a trusted bench time on a date already exported. The
# scan is written backdated and the day marked; the credit line gains the
# tail, and with no credit line to carry it the scan gets a line of its own.
EXPORTED_DAY_TAIL = "; день {date} уже вивантажено - позначено «змінено після вивантаження»"
EXPORTED_DAY_LINE = (
    "Скан {serial} записано на {at} {date} ({name}); пристрій надіслав о {sent}; "
    "день уже вивантажено - позначено «змінено після вивантаження»"
)
EXPORTED_DAY_REASON = "скан {serial} із черги пристрою на {at} - змінено після вивантаження"
READY_REPEAT = "Виріб уже готовий о {time} - повторний тест можливий через {minutes} хв"
# The refusals a queued scan may be meeting only because its previous stage is
# still in another device's queue («СК-20», `scan_replay.ChainWaitError`).
# «ЗВ-3»: a packing scan may wait on a «ВТК» verdict still in the testing
# bench's queue, so the testing refusal is one of them.
CHAIN_REFUSALS = frozenset({NOT_ASSEMBLED, NOT_WELDED, NOT_SOLDERED, NOT_TESTED})
# «ЗВ-0a»: the sentence for a pack short of the stage a table requires.
_MISSING_STAGE = {
    "assembled": NOT_ASSEMBLED,
    "welded": NOT_WELDED,
    "soldered": NOT_SOLDERED,
    "ready": NOT_TESTED,
}
# A pack already past this table that skipped its stage, unticked on the route:
# there is no earlier scan to name, so the sentence says where the pack is.
PASSED_ON = "Цей виріб уже пройшов далі - зараз він «{stage}»."

TESTING_NEEDS_VERDICT = (
    "Це стіл ВТК: скан на екрані столу записує «Готово», а для браку спершу натисніть «Брак»."
)
VERDICT_ONLY_AT_TESTING = "Результат перевірки ставлять лише на столі ВТК - це стіл «{label}»."
MINT_ONLY_AT_ASSEMBLY = "Номери виробів друкують лише на столі складання - це стіл «{label}»."
# Batch «КЯ-1» (25.10.2026): «Брак» at a work table. The testing bench gives
# its defect as a verdict on its own screen -- «Брак» first, then the scan
# («СК-15», 29.10.2026) -- so its own button is named; a stage the table could
# not have received the pack from is refused with the ones it can.
FLOOR_DEFECT_AT_TESTING = (
    "На столі ВТК брак ставлять на екрані столу: спершу «Брак», потім скан виробу."
)
FLOOR_DEFECT_STAGE = (
    "На цьому столі етап браку - лише: {allowed}. Виберіть етап, на якому пакет зіпсували."
)
FLOOR_DEFECT_PAST_TABLE = (
    "Пакет {serial} уже пройшов цей стіл - брак ставить стіл, на якому пакет зараз, "
    "а після ВТК - ВТК або панель «Виробництво»."
)
FLOOR_DEFECT_NOT_REACHED = (
    "Пакет {serial} ще не пройшов етап «{stage}» - виберіть етап, який він уже пройшов."
)
FLOOR_DEFECT_DONE = "Брак записано: {serial}, {reason}, етап {stage}. Пакет - на полицю браку."
FLOOR_DEFECT_NO_REASON = "без причини"
# Batch «КЯ-7» (25.10.2026): the holder frees the table by their own badge, in
# two scans — one beep never frees a table, so a double read cannot either.
BADGE_HELD = "Ви вже за цим столом. Щоб звільнити стіл - скануйте бейдж ще раз протягом 15 с."
BADGE_RELEASED = "Стіл «{label}» звільнено."
INACTIVE_BATTERY = (
    "Картку «{name}» знято з виробництва. Виберіть іншу батарею або поверніть картку в довіднику."
)
QUANTITY_RANGE = "Кількість етикеток - від 1 до 200 за раз."
TABLE_TAKEN = "Ваш стіл зайняв інший працівник. Відскануйте код столу ще раз."
# What the wall says when the table changed hands between the page it drew
# and the button somebody pressed on it.
TABLE_CHANGED_HANDS = "За столом тепер {name}. Оновіть сторінку і надрукуйте знову."
# «Ж-15c»: the same when the newcomer is masked for the wall, which has no reader.
TABLE_CHANGED_HANDS_NAMELESS = "За столом тепер інша людина. Оновіть сторінку і надрукуйте знову."
TABLE_FREED = "Стіл уже нікому не закріплений. Оновіть сторінку і надрукуйте знову."

# The pick by order («У-4», 02.10.2026). `both` until the owner says
# «лише замовлення»; the two words are `ck_production_settings_pick_mode`'s.
PICK_MODES = ("both", "order")
PICK_MODE_UNKNOWN = (
    "Режим вибору на збиранні - «за замовленням і за виробом» або «лише за замовленням»"
)
# «ДР-7» (P-176 D5): the number a run by order offers first, and its bounds --
# `ck_production_settings_label_run_default_quantity`'s, and its sentence.
LABEL_RUN_DEFAULT_MIN = 1
LABEL_RUN_DEFAULT_MAX = 200
LABEL_RUN_DEFAULT_OUT_OF_RANGE = "Кількість етикеток спочатку - від 1 до 200."
ORDER_NOT_PLACED = "Замовлення № {n} вже відвантажено або скасовано"
NO_SUCH_ORDER = "Замовлення не знайдено - оновіть список замовлень"
ITEM_NOT_IN_ORDER = (
    "У замовленні № {n} немає виробу «{name}» - виберіть позицію зі списку замовлення"
)
ORDERS_ONLY = (
    "Друк лише за замовленням: виберіть замовлення у списку «Замовлення» на екрані столу складання"
)
# «У-8» (the owner's note on card «В-116», 16.11.2026: once enough is printed,
# say the order is closed and whom to ask — the shift lead or the senior):
# the print by an order stops at the order's quantity. `code` is what the
# station branches on — a full order closes its card, an over-large run is
# only said on it.
ORDER_ITEM_FULL = (
    "Замовлення № {n} закрито для друку: «{name}» надруковано повністю - {q} з {q}. "
    "Потрібно більше - зверніться до керівника зміни або старшого."
)
ORDER_ITEM_FULL_CODE = "order_item_full"
RUN_OVER_ORDER = (
    "Замовленню № {n} потрібно ще {r} шт. «{name}» - більше за ним не друкуємо. "
    "Надрукуйте {r} або зверніться до керівника зміни чи старшого."
)
RUN_OVER_ORDER_CODE = "run_over_order"
NO_SUCH_RUN = "Такого запуску друку немає."
RUN_ALREADY_WHOLE = "Цей запуск уже завершено - ненадрукованих етикеток немає."
NOTHING_PRINTED = "Жодної етикетки не надруковано. {cause} Номери не створено - спробуйте ще раз."
RANGE_TOO_LONG = "Проміжок довший за {days} днів. Виберіть коротший проміжок або відкрийте два."
TOO_MANY_LABELS = "За один раз можна взяти не більше {limit} етикеток. Розділіть на кілька разів."
# «П-8» (owner, 19.09.2026): «нужно добавить и мягкое списание и твердое».
# Two acts over the same paper, and the sentences keep them apart. The soft one
# is a habit at the end of a shift and says where the number comes back from;
# the hard one is a decision nobody can undo and says so before it is taken.
DISCARD_TOO_OLD = (
    "Викинути можна лише за сьогодні або вчора. "
    "Давніші етикетки повертає або списує бригадир у панелі."
)
DISCARD_NOTHING = "Невикористаних етикеток тут немає - викидати нічого."
DISCARD_COUNT_CHANGED_PHONE = (
    "Кількість змінилася: невикористаних етикеток зараз {found}, а не {expected} - "
    "одну щойно відсканували. Оновіть екран і спробуйте ще раз."
)
DISCARD_COUNT_CHANGED = (
    "Кількість змінилася: зараз невикористаних етикеток {found}, а не {expected}. "
    "Відкрийте ще раз і підтвердіть."
)
RESTORE_NOTHING = "Ці номери не у «Викинутих» - повертати нічого."
ERASE_NOTHING = (
    "Стирати нічого: у цьому проміжку немає етикеток, які викинули "
    "понад {days} днів тому і жодного разу не сканували.{next_one}"
)
ERASE_NEXT_ONE = " Найстарішу з них можна буде стерти {date}."
ERASE_RANGE_TOO_YOUNG = (
    "У цьому проміжку є етикетки, викинуті менш як {days} днів тому - їх ще не можна "
    "стерти. Звузьте проміжок до {date} або зачекайте."
)
ERASE_COUNT_CHANGED = (
    "Кількість змінилася: стерти зараз можна {found} етикеток, а не {expected}. "
    "Відкрийте ще раз і підтвердіть."
)
UNKNOWN_DEFECT_REASON = "Причини браку «{reason}» немає в довіднику. Виберіть причину зі списку."
UNKNOWN_DEFECT_STAGE = "Етапу браку «{stage}» немає в списку. Виберіть етап зі списку."
REWORK_ONLY_DEFECT = "На повторний прохід відкривають лише виріб у браку."
SCRAP_ONLY_DEFECT = "Списати можна лише виріб у браку."
# «Зарахувати іншому» («КЯ-4»).
RECREDIT_EVENT_NOT_FOUND = "Такого сканування немає. Оновіть сторінку виробу."
RECREDIT_NOT_WORK = "Зарахувати іншому можна лише сканування роботи. Передрук етикетки - не робота."
RECREDIT_PERSON_NOT_FOUND = (
    "Цю людину не можна зарахувати: її немає серед тих, хто працює зараз "
    "(картку архівовано або вона ще не вийшла)."
)
RECREDIT_SAME_PERSON = "Це сканування вже зараховано цій людині."
RECREDIT_REASON_SHORT = "Напишіть причину виправлення - щонайменше 5 символів."
RECREDIT_REASON_LONG = "Причина виправлення - не довше 300 символів."
RECREDIT_SELF = "Зарахувати скан собі не можна - попросіть іншого, хто виправляє облік."
RECREDIT_PAID_DAY = "{day} у {name} вже оплачено - виправлення змінило б оплачений день."
CORRECTION_OFF_SECTION = (
    "{name} - не ваша дільниця; виправлення робить бригадир або керівник зміни."
)
# «КЯ-17»: a nobody's scan has no «before» side to reach, so it is the
# senior's only by its stage -- his trade's stage, never another's, and
# assembly and «ВТК» (no post of their own) never.
RECREDIT_NOBODYS_OTHER_TRADE = (
    "Нічий скан не з вашої дільниці: зарахувати його може старший тієї дільниці або керівник зміни"
)
RECREDIT_NOBODYS_SHARED_STAGE = (
    "Нічий скан збирання чи ВТК зараховує лише керівник зміни або директор"
)
WORKPLACE_LABEL_EMPTY = "Вкажіть назву столу."
WORKPLACE_LABEL_LONG = "Назва столу - не довше 80 символів."
WORKPLACE_NOT_FOUND = "Стіл не знайдено. Оновіть сторінку."
PRINTER_NOT_FOUND = "Такого принтера немає - оберіть принтер зі списку."
PRINTER_NOT_AGENT = (
    "Принтер «{label}» підключений до сервера по USB. Столу призначають принтер "
    "з агентом на ПК столу або мережевий принтер."
)
TABLE_PRINTS_NOTHING = (
    "Стіл «{label}» не друкує етикеток виробів - власний принтер ставлять столу збирання."
)
NO_SUCH_PAGE = "Аркуша {page} немає - усього {pages}. Відкрийте аркуш зі списку столів."
NOT_BOUND = "Ви не закріплені за жодним столом. Відскануйте QR столу своїм телефоном."
PHONE_NOT_ASSEMBLY = "Стіл «{label}» не збирає пакети - етикетки друкують лише за столом збирання."
NOT_YOUR_UNIT = "Цей виріб друкували не ви - передрукувати може лише той, хто його зробив."
NO_LABEL_PRINTER = (
    "Принтер для етикеток виробів не налаштовано. "
    "Попросіть директора призначити принтер у розділі «Принтери»."
)
# «ПГ-1», P-168 D2: the station header strip's one line for the same two states.
NO_LABEL_PRINTER_SHORT = "Принтер: не налаштовано"
UNREACHABLE_SHORT = "Принтер: немає зв'язку"
# «Р-27t»: the same two on one line with their repair, for a short station screen.
NO_LABEL_PRINTER_FOLDED = "Принтер етикеток не налаштовано - попросіть директора призначити"
UNREACHABLE_FOLDED = "Принтер не відповідає - перевірте його живлення і мережевий кабель"
# The refusal a person outside a table's list reads on both doors -- the phone
# scanning the sticker and the PIN keypad at the table. It names the posts the
# foreman allowed, the post the person wears, and the two ways out: ask for the
# table to be opened, or take another one. A refusal that named only the rule
# would send him looking for somebody who could explain it.
TABLE_RESTRICTED = (
    "За столом «{label}» працюють лише: {allowed}. Ваша посада - «{post}». "
    "Бригадир може відкрити стіл для вас у панелі («Столи» → «Хто працює за столом») "
    "або оберіть інший стіл."
)
# The day plan («И-6d»): the board's table card names who may sit here today.
# Both name the leader who can change it, because the person standing at the
# table cannot -- and a refusal that named only the rule would send him looking.
TABLE_RESERVED = "Стіл «{label}» сьогодні закріплено за {names} - зверніться до керівника зміни"
TABLE_RESERVED_POSTS = "Стіл «{label}» сьогодні лише для: {posts} - зверніться до керівника зміни"
# «Я-4»: the table's own card names nobody, and its zone on the hall's scheme
# names the posts it is for («Посади за замовчуванням»).
TABLE_ZONE_POSTS = "Зона «{zone}» сьогодні лише для: {posts} - зверніться до керівника зміни"
# A reserved table somebody already holds: no «Пересісти сюди» here, the move
# is the shift lead's -- the panel's seat, or the day's plan, which reaches the
# table in seconds. The owner's word of 11.10.2026 (badges deferred).
TABLE_RESERVED_OCCUPIED = (
    "За столом «{label}» зараз працює {name} (з {since}). "
    "Пересадити може керівник зміни - з панелі або з плану на день"
)
RESERVED_NOBODY = "іншою людиною"
# The same refusal when the holder is hidden, or archived and not yet released
# («И-6j», «В-29»): no name and no time, in the `SEAT_NOBODY` style -- naming
# them would tell whoever scanned who sits there unseen.
TABLE_RESERVED_OCCUPIED_NAMELESS = (
    "Стіл «{label}» зайнятий. Пересадити може керівник зміни - з панелі або з плану на день"
)
# The cabinet's table list («П-10») names nobody the plan reserves a table for;
# the single table's `/bind` refusal keeps the names («И-6» review).
TABLE_RESERVED_LIST = "Стіл закріплено за іншою людиною"
# What «{post}» reads for a card whose post was never filled in. It is not
# «Без посади» -- the archive's word for somebody who has left; this one is
# standing at a bench right now, and the gap is the dictionary's to close.
NO_POST = "не вказана"
UNKNOWN_POST = "Посади «{code}» немає в довіднику. Оберіть посаду зі списку."
# A table created on the hall plan before anybody decided its place in the
# flow, with nobody standing at it: the stage cannot be read off the table and
# cannot be read off a person either. Two repairs, because either one works --
# take the table, or give the table a stage.
TABLE_KIND_UNSET_UNBOUND = (
    "За столом «{label}» етап не задано, і за ним ніхто не закріплений. "
    "Відскануйте QR столу своїм телефоном або попросіть бригадира задати етап цьому столу."
)
# The same table with somebody at it whose post scans nothing -- a packer, an
# assembler, a trainee whose trade nobody has decided. His post is named, not
# blamed: the repair is the foreman's either way.
POST_HAS_NO_STAGE = (
    "Посада «{post}» не має етапу сканування. Оберіть стіл, де етап задано, "
    "або попросіть бригадира задати етап столу «{label}»."
)

# What the phone says about the machine it is about to print on. The three
# other words are `print_agent_service`'s own probe states, so the tab and the
# panel's printer card name one state one way.
PRINTER_READY = "ok"
PRINTER_NONE = "none"


class _SamePassError(Exception):
    """The unit already passed this stage in its current pass: the duplicate case."""

    def __init__(self, stage: str):
        super().__init__(stage)
        self.stage = stage


# =============================================================================
# Shapes (the contract's, one function each)
# =============================================================================


def _iso(value: datetime | None) -> str | None:
    """Every time this module sends, in Kyiv.

    A value written a moment ago is still the Python one (+03:00) and a value
    read back from Postgres arrives in UTC; the same instant spelled two ways
    would make a repeated read of an unchanged binding look like a change.
    """
    return to_kyiv(value).isoformat() if value is not None else None


def workplace_dict(workplace: Workplace) -> dict[str, Any]:
    return {
        "id": workplace.id,
        "code": workplace.code,
        "station_kind": workplace.station_kind,
        "label_uk": workplace.label_uk,
        "is_active": workplace.is_active,
        # «Я-19» D1/D8: when the table first worked; NULL is «never», and a
        # table that never worked may change its code and be deleted outright.
        "first_on_at": _iso(workplace.first_on_at),
        "can_delete": workplace.first_on_at is None,
        # NULL is «anyone», which is what every table says until a foreman
        # narrows one; the panel draws the list, the station screen draws the
        # labels, and both read this one key.
        "allowed_posts": workplace.allowed_posts,
    }


def switch_on(workplace: Workplace) -> bool:
    """Switch a table on and remember the first time («Я-19» D1); True when it was off.

    Every door that turns a table on comes through here -- the panel's switch,
    a device put on it (D2), a sticker printed for it -- so `first_on_at` is
    stamped once, by whichever came first, and the schema's
    `ck_workplaces_first_on` never meets an undated table that is on.
    """
    was_off = not workplace.is_active
    workplace.is_active = True
    if workplace.first_on_at is None:
        workplace.first_on_at = now_kyiv()
    return was_off


def _workplace_ref(workplace: Workplace) -> dict[str, str]:
    return {"code": workplace.code, "label_uk": workplace.label_uk}


def bound_worker_dict(
    binding: WorkplaceBinding, worker: Worker, photo_version: int | None
) -> dict[str, Any]:
    """Who holds a table, as the station, the phone and the panel draw them.

    Never the payroll number («И-6h», 23.10.2026): it is half of the table-PIN
    login (`station_pin.authenticate`) and is issued in sequence, and a kiosk
    or a colleague's phone has no use for it. A phone recognises its own seat
    by `worker_id` against the `worker_pk` its `/auth/check` answered.

    `seat_id` is the sitting itself, the binding's own number («Ж-15c»): a
    screen compares two answers by it and names by it whom it drew
    (`expected_seat_id`), so none of them needs the person's id for that.
    """
    return {
        "seat_id": binding.id,
        "worker_id": worker.id,
        "full_name": worker.full_name,
        "post_label": post_label(worker.specialization) or None,
        "photo_version": photo_version,
        "bound_at": _iso(binding.bound_at),
    }


def battery_dict(battery: BatteryConfig) -> dict[str, Any]:
    return {
        "id": battery.id,
        "name": battery.name,
        "display_name": battery.display_name,
        # «КЯ-18»: today -- a station draws the norm it counts down now, the
        # column's cache of the row in force today (`services/battery_norms.py`).
        "norm": battery.norm,
        "norm_weld": battery.norm_weld,
        # «Ж-8»: the colour the card is drawn in, {bg, fg} or None.
        "color": color_of(battery),
    }


def battery_card(battery: BatteryConfig, media: dict[str, str | None]) -> dict[str, Any]:
    """What a person checks a pack against («У-4», 02.10.2026).

    The article, the cell the box on the bench names, the S×P scheme the holder
    is counted by, and the digests of the photo and the model — the catalogue's
    `media` shape, so the screen builds the same `?v=` URLs the panel does.
    """
    return {
        "id": battery.id,
        "name": battery.name,
        "display_name": battery.display_name,
        "cell_code": battery.cell_code,
        "cells_series": battery.cells_series,
        "cells_parallel": battery.cells_parallel,
        "media": media,
        # «Ж-8»: the scan tile draws the model in this colour.
        "color": color_of(battery),
    }


async def battery_cards(db: AsyncSession, batteries: Iterable[BatteryConfig]) -> dict[int, Any]:
    """battery id → its card, with one media query for all of them."""
    rows = list(batteries)
    versions = await catalog_media_service.versions_for(db, "battery", [b.id for b in rows])
    return {b.id: battery_card(b, catalog_media_service.media_block(versions, b.id)) for b in rows}


def unit_view(unit: BatteryUnit, battery_name: str) -> dict[str, Any]:
    return {
        "id": unit.id,
        "serial": unit.serial,
        "battery_id": unit.battery_id,
        "battery_name": battery_name,
        "current_stage": unit.current_stage,
        "rework_pass": unit.rework_pass,
        "defect_reason": unit.defect_reason,
        "defect_stage": unit.defect_stage,
        "created_at": _iso(unit.created_at),
    }


def _event_dict(
    event: StageEvent,
    serial: str,
    battery_name: str,
    worker_name: str | None,
    workplace_code: str | None,
) -> dict[str, Any]:
    return {
        "id": event.id,
        "serial": serial,
        "battery_name": battery_name,
        "stage": event.stage,
        "pass_no": event.pass_no,
        "worker_id": event.worker_id,
        "worker_name": worker_name,
        "workplace_code": workplace_code,
        "scanned_at": _iso(event.scanned_at),
        "source": event.source,
        "defect_reason": event.defect_reason,
        "defect_stage": event.defect_stage,
    }


async def event_views(
    db: AsyncSession,
    *conditions: ColumnElement[bool],
    limit: int | None = None,
    newest_first: bool = False,
) -> list[dict[str, Any]]:
    """ScanEvent rows matching `conditions`, oldest first unless asked otherwise.

    `outerjoin` for the person and the table: both are SET NULL pointers, and a
    scan whose worker card was deleted or whose table was renamed away is still
    a scan. Ordered by (scanned_at, id) so two events in one second keep the
    order they were written in.
    """
    order = (
        (StageEvent.scanned_at.desc(), StageEvent.id.desc())
        if newest_first
        else (StageEvent.scanned_at, StageEvent.id)
    )
    stmt = (
        select(StageEvent, BatteryUnit.serial, BatteryConfig.name, Worker.full_name, Workplace.code)
        .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
        .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
        .outerjoin(Worker, Worker.id == StageEvent.worker_id)
        .outerjoin(Workplace, Workplace.id == StageEvent.workplace_id)
        .where(*conditions)
        .order_by(*order)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await db.execute(stmt)).all()
    return [
        _event_dict(event, serial, battery_name, worker_name, code)
        for event, serial, battery_name, worker_name, code in rows
    ]


# =============================================================================
# Lookups
# =============================================================================


def _constraint_name(exc: IntegrityError) -> str:
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None) or ""


async def _workplace(db: AsyncSession, code: str) -> Workplace:
    """The table a code names, or the contract's 404. Codes are stored lower-case."""
    wanted = (code or "").strip()
    workplace = (
        await db.execute(select(Workplace).where(Workplace.code == wanted.lower()))
    ).scalar_one_or_none()
    if workplace is None:
        raise NotFoundError(UNKNOWN_WORKPLACE.format(code=wanted))
    return workplace


async def _active_workplace(db: AsyncSession, code: str) -> Workplace:
    workplace = await _workplace(db, code)
    if not workplace.is_active:
        raise ConflictError(INACTIVE_WORKPLACE.format(label=workplace.label_uk))
    return workplace


async def _clean_posts(db: AsyncSession, posts: list[str] | None) -> list[str] | None:
    """The post codes a foreman may narrow a table to, or None for «anyone».

    The empty list is stored as NULL: two spellings of «anyone» is one spelling
    too many for a column three screens read, and the CHECK-less array would
    keep both.

    The dictionary is consulted here and nowhere else. The column carries no
    foreign key on purpose (`models.Workplace.allowed_posts`), because a post
    retired next month must keep refusing outsiders until a person edits the
    list -- but a code being typed in TODAY is answered by a person who can fix
    it, so this is where a typo and a retired post are caught.
    """
    if posts is None:
        return None
    wanted = [code.strip() for code in posts if code and code.strip()]
    if not wanted:
        return None

    rows = (
        await db.execute(
            select(Specialization.code, Specialization.label_uk, Specialization.is_retired).where(
                Specialization.code.in_(wanted)
            )
        )
    ).all()
    known = {str(code): (str(label), bool(retired)) for code, label, retired in rows}
    seen: list[str] = []
    for code in wanted:
        if code not in known:
            raise ValidationError(UNKNOWN_POST.format(code=code))
        label, retired = known[code]
        if retired:
            raise ValidationError(RETIRED_POST.format(label=label))
        if code not in seen:
            seen.append(code)
    return seen


def _posts_said(posts: list[str] | None) -> str:
    """The journal's clause for an access change, in the words a person reads."""
    if not posts:
        return "доступ: будь-хто"
    return "доступ: " + ", ".join(post_label(code) for code in posts)


async def _post_facts(db: AsyncSession, code: str | None) -> tuple[bool, list[str]]:
    """What the dictionary says about one post: is it a trainee post, and feeding what.

    One row, not the whole table: `foreman.py:433-444` reads every post at once
    because it answers for a roster; both callers here answer for the one
    person standing at one table. A code with no dictionary row -- an orphan
    free-text value on an old card -- reads as «not a trainee, feeding
    nothing», which is what it is.
    """
    if not code:
        return False, []
    row = (
        await db.execute(
            select(Specialization.is_trainee, Specialization.trainee_next_posts).where(
                Specialization.code == code
            )
        )
    ).one_or_none()
    if row is None:
        return False, []
    return bool(row.is_trainee), list(row.trainee_next_posts or [])


async def _effective_kind(
    db: AsyncSession, workplace: Workplace, worker: Worker | None
) -> str | None:
    """Which stage this table records right now -- its own, or its occupant's trade.

    The stored kind always wins: it is what a foreman set, and a welder sent to
    a soldering bench for a morning solders there. Only a table whose kind was
    never set -- a bench created on the hall plan before anybody decided its
    place in the flow -- asks the person, and then the post's group on its
    dictionary card answers («Л-2a»; `services.post_roles.post_trade`).

    Assembly and testing never come from a post, so a kind-less table neither
    mints nor gives a verdict; both of those read the stored kind directly and
    are untouched by this function.
    """
    if workplace.station_kind is not None:
        return workplace.station_kind
    if worker is None:
        return None
    trade = await post_trade(db, str(worker.specialization or ""))
    return trade.production_role if trade is not None else None


def _no_stage_refusal(workplace: Workplace, worker: Worker | None) -> str:
    """Why this table records nothing, in the words of whichever cause it is.

    The first branch is a guard against schema drift and nothing else since
    «П-1» (20.09.2026): all four values `ck_workplaces_station_kind` admits now
    record something — assembly, welding and soldering through `_SCAN_STAGE`,
    testing through its own verdict branch — so a table that reaches this line
    with a stored kind carries one the database should have refused. It stays
    because deleting it would send such a table to the «етап не задано»
    sentence, which names a repair that would not repair it.
    """
    if workplace.station_kind is not None:
        return NO_STAGES_HERE.format(label=workplace.label_uk)
    if worker is None:
        return TABLE_KIND_UNSET_UNBOUND.format(label=workplace.label_uk)
    return POST_HAS_NO_STAGE.format(
        post=post_label(worker.specialization) or NO_POST, label=workplace.label_uk
    )


async def _assert_may_take(db: AsyncSession, worker: Worker, workplace: Workplace) -> None:
    """Refuse a person the foreman has not admitted to this table.

    NULL and the empty array both mean «anyone», which every table means until
    somebody narrows one -- so the ordinary case leaves before a query is run
    and the plant pays nothing for a rule nobody has used yet.

    A trainee is read through `trainee_next_posts`, the way
    `foreman_service._trade_posts` reads it (`:188-200`): a trainee whose trade
    nobody has decided yet belongs at every bench, and one already pointed at
    the trade this table wants is admitted on that code rather than on the
    trainee post he still wears -- otherwise a foreman would have to list every
    trainee post beside every trade, and a post created next month would be
    refused at a table that was meant to admit it.

    The refusal is a 409 and not a 403 on purpose: both doors print a
    conflict's `detail` as it is, and the phone's 403 branch says «this
    telephone is not on the factory network» -- the wrong sentence for the
    right post at the wrong bench.
    """
    allowed = workplace.allowed_posts
    if not allowed:
        return

    code = worker.specialization
    if code and code in allowed:
        return

    is_trainee, next_posts = await _post_facts(db, code)
    refusal = table_refusal(workplace, code, is_trainee, next_posts)
    if refusal is not None:
        raise ConflictError(refusal)


def table_refusal(
    workplace: Workplace, post: str | None, is_trainee: bool, next_posts: list[str]
) -> str | None:
    """The «О-4» rule without a query: why this post may not take this table, or None.

    `_assert_may_take` asks it for the one table a person is binding to, and
    the cabinet's table list («П-10») for every table at once with the post
    facts read a single time -- so the list can never admit a table the bind
    then refuses, or grey out one it would accept.
    """
    allowed = workplace.allowed_posts
    if not allowed:
        return None
    if post and post in allowed:
        return None
    if is_trainee and (not next_posts or any(code in allowed for code in next_posts)):
        return None
    return TABLE_RESTRICTED.format(
        label=workplace.label_uk,
        allowed=", ".join(post_label(code) for code in allowed),
        post=post_label(post) or NO_POST,
    )


def plan_refusal(
    workplace: Workplace,
    rule: day_plan.Rule | None,
    worker: Worker,
    is_trainee: bool,
    next_posts: list[str],
    names: dict[int, str],
) -> str | None:
    """The day plan's rule without a query («И-6d»): why this person may not sit here today.

    `people` first -- the common case, one named person per table -- then
    `posts`, read the way «О-4» reads `allowed_posts`: a trainee of no decided
    trade belongs at every bench, one heading for an admitted trade is
    admitted on it. `names` are the full names of the people the card names;
    one gone from the books since reads as «іншою людиною». Posts that are the
    zone's default («Я-4») refuse in the zone's name.
    """
    if rule is None or not rule.reserved:
        return None
    if rule.people and worker.id not in rule.people:
        listed = [names[pid] for pid in rule.people if pid in names]
        return TABLE_RESERVED.format(
            label=workplace.label_uk,
            names=day_plan.names_joined(listed) if listed else RESERVED_NOBODY,
        )
    if rule.posts:
        post = worker.specialization
        admitted = (post is not None and post in rule.posts) or (
            is_trainee and (not next_posts or any(code in rule.posts for code in next_posts))
        )
        if not admitted:
            posts = ", ".join(post_label(code) for code in rule.posts)
            if rule.from_zone:
                return TABLE_ZONE_POSTS.format(
                    zone=rule.frame_label or workplace.label_uk, posts=posts
                )
            return TABLE_RESERVED_POSTS.format(label=workplace.label_uk, posts=posts)
    return None


async def _planned_names(db: AsyncSession, ids: Iterable[int]) -> dict[int, str]:
    wanted = set(ids)
    if not wanted:
        return {}
    rows = (
        await db.execute(
            select(Worker.id, Worker.full_name).where(
                Worker.id.in_(wanted), *day_plan.on_the_floor()
            )
        )
    ).all()
    return {int(row.id): str(row.full_name) for row in rows}


async def _assert_plan_admits(
    db: AsyncSession, worker: Worker, workplace: Workplace, occupant: WorkplaceBinding | None
) -> None:
    """Refuse a seat today's plan does not allow («И-6d»), for every door but the foreman's.

    Two refusals by the rule (`plan_refusal`), then a third for a reserved
    table somebody already holds: nobody displaces at a reserved table by his
    own scan. The leader's ways stay open -- the panel's seat (`seated_by`
    skips this function) and the day's plan, which reaches the table the
    moment it is saved.

    A zone's default posts («Я-4») refuse with their own code and reserve
    nothing: the zone says which trade sits there, not who, so the usual
    displace stays open to a person of that trade.
    """
    rule = await day_plan.rule_for(db, workplace.id, today_kyiv())
    if rule is None or not rule.reserved:
        return
    is_trainee, next_posts = (
        await _post_facts(db, worker.specialization) if rule.posts else (False, [])
    )
    names = await _planned_names(db, rule.people)
    refusal = plan_refusal(workplace, rule, worker, is_trainee, next_posts, names)
    if refusal is not None:
        raise ConflictError(
            refusal, code="table_zone_posts" if rule.from_zone else "table_reserved"
        )
    if rule.from_zone:
        return
    # «И-6» review: the refusal guards the plan's own people. A named person
    # arriving at his table while somebody the plan does not name sits there
    # takes the ordinary «Пересісти сюди» path with its warning.
    if (
        occupant is not None
        and occupant.worker_id is not None
        and (occupant.worker_id in rule.people or worker.id not in rule.people)
    ):
        holder = await db.get(Worker, occupant.worker_id)
        if holder is not None and is_masked_for(worker, holder):
            raise ConflictError(
                TABLE_RESERVED_OCCUPIED_NAMELESS.format(label=workplace.label_uk),
                code="table_reserved_occupied",
            )
        since = to_kyiv(occupant.bound_at)
        raise ConflictError(
            TABLE_RESERVED_OCCUPIED.format(
                label=workplace.label_uk,
                name=holder.full_name if holder is not None else RESERVED_NOBODY,
                since=since.strftime("%H:%M") if since else "-",
            ),
            code="table_reserved_occupied",
        )


async def _active_workplace_by_id(db: AsyncSession, workplace_id: int | None) -> Workplace:
    """The same check for a table a stored row points at rather than names.

    `label_runs.workplace_id` is SET NULL, so a table deleted since the run
    leaves the run standing with nowhere to print: that is a 404 about the run,
    not a crash about a missing row.
    """
    workplace = await db.get(Workplace, workplace_id) if workplace_id is not None else None
    if workplace is None:
        raise NotFoundError(NO_SUCH_RUN)
    if not workplace.is_active:
        raise ConflictError(INACTIVE_WORKPLACE.format(label=workplace.label_uk))
    return workplace


def _clean_serial(text: str) -> str:
    """The ten digits a wedge scanner typed, or the contract's 422.

    Stripped first: the scanner ends every read with a newline, and a phone
    keyboard's autocorrect adds spaces.
    """
    serial = (text or "").strip()
    if not SERIAL_RE.fullmatch(serial):
        raise ValidationError(MALFORMED_SERIAL)
    if not serial_is_wellformed(serial):
        raise ValidationError(BAD_CHECK_DIGIT.format(serial=serial))
    return serial


async def _unit_for_update(db: AsyncSession, serial: str) -> BatteryUnit:
    """The pack a serial names, row-locked until the transaction ends.

    The lock serialises two stations scanning the same pack at once: the second
    waits, then reads the stage the first one wrote. `populate_existing` so a
    unit already in the session is refreshed by the locking read rather than
    handed back as it was before the other transaction committed.
    """
    clean = _clean_serial(serial)
    unit = (
        await db.execute(
            select(BatteryUnit)
            .where(BatteryUnit.serial == clean)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if unit is None:
        erased = (
            await db.execute(
                select(ErasedLabel.erased_at, ErasedLabel.erased_by_name).where(
                    ErasedLabel.serial == clean
                )
            )
        ).first()
        if erased is not None:
            erased_at, erased_by_name = erased
            raise ConflictError(
                ERASED_SERIAL.format(
                    serial=clean,
                    date=to_kyiv(erased_at).strftime("%d.%m"),
                    name=erased_by_name,
                )
            )
        raise NotFoundError(UNKNOWN_SERIAL.format(serial=clean))
    return unit


async def _battery_name(db: AsyncSession, battery_id: int) -> str:
    name = (
        await db.execute(select(BatteryConfig.name).where(BatteryConfig.id == battery_id))
    ).scalar_one()
    return str(name)


async def _open_binding_at(db: AsyncSession, workplace_id: int) -> WorkplaceBinding | None:
    """Who holds a table now, read without a lock (a bind locks through `_open_bindings_locked`)."""
    stmt = select(WorkplaceBinding).where(
        WorkplaceBinding.workplace_id == workplace_id, WorkplaceBinding.released_at.is_(None)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _open_binding_of(
    db: AsyncSession, worker_id: int, *, lock: bool = False
) -> WorkplaceBinding | None:
    stmt = select(WorkplaceBinding).where(
        WorkplaceBinding.worker_id == worker_id, WorkplaceBinding.released_at.is_(None)
    )
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


async def _open_bindings_locked(
    db: AsyncSession, workplace_id: int, worker_id: int
) -> tuple[WorkplaceBinding | None, WorkplaceBinding | None]:
    """The table's open binding and the worker's own, locked in one statement.

    One statement in id order, never two (review of 11.09.2026): two workers
    swapping tables at the same moment each need both rows, and taken one at a
    time each held the row the other wanted next — a deadlock Postgres broke by
    aborting one phone with a 500. Locked in one order, the second waits, then
    reads both rows closed. `populate_existing` so a row already in the session
    is refreshed by the locking read. One row can be both: he holds this table.
    """
    rows = (
        (
            await db.execute(
                select(WorkplaceBinding)
                .where(
                    WorkplaceBinding.released_at.is_(None),
                    or_(
                        WorkplaceBinding.workplace_id == workplace_id,
                        WorkplaceBinding.worker_id == worker_id,
                    ),
                )
                .order_by(WorkplaceBinding.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    occupant = next((row for row in rows if row.workplace_id == workplace_id), None)
    own = next((row for row in rows if row.worker_id == worker_id), None)
    return occupant, own


async def _photo_version(db: AsyncSession, worker_id: int) -> int | None:
    version = (
        await db.execute(select(WorkerPhoto.version).where(WorkerPhoto.worker_id == worker_id))
    ).scalar_one_or_none()
    return int(version) if version is not None else None


def _sitter_for(
    viewer: Worker | None, binding: WorkplaceBinding, worker: Worker, photo_version: int | None
) -> dict[str, Any]:
    """The BoundWorker as `viewer` reads him -- None for a station screen, which has no person.

    A hidden or archived holder reaches him through `core.stealth.mask_person`
    («И-6j»): «приховано» with no id, no post and no photo. `seat_id` stays, so
    the table reads as taken («Ж-15c»).
    """
    if is_masked_for(viewer, worker):
        return {
            "seat_id": binding.id,
            **mask_person(viewer, worker),
            "bound_at": _iso(binding.bound_at),
        }
    return bound_worker_dict(binding, worker, photo_version)


async def _bound_worker(
    db: AsyncSession, binding: WorkplaceBinding | None, viewer: Worker | None
) -> dict[str, Any] | None:
    """The BoundWorker for an open binding, or None when nobody is behind it.

    A binding whose worker card was deleted (SET NULL) names nobody; the table
    reads as free. Named or masked for `viewer` by `_sitter_for`.
    """
    if binding is None or binding.worker_id is None:
        return None
    worker = await db.get(Worker, binding.worker_id)
    if worker is None:
        return None
    return _sitter_for(viewer, binding, worker, await _photo_version(db, worker.id))


async def _credited_worker(db: AsyncSession, workplace_id: int) -> Worker | None:
    """Whoever holds this table right now — the person a scan here pays."""
    binding = await _open_binding_at(db, workplace_id)
    if binding is None or binding.worker_id is None:
        return None
    return await db.get(Worker, binding.worker_id)


async def _is_somebody_else(
    db: AsyncSession,
    workplace_id: int,
    sitter_id: int,
    expected_worker_id: int | None,
    expected_seat_id: int | None,
) -> bool:
    """Whether the person at this table is not the one the page was shown.

    A page names whom it drew by the sitting («Ж-15c»: `expected_seat_id`, the
    `seat_id` of the answer it drew from), and a page from before that by the
    person's id. The sitting is turned into its person here and only here, so
    the rule is the old one: the same person who sat down again since is not
    somebody else, and None asserts nothing. A sitting at another table, one
    that never was, or one whose card is deleted is nobody at this table.
    """
    if expected_worker_id is not None and sitter_id != expected_worker_id:
        return True
    if expected_seat_id is None:
        return False
    seat = await db.get(WorkplaceBinding, expected_seat_id)
    return seat is None or seat.workplace_id != workplace_id or seat.worker_id != sitter_id


def _sitting_of(
    binding: WorkplaceBinding | None, worker_id: int | None, scanned_at: datetime
) -> int | None:
    """The open sitting a scan belongs to: its sitter's, made since he sat down («Ж-15c»).

    None for a free table, for somebody else's scan and for one older than the
    sitting -- the screen then draws no person's pack («Р-27r»).
    """
    if binding is None or worker_id is None or binding.worker_id != worker_id:
        return None
    return binding.id if scanned_at >= binding.bound_at else None


def _release(binding: WorkplaceBinding, reason: str, at: datetime) -> None:
    binding.released_at = at
    binding.release_reason = reason


# What «Пристрої» says ended a table PIN's device (below).
STATION_SESSION_ENDED = "Автоматично (стіл звільнено)"


async def _end_station_sessions(db: AsyncSession, seats: Iterable[tuple[int | None, str]]) -> None:
    """Revoke the device a PIN login opened at a table, once its person no longer holds it.

    `POST /auth/station-login` leaves a 12-hour cookie in the station PC's
    browser, on a `worker_sessions` row labelled «Стіл {code}». The seat can end
    long before that — «Звільнити стіл» on the phone, a colleague taking the
    table, the move to another one, the 23:50 close — and the cookie would stay
    live on a shared PC for somebody who has walked away, with the own-PIN page
    (which asks for no old PIN) one address away. So the device ends with the
    seat (wave 3 review, 11.09.2026). The caller commits.
    """
    now = now_kyiv()
    for worker_id, code in seats:
        if worker_id is None:
            continue
        await db.execute(
            update(WorkerSession)
            .where(
                WorkerSession.worker_id == worker_id,
                # The column since «Т-1» (a badge opens the same session); the
                # label for a row written before the column existed.
                or_(
                    WorkerSession.station_code == code,
                    WorkerSession.device_label == STATION_SESSION_LABEL.format(code=code),
                ),
                WorkerSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoked_reason=STATION_SESSION_ENDED)
            .execution_options(synchronize_session=False)
        )


def _journal(
    db: AsyncSession, actor: Worker, description: str, *, about: int | None = None
) -> None:
    """One line of the plant's journal; `about` is the person it concerns («Ж-15c»)."""
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=description,
            subject_worker_id=about,
        )
    )


async def _notify(topics: Iterable[str], reason: str) -> None:
    """Signal each topic once. Called only after a commit.

    A failure here is logged and swallowed: the write has already happened,
    and the screens' refetch interval covers a lost signal.
    """
    for topic in dict.fromkeys(topics):
        try:
            await manager.notify_topic(topic, reason)
        except Exception as exc:
            logger.warning("[PRODUCTION] Topic signal %s failed: %s", topic, exc)


def _station_topic(code: str) -> str:
    return f"station:{code}"


async def table_switched(code: str) -> None:
    """Tell the table's screen and the panels that a table changed; after a commit.

    For a door outside this module that switches a table on («Я-19» D2: a
    device put on an off table).
    """
    await _notify([_station_topic(code), "production"], "workplaces")


# =============================================================================
# The transition rule
# =============================================================================


def _next_stage(
    current: str, kind: str, verdict: Verdict | None = None, route: Route = FULL_ROUTE
) -> str:
    """The stage a pack moves to when it is scanned at a table of this kind.

    The contract's table, in one place. Raises ConflictError with the refusal
    sentence, or `_SamePassError` when the pack has already passed this very stage in
    its current pass — the caller turns that into the duplicate sentence, which
    needs the earlier event's time and person. A `defect` pack may be re-tested
    freely; re-entry at welding or soldering needs the shift lead's `/rework`,
    which is what makes a genuine second weld legal and a second beep illegal.

    A `ready` pack may be re-tested too: the refusal it gets at welding and
    soldering sends it to the testing table «для повторної перевірки», so that
    table has to take it — a pack that fails a second check goes to `defect`
    like any other (11.09.2026).

    **What a table demands is the route's** («ЗВ-0a», `core.route`): the highest
    ticked stage below its own (`Route.required`), not the fixed previous one.
    A pack at or past it is taken; one short of it is refused with the
    sentence of the missing stage -- «ще не зібрано» for a `printed` pack while
    assembly is ticked, else the required stage's own. With nothing ticked
    below the table a `printed` pack is taken. All four ticked is the table as
    it always was (`tests/test_route_next_stage.py` holds a frozen copy).

    Packing («ЗВ-3») is the same rule one stage on: it requires
    `Route.required("packing")` -- «ВТК» when ticked («спершу ВТК») -- and
    takes a `ready` pack, so a pack packed already is the duplicate. A packed
    pack re-tested at «ВТК» goes back to `ready` (or `defect`) like any
    re-tested pack: it was unpacked to be checked, and is packed again after.

    Two stages never reach this function: `discarded` is refused at the door
    by `_assert_live`, which every caller runs on the locked row, because the
    sentence needs the discard's own date and person; and an assembly repeat
    is caught by `_assembly_duplicate` before the call, for the same reason —
    the table below would only see the string «assembled» twice.
    """
    if current == "scrapped":
        raise ConflictError(SCRAPPED)
    if kind == "assembly":
        if current in ("printed", "assembled"):
            return "assembled"
        if current == "defect":
            raise ConflictError(DEFECT_AT_ASSEMBLY)
        raise ConflictError(PAST_ASSEMBLY)
    if kind not in KIND_STAGE:
        raise ValueError(f"no stage is scanned at a {kind!r} workplace")
    own = KIND_STAGE[kind]
    need = route.required(kind)
    # The sentence for a pack short of what this table demands.
    short = ConflictError(_MISSING_STAGE[need] if need is not None else NOT_SOLDERED)
    if current == "printed":
        if need is None:
            return own if kind != "testing" else ("ready" if verdict == "ok" else "defect")
        raise ConflictError(NOT_ASSEMBLED) if route.assembly else short
    rank = STAGE_RANK.get(current)
    reached = rank is not None and (need is None or rank >= STAGE_RANK[need])
    if kind == "testing":
        if current in ("defect", "ready") or reached:
            return "ready" if verdict == "ok" else "defect"
        raise short
    # «ЗВ-3»: packing is the one table past `ready`, so a ready pack is what it
    # takes; a packed one again is the same-pass path, a defect waits for rework.
    if current == "ready" and kind != "packing":
        raise ConflictError(ALREADY_READY)
    if current == "defect":
        raise ConflictError(IN_DEFECT)
    if rank is not None and rank < STAGE_RANK[own]:
        if reached:
            return own
        raise short
    raise _SamePassError(own)


async def _duplicate_refusal(
    db: AsyncSession, unit: BatteryUnit, stage: str, *, passed_on: bool = False
) -> ConflictError:
    """The duplicate sentence, naming when and by whom this stage was scanned.

    HH:MM in Kyiv; «невідомо ким» when the earlier scan paid nobody. When no
    such event exists at all (a pack whose stage was set by hand), the unique
    index's own sentence stands in, since there is no time to name.

    `passed_on` («ЗВ-0a», the same-pass path of a scan): a pack already past
    this stage with no event of it skipped it while it was unticked, and is
    told where it stands instead -- «зараз він «Спаяно»».
    """
    row = (
        await db.execute(
            select(StageEvent.scanned_at, Worker.full_name)
            .outerjoin(Worker, Worker.id == StageEvent.worker_id)
            .where(
                StageEvent.unit_id == unit.id,
                StageEvent.stage == stage,
                StageEvent.pass_no == unit.rework_pass,
            )
            .order_by(StageEvent.id)
            .limit(1)
        )
    ).first()
    if row is None:
        if passed_on and unit.current_stage != stage:
            return ConflictError(
                PASSED_ON.format(stage=UNIT_STAGE_WORDS.get(unit.current_stage, unit.current_stage))
            )
        return ConflictError(ALREADY_PASSED)
    scanned_at, full_name = row
    return ConflictError(
        DUPLICATE_SCAN.format(
            time=to_kyiv(scanned_at).strftime("%H:%M"), name=full_name or UNKNOWN_SCANNER
        )
    )


def _assert_live(unit: BatteryUnit) -> None:
    """Refuse a label somebody threw away («П-8», 20.09.2026).

    The row is still there and its stage still reads `discarded`, so the
    sentence can name the day and the person — which is the whole point of the
    soft discard: a station says who binned the number and where it comes back
    from. A label erased for good has no row at all and is answered one floor
    lower, by `_unit_for_update`.
    """
    if unit.current_stage != "discarded":
        return
    raise ConflictError(
        DISCARDED_SERIAL.format(
            serial=unit.serial,
            date=to_kyiv(unit.discarded_at).strftime("%d.%m") if unit.discarded_at else "-",
            name=unit.discarded_by_name or UNKNOWN_SCANNER,
        )
    )


async def _assembly_duplicate(db: AsyncSession, unit: BatteryUnit) -> ConflictError | None:
    """The refusal for a pack scanned at assembly twice on the same pass.

    None means «write the event», and that is deliberate: `_next_stage` returns
    `assembled` for a `printed` blank and for a pack that already carries the
    stage, so this read is what tells the two apart. A pack with no `assembled`
    event of this pass passes — which covers the rows minted before «П-1» and a
    rework pass that genuinely goes through the assembly table again.

    The sister of `_duplicate_refusal`, kept apart from it because that one
    answers a sentence when it finds nothing (the unique index has already
    refused by then) and this one has to answer silence with permission.
    """
    row = (
        await db.execute(
            select(StageEvent.scanned_at, Worker.full_name)
            .outerjoin(Worker, Worker.id == StageEvent.worker_id)
            .where(
                StageEvent.unit_id == unit.id,
                StageEvent.stage == "assembled",
                StageEvent.pass_no == unit.rework_pass,
            )
            .order_by(StageEvent.id)
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    scanned_at, full_name = row
    moment = to_kyiv(scanned_at)
    return ConflictError(
        ASSEMBLED_ALREADY.format(
            date=moment.strftime("%d.%m"),
            time=moment.strftime("%H:%M"),
            name=full_name or UNBOUND_SCANNER,
        )
    )


async def _defect_fields(
    db: AsyncSession, reason: str | None, stage: str | None
) -> tuple[str | None, str]:
    """A defect's reason and stage, checked against what the foreman may pick.

    The reason is optional (owner decision of 18.08.2026: a cause nobody can
    name must not block the record) and, when given, must be a reason still in
    use; the dictionary's own spelling is stored, as a text copy. The stage
    defaults to «ВТК», the table where a failed test is found.
    """
    name = clean_reason(reason)
    if name is not None:
        known = (
            (
                await db.execute(
                    select(DefectReason.code).where(
                        func.lower(DefectReason.code) == name.lower(),
                        DefectReason.is_retired.isnot(True),
                    )
                )
            )
            .scalars()
            .first()
        )
        if known is None:
            raise ValidationError(UNKNOWN_DEFECT_REASON.format(reason=name))
        name = known
    where = clean_reason(stage) or QC_STAGE
    if where not in DEFECT_STAGES:
        raise ValidationError(UNKNOWN_DEFECT_STAGE.format(stage=where))
    return name, where


# =============================================================================
# Settings: the current article
# =============================================================================


async def ensure_settings(db: AsyncSession) -> ProductionSettings:
    """The one settings row, created if a hand-made database lacks it."""
    row = await db.get(ProductionSettings, 1)
    if row is None:
        await db.execute(pg_insert(ProductionSettings).values(id=1).on_conflict_do_nothing())
        row = await db.get(ProductionSettings, 1)
    assert row is not None  # noqa: S101 — the insert above guarantees it
    return row


async def current_battery(db: AsyncSession) -> BatteryConfig | None:
    settings = await ensure_settings(db)
    if settings.current_battery_id is None:
        return None
    return await db.get(BatteryConfig, settings.current_battery_id)


async def settings_view(db: AsyncSession) -> dict[str, Any]:
    settings = await ensure_settings(db)
    battery = await current_battery(db)
    return {
        "current_battery": battery_dict(battery) if battery else None,
        "idle_after_minutes": settings.idle_after_minutes,
        "assembly_pick_mode": settings.assembly_pick_mode,
        # The route lives on each order since «ЗВ-5»; the keys `route`,
        # `ready_stage` and `orders_in_work` it kept for one release left with
        # «ЗВ-5c» (P-183 S5).
    }


async def set_pick_mode(db: AsyncSession, mode: str, actor: Worker) -> dict[str, Any]:
    """«За замовленням і за виробом» or «лише за замовленням» («У-4»).

    The owner's switch («как только я скажу»), journaled like the idle
    threshold, and every station repaints its picker on the signal.
    """
    if mode not in PICK_MODES:
        raise ValidationError(PICK_MODE_UNKNOWN)
    settings = await ensure_settings(db)
    if settings.assembly_pick_mode != mode:
        settings.assembly_pick_mode = mode
        _journal(
            db,
            actor,
            "Вибір на збиранні: лише за замовленням"
            if mode == "order"
            else "Вибір на збиранні: за замовленням і за виробом",
        )
        await db.commit()
        await _notify(["production"], "settings")
    return await settings_view(db)


async def set_label_run_default(db: AsyncSession, quantity: int, actor: Worker) -> dict[str, int]:
    """«Скільки етикеток пропонувати спочатку» («ДР-7», P-176 D5), journaled.

    Refused outside 1..200 with the CHECK's own sentence before the write;
    the same number saved twice writes nothing. Every station refetches its
    orders on the signal, so an open picker takes the new number.
    """
    if not LABEL_RUN_DEFAULT_MIN <= quantity <= LABEL_RUN_DEFAULT_MAX:
        raise ValidationError(LABEL_RUN_DEFAULT_OUT_OF_RANGE)
    settings = await ensure_settings(db)
    if settings.label_run_default_quantity != quantity:
        before = settings.label_run_default_quantity
        settings.label_run_default_quantity = quantity
        _journal(db, actor, f"Кількість етикеток спочатку: {before} → {quantity}")
        await db.commit()
        await _notify(["production"], "settings")
    return {"quantity": settings.label_run_default_quantity}


async def label_run_default(db: AsyncSession) -> dict[str, int]:
    """The number the confirm card of a run by order opens with («ДР-7»)."""
    return {"quantity": (await ensure_settings(db)).label_run_default_quantity}


async def set_idle_threshold(db: AsyncSession, minutes: int, actor: Worker) -> dict[str, Any]:
    """How long a bound person may go without a scan before the foremen are told.

    The same value answered twice writes nothing: a foreman pressing «Зберегти»
    on the number already there is not a decision the journal has to keep.
    """
    if not IDLE_MIN_MINUTES <= minutes <= IDLE_MAX_MINUTES:
        raise ValidationError(IDLE_OUT_OF_RANGE)
    settings = await ensure_settings(db)
    if settings.idle_after_minutes != minutes:
        before = settings.idle_after_minutes
        settings.idle_after_minutes = minutes
        _journal(db, actor, f"Поріг простою: {before} → {minutes} хв")
        await db.commit()
        await _notify(["production"], "settings")
    return await settings_view(db)


def quality_alert_view(settings: ProductionSettings) -> dict[str, int]:
    """«Сигнали якості»: the three numbers the card edits and «Якість» colours by.

    `min_packs` rides along read-only -- the floor below which no share is
    told -- so the card states the rule with the server's number, not a copy.
    """
    return {
        "defect_alert_percent": int(settings.defect_alert_percent),
        "defect_alert_window_days": int(settings.defect_alert_window_days),
        "refusal_streak": int(settings.refusal_streak),
        "min_packs": quality_alerts.QUALITY_ALERT_MIN_PACKS,
    }


async def quality_alert_settings(db: AsyncSession) -> dict[str, int]:
    return quality_alert_view(await ensure_settings(db))


async def set_quality_alerts(
    db: AsyncSession, percent: int, window_days: int, streak: int, actor: Worker
) -> dict[str, int]:
    """The thresholds of the quality signals («АВ-1»), journaled like the idle threshold.

    Every number is checked before anything is written, so a card with one bad
    field changes nothing; a save of the values already stored writes nothing.
    The journal line names each number that moved, «було → стало».
    """
    checks = (
        (percent, DEFECT_ALERT_PERCENT_RANGE, DEFECT_ALERT_PERCENT_OUT_OF_RANGE),
        (window_days, DEFECT_ALERT_WINDOW_RANGE, DEFECT_ALERT_WINDOW_OUT_OF_RANGE),
        (streak, REFUSAL_STREAK_RANGE, REFUSAL_STREAK_OUT_OF_RANGE),
    )
    for value, (low, high), refusal in checks:
        if not low <= value <= high:
            raise ValidationError(refusal)
    settings = await ensure_settings(db)
    moved = []
    if settings.defect_alert_percent != percent:
        moved.append(f"поріг браку {settings.defect_alert_percent} → {percent} %")
        settings.defect_alert_percent = percent
    if settings.defect_alert_window_days != window_days:
        moved.append(f"період {settings.defect_alert_window_days} → {window_days} дн.")
        settings.defect_alert_window_days = window_days
    if settings.refusal_streak != streak:
        moved.append(f"відмов поспіль {settings.refusal_streak} → {streak}")
        settings.refusal_streak = streak
    if moved:
        _journal(db, actor, "Сигнали якості: " + "; ".join(moved))
        await db.commit()
        await _notify(["production"], "settings")
    return quality_alert_view(settings)


async def set_current_battery(
    db: AsyncSession, battery_id: int | None, actor: Worker
) -> dict[str, Any]:
    """Set (or clear, with None) what the assembly station mints for by default.

    A card taken out of production is refused: the station would print labels
    for an article the plant no longer builds. Setting the value it already
    holds writes nothing and signals nobody.
    """
    settings = await ensure_settings(db)
    battery: BatteryConfig | None = None
    if battery_id is not None:
        battery = await db.get(BatteryConfig, battery_id)
        if battery is None:
            raise NotFoundError(NO_SUCH_BATTERY)
        if not battery.is_active:
            raise ConflictError(INACTIVE_BATTERY.format(name=battery.name))

    new_id = battery.id if battery is not None else None
    if settings.current_battery_id == new_id:
        return {"current_battery": battery_dict(battery) if battery else None}

    settings.current_battery_id = new_id
    _journal(
        db,
        actor,
        f"Поточний виріб: «{battery.name}»" if battery else "Поточний виріб знято",
    )
    await db.commit()

    codes = (
        (await db.execute(select(Workplace.code).where(Workplace.is_active.is_(True))))
        .scalars()
        .all()
    )
    await _notify(["production", *(_station_topic(c) for c in codes)], "current_battery")
    return {"current_battery": battery_dict(battery) if battery else None}


# =============================================================================
# Units: minting and reprinting
# =============================================================================


async def _printer_for_table(db: AsyncSession, workplace: Workplace) -> PrinterRecord | None:
    """The machine this table's labels come off, or None for the plant's own.

    A NULL pointer is «this table has no printer of its own» — every table
    before «М-1», and every table that goes on sharing the machine in the
    server room. The FK nulls the pointer when a printer card is deleted, so
    the only way past the lookup is a registry cache older than the card: that
    falls back the same way rather than refusing, because paper somewhere beats
    no paper, and the panel is where a pointer is repaired.
    """
    if workplace.printer_id is None:
        return None
    row = await db.get(Printer, workplace.printer_id)
    if row is None:
        return None
    try:
        return printer_for(str(row.code))
    except KeyError:
        logger.warning(
            "[PRODUCTION] Workplace %s points at printer %s, which the registry does not know",
            workplace.code,
            row.code,
        )
        return None


async def _record_label_run(
    db: AsyncSession,
    *,
    workplace: Workplace,
    printer_code: str,
    run: unit_labels.LabelRun,
    requested: int,
    actor_id: int | None,
    source: str,
) -> LabelRun:
    """One row per run, never per label. «М-1», 17.09.2026.

    Nothing recorded a unit-label run before this: `create_print_log` is the
    staff-badge path and means what it means. The question this row answers is
    «who printed three hundred labels at three in the morning», and the second
    one, for a run that stopped half-way, is which serials still owe paper —
    `unprinted` is what «Надрукувати решту» reads.
    """
    row = LabelRun(
        workplace_id=workplace.id,
        printer_code=printer_code,
        label_kind=unit_labels.UNIT_QR_KIND,
        actor_worker_id=actor_id,
        requested=requested,
        printed=None if run.printed is None else len(run.printed),
        unprinted=run.unprinted or None,
        source=source,
        created_at=now_kyiv(),
    )
    db.add(row)
    await db.flush()
    return row


async def create_units(
    db: AsyncSession,
    workplace_code: str,
    battery_id: int | None,
    quantity: int,
    actor: Worker | None = None,
    source: str = "station",
    expected_worker_id: int | None = None,
    order_id: int | None = None,
    follow: bool = False,
    expected_seat_id: int | None = None,
) -> dict[str, Any]:
    """Mint `quantity` serials at an assembly table and print one label each.

    One `nextval` per unit, never a Python max+1: two assembly stations minting
    in the same second must not collide on the unique index. `created_by_id`
    is whoever holds the assembly table, when anybody does.

    **Minted first, printed after** («ДР-1», P-166 D2, 26.11.2026). One short
    transaction holds the order check, the serials, the units, the run and its
    numbered labels (`services/label_run.py`), and commits; only then does the
    run print, each label's state committed as it changes. The order item's
    lock therefore lasts milliseconds, not the minutes a station printer
    takes. A refusal before the first label (404/409/503/422 from
    `unit_labels`) closes the run, which erases its units -- the sequence
    numbers stay burnt, which is right for a serial. A printer that is printing
    another table's run refuses this one (`label_run.claim_printer`, D8).

    `follow` is the opt-in of the run card («ДР-2»): the printer is asked before
    a serial is minted, a table with an unfinished run is refused, and the
    answer comes at once with the run (`run`), which then prints in the
    background. Without it the call waits for the run as it always did and
    answers in the shape the screens before the run card read.

    `actor` is the phone's session on the cabinet path, where the person who
    presses the button is by definition the person bound to the table; the
    comparison below is what turns the race — somebody displaced them while the
    labels were being drawn — into a sentence instead of a wrong credit.

    `expected_seat_id` is the wall's half of the same race («О-9»,
    19.09.2026): the station screen has no session of its own, so it says whom
    it drew, and a table that changed hands since is answered rather than
    credited to the newcomer -- without a name when the newcomer is masked for
    the wall («Ж-15c»). It names the sitting; `expected_worker_id` is the
    person's id a page from before that sends. Like `BindBody`'s two, None
    asserts nothing — a wall that drew a free table and found somebody bound by
    the time the button was pressed still mints for them, which is the harmless
    direction of the race.

    `order_id` is the pick by order («У-4», 02.10.2026): the run's units carry
    it, and an order's progress is read from them and from nothing else. A
    shipped or cancelled order is refused, and since «У-8» (16.11.2026) so is
    a run over what the order still needs of the article: nothing left is
    `ORDER_ITEM_FULL`, more than is left is `RUN_OVER_ORDER`, each with the
    number and whom to ask. «Made» is `order_made.made_of`, the definition the
    order page reads, so a pack written off leaves it and opens the order for
    its replacement by itself. The order row is taken `FOR KEY SHARE`, then
    its item row `FOR UPDATE`, before the count and held to the commit --
    order before item, as `order_service` takes them: two tables printing the same
    last labels wait for each other, one prints and the other is answered
    with the number. The answer carries `order_left` — what that order and
    article still need after this run — so the station need not wait for its
    poll. While `assembly_pick_mode` is `order` a run without one is refused,
    on the phone's path too: «лише за замовленням» is the plant's rule, not
    the wall's. A run by article, a reprint and «Надрукувати решту» mint
    nothing against an order and are not capped.
    """
    if not 1 <= quantity <= MAX_UNITS_PER_RUN:
        raise ValidationError(QUANTITY_RANGE)
    workplace = await _active_workplace(db, workplace_code)
    if workplace.station_kind != "assembly":
        raise ConflictError(MINT_ONLY_AT_ASSEMBLY.format(label=workplace.label_uk))

    order: ProductionOrder | None = None
    order_left: int | None = None
    if order_id is not None:
        # «У-8»: order first, then its item -- the order every order writer
        # takes. A key-share lock still lets two tables mint one order, but
        # waits for a correction holding the order row (`_locked_order`),
        # and the status is read again under it.
        order = (
            await db.execute(
                select(ProductionOrder)
                .where(ProductionOrder.id == order_id)
                .with_for_update(read=True, key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if order is None:
            raise NotFoundError(NO_SUCH_ORDER)
        if order.status != "placed":
            raise ConflictError(ORDER_NOT_PLACED.format(n=order.id))
        if battery_id is None:
            raise ValidationError(NO_CURRENT_BATTERY)
        # The item lock comes before the count, so a second table printing
        # the same order's last labels counts after this run has committed.
        ordered = (
            await db.execute(
                select(ProductionOrderItem.quantity)
                .where(
                    ProductionOrderItem.order_id == order.id,
                    ProductionOrderItem.battery_id == battery_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        name = await db.scalar(select(BatteryConfig.name).where(BatteryConfig.id == battery_id))
        if ordered is None:
            raise ConflictError(ITEM_NOT_IN_ORDER.format(n=order.id, name=name or battery_id))
        left = max(0, ordered - await order_made.made_of(db, order.id, battery_id))
        if left == 0:
            raise ConflictError(
                ORDER_ITEM_FULL.format(n=order.id, name=name, q=ordered),
                code=ORDER_ITEM_FULL_CODE,
            )
        if quantity > left:
            raise ConflictError(
                RUN_OVER_ORDER.format(n=order.id, r=left, name=name),
                code=RUN_OVER_ORDER_CODE,
            )
        order_left = left - quantity
    elif (await ensure_settings(db)).assembly_pick_mode == "order":
        raise ConflictError(ORDERS_ONLY)

    battery: BatteryConfig | None
    if battery_id is not None:
        battery = await db.get(BatteryConfig, battery_id)
        if battery is None:
            raise NotFoundError(NO_SUCH_BATTERY)
    else:
        battery = await current_battery(db)
        if battery is None:
            raise ConflictError(NO_CURRENT_BATTERY)
    if not battery.is_active:
        raise ConflictError(INACTIVE_BATTERY.format(name=battery.name))

    maker = await _credited_worker(db, workplace.id)
    if actor is not None and (maker is None or maker.id != actor.id):
        raise ConflictError(TABLE_TAKEN)
    if maker is None:
        if expected_worker_id is not None or expected_seat_id is not None:
            raise ConflictError(TABLE_FREED)
    elif await _is_somebody_else(db, workplace.id, maker.id, expected_worker_id, expected_seat_id):
        raise ConflictError(
            TABLE_CHANGED_HANDS_NAMELESS
            if is_masked_for(None, maker)
            else TABLE_CHANGED_HANDS.format(name=maker.full_name)
        )
    printer = await _printer_for_table(db, workplace)
    if follow:
        printer = await unit_labels.refuse_unless_printable(db, printer)
        await label_run.refuse_if_undecided(db, workplace.id)
    printer_code = label_run.printer_code_of(printer)
    await label_run.claim_printer(db, printer_code, workplace.id)
    serials: list[str] = []
    for _ in range(quantity):
        n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        serials.append(_mint_serial(int(n)))

    now = now_kyiv()
    db.add_all(
        [
            BatteryUnit(
                serial=serial,
                battery_id=battery.id,
                # A serial is paper until somebody scans it on a filled
                # holder («П-1», 20.09.2026). The column defaults to the
                # same word; it is written here as well because this line
                # is where a reader looks to find out what a mint makes.
                current_stage="printed",
                rework_pass=1,
                created_at=now,
                created_by_id=maker.id if maker is not None else None,
                order_id=order.id if order is not None else None,
            )
            for serial in serials
        ]
    )
    await db.flush()

    snapshot = battery_dict(battery)
    run_row = await label_run.open_run(
        db,
        workplace_id=workplace.id,
        printer_code=printer_code,
        serials=serials,
        actor_id=maker.id if maker is not None else None,
        source=source,
        battery_id=battery.id,
        order_id=order.id if order is not None else None,
        created_at=now,
    )
    run_id = run_row.id
    topics = [_station_topic(workplace.code), "production"]
    made_on = today_kyiv()
    # The short transaction ends here: the order item's lock goes with it.
    await db.commit()

    logger.info(
        "[PRODUCTION] Minted %s serials for %s at %s%s",
        len(serials),
        snapshot["name"],
        workplace_code,
        f" for order {order_id}" if order_id is not None else "",
    )
    minted: dict[str, Any] = {
        "units": [{"serial": serial} for serial in serials],
        "battery": snapshot,
        "order_id": order_id,
        # «У-8»: what the order still needs of this article after the run;
        # None for a run by article.
        "order_left": order_left,
        "run_id": run_id,
    }
    if follow:
        view = await label_run.run_view(db, run_row)
        label_run.spawn(
            run_id, printer, [(battery.id, made_on, serials)], on_refusal="close", topics=topics
        )
        await _notify(topics, "units")
        return {**minted, "printer_label": view["printer_label"], "run": view}

    run = await label_run.execute(
        db, run_id, printer, [label_run.Group(battery, made_on, serials)], on_refusal="close"
    )
    if (
        run.printed is not None
        and not run.printed
        and await label_run.close_if_nothing_printed(db, run_id, run.detail)
    ):
        # Not one label came out and none may have: closing the run erased
        # its units, so the sentence «Номери не створено» stays true.
        raise HTTPException(status_code=503, detail=NOTHING_PRINTED.format(cause=run.detail or ""))
    await _notify(topics, "units")
    return {
        **minted,
        "printer_label": run.printer_label,
        "printed": run.printed,
        "unprinted": run.unprinted,
        "detail": run.detail,
    }


async def finish_run(
    db: AsyncSession,
    run_id: int,
    workplace_code: str | None = None,
    actor: Worker | None = None,
) -> dict[str, Any]:
    """Print the labels a run did not manage, and nothing else. «М-1», 17.09.2026.

    This is «Надрукувати решту», and it is deliberately ONE call rather than a
    reprint per serial: a reprint writes a `stage_events(stage='reprint')` row,
    and a label that never came out the first time has nothing to reprint — k
    false rows would land in the person's own scan list and say they printed
    something twice when they printed it once.

    The retry is a run of its own, with its own row, because that is what it
    is: a second press of a button, minutes later, possibly by somebody else.
    The original row keeps only what is still owed, so a table that has to be
    asked three times leaves three rows and one shrinking debt, not three
    debts.

    Addressed by table for the wall and by person for the phone: on the wall
    anybody standing at that station may finish its run; on a phone only the
    person whose run it was, at the table it was run at.

    A run minted since «ДР-1» carries numbered labels, and «Надрукувати решту»
    is then «Продовжити друк» of P-166 D6: the SAME run goes on, no second row
    (`_finish_item_run`). The label that was in the printer when it stopped
    is printed again, as this button always did -- it never asked.
    """
    run_row = await db.get(LabelRun, run_id)
    if run_row is None:
        raise NotFoundError(NO_SUCH_RUN)
    if workplace_code is not None:
        workplace = await _active_workplace(db, workplace_code)
        if run_row.workplace_id != workplace.id:
            raise NotFoundError(NO_SUCH_RUN)
    else:
        if actor is None or run_row.actor_worker_id != actor.id:
            raise NotFoundError(NO_SUCH_RUN)
        binding = await _open_binding_of(db, actor.id)
        if binding is None or binding.workplace_id != run_row.workplace_id:
            raise NotFoundError(NO_SUCH_RUN)
        workplace = await _active_workplace_by_id(db, run_row.workplace_id)

    if await label_run.has_items(db, run_id):
        return await _finish_item_run(db, run_id, workplace)

    owed: list[str] = list(run_row.unprinted or [])
    if not owed:
        raise ConflictError(RUN_ALREADY_WHOLE)

    units = list(
        (await db.execute(select(BatteryUnit).where(BatteryUnit.serial.in_(owed)))).scalars().all()
    )
    # A serial with no row left is a unit somebody erased between the two
    # presses. It is dropped rather than printed: a label for a number the
    # database no longer holds scans as «не знайдено» at the next table. A row
    # still there but at `discarded` is dropped for the same reason («П-8»,
    # 20.09.2026) — somebody binned that number before the printer caught up,
    # and paper spent on it would be thrown away the moment it came out. Both
    # leave the run's debt shorter, which is what the screen then shows.
    by_battery: dict[int, list[BatteryUnit]] = {}
    for unit in units:
        if unit.current_stage == "discarded":
            continue
        by_battery.setdefault(unit.battery_id, []).append(unit)

    printer = await _printer_for_table(db, workplace)
    printed: list[str] = []
    still: list[str] = []
    detail: str | None = None
    printer_code = printer.code if printer is not None else ""
    printer_label = printer.label_uk if printer is not None else ""
    for battery_id, group in by_battery.items():
        battery = await db.get(BatteryConfig, battery_id)
        assert battery is not None  # noqa: S101 — battery_id is RESTRICT, NOT NULL
        serials = [u.serial for u in group]
        made_on = min(to_kyiv(u.created_at).date() for u in group)
        run = await unit_labels.queue_unit_labels(db, serials, battery, made_on, printer)
        printer_code, printer_label = run.printer_code, run.printer_label
        printed.extend(run.printed if run.printed is not None else serials)
        still.extend(run.unprinted)
        detail = detail or run.detail

    run_row.unprinted = still or None
    retry = await _record_label_run(
        db,
        workplace=workplace,
        printer_code=printer_code,
        run=unit_labels.LabelRun(printer_code, printer_label, printed, still, detail),
        requested=len(owed),
        actor_id=actor.id if actor is not None else run_row.actor_worker_id,
        source=run_row.source,
    )
    # The retry is a run of its own, so the button that finishes IT is
    # addressed by the new row — a table asked three times leaves three rows
    # and the screen always holds the latest debt, never the first one.
    retry_id = retry.id
    await db.commit()

    await _notify([_station_topic(workplace.code), "production"], "units")
    return {
        "run_id": retry_id,
        "printer_label": printer_label,
        "printed": printed,
        "unprinted": still,
        "detail": detail,
    }


async def _finish_item_run(db: AsyncSession, run_id: int, workplace: Workplace) -> dict[str, Any]:
    """«Надрукувати решту» on a numbered run: the same run goes on, waited for."""
    run = await label_run.locked_run(db, run_id)
    if run is None:
        raise NotFoundError(NO_SUCH_RUN)
    if run.state == label_run.RUN_DONE:
        raise ConflictError(RUN_ALREADY_WHOLE)
    printer = await _printer_for_table(db, workplace)
    groups = await label_run.prepare_continue(db, run, came_out=None, uncertain_is_owed=True)
    if not groups:
        raise ConflictError(RUN_ALREADY_WHOLE)
    result = await label_run.execute(db, run_id, printer, groups, on_refusal="stop")
    sent = [serial for group in groups for serial in group.serials]
    await _notify([_station_topic(workplace.code), "production"], "units")
    return {
        "run_id": run_id,
        "printer_label": result.printer_label,
        "printed": result.printed if result.printed is not None else sent,
        "unprinted": result.unprinted,
        "detail": result.detail,
    }


# =============================================================================
# The run card's server half («ДР-1», P-166 D3 and D6)
# =============================================================================


async def _run_at(db: AsyncSession, run_id: int, workplace: Workplace) -> LabelRun:
    """A numbered run of this table, or the 404 every other table gets."""
    run = await db.get(LabelRun, run_id, populate_existing=True)
    if run is None or run.workplace_id != workplace.id or run.state is None:
        raise NotFoundError(NO_SUCH_RUN)
    return run


async def _run_table(
    db: AsyncSession, workplace_code: str | None, actor: Worker | None
) -> Workplace:
    """The wall names its table; a phone's table is its binding -- the people at it."""
    if workplace_code is not None:
        return await _active_workplace(db, workplace_code)
    if actor is None:
        raise NotFoundError(NO_SUCH_RUN)
    _binding, workplace = await _my_table(db, actor)
    return workplace


async def labels_table(
    db: AsyncSession, *, workplace_code: str | None = None, actor: Worker | None = None
) -> Workplace:
    """The table a «Передрукувати» read is about («ДР-6»): the run card's own rule.

    The wall names its table and it must be an active one; a phone's table is
    the one its holder is bound to, so no request names a table its sender is
    not standing at.
    """
    return await _run_table(db, workplace_code, actor)


async def label_run_card(
    db: AsyncSession, run_id: int, *, workplace_code: str | None = None, actor: Worker | None = None
) -> dict[str, Any]:
    """`GET /runs/{id}`: the run as the card draws it, asked every second while it prints."""
    workplace = await _run_table(db, workplace_code, actor)
    return await label_run.run_view(db, await _run_at(db, run_id, workplace))


async def table_label_run(
    db: AsyncSession, *, workplace_code: str | None = None, actor: Worker | None = None
) -> dict[str, Any]:
    """The table's unfinished run, so a reload or a second screen shows the same card."""
    workplace = await _run_table(db, workplace_code, actor)
    run = await label_run.open_run_of(db, workplace.id)
    return {"run": None if run is None else await label_run.run_view(db, run)}


async def panel_label_run(db: AsyncSession, run_id: int) -> dict[str, Any]:
    """«Запуски друку» on the panel («ДР-2»): one numbered run of any table, to read.

    The panel's actions on a run are «ДР-4»'s; this wave only shows it.
    """
    run = await db.get(LabelRun, run_id, populate_existing=True)
    if run is None or run.state is None:
        raise NotFoundError(NO_SUCH_RUN)
    return await label_run.run_view(db, run)


async def stop_label_run(
    db: AsyncSession, run_id: int, *, workplace_code: str | None = None, actor: Worker | None = None
) -> dict[str, Any]:
    """«Зупинити друк»: after the label in hand (D6)."""
    workplace = await _run_table(db, workplace_code, actor)
    await _run_at(db, run_id, workplace)
    run = await label_run.locked_run(db, run_id)
    assert run is not None  # noqa: S101 -- read a line above, never deleted
    await label_run.stop_run(db, run)
    await _notify([_station_topic(workplace.code), "production"], "units")
    return await label_run.run_view(db, await _run_at(db, run_id, workplace))


async def continue_label_run(
    db: AsyncSession,
    run_id: int,
    came_out: bool | None,
    *,
    workplace_code: str | None = None,
    actor: Worker | None = None,
    leave_uncertain: bool = False,
) -> dict[str, Any]:
    """«Продовжити друк»: the same run goes on from its owed labels, in the background.

    The label that may have paper is answered first (`came_out`); the printer
    is asked before anything is sent again, as before a new run. From the
    panel (`leave_uncertain`) nobody answers for it: it is left for the table.
    """
    workplace = await _run_table(db, workplace_code, actor)
    await _run_at(db, run_id, workplace)
    printer = await unit_labels.refuse_unless_printable(db, await _printer_for_table(db, workplace))
    run = await label_run.locked_run(db, run_id)
    assert run is not None  # noqa: S101 -- read a line above, never deleted
    groups = await label_run.prepare_continue(
        db, run, came_out=came_out, uncertain_is_owed=False, leave_uncertain=leave_uncertain
    )
    topics = [_station_topic(workplace.code), "production"]
    # The answer is read before the print starts: from here on the run is
    # the background task's, and the request touches the database no more.
    view = await label_run.run_view(db, await _run_at(db, run_id, workplace))
    await db.commit()
    if groups:
        label_run.spawn(
            run_id,
            printer,
            [(group.battery.id, group.made_on, group.serials) for group in groups],
            on_refusal="stop",
            topics=topics,
        )
    await _notify(topics, "units")
    return view


async def close_label_run(
    db: AsyncSession,
    run_id: int,
    came_out: bool | None,
    *,
    workplace_code: str | None = None,
    actor: Worker | None = None,
) -> dict[str, Any]:
    """«Не друкувати решту»: the never-sent labels' units erased, the uncertain one kept."""
    workplace = await _run_table(db, workplace_code, actor)
    await _run_at(db, run_id, workplace)
    run = await label_run.locked_run(db, run_id)
    assert run is not None  # noqa: S101 -- read a line above, never deleted
    outcome = await label_run.close_run(db, run, came_out=came_out)
    await _notify([_station_topic(workplace.code), "production"], "units")
    view = await label_run.run_view(db, await _run_at(db, run_id, workplace))
    return {**view, "erased": outcome["erased"]}


NO_TABLE_FOR_RUN = "Стіл цього запуску видалено - надрукувати його наклейки ніде."


async def _reprint_at(
    db: AsyncSession,
    run_id: int,
    workplace: Workplace,
    *,
    first: str,
    last: str,
    actor_id: int | None,
    source: str,
) -> dict[str, Any]:
    """«Надрукувати вибрані ще раз» («ДР-4», P-166 D7): a reprint run, followed like any.

    The chosen labels come off the printer of the run's own table -- from the
    panel too, never the asking screen's. The answer is the new run as the
    card draws it (`printing`); it prints in the background, as «Продовжити»
    does, and each label writes its `reprint` event only once it is counted.
    """
    await _run_at(db, run_id, workplace)
    printer = await unit_labels.refuse_unless_printable(db, await _printer_for_table(db, workplace))
    printer_code = label_run.printer_code_of(printer)
    parent = await label_run.locked_run(db, run_id)
    assert parent is not None  # noqa: S101 -- read a line above, never deleted
    row, groups = await label_run.reprint_chosen(
        db,
        parent,
        first=_clean_serial(first),
        last=_clean_serial(last),
        workplace_id=workplace.id,
        printer_code=printer_code,
        actor_id=actor_id,
        source=source,
    )
    view = await label_run.run_view(db, row)
    new_id = row.id
    await db.commit()
    topics = [_station_topic(workplace.code), "production"]
    label_run.spawn(
        new_id,
        printer,
        [(group.battery.id, group.made_on, group.serials) for group in groups],
        on_refusal="close",
        topics=topics,
    )
    await _notify(topics, "units")
    return view


async def reprint_label_run(
    db: AsyncSession,
    run_id: int,
    first: str,
    last: str,
    *,
    workplace_code: str | None = None,
    actor: Worker | None = None,
) -> dict[str, Any]:
    """«Вийшли не всі» at the table: the wall names it, a phone is the people at it."""
    workplace = await _run_table(db, workplace_code, actor)
    if actor is not None:
        actor_id: int | None = actor.id
        source = "phone"
    else:
        worker = await _credited_worker(db, workplace.id)
        actor_id = worker.id if worker is not None else None
        source = "station"
    return await _reprint_at(
        db, run_id, workplace, first=first, last=last, actor_id=actor_id, source=source
    )


async def _panel_run_table(db: AsyncSession, run_id: int) -> Workplace:
    """The table of a numbered run the panel acts on («ДР-4»): the run's own."""
    run = await db.get(LabelRun, run_id, populate_existing=True)
    if run is None or run.state is None:
        raise NotFoundError(NO_SUCH_RUN)
    if run.workplace_id is None:
        raise ConflictError(NO_TABLE_FOR_RUN)
    return await _active_workplace_by_id(db, run.workplace_id)


async def panel_reprint_label_run(
    db: AsyncSession, run_id: int, first: str, last: str, actor: Worker
) -> dict[str, Any]:
    """«Вийшли не всі» from «Запуски друку» (`MANAGE_PRODUCTION`), on the run's printer."""
    workplace = await _panel_run_table(db, run_id)
    return await _reprint_at(
        db, run_id, workplace, first=first, last=last, actor_id=actor.id, source="panel"
    )


async def panel_continue_label_run(db: AsyncSession, run_id: int) -> dict[str, Any]:
    """«Продовжити друк» from the panel, at the run's table («ДР-4»): never guesses.

    The office cannot see whether the uncertain label came out, so it prints
    only the labels after it; that one stays `unconfirmed` in the table's
    «Передрукувати», marked, for the person there to reprint with one press.
    """
    workplace = await _panel_run_table(db, run_id)
    return await continue_label_run(
        db, run_id, None, workplace_code=workplace.code, leave_uncertain=True
    )


async def panel_close_label_run(
    db: AsyncSession, run_id: int, came_out: bool | None
) -> dict[str, Any]:
    """«Не друкувати решту» from the panel, at the run's table."""
    workplace = await _panel_run_table(db, run_id)
    return await close_label_run(db, run_id, came_out, workplace_code=workplace.code)


async def reprint_unit(
    db: AsyncSession, serial: str, workplace_code: str, source: str = "station"
) -> dict[str, Any]:
    """Print the SAME serial again and record that it happened. Never mints.

    The label is dated with the day the pack was made, not today. Any active
    table may ask: a label too scuffed to scan is found at welding or at the
    testing table as often as at assembly, and the event records where.

    It comes off the ASKING table's machine («М-1», 17.09.2026), not the one
    that printed it first: the person holding the scuffed label is standing at
    welding, and a replacement that appears in the server room is a walk they
    have to make instead of the work they were doing.
    """
    workplace = await _active_workplace(db, workplace_code)
    unit = await _unit_for_update(db, serial)
    _assert_live(unit)
    battery = await db.get(BatteryConfig, unit.battery_id)
    assert battery is not None  # noqa: S101 — battery_id is RESTRICT, NOT NULL
    printer = await _printer_for_table(db, workplace)
    run = await unit_labels.queue_unit_labels(
        db, [unit.serial], battery, to_kyiv(unit.created_at).date(), printer
    )

    worker = await _credited_worker(db, workplace.id)
    # «ДР-1» (P-166 D7): a reprint is an event only when its label is counted.
    # A reprint that printed nothing used to land in the person's scan list
    # as a label printed twice. `printed is None` is the server's own printer,
    # which is never awaited -- queued is all that is ever known there.
    if run.printed is None or unit.serial in run.printed:
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage="reprint",
                pass_no=unit.rework_pass,
                worker_id=worker.id if worker is not None else None,
                specialization_code=worker.specialization if worker is not None else None,
                workplace_id=workplace.id,
                scanned_at=now_kyiv(),
                source="station",
            )
        )
        # «ДР-4»: a label the panel's «Продовжити» left uncertain loses its
        # «Невідомо, чи вийшла» with this press -- the person at the table has
        # just put the number on paper.
        await label_run.settle_uncertain_by_reprint(db, unit.serial)
    run_row = await _record_label_run(
        db,
        workplace=workplace,
        printer_code=run.printer_code,
        run=run,
        requested=1,
        actor_id=worker.id if worker is not None else None,
        source=source,
    )
    unit_serial = unit.serial
    run_id = run_row.id
    await db.commit()

    await _notify([_station_topic(workplace.code), "production"], "units")
    return {
        "serial": unit_serial,
        "run_id": run_id,
        "printer_label": run.printer_label,
        "printed": run.printed,
        "unprinted": run.unprinted,
        "detail": run.detail,
    }


# =============================================================================
# Discarded and erased labels
# =============================================================================


# How long a binned label waits before anybody may erase it for good. A week
# is long enough that a label thrown away on Friday is still recoverable on
# Monday, and short enough that the bin does not quietly become a second
# store of numbers nobody reads.
ERASE_MIN_AGE_DAYS = 7

# The same ceiling the printed card reads by, so the two halves of one screen
# cannot disagree about what a legal range is.
MAX_RANGE_DAYS = 92

# One sweep names its serials; 500 is far above a shift of printing (the run
# cap is 200) and far below a number that would hold the table for a second.
MAX_LABELS_PER_ACT = 500


def _labels(n: int) -> str:
    return plural(n, "етикетку", "етикетки", "етикеток")


def _clean_serials(raw: Iterable[str]) -> list[str]:
    """Every serial a caller named, checked once and de-duplicated in order.

    De-duplicated because a scanner that fires twice on one label would
    otherwise make the caller count disagree with the database for a reason
    that is nobody fault.
    """
    seen: dict[str, None] = {}
    for item in raw:
        seen.setdefault(_clean_serial(item), None)
    if len(seen) > MAX_LABELS_PER_ACT:
        raise ValidationError(TOO_MANY_LABELS.format(limit=MAX_LABELS_PER_ACT))
    return list(seen)


def _range_days(start_day: date, end_day: date) -> tuple[date, date]:
    """A Kyiv day range, ordered and bounded, by the printed card own rule."""
    if end_day < start_day:
        start_day, end_day = end_day, start_day
    if (end_day - start_day).days + 1 > MAX_RANGE_DAYS:
        raise ValidationError(RANGE_TOO_LONG.format(days=MAX_RANGE_DAYS))
    return start_day, end_day


def _owner_clause(
    worker_id: int | Literal["unattributed"] | None,
) -> list[ColumnElement[bool]]:
    """Whose labels a panel act reaches: one person, the nobody bucket, or all.

    The third case is the one only the panel has. A table nobody held mints
    labels with `created_by_id` NULL, and those belong to no person split on
    any screen — so if the panel could not name them, nobody could ever clear
    them.
    """
    if worker_id is None:
        return []
    if worker_id == "unattributed":
        return [BatteryUnit.created_by_id.is_(None)]
    return [BatteryUnit.created_by_id == worker_id]


async def _battery_names(db: AsyncSession, ids: Iterable[int]) -> dict[int, str]:
    """The card name behind each battery id, one query for a whole sweep."""
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    rows = await db.execute(
        select(BatteryConfig.id, BatteryConfig.name).where(BatteryConfig.id.in_(wanted))
    )
    return {int(bid): str(name) for bid, name in rows}


async def _worker_names(db: AsyncSession, ids: Iterable[int | None]) -> dict[int, str]:
    wanted = sorted({i for i in ids if i is not None})
    if not wanted:
        return {}
    rows = await db.execute(select(Worker.id, Worker.full_name).where(Worker.id.in_(wanted)))
    return {int(wid): str(name) for wid, name in rows}


def _by_battery(units: list[BatteryUnit], names: dict[int, str]) -> list[dict[str, Any]]:
    """The per-article split of a sweep, biggest first.

    Both the screen and the journal read it: a person who binned seven labels
    wants to know which article they were, and so does whoever reads the
    journal next month.
    """
    counts: dict[int, int] = {}
    for unit in units:
        counts[unit.battery_id] = counts.get(unit.battery_id, 0) + 1
    rows: list[dict[str, Any]] = [
        {"battery_id": bid, "battery_name": names.get(bid, ""), "count": n}
        for bid, n in counts.items()
    ]
    rows.sort(key=lambda row: (-int(row["count"]), str(row["battery_name"])))
    return rows


def _split_text(rows: list[dict[str, Any]]) -> str:
    return ", ".join(f"{row['battery_name']}: {row['count']}" for row in rows)


async def _stamp_discard(
    db: AsyncSession, units: list[BatteryUnit], actor_name: str
) -> list[dict[str, Any]]:
    """Put every locked row in the bin and answer the per-article split.

    One timestamp for the whole sweep, because that timestamp is what a sweep
    is: «Повернути все зі списання 14:32» is one equality on this column, not
    a window somebody has to guess the width of.
    """
    moment = now_kyiv()
    for unit in units:
        unit.current_stage = "discarded"
        unit.discarded_at = moment
        unit.discarded_by_name = actor_name
    names = await _battery_names(db, [unit.battery_id for unit in units])
    return _by_battery(units, names)


async def discard_my_labels(
    db: AsyncSession, worker: Worker, day: date, serials: Iterable[str]
) -> dict[str, Any]:
    """Bin one person own unused labels for a day.

    Today or yesterday only. The bin is emptied at the end of a shift or the
    next morning; anything older is a question for whoever reads the printed
    card, and the refusal names that panel rather than letting one phone
    quietly sweep a week of paper.

    The caller names every serial it saw, so the confirm list and the write
    list are one list rather than two reads of a moving set: a label scanned
    at the assembly bench between the look and the tap is no longer `printed`,
    the counts disagree, and nothing at all is written.
    """
    today = today_kyiv()
    if day not in (today, today - timedelta(days=1)):
        raise ConflictError(DISCARD_TOO_OLD)
    wanted = _clean_serials(serials)
    if not wanted:
        raise ValidationError(DISCARD_NOTHING)

    start = start_of_day_kyiv(day)
    end = start_of_day_kyiv(day + timedelta(days=1))
    units = list(
        (
            await db.execute(
                select(BatteryUnit)
                .where(
                    BatteryUnit.serial.in_(wanted),
                    BatteryUnit.created_by_id == worker.id,
                    BatteryUnit.current_stage == "printed",
                    BatteryUnit.created_at >= start,
                    BatteryUnit.created_at < end,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    if len(units) != len(wanted):
        raise ConflictError(
            DISCARD_COUNT_CHANGED_PHONE.format(found=len(units), expected=len(wanted))
        )

    rows = await _stamp_discard(db, units, worker.full_name)
    _journal(
        db,
        worker,
        f"Викинуто невикористані етикетки за {day.strftime('%d.%m.%Y')}: "
        f"{len(units)} ({_split_text(rows)})",
        about=worker.id,
    )
    await db.commit()
    await _notify(["production"], "printed")
    return {
        "discarded": len(units),
        "serials": [unit.serial for unit in units],
        "by_battery": rows,
    }


async def discard_labels(
    db: AsyncSession,
    actor: Worker,
    *,
    start_day: date,
    end_day: date,
    worker_id: int | Literal["unattributed"] | None,
    expected: int,
) -> dict[str, Any]:
    """Bin every unused label of a range from the panel.

    The same act as the phone one, over somebody else paper and without the
    two-day fence: the person doing it is answering a question, or clearing
    rows that belong to nobody, and the confirm names the range and the person
    before anything moves.

    `expected` is the number the confirm showed. The rows are locked, counted
    again inside the transaction, and a disagreement refuses the whole sweep —
    a screen that has gone stale must not decide how much paper is binned.

    A hidden person below the stealth gate is a person with no labels («Ж-15c»):
    a refusal that counted them, or a sweep, would say whose number it is. The
    sweep of everybody takes them, as the page's own total counts them.
    """
    start_day, end_day = _range_days(start_day, end_day)
    if isinstance(worker_id, int) and is_unknown_to(actor, await db.get(Worker, worker_id)):
        raise ConflictError(DISCARD_NOTHING)
    start = start_of_day_kyiv(start_day)
    end = start_of_day_kyiv(end_day + timedelta(days=1))
    units = list(
        (
            await db.execute(
                select(BatteryUnit)
                .where(
                    BatteryUnit.current_stage == "printed",
                    BatteryUnit.created_at >= start,
                    BatteryUnit.created_at < end,
                    *_owner_clause(worker_id),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    if not units:
        raise ConflictError(DISCARD_NOTHING)
    if len(units) != expected:
        raise ConflictError(DISCARD_COUNT_CHANGED.format(found=len(units), expected=expected))

    rows = await _stamp_discard(db, units, actor.full_name)
    _journal(
        db,
        actor,
        f"Викинуто невикористані етикетки за {start_day.strftime('%d.%m.%Y')}"
        f"-{end_day.strftime('%d.%m.%Y')}: {len(units)} ({_split_text(rows)})",
        about=worker_id if isinstance(worker_id, int) else None,
    )
    await db.commit()
    await _notify(["production"], "printed")
    return {
        "discarded": len(units),
        "serials": [unit.serial for unit in units],
        "by_battery": rows,
    }


async def restore_labels(db: AsyncSession, actor: Worker, serials: Iterable[str]) -> dict[str, Any]:
    """Take numbers back out of the bin: `discarded` becomes `printed` again.

    No `rework_pass` bump and no event: nothing was reworked and nothing was
    scanned — a label came back off the pile it was thrown on, and the row
    returns to exactly the state it left.

    A serial already back in work is skipped rather than refused, so a second
    tap on «Повернути» is harmless; only a call that restores nothing at all
    says so.
    """
    wanted = _clean_serials(serials)
    if not wanted:
        raise ValidationError(RESTORE_NOTHING)
    units = list(
        (
            await db.execute(
                select(BatteryUnit)
                .where(
                    BatteryUnit.serial.in_(wanted),
                    BatteryUnit.current_stage == "discarded",
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    if not units:
        raise ConflictError(RESTORE_NOTHING)

    for unit in units:
        unit.current_stage = "printed"
        unit.discarded_at = None
        unit.discarded_by_name = None
    names = await _battery_names(db, [unit.battery_id for unit in units])
    rows = _by_battery(units, names)
    _journal(
        db,
        actor,
        f"Повернуто у роботу {len(units)} {_labels(len(units))} ({_split_text(rows)})",
    )
    await db.commit()
    await _notify(["production"], "printed")
    return {
        "restored": len(units),
        "serials": [unit.serial for unit in units],
        "by_battery": rows,
    }


async def _owed_serials(db: AsyncSession) -> set[str]:
    """Serials some unfinished run still owes paper for.

    A run whose agent stopped half-way keeps its remainder in
    `label_runs.unprinted`, and «Надрукувати решту» re-dispatches exactly that
    list. Erasing one of those numbers would leave the button pointing at a
    row that is not there, so an owed serial stays in the bin until somebody
    either finishes the run or gives the number back.
    """
    rows = await db.execute(
        select(LabelRun.unprinted).where(
            LabelRun.unprinted.is_not(None),
            LabelRun.label_kind == unit_labels.UNIT_QR_KIND,
        )
    )
    owed: set[str] = set()
    for (payload,) in rows:
        owed.update(str(serial) for serial in (payload or []))
    return owed


async def _next_erasable_sentence(db: AsyncSession, owner: list[ColumnElement[bool]]) -> str:
    """When the oldest label still too young to erase becomes erasable.

    Read over the whole bin rather than the range asked for: somebody who
    finds nothing to erase wants to know when there will be something, and
    the answer «on the 27th» is worth more than a second empty range.
    """
    oldest = (
        await db.execute(
            select(func.min(BatteryUnit.discarded_at)).where(
                BatteryUnit.current_stage == "discarded", *owner
            )
        )
    ).scalar_one_or_none()
    if oldest is None:
        return ""
    ready = to_kyiv(oldest) + timedelta(days=ERASE_MIN_AGE_DAYS)
    return ERASE_NEXT_ONE.format(date=ready.strftime("%d.%m.%Y"))


class _EraseCandidates(NamedTuple):
    """One read of the bin, with every fence on it already answered.

    The erase and the count the panel puts on its button must agree to the
    label, so they read the bin through this one function rather than each
    writing the four clauses out. Two of those clauses look nowhere near the
    bin: a scan anywhere in `stage_events` and a serial an unfinished run
    still owes paper for.
    """

    units: list[BatteryUnit]
    scanned: set[int]
    owed: set[str]

    @property
    def erasable(self) -> list[BatteryUnit]:
        return [u for u in self.units if u.id not in self.scanned and u.serial not in self.owed]

    @property
    def blocked_scanned(self) -> int:
        return sum(1 for u in self.units if u.id in self.scanned)

    @property
    def blocked_owed(self) -> int:
        return sum(1 for u in self.units if u.id not in self.scanned and u.serial in self.owed)


async def _erase_candidates(
    db: AsyncSession,
    *,
    start: datetime,
    end: datetime,
    cutoff: datetime,
    owner: list[ColumnElement[bool]],
    lock: bool,
) -> _EraseCandidates:
    """Binned labels of a range that are old enough, and what holds each back.

    `lock` is the whole difference between the count a screen is shown and
    the erase itself: the write takes the rows so nothing moves under it,
    the read leaves them alone.
    """
    query = select(BatteryUnit).where(
        BatteryUnit.current_stage == "discarded",
        BatteryUnit.discarded_at >= start,
        BatteryUnit.discarded_at < end,
        BatteryUnit.discarded_at < cutoff,
        *owner,
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    units = list((await db.execute(query)).scalars().all())
    if not units:
        return _EraseCandidates([], set(), set())
    scanned = set(
        (
            await db.execute(
                select(StageEvent.unit_id)
                .where(
                    StageEvent.unit_id.in_([unit.id for unit in units]),
                    StageEvent.stage != "reprint",
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    return _EraseCandidates(units, scanned, await _owed_serials(db))


async def erasable_labels(
    db: AsyncSession,
    *,
    discarded_from: date | None,
    discarded_to: date | None,
    worker_id: int | Literal["unattributed"] | None,
) -> dict[str, Any]:
    """How many binned labels an erase would take, and what keeps the rest.

    The panel cannot work this out for itself. Two of the four fences are
    invisible to the bin's own read, so a screen counting by age alone would
    put a number on the button that the erase then refuses with the count
    sentence «Кількість змінилася» — every time, for every person.

    It describes where the erase refuses. A range whose newest day is still
    too young, and a range with nothing in it, both come back with the
    sentence in `refusal` and nothing to press: somebody moving a date
    picker is choosing, not doing, and the wording belongs here beside the
    write that would otherwise say it.

    Absent ends mean «everything old enough», up to the card's own ceiling —
    «Стерти все, що старше 7 днів» needs its number before it knows which
    days those are.
    """
    cutoff = now_kyiv() - timedelta(days=ERASE_MIN_AGE_DAYS)
    safe_end = to_kyiv(cutoff).date() - timedelta(days=1)
    if discarded_to is None:
        discarded_to = safe_end
    if discarded_from is None:
        discarded_from = discarded_to - timedelta(days=MAX_RANGE_DAYS - 1)
    discarded_from, discarded_to = _range_days(discarded_from, discarded_to)
    owner = _owner_clause(worker_id)
    answer: dict[str, Any] = {
        "start": discarded_from.isoformat(),
        "end": discarded_to.isoformat(),
        "safe_end": safe_end.isoformat(),
        "erasable": 0,
        "blocked_scanned": 0,
        "blocked_owed": 0,
        "refusal": None,
    }

    if discarded_to > safe_end:
        answer["refusal"] = ERASE_RANGE_TOO_YOUNG.format(
            days=ERASE_MIN_AGE_DAYS, date=safe_end.strftime("%d.%m.%Y")
        )
        return answer

    found = await _erase_candidates(
        db,
        start=start_of_day_kyiv(discarded_from),
        end=start_of_day_kyiv(discarded_to + timedelta(days=1)),
        cutoff=cutoff,
        owner=owner,
        lock=False,
    )
    answer["erasable"] = len(found.erasable)
    answer["blocked_scanned"] = found.blocked_scanned
    answer["blocked_owed"] = found.blocked_owed
    if not answer["erasable"]:
        answer["refusal"] = ERASE_NOTHING.format(
            days=ERASE_MIN_AGE_DAYS, next_one=await _next_erasable_sentence(db, owner)
        )
    return answer


async def erase_labels(
    db: AsyncSession,
    actor: Worker,
    *,
    discarded_from: date,
    discarded_to: date,
    worker_id: int | Literal["unattributed"] | None,
    expected: int,
) -> dict[str, Any]:
    """Delete binned labels for good, leaving a tombstone behind each one.

    The one act in this module that cannot be undone, which is why it is
    fenced four ways: the row must be in the bin, it must have been there for
    `ERASE_MIN_AGE_DAYS`, it must carry no scan, and no unfinished run may
    still owe paper for its number. The rows are locked, every fence is
    re-read inside the transaction, and `expected` must still match — a stale
    screen decides nothing here.

    What is deleted is the `battery_units` row and the `reprint` events that
    went with it; what is kept is an `erased_labels` row carrying the number,
    the article, the day it was printed, who printed it, who binned it and who
    erased it. That tombstone is what keeps «надруковано» for a past day at
    the number it always had: erasing paper that was spent must not rewrite
    how much paper was spent.
    """
    discarded_from, discarded_to = _range_days(discarded_from, discarded_to)
    cutoff = now_kyiv() - timedelta(days=ERASE_MIN_AGE_DAYS)
    safe_end = to_kyiv(cutoff).date() - timedelta(days=1)
    if discarded_to > safe_end:
        raise ConflictError(
            ERASE_RANGE_TOO_YOUNG.format(
                days=ERASE_MIN_AGE_DAYS, date=safe_end.strftime("%d.%m.%Y")
            )
        )

    owner = _owner_clause(worker_id)
    found = await _erase_candidates(
        db,
        start=start_of_day_kyiv(discarded_from),
        end=start_of_day_kyiv(discarded_to + timedelta(days=1)),
        cutoff=cutoff,
        owner=owner,
        lock=True,
    )
    erasable = found.erasable
    blocked_scanned = found.blocked_scanned
    blocked_owed = found.blocked_owed

    if not erasable:
        raise ConflictError(
            ERASE_NOTHING.format(
                days=ERASE_MIN_AGE_DAYS, next_one=await _next_erasable_sentence(db, owner)
            )
        )
    if len(erasable) != expected:
        raise ConflictError(ERASE_COUNT_CHANGED.format(found=len(erasable), expected=expected))

    ids = [unit.id for unit in erasable]
    reprints = {
        int(unit_id): int(count)
        for unit_id, count in (
            await db.execute(
                select(StageEvent.unit_id, func.count())
                .where(StageEvent.unit_id.in_(ids), StageEvent.stage == "reprint")
                .group_by(StageEvent.unit_id)
            )
        ).all()
    }
    names = await _battery_names(db, [unit.battery_id for unit in erasable])
    printed_by = await _worker_names(db, [unit.created_by_id for unit in erasable])
    moment = now_kyiv()
    for unit in erasable:
        db.add(
            ErasedLabel(
                serial=unit.serial,
                battery_id=unit.battery_id,
                battery_name=names[unit.battery_id],
                printed_at=unit.created_at,
                printed_by_id=unit.created_by_id,
                printed_by_name=printed_by.get(unit.created_by_id or -1),
                discarded_at=unit.discarded_at,
                discarded_by_name=unit.discarded_by_name,
                erased_at=moment,
                erased_by_name=actor.full_name,
                reprints=reprints.get(unit.id, 0),
            )
        )
    await db.flush()
    # The bin's delete, shared with the close of a label run («ДР-1»).
    erased = await label_run.delete_binned_units(db, ids)
    if erased != len(ids):
        raise ConflictError(ERASE_COUNT_CHANGED.format(found=erased, expected=expected))

    rows = _by_battery(erasable, names)
    serials = [unit.serial for unit in erasable]
    _journal(
        db,
        actor,
        f"Стерто назавжди {len(ids)} {_labels(len(ids))}, викинутих "
        f"{discarded_from.strftime('%d.%m.%Y')}-{discarded_to.strftime('%d.%m.%Y')} "
        f"({_split_text(rows)}). Повернути неможливо.",
    )
    await db.commit()
    await _notify(["production"], "printed")
    return {
        "erased": len(ids),
        "serials": serials,
        "by_battery": rows,
        "blocked_scanned": blocked_scanned,
        "blocked_owed": blocked_owed,
    }


# =============================================================================
# A test pack deleted for good: «КЯ-8», 25.10.2026
# =============================================================================

TEST_UNIT_CONFIRM_MISMATCH = "Введіть номер виробу ще раз - цифри не збігаються"

# The journal says the stage in the panel's words (`features/production/stageLabels.ts`).
_UNIT_STAGE_WORDS = UNIT_STAGE_WORDS  # kept in `core.route` since «ЗВ-0a»


async def delete_test_unit(
    db: AsyncSession, actor: Worker, serial: str, confirm_serial: str
) -> dict[str, Any]:
    """Delete one test pack completely, at any stage, leaving its tombstone.

    The owner, 25.10.2026: the pilot's packs were tests, and the programmer --
    only the programmer, the route's door -- deletes one «точечно». One pack a
    call, and its ten digits typed twice: the path and `confirm_serial`.

    What goes, in one transaction: the corrections of the pack's scans
    (`stage_event_corrections`, «КЯ-8b», 30.10.2026 -- a test pack's
    corrections are test data too, and until then their RESTRICT key refused
    the delete with 409 on any pack whose scan was ever re-credited), the
    pack's `stage_events` (deleted by name, because their key is RESTRICT --
    the one place besides «П-8» a scan row is deleted, and the reason is the
    same: the object never existed for real) and the `battery_units` row.
    Both keys stay RESTRICT: the delete is explicit and counted, never a
    cascade. The journal line names how many corrections went and who made
    them («виправлень: 2 (ПІБ, …)») and, since «КЯ-14», how many times the
    pack's article was changed by hand («виправлень артикула: 1» -- its
    `unit_corrections` rows go too, by name, their key RESTRICT as well)
    -- the tombstone row has no column for
    them, and the journal is kept for all time («Ш»). What stays: an `erased_labels` tombstone
    filled as «Стерти назавжди» fills it, with the bin and the erase both now
    and both by the programmer, so «надруковано» for that day keeps its number
    and a later scan of the number answers ERASED_SERIAL; the refusals that
    named the pack (their key goes NULL); and a warehouse write-off the pack
    made (`material_transactions.unit_id` goes NULL -- the stock really moved).
    """
    clean = _clean_serial(serial)
    if (confirm_serial or "").strip() != clean:
        raise ValidationError(TEST_UNIT_CONFIRM_MISMATCH)
    unit = await _unit_for_update(db, clean)

    counts = {
        stage: int(n)
        for stage, n in (
            await db.execute(
                select(StageEvent.stage, func.count())
                .where(StageEvent.unit_id == unit.id)
                .group_by(StageEvent.stage)
            )
        ).all()
    }
    events = sum(counts.values())
    corrected_by = [
        name
        for (name,) in (
            await db.execute(
                select(StageEventCorrection.corrected_by_name)
                .join(StageEvent, StageEvent.id == StageEventCorrection.event_id)
                .where(StageEvent.unit_id == unit.id)
                .order_by(StageEventCorrection.corrected_at, StageEventCorrection.id)
            )
        ).all()
    ]
    # «КЯ-14»: the pack's article changes are test data too, and their key is
    # RESTRICT -- counted and deleted by name, as the scans' corrections are.
    article_changes = int(
        (
            await db.execute(
                select(func.count())
                .select_from(UnitCorrection)
                .where(UnitCorrection.unit_id == unit.id)
            )
        ).scalar_one()
    )
    battery_name = (await _battery_names(db, [unit.battery_id]))[unit.battery_id]
    printed_by = await _worker_names(db, [unit.created_by_id])
    moment = now_kyiv()
    stage = unit.current_stage
    db.add(
        ErasedLabel(
            serial=unit.serial,
            battery_id=unit.battery_id,
            battery_name=battery_name,
            printed_at=unit.created_at,
            printed_by_id=unit.created_by_id,
            printed_by_name=printed_by.get(unit.created_by_id or -1),
            discarded_at=moment,
            discarded_by_name=actor.full_name,
            erased_at=moment,
            erased_by_name=actor.full_name,
            reprints=counts.get("reprint", 0),
        )
    )
    await db.flush()
    if corrected_by:
        await db.execute(
            delete(StageEventCorrection)
            .where(
                StageEventCorrection.event_id.in_(
                    select(StageEvent.id).where(StageEvent.unit_id == unit.id)
                )
            )
            .execution_options(synchronize_session=False)
        )
    if article_changes:
        await db.execute(
            delete(UnitCorrection)
            .where(UnitCorrection.unit_id == unit.id)
            .execution_options(synchronize_session=False)
        )
    await db.execute(
        delete(StageEvent)
        .where(StageEvent.unit_id == unit.id)
        .execution_options(synchronize_session=False)
    )
    await db.execute(
        delete(BatteryUnit)
        .where(BatteryUnit.id == unit.id)
        .execution_options(synchronize_session=False)
    )
    corrections = len(corrected_by)
    # «КЯ-8b»: how many corrections went and who made them, once each, in the
    # order they did; a pack with none keeps the line it always had.
    went = (
        f", виправлень: {corrections} ({', '.join(dict.fromkeys(corrected_by))})"
        if corrected_by
        else ""
    )
    if article_changes:
        went += f", виправлень артикула: {article_changes}"
    _journal(
        db,
        actor,
        f"Видалено тестовий виріб {clean} («{battery_name}»), етап "
        f"«{_UNIT_STAGE_WORDS.get(stage, stage)}», подій {events}{went}; "
        f"видалив(ла): {actor.full_name}",
    )
    await db.commit()
    await _notify(["production"], "printed")
    return {
        "serial": clean,
        "battery_name": battery_name,
        "stage": stage,
        "events": events,
        "corrections": corrections,
        "article_changes": article_changes,
    }


# =============================================================================
# Scans and test results
# =============================================================================


async def _scan_result(
    db: AsyncSession,
    unit: BatteryUnit,
    event: StageEvent,
    worker: Worker | None,
    code: str,
    reader: Worker | None = None,
) -> dict[str, Any]:
    """What a recorded scan answers, named or masked for `reader` («Ж-15c»).

    A scan at a table is read by whoever stands in front of its screen, so it
    has no reader and a hidden person is credited as «приховано»; in his own
    cabinet he reads his own name.
    """
    who = mask_person(reader, worker) if worker is not None else None
    name = who["full_name"] if who is not None else None
    battery = await db.get(BatteryConfig, unit.battery_id)
    assert battery is not None  # noqa: S101 — the unit's FK is RESTRICT
    battery_name = battery.name
    seat = (
        await _open_binding_at(db, event.workplace_id) if event.workplace_id is not None else None
    )
    return {
        "unit": unit_view(unit, battery_name),
        # The card after every scan («У-4»): the screen and the phone draw the
        # model of what was just scanned, so a pack of another article on the
        # rack is seen at the scan rather than at testing.
        "battery": (await battery_cards(db, [battery]))[battery.id],
        "event": {
            **_event_dict(event, unit.serial, battery_name, name, code),
            "worker_id": who["worker_id"] if who is not None else None,
        },
        "credited": (
            {
                "seat_id": _sitting_of(seat, worker.id, event.scanned_at),
                "worker_id": who["worker_id"],
                "full_name": name,
            }
            if worker is not None and who is not None
            else None
        ),
        "message": f"Зараховано: {name}." if worker is not None else UNATTRIBUTED_MESSAGE,
    }


async def _replayed(
    db: AsyncSession, clock: scan_replay.BenchClock | None, *, scan: bool
) -> dict[str, Any] | None:
    """What this `client_id` was answered the first time, or None for a new beep («СК-20»).

    An event it wrote is answered again as a success, `replayed: true`; a
    refusal kept for it is raised again with its own status and sentence
    (`ReplayedRefusalError`, which the refusal counter passes untouched). Read
    before anything else about the table: a table retired since, or a holder
    gone, must not turn the device's own earlier write into a refusal.
    """
    if clock is None or clock.client_id is None:
        return None
    event = (
        await db.execute(select(StageEvent).where(StageEvent.client_id == clock.client_id))
    ).scalar_one_or_none()
    if event is not None:
        unit = await db.get(BatteryUnit, event.unit_id)
        assert unit is not None  # noqa: S101 — the event's FK is RESTRICT
        worker = await db.get(Worker, event.worker_id) if event.worker_id is not None else None
        workplace = (
            await db.get(Workplace, event.workplace_id) if event.workplace_id is not None else None
        )
        result = await _scan_result(
            db, unit, event, worker, workplace.code if workplace is not None else ""
        )
        if scan:
            result["stock_shortage"] = []
        # «СК-20c»: the replay never consults the declaration its write consumed.
        result.update(clock.ignoring_declaration().fields())
        result["replayed"] = True
        return result
    refusal = (
        await db.execute(
            select(ScanRefusal.http_status, ScanRefusal.detail).where(
                ScanRefusal.client_id == clock.client_id
            )
        )
    ).first()
    if refusal is not None:
        raise scan_replay.ReplayedRefusalError(refusal.http_status or 409, refusal.detail)
    return None


async def _holder(
    db: AsyncSession, workplace_id: int, clock: scan_replay.BenchClock | None
) -> Worker | None:
    """The person this scan pays: the holder at the bench time when it was taken, else now."""
    if clock is not None and clock.taken:
        return await production_reads.binding_at(db, workplace_id, clock.at)
    return await _credited_worker(db, workplace_id)


async def _held_back(refused: ConflictError, clock: scan_replay.BenchClock | None) -> ConflictError:
    """A chain refusal of a queued scan becomes «retry in a minute» («СК-20»); the rest stand.

    Only with the evidence (`BenchClock.waits_for_chain`): a device the
    server heard from at the bench time has nothing in a queue to wait for.
    Each answer counts one attempt for the beep, said as `attempts`.
    """
    if clock is not None and refused.detail in CHAIN_REFUSALS and clock.waits_for_chain():
        return scan_replay.ChainWaitError(await scan_replay.count_chain_wait(clock.client_id))
    return refused


async def _clamped(
    db: AsyncSession, serial: str, clock: scan_replay.BenchClock | None
) -> scan_replay.BenchClock | None:
    """A taken bench time never earlier than the pack's previous step («СК-20»).

    A device whose clock ran behind would otherwise file a solder before the
    weld it follows. A read without the lock: the pack's row lock comes later,
    and a step that lands in between is refused or replayed by the chain rule.
    """
    # Not `_clean_serial`: a malformed serial is refused later, in today's order.
    clean = (serial or "").strip()
    if clock is None or not clock.taken or not SERIAL_RE.fullmatch(clean):
        return clock
    floor = (
        await db.execute(
            select(func.max(StageEvent.scanned_at))
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .where(BatteryUnit.serial == clean, StageEvent.stage != "reprint")
        )
    ).scalar_one_or_none()
    return clock if floor is None else clock.clamped(floor)


async def _credit_note(
    db: AsyncSession,
    workplace_id: int,
    serial: str,
    worker: Worker | None,
    clock: scan_replay.BenchClock | None,
    exported: date | None = None,
) -> None:
    """Journal a queued scan paid to someone who no longer holds the table («СК-20»).

    The one case a person could dispute: the binding at the bench time paid
    one name while another (or nobody) stands at the table as the queue
    flushes. Silent when the two are the same person -- unless the bench
    time fell on `exported`, a day already shipped («СК-20c»): then the line
    says so, and a scan with no credit line to carry it gets a line of its own.
    """
    if clock is None or not clock.taken:
        return
    day = exported.strftime("%d.%m.%Y") if exported is not None else None
    tail = EXPORTED_DAY_TAIL.format(date=day) if day is not None else ""
    if worker is not None:
        holder = await _credited_worker(db, workplace_id)
        if holder is None or holder.id != worker.id:
            db.add(
                AdminActionLog(
                    admin_name=SYSTEM_ACTOR,
                    action_type=JOURNAL_ACTION,
                    description=CREDIT_BY_BINDING.format(
                        serial=serial,
                        name=worker.full_name,
                        at=to_kyiv(clock.at).strftime("%H:%M"),
                        sent=to_kyiv(clock.arrived).strftime("%H:%M"),
                        now=holder.full_name if holder is not None else NOBODY_AT_TABLE,
                    )
                    + tail,
                    subject_worker_id=worker.id,
                )
            )
            return
    if day is None:
        return
    db.add(
        AdminActionLog(
            admin_name=SYSTEM_ACTOR,
            action_type=JOURNAL_ACTION,
            description=EXPORTED_DAY_LINE.format(
                serial=serial,
                at=to_kyiv(clock.at).strftime("%H:%M"),
                date=day,
                name=worker.full_name if worker is not None else NOBODY_AT_TABLE,
                sent=to_kyiv(clock.arrived).strftime("%H:%M"),
            ),
            subject_worker_id=worker.id if worker is not None else None,
        )
    )


async def _mark_exported_day(
    db: AsyncSession, serial: str, clock: scan_replay.BenchClock | None
) -> exported_day.Correction | None:
    """A trusted bench time on a shipped date marks that date («СК-20c», «В-65» ★ a). No commit.

    The scan is written backdated all the same and paid to the holder at the
    bench time; the day takes «Х-9»'s own mark (`exported_day.
    mark_changed_after_export`), set by the system and never through anybody's
    rights. A date a concurrent scan has just marked is no longer exported:
    nothing more to mark.
    """
    if clock is None or not clock.taken:
        return None
    work_date = to_kyiv(clock.at).date()
    if not await exported_day.day_is_exported(db, work_date):
        return None
    reason = EXPORTED_DAY_REASON.format(serial=serial, at=to_kyiv(clock.at).strftime("%H:%M"))
    try:
        return await exported_day.mark_changed_after_export(db, work_date, None, reason)
    except HTTPException:
        return None


async def _after_trusted_write(
    db: AsyncSession,
    workplace_code: str,
    clock: scan_replay.BenchClock | None,
    marked: exported_day.Correction | None,
) -> None:
    """After the commit: the declaration is spent, and a marked day is told («СК-20c»).

    The supervisors' Telegram is read here and sent detached: a scan answer
    never waits on Telegram, or the station would time out and resend.
    """
    if clock is None or not clock.taken:
        return
    await scan_replay.consume_declaration(workplace_code, clock.client_id)
    if marked is not None:
        await exported_day.tell_day_marked(db, marked)


def _with_clock(result: dict[str, Any], clock: scan_replay.BenchClock | None) -> None:
    """Add the bench clock's fields to a fresh answer, and log a corrected time."""
    if clock is None:
        return
    result.update(clock.fields())
    result["replayed"] = False
    if clock.corrected:
        logger.warning(
            "[PRODUCTION] Scan %s at %s: the device clock said %s, outside the window; "
            "stored at the arrival time",
            result["unit"]["serial"],
            result["event"]["workplace_code"],
            clock.client_at.isoformat() if clock.client_at is not None else None,
        )


async def record_scan(
    db: AsyncSession,
    serial: str,
    workplace_code: str,
    source: ScanSource = "station",
    clock: scan_replay.BenchClock | None = None,
) -> dict[str, Any]:
    """A plain scan at an assembly, welding, soldering or packing table.

    Packing («ЗВ-3») writes `packed` and nothing else follows from it here: no
    label job (a scan never prints), and no norm, clock or premium -- those
    readers count the work stages by name and `packed` is none of them.

    The event is credited to whoever holds the table at this moment, and its
    `specialization_code` is that person's post now — a promotion next month
    must not reprice this scan. `pass_no` is the pack's rework pass, so the
    second weld after a rework is a new fact and a second beep is a duplicate.

    `clock` is the record at the bench («СК-20», `services/scan_replay.py`):
    a scan the station kept through an outage is answered with what its first
    send recorded, stored at its bench time and credited to whoever held the
    table then. None is today's path.
    """
    replay = await _replayed(db, clock, scan=True)
    if replay is not None:
        return replay
    workplace = await _active_workplace(db, workplace_code)
    # «Р-27p» (P-163 D4): the printer's test label answers before the holder
    # and stage rules, so a table being set up with nobody seated answers too
    # -- that is the moment a scanner is tested. Nothing is written: no event,
    # no kept refusal, no counter, no streak (a 200 never reaches
    # `count_refusals`). Stripped, not `_clean_serial`: a malformed serial keeps
    # today's order of refusals.
    if (serial or "").strip() == ALL_ZERO_SERIAL:
        return {"diagnostic": True, "detail": SCANNER_WORKS}
    clock = await _clamped(db, serial, clock)
    # Read before the stage and not after it: on a table whose kind was never
    # set, the person standing there is what decides which stage this is. One
    # read for both answers, so the scan is credited to the same person whose
    # post named the stage -- two reads around the pack's row lock could
    # disagree, and the event would say a stage nobody at the table works.
    worker = await _holder(db, workplace.id, clock)
    kind = await _effective_kind(db, workplace, worker)
    if kind == "testing":
        raise ConflictError(TESTING_NEEDS_VERDICT)
    if kind not in _SCAN_STAGE and kind != "packing":
        raise ConflictError(_no_stage_refusal(workplace, worker))
    assert kind is not None  # noqa: S101 — narrowed by the membership test above

    unit = await _unit_for_update(db, serial)
    # A resend that waited on the pack's lock behind its own first send.
    replay = await _replayed(db, clock, scan=True)
    if replay is not None:
        return replay
    _assert_live(unit)
    # Assembly takes both `printed` and `assembled` to `assembled`, so the
    # transition table cannot tell a blank from a repeat and the caller asks
    # the events instead. Silence is permission, and that is what lets a row
    # minted before «П-1» be counted the first time somebody scans it.
    if kind == "assembly":
        repeat = await _assembly_duplicate(db, unit)
        if repeat is not None:
            raise repeat
    # «ЗВ-5»: the pack's own order decides what this table requires.
    route = await unit_route(db, unit)
    try:
        target = _next_stage(unit.current_stage, kind, route=route)
    except _SamePassError as same:
        raise await _duplicate_refusal(db, unit, same.stage, passed_on=True) from None
    except ConflictError as refused:
        raise await _held_back(refused, clock) from None
    # «ЗВ-0a»: the scan that takes the pack out of `printed`, at whichever stage.
    first_scan = unit.current_stage == "printed"

    event = StageEvent(
        unit_id=unit.id,
        stage=target,
        pass_no=unit.rework_pass,
        worker_id=worker.id if worker is not None else None,
        specialization_code=worker.specialization if worker is not None else None,
        workplace_id=workplace.id,
        scanned_at=clock.at if clock is not None else now_kyiv(),
        source=source,
        client_id=clock.client_id if clock is not None else None,
    )
    # The unique index is the backstop for a race the row lock above did not
    # see (a pack whose stage cache disagrees with its events). A savepoint, so
    # the collision can still be answered with the time and the person.
    # «СК-27» (finding 3): a `client_id` written by a concurrent send of the
    # same beep is that beep's replay, answered as a later retry is -- not a 500.
    try:
        async with db.begin_nested():
            db.add(event)
            await db.flush()
    except IntegrityError as exc:
        name = _constraint_name(exc)
        if name == "uq_stage_events_client_id":
            replay = await _replayed(db, clock, scan=True)
            if replay is not None:
                return replay
            raise
        if name != "uq_stage_events_unit_stage_pass":
            raise
        raise await _duplicate_refusal(db, unit, target) from None

    unit.current_stage = target
    await db.flush()
    # «У-7»: the pack exists now, and with the switch on it takes its own
    # components off the shelf in this same transaction. A short shelf is a
    # sentence on the result line, never a refused scan. «ЗВ-0a»: on the pack's
    # first stage scan, whichever table that is -- and still on an assembly
    # scan, which is what writes off a row minted before «П-1». Once a pack:
    # `write_off_unit` ends on an existing row.
    shortage = (
        await scan_write_off.write_off_unit(db, unit, worker)
        if first_scan or target == "assembled"
        else []
    )
    result = await _scan_result(db, unit, event, worker, workplace.code)
    result["stock_shortage"] = shortage
    _with_clock(result, clock)
    marked = await _mark_exported_day(db, unit.serial, clock)
    await _credit_note(
        db, workplace.id, unit.serial, worker, clock, marked.work_date if marked else None
    )
    await db.commit()
    await _after_trusted_write(db, workplace.code, clock, marked)

    await _notify([_station_topic(workplace.code), "production"], "scan")
    # «Ж-4a»: an open «Склад» refetches when the scan moved a shelf.
    await warehouse_ledger.announce(db)
    return result


async def _ready_repeat(db: AsyncSession, unit: BatteryUnit, at: datetime) -> None:
    """Refuse a second «Готово» for a ready pack within READY_REPEAT_MINUTES («СК-22»).

    Only while the pack is `ready`: a pack the tester failed in between is
    re-tested as freely as ever. Past the window a re-test stays what the
    11.09.2026 decision allows -- a ready pack may be checked again.
    """
    if unit.current_stage != "ready":
        return
    last = (
        await db.execute(
            select(func.max(StageEvent.scanned_at)).where(
                StageEvent.unit_id == unit.id, StageEvent.stage == "tested_ok"
            )
        )
    ).scalar_one_or_none()
    window = timedelta(minutes=READY_REPEAT_MINUTES)
    if last is None or at - last >= window:
        return
    raise ConflictError(
        READY_REPEAT.format(
            time=to_kyiv(last).strftime("%H:%M"),
            minutes=scan_replay.minutes_left(last + window, now_kyiv()),
        )
    )


async def record_test_result(
    db: AsyncSession,
    serial: str,
    workplace_code: str,
    verdict: Verdict,
    defect_reason: str | None = None,
    defect_stage: str | None = None,
    clock: scan_replay.BenchClock | None = None,
) -> dict[str, Any]:
    """The testing table's verdict: «Готово» moves the pack to ready, «Брак» to defect.

    A defect pack may be tested again as often as anyone likes (re-test is
    free); an ok verdict clears its defect fields. Only a testing table gives a
    verdict. A second «Готово» within ten minutes is the same pack scanned
    twice and is refused («СК-22»). `clock` is `record_scan`'s («СК-20»).
    """
    replay = await _replayed(db, clock, scan=False)
    if replay is not None:
        return replay
    workplace = await _active_workplace(db, workplace_code)
    clock = await _clamped(db, serial, clock)
    worker = await _holder(db, workplace.id, clock)
    kind = await _effective_kind(db, workplace, worker)
    if kind != "testing":
        if kind in _SCAN_STAGE or kind == "packing":
            raise ConflictError(VERDICT_ONLY_AT_TESTING.format(label=workplace.label_uk))
        raise ConflictError(_no_stage_refusal(workplace, worker))

    ok = verdict == "ok"
    reason: str | None = None
    stage: str | None = None
    if not ok:
        reason, stage = await _defect_fields(db, defect_reason, defect_stage)

    unit = await _unit_for_update(db, serial)
    replay = await _replayed(db, clock, scan=False)
    if replay is not None:
        return replay
    _assert_live(unit)
    route = await unit_route(db, unit)
    try:
        target = _next_stage(unit.current_stage, "testing", verdict, route)
    except ConflictError as refused:
        raise await _held_back(refused, clock) from None
    # «ЗВ-0a»: with nothing ticked before «ВТК» this may be the pack's first scan.
    first_scan = unit.current_stage == "printed"
    at = clock.at if clock is not None else now_kyiv()
    if ok:
        await _ready_repeat(db, unit, at)

    event = StageEvent(
        unit_id=unit.id,
        stage="tested_ok" if ok else "tested_defect",
        pass_no=unit.rework_pass,
        worker_id=worker.id if worker is not None else None,
        specialization_code=worker.specialization if worker is not None else None,
        workplace_id=workplace.id,
        scanned_at=at,
        source="station",
        defect_reason=reason,
        defect_stage=stage,
        client_id=clock.client_id if clock is not None else None,
    )
    db.add(event)
    unit.current_stage = target
    unit.defect_reason = reason
    unit.defect_stage = stage
    await db.flush()
    # «У-7» on the first stage scan («ЗВ-0a»), as `record_scan` does it.
    shortage = await scan_write_off.write_off_unit(db, unit, worker) if first_scan else []
    result = await _scan_result(db, unit, event, worker, workplace.code)
    result["stock_shortage"] = shortage
    _with_clock(result, clock)
    marked = await _mark_exported_day(db, unit.serial, clock)
    await _credit_note(
        db, workplace.id, unit.serial, worker, clock, marked.work_date if marked else None
    )
    event_id = event.id
    await db.commit()
    await _after_trusted_write(db, workplace.code, clock, marked)

    await _notify([_station_topic(workplace.code), "production"], "scan" if ok else "defect")
    if first_scan:
        await warehouse_ledger.announce(db)
    if not ok:
        quality_alerts.schedule_defect_check(event_id)
    return result


# =============================================================================
# A defect found at a work table («КЯ-1», 25.10.2026)
# =============================================================================


def _assert_floor_holdable(unit: BatteryUnit, kind: str, route: Route = FULL_ROUTE) -> None:
    """Refuse a pack this table cannot be holding: past it, or not yet at it.

    `_next_stage` is the line's table: a pack it would move on is the one this
    table receives, and its same-pass refusal is a pack at this table's own
    stage -- but welding answers that for a soldered pack too, so the stage is
    compared. A pack short of the table keeps the scan's own refusal
    (NOT_WELDED); anything later, `ready` included, gets the past-table one.
    The table's demand is the route's, as for a scan («ЗВ-0a»).
    """
    own = _SCAN_STAGE[kind]
    current = unit.current_stage
    try:
        _next_stage(current, kind, None, route)
    except _SamePassError:
        if current == own:
            return
    except ConflictError:
        if current in _PASS_ORDER and _PASS_ORDER.index(current) < _PASS_ORDER.index(own):
            raise
    else:
        return
    raise ConflictError(FLOOR_DEFECT_PAST_TABLE.format(serial=unit.serial))


async def _floor_defect(
    db: AsyncSession,
    workplace: Workplace,
    holder: Worker | None,
    serial: str,
    defect_reason: str | None,
    defect_stage: str | None,
    reader: Worker | None = None,
) -> dict[str, Any]:
    """Write the defect a work table found, the station's and the phone's one body.

    The event is the `tested_defect` a testing verdict writes, with source
    `found`: the table, its holder at this moment (nobody, when the table is
    free -- written all the same, like a scan), the pack's pass, the reason and
    the stage. `found` is what keeps it out of everybody's testing work; the
    producer of the named stage is charged by `core.defects.producer_stage`
    exactly as for a verdict («П-5»).

    Only a pack this table can hold is accepted -- the stage it receives or its
    own, as `_next_stage` reads them -- and only a stage the pack has reached on
    its current pass: otherwise a table could charge the welder or the assembler
    for a pack it never had, a `ready` one included, which is the testing
    bench's («П-3»). `reader` is `_scan_result`'s: the person on his own phone,
    nobody at a table.
    """
    kind = await _effective_kind(db, workplace, holder)
    if kind == "testing":
        raise ConflictError(FLOOR_DEFECT_AT_TESTING)
    if kind == "packing":
        raise ConflictError(NO_DEFECT_AT_PACKING)
    if kind not in _FLOOR_DEFECT_STAGES:
        raise ConflictError(_no_stage_refusal(workplace, holder))
    assert kind is not None  # noqa: S101 — narrowed by the membership test above

    allowed = _FLOOR_DEFECT_STAGES[kind]
    reason, _ = await _defect_fields(db, defect_reason, None)
    stage = clean_reason(defect_stage) or _FLOOR_DEFECT_DEFAULT[kind]
    if stage not in allowed:
        raise ValidationError(FLOOR_DEFECT_STAGE.format(allowed=", ".join(allowed)))

    unit = await _unit_for_update(db, serial)
    _assert_live(unit)
    if unit.current_stage == "scrapped":
        raise ConflictError(SCRAPPED)
    if unit.current_stage == "printed":
        raise ConflictError(DEFECT_ON_A_BLANK.format(serial=unit.serial))
    if unit.current_stage == "defect":
        raise ConflictError(IN_DEFECT)
    _assert_floor_holdable(unit, kind, await unit_route(db, unit))
    reached = PRODUCER_EVENT[stage]
    if _PASS_ORDER.index(reached) > _PASS_ORDER.index(unit.current_stage):
        raise ConflictError(FLOOR_DEFECT_NOT_REACHED.format(serial=unit.serial, stage=stage))

    event = StageEvent(
        unit_id=unit.id,
        stage="tested_defect",
        pass_no=unit.rework_pass,
        worker_id=holder.id if holder is not None else None,
        specialization_code=holder.specialization if holder is not None else None,
        workplace_id=workplace.id,
        scanned_at=now_kyiv(),
        source="found",
        defect_reason=reason,
        defect_stage=stage,
    )
    db.add(event)
    unit.current_stage = "defect"
    unit.defect_reason = reason
    unit.defect_stage = stage
    await db.flush()
    result = await _scan_result(db, unit, event, holder, workplace.code, reader)
    done = FLOOR_DEFECT_DONE.format(
        serial=unit.serial, reason=reason or FLOOR_DEFECT_NO_REASON, stage=stage
    )
    result["message"] = done if holder is not None else f"{done} {UNATTRIBUTED_MESSAGE}"
    event_id = event.id
    await db.commit()

    await _notify([_station_topic(workplace.code), "production"], "defect")
    quality_alerts.schedule_defect_check(event_id)
    return result


async def record_floor_defect(
    db: AsyncSession,
    serial: str,
    workplace_code: str,
    defect_reason: str | None = None,
    defect_stage: str | None = None,
) -> dict[str, Any]:
    """«Брак» at an assembly, welding or soldering station: the table's holder found it.

    The holder is read before the stage, as `record_scan` reads it: on a table
    whose kind was never set, the person standing there names the trade.
    """
    workplace = await _active_workplace(db, workplace_code)
    holder = await _credited_worker(db, workplace.id)
    return await _floor_defect(db, workplace, holder, serial, defect_reason, defect_stage)


async def my_table_defect(
    db: AsyncSession,
    worker: Worker,
    serial: str,
    defect_reason: str | None = None,
    defect_stage: str | None = None,
) -> dict[str, Any]:
    """The same «Брак» from the holder's phone: the binding is the table and the holder."""
    _, workplace = await _my_table(db, worker)
    return await _floor_defect(
        db, workplace, worker, serial, defect_reason, defect_stage, reader=worker
    )


# =============================================================================
# The defect shelf: manual defect, rework, scrap (CORRECT_PRODUCTION since «КЯ-4»)
# =============================================================================


async def _assert_reached(db: AsyncSession, actor: Worker, people: list[Worker]) -> None:
    """A correction acts on somebody else's pay, so it asks `foreman_service.reaches`.

    The one answer to «чиї це люди»: a holder of LEAD_EVERYONE reaches the
    plant and is never refused here; a senior reaches his trade and its
    trainees; anybody else reaches only himself. The refusal names the person
    and who can make the correction instead.
    """
    reach, own_posts = await print_reach_of(db, actor)
    for person in people:
        if not reaches(actor, person, reach, own_posts):
            name = mask_person(actor, person)["full_name"]
            raise ForbiddenError(CORRECTION_OFF_SECTION.format(name=name))


async def _assert_charges_reached(
    db: AsyncSession, actor: Worker, unit: BatteryUnit, new_stage: str | None = None
) -> None:
    """The defect shelf's three acts touch the pay of whoever the defects charge.

    The stages read are `new_stage`, the one a new mark would charge, and --
    while the pack is in defect -- every stage its current pass's
    `tested_defect` events name. Those come from the events, never from
    `battery_units.defect_stage`, which «Позначити брак» overwrites: a senior
    cannot re-mark another trade's defect under his own and then reopen or
    scrap it. The field is read only for a pack in defect whose pass has no
    such event at all (a repair, an import), a state no mark can produce. The
    maker of each stage (`core.credit.charged_scan`, the scan the net count
    charges) must be one of the actor's people; a defect that charges nobody
    («ВТК», no stage, a scan nobody was bound for) stays open to every
    corrector. No paid-day check here: the debit lands on the day the defect
    is found, which is today.
    """
    history = await credit_reads.unit_history(db, unit.id)
    stages = [new_stage]
    if unit.current_stage == "defect":
        found = [
            event.defect_stage
            for event in history
            if event.stage == "tested_defect" and event.pass_no == unit.rework_pass
        ]
        stages += found or [unit.defect_stage]
    makers = [
        charged_scan(history, unit.rework_pass, made)
        for made in dict.fromkeys(producer_stage(stage) for stage in stages)
        if made is not None
    ]
    ids = list(dict.fromkeys(m.worker_id for m in makers if m and m.worker_id is not None))
    people = [person for person in [await db.get(Worker, i) for i in ids] if person is not None]
    await _assert_reached(db, actor, people)


async def mark_defect(
    db: AsyncSession,
    serial: str,
    defect_reason: str | None,
    defect_stage: str | None,
    actor: Worker,
) -> dict[str, Any]:
    """A defect spotted away from the testing table (the K5 «any stage» case).

    The same effect as a failed test: a `tested_defect` event, source `manual`,
    no table. The event names the person who marked it, so the defect shelf can
    say who found it and the dashboard's «nobody bound» count is not inflated
    by decisions made at a desk.
    """
    reason, stage = await _defect_fields(db, defect_reason, defect_stage)
    unit = await _unit_for_update(db, serial)
    _assert_live(unit)
    if unit.current_stage == "scrapped":
        raise ConflictError(SCRAPPED)
    # A defect is a judgement about a pack, and a blank is not a pack yet:
    # the label was printed and nobody scanned it on a holder («П-1»).
    if unit.current_stage == "printed":
        raise ConflictError(DEFECT_ON_A_BLANK.format(serial=unit.serial))
    await _assert_charges_reached(db, actor, unit, stage)

    event = StageEvent(
        unit_id=unit.id,
        stage="tested_defect",
        pass_no=unit.rework_pass,
        worker_id=actor.id,
        specialization_code=actor.specialization,
        workplace_id=None,
        scanned_at=now_kyiv(),
        source="manual",
        defect_reason=reason,
        defect_stage=stage,
    )
    db.add(event)
    unit.current_stage = "defect"
    unit.defect_reason = reason
    unit.defect_stage = stage
    battery_name = await _battery_name(db, unit.battery_id)
    _journal(
        db,
        actor,
        f"Брак вручну: виріб {unit.serial} («{battery_name}»), "
        f"причина «{reason or 'не вказано'}», етап «{stage}»",
    )
    await db.flush()
    view = unit_view(unit, battery_name)
    event_id = event.id
    await db.commit()

    await _notify(["production"], "defect")
    quality_alerts.schedule_defect_check(event_id)
    return view


async def rework_unit(db: AsyncSession, serial: str, actor: Worker) -> dict[str, Any]:
    """Open a defect pack for another pass through the line.

    Back to `assembled`, `rework_pass + 1`, defect fields cleared: the next weld
    is a new pass and therefore a new fact. Nine passes are eight reworks; past
    that `ck_battery_units_rework_pass` refuses at the flush and main.py answers
    with its sentence.
    """
    unit = await _unit_for_update(db, serial)
    if unit.current_stage != "defect":
        raise ConflictError(REWORK_ONLY_DEFECT)
    await _assert_charges_reached(db, actor, unit)
    unit.current_stage = "assembled"
    unit.rework_pass = unit.rework_pass + 1
    unit.defect_reason = None
    unit.defect_stage = None
    await db.flush()

    battery_name = await _battery_name(db, unit.battery_id)
    _journal(
        db,
        actor,
        f"Повторний прохід: виріб {unit.serial} («{battery_name}»), прохід {unit.rework_pass}",
    )
    view = unit_view(unit, battery_name)
    await db.commit()

    await _notify(["production"], "defect")
    return view


async def scrap_unit(db: AsyncSession, serial: str, actor: Worker) -> dict[str, Any]:
    """Take a defect pack off the shelf for good. It keeps why it failed."""
    unit = await _unit_for_update(db, serial)
    if unit.current_stage != "defect":
        raise ConflictError(SCRAP_ONLY_DEFECT)
    await _assert_charges_reached(db, actor, unit)
    unit.current_stage = "scrapped"
    await db.flush()

    battery_name = await _battery_name(db, unit.battery_id)
    _journal(db, actor, f"Списано: виріб {unit.serial} («{battery_name}»)")
    view = unit_view(unit, battery_name)
    await db.commit()

    await _notify(["production"], "defect")
    return view


# =============================================================================
# «Зарахувати іншому»: a scan credited to the person who did the work («КЯ-4»)
# =============================================================================

# The scans that are work. A reprint is a label: crediting it to anybody pays
# nobody anything, and «П-8» erases those rows with their label.
RECREDIT_STAGES = ("assembled", "welded", "soldered", "tested_ok", "tested_defect")
REASON_MIN, REASON_MAX = 5, 300

# How the journal names a stage — the words of the pack's own timeline
# (`EVENT_STAGE_LABELS` in `features/production/stageLabels.ts`).
STAGE_WORDS = {
    "assembled": "Зібрано",
    "welded": "Зварено",
    "soldered": "Спаяно",
    "tested_ok": "ВТК: готово",
    "tested_defect": "ВТК: брак",
}


async def creditable_people(db: AsyncSession, actor: Worker) -> list[dict[str, Any]]:
    """Whom this corrector may credit a scan to, in the house order.

    The same three filters `recredit_event` applies, so the picker never
    offers a name the route then refuses: on the floor today, one of the
    actor's people (`foreman_service.reaches`), and never the actor himself.
    `production_role` is the trade the post scans for, when it has one, so the
    dialog can offer the welders for a weld.
    """
    reach, own_posts = await print_reach_of(db, actor)
    workers = [
        worker
        for worker in (await db.execute(select(Worker).where(*on_the_floor_today()))).scalars()
        if worker.id != actor.id and reaches(actor, worker, reach, own_posts)
    ]
    trades = await post_trades(db)
    out: list[dict[str, Any]] = []
    for worker in await sort_workers(db, workers):
        trade = trades.get(str(worker.specialization or ""))
        out.append(
            {
                "worker_id": worker.id,
                "full_name": worker.full_name,
                "post_label": post_label(worker.specialization) or None,
                "production_role": trade.production_role if trade is not None else None,
            }
        )
    return out


async def _assert_days_unpaid(
    db: AsyncSession, actor: Worker, days: set[date], people: list[Worker]
) -> None:
    """A paid day is frozen: no correction moves credit on or off it.

    Paid is a `paid_days` line of a payout neither of which is voided -- the
    reading the payments panel shares -- or, since «ПР-1», a live premium line
    (`premium.premium_paid_day`, the norm balance's reading): the premium was
    priced on the day's credit, so moving it would change money already
    handed over. A void returns the day to the corrections. The earliest paid
    day is named, for the first person who has one.
    """
    for person in people:
        paid = (
            await db.execute(
                select(PaidDay.work_date)
                .join(Payout, Payout.id == PaidDay.payout_id)
                .where(
                    PaidDay.worker_id == person.id,
                    PaidDay.work_date.in_(sorted(days)),
                    PaidDay.voided_at.is_(None),
                    Payout.voided_at.is_(None),
                )
                .order_by(PaidDay.work_date)
                .limit(1)
            )
        ).scalar_one_or_none()
        if paid is not None:
            raise ConflictError(
                RECREDIT_PAID_DAY.format(
                    day=f"{paid:%d.%m.%Y}", name=mask_person(actor, person)["full_name"]
                )
            )
    by_id = {person.id: person for person in people}
    found = await premium.premium_paid_day(
        db, [(person.id, day) for person in people for day in days]
    )
    if found is not None:
        worker_id, day, receipt = found
        raise ConflictError(
            premium.paid_day_refusal(
                day, receipt, mask_person(actor, by_id[worker_id])["full_name"]
            )
        )


class NobodysScanError(ForbiddenError):
    """A nobody's scan outside the actor's trade («КЯ-17»): a run of them is refused whole."""


# The stage a trade's own scan makes; assembly and the tester's verdicts have
# no post of their own, so no senior's trade owns them.
_STAGE_PRODUCTION_ROLE: dict[str, ProductionRole] = {
    "welded": "welding",
    "soldered": "soldering",
}


async def _nobodys_scan_refusal(
    db: AsyncSession, event: StageEvent, actor: Worker
) -> NobodysScanError | None:
    """Why `actor` may not credit this nobody's scan at all, or None («КЯ-17», 31.10.2026).

    A named scan asks `_assert_reached` about both sides; a nobody's has no
    «before», so without this a senior with a trade reach could credit a
    welded scan nobody signed for to one of his solderers. A plant reach
    (`lead_everyone`: the shift lead, the director) credits any stage. Any
    other reach credits only the stage its trade scans: the production roles
    of the posts it covers -- the trade, its trainees (a trainee counts as
    the post he trains for), the actor's own post -- read off the dictionary
    (`post_roles.post_trades`). A `no_trade` reach has no role. Fails closed:
    a post the dictionary does not know gives no role.
    """
    reach, own_posts = await print_reach_of(db, actor)
    if reach.kind == "plant":
        return None
    stage_role = _STAGE_PRODUCTION_ROLE.get(event.stage)
    if stage_role is None:
        return NobodysScanError(RECREDIT_NOBODYS_SHARED_STAGE)
    roles: set[ProductionRole] = set()
    if reach.kind == "trade":
        trades = await post_trades(db)
        for code in reach.trade | own_posts | {str(actor.specialization or "")}:
            trade = trades.get(code)
            if trade is not None and trade.production_role is not None:
                roles.add(trade.production_role)
    if stage_role not in roles:
        return NobodysScanError(RECREDIT_NOBODYS_OTHER_TRADE)
    return None


async def _recredit_refusal(
    db: AsyncSession,
    event: StageEvent,
    worker_id: int,
    person: Worker | None,
    actor: Worker,
) -> DomainError | None:
    """Why this scan may not be credited to `person`, or None when it may («КЯ-4», «КЯ-13»).

    The one rule for the single «Зарахувати іншому» and for a run of nobody's
    scans: the single route raises what this returns, the batch lists its
    sentence beside the scan. `person` is the card `worker_id` names among
    the people on the floor today, None when it is not one of them. Returned
    rather than raised so the batch keeps the status each refusal has always
    had on the single route. In the single route's order: not a work scan,
    the actor himself, off the floor, the person it already counts for, a
    nobody's scan of a stage outside the actor's trade («КЯ-17»,
    `_nobodys_scan_refusal`), a side outside the actor's reach, a paid day on
    either side.
    """
    if event.stage not in RECREDIT_STAGES:
        return ValidationError(RECREDIT_NOT_WORK)
    if worker_id == actor.id:
        return ConflictError(RECREDIT_SELF)
    if person is None:
        return ValidationError(RECREDIT_PERSON_NOT_FOUND)
    if event.worker_id == person.id:
        return ConflictError(RECREDIT_SAME_PERSON)

    if event.worker_id is None:
        nobodys = await _nobodys_scan_refusal(db, event, actor)
        if nobodys is not None:
            return nobodys

    before = await db.get(Worker, event.worker_id) if event.worker_id is not None else None
    sides = [p for p in (before, person) if p is not None]
    try:
        await _assert_reached(db, actor, sides)
        # The days this moves credit on: the scan's own, and the find day of
        # every defect charged to it -- its −1 moves with the scan («core.credit»).
        history = await credit_reads.unit_history(db, event.unit_id)
        days = {to_kyiv(event.scanned_at).date()}
        days |= {to_kyiv(found).date() for found in debit_times(history, event.id)}
        await _assert_days_unpaid(db, actor, days, sides)
    except (ForbiddenError, ConflictError) as refusal:
        return refusal
    return None


async def recredit_event(
    db: AsyncSession, event_id: int, worker_id: int, reason: str | None, actor: Worker
) -> dict[str, Any]:
    """Credit one work scan to somebody else, on the record («КЯ-4», 25.10.2026).

    One transaction: the correction row (who it said before, who now, the
    reason, by whom), the event repointed at the new person with his post of
    today as the snapshot, and the journal line. The event's time, stage,
    table and pass stay as they were — the pack's history does not move, only
    whose work it was. Every reader counts `stage_events.worker_id`, so the
    board, the norm and the period figures follow at the next read.

    Refused: an event that is not a work scan (a reprint), a person who is not
    on the floor today (archived, hidden, not started yet, the order partner),
    the person it is already credited to, and a reason under five characters
    (the schema says the same, `ck_stage_event_corrections_reason`). And three
    refusals about whose pay this is: the actor himself as the new person, at
    any rank; a person on either side who is not one of the actor's people
    (`_assert_reached`); and a scan whose Kyiv day is already paid to either
    side (`_assert_days_unpaid`), the scan's own day or the find day of a
    defect charged to it, whose −1 moves with it -- a paid day is frozen.
    """
    text = " ".join((reason or "").split())
    if len(text) < REASON_MIN:
        raise ValidationError(RECREDIT_REASON_SHORT)
    if len(text) > REASON_MAX:
        raise ValidationError(RECREDIT_REASON_LONG)

    event = (
        await db.execute(select(StageEvent).where(StageEvent.id == event_id).with_for_update())
    ).scalar_one_or_none()
    if event is None:
        raise NotFoundError(RECREDIT_EVENT_NOT_FOUND)
    person = (
        await db.execute(select(Worker).where(Worker.id == worker_id, *on_the_floor_today()))
    ).scalar_one_or_none()
    refusal = await _recredit_refusal(db, event, worker_id, person, actor)
    if refusal is not None:
        raise refusal
    assert person is not None  # noqa: S101 — `_recredit_refusal` refuses a missing person

    before = await db.get(Worker, event.worker_id) if event.worker_id is not None else None
    before_name = before.full_name if before is not None else None
    # The timeline reads «приховано» for this scan, and so does the answer («Ж-15c»).
    from_name = (await stealth_mask(db, actor)).name(event.worker_id, before_name)

    db.add(
        StageEventCorrection(
            event_id=event.id,
            from_worker_id=event.worker_id,
            from_worker_name=before_name,
            to_worker_id=person.id,
            to_worker_name=person.full_name,
            from_specialization_code=event.specialization_code,
            to_specialization_code=person.specialization,
            reason=text,
            corrected_at=now_kyiv(),
            corrected_by_id=actor.id,
            corrected_by_name=actor.full_name,
        )
    )
    event.worker_id = person.id
    event.specialization_code = person.specialization

    unit = await db.get(BatteryUnit, event.unit_id)
    assert unit is not None  # noqa: S101 — RESTRICT: a scan's pack cannot be gone
    battery_name = await _battery_name(db, unit.battery_id)
    _journal(
        db,
        actor,
        f"Зараховано іншому: виріб {unit.serial} («{battery_name}»), "
        f"етап «{STAGE_WORDS[event.stage]}» {to_kyiv(event.scanned_at):%d.%m.%Y %H:%M} - "
        f"з {before_name or 'нікого'} на {person.full_name}, причина: {text}",
        about=person.id,
    )
    await db.flush()
    await db.commit()

    await _notify(["production"], "recredit")
    return {
        "event_id": event.id,
        "serial": unit.serial,
        "stage": event.stage,
        "from_worker_name": from_name,
        "to_worker_name": person.full_name,
    }


# «КЯ-13» (the owner, 28.10.2026: somebody worked at a table without signing in,
# and a whole run of packs has to go to that person): a run of nobody's scans at
# one table credited to one person in one act, every scan under the «КЯ-4» rule.
RECREDIT_BATCH_MAX = 200
RECREDIT_BATCH_TOO_MANY = (
    f"Забагато сканів ({{n}}) - звузьте проміжок, за раз не більше {RECREDIT_BATCH_MAX}"
)
RECREDIT_ALREADY_CREDITED = "Цей скан тим часом уже зараховано - відкрийте список ще раз."
RECREDIT_RUN_REVERSED = "Кінець проміжку раніше за початок - виправте час."
RECREDIT_RUN_TOO_LONG = "Проміжок - не довше доби. Зарахуйте кожен день окремо."
RECREDIT_RUN_TABLE_NOT_FOUND = "Стіл не знайдено. Оновіть сторінку."


def _kyiv_moment(value: datetime) -> datetime:
    """A bound the dialog sent: a time without an offset is the plant's clock."""
    return value.replace(tzinfo=KYIV_TZ) if value.tzinfo is None else value


async def recredit_unattributed(
    db: AsyncSession,
    workplace_id: int,
    start: datetime,
    end: datetime,
    to_worker_id: int,
    reason: str | None,
    actor: Worker,
    preview: bool,
) -> dict[str, Any]:
    """Credit every nobody's scan at one table between `start` and `end` to one person («КЯ-13»).

    The scans are the board's «Не зараховано нікому» (`production_reads.nobodys_work`)
    at this table, both bounds inclusive; a named person's scan in the window
    is not touched -- re-crediting named work stays one scan at a time
    («КЯ-4»). Every scan gets the verdict `_recredit_refusal` gives the single
    route -- a paid day, the actor himself, out of reach, off the floor --
    and, on the commit, «вже зараховано» for a scan somebody credited since
    the list was read.

    `preview` reads and writes nothing. The commit repeats every check: the
    scans are locked in id order (`with_for_update`, the order two batches
    over one table take the locks in, so they cannot deadlock), nobody's is
    re-tested under the lock, and the rows that pass are credited -- one
    `stage_event_corrections` row each with one `corrected_at`, the event
    repointed as the single route does it, one journal line for the batch and
    one signal. The refused stay nobody's and are listed in the answer. Over
    `RECREDIT_BATCH_MAX` scans the call is refused whole, and so is a run
    holding one scan of a stage outside the actor's trade («КЯ-17»): the
    first such scan aborts it, preview and commit alike, with its sentence
    and its position («…: скан 14 з 37») -- nothing credited, no correction
    row, no journal line.
    """
    text = " ".join((reason or "").split())
    if len(text) < REASON_MIN:
        raise ValidationError(RECREDIT_REASON_SHORT)
    if len(text) > REASON_MAX:
        raise ValidationError(RECREDIT_REASON_LONG)
    start, end = _kyiv_moment(start), _kyiv_moment(end)
    if end < start:
        raise ValidationError(RECREDIT_RUN_REVERSED)
    if end - start > timedelta(days=1):
        raise ValidationError(RECREDIT_RUN_TOO_LONG)
    workplace = await db.get(Workplace, workplace_id)
    if workplace is None:
        raise NotFoundError(RECREDIT_RUN_TABLE_NOT_FOUND)

    # Chosen without a lock, then locked by id: a `FOR UPDATE` over the
    # nobody's filter would silently drop a scan credited meanwhile, and the
    # corrector is owed the sentence that says so.
    ids = list(
        (
            await db.execute(
                select(StageEvent.id)
                .where(
                    StageEvent.workplace_id == workplace.id,
                    StageEvent.scanned_at >= start,
                    StageEvent.scanned_at <= end,
                    *production_reads.nobodys_work(),
                )
                .order_by(StageEvent.id)
            )
        ).scalars()
    )
    if len(ids) > RECREDIT_BATCH_MAX:
        raise ValidationError(RECREDIT_BATCH_TOO_MANY.format(n=len(ids)))

    query = select(StageEvent).where(StageEvent.id.in_(ids)).order_by(StageEvent.id)
    if not preview:
        # Re-read under the lock: a row already in the session would otherwise
        # keep the `worker_id` it was loaded with.
        query = query.with_for_update().execution_options(populate_existing=True)
    events = list((await db.execute(query)).scalars())
    person = (
        await db.execute(select(Worker).where(Worker.id == to_worker_id, *on_the_floor_today()))
    ).scalar_one_or_none()

    units = {
        unit.id: unit
        for unit in (
            await db.execute(
                select(BatteryUnit).where(BatteryUnit.id.in_({e.unit_id for e in events}))
            )
        ).scalars()
    }
    names = {
        battery_id: await _battery_name(db, battery_id)
        for battery_id in {unit.battery_id for unit in units.values()}
    }
    verdicts: list[tuple[StageEvent, str | None]] = []
    ordered = sorted(events, key=lambda e: (e.scanned_at, e.id))
    for position, event in enumerate(ordered, start=1):
        if event.worker_id is not None:
            verdicts.append((event, RECREDIT_ALREADY_CREDITED))
            continue
        refusal = await _recredit_refusal(db, event, to_worker_id, person, actor)
        if isinstance(refusal, NobodysScanError):
            raise NobodysScanError(f"{refusal.detail}: скан {position} з {len(ordered)}")
        verdicts.append((event, refusal.detail if refusal is not None else None))

    passed = [event for event, refusal in verdicts if refusal is None]
    if not preview and passed:
        assert person is not None  # noqa: S101 — no row passes without the person
        moment = now_kyiv()
        for event in passed:
            db.add(
                StageEventCorrection(
                    event_id=event.id,
                    from_worker_id=None,
                    from_worker_name=None,
                    to_worker_id=person.id,
                    to_worker_name=person.full_name,
                    from_specialization_code=event.specialization_code,
                    to_specialization_code=person.specialization,
                    reason=text,
                    corrected_at=moment,
                    corrected_by_id=actor.id,
                    corrected_by_name=actor.full_name,
                )
            )
            event.worker_id = person.id
            event.specialization_code = person.specialization
        _journal(
            db,
            actor,
            _run_journal_line(workplace, passed, verdicts, units, person, text),
            about=person.id,
        )
        await db.flush()
        await db.commit()
        await _notify(["production"], "recredit")

    return {
        "preview": preview,
        "workplace_id": workplace.id,
        "workplace_label": workplace.label_uk,
        "to_worker_name": person.full_name if person is not None else None,
        "credited": len(passed),
        "refused": len(verdicts) - len(passed),
        "rows": [
            {
                "event_id": event.id,
                "serial": units[event.unit_id].serial,
                "battery_name": names[units[event.unit_id].battery_id],
                "stage": event.stage,
                "scanned_at": event.scanned_at.isoformat(),
                "refusal": refusal,
            }
            for event, refusal in verdicts
        ],
    }


def _run_journal_line(
    workplace: Workplace,
    passed: list[StageEvent],
    verdicts: list[tuple[StageEvent, str | None]],
    units: dict[int, BatteryUnit],
    person: Worker,
    reason: str,
) -> str:
    """The batch's one journal line, e.g. "Зараховано 13 сканів столу", then the refused ones."""
    first, last = to_kyiv(passed[0].scanned_at), to_kyiv(passed[-1].scanned_at)
    count = len(passed)
    serials = ", ".join(units[event.unit_id].serial for event in passed)
    line = (
        f"Зараховано {count} {plural(count, 'скан', 'скани', 'сканів')} столу "
        f"«{workplace.label_uk}» {first:%H:%M}-{last:%H:%M} {first:%d.%m.%Y}: "
        f"вироби {serials}, з нікого на {person.full_name}; причина: {reason}"
    )
    refused = [(event, refusal) for event, refusal in verdicts if refusal is not None]
    if refused:
        told = "; ".join(f"{units[event.unit_id].serial} - {refusal}" for event, refusal in refused)
        line += f"; не зараховано {len(refused)}: {told}"
    return line


# =============================================================================
# Bindings: who stands at which table
# =============================================================================


async def bind_worker(
    db: AsyncSession,
    worker: Worker,
    workplace_code: str,
    displace: bool = False,
    expected_occupant_id: int | None = None,
    *,
    expected_seat_id: int | None = None,
    seated_by: Worker | None = None,
) -> dict[str, Any]:
    """Put a worker at a table -- from his phone, or by a foreman (`seated_by`).

    - the table he already holds: nothing changes (a second scan of the same
      sticker is harmless);
    - somebody else holds it and `displace` is false: `occupied`, with who, and
      nothing is written — the phone names the occupant before it offers to
      take the table;
    - `displace`: the occupant is released `displaced` — unless the phone said
      whom it showed (`expected_seat_id`, the sitting it drew; or
      `expected_occupant_id`, the person's id a page from before «Ж-15c»
      sends) and somebody else sits there by now; then `occupied` again, with
      the person actually there. Only the server can close the gap between the
      phone's last read and this write, and a worker must never remove someone
      he was not shown (11.09.2026);
    - he holds another table: that one is released `moved`, and the answer
      carries which, so the phone can say it.

    The two partial unique indexes settle a race between two phones; their
    violation reaches main.py and answers the index's own sentence.

    `seated_by` is the foreman who did it from the panel («Р-18», 20.09.2026),
    written to `bound_by_id` and to the journal, because a disputed credit is
    answered by who put the person at the table. Everything else -- the access
    gate, the occupant shown before anybody is displaced -- is the phone's own
    path, word for word: a person seated by somebody else is no more entitled to
    a restricted bench than one who scanned it.
    """
    workplace = await _active_workplace(db, workplace_code)
    occupant, own = await _open_bindings_locked(db, workplace.id, worker.id)
    here = workplace_dict(workplace)

    if own is not None and own.workplace_id == workplace.id:
        return {
            "result": "bound",
            "binding": await _bound_worker(db, own, worker),
            "workplace": here,
            "occupant": None,
            "moved_from": None,
        }

    # After the idempotent return above and before anybody is displaced: a
    # restriction set while a person is standing at the table leaves his own
    # binding re-enterable, so a re-scan of his own sticker never traps the
    # page in a refusal he cannot answer.
    await _assert_may_take(db, worker, workplace)
    # «И-6d»: today's plan narrows what «О-4» admits. The foreman's seat from
    # the panel passes it -- he «присвоює когось прямо зараз».
    if seated_by is None:
        await _assert_plan_admits(db, worker, workplace, occupant)

    if (
        occupant is not None
        and occupant.worker_id is not None
        and (
            not displace
            or await _is_somebody_else(
                db, workplace.id, occupant.worker_id, expected_occupant_id, expected_seat_id
            )
        )
    ):
        return {
            "result": "occupied",
            "binding": None,
            "workplace": here,
            # For whoever reads this answer: the actor at the panel, else the
            # person sitting down.
            "occupant": await _bound_worker(db, occupant, seated_by or worker),
            "moved_from": None,
        }

    now = now_kyiv()
    touched = [workplace.code]
    ended: list[tuple[int | None, str]] = []
    displaced_name: str | None = None
    # An open binding whose card was deleted names nobody; it is cleared
    # without asking, or the table would stay occupied by no one for good.
    if occupant is not None:
        if seated_by is not None and occupant.worker_id is not None:
            gone = await db.get(Worker, occupant.worker_id)
            displaced_name = gone.full_name if gone is not None else None
        _release(occupant, "displaced", now)
        ended.append((occupant.worker_id, workplace.code))
    moved_from: dict[str, str] | None = None
    if own is not None:
        previous = await db.get(Workplace, own.workplace_id)
        _release(own, "moved", now)
        if previous is not None:
            moved_from = _workplace_ref(previous)
            touched.append(previous.code)
            ended.append((worker.id, previous.code))
    # Releases first: the partial uniques must see the old rows closed before
    # the new one arrives.
    await db.flush()
    await _end_station_sessions(db, ended)

    binding = WorkplaceBinding(
        workplace_id=workplace.id,
        worker_id=worker.id,
        bound_at=now,
        bound_by_id=seated_by.id if seated_by is not None else None,
    )
    db.add(binding)
    if seated_by is not None:
        line = (
            f"Посадив «{worker.full_name}» (№{worker.unique_code}) за стіл «{workplace.label_uk}»"
        )
        if displaced_name:
            line += f", звільнивши місце «{displaced_name}»"
        if moved_from is not None:
            line += f"; стіл «{moved_from['label_uk']}» звільнено"
        _journal(db, seated_by, line, about=worker.id)
    await db.flush()
    bound = bound_worker_dict(binding, worker, await _photo_version(db, worker.id))
    await db.commit()

    await _notify([*(_station_topic(c) for c in touched), "production"], "binding")
    # «ПГ-1», P-168 D3: a person at a table whose printer cannot print is an
    # errand somebody must hear of -- five minutes later if it is still dark
    # («ПГ-7»). After the commit, in its own session, and it never raises --
    # the seat has landed whatever happens there.
    from services.table_printer_alert import after_seat

    await after_seat(workplace.id)
    return {
        "result": "bound",
        "binding": bound,
        "workplace": here,
        "occupant": None,
        "moved_from": moved_from,
    }


async def release_binding(db: AsyncSession, worker: Worker, reason: str = "left") -> dict[str, Any]:
    """Release whatever table this worker holds («Звільнити стіл»)."""
    own = await _open_binding_of(db, worker.id, lock=True)
    if own is None:
        return {"released": False, "workplace": None}
    workplace = await db.get(Workplace, own.workplace_id)
    _release(own, reason, now_kyiv())
    if workplace is not None:
        await _end_station_sessions(db, [(worker.id, workplace.code)])
    await db.commit()

    if workplace is None:
        return {"released": True, "workplace": None}
    await _notify([_station_topic(workplace.code), "production"], "binding")
    return {"released": True, "workplace": workplace_dict(workplace)}


async def seat_worker(
    db: AsyncSession,
    actor: Worker,
    workplace_code: str,
    worker_id: int,
    displace: bool = False,
    expected_occupant_id: int | None = None,
    expected_seat_id: int | None = None,
) -> dict[str, Any]:
    """A foreman puts somebody at a table from the panel («Р-18», 20.09.2026).

    For the person with no phone: until this route the only way onto a table
    was one's own scan, so every scan at his bench was credited to nobody
    («нікому не зараховано»). The person must be somebody a foreman could mark today --
    `on_the_floor_today`, the tuple the roster and the print route share -- and
    one refusal covers every reason he is not, so a hidden card is never named
    to whoever typed its number.

    A foreman seating himself is his own scan by another door, so `bound_by_id`
    stays NULL for him: the column says «somebody else put this person here»,
    and it would be a lie about his own act.
    """
    worker = (
        await db.execute(select(Worker).where(Worker.id == worker_id, *on_the_floor_today()))
    ).scalar_one_or_none()
    if worker is None:
        raise NotFoundError(SEAT_NOBODY)
    return await bind_worker(
        db,
        worker,
        workplace_code,
        displace,
        expected_occupant_id,
        expected_seat_id=expected_seat_id,
        seated_by=actor if actor.id != worker.id else None,
    )


async def release_table(db: AsyncSession, actor: Worker, workplace_code: str) -> dict[str, Any]:
    """A foreman frees a table on somebody's behalf -- the unseat twin of `seat_worker`.

    Written `left`, the reason a person's own «Звільнити стіл» writes: the
    person HAS left the bench, and a person seated without a phone has no
    other way of saying so. Who pressed the button is the journal's line, the
    same place the seating was recorded.
    """
    workplace = await _workplace(db, workplace_code)
    binding = (
        await db.execute(
            select(WorkplaceBinding)
            .where(
                WorkplaceBinding.workplace_id == workplace.id,
                WorkplaceBinding.released_at.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if binding is None:
        raise ConflictError(TABLE_ALREADY_FREE.format(label=workplace.label_uk))
    person = await db.get(Worker, binding.worker_id) if binding.worker_id is not None else None
    _release(binding, "left", now_kyiv())
    await _end_station_sessions(db, [(binding.worker_id, workplace.code)])
    who = f"«{person.full_name}»" if person is not None else "картку видалено"
    _journal(db, actor, f"Звільнив стіл «{workplace.label_uk}»: {who}", about=binding.worker_id)
    await db.commit()

    await _notify([_station_topic(workplace.code), "production"], "binding")
    return {"released": True, "workplace": workplace_dict(workplace)}


async def holds_table(db: AsyncSession, worker: Worker, workplace_code: str) -> bool:
    """Whether this person's open binding is at the table this code names («КЯ-7»)."""
    own = await _open_binding_of(db, worker.id)
    if own is None:
        return False
    workplace = await db.get(Workplace, own.workplace_id)
    return workplace is not None and workplace.code == workplace_code


async def release_by_badge(
    db: AsyncSession, worker: Worker, workplace_code: str
) -> dict[str, Any] | None:
    """Free the table its holder's second badge scan names («КЯ-7»), or None.

    None when the person no longer holds THIS table by the time the second scan
    arrives -- somebody took it between the two beeps, or the 23:50 close ran:
    the caller answers that scan as an ordinary badge, so nothing is freed that
    the person was not standing at. The release is reason `badge`, the station
    session this seat opened ends with it, and a line goes into the person's
    journal, in one transaction.
    """
    own = await _open_binding_of(db, worker.id, lock=True)
    if own is None:
        return None
    workplace = await db.get(Workplace, own.workplace_id)
    if workplace is None or workplace.code != workplace_code:
        return None
    _release(own, "badge", now_kyiv())
    await _end_station_sessions(db, [(worker.id, workplace.code)])
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=worker.full_name,
        action_type="other",
        details=f"Звільнив(ла) стіл «{workplace.label_uk}» бейджем",
    )
    await db.commit()

    await _notify([_station_topic(workplace.code), "production"], "binding")
    return {
        "result": "released",
        "binding": None,
        "workplace": workplace_dict(workplace),
        "occupant": None,
        "moved_from": None,
        "message": BADGE_RELEASED.format(label=workplace.label_uk),
    }


class IdleSeat(NamedTuple):
    """One open binding whose person has scanned nothing for too long.

    `last_scan` and `article` are the person's last work scan since sitting
    down and its battery's name («АВ-2»), None when there was none.
    """

    binding_id: int
    worker: Worker
    workplace: Workplace
    since: datetime
    minutes: int
    last_scan: datetime | None = None
    article: str | None = None


class IdleClock(NamedTuple):
    """What the idle clock stops for («АВ-2»): the shift's start and the breaks."""

    shift_start: time
    breaks: list[presence.BreakRule]


async def idle_clock(db: AsyncSession, settings: ProductionSettings) -> IdleClock:
    return IdleClock(settings.shift_start, await presence.load_breaks(db))


def idle_minutes(since: datetime, moment: datetime, clock: IdleClock) -> int:
    """The silence from `since` to `moment`, whole minutes, inside the shift and outside the breaks.

    «АВ-2» (P-78): a lunch is not idleness, so every break in force that day
    pauses the clock, deducted or not -- `now − since − Σ(break ∩ [since, now])`.
    A `since` inside a break therefore starts at the break's end. Nothing is
    counted before today's `shift_start`: a person who sat down at 06:40 for an
    08:00 shift has been idle since 08:00 at the earliest.
    """
    local = to_kyiv(moment)
    start = datetime.combine(local.date(), clock.shift_start, tzinfo=KYIV_TZ)
    lo = max(since, start)
    if lo >= moment:
        return 0
    seconds = (moment - lo).total_seconds() - presence.seconds_in_breaks(lo, moment, clock.breaks)
    return max(0, int(seconds // 60))


async def _last_article(db: AsyncSession, worker_id: int, at: datetime) -> str | None:
    """The battery of the person's work scan at `at` -- the idle line's «Останній скан»."""
    return (
        await db.execute(
            select(BatteryConfig.name)
            .join(BatteryUnit, BatteryUnit.battery_id == BatteryConfig.id)
            .join(StageEvent, StageEvent.unit_id == BatteryUnit.id)
            .where(
                StageEvent.worker_id == worker_id,
                StageEvent.scanned_at == at,
                StageEvent.stage.in_(_WORK_STAGES),
            )
            .order_by(StageEvent.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def idle_seats(db: AsyncSession, now: datetime | None = None) -> tuple[int, list[IdleSeat]]:
    """The threshold, and every bound person past it right now («Р-18»).

    «Idle» is measured from the later of two moments: when the person sat down,
    and their last scan at work since then. A reprint does not count -- it is a
    replaced label, not a pack. Only tables that record something are asked
    about: at a bench whose stage nobody has set there is no scan to wait for,
    and a notice there would say «nobody scanned» about a table where nobody
    could have. The length is `idle_minutes`: inside the shift, breaks cut
    out («АВ-2»).

    The people are the floor's (`on_the_floor_today`), so a hidden card never
    reaches a foreman's phone by this road either.
    """
    moment = now or now_kyiv()
    settings = await ensure_settings(db)
    threshold = int(settings.idle_after_minutes)
    clock = await idle_clock(db, settings)
    last_work = (
        select(func.max(StageEvent.scanned_at))
        .where(
            StageEvent.worker_id == WorkplaceBinding.worker_id,
            StageEvent.scanned_at >= WorkplaceBinding.bound_at,
            StageEvent.stage.in_(_WORK_STAGES),
        )
        .correlate(WorkplaceBinding)
        .scalar_subquery()
    )
    rows = (
        await db.execute(
            select(WorkplaceBinding.id, WorkplaceBinding.bound_at, last_work, Worker, Workplace)
            .join(Worker, Worker.id == WorkplaceBinding.worker_id)
            .join(Workplace, Workplace.id == WorkplaceBinding.workplace_id)
            .where(
                WorkplaceBinding.released_at.is_(None),
                Workplace.is_active.is_(True),
                *on_the_floor_today(),
            )
        )
    ).all()
    rows = table_order.order(
        rows,
        await table_order.hall_items(db),
        id_of=lambda row: row[4].id,
        code_of=lambda row: row[4].code,
    )

    seats: list[IdleSeat] = []
    for binding_id, bound_at, last_scan, worker, workplace in rows:
        if await _effective_kind(db, workplace, worker) is None:
            continue
        since = max(bound_at, last_scan) if last_scan is not None else bound_at
        minutes = idle_minutes(since, moment, clock)
        if minutes < threshold:
            continue
        article = await _last_article(db, worker.id, last_scan) if last_scan is not None else None
        seats.append(IdleSeat(binding_id, worker, workplace, since, minutes, last_scan, article))
    return threshold, seats


async def mark_idle(db: AsyncSession, board: dict[str, Any]) -> dict[str, Any]:
    """Add who has gone quiet at a table to the day's board («Р-18»).

    Here and not in `production_reads`, which imports nothing from this module
    on purpose: the rule for which tables record anything is `_effective_kind`,
    and a second copy of it on the read side would drift. The board route
    hands its dict through this one function.

    A past day has no idle people -- idleness is a fact about a binding that is
    open now -- so every row reads None and the tile is absent, never zero.
    """
    people = board.get("people", [])
    if board.get("date") != today_kyiv().isoformat():
        for row in people:
            row["idle_minutes"] = None
        board["idle"] = None
        return board
    threshold, seats = await idle_seats(db)
    minutes = {seat.worker.id: seat.minutes for seat in seats}
    for row in people:
        row["idle_minutes"] = minutes.get(row["worker_id"])
    board["idle"] = {"after_minutes": threshold, "count": len(seats)}
    return board


async def release_for_worker(db: AsyncSession, worker_id: int, *, reason: str) -> str | None:
    """Close whatever table this person holds, from off the floor. No commit.

    The one seat end that is not a floor event. `_credited_worker` reads the
    table's open binding and never looks at `archived_at`, so a person archived
    at eleven in the morning goes on being credited for every scan at their
    table until the 23:50 close (owner, 19.09.2026). Access ends in
    `admin_archive.archive`; the seat has to end in the same breath.

    Nothing is signalled here: the caller has not committed yet, and `_notify`
    is only ever called after one. An office act is not a floor event, and the
    wall's own thirty-second refetch is what carries it to the screen.

    Returns the table's code, or None when the person held no table.
    """
    own = await _open_binding_of(db, worker_id, lock=True)
    if own is None:
        return None
    workplace = await db.get(Workplace, own.workplace_id)
    _release(own, reason, now_kyiv())
    await db.flush()
    if workplace is None:
        return None
    code = str(workplace.code)
    await _end_station_sessions(db, [(worker_id, code)])
    return code


async def close_open_bindings(db: AsyncSession | None = None) -> int:
    """Release every open binding with `shift_end` — the 23:50 job.

    Without it a worker who went home bound would be credited tomorrow morning
    for whoever scans at his table before he binds again. Opens its own session
    when the scheduler calls it; a test passes one.
    """
    return await _close_bindings(db, None, "Shift end")


async def close_stale_bindings(db: AsyncSession | None = None) -> int:
    """Release every binding left open from before today's shift — at boot.

    The 23:50 job closes the floor, and an hour of misfire grace carries a
    restart that straddles that minute. A server that was off all night has no
    misfire to catch: it comes up in the morning with yesterday's bindings
    still open, and the first scan at each table is credited to whoever went
    home from it («О-9», 19.09.2026).

    `bound_at` before today's 06:00 Kyiv is what makes this safe to run at
    every boot, including a deploy in the middle of a shift: somebody who
    scanned the table at 06:40 and is standing at it while the backend restarts
    keeps it. The reason written is `shift_end` — this IS the shift end, caught
    up late, and a fifth word in `ck_workplace_bindings_reason` would be a
    migration for a distinction nobody reads.
    """
    before = start_of_day_kyiv() + timedelta(hours=SHIFT_STARTS_HOUR)
    return await _close_bindings(db, WorkplaceBinding.bound_at < before, "Stale bindings")


async def _close_bindings(
    db: AsyncSession | None, extra: ColumnElement[bool] | None, what: str
) -> int:
    if db is None:
        async with AsyncSessionLocal() as session:
            return await _close_bindings(session, extra, what)

    where: list[ColumnElement[bool]] = [WorkplaceBinding.released_at.is_(None)]
    if extra is not None:
        where.append(extra)
    released = (
        await db.execute(
            update(WorkplaceBinding)
            .where(*where)
            .values(released_at=now_kyiv(), release_reason="shift_end")
            .returning(WorkplaceBinding.workplace_id, WorkplaceBinding.worker_id)
        )
    ).all()
    if not released:
        await db.commit()
        return 0

    code_of = dict(
        (
            await db.execute(
                select(Workplace.id, Workplace.code).where(
                    Workplace.id.in_({row.workplace_id for row in released})
                )
            )
        )
        .tuples()
        .all()
    )
    await _end_station_sessions(
        db,
        [
            (row.worker_id, code_of[row.workplace_id])
            for row in released
            if row.workplace_id in code_of
        ],
    )
    await db.commit()
    logger.info("[PRODUCTION] %s: released %s table bindings", what, len(released))
    await _notify([*(_station_topic(c) for c in code_of.values()), "production"], "binding")
    return len(released)


# =============================================================================
# Station and phone reads
# =============================================================================


# How far back «Останній на цьому столі» looks («СК-19»). Bounded, so the read
# walks `ix_stage_events_stage_scanned` backwards over a month at most even
# for a table that never assembled anything.
TABLE_LAST_DAYS = 30


async def _table_last_battery(db: AsyncSession, workplace: Workplace) -> dict[str, Any] | None:
    """The article of the last pack assembled at this table, with when («СК-19»).

    The first of the two offers the assembly station opens with since
    30.10.2026, when the station stopped pre-picking the plant-wide current
    battery (13 packs of another article on 28.10.2026). A unit carries no
    table and a label run no article, so the newest fact the server can pin to
    THIS table is its last «Зібрано» scan; the page adds the run it printed
    itself from its own memory. None for any table but assembly.
    """
    if workplace.station_kind != "assembly":
        return None
    row = (
        await db.execute(
            select(
                BatteryConfig.id,
                BatteryConfig.name,
                BatteryConfig.display_name,
                StageEvent.scanned_at,
            )
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .where(
                StageEvent.stage == "assembled",
                StageEvent.scanned_at >= now_kyiv() - timedelta(days=TABLE_LAST_DAYS),
                StageEvent.workplace_id == workplace.id,
            )
            .order_by(StageEvent.scanned_at.desc(), StageEvent.id.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    return {
        "id": row.id,
        "name": row.name,
        "display_name": row.display_name,
        "at": to_kyiv(row.scanned_at).isoformat(),
    }


def _last_scan_view(
    scan: dict[str, Any], binding: WorkplaceBinding | None, scanner: Worker | None
) -> dict[str, Any]:
    """The table's last scan as its own screen reads it, with the sitting it is of.

    The wall has no person behind it, so a hidden scanner is «приховано» with no
    id here as he is in the scan's own answer («Ж-15c»).
    """
    at = datetime.fromisoformat(scan["scanned_at"])
    who = mask_person(None, scanner) if scanner is not None else None
    return {
        **scan,
        "worker_id": who["worker_id"] if who is not None else None,
        "worker_name": who["full_name"] if who is not None else None,
        "seat_id": _sitting_of(binding, scan["worker_id"], at),
    }


async def station_view(db: AsyncSession, code: str) -> dict[str, Any]:
    """Everything one station's screen shows, in one read.

    `today.printed` is plant-wide (a pack carries no table); the five event
    counts and `last_scan` are this table's, today in Kyiv. A reprint is a
    label, not a scan: it is in neither (review of 11.09.2026 — the tile and
    the counts disagreed). An inactive table is returned, not refused — its
    screen says it is switched off. `last_scan.seat_id` is the open sitting's
    when the scan is of it, else null («Ж-15c»): the screen shows a pack only
    to the person who scanned it since they sat down («Р-27r»).

    The first figure counts LABELS MINTED, not packs built, and since the
    owner's reading of 19.09.2026 it is named for what it counts («П-0»): a
    sticker is a blank until somebody puts it on a filled holder and scans it
    at the assembly bench. That scan is the fifth count, `assembled` («П-1»,
    20.09.2026), and it belongs to this table like the other four — so an
    assembly screen shows what came off the printer beside what was built.

    `printer` is the same object the phone's «Стіл» tab reads («М-5»,
    17.09.2026) and is null for every table but assembly: the wall screen and
    the phone standing at one table must not describe its printer differently.
    """
    workplace = await _workplace(db, code)
    binding = await _open_binding_at(db, workplace.id)
    day_start = start_of_day_kyiv()

    printed = (
        await db.execute(
            select(func.count(BatteryUnit.id)).where(BatteryUnit.created_at >= day_start)
        )
    ).scalar_one()
    counted = dict(
        (
            await db.execute(
                select(StageEvent.stage, func.count(StageEvent.id))
                .where(StageEvent.workplace_id == workplace.id, StageEvent.scanned_at >= day_start)
                .group_by(StageEvent.stage)
            )
        )
        .tuples()
        .all()
    )
    last = await event_views(
        db,
        StageEvent.workplace_id == workplace.id,
        StageEvent.scanned_at >= day_start,
        StageEvent.stage != "reprint",
        limit=1,
        newest_first=True,
    )
    scanned_by = last[0]["worker_id"] if last else None
    scanner = await db.get(Worker, scanned_by) if scanned_by is not None else None
    battery = await current_battery(db)
    # The stage this table records RIGHT NOW, which for a kind-less bench is the
    # trade of whoever is standing at it -- the same answer `record_scan` will
    # give when the scanner fires. The wall must not draw «no stage set» over a
    # table that would accept the very next scan.
    occupant = await _credited_worker(db, workplace.id)
    effective = await _effective_kind(db, workplace, occupant)
    table_last = await _table_last_battery(db, workplace)
    # «Р-27», pass 1: the four blocks the redesigned screen draws (`station_day`).
    # One read of the seated person's day feeds both the clock and the day block.
    now = now_kyiv()
    # «ЗВ-3»: a packing bench has no norm and no clock («У-5b»), so the wall
    # reads no day for whoever packs there -- the screen draws by this.
    norm_day = (
        await norms_service.worker_norms(db, binding.worker_id, today_kyiv(), now)
        if binding is not None and binding.worker_id is not None and effective != "packing"
        else None
    )
    day = station_day.day_block(norm_day) if norm_day is not None else None
    if day is not None:
        # «Р-27w-1» (P-217 W7): the big figure of the assembly table's person
        # column: the seated person's «Зібрано» today at every table, the
        # people board's own count. Null when nobody is seated.
        day["assembled"] = (
            await production_reads.assembled_on(db, binding.worker_id, today_kyiv())
            if binding is not None and binding.worker_id is not None
            else None
        )
    in_hand = await station_day.article_in_hand(
        db,
        workplace,
        day,
        table_last["id"] if table_last else (battery.id if battery else None),
    )
    return {
        "workplace": workplace_dict(workplace),
        "effective_kind": effective,
        # The base the table's own sticker carries, so a screen with nobody at
        # it can draw that sticker itself: `/workplaces/{id}/qr.png` is behind
        # MANAGE_PRODUCTION and a station holds nothing but the kiosk cookie.
        "qr_base_url": qr_base_url(),
        # Labels, not codes: the wall's line is read by the person standing at
        # the table, and `allowed_posts` on the workplace is what the panel
        # edits. Empty list = open to anyone, which is what most tables are.
        "allowed_posts_labels": [post_label(post) for post in (workplace.allowed_posts or [])],
        # No viewer: a hidden occupant reads «приховано» on the wall («И-6j»).
        "binding": await _bound_worker(db, binding, None),
        "norm_clock": (
            norms_service.clock_without_money(norm_day["clock"])
            if norm_day is not None and norm_day["clock"] is not None
            else None
        ),
        "current_battery": battery_dict(battery) if battery else None,
        # «СК-19»: an offer on the assembly station, never its pick.
        "table_last_battery": table_last,
        "printer": await printer_state(db, workplace),
        "today": {
            "printed": int(printed),
            "assembled": int(counted.get("assembled", 0)),
            "welded": int(counted.get("welded", 0)),
            "soldered": int(counted.get("soldered", 0)),
            "tested_ok": int(counted.get("tested_ok", 0)),
            "tested_defect": int(counted.get("tested_defect", 0)),
            # «ЗВ-3»: the packing table's own count.
            "packed": int(counted.get("packed", 0)),
        },
        "last_scan": _last_scan_view(last[0], binding, scanner) if last else None,
        # «Т-2b»: a command from «Пристрої» waits for a tablet at this table.
        # The page refetches this view on every push of its topic and beats
        # at once when this is true, so the command does not wait a minute.
        "tablet_command_waiting": station_tablets.command_waiting(workplace.code),
        # «Т-13a»: changes on every change of the screens' plan; a tablet page
        # that sees it change beats at once and takes the new plan.
        "tablet_screen_mark": tablet_screen.mark(),
        # «И-6d»: who today's plan puts here, or null for a table anyone may take.
        "plan": await day_plan.plan_block(db, workplace.id, today_kyiv()),
        # The seated person's day: the percent, the runs, the remainder.
        "day": day,
        # The assembly table's last label run today, label by label.
        "batch": await station_day.last_batch(db, workplace),
        # The first break today whose end is still ahead.
        "next_break": await station_day.next_break(db, now),
        # Who made the cells of the article in hand («Комірки від»).
        "cells_from": await station_day.cells_from(db, in_hand),
    }


async def workplace_or_none(db: AsyncSession, code: str | None) -> Workplace | None:
    """The table a code names, or None -- for reads where a stale code only loses a hint."""
    if not code:
        return None
    try:
        return await _workplace(db, code)
    except NotFoundError:
        return None


async def unit_label_printer(db: AsyncSession, workplace: Workplace | None) -> PrinterRecord | None:
    """The machine a run at this table prints on: its own, else the plant's `unit_qr` one.

    None only when neither exists -- the print refuses then in its own words,
    so the estimate («НЛ-3a») has nothing to say.
    """
    printer = await _printer_for_table(db, workplace) if workplace is not None else None
    if printer is not None:
        return printer
    try:
        return printer_for_kind(unit_labels.UNIT_QR_KIND)
    except KeyError:
        return None


def unit_fit_warnings(
    batteries: Iterable[BatteryConfig], printer: PrinterRecord | None
) -> dict[int, str | None]:
    """battery id → «Назва може не влізти…» on the unit label of `printer`, or None («НЛ-3a»).

    Pure arithmetic over the builders; callers run it in a thread when the
    list is a whole catalogue (invariant 21).
    """
    if printer is None:
        return {battery.id: None for battery in batteries}
    return {
        battery.id: printer_service.name_fit_warning(
            unit_labels.UNIT_QR_KIND,
            battery.name,
            printer,
            TitleSetting(battery.label_title_break, battery.label_title_font),
        )
        for battery in batteries
    }


async def station_batteries(
    db: AsyncSession, workplace: Workplace | None = None
) -> list[dict[str, Any]]:
    """The assembly picker's cards: `GET /foreman/batteries/active`'s rows plus two fields.

    The same `outerjoin`s and for the same reason (invariant 3): an inner join
    would drop every card whose cell has no maker, and take it off the picker.
    `id` stays a string, as the foreman route has always sent it.

    `fit_warning` («НЛ-3a») is the estimate for the unit label on the machine
    `workplace` prints on -- the plant's `unit_qr` printer when no table is named.
    """
    rows = (
        await db.execute(
            select(BatteryConfig, CellManufacturer.name)
            .outerjoin(BatteryCell, BatteryCell.code == BatteryConfig.cell_code)
            .outerjoin(CellManufacturer, CellManufacturer.code == BatteryCell.manufacturer_code)
            .where(BatteryConfig.is_active.is_(True))
            .order_by(BatteryConfig.name)
        )
    ).all()
    # The confirmation card («У-4») reads the scheme and the model from the
    # same row, so a pick never needs a second request before it can be checked.
    cards = await battery_cards(db, [battery for battery, _ in rows])
    printer = await unit_label_printer(db, workplace)
    warnings = await asyncio.to_thread(unit_fit_warnings, [battery for battery, _ in rows], printer)
    return [
        {
            "id": str(battery.id),
            "name": battery.name,
            # «КЯ-18»: today -- the picker shows the norm in force now (the column).
            "norm": battery.norm,
            "weight": battery.weight,
            "manufacturer": manufacturer,
            "cell_code": battery.cell_code,
            "display_name": battery.display_name,
            "norm_weld": battery.norm_weld,
            "cells_series": battery.cells_series,
            "cells_parallel": battery.cells_parallel,
            "media": cards[battery.id]["media"],
            "color": cards[battery.id]["color"],
            "fit_warning": warnings[battery.id],
        }
        for battery, manufacturer in rows
    ]


async def station_defect_reasons(db: AsyncSession) -> dict[str, Any]:
    """The testing table's defect picker: the foreman's shape, retired reasons left out."""
    reasons = await get_defect_reasons(db)
    return {
        "reasons": [{"id": r.id, "code": r.code} for r in reasons],
        "stages": list(DEFECT_STAGES),
    }


async def phone_workplace(db: AsyncSession, worker: Worker, code: str) -> dict[str, Any]:
    """What the phone shows after scanning a table's QR, before any button.

    `occupant` is whoever holds this table now, the caller included;
    `own_binding` is the caller's open binding at ANOTHER table. An inactive
    table is returned with `is_active: false`, not refused.
    """
    workplace = await _workplace(db, code)
    occupant = await _bound_worker(db, await _open_binding_at(db, workplace.id), worker)
    own = await _open_binding_of(db, worker.id)
    own_ref: dict[str, str] | None = None
    if own is not None and own.workplace_id != workplace.id:
        elsewhere = await db.get(Workplace, own.workplace_id)
        own_ref = _workplace_ref(elsewhere) if elsewhere is not None else None
    return {
        "workplace": workplace_dict(workplace),
        "occupant": occupant,
        "own_binding": own_ref,
        # «И-6d»: the same block the station draws -- a reserved table that is
        # occupied answers its refusal at `/bind` instead of «Пересісти сюди».
        "plan": await day_plan.plan_block(db, workplace.id, today_kyiv()),
    }


# The kiosk photo read's one refusal: the same 404 for every reason, so a
# station cannot tell «not planned here» from «no such person» or «no photo».
NO_STATION_PHOTO = "Фото не знайдено"


async def station_person_photo(
    db: AsyncSession,
    code: str,
    worker_id: int,
    size: Literal["thumb", "full"],
    *,
    bound_table: str | None,
) -> bytes:
    """A person's photo for a free table's screen («Р-27n», P-165 D3), or 404.

    The narrowest read a kiosk cookie gets: the person must be on the floor
    (not archived, not hidden) AND in today's plan for THIS table or seated at
    it now. Yesterday's plan, another table's plan, a person who left the
    table -- all 404, the same sentence as «no photo uploaded». Only a kiosk
    cookie bound to THIS table may ask: the page names a table, the cookie's
    bond is the server's word. A cookie with no table claim (the wall
    tablet's, or one minted before «СК-28») fails closed -- otherwise it could
    read the photo of a person planned at any table.
    """
    if bound_table is None or bound_table != (code or "").strip().lower():
        raise NotFoundError(NO_STATION_PHOTO)
    try:
        workplace = await _workplace(db, code)
    except NotFoundError:
        raise NotFoundError(NO_STATION_PHOTO) from None
    on_floor = (
        await db.execute(select(Worker.id).where(Worker.id == worker_id, *day_plan.on_the_floor()))
    ).scalar_one_or_none()
    if on_floor is None:
        raise NotFoundError(NO_STATION_PHOTO)
    rule = await day_plan.rule_for(db, workplace.id, today_kyiv())
    planned = rule is not None and worker_id in rule.people
    if not planned:
        binding = await _open_binding_at(db, workplace.id)
        if binding is None or binding.worker_id != worker_id:
            raise NotFoundError(NO_STATION_PHOTO)
    column = WorkerPhoto.thumb if size == "thumb" else WorkerPhoto.full
    data = (
        await db.execute(select(column).where(WorkerPhoto.worker_id == worker_id))
    ).scalar_one_or_none()
    if data is None:
        raise NotFoundError(NO_STATION_PHOTO)
    return bytes(data)


# =============================================================================
# The table a person holds, read and used from their own phone («М-5», 17.09.2026)
# =============================================================================


async def printer_state(db: AsyncSession, workplace: Workplace) -> dict[str, Any] | None:
    """Which machine this table's labels come off, and whether it will print now.

    None for a table that mints nothing: only assembly prints unit labels, and
    a welder shown a printer line would be shown a thing he has no button for.

    `own` false means the table has no printer of its own and the plant's
    machine in the server room prints for it — true of every table before
    «М-1». The tab says whose paper it is, so nobody waits at the wrong room.

    A `usb` printer is deliberately NOT probed here. Its state is a stat() of a
    device node on this server, and a phone asking every thirty seconds would
    pay for an answer its holder cannot act on: nobody standing at a table can
    repair a machine in the server room. A station printer is the opposite —
    the PC is an arm's length away and the sentence names the cable or the
    switch the person can go and check.
    """
    if workplace.station_kind != "assembly":
        return None

    printer = await _printer_for_table(db, workplace)
    own = printer is not None
    if printer is None:
        try:
            printer = printer_for_kind(unit_labels.UNIT_QR_KIND)
        except KeyError:
            return {
                "label_uk": "",
                "own": False,
                "state": PRINTER_NONE,
                "detail": NO_LABEL_PRINTER,
                "short": NO_LABEL_PRINTER_SHORT,
                "folded": NO_LABEL_PRINTER_FOLDED,
                "last_seen_at": None,
            }
    if printer.transport == TRANSPORT_TCP:
        # «Т-3»: the poller's count, never a connection of this read's own --
        # a phone asks every thirty seconds. Silent for three sweeps is the
        # sentence that names the cable and the address.
        unreachable = network_probe(printer)["state"] == PROBE_UNREACHABLE
        return {
            "label_uk": printer.label_uk,
            "own": own,
            "state": PROBE_UNREACHABLE if unreachable else PRINTER_READY,
            "detail": unreachable_sentence(printer.label_uk, printer.address)
            if unreachable
            else None,
            "short": UNREACHABLE_SHORT if unreachable else None,
            "folded": UNREACHABLE_FOLDED if unreachable else None,
            "last_seen_at": None,
        }
    if printer.transport != TRANSPORT_AGENT:
        return {
            "label_uk": printer.label_uk,
            "own": own,
            "state": PRINTER_READY,
            "detail": None,
            "short": None,
            "folded": None,
            "last_seen_at": None,
        }

    agent, probe = await agent_and_state(db, printer)
    state = probe["state"]
    return {
        "label_uk": printer.label_uk,
        "own": own,
        "state": PRINTER_READY if state == PROBE_SERIAL else state,
        "detail": not_ready_detail(printer.label_uk, agent, state),
        # «ПГ-1», P-168 D2: the header strip's words; the body draws `detail`
        # whole. Optional on the wire -- a tab built before it ignores it.
        "short": not_ready_short(agent, state),
        # «Р-27t»: the same errand on one line, for a screen too short for `detail`.
        "folded": not_ready_folded(agent, state),
        "last_seen_at": _iso(agent.last_seen_at) if agent is not None else None,
    }


async def _my_table(db: AsyncSession, worker: Worker) -> tuple[WorkplaceBinding, Workplace]:
    """The table this person holds, or the sentence that sends them to scan one.

    The binding is the authorisation for everything below it: a person prints
    at the table he is standing at, and he is standing where he scanned. There
    is no table picker on the phone and nothing to pick wrong.
    """
    binding = await _open_binding_of(db, worker.id)
    if binding is None:
        raise ConflictError(NOT_BOUND)
    workplace = await _active_workplace_by_id(db, binding.workplace_id)
    return binding, workplace


async def _moved_from(
    db: AsyncSession, worker_id: int, bound_at: datetime
) -> dict[str, str] | None:
    """The table this person was moved off in the very move that seated them here.

    `bind_worker` closes the old binding as `moved` at the same instant it
    opens the new one, so the pair is keyed by that instant and nothing else:
    an earlier table left for lunch (`left`) or taken by somebody else
    (`displaced`) is a different fact and is not this one.

    It rides in the cabinet's own read because the bind screen now hands the
    person straight to their cabinet: the notice would otherwise live for the
    second and a bit that the card is on screen, which is no notice at all.
    """
    previous = (
        await db.execute(
            select(Workplace)
            .join(WorkplaceBinding, WorkplaceBinding.workplace_id == Workplace.id)
            .where(
                WorkplaceBinding.worker_id == worker_id,
                WorkplaceBinding.release_reason == "moved",
                WorkplaceBinding.released_at == bound_at,
            )
        )
    ).scalar_one_or_none()
    return _workplace_ref(previous) if previous is not None else None


async def my_table(db: AsyncSession, worker: Worker) -> dict[str, Any]:
    """What the cabinet's «Стіл» tab is built from, or `binding: null` for nobody.

    Not a refusal when the person holds no table: the cabinet asks this on
    every load, and «you hold no table» is an ordinary answer that simply
    leaves the tab out. The refusals live on the buttons.

    `orders_only` is true at an assembly table while `assembly_pick_mode` is
    `order` (owner, 05.10.2026, «E1 (c)»): the phone picks no order, so its run
    would only meet `ORDERS_ONLY`, and the tab says where the run is printed
    instead of offering a button that is refused.
    """
    binding = await _open_binding_of(db, worker.id)
    if binding is None:
        return {"binding": None, "printer": None, "current_battery": None, "orders_only": False}

    workplace = await db.get(Workplace, binding.workplace_id)
    if workplace is None:  # pragma: no cover - the FK is CASCADE
        return {"binding": None, "printer": None, "current_battery": None, "orders_only": False}

    is_assembly = workplace.station_kind == "assembly"
    battery = await current_battery(db) if is_assembly else None
    orders_only = is_assembly and (await ensure_settings(db)).assembly_pick_mode == "order"
    return {
        "orders_only": orders_only,
        "binding": {
            "workplace": workplace_dict(workplace),
            # The same line the wall draws («О-4»), in labels rather than
            # codes: the panel edits `allowed_posts`, every screen reads this.
            "allowed_posts_labels": [post_label(post) for post in (workplace.allowed_posts or [])],
            "bound_at": _iso(binding.bound_at),
            "moved_from": await _moved_from(db, worker.id, binding.bound_at),
        },
        "printer": await printer_state(db, workplace),
        "current_battery": battery_dict(battery) if battery is not None else None,
    }


# The zone a post's group works in on the hall plan, by the letter «О-3» codes
# its tables with. Only the two trades have a zone of their own; anybody else
# is shown the plan in its own order.
HOME_ZONE_LETTER = {"solderer": "s", "welder": "w"}


async def _home_letter(
    db: AsyncSession, post: str | None, is_trainee: bool, next_posts: list[str]
) -> str | None:
    """The zone the cabinet opens first: the post's group, or a trainee's future one.

    A trainee is read through the posts he is heading for, and only when they
    agree on one zone -- a trainee who may still become a welder or a solderer
    belongs to neither zone yet, and opening one would be a guess.
    """
    codes = next_posts if is_trainee else ([post] if post else [])
    if not codes:
        return None
    groups = (
        (await db.execute(select(Specialization.group_code).where(Specialization.code.in_(codes))))
        .scalars()
        .all()
    )
    letters = {HOME_ZONE_LETTER.get(group) if group else None for group in groups}
    return letters.pop() if len(letters) == 1 else None


async def tables_for(
    db: AsyncSession, worker: Worker, plan: dict[str, Any] | None
) -> dict[str, Any]:
    """Every table as this person's phone should offer it («П-10», 26.09.2026).

    The cabinet's «Стіл» tab, while nobody holds a table for this person, draws
    three doors onto one bind -- the camera, the code field and the hall plan --
    and this is the list under them: who sits where, and whether the «О-4» gate
    would let this person in, with the gate's own sentence when it would not.
    The post facts are read once for the whole list; `table_refusal` is the
    same rule the bind applies, so the two cannot disagree.

    A switched-off table is sent too, refused with its own sentence: the list
    leaves it out and the plan draws it grey, because it stands in the hall
    whether or not it takes scans. `plan` is the hall drawing when it has
    items (the route reads it -- `canvas_service` imports this module), and
    `on_plan` says which tables it places, so the phone can put the rest under
    «Поза схемою».
    """
    workplaces = await table_order.ordered(
        db, (await db.execute(select(Workplace))).scalars().all()
    )
    rows = (
        await db.execute(
            select(WorkplaceBinding, Worker)
            .join(Worker, Worker.id == WorkplaceBinding.worker_id)
            .where(WorkplaceBinding.released_at.is_(None))
        )
    ).all()
    # Only what the row draws: the name and since when. The dialog that names
    # the occupant before anybody is displaced re-reads the one table first.
    # A hidden or archived holder is «приховано» unless it is the reader
    # himself or a supervisor («И-6j»).
    held = {
        binding.workplace_id: {
            "seat_id": binding.id,
            "worker_id": who["worker_id"],
            "full_name": who["full_name"],
            "bound_at": _iso(binding.bound_at),
        }
        for binding, holder in rows
        for who in (mask_person(worker, holder),)
    }

    post = worker.specialization
    is_trainee, next_posts = await _post_facts(db, post)
    placed = {
        item.get("payload", {}).get("workplace_id")
        for item in (plan["items"] if plan else [])
        if item.get("kind") == "workplace"
    }

    # «И-6d»: today's plan, read once for the list, through the bind's own rule.
    # The list names nobody the plan reserves a table for («И-6» review).
    rules = await day_plan.rules_for_day(db, today_kyiv())

    def by_plan(workplace: Workplace) -> str | None:
        rule = rules.get(workplace.id)
        refusal = plan_refusal(workplace, rule, worker, is_trainee, next_posts, {})
        if (
            refusal is not None
            and rule is not None
            and rule.people
            and worker.id not in rule.people
        ):
            return TABLE_RESERVED_LIST
        return refusal

    tables = []
    for workplace in workplaces:
        refusal = (
            table_refusal(workplace, post, is_trainee, next_posts) or by_plan(workplace)
            if workplace.is_active
            else INACTIVE_WORKPLACE.format(label=workplace.label_uk)
        )
        tables.append(
            {
                "id": workplace.id,
                "code": workplace.code,
                "label_uk": workplace.label_uk,
                "station_kind": workplace.station_kind,
                "is_active": workplace.is_active,
                "occupant": held.get(workplace.id),
                "may_take": refusal is None,
                "refusal": refusal,
                "allowed_posts_labels": [
                    post_label(code) for code in (workplace.allowed_posts or [])
                ],
                "on_plan": workplace.id in placed,
            }
        )
    return {
        "tables": tables,
        "plan": plan,
        "home_letter": await _home_letter(db, post, is_trainee, next_posts),
    }


async def my_table_units(
    db: AsyncSession,
    worker: Worker,
    battery_id: int | None,
    quantity: int,
    follow: bool = False,
) -> dict[str, Any]:
    """Mint and print from the phone, at the table this person holds.

    The kind is checked here as well as inside `create_units` so the refusal
    names the table the person is actually standing at, instead of the station
    sentence, which is written for a screen bolted to a wall and can never be
    at the wrong table.
    """
    _binding, workplace = await _my_table(db, worker)
    if workplace.station_kind != "assembly":
        raise ConflictError(PHONE_NOT_ASSEMBLY.format(label=workplace.label_uk))
    return await create_units(
        db, workplace.code, battery_id, quantity, actor=worker, source="phone", follow=follow
    )


async def my_table_reprint(db: AsyncSession, worker: Worker, serial: str) -> dict[str, Any]:
    """Reprint one label this person's own hands made, off the printer beside them.

    Ownership is `battery_units.created_by_id` — a unit carries no table, and
    none is added: the pack moves from table to table and the one fact that
    does not move is who made it. A serial somebody else made is answered 404
    rather than refused by right: on a phone, «this is not yours» is the whole
    of what the person needs to know, and the number itself is not a secret
    the wall station keeps either.

    A serial that exists nowhere falls through to `reprint_unit`, which owns
    the «Виріб з номером … не знайдено» sentence and the well-formedness
    check; two places telling a person the same number is wrong would tell it
    in two different ways.
    """
    _binding, workplace = await _my_table(db, worker)
    made_by = (
        await db.execute(
            select(BatteryUnit.created_by_id).where(BatteryUnit.serial == _clean_serial(serial))
        )
    ).scalar_one_or_none()
    if made_by is not None and made_by != worker.id:
        raise NotFoundError(NOT_YOUR_UNIT)
    return await reprint_unit(db, serial, workplace.code, source="phone")


async def my_table_batteries(db: AsyncSession, worker: Worker) -> list[dict[str, Any]]:
    """The picker's cards for the phone — the wall's own list, through the same call.

    Not a list of its own: the station route sits behind the kiosk cookie a
    phone never holds, and the foreman's and the print panel's lists sit
    behind rights an assembler does not have. One reader means the wall and
    the phone at one table can never offer two different catalogues.
    """
    _binding, workplace = await _my_table(db, worker)
    return await station_batteries(db, workplace)


# =============================================================================
# Workplaces (VIEW to list, MANAGE to change)
# =============================================================================


def _clean_label(value: str) -> str:
    label = " ".join((value or "").split())
    if not label:
        raise ValidationError(WORKPLACE_LABEL_EMPTY)
    if len(label) > _LABEL_MAX:
        raise ValidationError(WORKPLACE_LABEL_LONG)
    return label


def _clean_kind(value: str | None) -> str | None:
    kind = (value or "").strip() or None
    if kind is not None and kind not in _STATION_KINDS:
        raise ValidationError(UNKNOWN_STATION_KIND)
    return kind


def clean_workplace(code: str, station_kind: str | None, label_uk: str) -> dict[str, Any]:
    """A new table's code, stage and name by the one rule every door obeys.

    «Створити стіл» and «Створити всі заготовки» («Я-7») both pass through
    here, so a code the panel refuses is refused on the scheme too. The code
    is lower-cased: it travels in a URL nobody types. Raises `ValidationError`
    with the sentence the person reads.
    """
    clean_code = (code or "").strip().lower()
    if not _WORKPLACE_CODE_RE.fullmatch(clean_code):
        raise ValidationError(WORKPLACE_CODE_RULE)
    return {
        "code": clean_code,
        "station_kind": _clean_kind(station_kind),
        "label_uk": _clean_label(label_uk),
    }


async def list_workplaces(db: AsyncSession, reader: Worker) -> list[dict[str, Any]]:
    """Every table in the scheme's order (`core.table_order`), with its holder and its printer.

    The holder is masked for `reader` as everywhere else («Ж-15c»): the panel
    opens at a rank below the stealth gate.
    """
    workplaces = await table_order.ordered(
        db, (await db.execute(select(Workplace))).scalars().all()
    )
    rows = (
        await db.execute(
            select(WorkplaceBinding, Worker, WorkerPhoto.version)
            .join(Worker, Worker.id == WorkplaceBinding.worker_id)
            .outerjoin(WorkerPhoto, WorkerPhoto.worker_id == Worker.id)
            .where(WorkplaceBinding.released_at.is_(None))
        )
    ).all()
    held = {
        binding.workplace_id: _sitter_for(reader, binding, worker, version)
        for binding, worker, version in rows
    }
    # The printer is named, not only pointed at: the panel's select has to draw
    # a machine that is switched off or gone from the registry as well, and a
    # bare id would draw an empty box beside a table that does print.
    printers = {row.id: row.label_uk for row in (await db.execute(select(Printer))).scalars().all()}
    return [
        {
            **workplace_dict(wp),
            "binding": held.get(wp.id),
            "printer_id": wp.printer_id,
            "printer_label": printers.get(wp.printer_id) if wp.printer_id else None,
        }
        for wp in workplaces
    ]


async def seatable_people(db: AsyncSession) -> list[dict[str, Any]]:
    """Everybody a foreman may put at a table today, with the table each holds («Р-18»).

    The list the seat dialog draws, filtered by the same `on_the_floor_today`
    tuple `seat_worker` checks, so the dialog never offers a name the route
    then answers with «немає серед тих, кого можна посадити». In the house
    order -- post, surname, id -- because a foreman looks for a welder among
    the welders.
    """
    workers = list((await db.execute(select(Worker).where(*on_the_floor_today()))).scalars().all())
    held: dict[int | None, str] = dict(
        (
            await db.execute(
                select(WorkplaceBinding.worker_id, Workplace.code)
                .join(Workplace, Workplace.id == WorkplaceBinding.workplace_id)
                .where(
                    WorkplaceBinding.released_at.is_(None),
                    WorkplaceBinding.worker_id.isnot(None),
                )
            )
        )
        .tuples()
        .all()
    )
    return [
        {
            "worker_id": worker.id,
            "full_name": worker.full_name,
            "unique_code": worker.unique_code,
            "post_label": post_label(worker.specialization) or None,
            "workplace_code": held.get(worker.id),
        }
        for worker in await sort_workers(db, workers)
    ]


async def list_post_options(db: AsyncSession) -> list[dict[str, Any]]:
    """The posts a table may be narrowed to, for the «Хто працює за столом» control.

    A route of this router and not the post dictionary's, for the same reason
    `list_table_printers` is: every `/specializations` route is gated on
    `register_workers` or `manage_posts`, and a shift lead who closes a table
    to welders holds neither. The answer carries the label and the trade and
    nothing a personnel screen would show.

    `trade` is the sticker series the post's group carries («Л-2a» — the
    group on the dictionary card, see `services.post_roles`), which is what the
    two presets («Зварники», «Паяльщики») tick. A post in neither group has no
    preset and is reached by hand from the list; retired posts are absent,
    because a restriction is written today.
    """
    trades = await post_trades(db)
    rows = (
        await db.execute(
            select(Specialization)
            .where(Specialization.is_retired.is_(False))
            .order_by(Specialization.display_order, Specialization.code)
        )
    ).scalars()
    options: list[dict[str, Any]] = []
    for spec in rows:
        trade = trades.get(str(spec.code))
        options.append(
            {
                "code": spec.code,
                "label_uk": spec.label_uk,
                "is_trainee": bool(spec.is_trainee),
                "trade": trade.print_role if trade is not None else None,
            }
        )
    return options


async def list_table_printers(db: AsyncSession) -> dict[str, Any]:
    """The machines a table may be pointed at, and the one that prints when none is.

    A route of its own rather than the printers tab's list, because the two
    screens hold two different rights: pointing a table at a printer is
    production administration, while the agent's key, its enrolment and its
    revoking are system administration. A shift lead who moves a printer from
    one table to the next never learns a key.

    `fallback_label` is the machine that prints for every table without one of
    its own -- the panel names it in the confirmation, so «no printer» never
    reads as «no printing».
    """
    printers = (
        (
            await db.execute(
                select(Printer)
                .where(Printer.transport.in_((TRANSPORT_AGENT, TRANSPORT_TCP)))
                .order_by(Printer.label_uk)
            )
        )
        .scalars()
        .all()
    )
    try:
        fallback = printer_for_kind(unit_labels.UNIT_QR_KIND).label_uk
    except KeyError:
        fallback = None
    return {
        "printers": [
            {"id": row.id, "label_uk": row.label_uk, "is_active": row.is_active} for row in printers
        ],
        "fallback_label": fallback,
    }


async def _point_at_printer(db: AsyncSession, workplace: Workplace, printer_id: int | None) -> str:
    """Send this table's unit labels to a machine of its own, or back to the plant's.

    NULL is a real answer and the default one: the table goes on printing
    wherever `unit_qr` points, which for most of the plant is the machine in the
    server room. Only an agent printer or a network one («Т-3») may be named here -- pointing a table at
    one of the server's three USB machines would look like a table printer on
    screen and come out of the server room in fact, which is the one confusion
    this whole batch exists to end.
    """
    if printer_id is None:
        workplace.printer_id = None
        return "без власного принтера"

    if workplace.station_kind != "assembly":
        raise ConflictError(TABLE_PRINTS_NOTHING.format(label=workplace.label_uk))
    printer = await db.get(Printer, printer_id)
    if printer is None:
        raise NotFoundError(PRINTER_NOT_FOUND)
    if printer.transport not in (TRANSPORT_AGENT, TRANSPORT_TCP):
        raise ConflictError(PRINTER_NOT_AGENT.format(label=printer.label_uk))
    workplace.printer_id = printer.id
    return f"принтер «{printer.label_uk}»"


async def update_workplace(
    db: AsyncSession, actor: Worker, workplace_id: int, changes: dict[str, Any]
) -> dict[str, Any]:
    """Change only the keys given: an absent key is «не чіпати».

    The code changes only until the table first works («Я-19» D1): after that
    it is printed on a laminated sticker and written into every scan. A table
    that has worked is switched off rather than deleted, because where a scan
    happened outlives the furniture.

    The stage does not change under somebody seated (D9): his scans would
    change meaning mid-shift. Moving a table off assembly takes its printer
    away, because only an assembly table prints, and the answer's `notice`
    says so.
    """
    workplace = await db.get(Workplace, workplace_id)
    if workplace is None:
        raise NotFoundError(WORKPLACE_NOT_FOUND)

    notice: str | None = None
    if "station_kind" in changes and _clean_kind(changes["station_kind"]) != workplace.station_kind:
        seated = await _open_binding_at(db, workplace.id)
        if seated is not None:
            person = await db.get(Worker, seated.worker_id) if seated.worker_id else None
            raise ConflictError(
                STAGE_UNDER_SOMEBODY.format(name=person.full_name if person else "людина")
            )

    # A table switched off answers `INACTIVE_WORKPLACE` to every scan and every
    # bind, so its occupant would meet that sentence mid-shift with no way to
    # free the seat he still formally holds — «Звільнити стіл» binds nothing
    # back. Until «О-4» the repair was a refusal and the order «free the table,
    # then switch it off»; the migration widens `ck_workplace_bindings_reason`
    # with `retired`, so the switch-off now releases him itself and says so.
    # `retired` and not `left`: `left` is the worker's own act, and the only
    # question a later query asks of this row is whose decision ended the seat.
    retired_seat: str | None = None
    if changes.get("is_active") is False and workplace.is_active:
        occupant = await _open_binding_at(db, workplace.id)
        if occupant is not None:
            person = (
                await db.get(Worker, occupant.worker_id) if occupant.worker_id is not None else None
            )
            _release(occupant, "retired", now_kyiv())
            if occupant.worker_id is not None:
                await _end_station_sessions(db, [(occupant.worker_id, workplace.code)])
            retired_seat = person.full_name if person is not None else None

    said: list[str] = []
    if "code" in changes and changes["code"] is not None:
        code = clean_workplace(changes["code"], workplace.station_kind, workplace.label_uk)["code"]
        if code != workplace.code:
            if workplace.first_on_at is not None:
                raise ConflictError(CODE_FROZEN.format(code=workplace.code))
            holder = (
                await db.execute(select(Workplace.label_uk).where(Workplace.code == code))
            ).scalar_one_or_none()
            if holder is not None:
                raise ConflictError(CODE_TAKEN_BY.format(code=code, label=holder))
            said.append(f"код {workplace.code} → {code}")
            workplace.code = code
    if "station_kind" in changes:
        workplace.station_kind = kind = _clean_kind(changes["station_kind"])
        said.append(f"тип «{_KIND_LABELS[kind]}»" if kind else "без типу")
        if kind != "assembly" and workplace.printer_id is not None:
            printer = await db.get(Printer, workplace.printer_id)
            workplace.printer_id = None
            label = printer.label_uk if printer is not None else str(workplace.printer_id)
            notice = PRINTER_TAKEN_OFF.format(label=label)
            said.append(f"знято принтер «{label}»")
    if "label_uk" in changes:
        workplace.label_uk = _clean_label(changes["label_uk"])
        said.append(f"назва «{workplace.label_uk}»")
    if "is_active" in changes and changes["is_active"] is not None:
        if changes["is_active"]:
            switch_on(workplace)
        else:
            workplace.is_active = False
        said.append("увімкнено" if workplace.is_active else "вимкнено")
    if "printer_id" in changes:
        said.append(await _point_at_printer(db, workplace, changes["printer_id"]))
    if "allowed_posts" in changes:
        workplace.allowed_posts = await _clean_posts(db, changes["allowed_posts"])
        said.append(_posts_said(workplace.allowed_posts))
    if retired_seat is not None:
        said.append(f"звільнено {retired_seat}")
    await db.flush()

    view = {
        **workplace_dict(workplace),
        "printer_id": workplace.printer_id,
        "printer_label": None,
        "notice": notice,
    }
    if workplace.printer_id is not None:
        printer = await db.get(Printer, workplace.printer_id)
        view["printer_label"] = printer.label_uk if printer else None
    if said:
        _journal(db, actor, f"Змінено стіл {workplace.code}: " + ", ".join(said))
    await db.commit()

    if said:
        await _notify([_station_topic(workplace.code), "production"], "workplaces")
    return view


def qr_base_url() -> str:
    """The address a table's QR opens: the plant's public origin, over https.

    `PUBLIC_BASE_URL` and not `FRONTEND_URL` since «М-4» (17.09.2026). The repo
    answers `FRONTEND_URL` three different ways — the LAN address in
    `.env.example`, the public name in the code default, a GitHub secret in the
    deploy — and a sticker bakes in whichever it was on the day it was printed.
    A phone camera opens exactly what the symbol says, and inside the plant the
    router's split DNS points the public name at 192.168.0.109, so one name is
    right in both places and a LAN address never reaches paper.
    """
    return os.getenv("PUBLIC_BASE_URL", "").strip() or DEFAULT_PUBLIC_BASE_URL


async def switch_on_for_sticker(
    db: AsyncSession, actor: Worker, workplace_id: int
) -> dict[str, Any]:
    """A sticker asked for a table that is off switches it on first («Я-19» D2).

    A write of its own (POST), never a side effect of the card's GET: a GET
    passes the foreign-Origin check that guards writes, so a link opened in a
    logged-in manager's browser must not be able to switch a table on. The
    page calls this, then fetches the card. A table already on is left alone
    and nothing is journaled.
    """
    workplace = await db.get(Workplace, workplace_id)
    if workplace is None:
        raise NotFoundError(WORKPLACE_NOT_FOUND)
    turned_on = switch_on(workplace)
    if turned_on:
        _journal(
            db,
            actor,
            f"Увімкнено стіл «{workplace.label_uk}» ({workplace.code}) для друку його наклейки",
        )
    await db.flush()
    view = workplace_dict(workplace)
    await db.commit()
    if turned_on:
        await _notify([_station_topic(workplace.code), "production"], "workplaces")
    return view


async def qr_card_png(db: AsyncSession, workplace_id: int, actor: Worker) -> bytes:
    """One table's own card, for a sticker that has worn out («М-4», 17.09.2026).

    The row it leaves says `printed = 1` because one card was rendered and
    handed to the browser, which is the whole of what this path can honestly
    claim: whether the office printer put ink on paper is a fact nobody here is
    told. `printer_code` names the browser for the same reason — the machine
    that prints a sticker is not a machine this system has ever heard of.

    No state changes here beyond the audit row: a table that is off is
    refused, and the page switches it on first through
    `switch_on_for_sticker` («Я-19» D2), a POST.
    """
    workplace = await db.get(Workplace, workplace_id)
    if workplace is None:
        raise NotFoundError(WORKPLACE_NOT_FOUND)
    # A code never changes, so an old sticker keeps working — but a switched-off
    # table answers `INACTIVE_WORKPLACE` to every scan and every bind, and a
    # freshly laminated sticker for one is paper spent on a refusal. The sheet
    # already skips inactive tables; the card says why («О-9», 19.09.2026).
    if not workplace.is_active:
        raise ConflictError(RETIRED_NO_STICKER)

    png = await asyncio.to_thread(render_qr_card, workplace.code, workplace.label_uk, qr_base_url())
    db.add(
        LabelRun(
            workplace_id=workplace.id,
            printer_code=WORKPLACE_QR_PRINTER,
            label_kind=WORKPLACE_QR_KIND,
            actor_worker_id=actor.id,
            requested=1,
            printed=1,
            unprinted=None,
            source="panel",
            created_at=now_kyiv(),
        )
    )
    await db.commit()
    return png


async def qr_sheet_png(db: AsyncSession, page: int = 1) -> tuple[bytes, int]:
    """One page of the active tables' QR codes, and how many pages there are.

    A shop past one sheet is printed on several («О-3», 19.09.2026): the
    tables are paged in the scheme's order (`core.table_order`), `PAGE_SIZE` to a page, and the caller asks
    for one page at a time. A page past the end refuses instead of handing back
    an empty sheet — an empty sheet reads as «this shop has no tables», and a
    refusal names how many there really are.
    """
    active = (
        (await db.execute(select(Workplace).where(Workplace.is_active.is_(True)))).scalars().all()
    )
    pairs = [(row.code, row.label_uk) for row in await table_order.ordered(db, active)]
    pages = page_count(len(pairs))
    if page < 1 or page > pages:
        raise NotFoundError(NO_SUCH_PAGE.format(page=page, pages=pages))
    sheet = pairs[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
    png = await asyncio.to_thread(render_qr_sheet, sheet, qr_base_url())
    return png, pages
