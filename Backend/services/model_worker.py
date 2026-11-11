"""The model worker («Р-25»): the passes over a queued export, one job at a time.

A second process on the backend image, the bot's twin: `python -m
services.model_worker`, its own compose service with its own memory cap, so a
model's peak never shares the API's cgroup. It polls `catalog_media_jobs`,
claims the oldest `queued` row with `SKIP LOCKED`, runs the seven
`gltf-transform` passes of `core/model_passes.py` as subprocesses over the
spool file the upload wrote — eight when the door counted more triangles than
the viewer draws, `simplify` among them, and once more with a stronger
`simplify` if the result is still over («Р-25d») — then hands the result to the same
`prepare_model` the instant door uses — the same refusals, the same stamp, the
same gzip — and marks the row `ready` or `failed` with a sentence.

What it never does: write `catalog_media`. A ready model waits on the panel
for «Підтвердити» (`model_jobs.confirm`); the floor keeps the old one until
then.

Every final write is `WHERE id = ? AND status = 'processing'`. A job deleted or
replaced while its passes ran is therefore never resurrected: the UPDATE
touches no row, the output is discarded and its files are deleted. The same
guard on the progress write stops the remaining passes as soon as the row is
gone, rather than compressing for fifteen minutes into nothing.

A job whose worker died — a restart, a deploy, the cgroup killing Python
itself — is found `processing` at the next start (and every hour) and goes
back to the queue, until `MAX_ATTEMPTS`: a model that kills the loop cannot
kill it forever.
"""

from __future__ import annotations

import asyncio
import html
import os
import shlex
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from redis.exceptions import RedisError
from sqlalchemy import CursorResult, func, select, update

from core.errors import DomainError
from core.glb import GlbError, read_glb_json
from core.logger import logger
from core.model_passes import CLI_VERSION, PASSES, STEP_LABELS_UK, Pass, passes_for
from core.observability import init_sentry
from core.redis_client import redis_client
from database.config import AsyncSessionLocal
from database.models import CatalogMediaJob, Worker
from services import catalog_media_service as media
from services import catalog_tuning_service, model_jobs, telegram_service

# Five seconds between looks at an empty queue: the uploader is watching the
# panel, and an indexed «is anything queued» costs Postgres nothing.
POLL_SECONDS = 5

# The owner's export took ≈ 2 min for all seven passes on his PC (05.09.2026).
# Two plant cores instead of a desktop's eight, and a file up to three times
# bigger: ×2–3 and ×3 — an estimate until the first plant run writes the real
# number into docs/3d-models.md. One pass past fifteen minutes is a model the
# server should not be compressing.
PASS_TIMEOUT_SECONDS = 900

# The whole chain; the same reasoning at the job's scale.
JOB_TIMEOUT_SECONDS = 2700

# A failed job's input stays this long, counted from the failure, so a refusal
# the owner argues with can be re-run by hand from the file.
FAILED_SPOOL_KEEP_HOURS = 24

# Claims a job may take. The second death is the model's fault, not the deploy's.
MAX_ATTEMPTS = 2

# `model_jobs.WORKER_ALIVE_KEY` is set this often with this TTL: three beats
# missed before the key expires, so a slow pass never reads as a dead worker.
HEARTBEAT_SECONDS = 30
HEARTBEAT_TTL_SECONDS = 90

# The orphan re-queue and the spool sweep, besides the one at start.
SWEEP_SECONDS = 3600

# The compose `mem_limit` of the `model_worker` service («Р-25c»), named in the
# memory sentence when the container's cgroup cannot be read. The two numbers
# change together.
MEMORY_LIMIT_GB = 3

# The CLI, overridable so the tests run a Python stub in its place; words are
# split the shell's way and never passed through a shell.
CLI_BIN_ENV = "MODEL_PASS_BIN"
DEFAULT_CLI_BIN = "gltf-transform"

