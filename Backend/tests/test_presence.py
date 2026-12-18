"""A person's day at the plant from the door's events («ХК-6», design §2, §4, §6).

`compute_day` is pure and tested without a database: the span, every way a
break does or does not count, one event today and yesterday, three events. The
rest runs against the database: the recompute as a target, the tab's day in
«посада → прізвище → id» order with the settled mark beside, the dossier's
days, the Excel, the Hik card's line, and the nightly job that re-raises.
"""

from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta

import openpyxl
import pytest
from sqlalchemy import func, select

from core.errors import ValidationError
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ, content_disposition, today_kyiv
from database.models import Attendance, DoorEvent, PresenceDay
from services import presence, presence_export
from services.presence import AT_WORK, CLOSED, NO_EXIT, BreakRule, EventPoint, compute_day
from services.spec_order import spec_priority_map, worker_sort_key

DAY = date(2026, 10, 19)  # a Monday
TODAY = date(2026, 10, 25)


def at(hour: int, minute: int = 0, day: date = DAY) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=KYIV_TZ)


def lunch(**kwargs) -> BreakRule:
    return BreakRule(starts=time(12, 30), ends=time(13, 15), **kwargs)


# ===========================================================================
# compute_day -- pure
# ===========================================================================


class TestComputeDay:
    def test_two_events_give_the_span(self):
        day = compute_day([EventPoint(at(7, 52)), EventPoint(at(17, 48))], [], TODAY)
        assert day.span_minutes == 9 * 60 + 56
        assert day.break_minutes == 0
        assert day.net_minutes == 9 * 60 + 56
        assert day.status == CLOSED
        assert day.first_in == at(7, 52)
        assert day.last_out == at(17, 48)

    def test_the_lunch_fully_inside_counts_45(self):
        day = compute_day([EventPoint(at(8)), EventPoint(at(17))], [lunch()], TODAY)
        assert day.break_minutes == 45
        assert day.net_minutes == 9 * 60 - 45

    def test_a_partial_overlap_counts_the_overlap(self):
        day = compute_day([EventPoint(at(8)), EventPoint(at(12, 50))], [lunch()], TODAY)
        assert day.break_minutes == 20

    def test_a_break_outside_the_span_counts_nothing(self):
        day = compute_day([EventPoint(at(13, 30)), EventPoint(at(17))], [lunch()], TODAY)
        assert day.break_minutes == 0

    def test_a_break_not_deducted_counts_nothing(self):
        day = compute_day([EventPoint(at(8)), EventPoint(at(17))], [lunch(deducted=False)], TODAY)
        assert day.break_minutes == 0

    def test_a_weekday_bit_off_counts_nothing(self):
        monday_off = 127 & ~1
        day = compute_day(
            [EventPoint(at(8)), EventPoint(at(17))], [lunch(days_mask=monday_off)], TODAY
        )
        assert day.break_minutes == 0

    def test_a_break_retired_later_still_counts_on_the_past_day(self):
        rule = lunch(valid_from=date(2026, 10, 1), retired_on=date(2026, 10, 20))
        day = compute_day([EventPoint(at(8)), EventPoint(at(17))], [rule], TODAY)
        assert day.break_minutes == 45

    def test_a_break_retired_that_day_no_longer_counts(self):
        rule = lunch(valid_from=date(2026, 10, 1), retired_on=DAY)
        day = compute_day([EventPoint(at(8)), EventPoint(at(17))], [rule], TODAY)
        assert day.break_minutes == 0

    def test_a_break_not_yet_in_force_counts_nothing(self):
        rule = lunch(valid_from=DAY + timedelta(days=1))
        day = compute_day([EventPoint(at(8)), EventPoint(at(17))], [rule], TODAY)
        assert day.break_minutes == 0

    def test_net_never_goes_below_zero(self):
        day = compute_day([EventPoint(at(12, 40)), EventPoint(at(13))], [lunch()], TODAY)
        assert day.span_minutes == 20
        assert day.net_minutes == 0

    def test_one_event_today_is_at_work(self):
        day = compute_day([EventPoint(at(7, 52, TODAY))], [], TODAY)
        assert day.status == AT_WORK
        assert day.last_out is None
        assert day.span_minutes is None
        assert day.net_minutes is None

    def test_one_event_yesterday_is_no_exit(self):
        day = compute_day([EventPoint(at(7, 52, TODAY - timedelta(days=1)))], [], TODAY)
        assert day.status == NO_EXIT

    def test_three_events_take_the_first_and_the_last(self):
        events = [EventPoint(at(12)), EventPoint(at(7, 50)), EventPoint(at(17, 30))]
        day = compute_day(events, [], TODAY)
        assert day.first_in == at(7, 50)
        assert day.last_out == at(17, 30)
        assert day.events_count == 3

    def test_today_with_the_last_event_an_entry_stays_at_work(self):
        events = [EventPoint(at(8, 0, TODAY), "in"), EventPoint(at(13, 15, TODAY), "in")]
        assert compute_day(events, [], TODAY).status == AT_WORK
        events = [EventPoint(at(8, 0, TODAY), "in"), EventPoint(at(13, 15, TODAY), "out")]
        assert compute_day(events, [], TODAY).status == CLOSED

    def test_the_six_seeded_breaks_come_to_seventy_minutes(self):
        seeded = [
            BreakRule(time(10, 20), time(10, 25)),
            BreakRule(time(11, 20), time(11, 25)),
            BreakRule(time(12, 30), time(13, 15)),
            BreakRule(time(14, 20), time(14, 25)),
            BreakRule(time(15, 20), time(15, 25)),
            BreakRule(time(16, 20), time(16, 25)),
        ]
        day = compute_day([EventPoint(at(7, 52)), EventPoint(at(17, 48))], seeded, TODAY)
        assert day.break_minutes == 70
        assert day.net_minutes == 8 * 60 + 46
        assert presence.breaks_of_day(seeded, DAY) == (70, 70)


