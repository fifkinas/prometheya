"""The model worker («Р-25»): the seven passes, the outcomes, and the housekeeping.

The real `gltf-transform` never runs here. `MODEL_PASS_BIN` points at a Python
stub written into the test's own folder: it records the argv it was given and
copies its input to its output — the one property of every one of the seven
passes the worker relies on — and on request dies the ways the real tool dies
on the plant (killed by the cgroup, past its time, refusing with a line on
stderr, finishing without a file). `prepare_model` is real, so the stored
result is the instant door's result byte for byte.

The worker opens its own sessions; here both its module and `model_jobs` are
handed the test's session, so every write lands in the transaction the test
rolls back. The spool is a temporary folder for the same reason.
"""

import asyncio
import contextlib
import gzip
import json
import os
import shlex
import struct
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import delete

from core.errors import DomainError
from core.glb import read_glb
from core.model_passes import CLI_VERSION, PASSES, STEP_LABELS_UK
from core.redis_client import redis_client
from database.models import BatteryCell, BatteryConfig, CatalogMediaJob, PartRule
from services import catalog_media_service as media
from services import model_jobs, model_worker, telegram_service

pytestmark = pytest.mark.db

# The names the battery classifier knows, as test_catalog_media.py takes them:
# cells and strip from the owner's export, the holder by its family word
# (`Difference` says nothing by itself since «Р-25h»).
CELL_NAME = "Cell_21700 _Sams_50S"
HOLDER_NAME = "Holder"
STRIP_NAME = "kvadrat_1"

STUB = """\
import json, os, shutil, signal, sys, time

command, source, target, *rest = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps([command, source, target, *rest]) + "\\n")

if command == os.environ.get("STUB_AT"):
    mode = os.environ.get("STUB_MODE")
    if mode == "kill":
        os.kill(os.getpid(), signal.SIGKILL)
    if mode == "sleep":
        time.sleep(30)
    if mode == "fail":
        sys.stderr.write("warning: texture 2 is large\\nerror: texture 3 is broken\\n")
        sys.exit(3)
    if mode == "silent":
        sys.exit(0)
    if mode == "garbage":
        with open(target, "wb") as out:
            out.write(b"not a glb at all")
        sys.exit(0)

# The n-th `simplify` writes the n-th file of STUB_SIMPLIFIED: the test decides
# how many triangles each attempt leaves.
if command == "simplify" and os.environ.get("STUB_SIMPLIFIED"):
    results = json.loads(os.environ["STUB_SIMPLIFIED"])
    with open(os.environ["STUB_LOG"], encoding="utf-8") as log:
        done = sum(1 for line in log if json.loads(line)[0] == "simplify")
    shutil.copyfile(results[min(done, len(results)) - 1], target)
    sys.exit(0)

shutil.copyfile(source, target)
"""


# --- a model the validator accepts -------------------------------------------------


def _padded(payload: bytes, filler: bytes) -> bytes:
    return payload + filler * ((4 - len(payload) % 4) % 4)


def make_glb(gltf: dict) -> bytes:
    body = _padded(json.dumps(gltf, ensure_ascii=False).encode("utf-8"), b" ")
    chunks = struct.pack("<II", len(body), 0x4E4F534A) + body
    return struct.pack("<III", 0x46546C67, 2, 12 + len(chunks)) + chunks


def a_model(*names: str, triangles: int = 4) -> bytes:
    """One named CAD part per name, each a `Geom3D` mesh node under its group.

    The triangle count lives in the accessor's `count` alone — the JSON is all
    the counter reads — so a «heavy» model here is a few hundred bytes.
    """
    nodes: list[dict] = []
    meshes: list[dict] = []
    accessors: list[dict] = []
    roots: list[int] = []
    for name in names:
        accessors.append(
            {
                "componentType": 5126,
                "count": 3 * triangles,
                "type": "VEC3",
                "min": [-0.1, -0.1, -0.1],
                "max": [0.1, 0.1, 0.1],
            }
        )
        meshes.append({"primitives": [{"attributes": {"POSITION": len(accessors) - 1}, "mode": 4}]})
        nodes.append({"name": "Geom3D", "mesh": len(meshes) - 1})
        nodes.append({"name": name, "children": [len(nodes) - 1]})
        roots.append(len(nodes) - 1)
    return make_glb(
        {
            "asset": {"version": "2.0"},
            "scenes": [{"nodes": roots}],
            "scene": 0,
            "nodes": nodes,
            "meshes": meshes,
            "accessors": accessors,
        }
    )