# Below the API and Postgres while a model compresses, on the two cores the
# container is given.
NICE = ("nice", "-n", "10")

# A kill by signal 9 — the cgroup's OOM killer, seen directly (-9) or through a
# wrapper that reports it the shell's way (137).
_KILLED = (-9, 137)

TWICE_INTERRUPTED = "Обробка двічі перервалася — модель завелика для сервера; стисніть на ПК"

_OWNER_KINDS = ("battery", "cell", "material")

# Where the uploader finds the card the job belongs to. A battery's result is
# tuned before it is confirmed («Р-25g-b»), so its message ends on that screen
# instead (`_the_way_to_confirm`); the battery row stays for nothing else.
_WHERE_TO_CONFIRM = {
    "battery": "Батареї → картка → Медіа",
    "cell": "Батареї → комірка → Медіа",
    "material": "Склад → матеріал → Медіа",
}

# «Р-25g-b»: the tuning screen of the card, opened by the panel from `?model=`.
# On `FRONTEND_URL`, the base every other panel link of the bot uses
# (`telegram_service.public_button_url`) — not `PUBLIC_BASE_URL`, which is the
# address printed on paper (`production_service.qr_base_url`).
TUNING_PATH = "/panel/production/batteries?model={battery_id}"
TUNING_BUTTON = "Налаштувати модель"
TUNING_WORDS = "Панель › Виробництво › Батареї → картка виробу → «Налаштувати модель»"


# --- the sentences ------------------------------------------------------------


def memory_refusal(step_label: str, limit_gb: int) -> str:
    return (
        f"Серверу не вистачило пам'яті ({limit_gb} ГБ) на кроці «{step_label}» — "
        "експортуйте без зайвих текстур або стисніть на своєму ПК (scripts/model-pipeline)"
    )


