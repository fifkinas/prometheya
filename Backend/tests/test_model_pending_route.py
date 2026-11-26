"""The big door («Р-25»): the four routes on `model3d/pending`.

What is pinned here is the wire: the raw-body upload streamed into the spool,
the order of its refusals (the declared size, the spool's room, the streamed
count, an empty body, the JSON-only checks), the queued row it leaves, the
pending read the panel polls, the preview file, the confirm that puts the
result on the card, and the delete. The worker that turns a queued job into a
ready one is `test_model_worker.py`; here a ready job is written straight into
the table from `prepare_model`, which is exactly what the worker stores.

The spool is a temporary folder (`model_jobs.SPOOL_DIR` is read at call time),
and every size cap is monkeypatched down to bytes so no test sends megabytes.
"""

import gzip
import json
import struct
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from starlette.requests import ClientDisconnect

from core.redis_client import redis_client
from core.security import create_kiosk_token
from database.models import (
    AdminActionLog,
    BatteryCell,
    BatteryConfig,
    CatalogMedia,
    CatalogMediaJob,
    Material,
)
from services import catalog_media_service as media
from services import model_jobs

pytestmark = pytest.mark.db

# The names the battery classifier knows, as test_catalog_media.py takes them:
# cells and strip from the owner's export, the holder by its family word
# (`Difference` says nothing by itself since «Р-25h»).
CELL_NAME = "Cell_21700 _Sams_50S"
HOLDER_NAME = "Holder"
STRIP_NAME = "kvadrat_1"

GLB = {"Content-Type": "model/gltf-binary"}


# --- models -------------------------------------------------------------------------


def _padded(payload: bytes, filler: bytes) -> bytes:
    return payload + filler * ((4 - len(payload) % 4) % 4)


def make_glb(gltf: dict) -> bytes:
    body = _padded(json.dumps(gltf, ensure_ascii=False).encode("utf-8"), b" ")
    chunks = struct.pack("<II", len(body), 0x4E4F534A) + body
    return struct.pack("<III", 0x46546C67, 2, 12 + len(chunks)) + chunks


def a_scene(*names: str, triangles: int = 4) -> dict:
    """One named CAD part per name, each a `Geom3D` mesh node under its group."""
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
    return {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": roots}],
        "scene": 0,
        "nodes": nodes,
        "meshes": meshes,
        "accessors": accessors,
    }


A_CONNECTOR = make_glb(a_scene("Whatever the CAD called it"))
A_PACK = make_glb(a_scene(CELL_NAME, STRIP_NAME, HOLDER_NAME))


def _json_chunk_length(raw: bytes) -> int:
    return struct.unpack_from("<I", raw, 12)[0]


# --- fixtures -----------------------------------------------------------------------


