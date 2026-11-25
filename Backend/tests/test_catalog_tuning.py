"""Names and layers of a model's parts as data («Р-25g-a»).

The defect this batch answers: every new CAD export with a part name the code
did not know landed in «Інше», and the only repairs were a code change and a
deploy (twice in seven weeks) or a CAD re-export (the owner's answer «a» to
«В-39»). Now a director names the part on the site; the rule is a row, the
classifier reads it, and the saved file is rewritten once at publish.

What is pinned here: the rule order of the classifier (card → plant → table
→ family → material → «Інше», a plant rule never by appearance, a node rule
only on its own geometry), the stamp's keys, the idempotent restamp, the
schema's refusals, and the routes — each Ukrainian sentence verbatim, the
rights, the 409, the journal, the snapshot reset.
"""

import gzip
import hashlib
import json
import re
import struct
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError

from core import battery_layers, stage_views
from core.glb import read_glb, write_glb
from core.security import create_kiosk_token
from core.timeutils import to_kyiv
from database.models import (
    LAYER_CODES_SQL,
    AdminActionLog,
    BatteryConfig,
    CatalogMedia,
    CatalogMediaJob,
    CatalogStageView,
    PartRule,
)
from main import CONSTRAINT_MESSAGES
from services import catalog_media_service as media
from services import catalog_tuning_service as tuning
from services import model_jobs

CELL_NAME = "Cell_21700 _Sams_50S"
BINARY = bytes(range(16)) * 4


def _padded(payload: bytes, filler: bytes) -> bytes:
    return payload + filler * ((4 - len(payload) % 4) % 4)


def make_glb(gltf: dict, binary: bytes = BINARY) -> bytes:
    body = _padded(json.dumps(gltf, ensure_ascii=False).encode("utf-8"), b" ")
    chunks = struct.pack("<II", len(body), 0x4E4F534A) + body
    if binary:
        blob = _padded(binary, b"\x00")
        chunks += struct.pack("<II", len(blob), 0x004E4942) + blob
    return struct.pack("<III", 0x46546C67, 2, 12 + len(chunks)) + chunks


# A body's part: one name, None for a nameless body, or («Р-25h») a chain of
# names from the outermost group down — `("Holder", "Difference")` is a
# `Difference` body inside a group named `Holder`.
Part = str | tuple[str, ...] | None


def an_assembly(bodies: list[tuple[Part, str | None]]) -> dict:
    """The SimLab shape of the owner's exports: an axis node, the root assembly, the parts.

    One named cell first, so the assembly has a named part below it and is
    the root, not a part; then one body per `(part, material)`.
    """
    materials: list[str] = []
    nodes: list[dict] = [
        {"matrix": [1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1], "children": [1]},
        {"name": "Assembly-424", "children": []},
    ]
    meshes: list[dict] = []

    def body(part: Part, material: str | None) -> int:
        primitive: dict = {"attributes": {"POSITION": 0}, "mode": 4}
        if material is not None:
            if material not in materials:
                materials.append(material)
            primitive["material"] = materials.index(material)
        meshes.append({"primitives": [primitive]})
        nodes.append({"name": "Geom3D", "mesh": len(meshes) - 1})
        top = len(nodes) - 1
        chain = part if isinstance(part, tuple) else (part,)
        for name in reversed(chain):
            nodes.append({"name": name, "children": [top]} if name else {"children": [top]})
            top = len(nodes) - 1
        return top

    nodes[1]["children"].append(body(CELL_NAME, None))
    for part, material in bodies:
        nodes[1]["children"].append(body(part, material))

    gltf: dict = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": [0]}],
        "scene": 0,
        "nodes": nodes,
        "meshes": meshes,
        "accessors": [
            {
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0.0, 0.0, 0.0],
                "max": [0.1, 0.1, 0.1],
            }
        ],
        "buffers": [{"byteLength": len(BINARY)}],
    }
    if materials:
        gltf["materials"] = [{"name": name} for name in materials]
    return gltf


# The second export's twelve faces, two kinds, and two unknown CAD names. The
# `Difference` body sits in a holder-named group, as a CAD artefact name says
# nothing by itself («Р-25h»): the group above it puts it in «Холдер».
BODIES: list[tuple[Part, str | None]] = [
    (("Holder", "Difference"), None),
    ("Bracket 4", None),
    ("Bracket 5", None),
    ("Strip 3P", None),
    (None, "[Color I05]"),
    (None, "[Color I05]"),
    (None, "Nickel"),
]


def a_pack() -> bytes:
    return make_glb(an_assembly(BODIES))


def pids_of(classification: battery_layers.Classification, part: str) -> list[int]:
    return sorted(pid for pid, key in classification.parts.items() if key == part)


def gltf_of(content: bytes) -> dict:
    return read_glb(gzip.decompress(content)).gltf


def plant(key: str, **kwargs) -> battery_layers.RuleRow:
    return battery_layers.RuleRow(scope="plant", match_kind="name", match_key=key, **kwargs)


def card(kind: str, key: str, **kwargs) -> battery_layers.RuleRow:
    return battery_layers.RuleRow(scope="card", match_kind=kind, match_key=key, **kwargs)


def rules(*rows: battery_layers.RuleRow, sha: str | None = None) -> battery_layers.PartRules:
    return battery_layers.PartRules.from_rows(rows, geometry_sha=sha)


# --- the classifier reads rules -------------------------------------------------


class TestTheRuleOrder:
    def test_without_rules_the_reference_pack_keeps_the_doc_counts(self):
        """162 / 14 / 24 / 6 / 14 / 18 / 7 — `docs/3d-models.md`, «The layers»."""
        parts = (
            [(f"{CELL_NAME}_{n}", None) for n in range(161)]
            + [(f"Kvadrat_{n}", None) for n in range(14)]
            + [("JST XH2.54 7P", None)] * 12
            + [("od=1,7 cm id=0,7 cm", None)] * 12
            # «Р-25h»: the plates are `Difference` bodies inside a holder group;
            # the artefact name alone no longer says «Холдер».
            + [(("Holder 6S3P", "Difference"), None)] * 6
            + [("od=4,6 cm id=2,4 cm", None)] * 14
            + [(f"Insulating ring 21700#{n}", None) for n in range(18)]
            + [("Soldering", None)] * 7
        )
        gltf = an_assembly(parts)
        plain = battery_layers.classify(gltf)
        ruled = battery_layers.classify(gltf, battery_layers.NO_RULES)

        counts = {entry["code"]: entry["node_count"] for entry in plain.manifest}
        assert counts == {
            "cells": 162,
            "weld_strip": 14,
            "balancer": 24,
            "holder": 6,
            "power": 14,
            "insulation": 18,
            "solder": 7,
        }
        assert plain.assignments == ruled.assignments
        assert plain.manifest == ruled.manifest
        assert plain.by_family == 0 and plain.unresolved == []

    def test_a_card_rule_beats_a_plant_rule(self):
        gltf = an_assembly(BODIES)
        result = battery_layers.classify(
            gltf,
            rules(
                plant("Bracket 4", layer_code="holder", name_uk="Кронштейн"),
                card("name", "bracket 4", layer_code="power", name_uk="Тримач проводу"),
            ),
        )
        (pid,) = pids_of(result, "n:bracket 4")
        assert result.assignments[pid] == "power"
        assert result.names[pid] == "Тримач проводу"
        assert result.sources[pid] == battery_layers.SOURCE_RULE

    def test_a_plant_rule_beats_the_exact_table(self):
        gltf = an_assembly(BODIES)
        result = battery_layers.classify(gltf, rules(plant("Difference", layer_code="shell")))
        (pid,) = pids_of(result, "n:difference")
        assert result.assignments[pid] == "shell"

    def test_a_rule_without_a_layer_only_names_the_part(self):
        gltf = an_assembly(BODIES)
        result = battery_layers.classify(gltf, rules(plant("Difference", name_uk="Пластини")))
        (pid,) = pids_of(result, "n:difference")
        assert result.assignments[pid] == "holder"
        # «Р-25h»: the layer comes from the holder group above the artefact name.
        assert result.sources[pid] == battery_layers.SOURCE_ANCESTOR
        assert result.names[pid] == "Пластини"

    def test_an_appearance_key_in_a_plant_rule_is_ignored(self):
        """`[Color I05]` on another battery may be anything — the CAD look is no evidence."""
        gltf = an_assembly(BODIES)
        hand_written = battery_layers.RuleRow(
            scope="plant", match_kind="appearance", match_key="[Color I05]", layer_code="weld_strip"
        )
        result = battery_layers.classify(gltf, rules(hand_written))
        faces = pids_of(result, "a:[Color I05]")
        assert len(faces) == 2
        assert {result.assignments[pid] for pid in faces} == {"other"}

        mine = battery_layers.classify(
            gltf, rules(card("appearance", "[Color I05]", layer_code="weld_strip"))
        )
        assert {mine.assignments[pid] for pid in faces} == {"weld_strip"}

    def test_a_node_rule_applies_only_to_its_own_geometry(self):
        gltf = an_assembly(BODIES)
        (pid,) = pids_of(battery_layers.classify(gltf), "n:bracket 5")
        row = card("node", str(pid), layer_code="holder", media_sha="a" * 64)

        here = battery_layers.classify(gltf, rules(row, sha="a" * 64))
        elsewhere = battery_layers.classify(gltf, rules(row, sha="b" * 64))

        assert here.assignments[pid] == "holder"
        assert elsewhere.assignments[pid] == "other"

    def test_a_named_rule_puts_a_group_out_of_the_unknown_list(self):
        gltf = an_assembly(BODIES)
        before = battery_layers.classify(gltf)
        after = battery_layers.classify(gltf, rules(plant("Bracket 4", layer_code="holder")))
        assert "Bracket 4" in before.unknown_parts
        assert "Bracket 4" not in after.unknown_parts

    def test_the_strip_clone_answers_to_its_own_material(self):
        """`split_by_layer` renames `Nickel` to `Nickel (weld_strip)` in the stored file."""
        gltf = an_assembly([(None, "Nickel")])
        gltf["materials"][0]["name"] = "Nickel (weld_strip)"
        result = battery_layers.classify(gltf)
        (pid,) = pids_of(result, "a:Nickel")
        assert result.assignments[pid] == "weld_strip"


# --- the stamp ------------------------------------------------------------------


def mesh_nodes(gltf: dict) -> list[dict]:
    return [node for node in gltf["nodes"] if "mesh" in node]


