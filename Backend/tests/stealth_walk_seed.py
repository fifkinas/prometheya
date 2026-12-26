"""The plant a hidden person left a trace on in every place («Ж-15c» step 8).

`tests/test_stealth_walk.py` calls every GET route of the application over it.
Two hidden people make the traces: `marker`, of the LOWEST rank, so that the
rank ladder never hides a missing stealth check, is the subject everywhere, and
`scribe`, a hidden director, is the doer of everything. `kin` are hidden people
of the marker's surname for the lists the marker cannot stand on himself (the
archive, the failed trainees).

A new table that names a person gets its row here, and its route a line there.
"""

import gzip
import hashlib
import io
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from PIL import Image
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from core import home_session
from core.permissions import Permission
from core.printer_registry import UNIT_QR_KIND, refresh_printers
from core.redis_client import redis_client
from core.role_registry import EXTERNAL_ONLY_PERMISSIONS, refresh_roles
from core.security import create_kiosk_token
from core.serials import mint_serial
from core.spec_registry import refresh_specs
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    AnnouncementPlay,
    AnnouncementSlot,
    AssistantThread,
    Attendance,
    AttendanceHistory,
    AttendanceReset,
    AuthSettings,
    BatteryConfig,
    BatteryNorm,
    BatteryRename,
    BatteryUnit,
    CanvasDocument,
    CatalogMedia,
    CatalogMediaJob,
    CatalogStageView,
    DayExport,
    DoorEvent,
    ErasedLabel,
    HikPerson,
    Instruction,
    InstructionMedia,
    LabelLayout,
    LabelRun,
    LayerLabel,
    Material,
    MaterialTransaction,
    NormBalanceReset,
    Offboarding,
    OffboardingStep,
    PaidDay,
    PartRule,
    Payout,
    PayRate,
    PayRateAmount,
    PayrollSettings,
    PostDeletionRequest,
    PremiumPaidDay,
    PremiumPayout,
    PresenceDay,
    PrintAgent,
    Printer,
    PrintLog,
    ProductionOrder,
    ProductionOrderDraft,
    ProductionOrderFile,
    ProductionOrderItem,
    ProductionOrderRevision,
    ProductionOrderShipment,
    ProductionOrderTruck,
    QualityAlert,
    SalaryReportRun,
    ScanRefusal,
    SharedAccess,
    SharedAccessHolder,
    Shift,
    Specialization,
    StageEvent,
    StageEventCorrection,
    TabletScreenSettings,
    TaskType,
    TraineePromotion,
    UnitCorrection,
    VoicePreview,
    Warehouse,
    Worker,
    WorkerBadge,
    WorkerDevice,
    WorkerDistinctPair,
    WorkerEmploymentKind,
    WorkerJournalEntry,
    WorkerPayRate,
    WorkerPhoto,
    WorkerRemoval,
    WorkerRequest,
    WorkerRequestFile,
    WorkerSession,
    WorkLog,
    Workplace,
    WorkplaceBinding,
)
from services import request_files, worker_devices
from services.role_service import TOP_TIER_ONLY_PERMISSIONS
from tests.test_model_pending_route import a_scene, make_glb

# Numbers no other value of an answer can contain.
MARKER_ID = 918273645
LEAVER_ID = 918273646
FAILED_ID = 918273647
BARE_ID = 918273648
SCRIBE_ID = 918273651
FORMER_ID = 918273660
NOBODY_ID = 918273699

SURNAME = "Кривобок"
MARKER = f"{SURNAME} Маркіян Левкович"
SCRIBE_SURNAME = "Завірюха"
SCRIBE = f"{SCRIBE_SURNAME} Орест Гнатович"
MARKER_CODE = "MRK-7314"
NOBODY_CODE = "NBD-0000"
MARKER_PHONE = "+380671239874"
MARKER_CHAT = "5550917263"
# The end of every hidden person's e-mail, and of nobody else's.
HIDDEN_MAIL = "hidden-walk@plant.test"

AGENT_KEY = "walk-agent-key"
VOICE = "walk-voice"
DRAFT_TOKEN = "walk-draft-token"
BLOB = b"walk"
SHA = hashlib.sha256(BLOB).hexdigest()
MODEL = gzip.compress(make_glb(a_scene("Cell")))


def picture(kind: str = "JPEG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (400, 400), (90, 120, 150)).save(out, kind)
    return out.getvalue()


FACE = picture()
WEBP = picture("WEBP")


@dataclass
class Plant:
    """Ids, numbers and cookies read once: a route's rollback expires the rows
    a test holds, and touching one afterwards would load outside the loop."""

    ids: dict[str, int] = field(default_factory=dict)
    codes: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, dict[str, str]] = field(default_factory=dict)
    # The rows the marker and the scribe left, by the name a path calls them.
    rows: dict[str, Any] = field(default_factory=dict)


def all_rights(rank: int) -> list[str]:
    """Every right a person of this rank can hold; a partner's own are nobody's here."""
    closed = set(EXTERNAL_ONLY_PERMISSIONS)
    if rank < 5:
        closed |= set(TOP_TIER_ONLY_PERMISSIONS)
    return [right.value for right in Permission if right not in closed]


