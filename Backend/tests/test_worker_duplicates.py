"""«ДЛ-1c» (P-159 amendment 2, S1–S3): the list «Можливі дублі» and its reads.

The open pairs, the pairs marked as two people, the tombstones and the dry run
of the empty card's removal. Every person here is invented. The suite's other
fixtures are named «Тест <hex>», which the matcher may pair among themselves,
so each test reads only the pairs of the cards it made.
"""

import random
import time

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    WorkerDistinctPair,
    WorkerJournalEntry,
    WorkLog,
)
from services import worker_duplicates, worker_merge
from services.worker_duplicates import best_matches, similar_pairs

ADMIN = "/api/v1/admin"


# -- the matcher (pure) ------------------------------------------------------


def test_the_matcher_finds_the_plants_shapes_and_not_a_shared_surname():
    names = {
        1: "Коваленко Олександр",
        2: "Коваленко Олесандр Петрович",  # two words against three, a typo in the given name
        3: "Олександр Коваленко",  # given name first
        4: "Коваленко Ірина Степанівна",  # the same surname, another person
        5: "Коваленка Олександр Петрович",  # one letter off in the surname
        6: "Бойко Іван",
    }
    found = similar_pairs(names)
    assert found[(1, 3)] == "same"
    assert found[(1, 2)] == "likely"
    assert found[(1, 5)] == "likely"
    assert (1, 4) not in found and (2, 4) not in found
    assert not any(6 in pair for pair in found)


def test_the_matcher_over_1000_invented_cards_holds_under_two_seconds():
    rng = random.Random(1131)  # noqa: S311 -- invented names, not a secret
    surnames = [
        f"{stem}{end}"
        for stem in (
            "Ков",
            "Мель",
            "Бонд",
            "Ткач",
            "Шевч",
            "Кравч",
            "Олій",
            "Лисен",
            "Савч",
            "Гнат",
        )
        for end in ("аленко", "ничук", "аренко", "енко", "ук", "ишин")
    ]
    given = ["Олександр", "Іван", "Тарас", "Остап", "Ірина", "Марія", "Петро", "Андрій", "Ольга"]
    fathers = ["Петрович", "Іванович", "Степанівна", "Олегович", "Ілліч", ""]
    names = {
        i: " ".join(w for w in (rng.choice(surnames), rng.choice(given), rng.choice(fathers)) if w)
        for i in range(1, 1001)
    }
    started = time.perf_counter()
    found = similar_pairs(names)
    took = time.perf_counter() - started
    assert took < 2.0, took
    # The buckets lose nothing: every pair found by brute force on a slice is found.
    from core.person_match import similarity

    sample = list(names)[:150]
    brute = {
        (a, b)
        for i, a in enumerate(sample)
        for b in sample[i + 1 :]
        if similarity(names[a], names[b]) is not None
    }
    assert brute <= set(found)


def test_an_archived_duplicate_takes_the_same_name_over_a_likely_one_and_skips_a_marked_pair():
    live = {10: "Гнатюк Остап Ілліч", 11: "Гнатюк Остап", 12: "Гнатюк Олег"}
    assert best_matches({20: "Гнатюк Остап"}, live, set()) == {20: (11, "same")}
    assert best_matches({20: "Гнатюк Остап"}, live, {(11, 20)}) == {20: (10, "likely")}
    assert best_matches({21: "Лисенко Марія"}, live, set()) == {21: None}


# -- the open pairs ----------------------------------------------------------


def _mine(entries, *ids):
    wanted = set(ids)
    return [e for e in entries if {c["id"] for c in e["cards"]} <= wanted]


async def test_the_card_with_more_history_is_offered_to_stay_and_the_older_on_a_tie(
    db, make_worker, make_shift
):
    actor = await make_worker("programmer")
    foreman = await make_worker("sub_admin")
    older = await make_worker(full_name="Савчук Тарас Олегович")
    newer = await make_worker(full_name="Савчук Тарас")

    [pair] = _mine(await worker_duplicates.open_pairs(db, actor), older.id, newer.id)
    assert pair["verdict"] == "схоже ім’я"
    assert pair["suggested_kept_id"] == older.id
    assert [c["id"] for c in pair["cards"]] == [older.id, newer.id]

    shift = await make_shift(foreman)
    db.add(Attendance(shift_id=shift.id, worker_id=newer.id, hours=8, edited_by_id=foreman.id))
    db.add(
        WorkLog(
            shift_id=shift.id, worker_id=newer.id, battery_name="X-1", amount=1, task_type="solder"
        )
    )
    await db.flush()

    [pair] = _mine(await worker_duplicates.open_pairs(db, actor), older.id, newer.id)
    assert pair["suggested_kept_id"] == newer.id
    stays = pair["cards"][0]
    assert (stays["id"], stays["marks"], stays["output"]) == (newer.id, 1, 1)


