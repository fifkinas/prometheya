"""Somebody changes a photograph while another person's crop of it is being cut («Ж-16d»).

The squares are cut on a thread, outside the transaction, and the photograph is
free meanwhile. The squares may land only on the bytes they were cut from. Two
transactions that both commit, as in `test_concurrency.py`: the change is made
from inside the cutting, in a session of its own.
"""

import asyncio
import io
import uuid

import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import delete, select

from core.errors import ConflictError
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, Worker, WorkerPhoto
from services import photo_service
from services.photo_service import CropBox

pytestmark = pytest.mark.db

BOX = CropBox(x=4, y=2, size=30)


def a_photograph(colour: str) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), colour).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def _no_cut_out(monkeypatch):
    """The background model is never run in a test (`test_worker_photos.py`)."""
    monkeypatch.setattr(photo_service, "_remove_background", lambda image: image.convert("RGBA"))


@pytest_asyncio.fixture
async def people():
    """An HR officer and a person with a photograph, committed, and gone afterwards."""
    tag = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as session:
        hr = Worker(
            full_name=f"Кадровик {tag}",
            unique_code=f"H{tag}",
            system_role="hr",
            tg_chat_id="1000000",
        )
        target = Worker(full_name=f"Працівник {tag}", unique_code=f"W{tag}", system_role="worker")
        session.add_all([hr, target])
        await session.commit()
        ids = {"hr": hr.id, "target": target.id}
    try:
        async with AsyncSessionLocal() as session:
            officer = await session.get(Worker, ids["hr"])
            await photo_service.save_worker_photo(
                session, ids["target"], a_photograph("red"), officer
            )
        yield ids
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(AdminActionLog).where(AdminActionLog.subject_worker_id == ids["target"])
            )
            await session.execute(delete(WorkerPhoto).where(WorkerPhoto.worker_id == ids["target"]))
            await session.execute(delete(Worker).where(Worker.id.in_(ids.values())))
            await session.commit()


async def replaced(session, ids, officer):
    await photo_service.save_worker_photo(session, ids["target"], a_photograph("blue"), officer)


async def removed(session, ids, officer):
    await photo_service.delete_worker_photo(session, ids["target"], officer)


async def _row(worker_id: int):
    async with AsyncSessionLocal() as session:
        kept = select(
            WorkerPhoto.full, WorkerPhoto.original, WorkerPhoto.crop_size, WorkerPhoto.version
        ).where(WorkerPhoto.worker_id == worker_id)
        return (await session.execute(kept)).one_or_none()


@pytest.mark.parametrize("change", [replaced, removed])
async def test_a_change_during_the_cutting_wins_and_the_crop_is_told(monkeypatch, people, change):
    loop = asyncio.get_running_loop()
    cut = photo_service.recrop_photo
    left: list = []

    async def meanwhile():
        async with AsyncSessionLocal() as other:
            await change(other, people, await other.get(Worker, people["hr"]))
        left.append(await _row(people["target"]))

    def cut_slowly(source, box):
        asyncio.run_coroutine_threadsafe(meanwhile(), loop).result(timeout=30)
        return cut(source, box)

    monkeypatch.setattr(photo_service, "recrop_photo", cut_slowly)

    async with AsyncSessionLocal() as session:
        officer = await session.get(Worker, people["hr"])
        with pytest.raises(ConflictError) as refused:
            await photo_service.set_photo_crop(session, people["target"], BOX, officer)

    assert refused.value.detail == photo_service.PHOTO_CHANGED
    assert await _row(people["target"]) == left[0], "the stale squares landed"
    async with AsyncSessionLocal() as session:
        said = await session.scalars(
            select(AdminActionLog.description).where(
                AdminActionLog.subject_worker_id == people["target"]
            )
        )
        assert not [words for words in said if words.startswith("Змінено кадрування")]


async def test_a_crop_alone_lands(people):
    """The control: with nobody in between the same call cuts the photograph."""
    before = await _row(people["target"])
    async with AsyncSessionLocal() as session:
        officer = await session.get(Worker, people["hr"])
        answer = await photo_service.set_photo_crop(
            session, people["target"], BOX, officer, version=before.version
        )
    after = await _row(people["target"])
    assert answer["version"] == after.version == before.version + 1
    assert after.crop_size == BOX.size and after.original == before.original