@pytest.fixture(autouse=True)
async def a_clean_slate():
    """Redis is not rolled back: the two buckets and the worker's key start empty."""
    for pattern in ("rl:model_pending_upload*", "rl:catalog_media*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    await redis_client.delete(model_jobs.WORKER_ALIVE_KEY)
    yield
    await redis_client.delete(model_jobs.WORKER_ALIVE_KEY)


@pytest.fixture
def spool(tmp_path, monkeypatch):
    directory = tmp_path / "spool"
    directory.mkdir()
    monkeypatch.setattr(model_jobs, "SPOOL_DIR", directory)
    return directory


@pytest.fixture
async def a_cell(db) -> BatteryCell:
    row = BatteryCell(code=f"T{uuid.uuid4().hex[:6].upper()}", form_factor="21700")
    db.add(row)
    await db.flush()
    return row


@pytest.fixture
async def a_battery(db) -> BatteryConfig:
    row = BatteryConfig(name=f"PRO-6S3P-21700-50S-{uuid.uuid4().hex[:4].upper()}")
    db.add(row)
    await db.flush()
    return row


@pytest.fixture
async def a_material(db) -> Material:
    row = Material(name=f"Нікелева стрічка {uuid.uuid4().hex[:6]}", unit="м")
    db.add(row)
    await db.flush()
    return row


@pytest.fixture
async def boss(make_worker):
    return await make_worker("super_admin")


def pending(owner_kind: str, owner_id: int) -> str:
    return f"/api/v1/catalog/{owner_kind}/{owner_id}/model3d/pending"


def a_name() -> str:
    """A file name no other test's journal line carries."""
    return f"pack-{uuid.uuid4().hex[:8]}.glb"


async def a_job(
    db,
    *,
    cell: BatteryCell | None = None,
    battery: BatteryConfig | None = None,
    status: str = "queued",
    raw: bytes = A_CONNECTOR,
    name: str = "pack.glb",
    uploader_name: str = "Тест Завантажувач",
) -> CatalogMediaJob:
    """A job in any state; a ready one carries what the worker would have stored."""
    now = datetime.now(UTC)
    job = CatalogMediaJob(
        cell_id=cell.id if cell is not None else None,
        battery_id=battery.id if battery is not None else None,
        status=status,
        size_in=len(raw),
        original_name=name,
        uploaded_by_name=uploader_name,
        attempts=0 if status == "queued" else 1,
        report={"precheck": {"triangles": 4, "mesh_nodes": 1, "extensions": []}},
        started_at=None if status == "queued" else now,
        finished_at=now if status in ("ready", "failed") else None,
    )
    if status == "ready":
        prepared = media.prepare_model(
            raw,
            owner_kind="battery" if battery is not None else "cell",
            limit=media.MAX_STORED_MODEL_BYTES,
        )
        job.content = prepared.content
        job.byte_size = prepared.byte_size
        job.sha256 = prepared.sha256
        job.report = dict(prepared.report)
        job.layers = {"layers": prepared.layers} if prepared.layers is not None else None
        job.frame_box = prepared.frame_box
    if status == "failed":
        job.report = {"refusal": "Інструмент стиснення відмовив на кроці «WebP»: error"}
    db.add(job)
    await db.flush()
    return job


def spool_files(spool) -> list[str]:
    return sorted(path.name for path in spool.iterdir())


async def jobs_for_cell(db, cell_id: int) -> int:
    return await db.scalar(
        select(func.count()).select_from(CatalogMediaJob).where(CatalogMediaJob.cell_id == cell_id)
    )


async def journal_lines(db, marker: str) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description).where(
            AdminActionLog.action_type == "Каталог",
            AdminActionLog.description.contains(marker),
        )
    )
    return list(rows.scalars())


# --- the upload ---------------------------------------------------------------------