A_CONNECTOR = a_model("Whatever the CAD called it")
A_PACK = a_model(CELL_NAME, STRIP_NAME, HOLDER_NAME)


# --- fixtures ------------------------------------------------------------------------


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def spool(tmp_path, monkeypatch):
    directory = tmp_path / "spool"
    directory.mkdir()
    monkeypatch.setattr(model_jobs, "SPOOL_DIR", directory)
    return directory


@pytest.fixture
def worker_db(db, monkeypatch):
    """The worker's own sessions are the test's session."""
    monkeypatch.setattr(model_worker, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(model_jobs, "AsyncSessionLocal", lambda: _Handle(db))
    return db


class Stub:
    def __init__(self, log_path):
        self.log_path = log_path

    def calls(self) -> list[list[str]]:
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text("utf-8").splitlines()]


@pytest.fixture
def stub(tmp_path, monkeypatch):
    script = tmp_path / "gltf_stub.py"
    script.write_text(STUB, encoding="utf-8")
    log_path = tmp_path / "argv.log"
    monkeypatch.setenv(
        model_worker.CLI_BIN_ENV, f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"
    )
    monkeypatch.setenv("STUB_LOG", str(log_path))
    monkeypatch.delenv("STUB_MODE", raising=False)
    monkeypatch.delenv("STUB_AT", raising=False)
    monkeypatch.delenv("STUB_SIMPLIFIED", raising=False)
    return Stub(log_path)


def make_it(monkeypatch, mode: str, at: str) -> None:
    monkeypatch.setenv("STUB_MODE", mode)
    monkeypatch.setenv("STUB_AT", at)


@pytest.fixture
def told(monkeypatch):
    """Every Telegram word the worker sends, as (chats, text)."""
    sent: list[tuple[set, str]] = []

    async def capture(chat_ids, text, document=None):
        sent.append((set(chat_ids), text))

    monkeypatch.setattr(telegram_service, "notify_chats", capture)
    return sent


@pytest_asyncio.fixture
async def a_cell(db) -> BatteryCell:
    row = BatteryCell(code=f"T{uuid.uuid4().hex[:6].upper()}", form_factor="21700")
    db.add(row)
    await db.flush()
    return row


@pytest_asyncio.fixture
async def uploader(make_worker):
    return await make_worker("worker", tg_chat_id="555000111", full_name="Тест Завантажувач")


async def a_job(
    db,
    *,
    cell: BatteryCell | None = None,
    battery: BatteryConfig | None = None,
    uploader=None,
    raw: bytes = A_CONNECTOR,
    status: str = "queued",
    attempts: int = 0,
    triangles: int = 4,
) -> CatalogMediaJob:
    job = CatalogMediaJob(
        cell_id=cell.id if cell is not None else None,
        battery_id=battery.id if battery is not None else None,
        status=status,
        size_in=len(raw),
        original_name="pack.glb",
        uploaded_by_id=uploader.id if uploader is not None else None,
        uploaded_by_name=uploader.full_name if uploader is not None else "Тест",
        attempts=attempts,
        started_at=datetime.now(UTC) if status == "processing" else None,
        report={"precheck": {"triangles": triangles, "mesh_nodes": 1}},
    )
    db.add(job)
    await db.flush()
    model_jobs.input_path(job.id).write_bytes(raw)
    return job


async def claimed(job: CatalogMediaJob) -> model_worker.Claimed:
    """Claim `job` the worker's way; it must be the one the queue hands out."""
    taken = await model_worker.claim_next()
    assert taken is not None and taken.id == job.id
    return taken


async def reread(db, job: CatalogMediaJob) -> CatalogMediaJob:
    await db.refresh(job)
    return job


