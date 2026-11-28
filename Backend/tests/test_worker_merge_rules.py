"""«ДЛ-1b» (P-159 D6): every foreign key to `workers.id` has a named merge rule.

A merge deletes the duplicate's row, so a key the merge does not know about
would cascade, null or refuse on its own — a person's pay or output gone with
nobody having decided it. These tests read the models' metadata: a key added
without a rule fails here, and so does a rule whose unique index is not the
table's real one.
"""

from database.models import Base, Worker
from services import worker_merge
from services.worker_merge import (
    CARD_FATES,
    EMPTY_GOES,
    MERGE_RULES,
    PRIMARY_KEY,
    SIGN_IN_TABLES,
    Fate,
    Kind,
)


def _foreign_keys() -> set[str]:
    keys = set()
    for table in Base.metadata.sorted_tables:
        for fk in table.foreign_keys:
            if fk.column.table.name == "workers" and fk.column.name == "id":
                keys.add(f"{table.name}.{fk.parent.name}")
    return keys


def test_the_rules_name_exactly_the_foreign_keys_to_workers():
    keys = _foreign_keys()
    missing = sorted(keys - set(MERGE_RULES))
    stale = sorted(set(MERGE_RULES) - keys)
    assert not missing, f"a foreign key to workers.id without a merge rule: {missing}"
    assert not stale, f"a merge rule for a key that no longer exists: {stale}"


def test_every_rule_names_the_tables_real_unique_indexes_on_its_column():
    for key, rule in MERGE_RULES.items():
        table, column = worker_merge._split(key)
        for name in rule.uniques:
            assert worker_merge.unique_parts(table, name) is not None, (key, name)
        assert set(rule.uniques) == worker_merge.unique_names_on(table, column), (
            f"{key}: the rule's unique indexes {sorted(rule.uniques)} are not the table's "
            f"{sorted(worker_merge.unique_names_on(table, column))}"
        )


def test_a_conflict_rule_has_its_index_and_a_repoint_has_none():
    for key, rule in MERGE_RULES.items():
        if rule.kind in (Kind.MARKS, Kind.MOVE_KEEP_KEPT, Kind.REFUSE_ON_CONFLICT, Kind.PAIRS):
            assert rule.uniques, f"{key}: a {rule.kind} rule must name its unique index"
        if rule.kind == Kind.REPOINT:
            assert not rule.uniques, f"{key}: REPOINT over a unique index would collide"
        if rule.kind == Kind.REFUSE_ON_CONFLICT:
            assert rule.refusal.strip(), f"{key}: the blocker sentence is missing"


def test_the_kinds_are_d6s_and_amendment_1s():
    assert {k.value for k in Kind} == {
        "REPOINT",
        "MARKS",
        "MOVE_KEEP_KEPT",
        "FILL_GAP",
        "REFUSE_ON_CONFLICT",
        "DROP",
        "OFFBOARDINGS",
        # P-159 amendment 1 (25.11.2026): A4, A8, A5.
        "SET_ASIDE",
        "DERIVED",
        "PAIRS",
    }
    assert MERGE_RULES["attendances.worker_id"].kind == Kind.MARKS
    assert MERGE_RULES["offboardings.worker_id"].kind == Kind.OFFBOARDINGS
    assert MERGE_RULES["attendance_resets.worker_id"].kind == Kind.SET_ASIDE
    assert MERGE_RULES["presence_days.worker_id"].kind == Kind.DERIVED
    for column in ("worker_a_id", "worker_b_id"):
        assert MERGE_RULES[f"worker_distinct_pairs.{column}"].kind == Kind.PAIRS
    assert MERGE_RULES["trainee_promotions.worker_id"].open_to_trainee_only
    assert PRIMARY_KEY in MERGE_RULES["worker_photos.worker_id"].uniques


def test_the_order_runs_every_rule_once_and_the_empty_card_list_is_known():
    assert sorted(worker_merge.APPLY_ORDER) == sorted(MERGE_RULES)
    assert set(MERGE_RULES) >= EMPTY_GOES
    assert worker_merge.EMPTY_MARKS not in EMPTY_GOES
    assert worker_merge.EMPTY_DOOR not in EMPTY_GOES
    for key in EMPTY_GOES:
        assert MERGE_RULES[key].label, key


# -- «В-131» (P-159 amendment 2, E7): every column of a card has a fate ------


def test_every_column_of_workers_has_a_named_fate_in_a_merge():
    columns = {c.name for c in Worker.__table__.columns}
    missing = sorted(columns - set(CARD_FATES))
    stale = sorted(set(CARD_FATES) - columns)
    assert not missing, f"a column of workers without a merge fate: {missing}"
    assert not stale, f"a merge fate for a column that no longer exists: {stale}"


def test_a_secret_never_fills_a_gap_and_never_reaches_a_tombstone():
    secrets = {name for name, fate in CARD_FATES.items() if fate == Fate.SECRET}
    gaps = {name for name, _label in worker_merge._GAP_FIELDS}
    assert gaps == {name for name, fate in CARD_FATES.items() if fate == Fate.GAP}
    assert not secrets & gaps
    assert not secrets & set(worker_merge._CARD_FIELDS)
    # A future credential column wrongly marked KEPT would reach the tombstone.
    marked = [
        name
        for name in worker_merge._CARD_FIELDS
        if any(marker in name for marker in worker_merge._SECRET_MARKERS)
    ]
    assert not marked, f"a tombstone field that looks like a secret: {marked}"
    for name in ("password_hash", "pin_code", "tg_chat_id", "station_pin_hash"):
        assert CARD_FATES[name] == Fate.SECRET, name

    # A card with every text SECRET filled: the tombstone's record of it
    # holds none of them, by name or by value.
    planted = "f" * 64
    texts = {
        c.name for c in Worker.__table__.columns if c.name in secrets and c.type.python_type is str
    }
    card = Worker(id=1, full_name="Тест Фатум", unique_code="T0", **dict.fromkeys(texts, planted))
    record = worker_merge._removed_card_record(card)
    assert not secrets & set(record)
    assert planted not in str(record)


def test_the_four_sign_in_tables_end_with_the_card():
    for key in SIGN_IN_TABLES:
        assert MERGE_RULES[key].kind == Kind.DROP, key
    kinds = [r.kind for r in MERGE_RULES.values()]
    assert kinds.count(Kind.FILL_GAP) == 5
    assert kinds.count(Kind.DROP) == 4


def test_an_e_mail_that_fills_a_gap_is_announced_as_a_door():
    """E2: the floor login matches e-mail as well as phone, so both say what they open."""
    removed = Worker(id=2, unique_code="0533", phone=None, email="ostap@example.com")
    kept = Worker(id=1, unique_code="0417", phone=None, email=None)
    assert worker_merge._gain_lines(removed, kept) == [
        "Пошта ostap@example.com перейде на картку № 0417: з цією адресою людина входитиме "
        "з телефона. Перевірте, що це її адреса."
    ]
    kept.email = "own@example.com"
    assert worker_merge._gain_lines(removed, kept) == []