async def test_an_archived_duplicate_stands_beside_its_live_match_and_the_live_card_stays(
    db, make_worker
):
    actor = await make_worker("programmer")
    live = await make_worker(full_name="Ткачишин Петро")
    dup = await make_worker(
        full_name="Ткачишин Петро", archived_at=now_kyiv(), archive_reason="duplicate"
    )
    alone = await make_worker(
        full_name="Олійук Ярема Несторович", archived_at=now_kyiv(), archive_reason="duplicate"
    )

    entries = await worker_duplicates.open_pairs(db, actor)
    [pair] = _mine(entries, live.id, dup.id)
    assert pair["verdict"] == "однакове ім’я"
    assert pair["suggested_kept_id"] == live.id
    assert pair["cards"][1]["archive_reason"] == "duplicate"
    [single] = _mine(entries, alone.id)
    assert single["cards"][0]["id"] == alone.id and single["suggested_kept_id"] is None


async def test_a_marked_pair_leaves_the_open_list_and_comes_back_when_unmarked(db, make_worker):
    actor = await make_worker("programmer")
    a = await make_worker(full_name="Лисенко Ольга Іванівна")
    b = await make_worker(full_name="Лисенко Ольга")

    await worker_duplicates.mark_distinct(db, b.id, a.id, actor)
    await worker_duplicates.mark_distinct(db, a.id, b.id, actor)  # ON CONFLICT: still one row
    rows = (
        (
            await db.execute(
                select(WorkerDistinctPair).where(WorkerDistinctPair.worker_b_id == max(a.id, b.id))
            )
        )
        .scalars()
        .all()
    )
    assert [(r.worker_a_id, r.worker_b_id) for r in rows] == [(min(a.id, b.id), max(a.id, b.id))]
    assert not _mine(await worker_duplicates.open_pairs(db, actor), a.id, b.id)
    [marked] = [
        p
        for p in await worker_duplicates.distinct_pairs(db, actor)
        if {p["a"], p["b"]} == {a.id, b.id}
    ]
    assert marked["marked_by"] == actor.full_name and marked["marked_at"]
    logged = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.description.like("Позначено як різних людей:%")
                )
            )
        )
        .scalars()
        .all()
    )
    assert any(f"№ {a.unique_code}" in line for line in logged)

    assert await worker_duplicates.unmark_distinct(db, a.id, b.id, actor) is True
    assert _mine(await worker_duplicates.open_pairs(db, actor), a.id, b.id)


async def test_marking_a_pair_needs_the_right_to_manage_both_cards(db, make_worker):
    """Parity with the merge preview and the removal: «Це різні люди» on a pair
    the actor may not merge is refused the same way, so a foreman cannot take
    his superiors' duplicate off the list of those who may merge it."""
    foreman = await make_worker("sub_admin")
    boss = await make_worker("super_admin", full_name="Гордієнко Марта Ігорівна")
    twin = await make_worker("super_admin", full_name="Гордієнко Марта")

    with pytest.raises(HTTPException) as marked:
        await worker_duplicates.mark_distinct(db, boss.id, twin.id, foreman)
    assert marked.value.status_code == 403
    with pytest.raises(HTTPException) as unmarked:
        await worker_duplicates.unmark_distinct(db, boss.id, twin.id, foreman)
    assert unmarked.value.status_code == 403
    rows = (
        (
            await db.execute(
                select(WorkerDistinctPair).where(
                    WorkerDistinctPair.worker_b_id == max(boss.id, twin.id)
                )
            )
        )
        .scalars()
        .all()
    )
    assert rows == []


async def test_a_pair_with_a_hidden_card_is_not_shown_below_the_stealth_gate(db, make_worker):
    programmer = await make_worker("programmer")
    worker = await make_worker()
    shown = await make_worker(full_name="Кравчук Андрій Петрович")
    hidden = await make_worker(full_name="Кравчук Андрій", is_hidden=True)
    assert _mine(await worker_duplicates.open_pairs(db, programmer), shown.id, hidden.id)
    # The service is the read; the route's right is tested below. A viewer
    # below the gate never gets the hidden card in a pair.
    assert not _mine(await worker_duplicates.open_pairs(db, worker), shown.id, hidden.id)


async def test_a_hidden_registrar_is_unnamed(db, make_worker):
    viewer = await make_worker("sub_admin")
    registrar = await make_worker("sub_admin", full_name="Гнатенко Зоряна", is_hidden=True)
    a = await make_worker(full_name="Шевчишин Остап Ілліч")
    b = await make_worker(full_name="Шевчишин Остап")
    db.add(
        WorkerJournalEntry(
            worker_id=b.id,
            actor_name=registrar.full_name,
            action_type="registration",
            details="Додано",
        )
    )
    await db.flush()

    [pair] = _mine(await worker_duplicates.open_pairs(db, viewer), a.id, b.id)
    [card] = [c for c in pair["cards"] if c["id"] == b.id]
    assert card["registered_by"] == "приховано" and card["registered_at"]


# -- the tombstones ----------------------------------------------------------