# --- the claim -----------------------------------------------------------------------


async def test_the_claim_takes_the_queued_job_and_counts_the_attempt(worker_db, spool, a_cell):
    job = await a_job(worker_db, cell=a_cell)

    taken = await model_worker.claim_next()

    assert taken is not None
    assert (taken.id, taken.owner_kind, taken.owner_id, taken.attempts) == (
        job.id,
        "cell",
        a_cell.id,
        1,
    )
    assert taken.report["precheck"] == {"triangles": 4, "mesh_nodes": 1}
    job = await reread(worker_db, job)
    assert job.status == "processing" and job.started_at is not None
    assert await model_worker.claim_next() is None


async def test_an_empty_queue_is_no_work(worker_db, spool):
    assert await model_worker.run_one() is False


# --- the passes ------------------------------------------------------------------------


async def test_the_seven_passes_run_in_order_with_the_pinned_arguments(
    worker_db, spool, stub, told, a_cell
):
    job = await a_job(worker_db, cell=a_cell)

    assert await model_worker.process(await claimed(job)) == "ready"

    calls = stub.calls()
    assert [(c[0], tuple(c[3:])) for c in calls] == list(PASSES)
    sources = [c[1] for c in calls]
    targets = [c[2] for c in calls]
    assert sources[0] == str(model_jobs.input_path(job.id))
    assert sources[1:] == targets[:-1]
    assert targets == [str(model_jobs.step_path(job.id, n)) for n in range(1, len(PASSES) + 1)]


async def test_the_panel_reads_the_step_that_is_running(
    worker_db, spool, stub, told, a_cell, monkeypatch
):
    seen: list[dict | None] = []
    original = model_worker._write_report

    async def watching(job_id, report):
        seen.append(dict(report["progress"]) if "progress" in report else None)
        await original(job_id, report)

    monkeypatch.setattr(model_worker, "_write_report", watching)
    job = await a_job(worker_db, cell=a_cell)

    await model_worker.process(await claimed(job))

    assert seen[:-1] == [
        {"step": n, "of": len(PASSES), "name": command, "label": STEP_LABELS_UK[command]}
        for n, (command, _) in enumerate(PASSES, start=1)
    ]
    # The last write is the finished chain: no step is running any more.
    assert seen[-1] is None


# --- the conditional `simplify` («Р-25d») ---------------------------------------------

THE_OWNERS_EXPORT = 851_183


def simplified_to(monkeypatch, tmp_path, *triangle_counts: int) -> None:
    """The stub's n-th `simplify` leaves `triangle_counts[n]` triangles."""
    paths = []
    for n, count in enumerate(triangle_counts):
        path = tmp_path / f"simplified_{n}.glb"
        path.write_bytes(a_model("Whatever the CAD called it", triangles=count))
        paths.append(str(path))
    monkeypatch.setenv("STUB_SIMPLIFIED", json.dumps(paths))


def argv_of(calls: list[list[str]]) -> list[tuple[str, tuple[str, ...]]]:
    return [(c[0], tuple(c[3:])) for c in calls]


async def test_a_heavy_export_is_simplified_after_weld(
    worker_db, spool, stub, told, a_cell, monkeypatch, tmp_path
):
    simplified_to(monkeypatch, tmp_path, 400_000)
    heavy = a_model("Whatever the CAD called it", triangles=THE_OWNERS_EXPORT)
    job = await a_job(worker_db, cell=a_cell, raw=heavy, triangles=THE_OWNERS_EXPORT)

    assert await model_worker.process(await claimed(job)) == "ready"

    calls = stub.calls()
    assert argv_of(calls) == [
        ("metalrough", ()),
        ("dedup", ()),
        ("prune", ()),
        ("weld", ()),
        ("simplify", ("--ratio", "0.529", "--error", "0.001")),
        ("resize", ("--width", "512", "--height", "512")),
        ("webp", ("--quality", "80")),
        ("quantize", ()),
    ]
    targets = [c[2] for c in calls]
    assert targets == [str(model_jobs.step_path(job.id, n)) for n in range(1, 9)]
    job = await reread(worker_db, job)
    assert job.report["triangles"] == 400_000
    assert [step["name"] for step in job.report["steps"]][4] == "simplify"