# ===========================================================================
# The database side
# ===========================================================================


async def _event(db, worker, moment, direction="unknown", **kwargs):
    row = DoorEvent(
        source=kwargs.pop("source", "manual"),
        external_id=kwargs.pop("external_id", f"t-{worker.id if worker else 'x'}-{moment}"),
        occurred_at=moment,
        worker_id=worker.id if worker else None,
        direction=direction,
        **kwargs,
    )
    db.add(row)
    await db.flush()
    return row


async def _day_row(db, worker_id: int, day: date) -> PresenceDay | None:
    return (
        await db.execute(
            select(PresenceDay)
            .where(PresenceDay.worker_id == worker_id, PresenceDay.day == day)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


@pytest.mark.asyncio
@pytest.mark.db
class TestRecompute:
    async def test_the_recompute_is_a_target_not_an_increment(self, db, make_worker):
        worker = await make_worker()
        await _event(db, worker, at(7, 52))
        await _event(db, worker, at(12, 0))
        await presence.recompute_days(db, [(worker.id, DAY)])
        await presence.recompute_days(db, [(worker.id, DAY)])
        count = (
            await db.execute(select(func.count()).where(PresenceDay.worker_id == worker.id))
        ).scalar_one()
        assert count == 1

        await _event(db, worker, at(17, 48))
        await presence.recompute_days(db, [(worker.id, DAY)])
        row = await _day_row(db, worker.id, DAY)
        assert row is not None
        assert row.events_count == 3
        assert row.span_minutes == 9 * 60 + 56
        # The seeded breaks (from 18.10.2026) are in force on the 19th.
        assert row.break_minutes == 70
        assert row.net_minutes == 8 * 60 + 46
        assert row.status == CLOSED

    async def test_an_unparsed_event_never_enters_the_day(self, db, make_worker):
        worker = await make_worker()
        await _event(db, worker, at(7, 0), parsed=False)
        await _event(db, worker, at(8, 0))
        await presence.recompute_days(db, [(worker.id, DAY)])
        row = await _day_row(db, worker.id, DAY)
        assert row is not None
        assert row.events_count == 1
        assert row.first_in == at(8, 0)

    async def test_the_range_finds_every_day_with_events(self, db, make_worker):
        one = await make_worker()
        two = await make_worker()
        await _event(db, one, at(8, 0))
        await _event(db, two, at(9, 0, DAY + timedelta(days=1)))
        await presence.recompute_range(db, DAY, DAY + timedelta(days=1))
        assert await _day_row(db, one.id, DAY) is not None
        assert await _day_row(db, two.id, DAY + timedelta(days=1)) is not None

    async def test_the_nightly_job_reraises(self, monkeypatch):
        async def broken(*args, **kwargs):
            raise RuntimeError("БД недоступна (тестова аварія)")

        monkeypatch.setattr(presence, "recompute_range", broken)
        with pytest.raises(RuntimeError):
            await presence.nightly_recompute()

    async def test_the_nightly_job_flips_yesterday_to_no_exit(self, db, make_worker, monkeypatch):
        @asynccontextmanager
        async def shared():
            yield db

        monkeypatch.setattr(presence, "AsyncSessionLocal", shared)
        worker = await make_worker()
        yesterday = today_kyiv() - timedelta(days=1)
        await _event(db, worker, at(8, 0, yesterday))
        await presence.nightly_recompute()
        row = await _day_row(db, worker.id, yesterday)
        assert row is not None
        assert row.status == NO_EXIT


@pytest.mark.asyncio
@pytest.mark.db
class TestReads:
    async def test_the_day_follows_worker_sort_key_and_carries_the_mark(
        self, db, make_worker, make_shift
    ):
        people = [
            await make_worker(full_name="Яковенко Ірина"),
            await make_worker(full_name="Абрамович Олег"),
            await make_worker(full_name="Іваненко Петро", specialization="trial_solderer"),
        ]
        for person in people[:2]:
            await _event(db, person, at(8, 0))
            await _event(db, person, at(17, 0))
        await presence.recompute_days(db, [(p.id, DAY) for p in people[:2]])
        # The third has a mark on a handed-in statement and no event at all.
        foreman = await make_worker(role="sub_admin")
        shift = await make_shift(foreman, status="closed", date=DAY)
        db.add(Attendance(shift_id=shift.id, worker_id=people[2].id, is_present=True, hours=9))
        await db.flush()

        board = await presence.day_board(db, DAY)
        ranks = await spec_priority_map(db)
        ours = {p.id for p in people}
        got = [row["worker_id"] for row in board["rows"] if row["worker_id"] in ours]
        assert got == [w.id for w in sorted(people, key=lambda w: worker_sort_key(ranks, w))]
        third = next(row for row in board["rows"] if row["worker_id"] == people[2].id)
        assert third["presence"] is None
        assert third["mark"] == {
            "is_present": True,
            "hours": 9,
            "minutes": 0,
            "absence_reason": None,
        }
        first = next(row for row in board["rows"] if row["worker_id"] == people[0].id)
        assert first["presence"]["net_minutes"] == 9 * 60 - 70
        assert len(first["events"]) == 2

    async def test_unknown_persons_list_ids_only(self, db):
        await _event(db, None, at(8, 0), hik_person_id="STRANGER-1")
        await _event(db, None, at(9, 0), hik_person_id="STRANGER-1", external_id="t-s-2")
        unknown = await presence.unknown_persons(db)
        row = next(u for u in unknown if u["hik_person_id"] == "STRANGER-1")
        assert row["events"] == 2
        assert set(row) == {"hik_person_id", "events", "first_at", "last_at"}

    async def test_the_dossier_reads_newest_first(self, db, make_worker):
        worker = await make_worker()
        await _event(db, worker, at(8, 0))
        await _event(db, worker, at(8, 0, DAY + timedelta(days=1)))
        await presence.recompute_range(db, DAY, DAY + timedelta(days=1))
        days = await presence.worker_days(db, worker.id, DAY, DAY + timedelta(days=1))
        assert [d["day"] for d in days] == [
            (DAY + timedelta(days=1)).isoformat(),
            DAY.isoformat(),
        ]

    async def test_the_hik_card_line(self, db, monkeypatch):
        monkeypatch.delenv(presence.WEBHOOK_SECRET_ENV, raising=False)
        await redis_client.delete(presence.POLL_STATE_KEY)
        before = await presence.door_summary(db)
        db.add(
            DoorEvent(
                source="webhook",
                external_id="t-summary-1",
                occurred_at=at(8, 0),
                parsed=False,
            )
        )
        await db.flush()
        after = await presence.door_summary(db)
        assert after["events_today"] == before["events_today"] + 1
        assert after["unparsed_today"] == before["unparsed_today"] + 1
        assert after["webhook_configured"] is False
        assert after["line"].endswith("вебхук: секрет не заданий")
        monkeypatch.setenv(presence.WEBHOOK_SECRET_ENV, "s3cret")
        assert (await presence.door_summary(db))["line"].endswith("вебхук: налаштовано")


@pytest.mark.asyncio
@pytest.mark.db
class TestExcel:
    async def test_rows_titles_and_safe_strings(self, db, make_worker):
        worker = await make_worker(full_name="=1+1")
        await _event(db, worker, at(7, 52))
        await _event(db, worker, at(17, 48))
        await presence.recompute_days(db, [(worker.id, DAY)])
        output = await presence_export.workbook(db, DAY, DAY, "Тест Директор")
        book = openpyxl.load_workbook(output)
        assert book.sheetnames == ["Прохідна"]
        sheet = book["Прохідна"]
        assert str(sheet.cell(1, 1).value).startswith("Прохідна за 19.10.2026")
        assert [sheet.cell(2, c).value for c in range(1, 12)] == presence_export.HEADERS
        # The terminal reads entries only: the sixth column is the last pass, not a departure.
        assert presence_export.HEADERS[5] == "Останній прохід"
        assert "Пішов" not in presence_export.HEADERS
        rows = [
            [cell.value for cell in row]
            for row in sheet.iter_rows(min_row=3)
            if row[2].value == "=1+1"
        ]
        assert rows == [
            [
                "19.10.2026",
                "пн",
                "=1+1",
                rows[0][3],
                "07:52",
                "17:48",
                "9 г 56 хв",
                "1 г 10 хв",
                "8 г 46 хв",
                "-",
                2,
            ]
        ]
        # A string, never a formula.
        assert sheet.cell(3, 3).data_type == "s"

    async def test_the_period_is_bounded(self, db):
        with pytest.raises(ValidationError):
            await presence_export.collect(db, DAY, DAY + timedelta(days=92), "x")
        with pytest.raises(ValidationError):
            await presence_export.collect(db, DAY, DAY - timedelta(days=1), "x")

    async def test_the_route_answers_a_workbook(self, client, make_worker, auth_cookie):
        director = await make_worker(role="super_admin")
        response = await client.get(
            "/api/v1/hik/events/export.xlsx",
            params={"date_from": DAY.isoformat(), "date_to": DAY.isoformat()},
            headers=auth_cookie(director),
        )
        assert response.status_code == 200
        expected = content_disposition("Прохідна_2026-10-19_2026-10-19.xlsx")
        assert response.headers["content-disposition"] == next(iter(expected.values()))

    async def test_the_route_refuses_93_days(self, client, make_worker, auth_cookie):
        director = await make_worker(role="super_admin")
        response = await client.get(
            "/api/v1/hik/events/export.xlsx",
            params={"date_from": "2026-01-01", "date_to": "2026-04-30"},
            headers=auth_cookie(director),
        )
        assert response.status_code == 422
        assert "92" in response.json()["detail"]

    async def test_a_worker_cannot_read_the_tab(self, client, make_worker, auth_cookie):
        worker = await make_worker()
        response = await client.get("/api/v1/hik/events/day", headers=auth_cookie(worker))
        assert response.status_code == 403


# ===========================================================================
# The review's fixes («ХК-6/7» review, 18.10.2026)
# ===========================================================================


class TestReviewPure:
    def test_one_pass_by_two_doors_stays_one_pass(self):
        # The webhook and the poll both bring 07:52:11: still «виходу немає».
        twice = [EventPoint(at(7, 52), "in"), EventPoint(at(7, 52) + timedelta(microseconds=5))]
        day = compute_day(twice, [], TODAY)
        assert day.events_count == 1
        assert day.status == NO_EXIT
        assert day.last_out is None

    def test_two_doors_a_second_apart_are_one_pass(self):
        # One door rounds 07:52:11.6 up, the other truncates it.
        late = EventPoint(at(7, 52) + timedelta(seconds=12), "in")
        early = EventPoint(at(7, 52) + timedelta(seconds=11))
        kept = presence.dedupe_points([late, early])
        assert kept == [late]
        day = compute_day([early, late], [], TODAY)
        assert (day.events_count, day.status) == (1, NO_EXIT)

    def test_two_passes_two_seconds_apart_stay_two(self):
        first = EventPoint(at(7, 52) + timedelta(seconds=11))
        second = EventPoint(at(7, 52) + timedelta(seconds=13))
        assert presence.dedupe_points([second, first]) == [first, second]

    def test_a_chain_a_second_apart_keeps_the_third(self):
        # The anchor is the kept pass, not the last row seen.
        points = [EventPoint(at(8) + timedelta(seconds=s)) for s in (0, 1, 2)]
        assert presence.dedupe_points(points) == [points[0], points[2]]

    def test_a_doubled_pair_counts_two_passes(self):
        points = [
            EventPoint(at(8)),
            EventPoint(at(8), "in"),
            EventPoint(at(17)),
            EventPoint(at(17)),
        ]
        day = compute_day(points, [], TODAY)
        assert (day.events_count, day.span_minutes, day.status) == (2, 9 * 60, CLOSED)

    def test_overlapping_and_duplicate_breaks_are_taken_once(self):
        rules = [
            lunch(),
            lunch(),
            BreakRule(starts=time(13, 0), ends=time(13, 30)),
        ]
        day = compute_day([EventPoint(at(8)), EventPoint(at(17))], rules, TODAY)
        # 12:30–13:30 merged: 60 minutes, not 45 + 45 + 30.
        assert day.break_minutes == 60
        assert presence.breaks_of_day(rules, DAY) == (60, 60)

    def test_an_instant_near_kyiv_midnight_lands_on_its_kyiv_day(self):
        from datetime import UTC

        before = datetime(2026, 10, 19, 20, 59, 30, tzinfo=UTC)  # 23:59:30 in Kyiv
        after = datetime(2026, 10, 19, 21, 0, 30, tzinfo=UTC)  # 00:00:30 in Kyiv
        assert presence.kyiv_day(before) == date(2026, 10, 19)
        assert presence.kyiv_day(after) == date(2026, 10, 20)


@pytest.mark.asyncio
@pytest.mark.db
class TestReviewDatabase:
    async def test_the_same_pass_from_two_sources_is_one_pass_on_the_tab(self, db, make_worker):
        worker = await make_worker()
        await _event(db, worker, at(7, 52), "in", source="webhook", external_id="EV-1")
        await _event(db, worker, at(7, 52), "in", source="poll", external_id="EV-1")
        await presence.recompute_days(db, [(worker.id, DAY)])
        row = await _day_row(db, worker.id, DAY)
        assert row is not None
        assert (row.events_count, row.last_out) == (1, None)
        assert row.status != CLOSED
        board = await presence.day_board(db, DAY)
        mine = next(r for r in board["rows"] if r["worker_id"] == worker.id)
        assert len(mine["events"]) == 1
        assert mine["presence"]["events_count"] == 1

    async def test_the_board_lists_the_pass_the_day_counted(self, db, make_worker):
        # The re-review: the board kept the first row («невідомо»), the day the `in`.
        worker = await make_worker()
        await _event(db, worker, at(7, 52) + timedelta(seconds=11), source="poll", external_id="A")
        await _event(
            db, worker, at(7, 52) + timedelta(seconds=12), "in", source="webhook", external_id="B"
        )
        await _event(db, worker, at(17, 48), source="poll", external_id="C")
        await _event(
            db, worker, at(17, 48) + timedelta(seconds=2), "out", source="poll", external_id="D"
        )
        await presence.recompute_days(db, [(worker.id, DAY)])
        row = await _day_row(db, worker.id, DAY)
        assert row is not None and row.events_count == 3
        board = await presence.day_board(db, DAY)
        mine = next(r for r in board["rows"] if r["worker_id"] == worker.id)
        assert [e["direction"] for e in mine["events"]] == ["in", "unknown", "out"]
        assert mine["presence"]["events_count"] == 3

    async def test_events_either_side_of_kyiv_midnight_make_two_days(self, db, make_worker):
        from datetime import UTC

        worker = await make_worker()
        await _event(db, worker, datetime(2026, 10, 19, 20, 59, 30, tzinfo=UTC))
        await _event(db, worker, datetime(2026, 10, 19, 21, 0, 30, tzinfo=UTC))
        await presence.recompute_days(db, [(worker.id, DAY), (worker.id, DAY + timedelta(days=1))])
        late = await _day_row(db, worker.id, DAY)
        early = await _day_row(db, worker.id, DAY + timedelta(days=1))
        assert late is not None and early is not None
        assert (late.events_count, early.events_count) == (1, 1)

    async def test_the_excel_says_a_dash_while_the_person_is_inside(self, db, make_worker):
        worker = await make_worker(full_name="Всередині Тест")
        today = today_kyiv()
        moment = datetime.combine(today, time(7, 52), tzinfo=KYIV_TZ)
        await _event(db, worker, moment, "in")
        await _event(db, worker, moment + timedelta(minutes=13), "in")
        await presence.recompute_days(db, [(worker.id, today)])
        row = await _day_row(db, worker.id, today)
        assert row is not None and row.status == AT_WORK
        sheet = openpyxl.load_workbook(await presence_export.workbook(db, today, today, "Тест"))[
            "Прохідна"
        ]
        mine = next(r for r in sheet.iter_rows(min_row=3) if r[2].value == "Всередині Тест")
        assert mine[5].value == "-"

    @pytest.mark.parametrize("role", ["sub_admin", "hr"])
    async def test_the_right_alone_below_rank_5_is_refused(
        self, client, make_worker, auth_cookie, role
    ):
        viewer = await make_worker(role=role)
        headers = auth_cookie(viewer)
        for path, params in (
            ("/api/v1/hik/events/day", {}),
            (f"/api/v1/hik/events/workers/{viewer.id}/days", {}),
            (
                "/api/v1/hik/events/export.xlsx",
                {"date_from": DAY.isoformat(), "date_to": DAY.isoformat()},
            ),
        ):
            response = await client.get(path, params=params, headers=headers)
            assert response.status_code == 403, (role, path)
            assert response.json()["detail"].startswith("Прохідну відкривають")

    async def test_rank_5_with_the_right_reads_the_door(self, client, make_worker, auth_cookie):
        lead = await make_worker(role="shift_lead")
        headers = auth_cookie(lead)
        for path, params in (
            ("/api/v1/hik/events/day", {}),
            (f"/api/v1/hik/events/workers/{lead.id}/days", {}),
            (
                "/api/v1/hik/events/export.xlsx",
                {"date_from": DAY.isoformat(), "date_to": DAY.isoformat()},
            ),
        ):
            response = await client.get(path, params=params, headers=headers)
            assert response.status_code == 200, path