class Seed:
    """One `await Seed(...).plant()` per test; the methods are the plant's departments."""

    def __init__(self, db, make_worker, device_cookie, media_dir: Path) -> None:
        self.db = db
        self.make_worker = make_worker
        self.device_cookie = device_cookie
        self.media_dir = media_dir
        self.now: datetime = now_kyiv()
        self.today = today_kyiv()
        self.people: dict[str, Worker] = {}
        self.out = Plant()

    async def plant(self) -> Plant:
        await refresh_roles(self.db)
        await refresh_specs(self.db)
        await clear_budgets()
        await self.cast()
        await self.catalogue()
        await self.floor()
        await self.shifts()
        await self.pay()
        await self.cards()
        await self.asks()
        await self.orders()
        await self.warehouse()
        await self.accesses()
        await self.system()
        await self.journals()
        await self.doors()
        await self.sign_in()
        await self.db.commit()
        await refresh_printers(self.db)
        return self.out

    async def add(self, name: str, row: Any) -> Any:
        """The row, and its id under the name the path tables know it by."""
        self.db.add(row)
        await self.db.flush()
        self.out.rows[name] = row.id
        return row

    async def all(self, *rows: Any) -> None:
        self.db.add_all(rows)
        await self.db.flush()

    # -- the people ---------------------------------------------------------

    async def cast(self) -> None:
        make = self.make_worker
        welder = {"specialization": "welder"}
        partner_role = (
            await self.db.execute(
                select(Specialization.default_role_code).where(
                    Specialization.code == "order_manager"
                )
            )
        ).scalar_one()
        self.people = {
            "marker": await make(
                "worker",
                id=MARKER_ID,
                full_name=MARKER,
                unique_code=MARKER_CODE,
                phone=MARKER_PHONE,
                email=f"marker.{HIDDEN_MAIL}",
                tg_chat_id=MARKER_CHAT,
                is_hidden=True,
                **welder,
            ),
            "leaver": await make(
                "worker",
                id=LEAVER_ID,
                full_name=f"{SURNAME} Гнат Левкович",
                email=f"leaver.{HIDDEN_MAIL}",
                is_hidden=True,
                archived_at=self.now,
                archive_reason="dismissed",
                **welder,
            ),
            "failed": await make(
                "worker",
                id=FAILED_ID,
                full_name=f"{SURNAME} Захар Левкович",
                is_hidden=True,
                archived_at=self.now,
                archive_reason="internship_failed",
                specialization="trainee",
                internship_started_on=self.today - timedelta(days=9),
                internship_ended_on=self.today,
            ),
            # A card short of everything, five days worked on the trainee's papers.
            "bare": await make(
                "worker",
                id=BARE_ID,
                full_name=f"{SURNAME} Лука Левкович",
                is_hidden=True,
                employment_kind="trainee",
                **welder,
            ),
            # A card from before names were trimmed keeps the space it was typed with;
            # two of the plant's do, and the rows below copied the name without it.
            "scribe": await make(
                "super_admin", id=SCRIBE_ID, full_name=f"{SCRIBE} ", is_hidden=True
            ),
            "former": await make(
                "worker",
                id=FORMER_ID,
                full_name="Колишня Віра Іванівна",
                archived_at=self.now,
                archive_reason="dismissed",
                **welder,
            ),
            # He signs in from home too: a door management has no key to.
            "seen": await make(
                "worker",
                full_name="Видимий Петро Ілліч",
                tg_chat_id="1000001",
                home_password_hash="walk",
                home_password_set_at=self.now - timedelta(minutes=1),
                home_password_chat_id="1000001",
                **welder,
            ),
            "below": await make(
                "hr", full_name="Нижча Ольга Петрівна", granted_permissions=all_rights(4)
            ),
            "below_plain": await make("sub_admin", full_name="Бригадир Олег Савич"),
            "above": await make(
                "shift_lead", full_name="Вища Ганна Львівна", granted_permissions=all_rights(5)
            ),
            "partner": await make(
                partner_role,
                full_name="Партнер Із Дніпра",
                specialization="order_manager",
                tg_chat_id="1000000",
                granted_permissions=[right.value for right in EXTERNAL_ONLY_PERMISSIONS],
            ),
        }
        for person in self.people.values():
            await self.db.refresh(person)

    def person(self, name: str) -> int:
        return self.people[name].id

    # -- the catalogue ------------------------------------------------------

    async def catalogue(self) -> None:
        self.card = BatteryConfig(name="PRO-WALK-1", norm=10, norm_weld=10, is_active=True)
        await self.add("battery_id", self.card)
        await self.all(
            BatteryRename(
                battery_id=self.card.id,
                old_name="PRO-WALK-0",
                new_name="PRO-WALK-1",
                renamed_at=self.now,
                renamed_by_id=self.person("scribe"),
                renamed_by_name=SCRIBE,
            ),
            BatteryNorm(
                battery_id=self.card.id,
                task="welding",
                norm=11,
                valid_from=self.today,
                set_by_id=self.person("scribe"),
                set_by_name=SCRIBE,
            ),
            CatalogMedia(
                battery_id=self.card.id,
                kind="photo",
                content=WEBP,
                thumb=WEBP,
                content_type="image/webp",
                byte_size=len(WEBP),
                sha256=hashlib.sha256(WEBP).hexdigest(),
                thumb_sha256=hashlib.sha256(WEBP).hexdigest(),
                uploaded_by_name=SCRIBE,
                confirmed_at=self.now,
                confirmed_by_name=SCRIBE,
            ),
            CatalogMediaJob(
                battery_id=self.card.id,
                status="ready",
                size_in=4,
                original_name="walk.glb",
                uploaded_by_id=self.person("scribe"),
                uploaded_by_name=SCRIBE,
                started_at=self.now,
                finished_at=self.now,
                content=MODEL,
                byte_size=len(MODEL),
                sha256=hashlib.sha256(MODEL).hexdigest(),
            ),
            CatalogMedia(
                battery_id=self.card.id,
                kind="model3d",
                content=MODEL,
                content_type="model/gltf-binary",
                content_encoding="gzip",
                byte_size=len(MODEL),
                sha256=hashlib.sha256(MODEL).hexdigest(),
                uploaded_by_name=SCRIBE,
            ),
            PartRule(
                scope="card",
                battery_id=self.card.id,
                match_kind="name",
                match_key="walk",
                layer_code="cells",
                state="live",
                created_by_name=SCRIBE,
            ),
            PartRule(
                scope="plant",
                match_kind="name",
                match_key="walk plant",
                layer_code="shell",
                state="live",
                created_by_name=SCRIBE,
            ),
            CatalogStageView(
                battery_id=self.card.id,
                stage="welding",
                layers={"cells": "shown"},
                updated_by_name=SCRIBE,
            ),
        )
        await self.db.execute(
            pg_insert(LayerLabel)
            .values(code="cells", label_uk="Комірки", updated_by_name=SCRIBE)
            .on_conflict_do_update(index_elements=["code"], set_={"updated_by_name": SCRIBE})
        )
        guide = await self.add(
            "instruction_id",
            Instruction(
                title="Як варити",
                body_md="Повільно",
                kind="process",
                battery_id=self.card.id,
                is_published=True,
            ),
        )
        await self.add(
            "media_id",
            InstructionMedia(
                instruction_id=guide.id,
                kind="photo",
                content=WEBP,
                thumb=WEBP,
                content_type="image/webp",
                filename="walk.webp",
                byte_count=len(WEBP),
                sha256=hashlib.sha256(WEBP).hexdigest(),
            ),
        )

    # -- the floor ----------------------------------------------------------

    async def table(self, name: str, code: str, sitter: str | None) -> Workplace:
        table = await self.add(
            name,
            Workplace(code=code, station_kind="welding", label_uk=f"Стіл {code}", is_active=True),
        )
        if sitter is not None:
            await self.all(
                WorkplaceBinding(
                    workplace_id=table.id,
                    worker_id=self.person(sitter),
                    bound_by_id=self.person("scribe"),
                )
            )
        return table

    async def unit(self, maker: str | None, **fields: Any) -> BatteryUnit:
        number = (
            await self.db.execute(text("SELECT nextval('battery_unit_serial_seq')"))
        ).scalar_one()
        unit = BatteryUnit(
            serial=mint_serial(int(number)),
            battery_id=self.card.id,
            created_by_id=None if maker is None else self.person(maker),
            **{"current_stage": "printed", "created_at": self.now, **fields},
        )
        self.db.add(unit)
        await self.db.flush()
        return unit

    async def scan(self, unit: BatteryUnit, stage: str, who: str, **fields: Any) -> StageEvent:
        event = StageEvent(
            unit_id=unit.id,
            stage=stage,
            worker_id=self.person(who),
            specialization_code="welder",
            workplace_id=self.out.rows["workplace_id"],
            **{"scanned_at": self.now, "source": "station", **fields},
        )
        self.db.add(event)
        await self.db.flush()
        return event

    async def floor(self) -> None:
        rows = self.out.rows
        table = await self.table("workplace_id", "walk_1", "marker")
        seen_table = await self.table("seen_workplace_id", "walk_2", "seen")
        await self.table("own_workplace_id", "walk_3", "below")
        rows["code"], rows["seen_code"] = table.code, seen_table.code

        await self.add(
            "run_id",
            LabelRun(
                workplace_id=table.id,
                actor_worker_id=self.person("marker"),
                printer_code="spec",
                label_kind="unit_qr",
                requested=2,
                printed=2,
                source="station",
                created_at=self.now,
                state="done",
                finished_at=self.now,
                battery_id=self.card.id,
            ),
        )
        await self.all(
            LabelRun(
                actor_worker_id=self.person("seen"),
                printer_code="spec",
                label_kind="unit_qr",
                requested=1,
                printed=1,
                source="phone",
                created_at=self.now,
            )
        )
        await self.add(
            "own_run_id",
            LabelRun(
                workplace_id=rows["own_workplace_id"],
                actor_worker_id=self.person("scribe"),
                printer_code="spec",
                label_kind="unit_qr",
                requested=1,
                printed=1,
                source="phone",
                created_at=self.now,
                state="done",
                finished_at=self.now,
                battery_id=self.card.id,
            ),
        )
        made = await self.unit("marker", current_stage="welded")
        rows["serial"] = made.serial
        event = await self.scan(made, "welded", "marker")
        await self.add("event_id", event)
        broken = await self.unit(
            "marker", current_stage="defect", defect_reason="Шов", defect_stage="Зварювання"
        )
        await self.scan(
            broken, "welded", "marker", scanned_at=self.now - timedelta(minutes=5), pass_no=1
        )
        await self.scan(
            broken, "tested_defect", "marker", defect_reason="Шов", defect_stage="Зварювання"
        )
        visible = await self.unit("seen", current_stage="welded")
        await self.scan(visible, "welded", "seen")
        nobodys = await self.unit(None, current_stage="welded")
        self.db.add(
            StageEvent(
                unit_id=nobodys.id,
                stage="welded",
                worker_id=None,
                workplace_id=table.id,
                scanned_at=self.now,
                source="station",
            )
        )
        binned = await self.unit(
            "marker",
            current_stage="discarded",
            discarded_at=self.now,
            discarded_by_name=SCRIBE,
        )
        rows["discarded_serial"] = binned.serial
        # An unused label of each: what the sweep of the panel bins.
        await self.unit("marker")
        await self.unit("seen")
        number = (
            await self.db.execute(text("SELECT nextval('battery_unit_serial_seq')"))
        ).scalar_one()
        await self.all(
            StageEventCorrection(
                event_id=event.id,
                from_worker_id=self.person("seen"),
                from_worker_name=self.people["seen"].full_name,
                to_worker_id=self.person("marker"),
                to_worker_name=MARKER,
                reason="Інша людина за столом",
                corrected_at=self.now,
                corrected_by_id=self.person("scribe"),
                corrected_by_name=SCRIBE,
            ),
            UnitCorrection(
                unit_id=made.id,
                from_battery_id=self.card.id,
                from_battery_name="PRO-WALK-0",
                to_battery_id=self.card.id,
                to_battery_name=self.card.name,
                reason="Не той виріб",
                corrected_at=self.now,
                corrected_by_id=self.person("scribe"),
                corrected_by_name=SCRIBE,
            ),
            ErasedLabel(
                serial=mint_serial(int(number)),
                battery_id=self.card.id,
                battery_name=self.card.name,
                printed_at=self.now,
                printed_by_id=self.person("marker"),
                printed_by_name=MARKER,
                discarded_at=self.now,
                discarded_by_name=SCRIBE,
                erased_at=self.now,
                erased_by_name=SCRIBE,
            ),
            ScanRefusal(
                at=self.now,
                workplace_id=table.id,
                workplace_code=table.code,
                worker_id=self.person("marker"),
                worker_name=MARKER,
                route="scan",
                reason="duplicate",
                detail=f"Цей виріб уже зварив {MARKER}",
                source="station",
                serial=made.serial,
                unit_id=made.id,
                http_status=409,
            ),
            QualityAlert(
                at=self.now,
                kind="person",
                worker_id=self.person("marker"),
                battery_id=self.card.id,
                workplace_id=table.id,
                window_days=7,
                defects=3,
                total=9,
                percent=Decimal("33.3"),
                threshold=5,
                text=f"{MARKER}: брак 33 %",
                recipients=1,
            ),
            NormBalanceReset(
                worker_id=self.person("seen"),
                reset_from=self.today,
                reason="Новий відлік",
                by_id=self.person("scribe"),
                by_name=SCRIBE,
            ),
            NormBalanceReset(
                worker_id=self.person("marker"),
                reset_from=self.today,
                reason="Новий відлік",
                by_id=self.person("scribe"),
                by_name=SCRIBE,
            ),
        )
        await self.db.execute(
            pg_insert(CanvasDocument)
            .values(doc_key="hall", items=[], version=1, updated_by_name=SCRIBE)
            .on_conflict_do_update(
                index_elements=["doc_key"],
                set_={"updated_by_name": SCRIBE, "updated_at": self.now},
            )
        )

    # -- the timesheet ------------------------------------------------------

    def mark(self, shift: Shift, who: str, **fields: Any) -> Attendance:
        return Attendance(
            shift_id=shift.id,
            worker_id=self.person(who),
            edited_by_id=self.person("scribe"),
            marked_at=self.now,
            spec_code="welder",
            **{"is_present": True, "hours": 8, "minutes": 0, **fields},
        )

    async def shifts(self) -> None:
        scribe = self.person("scribe")
        shift = await self.add(
            "shift_id",
            Shift(foreman_id=scribe, date=self.today, status="closed", submitted_at=self.now),
        )
        own = await self.add(
            "below_shift_id",
            Shift(foreman_id=self.person("below"), date=self.today, status="draft"),
        )
        # A book of the shipped foreman's own, for the writes he may send.
        await self.add(
            "below_plain_shift_id",
            Shift(foreman_id=self.person("below_plain"), date=self.today, status="draft"),
        )
        yesterday = Shift(
            foreman_id=scribe,
            date=self.today - timedelta(days=1),
            status="closed",
            submitted_at=self.now,
        )
        await self.all(yesterday)
        # Written before he was hidden, in a book its foreman still edits.
        for reader in ("below", "below_plain"):
            await self.add(
                f"{reader}_log_id",
                WorkLog(
                    shift_id=self.out.rows[f"{reader}_shift_id"],
                    worker_id=self.person("marker"),
                    battery_name=self.card.name,
                    task_type=TaskType.WELDING.value,
                    amount=2,
                ),
            )
        await self.add("att_id", self.mark(shift, "marker", comment="запізнився"))
        await self.all(
            self.mark(shift, "seen"),
            self.mark(shift, "below"),
            self.mark(own, "seen"),
            self.mark(yesterday, "marker"),
            self.mark(yesterday, "seen"),
        )
        for day in (shift, yesterday):
            await self.all(
                *[
                    WorkLog(
                        shift_id=day.id,
                        worker_id=self.person(who),
                        battery_name=self.card.name,
                        task_type=TaskType.WELDING.value,
                        amount=5,
                    )
                    for who in (("marker", "seen") if day is shift else ("marker",))
                ]
            )
        for back in range(2, 7):
            day = Shift(
                foreman_id=self.person("above"),
                date=self.today - timedelta(days=back),
                status="closed",
                submitted_at=self.now,
            )
            await self.all(day)
            await self.all(self.mark(day, "bare"))
        await self.all(
            WorkLog(
                shift_id=shift.id,
                worker_id=self.person("marker"),
                battery_name=self.card.name,
                task_type=TaskType.WELDING.value,
                amount=1,
                is_defect=True,
                defect_reason="Шов",
                defect_stage="Зварювання",
            ),
            PrintLog(
                worker_id=self.person("marker"),
                printed_by_id=self.person("scribe"),
                role="welder",
                amount=7,
                timestamp=self.now,
            ),
            PrintLog(
                worker_id=self.person("seen"),
                printed_by_id=self.person("scribe"),
                role="welder",
                amount=3,
                timestamp=self.now,
            ),
            DayExport(
                work_date=self.today,
                revision=1,
                file_name="walk.xlsx",
                triggered_by_name=SCRIBE,
            ),
        )
        self.out.rows["work_date"] = self.today.isoformat()

    # -- the money ----------------------------------------------------------

    async def pay(self) -> None:
        scribe = {"id": self.person("scribe"), "name": SCRIBE}
        rate = PayRate(label_uk="Обхідна", created_by_id=scribe["id"], created_by_name=SCRIBE)
        await self.all(rate)
        await self.all(
            PayRateAmount(
                rate_id=rate.id,
                amount=Decimal(120),
                valid_from=self.today,
                set_by_id=scribe["id"],
                set_by_name=SCRIBE,
            )
        )
        since = self.today - timedelta(days=30)
        await self.db.execute(
            update(PayrollSettings).values(premium_from=since, payouts_from=since)
        )
        await self.all(
            SalaryReportRun(
                kind="workbook",
                period_start=self.today,
                period_end=self.today,
                generated_by_id=scribe["id"],
                generated_by_name=SCRIBE,
                total_hours=Decimal(8),
                total_salary=Decimal(800),
            )
        )
        for who in ("marker", "seen"):
            payout = Payout(
                worker_id=self.person(who),
                worker_name=self.people[who].full_name,
                paid_at=self.now,
                paid_by_id=scribe["id"],
                paid_by_name=SCRIBE,
                total_amount=Decimal(800),
            )
            voided = Payout(
                worker_id=self.person(who),
                worker_name=self.people[who].full_name,
                paid_at=self.now,
                paid_by_id=scribe["id"],
                paid_by_name=SCRIBE,
                total_amount=Decimal(100),
                voided_at=self.now,
                voided_by_id=scribe["id"],
                voided_by_name=SCRIBE,
            )
            premium = PremiumPayout(
                worker_id=self.person(who),
                date_from=self.today - timedelta(days=1),
                date_to=self.today - timedelta(days=1),
                base_amount=Decimal(100),
                coefficient=Decimal("1.30"),
                amount=Decimal(130),
                percent=Decimal("110.0"),
                days_count=1,
                paid_by_id=scribe["id"],
                paid_at=self.now,
            )
            await self.all(payout, voided, premium)
            if who == "marker":
                self.out.rows["payout_id"] = payout.id
                self.out.rows["premium_payout_id"] = premium.id
            await self.all(
                PaidDay(
                    payout_id=payout.id,
                    worker_id=self.person(who),
                    work_date=self.today - timedelta(days=1),
                    hours=Decimal(8),
                    spec_code="welder",
                    amount=Decimal(800),
                ),
                PremiumPaidDay(
                    payout_id=premium.id,
                    worker_id=self.person(who),
                    day=self.today - timedelta(days=1),
                    percent=Decimal("110.0"),
                    hours=Decimal(8),
                    rate_amount=Decimal(100),
                    delta_amount=Decimal(30),
                ),
                WorkerPayRate(
                    worker_id=self.person(who),
                    amount=Decimal(130),
                    valid_from=since,
                    set_by_id=scribe["id"],
                    set_by_name=SCRIBE,
                ),
                WorkerEmploymentKind(
                    worker_id=self.person(who),
                    kind="official",
                    valid_from=since,
                    set_by_id=scribe["id"],
                    set_by_name=SCRIBE,
                ),
                SalaryReportRun(
                    kind="person",
                    worker_id=self.person(who),
                    period_start=self.today,
                    period_end=self.today,
                    generated_by_id=scribe["id"],
                    generated_by_name=SCRIBE,
                    row_count=1,
                    total_hours=Decimal(8),
                    total_salary=Decimal(800),
                ),
            )

    # -- the cards ----------------------------------------------------------

    async def cards(self) -> None:
        scribe = {"id": self.person("scribe"), "name": SCRIBE}
        for who in ("marker", "seen", "former"):
            await self.all(
                WorkerPhoto(
                    worker_id=self.person(who), full=FACE, thumb=FACE, original=FACE, version=3
                ),
                WorkerBadge(
                    worker_id=self.person(who),
                    token_hash=hashlib.sha256(f"badge {who}".encode()).hexdigest(),
                    issued_by_name=SCRIBE,
                ),
            )
        for who, ended in (("marker", None), ("seen", None), ("below", f"Забуто: {SCRIBE}")):
            phone = WorkerDevice(
                worker_id=self.person(who),
                token_hash=hashlib.sha256(f"phone {who}".encode()).hexdigest(),
                label="Обхідний телефон",
                place="Стіл walk_1",
                trusted_at=self.now,
                trusted_by=f"chief:{scribe['id']}",
                revoked_at=self.now if ended else None,
                revoked_reason=ended,
            )
            await self.all(phone)
            await self.all(
                WorkerSession(
                    worker_id=self.person(who),
                    jti=hashlib.sha256(f"session {who}".encode()).hexdigest()[:32],
                    device_label="Обхідний телефон",
                    ip_address="203.0.113.9",
                    expires_at=self.now + timedelta(days=1),
                    station_code="walk_1",
                    proved_at=self.now,
                    proved_station_code="walk_1",
                    device_id=phone.id,
                )
            )
            if who == "marker":
                self.out.rows["device_id"] = phone.id
        # A phone nobody vouched for yet: «Нові телефони» on the panels.
        waiting = WorkerDevice(
            worker_id=self.person("marker"),
            token_hash=hashlib.sha256(b"waiting").hexdigest(),
            label="Новий телефон",
        )
        await self.all(waiting)
        pending, _ = await worker_devices.open_request(
            self.people["marker"], waiting, "walk-session", MARKER_PHONE, None
        )
        self.out.rows["request_id"] = pending.request_id
        await self.add(
            "promotion_id",
            TraineePromotion(
                worker_id=self.person("marker"),
                worker_name=MARKER,
                spec_code="trainee",
                qualifying_days=5,
                ended_on=self.today,
            ),
        )
        first, second = sorted((self.person("marker"), self.person("seen")))
        await self.all(
            WorkerDistinctPair(
                worker_a_id=first,
                worker_b_id=second,
                created_by_id=scribe["id"],
                created_by_name=SCRIBE,
            ),
            WorkerRemoval(
                kind="empty",
                removed_worker_id=918273640,
                full_name=f"{SURNAME} Степан Левкович",
                removed_by_id=scribe["id"],
                removed_by_name=SCRIBE,
                plan={"card": {"is_hidden": True}},
            ),
            WorkerRemoval(
                kind="merged",
                removed_worker_id=918273641,
                full_name="Двійник Без Прапорця",
                kept_worker_id=self.person("marker"),
                removed_by_id=scribe["id"],
                removed_by_name=SCRIBE,
                plan={"card": {}},
            ),
            WorkerRemoval(
                kind="empty",
                removed_worker_id=918273642,
                full_name="Порожня Картка Видима",
                removed_by_id=scribe["id"],
                removed_by_name=SCRIBE,
                plan={"card": {}},
            ),
        )
        await self.add(
            "post_request_id",
            PostDeletionRequest(
                spec_code="welder",
                spec_label="Зварник",
                requested_by_id=scribe["id"],
                requested_by_name=SCRIBE,
                reason="Зайва посада",
                status="open",
            ),
        )
        self.out.rows["spec_id"] = (
            await self.db.execute(select(Specialization.id).where(Specialization.code == "welder"))
        ).scalar_one()

    # -- the asks -----------------------------------------------------------

    async def asks(self) -> None:
        for name, who, kind, answered in (
            ("ask_other", "marker", "other", False),
            ("ask_pay", "marker", "payout", False),
            ("ask_bug", "marker", "bug", False),
            ("ask_below", "below", "other", True),
            ("ask_seen", "seen", "other", True),
        ):
            ask = await self.add(
                name,
                WorkerRequest(
                    worker_id=self.person(who),
                    worker_name=self.people[who].full_name,
                    worker_post="Зварник",
                    kind=kind,
                    message="Прошу змінити графік",
                    status="resolved" if answered else "open",
                    seen_at=self.now if answered else None,
                    seen_by_name=SCRIBE if answered else None,
                    resolved_at=self.now if answered else None,
                    resolved_by_name=SCRIBE if answered else None,
                    resolution_comment="Погоджено" if answered else None,
                ),
            )
            stored = f"{ask.id}/walk.webp"
            place = self.media_dir / stored
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes(WEBP)
            await self.add(
                f"{name}_file",
                WorkerRequestFile(
                    request_id=ask.id,
                    kind="photo",
                    content_type="image/webp",
                    byte_count=len(WEBP),
                    sha256=hashlib.sha256(WEBP).hexdigest(),
                    storage_path=stored,
                    filename="walk.webp",
                    uploaded_by_name=self.people[who].full_name,
                ),
            )

    # -- the orders ---------------------------------------------------------

    async def orders(self) -> None:
        scribe = {"id": self.person("scribe"), "name": SCRIBE}
        order = await self.add(
            "order_id",
            ProductionOrder(
                order_number="WALK-1",
                external_number="WALK-1",
                customer="Замовник",
                status="placed",
                placed_by_id=scribe["id"],
                placed_by_name=SCRIBE,
                placed_at=self.now,
                note="",
            ),
        )
        await self.all(
            ProductionOrder(
                order_number="WALK-2",
                external_number="WALK-2",
                customer="Замовник",
                status="cancelled",
                placed_by_id=scribe["id"],
                placed_by_name=SCRIBE,
                placed_at=self.now,
                cancelled_at=self.now,
                cancelled_by_name=SCRIBE,
                cancel_reason="Помилка",
                cancel_kind="mistake",
                note="",
            )
        )
        await self.add(
            "archived_order_id",
            ProductionOrder(
                order_number="WALK-3",
                external_number="WALK-3",
                customer="Замовник",
                status="cancelled",
                placed_by_id=scribe["id"],
                placed_by_name=SCRIBE,
                placed_at=self.now,
                cancelled_at=self.now,
                cancelled_by_name=SCRIBE,
                cancel_reason="Помилка",
                cancel_kind="mistake",
                archived_at=self.now,
                archived_by_id=scribe["id"],
                archived_by_name=SCRIBE,
                note="",
            ),
        )
        item = await self.add(
            "item_id",
            ProductionOrderItem(
                order_id=order.id, battery_id=self.card.id, quantity=10, position=0
            ),
        )
        pack = await self.unit("marker", current_stage="welded", order_id=order.id)
        await self.scan(pack, "welded", "marker")
        truck = await self.add(
            "truck_id",
            ProductionOrderTruck(
                order_id=order.id,
                number=1,
                sent_at=self.now,
                waybill_number="ТТН-1",
                waybill_by_name=SCRIBE,
                waybill_at=self.now,
            ),
        )
        await self.all(
            ProductionOrderShipment(
                order_id=order.id,
                item_id=item.id,
                truck_id=truck.id,
                quantity=2,
                shipped_at=self.now,
                shipped_by_id=scribe["id"],
                shipped_by_name=SCRIBE,
            ),
            ProductionOrderShipment(
                order_id=order.id,
                item_id=item.id,
                truck_id=truck.id,
                quantity=1,
                shipped_at=self.now,
                shipped_by_id=scribe["id"],
                shipped_by_name=SCRIBE,
                voided_at=self.now,
                voided_by_id=scribe["id"],
                voided_by_name=SCRIBE,
                void_reason="Помилка",
            ),
            ProductionOrderRevision(
                order_id=order.id,
                revision=1,
                changed_by_id=scribe["id"],
                changed_by_name=SCRIBE,
                changed_at=self.now,
                changes=[],
            ),
            ProductionOrderDraft(
                owner_id=self.person("below"),
                token=DRAFT_TOKEN,
                payload={"customer": "Замовник", "due": "", "lines": []},
            ),
            ProductionOrderDraft(
                owner_id=scribe["id"],
                token="walk-scribe",
                payload={"customer": "", "due": "", "lines": []},
            ),
        )
        for name, kind, on_truck in (("file_id", "invoice", None), ("ttn_id", "waybill", truck.id)):
            await self.add(
                name,
                ProductionOrderFile(
                    order_id=order.id,
                    kind=kind,
                    truck_id=on_truck,
                    filename="walk.pdf",
                    content_type="application/pdf",
                    size_bytes=len(BLOB),
                    sha256=SHA,
                    data=BLOB,
                    uploaded_by_name=SCRIBE,
                ),
            )

    # -- the warehouse and the accesses -------------------------------------

    async def warehouse(self) -> None:
        store = Warehouse(
            name="Обхідний склад", keeper_worker_id=self.person("marker"), keeper_name=MARKER
        )
        goods = Material(name="Обхідний матеріал", unit="шт", current_stock=Decimal(5))
        await self.all(store, goods)
        await self.all(
            MaterialTransaction(
                material_id=goods.id,
                amount=Decimal(1),
                tx_type="OUT",
                warehouse_id=store.id,
                actor_id=self.person("scribe"),
                actor_name=SCRIBE,
                counterparty_id=self.person("marker"),
                counterparty_name=MARKER,
                timestamp=self.now,
            ),
            MaterialTransaction(
                material_id=goods.id,
                amount=Decimal(1),
                tx_type="AUTO_SPEND",
                warehouse_id=store.id,
                actor_id=self.person("scribe"),
                actor_name=SCRIBE,
                shift_id=self.out.rows["shift_id"],
                timestamp=self.now,
            ),
        )
        self.out.rows["warehouse_id"], self.out.rows["material_id"] = store.id, goods.id

    async def accesses(self) -> None:
        access = await self.add(
            "access_id",
            SharedAccess(
                name="Обхідна скринька",
                kind="service",
                rotation="manual",
                owner_worker_id=self.person("marker"),
                last_rotated_at=self.now,
                last_rotated_by_id=self.person("scribe"),
            ),
        )
        await self.add(
            "holder_id",
            SharedAccessHolder(
                access_id=access.id,
                worker_id=self.person("marker"),
                granted_by_id=self.person("scribe"),
            ),
        )
        await self.all(
            SharedAccessHolder(
                access_id=access.id,
                worker_id=self.person("seen"),
                granted_by_id=self.person("scribe"),
            ),
        )
        for who in ("leaver", "former"):
            leaving = Offboarding(worker_id=self.person(who), archived_at=self.now)
            await self.all(leaving)
            await self.all(
                OffboardingStep(
                    offboarding_id=leaving.id,
                    title="Забрати бейдж",
                    kind="badge",
                    assignee_worker_id=self.person("marker"),
                    status="done",
                    due_at=self.now,
                    done_by_id=self.person("scribe"),
                    done_at=self.now,
                )
            )
            if who == "leaver":
                await self.add(
                    "step_id",
                    OffboardingStep(
                        offboarding_id=leaving.id,
                        title="Закрити сховище",
                        kind="vault",
                        assignee_worker_id=self.person("marker"),
                        status="open",
                        due_at=self.now,
                    ),
                )
                # He was hidden after the archive: the title kept his address.
                await self.all(
                    OffboardingStep(
                        offboarding_id=leaving.id,
                        title=f"Призупинити акаунт Google: leaver.{HIDDEN_MAIL}",
                        kind="google",
                        assignee_worker_id=self.person("marker"),
                        status="open",
                        due_at=self.now,
                    )
                )

    # -- «Система» ----------------------------------------------------------

    async def system(self) -> None:
        agent = await self.add(
            "agent_id",
            PrintAgent(
                label_uk="Обхідний ПК",
                hostname="walk-pc",
                registered_at=self.now,
                registered_by_name=SCRIBE,
                key_hash=hashlib.sha256(AGENT_KEY.encode()).hexdigest(),
                enrolled_at=self.now,
                last_seen_at=self.now,
            ),
        )
        await self.all(
            PrintAgent(
                label_uk="Відкликаний ПК",
                hostname="walk-old",
                registered_at=self.now,
                registered_by_name=SCRIBE,
                revoked_at=self.now,
                revoked_by_name=SCRIBE,
            ),
            Printer(
                code="walk_spec",
                label_uk="Обхідний принтер",
                usb_serial="walk-usb",
                width_mm=100,
                height_mm=60,
                gap_mm=3,
                darkness=8,
                speed=3,
                transport="agent",
                agent_id=agent.id,
            ),
            LabelLayout(
                label_kind=UNIT_QR_KIND,
                roll_w_mm=58,
                roll_h_mm=40,
                version=77,
                items=[],
                is_active=False,
                note="",
                created_by_name=SCRIBE,
            ),
            AssistantThread(worker_id=self.person("marker"), title="Чуже питання"),
            VoicePreview(voice_id=VOICE, audio=BLOB),
        )
        await self.add(
            "thread_id", AssistantThread(worker_id=self.person("below"), title="Моє питання")
        )
        slot = await self.add(
            "slot_id",
            AnnouncementSlot(time=time(3, 7), text="Обхідне оголошення", enabled=False, audio=BLOB),
        )
        await self.all(
            AnnouncementPlay(
                slot_id=slot.id,
                slot_time=time(3, 7),
                text="Обхідне оголошення",
                source="manual",
                started_at=self.now,
                finished_at=self.now,
                ok=True,
            )
        )
        await self.db.execute(
            pg_insert(TabletScreenSettings)
            .values(id=1, updated_by_id=self.person("scribe"), updated_by_name=SCRIBE)
            .on_conflict_do_update(
                index_elements=["id"],
                set_={"updated_by_id": self.person("scribe"), "updated_by_name": SCRIBE},
            )
        )

    # -- the journals -------------------------------------------------------

    async def journals(self) -> None:
        lines: list[Any] = [
            AdminActionLog(
                admin_name=SCRIBE,
                action_type="Склад",
                description="Склад «Обхідний склад»: змінено залишок",
                timestamp=self.now,
            ),
            AdminActionLog(
                admin_name=self.people["below"].full_name,
                action_type="Картка",
                description=f"{MARKER}: змінено телефон",
                subject_worker_id=self.person("marker"),
                timestamp=self.now,
            ),
        ]
        for who in ("marker", "seen", "below", "former"):
            lines += [
                WorkerJournalEntry(
                    worker_id=self.person(who),
                    actor_name=SCRIBE,
                    action_type="post",
                    details=f"Змінено посаду, зі слів: {SCRIBE}",
                    created_at=self.now,
                ),
                AttendanceHistory(
                    worker_id=self.person(who),
                    work_date=self.today,
                    actor_name=SCRIBE,
                    action="override",
                    details=f"виправив явку (у бригадира: {SCRIBE}): присутній",
                    created_at=self.now,
                ),
            ]
        # A line of somebody visible that names the pair, written before one was hidden.
        lines.append(
            WorkerJournalEntry(
                worker_id=self.person("seen"),
                actor_name=self.people["below"].full_name,
                action_type="other",
                details="Позначено як різних людей: "
                f"№ {MARKER_CODE} «{MARKER}» і № {self.people['seen'].unique_code} «Видимий»",
                created_at=self.now,
            )
        )
        lines.append(
            AttendanceReset(
                worker_id=self.person("marker"),
                work_date=self.today - timedelta(days=2),
                reset_by_name=SCRIBE,
            )
        )
        await self.all(*lines)

    # -- the entrance -------------------------------------------------------

    async def doors(self) -> None:
        await self.add(
            "hik_row_id",
            HikPerson(
                worker_id=self.person("marker"),
                hik_code=MARKER_CODE,
                hik_person_id="walk-person",
                status="active",
                synced_name=MARKER,
            ),
        )
        await self.all(
            DoorEvent(
                source="manual",
                occurred_at=self.now,
                hik_person_id="walk-person",
                worker_id=self.person("marker"),
                direction="in",
                parsed=True,
            ),
            PresenceDay(
                worker_id=self.person("marker"),
                day=self.today,
                first_in=self.now,
                events_count=1,
                status="at_work",
            ),
        )

    # -- the cookies --------------------------------------------------------

    async def sign_in(self) -> None:
        await self.db.execute(
            pg_insert(AuthSettings)
            .values(id=1, home_login_enabled=True)
            .on_conflict_do_update(index_elements=["id"], set_={"home_login_enabled": True})
        )
        for name, person in self.people.items():
            self.out.ids[name] = person.id
            self.out.codes[name] = person.unique_code
            if person.archived_at is None and name != "marker":
                self.out.cookies[name] = await self.device_cookie(person)
        self.out.ids["nobody"], self.out.codes["nobody"] = NOBODY_ID, NOBODY_CODE
        kiosk = create_kiosk_token(table=self.out.rows["code"])
        self.out.cookies["kiosk"] = {"Cookie": f"kiosk_token={kiosk}"}
        self.out.cookies["agent"] = {"Authorization": f"Bearer {AGENT_KEY}"}
        home = await home_session.open_home_session(self.db, self.people["seen"], a_request())
        self.out.cookies["home"] = {"Cookie": f"home_code={home.token}"}


async def clear_budgets() -> None:
    """Every request of the walk comes from one address: no budget is its subject."""
    for spent in ("rl:*", f"dev:flood:{MARKER_ID}"):
        async for key in redis_client.scan_iter(spent):
            await redis_client.delete(key)


async def unhide(db, plant: Plant, *names: str) -> None:
    """The same people, no longer hidden: the control of a door only a table opens."""
    ids = [plant.ids[name] for name in names]
    await db.execute(update(Worker).where(Worker.id.in_(ids)).values(is_hidden=False))
    await db.commit()


def a_request() -> Any:
    """What `open_home_session` reads of the request: the browser and the address."""
    from starlette.requests import Request

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "query_string": b"",
            "headers": [(b"user-agent", b"walk")],
            "client": ("203.0.113.7", 4321),
        }
    )


assert request_files.MEDIA_DIR  # the test points it at its own folder
