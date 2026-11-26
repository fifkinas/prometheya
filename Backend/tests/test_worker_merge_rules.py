"""«ДЛ-1b» (P-159 D6): every foreign key to `workers.id` has a named merge rule.

A merge deletes the duplicate's row, so a key the merge does not know about
would cascade, null or refuse on its own — a person's pay or output gone with
nobody having decided it. These tests read the models' metadata: a key added
without a rule fails here, and so does a rule whose unique index is not the
table's real one.
"""

from database.models import Base
from services import worker_merge
from services.worker_merge import EMPTY_GOES, MERGE_RULES, PRIMARY_KEY, Kind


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