async def test_the_panel_names_the_simplify_step(
    worker_db, spool, stub, told, a_cell, monkeypatch, tmp_path
):
    simplified_to(monkeypatch, tmp_path, 400_000)
    seen: list[dict] = []
    original = model_worker._write_report

    async def watching(job_id, report):
        if "progress" in report:
            seen.append(dict(report["progress"]))
        await original(job_id, report)

    monkeypatch.setattr(model_worker, "_write_report", watching)
    heavy = a_model("Whatever the CAD called it", triangles=THE_OWNERS_EXPORT)
    job = await a_job(worker_db, cell=a_cell, raw=heavy, triangles=THE_OWNERS_EXPORT)

    await model_worker.process(await claimed(job))

    assert seen[4] == {"step": 5, "of": 8, "name": "simplify", "label": "спрощення"}


async def test_a_result_still_over_the_ceiling_gets_one_stronger_attempt(
    worker_db, spool, stub, told, a_cell, monkeypatch, tmp_path
):
    simplified_to(monkeypatch, tmp_path, 600_000, 380_000)
    heavy = a_model("Whatever the CAD called it", triangles=THE_OWNERS_EXPORT)
    job = await a_job(worker_db, cell=a_cell, raw=heavy, triangles=THE_OWNERS_EXPORT)

    assert await model_worker.process(await claimed(job)) == "ready"

    calls = stub.calls()
    simplify = [args for command, args in argv_of(calls) if command == "simplify"]
    assert simplify == [
        ("--ratio", "0.529", "--error", "0.001"),
        ("--ratio", "0.423", "--error", "0.01"),
    ]
    # The retry runs from the input again, not from the first chain's result.
    assert [c[1] for c in calls].count(str(model_jobs.input_path(job.id))) == 2
    job = await reread(worker_db, job)
    assert job.report["triangles"] == 380_000
    assert [step.get("attempt", 1) for step in job.report["steps"]] == [1] * 8 + [2] * 8
    assert model_jobs.job_files(job.id) == []


async def test_two_attempts_over_the_ceiling_fail_with_the_cad_sentence(
    worker_db, spool, stub, told, a_cell, monkeypatch, tmp_path
):
    simplified_to(monkeypatch, tmp_path, 600_000, 520_000)
    heavy = a_model("Whatever the CAD called it", triangles=THE_OWNERS_EXPORT)
    job = await a_job(worker_db, cell=a_cell, raw=heavy, triangles=THE_OWNERS_EXPORT)

    assert await model_worker.process(await claimed(job)) == "failed"

    assert await failed_with(worker_db, job) == (
        "Сервер спростив модель до 520 000 трикутників, але стеля 500 000 - спростіть деталі в CAD"
    )
    assert len([c for c in stub.calls() if c[0] == "simplify"]) == 2
    # The input stays for the argument, as for every failure.
    assert model_jobs.job_files(job.id) == [model_jobs.input_path(job.id)]


async def test_a_light_export_never_meets_simplify(worker_db, spool, stub, told, a_cell):
    job = await a_job(worker_db, cell=a_cell, triangles=media.MAX_TRIANGLES)

    assert await model_worker.process(await claimed(job)) == "ready"

    assert "simplify" not in [c[0] for c in stub.calls()]


async def test_ready_keeps_the_result_and_the_report_and_drops_the_spool(
    worker_db, spool, stub, told, a_cell
):
    job = await a_job(worker_db, cell=a_cell)

    await model_worker.process(await claimed(job))

    job = await reread(worker_db, job)
    expected = media.prepare_model(
        A_CONNECTOR, owner_kind="cell", limit=media.MAX_STORED_MODEL_BYTES
    )
    assert job.status == "ready" and job.finished_at is not None
    assert (job.sha256, job.byte_size, job.content) == (
        expected.sha256,
        expected.byte_size,
        expected.content,
    )
    assert job.layers is None  # a connector has no layers
    report = job.report
    assert [step["name"] for step in report["steps"]] == [command for command, _ in PASSES]
    assert report["size_in"] == len(A_CONNECTOR)
    assert report["size_out"] == expected.byte_size
    assert report["tool"] == f"gltf-transform {CLI_VERSION}"
    assert report["precheck"] == {"triangles": 4, "mesh_nodes": 1}
    assert "progress" not in report and "refusal" not in report
    assert model_jobs.job_files(job.id) == []


