"""
«Готово» only after the testing scan («П-3», owner 19.09.2026, verified 26.09.2026).

A pack is ready when the tester, before the heat-shrink tunnel, has checked it
and scanned it as OK. The rule was already the code's when the owner asked for
it; these tests are the pin that keeps it so. Two halves: the stage machine
answers «ready» for exactly one input, and no writer in the service puts a
unit at «ready» by any other road.
"""

import ast
import inspect
import itertools

import pytest

import services.production_service as production
from core.errors import ConflictError

# Every stage `_next_stage` can be asked about. `discarded` never reaches it
# (`_assert_live` refuses it at the door), so it is not in the table.
STAGES = ("printed", "assembled", "welded", "soldered", "ready", "defect", "scrapped")
KINDS = ("assembly", "welding", "soldering", "testing")
VERDICTS = (None, "ok", "defect")


def _answer(current: str, kind: str, verdict: str | None) -> str | None:
    try:
        return production._next_stage(current, kind, verdict)  # type: ignore[arg-type]
    except (ConflictError, production._SamePassError):
        return None


@pytest.mark.parametrize(
    ("current", "kind", "verdict"), list(itertools.product(STAGES, KINDS, VERDICTS))
)
def test_ready_is_answered_only_to_an_ok_verdict_at_testing(current, kind, verdict):
    answer = _answer(current, kind, verdict)
    if answer == "ready":
        assert kind == "testing"
        assert verdict == "ok"
        assert current in ("soldered", "defect", "ready")


def test_a_soldered_pack_passed_at_testing_is_ready():
    # The one road, so the parametrised test above cannot pass by never
    # answering «ready» at all.
    assert _answer("soldered", "testing", "ok") == "ready"


def test_a_plain_scan_never_carries_a_verdict():
    # `record_scan` asks `_next_stage` without a verdict and refuses a testing
    # table before it does: a scan alone can never be the ok.
    source = inspect.getsource(production.record_scan)
    assert "TESTING_NEEDS_VERDICT" in source
    calls = [
        node
        for node in ast.walk(ast.parse(inspect.cleandoc("\n" + source)))
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_next_stage"
    ]
    assert calls
    # «ЗВ-0a» passes the route by name; a verdict is never passed, by position or name.
    assert all(
        len(call.args) == 2 and all(k.arg == "route" for k in call.keywords) for call in calls
    )


def test_no_writer_puts_a_unit_at_ready_by_a_literal():
    """Every `current_stage = …` in the service is `target` or a stage that is not ready."""
    tree = ast.parse(inspect.getsource(production))
    written: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Attribute) and target.attr == "current_stage":
                value = node.value
                if isinstance(value, ast.Constant):
                    written.append(value.value)
                else:
                    assert isinstance(value, ast.Name) and value.id == "target", ast.unparse(node)
                    written.append("target")
    assert "ready" not in written
    # The two `target` writers are the scan and the verdict; a third would need
    # this test to be read again.
    assert written.count("target") == 2