def timeout_refusal(step_label: str, seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return (
        f"Обробка перевищила {minutes} хв на кроці «{step_label}» — "
        "модель завелика для сервера; стисніть на ПК"
    )


def tool_refusal(step_label: str, returncode: int | None, stderr: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    said = lines[-1][:300] if lines else f"код виходу {returncode}"
    return f"Інструмент стиснення відмовив на кроці «{step_label}»: {said}"


def crash_refusal(exc: BaseException) -> str:
    return (
        f"Обробник моделей зупинився на помилці ({type(exc).__name__}) — "
        "скажіть програмісту; модель можна стиснути на ПК (scripts/model-pipeline)"
    )


def _memory_limit_gb() -> int:
    """The container's own memory cap in whole GB, else the compose number."""
    try:
        raw = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if raw.isdigit():
            return max(1, round(int(raw) / 1024**3))
    except OSError:
        pass
    return MEMORY_LIMIT_GB


# --- the claimed job ------------------------------------------------------------


@dataclass
class Claimed:
    """What the worker carries out of the claim; no session is held while passes run."""

    id: int
    owner_kind: str
    owner_id: int
    original_name: str
    size_in: int
    uploaded_by_id: int | None
    attempts: int
    report: dict[str, Any]


class JobGoneError(Exception):
    """The row was deleted or replaced while the passes ran."""


class PassFailedError(Exception):
    """A pass refused; `sentence` is what the panel and the uploader read."""

    def __init__(self, sentence: str):
        super().__init__(sentence)
        self.sentence = sentence


def _owner_of(row: Any) -> tuple[str, int]:
    for kind in _OWNER_KINDS:
        value = getattr(row, f"{kind}_id")
        if value is not None:
            return kind, value
    raise ValueError("a job without an owner")  # the CHECK forbids it


async def claim_next() -> Claimed | None:
    """Take the oldest queued job, or None. Committed before a pass starts."""
    oldest = (
        select(CatalogMediaJob.id)
        .where(CatalogMediaJob.status == "queued")
        .order_by(CatalogMediaJob.created_at, CatalogMediaJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    stmt = (
        update(CatalogMediaJob)
        .where(CatalogMediaJob.id == oldest)
        .values(
            status="processing",
            started_at=func.now(),
            attempts=CatalogMediaJob.attempts + 1,
        )
        .returning(
            CatalogMediaJob.id,
            CatalogMediaJob.battery_id,
            CatalogMediaJob.cell_id,
            CatalogMediaJob.material_id,
            CatalogMediaJob.original_name,
            CatalogMediaJob.size_in,
            CatalogMediaJob.uploaded_by_id,
            CatalogMediaJob.attempts,
            CatalogMediaJob.report,
        )
    )
    async with AsyncSessionLocal() as db:
        row = (await db.execute(stmt)).one_or_none()
        await db.commit()
    if row is None:
        return None
    kind, owner_id = _owner_of(row)
    return Claimed(
        id=row.id,
        owner_kind=kind,
        owner_id=owner_id,
        original_name=row.original_name,
        size_in=row.size_in,
        uploaded_by_id=row.uploaded_by_id,
        attempts=row.attempts,
        report=dict(row.report or {}),
    )


async def _write_report(job_id: int, report: dict[str, Any]) -> None:
    """Progress for the panel; raises `JobGoneError` when the row is no longer ours."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            update(CatalogMediaJob)
            .where(CatalogMediaJob.id == job_id, CatalogMediaJob.status == "processing")
            .values(report=report)
        )
        await db.commit()
    if not cast("CursorResult[Any]", result).rowcount:
        raise JobGoneError


# --- the passes -----------------------------------------------------------------


def pass_command() -> list[str]:
    return shlex.split(os.environ.get(CLI_BIN_ENV, DEFAULT_CLI_BIN))


async def _run_pass(argv: list[str], timeout: float) -> tuple[int | None, str, bool]:
    """(returncode, stderr, timed_out). No shell; stdout is not kept."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return proc.returncode, "", True
    return proc.returncode, stderr.decode(errors="replace"), False


async def run_passes(
    job: Claimed,
    passes: tuple[Pass, ...] = PASSES,
    *,
    deadline: float | None = None,
    steps: list[dict[str, Any]] | None = None,
    attempt: int = 1,
) -> tuple[Path, list[dict[str, Any]]]:
    """The passes over the job's input; the last output's path and the timings.

    Two files alive at a time: each pass reads the previous output and the
    one before it is deleted. The input itself is left for the caller — it is
    deleted on `ready` and kept on `failed`.

    The retry of `simplify` («Р-25d») is a second call from the input with
    the job's own `deadline` and the first call's `steps` to append to; its
    steps carry `attempt: 2` and its labels say «друга спроба».
    """
    source = model_jobs.input_path(job.id)
    if not source.is_file():
        raise PassFailedError(
            "Файл завантаження зник зі сховища до обробки — завантажте модель ще раз"
        )
    binary = pass_command()
    if deadline is None:
        deadline = time.monotonic() + JOB_TIMEOUT_SECONDS
    report = dict(job.report)
    steps = [] if steps is None else steps
    previous: Path | None = None

    for number, (command, args) in enumerate(passes, start=1):
        label = STEP_LABELS_UK[command]
        if attempt > 1:
            label = f"{label}, друга спроба"
        # Written before the pass, so the panel names the step that is running.
        report["progress"] = {"step": number, "of": len(passes), "name": command, "label": label}
        report["steps"] = steps
        await _write_report(job.id, report)

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise PassFailedError(timeout_refusal(label, JOB_TIMEOUT_SECONDS))
        # The limit that will have stopped the pass, named in the sentence.
        limit = PASS_TIMEOUT_SECONDS if remaining >= PASS_TIMEOUT_SECONDS else JOB_TIMEOUT_SECONDS
        timeout = min(PASS_TIMEOUT_SECONDS, remaining)

        target = model_jobs.step_path(job.id, number)
        argv = [*NICE, *binary, command, str(previous or source), str(target), *args]
        started = time.monotonic()
        returncode, stderr, timed_out = await _run_pass(argv, timeout)
        seconds = round(time.monotonic() - started, 1)

        if timed_out:
            raise PassFailedError(timeout_refusal(label, limit))
        if returncode in _KILLED:
            raise PassFailedError(memory_refusal(label, _memory_limit_gb()))
        if returncode != 0:
            raise PassFailedError(tool_refusal(label, returncode, stderr))
        if not target.is_file():
            raise PassFailedError(tool_refusal(label, returncode, "файл результату не з'явився"))

        if previous is not None:
            await asyncio.to_thread(previous.unlink, True)
        previous = target
        steps.append(
            {"name": command, "seconds": seconds}
            if attempt == 1
            else {"name": command, "seconds": seconds, "attempt": attempt}
        )

    report["steps"] = steps
    report.pop("progress", None)
    await _write_report(job.id, report)
    if previous is None:  # PASSES is never empty; said for the type checker
        raise RuntimeError("no passes configured")
    return previous, steps


# --- the job --------------------------------------------------------------------


async def _finish_ready(
    job: Claimed, prepared: media.PreparedModel, report: dict[str, Any]
) -> bool:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            update(CatalogMediaJob)
            .where(CatalogMediaJob.id == job.id, CatalogMediaJob.status == "processing")
            .values(
                status="ready",
                finished_at=func.now(),
                content=prepared.content,
                byte_size=prepared.byte_size,
                sha256=prepared.sha256,
                # The JSONB column holds an object; the panel unwraps it.
                layers={"layers": prepared.layers} if prepared.layers is not None else None,
                frame_box=prepared.frame_box,
                report=report,
            )
        )
        await db.commit()
    return bool(cast("CursorResult[Any]", result).rowcount)


async def _finish_failed(job_id: int, report: dict[str, Any]) -> bool:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            update(CatalogMediaJob)
            .where(CatalogMediaJob.id == job_id, CatalogMediaJob.status == "processing")
            .values(status="failed", finished_at=func.now(), report=report)
        )
        await db.commit()
    return bool(cast("CursorResult[Any]", result).rowcount)


def _keep_only_input(job_id: int) -> None:
    """On failure: the step files go, the input stays and its clock restarts."""
    source = model_jobs.input_path(job_id)
    for path in model_jobs.job_files(job_id):
        if path != source:
            path.unlink(missing_ok=True)
    if source.is_file():
        # The sweep counts FAILED_SPOOL_KEEP_HOURS from the file's mtime; the
        # upload's own time would make a job that waited a day vanish at once.
        source.touch()


def _triangles_of(path: Path) -> int:
    """The result's triangle count from its JSON chunk — the validator's own counter."""
    try:
        with path.open("rb") as handle:
            gltf = read_glb_json(handle, max_json_bytes=model_jobs.MAX_GLB_JSON_BYTES)
        return media.count_triangles(gltf)
    except GlbError as exc:
        raise PassFailedError(media.NOT_A_GLB_REFUSAL) from exc


async def run_chain(job: Claimed) -> tuple[Path, list[dict[str, Any]]]:
    """The job's passes, `simplify` included when the door counted too many («Р-25d»).

    The door's count is in the job's report, so the input is never re-read to
    decide. After the chain the result is counted again: still over the
    viewer's ceiling, the chain runs once more from the input with the retry's
    ratio and error, inside the same job deadline; still over after that, the
    job fails with the sentence that says how far the server got. A chain
    that ran without `simplify` and came out over (a job queued before the
    pass existed, with no count) is simplified in the retry from the count of
    its own result.
    """
    deadline = time.monotonic() + JOB_TIMEOUT_SECONDS
    triangles_in = model_jobs.upload_triangles(job.report)
    passes = passes_for(triangles_in, media.MAX_TRIANGLES)
    output, steps = await run_passes(job, passes, deadline=deadline)

    triangles_out = await asyncio.to_thread(_triangles_of, output)
    if triangles_out <= media.MAX_TRIANGLES:
        return output, steps

    await asyncio.to_thread(output.unlink, True)
    basis = triangles_in if triangles_in > media.MAX_TRIANGLES else triangles_out
    retry = passes_for(basis, media.MAX_TRIANGLES, retry=True)
    output, steps = await run_passes(job, retry, deadline=deadline, steps=steps, attempt=2)

    triangles_out = await asyncio.to_thread(_triangles_of, output)
    if triangles_out > media.MAX_TRIANGLES:
        raise PassFailedError(media.simplified_too_heavy_refusal(triangles_out))
    return output, steps


async def process(job: Claimed) -> str:
    """Run one claimed job to its end. Returns the outcome: ready, failed or gone."""
    started = time.monotonic()
    try:
        output, steps = await run_chain(job)
        size_out = output.stat().st_size
        if size_out > media.MAX_STORED_MODEL_BYTES:
            # Refused before it is read: a pass chain that grew the file is
            # not a reason to hold hundreds of megabytes in this process.
            raise PassFailedError(media.stored_too_large_refusal(size_out))
        raw = await asyncio.to_thread(output.read_bytes)
        # «Р-25g-a»: the names and layers live now, read in a session of its
        # own — a repeated job stamps with the rules of its own moment.
        async with AsyncSessionLocal() as db:
            inputs = await catalog_tuning_service.stamp_inputs(db, job.owner_kind, job.owner_id)
        try:
            prepared = await asyncio.to_thread(
                media.prepare_model,
                raw,
                owner_kind=job.owner_kind,
                limit=media.MAX_STORED_MODEL_BYTES,
                inputs=inputs,
            )
        except DomainError as exc:
            raise PassFailedError(exc.detail) from exc
    except JobGoneError:
        await asyncio.to_thread(model_jobs.delete_files, job.id)
        logger.info("[МОДЕЛІ] Завдання #%s видалено під час обробки — результат відкинуто", job.id)
        return "gone"
    except PassFailedError as exc:
        return await _fail(job, exc.sentence, started)
    except Exception as exc:
        logger.exception("[МОДЕЛІ] Завдання #%s: обробник упав", job.id)
        return await _fail(job, crash_refusal(exc), started)

    report = {
        **prepared.report,
        "precheck": job.report.get("precheck"),
        "steps": steps,
        "size_in": job.size_in,
        "size_out": prepared.byte_size,
        "tool": f"gltf-transform {CLI_VERSION}",
        "seconds": round(time.monotonic() - started, 1),
    }
    if not await _finish_ready(job, prepared, report):
        await asyncio.to_thread(model_jobs.delete_files, job.id)
        logger.info("[МОДЕЛІ] Завдання #%s видалено до кінця обробки — результат відкинуто", job.id)
        return "gone"
    await asyncio.to_thread(model_jobs.delete_files, job.id)
    logger.info(
        "[МОДЕЛІ] Завдання #%s готове: %s → %s байт за %s с",
        job.id,
        job.size_in,
        prepared.byte_size,
        report["seconds"],
    )
    card = await _card_name(job)
    way, button = _the_way_to_confirm(job.owner_kind, job.owner_id)
    await _tell_the_uploader(
        job.uploaded_by_id,
        f"Модель {_quoted(job.original_name)} для «{card}» оброблено: "
        f"{media._megabytes(job.size_in)} → {media._megabytes(prepared.byte_size)} МБ, "
        f"{prepared.report.get('mesh_nodes', 0)} деталей, "
        f"{prepared.report.get('triangles', 0)} трикутників. {way}",
        reply_markup=button,
    )
    return "ready"


def _the_way_to_confirm(owner_kind: str, owner_id: int) -> tuple[str, dict | None]:
    """The last sentence of the «оброблено» message, and its button if Telegram takes it.

    A battery's model is named and confirmed on the tuning screen («Р-25g-b»):
    the words always say where it is, and the button opens it when
    `public_button_url` accepts the address — a private host in a button
    makes Telegram refuse the whole message. A cell and a material keep
    their sentence.
    """
    if owner_kind != "battery":
        return f"Перегляньте й підтвердьте: {_WHERE_TO_CONFIRM[owner_kind]}.", None
    link = telegram_service.public_button_url(TUNING_PATH.format(battery_id=owner_id))
    button = {"inline_keyboard": [[{"text": TUNING_BUTTON, "url": link}]]} if link else None
    return f"Назвіть деталі й підтвердьте: {TUNING_WORDS}.", button


async def _fail(job: Claimed, sentence: str, started: float) -> str:
    async with AsyncSessionLocal() as db:
        current = await db.scalar(
            select(CatalogMediaJob.report).where(CatalogMediaJob.id == job.id)
        )
    report = dict(current or job.report)
    report.pop("progress", None)
    report["refusal"] = sentence
    report["seconds"] = round(time.monotonic() - started, 1)
    if not await _finish_failed(job.id, report):
        await asyncio.to_thread(model_jobs.delete_files, job.id)
        return "gone"
    await asyncio.to_thread(_keep_only_input, job.id)
    logger.warning("[МОДЕЛІ] Завдання #%s не оброблено: %s", job.id, sentence)
    card = await _card_name(job)
    await _tell_the_uploader(
        job.uploaded_by_id,
        f"Модель {_quoted(job.original_name)} для «{card}» не вдалося обробити: {sentence}",
    )
    return "failed"


def _quoted(name: str) -> str:
    return f"«{name}»" if name else "без назви"


async def _card_name(job: Claimed) -> str:
    async with AsyncSessionLocal() as db:
        try:
            return await media._require_owner(db, job.owner_kind, job.owner_id)
        except DomainError:
            return "картки, якої вже немає"


async def _tell_the_uploader(
    uploaded_by_id: int | None, text: str, *, reply_markup: dict | None = None
) -> None:
    """The outcome, to the person who uploaded — only if the bot knows them.

    Never filtered (`model_processed` is not mutable): it is the answer to one's
    own act. Archived, deleted or without a chat, the panel is the channel.
    """
    if uploaded_by_id is None:
        return
    async with AsyncSessionLocal() as db:
        uploader = (
            await db.execute(select(Worker).where(Worker.id == uploaded_by_id))
        ).scalar_one_or_none()
    if uploader is None or uploader.archived_at is not None or not uploader.tg_chat_id:
        return
    message = html.escape(text, quote=False)
    if reply_markup is None:
        await telegram_service.notify_chats({uploader.tg_chat_id}, message)
    else:
        await telegram_service.notify_chats(
            {uploader.tg_chat_id}, message, reply_markup=reply_markup
        )


# --- the housekeeping -------------------------------------------------------------


async def requeue_orphans() -> int:
    """Every `processing` row is an orphan here (one worker, and it is between jobs).

    Back to the queue under `MAX_ATTEMPTS`; at it, `failed` with the sentence and
    a word to the uploader. Returns how many rows it touched.
    """
    failed: list[Claimed] = []
    async with AsyncSessionLocal() as db:
        rows = (
            (
                await db.execute(
                    select(CatalogMediaJob)
                    .where(CatalogMediaJob.status == "processing")
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            if row.attempts >= MAX_ATTEMPTS:
                report = dict(row.report or {})
                report.pop("progress", None)
                report["refusal"] = TWICE_INTERRUPTED
                row.status = "failed"
                row.finished_at = datetime.now(UTC)
                row.report = report
                kind, owner_id = _owner_of(row)
                failed.append(
                    Claimed(
                        id=row.id,
                        owner_kind=kind,
                        owner_id=owner_id,
                        original_name=row.original_name,
                        size_in=row.size_in,
                        uploaded_by_id=row.uploaded_by_id,
                        attempts=row.attempts,
                        report=report,
                    )
                )
            else:
                row.status = "queued"
                row.started_at = None
        await db.commit()
    if rows:
        logger.warning(
            "[МОДЕЛІ] Перервані завдання: повернуто в чергу %s, відмовлено %s",
            len(rows) - len(failed),
            len(failed),
        )
    for job in failed:
        await asyncio.to_thread(_keep_only_input, job.id)
        card = await _card_name(job)
        await _tell_the_uploader(
            job.uploaded_by_id,
            f"Модель {_quoted(job.original_name)} для «{card}» не вдалося обробити: "
            f"{TWICE_INTERRUPTED}",
        )
    return len(rows)


def _job_id_of(path: Path) -> int | None:
    head = path.name.split(".", 1)[0]
    return int(head) if head.isdigit() else None


async def sweep_spool(now: datetime | None = None) -> int:
    """Delete spool files older than a day that no queued or processing job names."""
    directory = model_jobs.spool_dir()
    if not directory.is_dir():
        return 0
    async with AsyncSessionLocal() as db:
        alive = set(
            (
                await db.execute(
                    select(CatalogMediaJob.id).where(
                        CatalogMediaJob.status.in_(("queued", "processing"))
                    )
                )
            )
            .scalars()
            .all()
        )
    cutoff = (now or datetime.now(UTC)) - timedelta(hours=FAILED_SPOOL_KEEP_HOURS)

    def _sweep() -> int:
        removed = 0
        for path in directory.iterdir():
            if _job_id_of(path) in alive:
                continue
            try:
                if datetime.fromtimestamp(path.stat().st_mtime, UTC) < cutoff:
                    path.unlink()
                    removed += 1
            except FileNotFoundError:
                continue
        return removed

    removed = await asyncio.to_thread(_sweep)
    if removed:
        logger.info("[МОДЕЛІ] Зі сховища моделей прибрано старих файлів: %s", removed)
    return removed


async def beat() -> None:
    """One heartbeat. A Redis fault is a log line; the minute pulse reports Redis itself."""
    try:
        await redis_client.set(model_jobs.WORKER_ALIVE_KEY, "1", ex=HEARTBEAT_TTL_SECONDS)
    except RedisError:
        logger.exception("[МОДЕЛІ] Не вдалося позначити обробник живим у Redis")


async def _beat_forever() -> None:
    while True:
        await beat()
        await asyncio.sleep(HEARTBEAT_SECONDS)


async def run_one() -> bool:
    """Claim and process one job. True when there was one."""
    job = await claim_next()
    if job is None:
        return False
    logger.info(
        "[МОДЕЛІ] Взято завдання #%s (%s байт, спроба %s)", job.id, job.size_in, job.attempts
    )
    await process(job)
    return True


async def run_forever() -> None:
    init_sentry()
    logger.info("[МОДЕЛІ] Обробник 3D-моделей запущено (gltf-transform %s)", CLI_VERSION)
    heartbeat = asyncio.create_task(_beat_forever())
    try:
        # None = the start-up pass (orphans, sweep) has not succeeded yet. It
        # sits inside the retry: compose starts this container beside the
        # backend, not after its migrations, so the first query may meet a
        # database without the jobs table.
        last_sweep: float | None = None
        while True:
            try:
                if last_sweep is None or time.monotonic() - last_sweep >= SWEEP_SECONDS:
                    await requeue_orphans()
                    await sweep_spool()
                    last_sweep = time.monotonic()
                worked = await run_one()
            except Exception:
                # A database blip must not end the process: the next poll retries.
                logger.exception("[МОДЕЛІ] Цикл обробника: помилка, повтор за %s с", POLL_SECONDS)
                worked = False
            if not worked:
                await asyncio.sleep(POLL_SECONDS)
    finally:
        heartbeat.cancel()


if __name__ == "__main__":
    asyncio.run(run_forever())