async def test_a_battery_keeps_its_layers_wrapped_for_the_column(worker_db, spool, stub, told):
    battery = BatteryConfig(name=f"PRO-6S3P-21700-50S-{uuid.uuid4().hex[:4].upper()}")
    worker_db.add(battery)
    await worker_db.flush()
    job = await a_job(worker_db, battery=battery, raw=A_PACK)

    assert await model_worker.process(await claimed(job)) == "ready"

    job = await reread(worker_db, job)
    expected = media.prepare_model(A_PACK, owner_kind="battery", limit=media.MAX_STORED_MODEL_BYTES)
    assert expected.layers
    assert job.layers == {"layers": expected.layers}
    assert job.frame_box == expected.frame_box


async def test_the_worker_stamps_with_the_names_live_at_that_moment(worker_db, spool, stub, told):
    """«Р-25g-a»: a plant rule live when the job runs is in the result's extras."""
    battery = BatteryConfig(name=f"PRO-6S3P-21700-50S-{uuid.uuid4().hex[:4].upper()}")
    worker_db.add(battery)
    worker_db.add(
        PartRule(
            scope="plant",
            match_kind="name",
            match_key=HOLDER_NAME.lower(),
            name_uk="Пластини тримача",
            state="live",
            created_by_name="Тест",
        )
    )
    await worker_db.flush()
    job = await a_job(worker_db, battery=battery, raw=A_PACK)

    assert await model_worker.process(await claimed(job)) == "ready"

    job = await reread(worker_db, job)
    plain = media.prepare_model(A_PACK, owner_kind="battery", limit=media.MAX_STORED_MODEL_BYTES)
    assert job.sha256 != plain.sha256
    gltf = read_glb(gzip.decompress(job.content)).gltf
    names = {
        node["extras"]["name_uk"]
        for node in gltf["nodes"]
        if node.get("extras", {}).get("layer") == "holder"
    }
    assert names == {"Пластини тримача"}


# --- the refusals ---------------------------------------------------------------------


async def failed_with(db, job: CatalogMediaJob) -> str:
    job = await reread(db, job)
    assert job.status == "failed" and job.finished_at is not None
    assert job.content is None and job.sha256 is None
    assert "progress" not in job.report
    return job.report["refusal"]


async def test_a_pass_killed_by_the_cgroup_names_the_memory(
    worker_db, spool, stub, told, a_cell, monkeypatch
):
    make_it(monkeypatch, "kill", "webp")
    job = await a_job(worker_db, cell=a_cell)

    assert await model_worker.process(await claimed(job)) == "failed"

    assert await failed_with(worker_db, job) == model_worker.memory_refusal(
        "WebP", model_worker._memory_limit_gb()
    )
    # The chain stopped where the kill happened.
    assert [c[0] for c in stub.calls()][-1] == "webp"


async def test_a_pass_past_its_time_is_stopped_and_named(
    worker_db, spool, stub, told, a_cell, monkeypatch
):
    monkeypatch.setattr(model_worker, "PASS_TIMEOUT_SECONDS", 1)
    make_it(monkeypatch, "sleep", "dedup")
    job = await a_job(worker_db, cell=a_cell)

    started = time.monotonic()
    assert await model_worker.process(await claimed(job)) == "failed"

    assert time.monotonic() - started < 15  # killed, not waited out
    assert await failed_with(worker_db, job) == model_worker.timeout_refusal("дублікати", 1)