class TestTheStamp:
    def test_every_mesh_node_carries_layer_part_pid_and_name(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        gltf = gltf_of(prepared.content)
        for index, node in enumerate(gltf["nodes"]):
            if "mesh" not in node:
                continue
            extras = node["extras"]
            assert set(extras) >= {"layer", "part", "pid", "name_uk"}
            assert extras["pid"] == index
            assert isinstance(extras["layer"], str) and isinstance(extras["part"], str)

    def test_the_name_falls_back_to_the_layer_label(self):
        labels = {"holder": "Пластини холдера"}
        prepared = media.prepare_model(
            a_pack(), owner_kind="battery", inputs=media.StampInputs(labels=labels)
        )
        gltf = gltf_of(prepared.content)
        by_layer = {node["extras"]["layer"]: node["extras"]["name_uk"] for node in mesh_nodes(gltf)}
        assert by_layer["holder"] == "Пластини холдера"
        assert by_layer["cells"] == "Комірки 21700"
        manifest = {entry["code"]: entry["label_uk"] for entry in gltf["extras"]["layers"]}
        assert manifest["holder"] == "Пластини холдера"

    def test_the_manifest_keeps_its_keys_and_types(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        for entry in prepared.layers or []:
            assert set(entry) - {"unknown_parts"} == {"code", "label_uk", "node_count"}
            assert isinstance(entry["node_count"], int)
        other = (prepared.layers or [])[-1]
        assert other["code"] == "other" and isinstance(other["unknown_parts"], list)

    def test_two_nameless_bodies_of_the_same_materials_share_one_part(self):
        gltf = gltf_of(media.prepare_model(a_pack(), owner_kind="battery").content)
        faces = [n for n in mesh_nodes(gltf) if n["extras"]["part"] == "a:[Color I05]"]
        assert len(faces) == 2

    def test_the_effective_stage_views_are_stamped_with_and_without_rows(self):
        # «Р-25g-c»: every battery stamp carries all four effective views.
        bare = media.prepare_model(a_pack(), owner_kind="battery")
        assert gltf_of(bare.content)["extras"]["stage_views"] == stage_views.effective({})
        saved = {"soldering": {"insulation": "shown", "cells": "hidden"}}
        prepared = media.prepare_model(
            a_pack(), owner_kind="battery", inputs=media.StampInputs(views=saved)
        )
        stamped = gltf_of(prepared.content)["extras"]["stage_views"]
        assert list(stamped) == list(stage_views.STAGES)
        assert stamped["soldering"]["insulation"] == "shown"
        assert stamped["soldering"]["cells"] == "hidden"
        assert stamped["welding"] == dict(stage_views.DEFAULTS["welding"])
        again = media.prepare_model(
            a_pack(), owner_kind="battery", inputs=media.StampInputs(views=saved)
        )
        assert again.content == prepared.content and again.sha256 == prepared.sha256
        assert bare.sha256 != prepared.sha256

    def test_a_cell_carries_no_stage_views(self):
        prepared = media.prepare_model(a_pack(), owner_kind="cell")
        assert "stage_views" not in gltf_of(prepared.content)["extras"]

    def test_a_restamp_with_a_saved_view_moves_the_sha_and_twice_is_the_same(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        inputs = media.StampInputs(views={"welding": {"holder": "hidden"}})
        once = media.restamp(prepared.content, inputs=inputs)
        twice = media.restamp(once.content, inputs=inputs)
        assert once.sha256 != prepared.sha256
        assert (once.content, once.sha256) == (twice.content, twice.sha256)
        assert gltf_of(once.content)["extras"]["stage_views"]["welding"]["holder"] == "hidden"

    def test_an_old_file_without_the_keys_gets_them(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        glb = read_glb(gzip.decompress(prepared.content))
        for node in mesh_nodes(glb.gltf):
            node["extras"] = {"layer": node["extras"]["layer"]}
        from core.glb import write_glb

        old = gzip.compress(write_glb(glb), mtime=0)
        restamped = media.restamp(old, inputs=media.NO_STAMP_INPUTS)
        assert restamped.sha256 == prepared.sha256
        for node in mesh_nodes(gltf_of(restamped.content)):
            assert {"part", "pid", "name_uk"} <= set(node["extras"])


# --- the restamp ----------------------------------------------------------------


class TestTheRestamp:
    def test_twice_gives_the_same_bytes_and_sha(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        inputs = media.StampInputs(rows=(plant("Bracket 4", name_uk="Кронштейн"),))
        once = media.restamp(prepared.content, inputs=inputs)
        twice = media.restamp(once.content, inputs=inputs)
        assert once.content == twice.content
        assert once.sha256 == twice.sha256

    def test_only_the_stamps_extras_change(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        inputs = media.StampInputs(rows=(plant("Bracket 4", layer_code="holder", name_uk="Кр"),))
        before = read_glb(gzip.decompress(prepared.content))
        after = read_glb(gzip.decompress(media.restamp(prepared.content, inputs=inputs).content))

        assert after.bin == before.bin
        for key in ("meshes", "accessors", "materials", "buffers", "scenes", "asset"):
            assert after.gltf.get(key) == before.gltf.get(key), key

        def bare(nodes: list[dict]) -> list[dict]:
            return [{k: v for k, v in node.items() if k != "extras"} for node in nodes]

        assert bare(after.gltf["nodes"]) == bare(before.gltf["nodes"])
        assert after.gltf["extras"]["frame_box"] == before.gltf["extras"]["frame_box"]

    def test_a_rule_change_is_a_new_sha_and_no_change_is_the_same(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        same = media.restamp(prepared.content, inputs=media.NO_STAMP_INPUTS)
        moved = media.restamp(
            prepared.content,
            inputs=media.StampInputs(rows=(plant("Bracket 4", layer_code="holder"),)),
        )
        assert same.sha256 == prepared.sha256
        assert same.content == prepared.content
        assert moved.sha256 != prepared.sha256
        assert moved.other_before != moved.other_after


# --- the schema -----------------------------------------------------------------


@pytest.mark.db
class TestTheSchema:
    async def refused(self, db, constraint: str, sql: str, **params) -> None:
        with pytest.raises(IntegrityError, match=constraint):
            async with db.begin_nested():
                await db.execute(sa_text(sql), params)
        assert CONSTRAINT_MESSAGES[constraint]

    async def test_the_checks_bite(self, db):
        battery = BatteryConfig(name=f"PRO-TUNE-{uuid.uuid4().hex[:6].upper()}")
        db.add(battery)
        await db.flush()
        insert = (
            "INSERT INTO part_rules (scope, battery_id, match_kind, match_key, media_sha, "
            "layer_code, name_uk, created_by_name) VALUES ({})"
        )
        bid = battery.id
        await self.refused(
            db,
            "ck_part_rules_scope",
            insert.format(f"'plant', {bid}, 'name', 'x', NULL, NULL, 'a', 'T'"),
        )
        await self.refused(
            db,
            "ck_part_rules_scope",
            insert.format("'card', NULL, 'name', 'x', NULL, NULL, 'a', 'T'"),
        )
        await self.refused(
            db,
            "ck_part_rules_card_only_kinds",
            insert.format("'plant', NULL, 'appearance', '[Color I05]', NULL, NULL, 'a', 'T'"),
        )
        await self.refused(
            db,
            "ck_part_rules_layer_code",
            insert.format("'plant', NULL, 'name', 'x', NULL, 'heat_shrink', NULL, 'T'"),
        )
        await self.refused(
            db,
            "ck_part_rules_name_uk",
            insert.format(f"'plant', NULL, 'name', 'x', NULL, NULL, '{'я' * 61}', 'T'"),
        )
        await self.refused(
            db,
            "ck_part_rules_media_sha",
            insert.format(f"'card', {bid}, 'node', '5', NULL, 'holder', NULL, 'T'"),
        )
        await self.refused(
            db,
            "ck_part_rules_retired",
            "INSERT INTO part_rules (scope, match_kind, match_key, name_uk, created_by_name, "
            "retired_at) VALUES ('plant', 'name', 'x', 'a', 'T', now())",
        )

    async def test_one_live_rule_per_key_until_it_is_retired(self, db):
        live = (
            "INSERT INTO part_rules (scope, match_kind, match_key, name_uk, state, "
            "created_by_name) VALUES ('plant', 'name', 'tuning-key', 'Назва', 'live', 'T')"
        )
        await db.execute(sa_text(live))
        await self.refused(db, "uq_part_rules_key", live)
        await db.execute(
            sa_text(
                "UPDATE part_rules SET retired_at = now(), retired_by_name = 'T' "
                "WHERE match_key = 'tuning-key'"
            )
        )
        await db.execute(sa_text(live))

    async def test_the_nine_labels_are_seeded(self, db):
        rows = dict((await db.execute(sa_text("SELECT code, label_uk FROM layer_labels"))).all())
        assert {code: rows[code] for code in rows} == {
            layer.code: layer.label_uk for layer in battery_layers.LAYERS
        }

    async def test_a_stage_view_names_the_nine_and_three_states(self, db):
        battery = BatteryConfig(name=f"PRO-TUNE-{uuid.uuid4().hex[:6].upper()}")
        db.add(battery)
        await db.flush()
        insert = (
            "INSERT INTO catalog_stage_views (battery_id, stage, layers, updated_by_name) "
            "VALUES (:battery, :stage, CAST(:layers AS jsonb), 'T')"
        )
        bad = [
            ("ck_catalog_stage_views_stage", "packing", '{"cells": "shown"}'),
            ("ck_catalog_stage_views_layers", "welding", '{"cells": "faded"}'),
            ("ck_catalog_stage_views_layers", "welding", '{"glue": "shown"}'),
        ]
        for constraint, stage, layers in bad:
            await self.refused(
                db, constraint, insert, battery=battery.id, stage=stage, layers=layers
            )
        good = '{"cells": "shown", "holder": "ghost"}'
        await db.execute(
            sa_text(insert), {"battery": battery.id, "stage": "welding", "layers": good}
        )

    def test_the_nine_codes_are_the_classifiers(self):
        codes = re.findall(r"'([a-z_]+)'", LAYER_CODES_SQL)
        assert tuple(codes) == tuple(layer.code for layer in battery_layers.LAYERS)


# --- the routes -----------------------------------------------------------------


async def a_card_with_a_model(db) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-6S3P-21700-50S-{uuid.uuid4().hex[:4].upper()}")
    db.add(battery)
    await db.flush()
    await media.store(
        db,
        owner_kind="battery",
        owner_id=battery.id,
        kind="model3d",
        prepared=media.prepare_model(a_pack(), owner_kind="battery"),
        actor_name="Тест Завантажувач",
    )
    return battery


def tuning_url(battery_id: int) -> str:
    return f"/api/v1/catalog/battery/{battery_id}/model3d/tuning"


async def journal(db, needle: str) -> list[str]:
    rows = await db.scalars(
        select(AdminActionLog.description).where(
            AdminActionLog.action_type == "Каталог", AdminActionLog.description.contains(needle)
        )
    )
    return list(rows.all())


@pytest.fixture
async def boss(make_worker):
    return await make_worker("super_admin", full_name="Тест Директор")


@pytest.mark.db
class TestTheRights:
    async def test_a_worker_without_the_right_is_refused(
        self, client, db, make_worker, auth_cookie
    ):
        battery = await a_card_with_a_model(db)
        worker = await make_worker("worker")
        assert (
            await client.get(tuning_url(battery.id), headers=auth_cookie(worker))
        ).status_code == 403
        put = await client.put(
            f"{tuning_url(battery.id)}/rules",
            json={"match_kind": "name", "match_key": "bracket 4", "name_uk": "Кронштейн"},
            headers=auth_cookie(worker),
        )
        assert put.status_code == 403
        labels = await client.get("/api/v1/catalog/layer-labels", headers=auth_cookie(worker))
        assert labels.status_code == 403

    async def test_a_station_reads_nothing_new(self, client, db, monkeypatch):
        monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "correct-horse-battery")
        battery = await a_card_with_a_model(db)
        kiosk = {"Cookie": f"kiosk_token={create_kiosk_token()}"}
        assert (await client.get(tuning_url(battery.id))).status_code == 401
        assert (await client.get(tuning_url(battery.id), headers=kiosk)).status_code == 401
        assert (await client.get("/api/v1/catalog/part-rules", headers=kiosk)).status_code == 401

    async def test_a_cell_has_no_tuning(self, client, db, boss, auth_cookie):
        response = await client.get(
            "/api/v1/catalog/cell/1/model3d/tuning", headers=auth_cookie(boss)
        )
        assert response.status_code == 422
        assert response.json()["detail"] == tuning.NOT_A_BATTERY


@pytest.mark.db
class TestTheDraft:
    async def put(self, client, battery_id, headers, **body):
        return await client.put(f"{tuning_url(battery_id)}/rules", json=body, headers=headers)

    @pytest.mark.parametrize(
        ("name", "sentence"),
        [
            ("   ", "Назва порожня — напишіть, що це за деталь"),
            ("Площадка сварки ы", "Назва містить російську літеру «ы» — напишіть українською"),
            ("я" * 61, "Назва довша за 60 символів (61) — скоротіть її"),
        ],
        ids=["empty", "russian", "61"],
    )
    async def test_a_bad_name_is_refused_with_its_sentence(
        self, client, db, boss, auth_cookie, name, sentence
    ):
        battery = await a_card_with_a_model(db)
        response = await self.put(
            client,
            battery.id,
            auth_cookie(boss),
            match_kind="name",
            match_key="Bracket 4",
            name_uk=name,
        )
        assert response.status_code == 422
        assert response.json()["detail"] == sentence

    async def test_one_name_for_two_groups_is_refused(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        first = await self.put(
            client,
            battery.id,
            auth_cookie(boss),
            match_kind="name",
            match_key="Bracket 4",
            name_uk="Майданчик",
            layer_code="weld_strip",
        )
        assert first.status_code == 200, first.text
        second = await self.put(
            client,
            battery.id,
            auth_cookie(boss),
            match_kind="name",
            match_key="Bracket 5",
            name_uk="майданчик",
        )
        assert second.status_code == 422
        assert second.json()["detail"] == (
            "Назва «Майданчик» вже є у цій моделі (шар «Нікелева стрічка»). "
            "Оберіть іншу — або перенесіть деталь у ту саму групу"
        )

    async def test_a_name_rule_is_the_plants_unless_narrowed(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        wide = await self.put(
            client,
            battery.id,
            auth_cookie(boss),
            match_kind="name",
            match_key="Bracket 4",
            name_uk="Кронштейн",
        )
        narrow = await self.put(
            client,
            battery.id,
            auth_cookie(boss),
            match_kind="name",
            match_key="Bracket 5",
            name_uk="Тримач",
            card_only=True,
        )
        look = await self.put(
            client,
            battery.id,
            auth_cookie(boss),
            match_kind="appearance",
            match_key="[Color I05]",
            name_uk="Майданчик зварювання",
        )
        assert wide.json()["data"]["scope"] == "plant"
        assert wide.json()["data"]["battery_id"] is None
        assert wide.json()["data"]["match_key"] == "bracket 4"
        assert narrow.json()["data"]["scope"] == "card"
        assert look.json()["data"]["scope"] == "card"
        assert look.json()["data"]["state"] == "draft"

    async def test_each_action_is_journaled_at_once(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        response = await self.put(
            client,
            battery.id,
            auth_cookie(boss),
            match_kind="appearance",
            match_key="[Color I05]",
            name_uk="Майданчик зварювання",
            layer_code="weld_strip",
        )
        assert response.status_code == 200, response.text
        lines = await journal(db, battery.name)
        assert (
            f"{battery.name}, деталь «без назви ([Color I05])» ×2: назва «Інше» → «Майданчик зварювання»"
            in lines
        )
        assert (
            f"{battery.name}, деталь «без назви ([Color I05])» ×2: шар «Інше» → «Нікелева стрічка»"
            in lines
        )

    async def test_a_replaced_draft_is_retired_never_deleted(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        first = await self.put(
            client,
            battery.id,
            headers,
            match_kind="name",
            match_key="Bracket 4",
            name_uk="Кронштейн",
            card_only=True,
        )
        second = await self.put(
            client,
            battery.id,
            headers,
            match_kind="name",
            match_key="Bracket 4",
            name_uk="Тримач",
            card_only=True,
        )
        assert second.status_code == 200
        old = await db.get(PartRule, first.json()["data"]["id"])
        await db.refresh(old)
        assert old.retired_at is not None and old.retired_by_name == "Тест Директор"

        retire = await client.post(
            f"{tuning_url(battery.id)}/rules/{second.json()['data']['id']}/retire", headers=headers
        )
        assert retire.status_code == 200
        assert retire.json()["data"]["retired_at"] is not None
        rows = (await db.scalars(select(PartRule).where(PartRule.battery_id == battery.id))).all()
        assert len(rows) == 2
        assert await journal(db, "чернетку знято")

    async def test_the_state_lists_groups_marks_and_drafts(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        await self.put(
            client,
            battery.id,
            headers,
            match_kind="name",
            match_key="Bracket 4",
            layer_code="holder",
        )
        state = (await client.get(tuning_url(battery.id), headers=headers)).json()["data"]
        groups = {group["part"]: group for group in state["groups"]}
        assert groups["a:[Color I05]"]["mark"] == "unnamed"
        assert groups["a:[Color I05]"]["count"] == 2
        assert groups["n:bracket 5"]["mark"] == "unrecognised"
        assert groups["n:strip 3p"]["mark"] == "guessed"
        assert groups["n:strip 3p"]["guessed_word"] == "strip"
        assert groups["n:difference"]["mark"] is None
        assert state["draft_count"] == 1
        diff = state["drafts"][0]["diff"]
        assert diff["before"]["layer"] == "other" and diff["after"]["layer"] == "holder"
        assert state["base_v"] == state["live"]["v"]
        assert state["stale"] is False


@pytest.mark.db
class TestThePublish:
    async def test_a_stale_base_is_refused_with_the_time(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        row = (
            await db.scalars(select(CatalogMedia).where(CatalogMedia.battery_id == battery.id))
        ).one()
        response = await client.post(
            f"{tuning_url(battery.id)}/publish",
            json={"base_v": "0" * 16},
            headers=auth_cookie(boss),
        )
        assert response.status_code == 409
        at = to_kyiv(row.updated_at).strftime("%H:%M")
        assert response.json()["detail"] == (
            f"Модель змінили, поки ви налаштовували (Тест Завантажувач о {at}). "
            "Оновіть сторінку — ваші чернетки збережено"
        )

    async def test_publish_makes_drafts_live_and_a_new_version(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        state = (await client.get(tuning_url(battery.id), headers=headers)).json()["data"]
        for key in ("Bracket 4", "Bracket 5"):
            response = await client.put(
                f"{tuning_url(battery.id)}/rules",
                json={
                    "match_kind": "name",
                    "match_key": key,
                    "layer_code": "holder",
                    "card_only": True,
                },
                headers=headers,
            )
            assert response.status_code == 200, response.text

        published = await client.post(
            f"{tuning_url(battery.id)}/publish", json={"base_v": state["base_v"]}, headers=headers
        )
        assert published.status_code == 200, published.text
        answer = published.json()["data"]
        assert answer["changed"] is True and answer["published"] == 2
        assert answer["v"] != state["base_v"]
        assert await journal(db, f"{battery.name}: показано на столах: 2 зміни")

        versions = await media.versions_for(db, "battery", [battery.id])
        assert versions[battery.id]["model3d"] == answer["v"]
        live = (await db.scalars(select(PartRule).where(PartRule.battery_id == battery.id))).all()
        assert {rule.state for rule in live} == {"live"}

        again = await client.post(
            f"{tuning_url(battery.id)}/publish", json={"base_v": answer["v"]}, headers=headers
        )
        assert again.json()["data"] == {
            "v": answer["v"],
            "changed": False,
            "published": 0,
            "thumb_reset": False,
        }

    async def test_the_snapshot_resets_only_when_other_changes(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        row = (
            await db.scalars(select(CatalogMedia).where(CatalogMedia.battery_id == battery.id))
        ).one()
        row.thumb, row.thumb_sha256 = b"webp", "b" * 64
        await db.flush()

        async def publish_one(**body) -> dict:
            v = (await client.get(tuning_url(battery.id), headers=headers)).json()["data"]["base_v"]
            put = await client.put(f"{tuning_url(battery.id)}/rules", json=body, headers=headers)
            assert put.status_code == 200, put.text
            done = await client.post(
                f"{tuning_url(battery.id)}/publish", json={"base_v": v}, headers=headers
            )
            assert done.status_code == 200, done.text
            return done.json()["data"]

        named = await publish_one(
            match_kind="name", match_key="Difference", name_uk="Пластини", card_only=True
        )
        await db.refresh(row)
        assert named["changed"] is True and named["thumb_reset"] is False
        assert row.thumb == b"webp"

        moved = await publish_one(
            match_kind="name", match_key="Bracket 4", layer_code="holder", card_only=True
        )
        await db.refresh(row)
        assert moved["thumb_reset"] is True
        assert row.thumb is None and row.thumb_sha256 is None

        stamped = gltf_of(row.content)
        names = {n["extras"]["part"]: n["extras"]["name_uk"] for n in mesh_nodes(stamped)}
        assert names["n:difference"] == "Пластини"


@pytest.mark.db
class TestThePlantDictionary:
    async def test_labels_are_read_renamed_and_journaled(self, client, db, boss, auth_cookie):
        headers = auth_cookie(boss)
        listed = await client.get("/api/v1/catalog/layer-labels", headers=headers)
        assert [row["code"] for row in listed.json()["data"]] == list(tuning.LAYER_CODES)

        renamed = await client.put(
            "/api/v1/catalog/layer-labels/weld_strip", json={"label_uk": "Нікель"}, headers=headers
        )
        assert renamed.status_code == 200
        assert await journal(db, "Підпис шару «Нікелева стрічка» → «Нікель»")

        too_long = await client.put(
            "/api/v1/catalog/layer-labels/weld_strip", json={"label_uk": "я" * 41}, headers=headers
        )
        assert too_long.json()["detail"] == "Підпис довший за 40 символів (41) — скоротіть його"
        unknown = await client.put(
            "/api/v1/catalog/layer-labels/glue", json={"label_uk": "Клей"}, headers=headers
        )
        assert unknown.status_code == 404

    async def test_a_plant_rule_is_listed_and_retired_not_deleted(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        made = await client.put(
            f"{tuning_url(battery.id)}/rules",
            json={"match_kind": "name", "match_key": "Bracket 4", "name_uk": "Кронштейн"},
            headers=headers,
        )
        rule_id = made.json()["data"]["id"]
        listed = await client.get("/api/v1/catalog/part-rules", headers=headers)
        assert rule_id in [row["id"] for row in listed.json()["data"]]

        retired = await client.post(f"/api/v1/catalog/part-rules/{rule_id}/retire", headers=headers)
        assert retired.status_code == 200, retired.text
        again = await client.post(f"/api/v1/catalog/part-rules/{rule_id}/retire", headers=headers)
        assert again.status_code == 409
        assert await db.get(PartRule, rule_id) is not None


@pytest.mark.db
class TestTheConfirm:
    async def a_ready_job(self, db, battery: BatteryConfig) -> CatalogMediaJob:
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        job = CatalogMediaJob(
            battery_id=battery.id,
            status="ready",
            size_in=len(a_pack()),
            original_name="pack.glb",
            uploaded_by_name="Тест Завантажувач",
            attempts=1,
            started_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
            content=prepared.content,
            byte_size=prepared.byte_size,
            sha256=prepared.sha256,
            report=dict(prepared.report),
            layers={"layers": prepared.layers},
            frame_box=prepared.frame_box,
        )
        db.add(job)
        await db.flush()
        return job

    async def a_bare_card(self, db) -> BatteryConfig:
        battery = BatteryConfig(name=f"PRO-6S3P-21700-50S-{uuid.uuid4().hex[:4].upper()}")
        db.add(battery)
        await db.flush()
        return battery

    async def test_nothing_changed_keeps_the_workers_sha(self, db):
        battery = await self.a_bare_card(db)
        job = await self.a_ready_job(db, battery)
        sha = job.sha256
        row = await model_jobs.confirm(
            db, owner_kind="battery", owner_id=battery.id, actor_name="Тест Директор"
        )
        assert row.sha256 == sha

    async def test_a_rule_added_while_it_waited_is_on_the_card(self, db):
        battery = await self.a_bare_card(db)
        job = await self.a_ready_job(db, battery)
        sha = job.sha256
        db.add(
            PartRule(
                scope="card",
                battery_id=battery.id,
                match_kind="name",
                match_key="bracket 4",
                layer_code="holder",
                name_uk="Кронштейн",
                state="live",
                created_by_name="Тест",
            )
        )
        await db.flush()
        row = await model_jobs.confirm(
            db, owner_kind="battery", owner_id=battery.id, actor_name="Тест Директор"
        )
        assert row.sha256 != sha
        stamped = mesh_nodes(gltf_of(row.content))
        names = {node["extras"]["part"]: node["extras"]["name_uk"] for node in stamped}
        assert names["n:bracket 4"] == "Кронштейн"
        assert {
            node["extras"]["layer"] for node in stamped if node["extras"]["part"] == "n:bracket 4"
        } == {"holder"}


# --- «Р-25g-b»: tuning a processed model before «Підтвердити» -----------------------
#
# The plant on 11.11.2026: no confirmed model, and one processed model waiting
# since 30.10 whose bytes carry `extras.layer` and no `part` / `pid` — it was
# processed before «Р-25g-a». `tuning_state` and `put_rule` read only the
# confirmed row, so that model could not be tuned at all.


def an_old_result(bodies=BODIES, binary: bytes = BINARY) -> tuple[bytes, int, str]:
    """A worker's result from before «Р-25g-a»: `extras.layer` only — (gzip, size, sha)."""
    from core.glb import write_glb

    prepared = media.prepare_model(make_glb(an_assembly(bodies), binary), owner_kind="battery")
    glb = read_glb(gzip.decompress(prepared.content))
    for node in mesh_nodes(glb.gltf):
        node["extras"] = {"layer": node["extras"]["layer"]}
    raw = write_glb(glb)
    return gzip.compress(raw, compresslevel=9, mtime=0), len(raw), hashlib.sha256(raw).hexdigest()


async def a_bare_card(db) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-6S3P-21700-50S-{uuid.uuid4().hex[:4].upper()}")
    db.add(battery)
    await db.flush()
    return battery


async def a_job_of(
    db, battery: BatteryConfig, status: str = "ready", result=None
) -> CatalogMediaJob:
    """A job in any state; a ready one carries `result` (default: an old result of BODIES)."""
    now = datetime.now(UTC)
    job = CatalogMediaJob(
        battery_id=battery.id,
        status=status,
        size_in=1_000,
        original_name="6S3P_EVE50E.glb",
        uploaded_by_name="Тест Завантажувач",
        attempts=0 if status == "queued" else 1,
        report={"precheck": {"triangles": 4, "mesh_nodes": 1}},
        started_at=None if status == "queued" else now,
        finished_at=now if status in ("ready", "failed") else None,
    )
    if status == "ready":
        content, size, sha = result or an_old_result()
        job.content, job.byte_size, job.sha256 = content, size, sha
    if status == "failed":
        job.report = {"refusal": "Інструмент стиснення відмовив на кроці «WebP»: error"}
    db.add(job)
    await db.flush()
    return job


def confirm_url(battery_id: int) -> str:
    return f"/api/v1/catalog/battery/{battery_id}/model3d/pending/confirm"


async def pending_state(client, battery_id: int, headers) -> dict:
    response = await client.get(f"{tuning_url(battery_id)}?subject=pending", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def put_rule(client, battery_id: int, headers, **body):
    return await client.put(f"{tuning_url(battery_id)}/rules", json=body, headers=headers)


async def rules_of(db, battery: BatteryConfig) -> list[PartRule]:
    """The card's rules and the plant's «bracket 4», not retired."""
    rows = await db.scalars(
        select(PartRule).where(
            PartRule.retired_at.is_(None),
            (PartRule.battery_id == battery.id) | (PartRule.match_key == "bracket 4"),
        )
    )
    return list(rows.all())


async def the_stored(db, battery: BatteryConfig) -> CatalogMedia:
    return (
        await db.scalars(select(CatalogMedia).where(CatalogMedia.battery_id == battery.id))
    ).one()


@pytest.mark.db
class TestThePendingSubject:
    async def test_a_file_without_part_or_pid_is_tuned_from_its_cad_names(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_bare_card(db)
        job = await a_job_of(db, battery)
        assert all("part" not in n["extras"] for n in mesh_nodes(gltf_of(job.content)))

        state = await pending_state(client, battery.id, auth_cookie(boss))

        assert state["subject"] == "pending"
        assert state["live"] is None
        assert state["stale"] is False
        assert state["base_v"] == job.sha256[:16]
        assert state["pending"] == {
            "job_id": job.id,
            "v": job.sha256[:16],
            "original_name": "6S3P_EVE50E.glb",
            "size_out": job.byte_size,
            "finished_at": job.finished_at.isoformat(),
            "uploaded_by_name": "Тест Завантажувач",
        }
        groups = {group["part"]: group for group in state["groups"]}
        assert groups["a:[Color I05]"]["mark"] == "unnamed"
        assert groups["a:[Color I05]"]["count"] == 2
        assert groups["n:bracket 5"]["mark"] == "unrecognised"
        assert groups["n:strip 3p"]["mark"] == "guessed"
        assert groups["n:difference"]["layer"] == "holder"
        for group in state["groups"]:
            assert (group["draft"], group["was"], group["members"]) == (False, None, [])

    async def test_beside_a_confirmed_model_the_live_block_is_the_tables(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_card_with_a_model(db)
        job = await a_job_of(db, battery)
        state = await pending_state(client, battery.id, auth_cookie(boss))
        assert state["live"] is not None
        assert state["base_v"] == job.sha256[:16] != state["live"]["v"]

        live = (await client.get(tuning_url(battery.id), headers=auth_cookie(boss))).json()
        assert live["data"]["subject"] == "live" and live["data"]["pending"] is None
        assert live["data"]["base_v"] == live["data"]["live"]["v"]

    @pytest.mark.parametrize("status", ["queued", "processing", "failed", None])
    async def test_no_ready_job_is_a_404_that_says_reload(
        self, client, db, boss, auth_cookie, status
    ):
        battery = await a_card_with_a_model(db)
        if status is not None:
            await a_job_of(db, battery, status=status)
        response = await client.get(
            f"{tuning_url(battery.id)}?subject=pending", headers=auth_cookie(boss)
        )
        assert response.status_code == 404
        assert response.json()["detail"] == "Обробленої моделі немає — оновіть сторінку"
        put = await put_rule(
            client,
            battery.id,
            auth_cookie(boss),
            match_kind="name",
            match_key="Bracket 4",
            name_uk="Кронштейн",
            subject="pending",
        )
        assert put.status_code == 404
        assert put.json()["detail"] == tuning.NO_PENDING


@pytest.mark.db
class TestARuleOnThePendingFile:
    async def test_the_part_must_be_in_the_file_being_tuned(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)  # BODIES — has «Bracket 5»
        await a_job_of(db, battery, result=an_old_result([("Bracket 7", None)]))
        headers = auth_cookie(boss)

        def body(key: str, subject: str) -> dict:
            return {
                "match_kind": "name",
                "match_key": key,
                "layer_code": "holder",
                "card_only": True,
                "subject": subject,
            }

        only_live = await put_rule(client, battery.id, headers, **body("Bracket 5", "pending"))
        only_pending = await put_rule(client, battery.id, headers, **body("Bracket 7", "live"))
        assert only_live.status_code == only_pending.status_code == 422
        assert only_live.json()["detail"] == only_pending.json()["detail"] == tuning.NO_SUCH_PART

        made = await put_rule(client, battery.id, headers, **body("Bracket 7", "pending"))
        assert made.status_code == 200, made.text
        # The draft is the card's, not the file's: the confirmed model's screen
        # lists the same row (with no diff — that file has no such part).
        live = (await client.get(tuning_url(battery.id), headers=headers)).json()["data"]
        assert [d["id"] for d in live["drafts"]] == [made.json()["data"]["id"]]
        assert live["drafts"][0]["diff"] is None

    async def test_a_node_rule_is_pinned_to_the_pending_geometry(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_card_with_a_model(db)
        await a_job_of(db, battery, result=an_old_result(binary=bytes(reversed(BINARY))))
        headers = auth_cookie(boss)
        pending = await pending_state(client, battery.id, headers)
        live = (await client.get(tuning_url(battery.id), headers=headers)).json()["data"]
        assert pending["geometry_sha"] != live["geometry_sha"]
        (pid,) = next(g["pids"] for g in pending["groups"] if g["part"] == "n:bracket 5")

        def node(sha: str) -> dict:
            return {
                "match_kind": "node",
                "match_key": str(pid),
                "media_sha": sha,
                "layer_code": "holder",
                "subject": "pending",
            }

        wrong = await put_rule(client, battery.id, headers, **node(live["geometry_sha"]))
        assert wrong.status_code == 409
        assert wrong.json()["detail"] == tuning.OTHER_FILE
        right = await put_rule(client, battery.id, headers, **node(pending["geometry_sha"]))
        assert right.status_code == 200, right.text
        assert right.json()["data"]["media_sha"] == pending["geometry_sha"]


TODAYS_GROUP_KEYS = {
    "part",
    "cad_name",
    "count",
    "pids",
    "layer",
    "layer_label",
    "name_uk",
    "mark",
    "guessed_word",
    "match_kind",
    "match_key",
}


@pytest.mark.db
class TestTheDraftedGroups:
    """`groups` is the tree as it will be once the drafts are live («Р-25g-b»)."""

    async def test_without_drafts_the_groups_are_todays_plus_three_keys(
        self, client, db, boss, auth_cookie
    ):
        """No node rule, no draft: every row is its parts' shared value, as before."""
        battery = await a_card_with_a_model(db)
        state = (await client.get(tuning_url(battery.id), headers=auth_cookie(boss))).json()
        classified = battery_layers.classify(gltf_of((await the_stored(db, battery)).content))
        for group in state["data"]["groups"]:
            assert set(group) == TODAYS_GROUP_KEYS | {"draft", "was", "members", "reasons"}
            assert (group["draft"], group["was"], group["members"]) == (False, None, [])
            assert group["pids"] == pids_of(classified, group["part"])
            assert group["layer"] == classified.assignments[group["pids"][0]]

    async def test_a_name_draft_clears_unnamed_and_a_layer_draft_moves_the_group(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        named = await put_rule(
            client,
            battery.id,
            headers,
            match_kind="appearance",
            match_key="[Color I05]",
            name_uk="Майданчик зварювання",
        )
        moved = await put_rule(
            client,
            battery.id,
            headers,
            match_kind="name",
            match_key="Bracket 4",
            layer_code="holder",
            card_only=True,
        )
        assert named.status_code == moved.status_code == 200

        state = (await client.get(tuning_url(battery.id), headers=headers)).json()["data"]
        groups = {group["part"]: group for group in state["groups"]}
        faces = groups["a:[Color I05]"]
        assert faces["name_uk"] == "Майданчик зварювання"
        assert faces["mark"] != "unnamed"
        assert faces["draft"] is True
        assert faces["was"] == {"layer": "other", "layer_label": "Інше", "name_uk": "Інше"}
        bracket = groups["n:bracket 4"]
        assert (bracket["layer"], bracket["layer_label"]) == ("holder", "Холдер")
        assert bracket["was"]["layer"] == "other" and bracket["draft"] is True
        assert groups["n:bracket 5"]["draft"] is False and groups["n:bracket 5"]["was"] is None
        diffs = {d["diff"]["part"]: d["diff"] for d in state["drafts"]}
        assert diffs["n:bracket 4"]["pids"] == bracket["pids"]
        assert diffs["a:[Color I05]"]["pids"] == faces["pids"]

    async def test_a_rule_on_one_of_eight_parts_is_a_member_and_the_row_keeps_the_rest(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_bare_card(db)
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="model3d",
            prepared=media.prepare_model(
                make_glb(an_assembly([(None, "[Color I05]")] * 8)), owner_kind="battery"
            ),
            actor_name="Тест Завантажувач",
        )
        headers = auth_cookie(boss)
        state = (await client.get(tuning_url(battery.id), headers=headers)).json()["data"]
        faces = next(g for g in state["groups"] if g["part"] == "a:[Color I05]")
        assert faces["count"] == 8
        one = faces["pids"][3]
        put = await put_rule(
            client,
            battery.id,
            headers,
            match_kind="node",
            match_key=str(one),
            media_sha=state["geometry_sha"],
            name_uk="Майданчик",
        )
        assert put.status_code == 200, put.text

        state = (await client.get(tuning_url(battery.id), headers=headers)).json()["data"]
        faces = next(g for g in state["groups"] if g["part"] == "a:[Color I05]")
        assert (faces["layer"], faces["name_uk"], faces["mark"]) == ("other", "Інше", "unnamed")
        assert faces["draft"] is False
        assert faces["members"] == [
            {
                "pid": one,
                "layer": "other",
                "layer_label": "Інше",
                "name_uk": "Майданчик",
                "draft": True,
            }
        ]
        assert state["drafts"][0]["diff"]["pids"] == [one]


@pytest.mark.db
class TestTheConfirmWithDrafts:
    async def drafts_on_the_pending(self, client, battery, headers) -> None:
        for body in (
            {
                "match_kind": "appearance",
                "match_key": "[Color I05]",
                "name_uk": "Майданчик зварювання",
                "layer_code": "weld_strip",
            },
            {"match_kind": "name", "match_key": "Bracket 4", "name_uk": "Кронштейн"},
        ):
            response = await put_rule(client, battery.id, headers, subject="pending", **body)
            assert response.status_code == 200, response.text

    async def test_the_drafts_go_live_with_the_file_in_one_press(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_bare_card(db)
        job_id = (await a_job_of(db, battery)).id
        headers = auth_cookie(boss)
        await self.drafts_on_the_pending(client, battery, headers)
        # A plant draft for a part this file does not have is another card's.
        elsewhere = PartRule(
            scope="plant",
            match_kind="name",
            match_key="bracket 99",
            name_uk="Чужий",
            state="draft",
            created_by_name="Тест",
        )
        db.add(elsewhere)
        await db.flush()
        base_v = (await pending_state(client, battery.id, headers))["base_v"]

        response = await client.post(
            confirm_url(battery.id), json={"with_drafts": True, "base_v": base_v}, headers=headers
        )

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["published"] == 2
        row = await the_stored(db, battery)
        assert data["v"] == row.sha256[:16]
        assert await db.get(CatalogMediaJob, job_id) is None
        extras = {n["extras"]["part"]: n["extras"] for n in mesh_nodes(gltf_of(row.content))}
        assert extras["a:[Color I05]"]["name_uk"] == "Майданчик зварювання"
        assert extras["a:[Color I05]"]["layer"] == "weld_strip"
        assert extras["n:bracket 4"]["name_uk"] == "Кронштейн"
        rules = await rules_of(db, battery)
        assert len(rules) == 2 and {rule.state for rule in rules} == {"live"}
        await db.refresh(elsewhere)
        assert elsewhere.state == "draft"
        confirmed = f"Підтверджено 3D-модель «6S3P_EVE50E.glb» для батареї «{battery.name}»"
        assert len(await journal(db, confirmed)) == 1
        assert await journal(db, f"{battery.name}: показано на столах: 2 зміни")
        # The same file and the same rules give the same bytes and the same sha.
        inputs = await tuning.stamp_inputs(db, "battery", battery.id)
        assert inputs is not None
        again = media.restamp(row.content, inputs=inputs, encoding=row.content_encoding)
        assert again.sha256 == row.sha256 and again.content == row.content

    async def test_no_body_is_todays_press_and_the_drafts_stay_drafts(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_bare_card(db)
        await a_job_of(db, battery)
        headers = auth_cookie(boss)
        await self.drafts_on_the_pending(client, battery, headers)

        response = await client.post(confirm_url(battery.id), headers=headers)

        assert response.status_code == 200, response.text
        assert response.json()["data"]["published"] == 0
        rules = await rules_of(db, battery)
        assert len(rules) == 2 and {rule.state for rule in rules} == {"draft"}
        assert not await journal(db, f"{battery.name}: показано на столах")
        stored = mesh_nodes(gltf_of((await the_stored(db, battery)).content))
        names = {n["extras"]["part"]: n["extras"]["name_uk"] for n in stored}
        assert names["a:[Color I05]"] == "Інше"

    async def test_another_version_is_a_409_that_changes_nothing(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_bare_card(db)
        job_id = (await a_job_of(db, battery)).id
        headers = auth_cookie(boss)
        await self.drafts_on_the_pending(client, battery, headers)

        response = await client.post(
            confirm_url(battery.id),
            json={"with_drafts": True, "base_v": "0" * 16},
            headers=headers,
        )

        assert response.status_code == 409
        assert response.json()["detail"] == (
            "Обробили іншу модель, поки ви налаштовували — оновіть сторінку. "
            "Ваші чернетки збережено"
        )
        assert await db.get(CatalogMediaJob, job_id) is not None
        stored = await db.scalar(
            select(func.count())
            .select_from(CatalogMedia)
            .where(CatalogMedia.battery_id == battery.id)
        )
        assert stored == 0
        rules = await rules_of(db, battery)
        assert len(rules) == 2 and {rule.state for rule in rules} == {"draft"}


@pytest.mark.db
class TestThePendingRights:
    async def test_every_changed_route_needs_the_session_and_the_right(
        self, client, db, make_worker, auth_cookie
    ):
        battery = await a_bare_card(db)
        await a_job_of(db, battery)
        worker = await make_worker("worker")
        rule = {
            "match_kind": "name",
            "match_key": "Bracket 4",
            "name_uk": "К",
            "subject": "pending",
        }
        calls = [
            ("GET", f"{tuning_url(battery.id)}?subject=pending", None),
            ("PUT", f"{tuning_url(battery.id)}/rules", rule),
            ("POST", confirm_url(battery.id), {"with_drafts": True}),
        ]
        for method, url, body in calls:
            anonymous = await client.request(method, url, json=body)
            assert anonymous.status_code == 401, (method, url)
            refused = await client.request(method, url, json=body, headers=auth_cookie(worker))
            assert refused.status_code == 403, (method, url)
        jobs = await db.scalar(
            select(func.count())
            .select_from(CatalogMediaJob)
            .where(CatalogMediaJob.battery_id == battery.id)
        )
        assert jobs == 1

    async def test_a_cell_has_no_pending_tuning(self, client, db, boss, auth_cookie):
        headers = auth_cookie(boss)
        read = await client.get(
            "/api/v1/catalog/cell/1/model3d/tuning?subject=pending", headers=headers
        )
        put = await client.put(
            "/api/v1/catalog/cell/1/model3d/tuning/rules",
            json={"match_kind": "name", "match_key": "x", "name_uk": "К", "subject": "pending"},
            headers=headers,
        )
        assert read.status_code == put.status_code == 422
        assert read.json()["detail"] == put.json()["detail"] == tuning.NOT_A_BATTERY


# --- the stage views («Р-25g-c») -------------------------------------------------
#
# Every station kind has a view of the model: each layer shown, a ghost or
# hidden. Defaults in code, a card's differences sparse in the table, the
# effective views stamped into the file at every stamp.

EXPECTED_DEFAULTS = {
    "assembly": {
        "shown": {"cells", "holder", "insulation"},
        "ghost": {"shell", "other"},
        "hidden": {"weld_strip", "balancer", "power", "solder"},
    },
    "welding": {
        "shown": {"weld_strip", "cells"},
        "ghost": {"holder", "insulation", "shell", "other"},
        "hidden": {"balancer", "power", "solder"},
    },
    "soldering": {
        "shown": {"solder", "balancer", "power", "weld_strip"},
        "ghost": {"cells", "holder", "shell", "other"},
        "hidden": {"insulation"},
    },
    "testing": {
        "shown": {layer.code for layer in battery_layers.LAYERS},
        "ghost": set(),
        "hidden": set(),
    },
}


class TestTheDefaultViews:
    def test_the_stages_are_the_station_kinds(self):
        from core.route import WORK_KINDS
        from services.canvas_service import STATION_KINDS

        # The kinds that build a pack; packing («ЗВ-3») has no view of its own
        # (`ck_catalog_stage_views_stage`) and shows the whole product.
        assert stage_views.STAGES == WORK_KINDS
        assert (*WORK_KINDS, "packing") == STATION_KINDS
        assert stage_views.STATES == ("shown", "ghost", "hidden")
        assert dict(stage_views.STAGE_LABELS) == {
            "assembly": "Збірка",
            "welding": "Зварювання",
            "soldering": "Паяння",
            "testing": "ВТК",
        }

    @pytest.mark.parametrize("stage", list(EXPECTED_DEFAULTS))
    def test_each_stage_names_all_nine_layers_as_approved(self, stage):
        view = stage_views.DEFAULTS[stage]
        assert set(view) == {layer.code for layer in battery_layers.LAYERS}
        for state, codes in EXPECTED_DEFAULTS[stage].items():
            assert {code for code, value in view.items() if value == state} == codes, state

    def test_the_soldering_view_lists_what_the_stage_works_on_first(self):
        shown = [c for c, s in stage_views.DEFAULTS["soldering"].items() if s == "shown"]
        assert shown == ["solder", "balancer", "power", "weld_strip"]

    def test_effective_overlays_the_saved_differences_and_ignores_junk(self):
        saved = {
            "welding": {"holder": "hidden", "glue": "shown", "cells": "faded"},
            "packing": {"cells": "hidden"},
        }
        views = stage_views.effective(saved)
        assert list(views) == list(stage_views.STAGES)
        assert views["welding"]["holder"] == "hidden"
        assert views["welding"]["cells"] == "shown"
        assert "glue" not in views["welding"]
        assert views["assembly"] == dict(stage_views.DEFAULTS["assembly"])
        assert stage_views.effective(None) == stage_views.effective({})

    def test_the_difference_is_sparse(self):
        default = dict(stage_views.DEFAULTS["soldering"])
        assert stage_views.difference("soldering", default) == {}
        moved = {**default, "cells": "shown", "insulation": "ghost"}
        assert stage_views.difference("soldering", moved) == {
            "cells": "shown",
            "insulation": "ghost",
        }


def stage_url(battery_id: int, stage: str, kind: str = "battery") -> str:
    return f"/api/v1/catalog/{kind}/{battery_id}/model3d/stage-views/{stage}"


def a_view(stage: str, **changes: str) -> dict[str, str]:
    return {**stage_views.DEFAULTS[stage], **changes}


async def views_row(db, battery: BatteryConfig, stage: str):
    return await db.scalar(
        select(CatalogStageView).where(
            CatalogStageView.battery_id == battery.id, CatalogStageView.stage == stage
        )
    )


@pytest.mark.db
class TestTheStageViewRoute:
    async def test_a_view_is_stored_sparse_and_journaled_layer_by_layer(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_card_with_a_model(db)
        body = {"layers": a_view("soldering", cells="shown", insulation="ghost")}
        response = await client.put(
            stage_url(battery.id, "soldering"), json=body, headers=auth_cookie(boss)
        )
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["changed"] is True
        assert data["saved"] == {"cells": "shown", "insulation": "ghost"}
        row = await views_row(db, battery, "soldering")
        assert row is not None and row.layers == {"cells": "shown", "insulation": "ghost"}
        assert row.updated_by_name == "Тест Директор"
        lines = await journal(db, f"{battery.name}: вигляд «Паяння»")
        assert lines == [
            f"{battery.name}: вигляд «Паяння»: Комірки 21700 фоном → показано; "
            "Ізоляційні кільця сховано → фоном"
        ]

    async def test_the_default_view_stores_an_empty_row_and_says_what_moved_back(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        url = stage_url(battery.id, "welding")
        await client.put(url, json={"layers": a_view("welding", holder="hidden")}, headers=headers)
        back = await client.put(url, json={"layers": a_view("welding")}, headers=headers)
        assert back.status_code == 200 and back.json()["data"]["saved"] == {}
        row = await views_row(db, battery, "welding")
        assert row is not None
        await db.refresh(row)
        assert row.layers == {}
        assert await journal(db, f"{battery.name}: вигляд «Зварювання»: Холдер сховано") == [
            f"{battery.name}: вигляд «Зварювання»: Холдер сховано → фоном"
        ]

    async def test_nothing_changed_writes_no_row_and_no_line(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        response = await client.put(
            stage_url(battery.id, "assembly"),
            json={"layers": a_view("assembly")},
            headers=auth_cookie(boss),
        )
        assert response.status_code == 200
        assert response.json()["data"]["changed"] is False
        assert await views_row(db, battery, "assembly") is None
        assert await journal(db, f"{battery.name}: вигляд") == []

    @pytest.mark.parametrize(
        ("stage", "layers", "sentence"),
        [
            (
                "packing",
                a_view("welding"),
                "Такого етапу немає: «packing» — вигляд буває для етапів "
                "Збірка, Зварювання, Паяння, ВТК",
            ),
            (
                "welding",
                {**a_view("welding"), "glue": "shown"},
                "Такого шару немає: «glue» — оберіть один із дев'яти",
            ),
            (
                "welding",
                {k: v for k, v in a_view("welding").items() if k != "balancer"},
                "Вигляд має назвати всі дев'ять шарів — бракує: «Балансир»",
            ),
            (
                "welding",
                a_view("welding", holder="faded"),
                "Шар «Холдер» може бути лише показано, фоном або сховано",
            ),
        ],
        ids=["stage", "unknown-code", "missing-code", "state"],
    )
    async def test_a_bad_view_is_refused_with_its_sentence(
        self, client, db, boss, auth_cookie, stage, layers, sentence
    ):
        battery = await a_card_with_a_model(db)
        response = await client.put(
            stage_url(battery.id, stage), json={"layers": layers}, headers=auth_cookie(boss)
        )
        assert response.status_code == 422
        assert response.json()["detail"] == sentence
        assert await views_row(db, battery, stage) is None

    async def test_the_session_the_right_and_a_cell(
        self, client, db, boss, make_worker, auth_cookie
    ):
        battery = await a_card_with_a_model(db)
        body = {"layers": a_view("welding", holder="hidden")}
        url = stage_url(battery.id, "welding")
        assert (await client.put(url, json=body)).status_code == 401
        worker = await make_worker("worker")
        assert (await client.put(url, json=body, headers=auth_cookie(worker))).status_code == 403
        cell = await client.put(
            stage_url(1, "welding", kind="cell"), json=body, headers=auth_cookie(boss)
        )
        assert cell.status_code == 422
        assert cell.json()["detail"] == tuning.NOT_A_BATTERY
        assert await views_row(db, battery, "welding") is None


@pytest.mark.db
class TestTheStageViewsInTheState:
    async def test_the_live_state_carries_the_block_and_turns_stale_after_a_save(
        self, client, db, boss, auth_cookie
    ):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        before = (await client.get(tuning_url(battery.id), headers=headers)).json()["data"]
        block = before["stage_views"]
        assert [stage["code"] for stage in block["stages"]] == list(stage_views.STAGES)
        assert block["stages"][2] == {"code": "soldering", "label_uk": "Паяння"}
        assert block["states"] == ["shown", "ghost", "hidden"]
        assert block["defaults"] == {k: dict(v) for k, v in stage_views.DEFAULTS.items()}
        assert block["saved"] == {stage: {} for stage in stage_views.STAGES}
        assert block["effective"] == stage_views.effective({})
        assert block["on_file"] == stage_views.effective({})
        assert before["stale"] is False

        await client.put(
            stage_url(battery.id, "soldering"),
            json={"layers": a_view("soldering", cells="shown")},
            headers=headers,
        )
        after = (await client.get(tuning_url(battery.id), headers=headers)).json()["data"]
        assert after["stage_views"]["saved"]["soldering"] == {"cells": "shown"}
        assert after["stage_views"]["effective"]["soldering"]["cells"] == "shown"
        assert after["stage_views"]["on_file"]["soldering"]["cells"] == "ghost"
        assert after["stale"] is True

        published = await client.post(
            f"{tuning_url(battery.id)}/publish", json={"base_v": after["base_v"]}, headers=headers
        )
        assert published.status_code == 200 and published.json()["data"]["changed"] is True
        stored = await the_stored(db, battery)
        await db.refresh(stored)
        assert gltf_of(stored.content)["extras"]["stage_views"]["soldering"]["cells"] == "shown"

    async def test_an_old_pending_file_has_no_views_on_file(self, client, db, boss, auth_cookie):
        from core.glb import write_glb

        battery = await a_bare_card(db)
        content, _size, _sha = an_old_result()
        glb = read_glb(gzip.decompress(content))
        glb.gltf["extras"].pop("stage_views", None)
        raw = write_glb(glb)
        old = (gzip.compress(raw, mtime=0), len(raw), hashlib.sha256(raw).hexdigest())
        await a_job_of(db, battery, result=old)

        state = await pending_state(client, battery.id, auth_cookie(boss))
        assert state["stage_views"]["on_file"] is None
        assert state["stage_views"]["effective"] == stage_views.effective({})


# --- «Р-25g-d»: «Назви деталей», the models that lag, the refresh ---------------------

LAGGING_URL = "/api/v1/catalog/models/lagging"


def refresh_url(battery_id: int, kind: str = "battery") -> str:
    return f"/api/v1/catalog/{kind}/{battery_id}/model3d/refresh"


async def lagging_ids(client, headers) -> list[int]:
    response = await client.get(LAGGING_URL, headers=headers)
    assert response.status_code == 200, response.text
    return [card["battery_id"] for card in response.json()["data"]["cards"]]


async def rename_label(client, headers, code: str, label: str | None) -> dict:
    response = await client.put(
        f"/api/v1/catalog/layer-labels/{code}", json={"label_uk": label}, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def version_of(db, battery: BatteryConfig) -> str:
    stored = await the_stored(db, battery)
    await db.refresh(stored)
    return stored.sha256[:16]


@pytest.mark.db
class TestTheLayerLabelReturn:
    async def test_null_returns_the_default_and_says_so(self, client, db, boss, auth_cookie):
        headers = auth_cookie(boss)
        await rename_label(client, headers, "holder", "Рамка")
        back = await rename_label(client, headers, "holder", None)
        assert back == {"code": "holder", "label_uk": "Холдер"}
        assert await journal(db, "Підпис шару «Рамка» → «Холдер» (типова назва)")
        listed = (await client.get("/api/v1/catalog/layer-labels", headers=headers)).json()
        holder = next(row for row in listed["data"] if row["code"] == "holder")
        assert holder["label_uk"] == holder["default_uk"] == "Холдер"
        assert holder["updated_by_name"] == "Тест Директор"

    async def test_the_same_label_writes_nothing(self, client, db, boss, auth_cookie):
        await rename_label(client, auth_cookie(boss), "holder", "Холдер")
        assert not await journal(db, "Підпис шару «Холдер»")

    async def test_an_empty_body_is_not_a_return(self, client, boss, auth_cookie):
        response = await client.put(
            "/api/v1/catalog/layer-labels/holder", json={}, headers=auth_cookie(boss)
        )
        assert response.status_code == 422


@pytest.mark.db
class TestTheLaggingModels:
    async def test_a_fresh_model_does_not_lag(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        assert battery.id not in await lagging_ids(client, auth_cookie(boss))

    async def test_a_renamed_label_makes_the_model_lag(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        await rename_label(client, headers, "weld_strip", "Нікель")
        answer = (await client.get(LAGGING_URL, headers=headers)).json()["data"]
        card = next(card for card in answer["cards"] if card["battery_id"] == battery.id)
        assert card == {
            "battery_id": battery.id,
            "name": battery.name,
            "v": await version_of(db, battery),
            "updated_at": card["updated_at"],
        }
        assert card["updated_at"]
        assert answer["count"] == len(answer["cards"]) >= 1
        assert answer["examined"] >= 1 and answer["cut"] is False
        assert set(answer) == {"count", "examined", "cut", "cards"}

    async def test_a_withdrawn_plant_rule_makes_the_model_lag(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        made = await put_rule(
            client, battery.id, headers, match_kind="name", match_key="Bracket 4", name_uk="Кут"
        )
        assert made.status_code == 200, made.text
        published = await client.post(
            f"{tuning_url(battery.id)}/publish",
            json={"base_v": await version_of(db, battery)},
            headers=headers,
        )
        assert published.status_code == 200, published.text
        assert battery.id not in await lagging_ids(client, headers)

        retired = await client.post(
            f"/api/v1/catalog/part-rules/{made.json()['data']['id']}/retire", headers=headers
        )
        assert retired.status_code == 200, retired.text
        assert battery.id in await lagging_ids(client, headers)

    async def test_a_model_with_only_a_draft_does_not_lag(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        made = await put_rule(
            client,
            battery.id,
            headers,
            match_kind="name",
            match_key="Bracket 5",
            name_uk="Тримач",
            card_only=True,
        )
        assert made.status_code == 200, made.text
        assert battery.id not in await lagging_ids(client, headers)

    async def test_the_read_is_bounded_and_says_it_was_cut(
        self, client, db, boss, auth_cookie, monkeypatch
    ):
        await a_card_with_a_model(db)
        await a_card_with_a_model(db)
        monkeypatch.setattr(tuning, "LAGGING_EXAMINE_MAX", 1)
        answer = (await client.get(LAGGING_URL, headers=auth_cookie(boss))).json()["data"]
        assert answer["examined"] == 1
        assert answer["cut"] is True

    async def test_the_read_is_the_plants_dictionary_right(self, client, make_worker, auth_cookie):
        assert (await client.get(LAGGING_URL)).status_code == 401
        worker = await make_worker("worker")
        assert (await client.get(LAGGING_URL, headers=auth_cookie(worker))).status_code == 403


@pytest.mark.db
class TestTheRefresh:
    async def test_the_bytes_carry_the_new_label(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        stored = await the_stored(db, battery)
        stored.thumb, stored.thumb_sha256 = b"webp", "c" * 64
        await db.flush()
        await rename_label(client, headers, "weld_strip", "Нікель")

        response = await client.post(
            refresh_url(battery.id), json={"base_v": stored.sha256[:16]}, headers=headers
        )
        assert response.status_code == 200, response.text
        answer = response.json()["data"]
        assert answer["changed"] is True and answer["thumb_reset"] is False
        await db.refresh(stored)
        assert answer["v"] == stored.sha256[:16]
        assert stored.thumb == b"webp"

        # The file the viewer and the station read: the switch, the legend's
        # label, and the touch name of each strip part.
        gltf = gltf_of(stored.content)
        manifest = {entry["code"]: entry["label_uk"] for entry in gltf["extras"]["layers"]}
        assert manifest["weld_strip"] == "Нікель"
        names = {
            n["extras"]["name_uk"] for n in mesh_nodes(gltf) if n["extras"]["layer"] == "weld_strip"
        }
        assert names == {"Нікель"}
        # The database manifest follows the same stamp.
        listed = {entry["code"]: entry["label_uk"] for entry in stored.layers["layers"]}
        assert listed["weld_strip"] == "Нікель"
        assert await journal(
            db, f"{battery.name}: оновлено модель на столах (назви, підписи, вигляди)"
        )
        assert battery.id not in await lagging_ids(client, headers)

    async def test_a_second_refresh_changes_nothing(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        await rename_label(client, headers, "holder", "Рамка")
        first = await client.post(
            refresh_url(battery.id), json={"base_v": await version_of(db, battery)}, headers=headers
        )
        assert first.status_code == 200, first.text
        assert first.json()["data"]["changed"] is True
        again = await client.post(
            refresh_url(battery.id), json={"base_v": first.json()["data"]["v"]}, headers=headers
        )
        assert again.json()["data"] == {
            "v": first.json()["data"]["v"],
            "changed": False,
            "thumb_reset": False,
        }
        assert len(await journal(db, f"{battery.name}: оновлено модель на столах")) == 1

    async def test_drafts_stay_drafts(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        headers = auth_cookie(boss)
        made = await put_rule(
            client,
            battery.id,
            headers,
            match_kind="name",
            match_key="Difference",
            name_uk="Пластини",
            card_only=True,
        )
        assert made.status_code == 200, made.text
        await rename_label(client, headers, "cells", "Банки")
        response = await client.post(
            refresh_url(battery.id), json={"base_v": await version_of(db, battery)}, headers=headers
        )
        assert response.status_code == 200, response.text
        rule = await db.get(PartRule, made.json()["data"]["id"])
        await db.refresh(rule)
        assert rule.state == "draft" and rule.retired_at is None
        stored = await the_stored(db, battery)
        await db.refresh(stored)
        names = {n["extras"]["name_uk"] for n in mesh_nodes(gltf_of(stored.content))}
        assert "Пластини" not in names
        assert "Банки" in names
        assert not await journal(db, f"{battery.name}: показано на столах")

    async def test_a_changed_version_is_a_409(self, client, db, boss, auth_cookie):
        battery = await a_card_with_a_model(db)
        response = await client.post(
            refresh_url(battery.id), json={"base_v": "0" * 16}, headers=auth_cookie(boss)
        )
        assert response.status_code == 409
        assert response.json()["detail"].startswith("Модель змінили, поки ви налаштовували")

    async def test_a_cell_has_no_refresh(self, client, boss, auth_cookie):
        response = await client.post(
            refresh_url(1, kind="cell"), json={"base_v": "0" * 16}, headers=auth_cookie(boss)
        )
        assert response.status_code == 422
        assert response.json()["detail"] == tuning.NOT_A_BATTERY

    async def test_the_refresh_is_the_cards_write_right(self, client, db, make_worker, auth_cookie):
        battery = await a_card_with_a_model(db)
        worker = await make_worker("worker")
        response = await client.post(
            refresh_url(battery.id), json={"base_v": "0" * 16}, headers=auth_cookie(worker)
        )
        assert response.status_code == 403


# --- «Р-25h»: a CAD artefact name says nothing --------------------------------

PLANT_TREE = Path(__file__).parent / "fixtures" / "plant_model_3s6p_tree.json"


def the_plant_tree() -> dict:
    """The plant's one stored model (PRO-3S6P-21700-50S-01, 21.11.2026) as a tree only.

    Node names, children, which node has a mesh and the material names — no
    geometry, no buffers. Read from the file `catalog_media` id 1 held on
    25.11.2026; the file itself is the plant's product and stays out of the
    repository.
    """
    return json.loads(PLANT_TREE.read_text(encoding="utf-8"))


def counts_of(result: battery_layers.Classification) -> dict[str, int]:
    counts: dict[str, int] = {}
    for code in result.assignments.values():
        counts[code] = counts.get(code, 0) + 1
    return counts


class TestACadArtefactName:
    def test_the_set_matches_after_normalising_and_the_numbering(self):
        for name in ("Difference", "Body1", "Extrude-3", "Union_004", "mirror 2", "CUT#1", "solid"):
            assert battery_layers.is_cad_artefact(battery_layers.normalise(name)), name
        for name in ("Bodyguard", "Difference cover", "Holder", "Cell_21700 _Sams_50S"):
            assert not battery_layers.is_cad_artefact(battery_layers.normalise(name)), name
        assert "difference" not in battery_layers.PART_LAYERS

    def test_under_a_known_part_it_takes_that_parts_layer(self):
        gltf = an_assembly([(("XT90H-F with cover", "Difference"), "Connector")])
        result = battery_layers.classify(gltf)
        (pid,) = pids_of(result, "n:difference")
        assert result.assignments[pid] == "power"
        assert result.sources[pid] == battery_layers.SOURCE_ANCESTOR
        assert result.reasons[pid] == "XT90H-F with cover"
        assert result.unresolved == []

    def test_two_levels_under_a_known_part_the_unknown_group_between_is_walked_past(self):
        gltf = an_assembly([(("Holder 6S3P", "Sub-assembly 7", "Difference"), None)])
        result = battery_layers.classify(gltf)
        (pid,) = pids_of(result, "n:difference")
        assert result.assignments[pid] == "holder"
        assert result.sources[pid] == battery_layers.SOURCE_ANCESTOR
        assert result.reasons[pid] == "Holder 6S3P"

    def test_under_the_root_its_own_material_decides(self):
        result = battery_layers.classify(an_assembly([("Difference", "solder")]))
        (pid,) = pids_of(result, "n:difference")
        assert result.assignments[pid] == "solder"
        assert result.sources[pid] == battery_layers.SOURCE_MATERIAL
        assert result.reasons[pid] == "solder"
        assert result.by_material == 1
        assert result.unresolved == [] and result.unknown_parts == []

    def test_with_neither_it_lands_in_other_by_its_name(self):
        result = battery_layers.classify(an_assembly([("Difference", "[Color I05]")]))
        (pid,) = pids_of(result, "n:difference")
        assert result.assignments[pid] == battery_layers.OTHER
        assert result.sources[pid] == battery_layers.SOURCE_OTHER
        assert pid not in result.reasons
        assert result.unknown_parts == ["Difference"]

    def test_the_root_assembly_is_never_the_part_above(self):
        gltf = an_assembly([("Difference", None)])
        gltf["nodes"][1]["name"] = "Cell holder assembly"
        result = battery_layers.classify(gltf)
        (pid,) = pids_of(result, "n:difference")
        assert result.assignments[pid] == battery_layers.OTHER

    def test_an_owners_node_rule_still_wins(self):
        gltf = an_assembly([(("XT90H-F with cover", "Difference"), "Connector")])
        (pid,) = pids_of(battery_layers.classify(gltf), "n:difference")
        result = battery_layers.classify(
            gltf,
            rules(card("node", str(pid), layer_code="shell", media_sha="b" * 64), sha="b" * 64),
        )
        assert result.assignments[pid] == "shell"
        assert result.sources[pid] == battery_layers.SOURCE_RULE

    def test_an_owners_name_rule_on_the_artefact_still_wins(self):
        gltf = an_assembly([(("XT90H-F with cover", "Difference"), "Connector")])
        result = battery_layers.classify(gltf, rules(plant("Difference", layer_code="solder")))
        (pid,) = pids_of(result, "n:difference")
        assert result.assignments[pid] == "solder"
        assert result.sources[pid] == battery_layers.SOURCE_RULE


class TestThePlantFile:
    """The one model the plant stores, by its tree: what moved and what did not."""

    def test_the_counts(self):
        result = battery_layers.classify(the_plant_tree())
        # Before «Р-25h» the stored stamp said power 13, holder 3, solder 2.
        assert counts_of(result) == {
            "cells": 162,
            "insulation": 19,
            "weld_strip": 16,
            "balancer": 14,
            "power": 14,
            "solder": 4,
        }
        assert result.unknown_parts == []

    def test_the_three_difference_bodies(self):
        result = battery_layers.classify(the_plant_tree())
        # The piece of the XT90 cover follows the connector a family word knows.
        assert (result.assignments[43], result.sources[43], result.reasons[43]) == (
            "power",
            battery_layers.SOURCE_ANCESTOR,
            "XT90H-F with cover",
        )
        for pid in (360, 366):  # the joints of the red and the black lead
            assert (result.assignments[pid], result.sources[pid], result.reasons[pid]) == (
                "solder",
                battery_layers.SOURCE_MATERIAL,
                "solder",
            )

    def test_the_owners_three_node_edits_of_21_11_keep_winning(self):
        tree = the_plant_tree()
        sha = "c" * 64
        result = battery_layers.classify(
            tree,
            rules(
                card("node", "43", layer_code="power", media_sha=sha),
                card("node", "360", layer_code="solder", media_sha=sha),
                card("node", "366", layer_code="solder", media_sha=sha),
                sha=sha,
            ),
        )
        assert {result.sources[pid] for pid in (43, 360, 366)} == {battery_layers.SOURCE_RULE}
        assert counts_of(result) == counts_of(battery_layers.classify(tree))


class TestTheReason:
    def test_each_path_says_its_reason(self):
        gltf = an_assembly(
            [
                ("Kvadrat_1", None),
                (("XT90H-F with cover", "Difference"), "Connector"),
                (None, "Nickel"),
                ("Bracket 4", None),
                ("Bracket 5", None),
            ]
        )
        plain = battery_layers.classify(gltf)
        drafted = battery_layers.classify(gltf, rules(plant("Bracket 4", layer_code="holder")))
        reasons = {
            reason["pid"]: reason
            for group in tuning._groups(plain, drafted, {})
            for reason in group["reasons"]
        }
        by_part = {plain.parts[pid]: pid for pid in plain.parts}
        # `normalise` drops the copy mark: the group key of `Kvadrat_1` is `kvadrat`.
        assert reasons[by_part["n:kvadrat"]]["kind"] == "name"
        assert reasons[by_part["n:kvadrat"]]["name"] is None
        assert reasons[by_part["n:difference"]] == {
            "pid": by_part["n:difference"],
            "kind": "ancestor",
            "name": "XT90H-F with cover",
        }
        assert reasons[by_part["a:Nickel"]] == {
            "pid": by_part["a:Nickel"],
            "kind": "material",
            "name": "Nickel",
        }
        assert reasons[by_part["n:bracket 4"]]["kind"] == "rule"
        assert reasons[by_part["n:bracket 5"]] == {
            "pid": by_part["n:bracket 5"],
            "kind": "other",
            "name": None,
        }

    def test_the_reasons_follow_the_pids(self):
        result = battery_layers.classify(an_assembly(BODIES))
        for group in tuning._groups(result, result, {}):
            assert [reason["pid"] for reason in group["reasons"]] == group["pids"]


def an_old_stamp(prepared: media.PreparedModel, *, holder_pid: int) -> media.PreparedModel:
    """The same model as the first classifier left it: no version, the artefact in «Холдер»."""
    glb = read_glb(gzip.decompress(prepared.content))
    glb.gltf["extras"].pop("classifier")
    glb.gltf["nodes"][holder_pid]["extras"]["layer"] = "holder"
    raw = write_glb(glb)
    return replace(
        prepared,
        content=gzip.compress(raw, compresslevel=9, mtime=0),
        byte_size=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


class TestTheClassifierVersion:
    def test_a_battery_stamp_carries_it_and_a_cell_stamp_does_not(self):
        battery = media.prepare_model(a_pack(), owner_kind="battery")
        assert gltf_of(battery.content)["extras"]["classifier"] == battery_layers.CLASSIFIER_VERSION
        assert media.stamped_classifier_of(battery.content) == battery_layers.CLASSIFIER_VERSION
        cell = media.prepare_model(a_pack(), owner_kind="cell")
        assert "classifier" not in (gltf_of(cell.content).get("extras") or {})

    def test_a_file_without_it_is_the_first_order(self):
        assert media.stamped_classifier({"extras": {}}) == 1
        assert media.stamped_classifier({}) == 1
        assert media.stamped_classifier({"extras": {"classifier": True}}) == 1


# A pack with two solder joints the first classifier put in «Холдер».
ARTEFACT_PACK: list[tuple[Part, str | None]] = [*BODIES, ("Difference", "solder")]


def the_joint(gltf: dict) -> int:
    """The mesh node of the `Difference` body straight under the assembly."""
    result = battery_layers.classify(gltf)
    (pid,) = [
        pid
        for pid, part in result.parts.items()
        if part == "n:difference" and result.assignments[pid] == "solder"
    ]
    return pid


async def stored_of(db, battery_id: int) -> tuple[bytes, str, int]:
    """The stored model's content, sha and size, read afresh — never an expired entity."""
    content, sha, size = (
        await db.execute(
            select(CatalogMedia.content, CatalogMedia.sha256, CatalogMedia.byte_size).where(
                CatalogMedia.battery_id == battery_id, CatalogMedia.kind == "model3d"
            )
        )
    ).one()
    return content, sha, size


@pytest.mark.db
class TestTheStartUpRestamp:
    """The pass commits and rolls back per model, which expires every entity: ids only."""

    async def a_card(self, db, *, old: bool) -> tuple[int, str, int]:
        name = f"PRO-3S6P-21700-50S-{uuid.uuid4().hex[:4].upper()}"
        battery = BatteryConfig(name=name)
        db.add(battery)
        await db.flush()
        battery_id = battery.id
        gltf = an_assembly(ARTEFACT_PACK)
        joint = the_joint(gltf)
        prepared = media.prepare_model(make_glb(gltf), owner_kind="battery")
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery_id,
            kind="model3d",
            prepared=an_old_stamp(prepared, holder_pid=joint) if old else prepared,
            actor_name="Тест Завантажувач",
        )
        # The card must outlive the pass's own rollbacks.
        await db.commit()
        return battery_id, name, joint

    async def test_an_older_stamp_is_rewritten_once(self, db):
        battery_id, name, joint = await self.a_card(db, old=True)
        _, before, _ = await stored_of(db, battery_id)

        assert battery_id in await tuning.restamp_older_classifier(db)
        content, after, size = await stored_of(db, battery_id)
        gltf = gltf_of(content)
        assert gltf["extras"]["classifier"] == battery_layers.CLASSIFIER_VERSION
        assert gltf["nodes"][joint]["extras"]["layer"] == "solder"
        assert after != before
        assert size <= media.MAX_STORED_MODEL_BYTES
        assert await journal(db, f"{name}: {tuning.RECLASSIFIED}")

        assert battery_id not in await tuning.restamp_older_classifier(db)
        _, again, _ = await stored_of(db, battery_id)
        assert again == after
        assert len(await journal(db, f"{name}: {tuning.RECLASSIFIED}")) == 1

    async def test_a_current_stamp_is_never_rewritten(self, db):
        battery_id, name, _ = await self.a_card(db, old=False)
        before = await stored_of(db, battery_id)

        assert battery_id not in await tuning.restamp_older_classifier(db)
        assert await stored_of(db, battery_id) == before
        assert await journal(db, f"{name}: {tuning.RECLASSIFIED}") == []