async def test_an_export_is_spooled_and_queued(client, db, spool, a_cell, boss, auth_cookie):
    cell_id, boss_id, boss_name = a_cell.id, boss.id, boss.full_name
    name = a_name()

    response = await client.put(
        pending("cell", cell_id),
        params={"name": f"C:\\Users\\owner\\Desktop\\{name}"},
        content=A_CONNECTOR,
        headers={**auth_cookie(boss), **GLB},
    )

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    assert data["worker_alive"] is False
    assert data["live"] is None
    job_view = data["job"]
    assert job_view["status"] == "queued"
    assert job_view["original_name"] == name  # the path the browser sent is cut away
    assert job_view["size_in"] == len(A_CONNECTOR)
    assert job_view["uploaded_by_name"] == boss_name
    assert job_view["size_out"] is None and job_view["v"] is None

    job = (
        await db.execute(
            select(CatalogMediaJob)
            .where(CatalogMediaJob.cell_id == cell_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert job.id == job_view["id"]
    assert job.uploaded_by_id == boss_id
    assert job.report == {"precheck": {"triangles": 4, "mesh_nodes": 1, "extensions": []}}
    assert job.content is None and job.finished_at is None

    assert spool_files(spool) == [f"{job.id}.in.glb"]
    assert model_jobs.input_path(job.id).read_bytes() == A_CONNECTOR

    [line] = await journal_lines(db, name)
    assert line.startswith(f"Завантажено 3D-модель «{name}»")
    assert line.endswith("у чергу на стиснення")


async def test_a_heavy_export_is_queued_for_the_server_to_simplify(
    client, db, spool, a_cell, boss, auth_cookie
):
    """«Р-25d»: the owner's 851 183-triangle export of 24.10.2026, accepted as it is."""
    cell_id = a_cell.id

    response = await client.put(
        pending("cell", cell_id),
        content=make_glb(a_scene("Part", triangles=851_183)),
        headers={**auth_cookie(boss), **GLB},
    )

    assert response.status_code == 202, response.text
    job_view = response.json()["data"]["job"]
    assert job_view["status"] == "queued"
    # The worker decides the `simplify` pass on this count, never re-reading the file.
    assert job_view["report"]["precheck"]["triangles"] == 851_183
    assert job_view["notice"] == (
        "Модель важка: 851 183 трикутників — сервер спростить її до 500 000; "
        "картка оновиться за кілька хвилин"
    )
    assert await jobs_for_cell(db, cell_id) == 1


async def test_a_model_under_the_ceiling_carries_no_notice(
    client, db, spool, a_cell, boss, auth_cookie
):
    response = await client.put(
        pending("cell", a_cell.id), content=A_CONNECTOR, headers={**auth_cookie(boss), **GLB}
    )

    assert response.status_code == 202, response.text
    assert response.json()["data"]["job"]["notice"] is None


async def test_a_pack_is_measured_against_the_layer_rules_at_upload(
    client, db, spool, a_battery, boss, auth_cookie
):
    response = await client.put(
        pending("battery", a_battery.id),
        params={"name": "pack.glb"},
        content=A_PACK,
        headers={**auth_cookie(boss), **GLB},
    )

    assert response.status_code == 202, response.text
    assert response.json()["data"]["job"]["report"]["precheck"]["mesh_nodes"] == 3


async def test_a_second_upload_replaces_the_job_and_its_file(
    client, db, spool, a_cell, boss, auth_cookie
):
    cell_id = a_cell.id
    headers = {**auth_cookie(boss), **GLB}
    first = await client.put(
        pending("cell", cell_id), params={"name": a_name()}, content=A_CONNECTOR, headers=headers
    )
    assert first.status_code == 202, first.text
    first_id = first.json()["data"]["job"]["id"]

    name = a_name()
    second_raw = make_glb(a_scene("Part A", "Part B"))
    second = await client.put(
        pending("cell", cell_id), params={"name": name}, content=second_raw, headers=headers
    )

    assert second.status_code == 202, second.text
    second_id = second.json()["data"]["job"]["id"]
    assert second_id != first_id
    assert await jobs_for_cell(db, cell_id) == 1
    assert spool_files(spool) == [f"{second_id}.in.glb"]
    [line] = await journal_lines(db, name)
    assert line.endswith("у чергу на стиснення — попереднє завдання замінено")


async def test_a_declared_size_past_the_cap_is_refused_before_a_byte_is_read(
    client, db, spool, a_cell, boss, auth_cookie, monkeypatch
):
    monkeypatch.setattr(model_jobs, "MAX_MODEL_UPLOAD_BYTES", 100)
    cell_id = a_cell.id

    response = await client.put(
        pending("cell", cell_id), content=A_CONNECTOR, headers={**auth_cookie(boss), **GLB}
    )

    assert response.status_code == 413
    assert response.json()["detail"] == model_jobs.upload_too_large_refusal(len(A_CONNECTOR))
    assert spool_files(spool) == []
    assert await jobs_for_cell(db, cell_id) == 0


async def test_a_body_without_a_length_is_stopped_at_the_cap(
    client, db, spool, a_cell, boss, auth_cookie, monkeypatch
):
    """A chunked body declares nothing; the streamed count is what refuses it."""
    monkeypatch.setattr(model_jobs, "MAX_MODEL_UPLOAD_BYTES", 1000)
    cell_id = a_cell.id

    async def body():
        for _ in range(3):
            yield b"x" * 600

    response = await client.put(
        pending("cell", cell_id), content=body(), headers={**auth_cookie(boss), **GLB}
    )

    assert response.status_code == 413
    assert response.json()["detail"] == model_jobs.upload_too_large_refusal(1200)
    assert spool_files(spool) == []
    assert await jobs_for_cell(db, cell_id) == 0


async def test_a_full_spool_answers_how_much_is_queued(
    client, db, spool, a_cell, boss, auth_cookie, monkeypatch
):
    monkeypatch.setattr(model_jobs, "SPOOL_MAX_BYTES", 4096)
    filler = 4096 - len(A_CONNECTOR) + 1
    (spool / "7.in.glb").write_bytes(b"\0" * filler)
    cell_id = a_cell.id

    response = await client.put(
        pending("cell", cell_id), content=A_CONNECTOR, headers={**auth_cookie(boss), **GLB}
    )

    assert response.status_code == 507
    assert response.json()["detail"] == model_jobs.spool_full_refusal(filler)
    assert spool_files(spool) == ["7.in.glb"]
    assert await jobs_for_cell(db, cell_id) == 0


async def test_an_empty_body_is_refused_and_leaves_nothing(
    client, db, spool, a_cell, boss, auth_cookie
):
    cell_id = a_cell.id

    response = await client.put(
        pending("cell", cell_id), content=b"", headers={**auth_cookie(boss), **GLB}
    )

    assert response.status_code == 422
    assert response.json()["detail"] == model_jobs.EMPTY_FILE
    assert spool_files(spool) == []
    assert await jobs_for_cell(db, cell_id) == 0


async def test_a_dropped_connection_is_said_and_leaves_nothing(
    client, db, spool, a_cell, boss, auth_cookie, monkeypatch
):
    async def hung_up(chunks, *, limit):
        raise ClientDisconnect()

    monkeypatch.setattr(model_jobs, "spool_upload", hung_up)
    cell_id = a_cell.id

    response = await client.put(
        pending("cell", cell_id), content=A_CONNECTOR, headers={**auth_cookie(boss), **GLB}
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Завантаження перервано"
    assert await jobs_for_cell(db, cell_id) == 0


@pytest.mark.parametrize(
    "raw",
    [b"this is a text file, not a model", A_CONNECTOR[:-8]],
    ids=["text", "truncated"],
)
async def test_a_file_that_is_not_a_glb_is_refused(
    client, db, spool, a_cell, boss, auth_cookie, raw
):
    cell_id = a_cell.id

    response = await client.put(
        pending("cell", cell_id), content=raw, headers={**auth_cookie(boss), **GLB}
    )

    assert response.status_code == 422
    assert response.json()["detail"] == media.NOT_A_GLB_REFUSAL
    assert spool_files(spool) == []
    assert await jobs_for_cell(db, cell_id) == 0


def _external() -> bytes:
    gltf = a_scene("Part")
    gltf["images"] = [{"uri": "texture.png"}]
    return make_glb(gltf)


def _draco() -> bytes:
    gltf = a_scene("Part")
    gltf["extensionsUsed"] = ["KHR_draco_mesh_compression"]
    gltf["extensionsRequired"] = ["KHR_draco_mesh_compression"]
    return make_glb(gltf)


def _too_many_nodes() -> bytes:
    gltf = a_scene("Part")
    first = len(gltf["nodes"])
    gltf["nodes"].extend({"name": "Geom3D", "mesh": 0} for _ in range(media.MAX_MESH_NODES))
    gltf["scenes"][0]["nodes"].extend(range(first, first + media.MAX_MESH_NODES))
    return make_glb(gltf)


@pytest.mark.parametrize(
    ("raw", "sentence"),
    [
        (_external(), "Модель посилається на зовнішні файли: "),
        (_draco(), "Модель потребує розширення, яке браузер не завантажить: "),
        (
            make_glb(a_scene("Part", triangles=media.MAX_TRIANGLES_UPLOAD + 1)),
            "Модель завелика навіть для спрощення на сервері: 4 000 001 трикутників, "
            "стеля 4 000 000 — спростіть деталі в CAD",
        ),
        (_too_many_nodes(), "Забагато деталей: "),
    ],
    ids=["external", "draco", "triangles", "nodes"],
)
async def test_the_structural_refusals_arrive_at_upload_time(
    client, db, spool, a_cell, boss, auth_cookie, raw, sentence
):
    """The four answers that would otherwise come after minutes of compression."""
    cell_id = a_cell.id

    response = await client.put(
        pending("cell", cell_id), content=raw, headers={**auth_cookie(boss), **GLB}
    )

    assert response.status_code == 422
    assert response.json()["detail"].startswith(sentence)
    assert spool_files(spool) == []
    assert await jobs_for_cell(db, cell_id) == 0


async def test_a_pack_with_a_part_no_rule_names_is_queued_at_upload(
    client, db, spool, a_battery, boss, auth_cookie
):
    """«Ж-2c»: an unknown part name is no longer a door — it lands in «Інше»."""
    battery_id = a_battery.id

    response = await client.put(
        pending("battery", battery_id), content=A_CONNECTOR, headers={**auth_cookie(boss), **GLB}
    )

    assert response.status_code == 202, response.text
    count = await db.scalar(
        select(func.count())
        .select_from(CatalogMediaJob)
        .where(CatalogMediaJob.battery_id == battery_id)
    )
    assert count == 1


async def test_a_ready_job_with_unknown_parts_carries_the_warning(
    client, db, spool, a_battery, boss, auth_cookie
):
    await a_job(db, battery=a_battery, status="ready", raw=A_CONNECTOR)

    response = await client.get(pending("battery", a_battery.id), headers=auth_cookie(boss))

    assert response.status_code == 200, response.text
    job = response.json()["data"]["job"]
    assert job["warning"] == (
        "Модель прийнято; 1 деталей без групи показано в шарі «Інше»: Whatever the CAD called it"
    )
    assert job["layers"][-1]["code"] == "other"


async def test_a_json_chunk_past_its_cap_is_named_by_its_size(
    client, db, spool, a_cell, boss, auth_cookie, monkeypatch
):
    monkeypatch.setattr(model_jobs, "MAX_GLB_JSON_BYTES", 64)

    response = await client.put(
        pending("cell", a_cell.id), content=A_CONNECTOR, headers={**auth_cookie(boss), **GLB}
    )

    assert response.status_code == 422
    assert response.json()["detail"] == model_jobs.json_too_large_refusal(
        _json_chunk_length(A_CONNECTOR)
    )
    assert spool_files(spool) == []


async def test_a_fourth_upload_in_ten_minutes_is_refused(
    client, db, spool, a_cell, boss, auth_cookie
):
    url = pending("cell", a_cell.id)
    headers = {**auth_cookie(boss), **GLB}

    for _ in range(3):
        assert (await client.put(url, content=b"", headers=headers)).status_code == 422

    assert (await client.put(url, content=b"", headers=headers)).status_code == 429


async def test_a_worker_without_the_write_right_is_refused(
    client, db, spool, a_cell, make_worker, auth_cookie
):
    worker = await make_worker("worker")

    response = await client.put(
        pending("cell", a_cell.id), content=A_CONNECTOR, headers={**auth_cookie(worker), **GLB}
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Відмова в доступі. Потрібне право: manage_system"
    assert spool_files(spool) == []


async def test_a_material_takes_the_warehouse_right(
    client, db, spool, a_material, boss, make_worker, auth_cookie
):
    worker = await make_worker("worker")
    url = pending("material", a_material.id)

    refused = await client.put(url, content=A_CONNECTOR, headers={**auth_cookie(worker), **GLB})
    accepted = await client.put(url, content=A_CONNECTOR, headers={**auth_cookie(boss), **GLB})

    assert refused.status_code == 403
    assert refused.json()["detail"] == "Відмова в доступі. Потрібне право: manage_warehouse"
    assert accepted.status_code == 202, accepted.text


# --- the pending read ---------------------------------------------------------------


async def test_the_pending_read_says_what_is_queued_and_what_the_floor_sees(
    client, db, spool, a_cell, boss, auth_cookie
):
    cell_id = a_cell.id
    url = pending("cell", cell_id)
    headers = auth_cookie(boss)

    empty = await client.get(url, headers=headers)
    assert empty.status_code == 200
    assert empty.json()["data"] == {"job": None, "worker_alive": False, "live": None}

    live = media.prepare_model(A_CONNECTOR, owner_kind="cell")
    await media.store(
        db,
        owner_kind="cell",
        owner_id=cell_id,
        kind="model3d",
        prepared=live,
        actor_name="Тест Автор",
    )
    job = await a_job(db, cell=a_cell, status="processing")
    job_id = job.id
    await redis_client.set(model_jobs.WORKER_ALIVE_KEY, "1", ex=90)

    full = (await client.get(url, headers=headers)).json()["data"]

    assert full["worker_alive"] is True
    assert full["job"]["id"] == job_id
    assert full["job"]["status"] == "processing"
    assert set(full["job"]) == {
        "notice",
        "id",
        "status",
        "original_name",
        "size_in",
        "created_at",
        "started_at",
        "finished_at",
        "attempts",
        "report",
        "uploaded_by_name",
        "size_out",
        "sha256",
        "v",
        "layers",
        "frame_box",
        "warning",
    }
    assert full["live"]["sha256"] == live.sha256
    assert full["live"]["byte_size"] == live.byte_size
    assert full["live"]["uploaded_by_name"] == "Тест Автор"
    assert full["live"]["confirmed_at"] is None
    assert full["live"]["confirmed_by_name"] is None


async def test_the_pending_read_is_refused_without_the_right_and_for_no_card(
    client, db, a_cell, boss, make_worker, auth_cookie
):
    worker = await make_worker("worker")

    assert (
        await client.get(pending("cell", a_cell.id), headers=auth_cookie(worker))
    ).status_code == 403
    assert (
        await client.get(pending("cell", 2_000_000_000), headers=auth_cookie(boss))
    ).status_code == 404


# --- the preview file ---------------------------------------------------------------


async def test_the_preview_is_served_only_for_a_ready_job(
    client, db, spool, a_cell, boss, auth_cookie
):
    job = await a_job(db, cell=a_cell, status="queued")
    url = f"{pending('cell', a_cell.id)}/file"

    response = await client.get(url, headers=auth_cookie(boss))

    assert response.status_code == 404
    assert response.json()["detail"] == (
        "Обробленої моделі немає — завдання ще в черзі або його видалено"
    )
    assert job.id


async def test_the_ready_preview_is_gzip_when_asked_and_plain_otherwise(
    client, db, spool, a_cell, boss, auth_cookie
):
    job = await a_job(db, cell=a_cell, status="ready")
    expected = gzip.decompress(job.content)
    url = f"{pending('cell', a_cell.id)}/file"

    zipped = await client.get(url, headers={**auth_cookie(boss), "Accept-Encoding": "gzip"})
    plain = await client.get(url, headers={**auth_cookie(boss), "Accept-Encoding": "identity"})

    assert zipped.status_code == 200
    assert zipped.headers["content-encoding"] == "gzip"
    assert zipped.headers["content-type"] == media.MODEL_CONTENT_TYPE
    assert "immutable" in zipped.headers["cache-control"]
    assert zipped.content == expected  # httpx undoes the gzip
    assert plain.status_code == 200
    assert "content-encoding" not in plain.headers
    assert plain.content == expected


async def test_a_pending_model_never_reaches_a_worker_or_a_station(
    client, db, spool, a_cell, make_worker, auth_cookie, monkeypatch
):
    """The kiosk reader reads `catalog_media`; a job is not in it."""
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "correct-horse-battery")
    await a_job(db, cell=a_cell, status="ready")
    worker = await make_worker("worker")
    kiosk = {"Cookie": f"kiosk_token={create_kiosk_token()}"}
    base = f"/api/v1/catalog/cell/{a_cell.id}/model3d"

    assert (await client.get(f"{base}/pending/file", headers=auth_cookie(worker))).status_code == (
        403
    )
    assert (await client.get(f"{base}/pending/file", headers=kiosk)).status_code == 401
    assert (await client.get(base, headers=kiosk)).status_code == 404


# --- the confirm --------------------------------------------------------------------


async def test_confirm_puts_the_result_on_the_card_and_drops_the_job(
    client, db, spool, a_cell, boss, auth_cookie
):
    cell_id, boss_name = a_cell.id, boss.full_name
    await media.store(
        db,
        owner_kind="cell",
        owner_id=cell_id,
        kind="model3d",
        prepared=media.prepare_model(A_CONNECTOR, owner_kind="cell"),
        actor_name="Тест Автор",
    )
    name = a_name()
    job = await a_job(
        db, cell=a_cell, status="ready", raw=make_glb(a_scene("Part A", "Part B")), name=name
    )
    job_id, sha256, byte_size = job.id, job.sha256, job.byte_size
    model_jobs.input_path(job_id).write_bytes(b"input kept by a failed run")
    model_jobs.step_path(job_id, 3).write_bytes(b"a pass left behind")

    response = await client.post(f"{pending('cell', cell_id)}/confirm", headers=auth_cookie(boss))

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["kind"] == "model3d"
    assert data["v"] == sha256[:16]
    assert data["byte_size"] == byte_size
    assert data["layers"] is None

    live = (
        await db.execute(
            select(
                CatalogMedia.sha256,
                CatalogMedia.uploaded_by_name,
                CatalogMedia.confirmed_by_name,
                CatalogMedia.confirmed_at,
            ).where(CatalogMedia.cell_id == cell_id, CatalogMedia.kind == "model3d")
        )
    ).one()
    assert live.sha256 == sha256
    assert live.uploaded_by_name == "Тест Завантажувач"
    assert live.confirmed_by_name == boss_name
    assert live.confirmed_at is not None

    assert await jobs_for_cell(db, cell_id) == 0
    assert spool_files(spool) == []
    [line] = await journal_lines(db, name)
    assert line.startswith(f"Підтверджено 3D-модель «{name}» для ")


async def test_a_small_upload_over_a_confirmed_model_drops_the_confirmation(
    client, db, spool, a_cell, boss, auth_cookie
):
    """The 6 MB door was confirmed by being uploaded; it inherits no «підтвердив»."""
    cell_id = a_cell.id
    await a_job(db, cell=a_cell, status="ready")
    confirmed = await client.post(f"{pending('cell', cell_id)}/confirm", headers=auth_cookie(boss))
    assert confirmed.status_code == 200, confirmed.text

    replaced = await client.post(
        f"/api/v1/catalog/cell/{cell_id}/model3d",
        files={"file": ("part.glb", make_glb(a_scene("Part C")), media.MODEL_CONTENT_TYPE)},
        headers=auth_cookie(boss),
    )

    assert replaced.status_code == 200, replaced.text
    live = (
        await db.execute(
            select(
                CatalogMedia.uploaded_by_name,
                CatalogMedia.confirmed_by_name,
                CatalogMedia.confirmed_at,
            ).where(CatalogMedia.cell_id == cell_id, CatalogMedia.kind == "model3d")
        )
    ).one()
    assert live.confirmed_by_name is None and live.confirmed_at is None
    assert live.uploaded_by_name == "Тест Завантажувач"  # the first uploader stays


async def test_confirm_carries_the_layers_of_a_pack(
    client, db, spool, a_battery, boss, auth_cookie
):
    job = await a_job(db, battery=a_battery, status="ready", raw=A_PACK)
    layers = job.layers["layers"]

    response = await client.post(
        f"{pending('battery', a_battery.id)}/confirm", headers=auth_cookie(boss)
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["layers"] == layers


@pytest.mark.parametrize(
    ("status", "code", "sentence"),
    [
        ("queued", 409, model_jobs.STILL_PROCESSING),
        ("processing", 409, model_jobs.STILL_PROCESSING),
        ("failed", 409, model_jobs.FAILED_JOB),
        (None, 404, model_jobs.NO_JOB),
    ],
    ids=["queued", "processing", "failed", "none"],
)
async def test_confirm_refuses_anything_but_a_ready_job(
    client, db, spool, a_cell, boss, auth_cookie, status, code, sentence
):
    cell_id = a_cell.id
    if status is not None:
        await a_job(db, cell=a_cell, status=status)

    response = await client.post(f"{pending('cell', cell_id)}/confirm", headers=auth_cookie(boss))

    assert response.status_code == code
    assert response.json()["detail"] == sentence
    assert await jobs_for_cell(db, cell_id) == (0 if status is None else 1)
    live = await db.scalar(
        select(func.count())
        .select_from(CatalogMedia)
        .where(CatalogMedia.cell_id == cell_id, CatalogMedia.kind == "model3d")
    )
    assert live == 0


# --- the delete ---------------------------------------------------------------------


@pytest.mark.parametrize("status", ["queued", "processing", "ready", "failed"])
async def test_delete_drops_the_job_in_any_state_with_its_files(
    client, db, spool, a_cell, boss, auth_cookie, status
):
    cell_id = a_cell.id
    name = a_name()
    job = await a_job(db, cell=a_cell, status=status, name=name)
    job_id = job.id
    model_jobs.input_path(job_id).write_bytes(A_CONNECTOR)
    model_jobs.step_path(job_id, 2).write_bytes(A_CONNECTOR)
    (spool / f"{job_id}0.in.glb").write_bytes(b"another job's file")

    response = await client.delete(pending("cell", cell_id), headers=auth_cookie(boss))

    assert response.status_code == 204
    assert await jobs_for_cell(db, cell_id) == 0
    assert spool_files(spool) == [f"{job_id}0.in.glb"]
    [line] = await journal_lines(db, name)
    assert line.startswith(f"Видалено завдання на стиснення 3D-моделі «{name}» для ")


async def test_delete_without_a_job_is_a_404(client, db, spool, a_cell, boss, auth_cookie):
    response = await client.delete(pending("cell", a_cell.id), headers=auth_cookie(boss))

    assert response.status_code == 404
    assert response.json()["detail"] == model_jobs.NO_JOB