async def test_a_tool_refusal_quotes_its_last_stderr_line(
    worker_db, spool, stub, told, a_cell, monkeypatch
):
    make_it(monkeypatch, "fail", "prune")
    job = await a_job(worker_db, cell=a_cell)

    await model_worker.process(await claimed(job))

    assert await failed_with(worker_db, job) == (
        "Інструмент стиснення відмовив на кроці «зайве»: error: texture 3 is broken"
    )


async def test_a_pass_that_leaves_no_file_is_a_refusal(
    worker_db, spool, stub, told, a_cell, monkeypatch
):
    make_it(monkeypatch, "silent", "weld")
    job = await a_job(worker_db, cell=a_cell)

    await model_worker.process(await claimed(job))

    assert await failed_with(worker_db, job) == (
        "Інструмент стиснення відмовив на кроці «вершини»: файл результату не з'явився"
    )


async def test_the_validator_speaks_for_a_bad_result(
    worker_db, spool, stub, told, a_cell, monkeypatch
):
    make_it(monkeypatch, "garbage", "quantize")
    job = await a_job(worker_db, cell=a_cell)
    with pytest.raises(DomainError) as refused:
        media.prepare_model(
            b"not a glb at all", owner_kind="cell", limit=media.MAX_STORED_MODEL_BYTES
        )

    await model_worker.process(await claimed(job))

    assert await failed_with(worker_db, job) == refused.value.detail


async def test_a_result_past_the_stored_cap_is_refused_unread(
    worker_db, spool, stub, told, a_cell, monkeypatch
):
    monkeypatch.setattr(media, "MAX_STORED_MODEL_BYTES", 10)
    job = await a_job(worker_db, cell=a_cell)

    await model_worker.process(await claimed(job))

    assert (await failed_with(worker_db, job)).startswith("Після стиснення")


async def test_a_failure_keeps_only_the_input_for_a_day(
    worker_db, spool, stub, told, a_cell, monkeypatch
):
    make_it(monkeypatch, "fail", "resize")
    job = await a_job(worker_db, cell=a_cell)
    source = model_jobs.input_path(job.id)
    a_day_ago = time.time() - 86_400
    os.utime(source, (a_day_ago, a_day_ago))

    await model_worker.process(await claimed(job))

    assert model_jobs.job_files(job.id) == [source]
    # The clock restarts at the failure, or the sweep would take it at once.
    assert source.stat().st_mtime > a_day_ago + 3600


# --- the word to the uploader ------------------------------------------------------------


async def test_ready_tells_the_uploader_once(worker_db, spool, stub, told, a_cell, uploader):
    job = await a_job(worker_db, cell=a_cell, uploader=uploader)

    await model_worker.process(await claimed(job))

    assert len(told) == 1
    chats, text = told[0]
    assert chats == {"555000111"}
    assert text.startswith(f"Модель «pack.glb» для «{a_cell.code}» оброблено: ")
    assert text.endswith("Перегляньте й підтвердьте: Батареї → комірка → Медіа.")


async def test_failed_tells_the_uploader_once_with_the_sentence(
    worker_db, spool, stub, told, a_cell, uploader, monkeypatch
):
    make_it(monkeypatch, "fail", "metalrough")
    job = await a_job(worker_db, cell=a_cell, uploader=uploader)

    await model_worker.process(await claimed(job))

    assert [text for _, text in told] == [
        f"Модель «pack.glb» для «{a_cell.code}» не вдалося обробити: "
        "Інструмент стиснення відмовив на кроці «матеріали»: error: texture 3 is broken"
    ]


async def test_nobody_is_told_without_a_chat(worker_db, spool, stub, told, a_cell, make_worker):
    silent = await make_worker("worker", tg_chat_id=None)
    job = await a_job(worker_db, cell=a_cell, uploader=silent)

    assert await model_worker.process(await claimed(job)) == "ready"

    assert told == []


@pytest.fixture
def delivered(monkeypatch):
    """What reaches the stubbed `send_message` through the real `notify_chats`: (chat, text, keyboard)."""
    sent: list[tuple[str, str, dict | None]] = []

    async def record(chat_id, text, **kwargs):
        sent.append((chat_id, text, kwargs.get("reply_markup")))
        return True

    monkeypatch.setattr(telegram_service, "send_message", record)
    return sent


