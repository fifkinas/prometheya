"""The stealth gate in one place: who may read a hidden person's name («И-6j», «В-29»).

A hidden card (`workers.is_hidden`) is a person whose name the floor does not
read. Two modules used to carry their own copy of the mask word and the gate
(`warehouse_service`, `shared_accesses`, and through them `foreman_warehouse`
and `offboarding`); they now import these, so a fourth surface cannot drift.

`mask_person` is the hall screens' half (the station, the phone's table view,
the cabinet's table list and the bind refusals): a person who sits at a table
while hidden -- or while archived, which the 23:50 close has not caught up
with yet -- reads as «приховано» with no post and no photo to everybody but
himself and a supervisor. `worker_id` is always kept: the phone recognises its
own seat by it («И-6h»), and the id names nobody without a read the stranger
is not allowed.
"""

from __future__ import annotations

from typing import Any

from core.schemas import post_label
from database.models import Worker
from services.admin_authority import has_supervisor_authority

# The word that stands in for a hidden person's name below the stealth gate.
HIDDEN_NAME = "приховано"


def sees_hidden(viewer: Worker | None) -> bool:
    """Whether this viewer may see who is hidden: «Керівник зміни» and up.

    The rank the stealth switches open at (`has_supervisor_authority`) --
    «the papers follow the switches», as the leaderboard puts it. No viewer
    (a kiosk, a station screen) sees nobody hidden.
    """
    return viewer is not None and has_supervisor_authority(viewer)


def is_masked_for(viewer: Worker | None, worker: Worker) -> bool:
    """Whether `viewer` reads `worker` as «приховано» on a hall screen.

    A hidden card, or an archived one (only ever passed here while it is still
    bound to a table), is masked for everybody except the person himself and
    a supervisor. `is True` rather than truthiness: a legacy NULL is a visible
    card (invariant 4).
    """
    if worker.is_hidden is not True and worker.archived_at is None:
        return False
    if viewer is not None and viewer.id == worker.id:
        return False
    return not sees_hidden(viewer)


def mask_person(
    viewer: Worker | None, worker: Worker, *, photo_version: int | None = None
) -> dict[str, Any]:
    """One person as a hall screen names them: the real values, or the mask.

    `worker_id`, `full_name`, `post_label` and `photo_version` -- the shape
    `production_service.bound_worker_dict` draws. Masked, the name is
    «приховано» and the post and the photo are gone; the id stays.
    """
    if is_masked_for(viewer, worker):
        return {
            "worker_id": worker.id,
            "full_name": HIDDEN_NAME,
            "post_label": None,
            "photo_version": None,
        }
    return {
        "worker_id": worker.id,
        "full_name": worker.full_name,
        "post_label": post_label(worker.specialization) or None,
        "photo_version": photo_version,
    }
