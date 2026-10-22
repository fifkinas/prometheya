"""The Σ gate itself (`scripts/check_stock_totals.py`, «Ж-4a»).

The gate is plain SQL so it runs with nothing from the application. These pin
that its SQL finds what the writer's own reading finds, that a broken transfer
is named, that the verdict fails on either, and that CI really runs it.
"""

import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from stock_helpers import default_warehouse_id, shelve

from database.models import Material, MaterialTransaction
from services import warehouse_ledger

pytestmark = pytest.mark.db

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_stock_totals.py"
CI = ROOT / "scripts" / "ci" / "backend.sh"


def _gate():
    spec = importlib.util.spec_from_file_location("check_stock_totals", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_the_gate_names_a_drifted_total_as_the_writer_does(db):
    gate = _gate()
    drifted = Material(name=f"Дрейф {uuid.uuid4().hex[:6]}", unit="м", current_stock=Decimal(5))
    db.add(drifted)
    await db.flush()

    found = {row[0] for row in (await db.execute(text(gate.MISMATCH_SQL))).all()}
    assert drifted.id in found
    assert drifted.id in {m for m, *_ in await warehouse_ledger.totals_mismatch(db)}

    await shelve(db, drifted)
    found = {row[0] for row in (await db.execute(text(gate.MISMATCH_SQL))).all()}
    assert drifted.id not in found


async def test_the_gate_names_a_transfer_with_one_leg(db):
    gate = _gate()
    material = Material(name=f"Нога {uuid.uuid4().hex[:6]}", unit="м", current_stock=Decimal(0))
    db.add(material)
    await db.flush()
    group = uuid.uuid4()
    db.add(
        MaterialTransaction(
            material_id=material.id,
            warehouse_id=await default_warehouse_id(db),
            amount=Decimal("-3"),
            tx_type="TRANSFER",
            transfer_group=group,
            actor_name="Тест",
        )
    )
    await db.flush()

    found = {row[0] for row in (await db.execute(text(gate.TRANSFER_SQL))).all()}
    assert str(group) in found


def test_the_verdict_fails_on_either_and_passes_on_neither():
    gate = _gate()

    clean, _ = gate.verdict([], [])
    drift, drift_lines = gate.verdict([(1, "Мідь", Decimal(5), Decimal(4))], [])
    leg, leg_lines = gate.verdict([], [("abc", 1, Decimal(-3))])

    assert (clean, drift, leg) == (0, 1, 1)
    assert "total 5 but the shelves hold 4" in drift_lines[1]
    assert "1 leg(s)" in leg_lines[1]


def test_ci_runs_the_gate():
    assert "python scripts/check_stock_totals.py" in CI.read_text(encoding="utf-8")