TUNING_WORDS = (
    "Назвіть деталі й підтвердьте: "
    "Панель › Каталог › Батареї → картка виробу → «Налаштувати модель»."
)


async def a_battery_job(db, uploader) -> CatalogMediaJob:
    battery = BatteryConfig(name=f"PRO-6S3P-21700-50S-{uuid.uuid4().hex[:4].upper()}")
    db.add(battery)
    await db.flush()
    return await a_job(db, battery=battery, uploader=uploader, raw=A_PACK)


async def test_a_battery_is_sent_to_the_tuning_screen_by_a_button(
    worker_db, spool, stub, uploader, delivered, monkeypatch
):
    """«Р-25g-b»: the message ends on the screen where the parts are named and confirmed."""
    monkeypatch.setattr(telegram_service, "FRONTEND_URL", "https://erp.example.com")
    job = await a_battery_job(worker_db, uploader)

    assert await model_worker.process(await claimed(job)) == "ready"

    [(chat, text, keyboard)] = delivered
    assert chat == "555000111"
    assert text.endswith(TUNING_WORDS)
    assert keyboard == {
        "inline_keyboard": [
            [
                {
                    "text": "Налаштувати модель",
                    "url": f"https://erp.example.com/panel/catalog/batteries?model={job.battery_id}",
                }
            ]
        ]
    }


async def test_a_battery_on_a_private_address_gets_the_words_and_no_button(
    worker_db, spool, stub, uploader, delivered, monkeypatch
):
    """A LAN address in a button makes Telegram refuse the whole message."""
    monkeypatch.setattr(telegram_service, "FRONTEND_URL", "http://192.168.0.109:3000")
    job = await a_battery_job(worker_db, uploader)

    assert await model_worker.process(await claimed(job)) == "ready"

    [(_chat, text, keyboard)] = delivered
    assert text.endswith(TUNING_WORDS)
    assert keyboard is None


async def test_a_cell_keeps_its_sentence_and_no_button(
    worker_db, spool, stub, a_cell, uploader, delivered, monkeypatch
):
    monkeypatch.setattr(telegram_service, "FRONTEND_URL", "https://erp.example.com")
    job = await a_job(worker_db, cell=a_cell, uploader=uploader)

    assert await model_worker.process(await claimed(job)) == "ready"

    [(_chat, text, keyboard)] = delivered
    assert text.endswith("Перегляньте й підтвердьте: Батареї → комірка → Медіа.")
    assert keyboard is None


# --- a job that went away -------------------------------------------------------------------


async def test_a_job_deleted_mid_flight_is_dropped_with_its_files(
    worker_db, spool, stub, told, a_cell, uploader, monkeypatch
):
    job = await a_job(worker_db, cell=a_cell, uploader=uploader)
    job_id = job.id
    original = model_worker._run_pass
    passes = 0

    async def deleting_after_the_third(argv, timeout):
        nonlocal passes
        result = await original(argv, timeout)
        passes += 1
        if passes == 3:
            await worker_db.execute(delete(CatalogMediaJob).where(CatalogMediaJob.id == job_id))
        return result

    monkeypatch.setattr(model_worker, "_run_pass", deleting_after_the_third)

    assert await model_worker.process(await claimed(job)) == "gone"

    # The remaining passes never ran, nothing was written back, nobody was told.
    assert len(stub.calls()) == 3
    assert model_jobs.job_files(job_id) == []
    assert told == []


# --- orphans -------------------------------------------------------------------------------


async def test_an_orphan_goes_back_to_the_queue(worker_db, spool, told, a_cell, uploader):
    job = await a_job(worker_db, cell=a_cell, uploader=uploader, status="processing", attempts=1)

    assert await model_worker.requeue_orphans() == 1

    job = await reread(worker_db, job)
    assert (job.status, job.started_at, job.attempts) == ("queued", None, 1)
    assert told == []