async def test_the_removals_list_is_newest_first_with_the_contacts_and_no_secret(db, make_worker):
    actor = await make_worker("programmer")
    kept = await make_worker(full_name="Бондаренко Марія Олегівна")
    first = await make_worker(
        full_name="Бондаренко Марія", phone="+380000000101", email="m.dup@example.test"
    )
    empty = await make_worker(full_name="Помилка Введення")
    seen = await worker_merge.preview(db, first.id, kept.id, actor)
    await worker_merge.merge(db, first.id, kept.id, seen["digest"], actor)
    await worker_merge.remove_empty(db, empty.id, actor)

    rows = await worker_duplicates.removals(db, actor)
    mine = [r for r in rows if r["full_name"] in ("Бондаренко Марія", "Помилка Введення")]
    assert [r["kind"] for r in mine] == ["empty", "merged"]
    merged = mine[1]
    assert merged["kept"] == {
        "id": kept.id,
        "full_name": "Бондаренко Марія Олегівна",
        "number": kept.unique_code,
    }
    # The kept card had no phone, so the phone moved to it; the tombstone still names it.
    assert (merged["phone"], merged["email"]) == ("+380000000101", "m.dup@example.test")
    assert merged["removed_by"] == actor.full_name
    assert set(merged) == {
        "id",
        "kind",
        "removed_at",
        "removed_by",
        "full_name",
        "number",
        "kept",
        "phone",
        "email",
    }


# -- the dry run of «Видалити порожню картку» --------------------------------


async def test_the_empty_preview_counts_the_absences_and_lists_what_a_card_holds(
    db, make_worker, make_shift
):
    actor = await make_worker("programmer")
    foreman = await make_worker("sub_admin")
    card = await make_worker(full_name="Помилка Друку")
    shift = await make_shift(foreman)
    db.add(
        Attendance(
            shift_id=shift.id, worker_id=card.id, is_present=False, hours=0, edited_by_id=foreman.id
        )
    )
    await db.flush()

    seen = await worker_merge.empty_preview(db, card.id, actor)
    assert seen["empty"] is True and seen["refusal"] is None
    assert seen["says"] == (
        "На картці немає відпрацьованих годин, виробітку, виплат і проходів. "
        "Позначок відсутності: 1 — їх буде скасовано разом із карткою."
    )

    db.add(
        WorkLog(
            shift_id=shift.id, worker_id=card.id, battery_name="X-1", amount=1, task_type="solder"
        )
    )
    await db.flush()
    seen = await worker_merge.empty_preview(db, card.id, actor)
    assert seen["empty"] is False
    assert seen["says"] == "Видалити не можна — на картці є: виробіток бригадирської книги (1)."

    own = await worker_merge.empty_preview(db, actor.id, actor)
    assert own["refusal"] == "Власну картку не видаляють"


# -- the routes --------------------------------------------------------------


async def test_a_senior_is_refused_the_new_routes(client, make_worker, auth_cookie):
    """«ДЛ-2»: a director holds `merge_workers` since 06.12.2026; a senior never does."""
    senior = await make_worker("senior")
    a = await make_worker()
    b = await make_worker()
    headers = auth_cookie(senior)
    answers = [
        await client.get(f"{ADMIN}/workers/duplicates", headers=headers),
        await client.get(f"{ADMIN}/workers/removals", headers=headers),
        await client.post(
            f"{ADMIN}/workers/distinct-pairs", json={"a": a.id, "b": b.id}, headers=headers
        ),
        await client.delete(
            f"{ADMIN}/workers/distinct-pairs", params={"a": a.id, "b": b.id}, headers=headers
        ),
        await client.get(f"{ADMIN}/workers/{a.id}/remove-empty-preview", headers=headers),
    ]
    assert [r.status_code for r in answers] == [403] * 5


async def test_the_programmer_marks_reads_and_unmarks_through_the_routes(
    client, make_worker, auth_cookie
):
    programmer = await make_worker("programmer")
    a = await make_worker(full_name="Мельник Ярослава Петрівна")
    b = await make_worker(full_name="Мельник Ярослава")
    headers = auth_cookie(programmer)

    listed = await client.get(f"{ADMIN}/workers/duplicates", headers=headers)
    assert listed.status_code == 200, listed.text
    assert _mine(listed.json()["data"]["open"], a.id, b.id)

    marked = await client.post(
        f"{ADMIN}/workers/distinct-pairs", json={"a": b.id, "b": a.id}, headers=headers
    )
    assert marked.status_code == 200, marked.text
    data = (await client.get(f"{ADMIN}/workers/duplicates", headers=headers)).json()["data"]
    assert not _mine(data["open"], a.id, b.id)
    assert any({p["a"], p["b"]} == {a.id, b.id} for p in data["distinct"])

    same = await client.post(
        f"{ADMIN}/workers/distinct-pairs", json={"a": a.id, "b": a.id}, headers=headers
    )
    assert same.status_code in (400, 422) and "та сама картка" in same.text

    gone = await client.delete(
        f"{ADMIN}/workers/distinct-pairs", params={"a": a.id, "b": b.id}, headers=headers
    )
    assert gone.json()["data"] == {"removed": True}

    removals = await client.get(f"{ADMIN}/workers/removals", headers=headers)
    assert removals.status_code == 200
    preview = await client.get(f"{ADMIN}/workers/{a.id}/remove-empty-preview", headers=headers)
    assert preview.status_code == 200 and preview.json()["data"]["empty"] is True