async def test_an_orphan_at_the_cap_is_failed_and_the_uploader_told(
    worker_db, spool, told, a_cell, uploader
):
    job = await a_job(
        worker_db,
        cell=a_cell,
        uploader=uploader,
        status="processing",
        attempts=model_worker.MAX_ATTEMPTS,
    )

    await model_worker.requeue_orphans()

    assert await failed_with(worker_db, job) == model_worker.TWICE_INTERRUPTED
    assert model_jobs.job_files(job.id) == [model_jobs.input_path(job.id)]
    assert [text for _, text in told] == [
        f"Модель «pack.glb» для «{a_cell.code}» не вдалося обробити: "
        f"{model_worker.TWICE_INTERRUPTED}"
    ]


# --- the sweep -------------------------------------------------------------------------------


async def test_the_sweep_takes_old_files_no_living_job_names(worker_db, spool, a_cell):
    living = await a_job(worker_db, cell=a_cell)
    stale = time.time() - (model_worker.FAILED_SPOOL_KEEP_HOURS + 1) * 3600

    old_orphan = spool / "999999.in.glb"
    fresh_orphan = spool / "999998.in.glb"
    old_part = spool / "upload-0123abcd.part"
    for path in (old_orphan, fresh_orphan, old_part):
        path.write_bytes(b"x")
    for path in (old_orphan, old_part, model_jobs.input_path(living.id)):
        os.utime(path, (stale, stale))

    assert await model_worker.sweep_spool() == 2

    assert sorted(p.name for p in spool.iterdir()) == sorted(
        [fresh_orphan.name, model_jobs.input_path(living.id).name]
    )


async def test_the_sweep_counts_from_now(worker_db, spool):
    path = spool / "999997.in.glb"
    path.write_bytes(b"x")

    tomorrow = datetime.now(UTC) + timedelta(hours=model_worker.FAILED_SPOOL_KEEP_HOURS + 1)
    assert await model_worker.sweep_spool(now=tomorrow) == 1
    assert not path.exists()


# --- the loop -----------------------------------------------------------------------------------


class _Stop(BaseException):
    """Escapes the loop's `except Exception` so the test can end it."""


async def test_a_start_before_the_migration_is_retried_not_fatal(monkeypatch):
    """Compose starts the worker beside the backend, not after its migrations
    (docker-compose.yml), so the start-up pass may meet no jobs table."""
    calls = {"requeue": 0, "run_one": 0}

    async def requeue() -> int:
        calls["requeue"] += 1
        if calls["requeue"] == 1:
            raise RuntimeError('relation "catalog_media_jobs" does not exist')
        return 0

    async def sweep() -> int:
        return 0

    async def run_one() -> bool:
        calls["run_one"] += 1
        if calls["run_one"] == 2:
            raise _Stop
        return False

    async def idle() -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(model_worker, "init_sentry", lambda: None)
    monkeypatch.setattr(model_worker, "_beat_forever", idle)
    monkeypatch.setattr(model_worker, "requeue_orphans", requeue)
    monkeypatch.setattr(model_worker, "sweep_spool", sweep)
    monkeypatch.setattr(model_worker, "run_one", run_one)
    monkeypatch.setattr(model_worker, "POLL_SECONDS", 0)

    with pytest.raises(_Stop):
        await model_worker.run_forever()

    # The failed start-up pass ran again on the next tick before any job was taken.
    assert calls == {"requeue": 2, "run_one": 2}


# --- the heartbeat ----------------------------------------------------------------------------


@pytest_asyncio.fixture
async def live_redis():
    """The client pools per event loop; each test gets its own loop."""
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    yield
    with contextlib.suppress(Exception):
        await redis_client.delete(model_jobs.WORKER_ALIVE_KEY)
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


async def test_a_beat_marks_the_worker_alive_for_ninety_seconds(live_redis):
    await redis_client.delete(model_jobs.WORKER_ALIVE_KEY)
    assert await model_jobs.worker_alive() is False

    await model_worker.beat()

    assert await model_jobs.worker_alive() is True
    ttl = await redis_client.ttl(model_jobs.WORKER_ALIVE_KEY)
    assert 0 < ttl <= model_worker.HEARTBEAT_TTL_SECONDS
