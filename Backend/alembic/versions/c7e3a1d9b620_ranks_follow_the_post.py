"""Ranks follow the post: «Груп лідер» to rank 4, and the HR manager gets a post

Revision ID: c7e3a1d9b620
Revises: f1b3c5e7a802
Create Date: 2026-09-16

Batch «Л», item «Л-2c». The owner, 12.09.2026, about the group leader:
«рангом выше, чем бригадир, на одну ступень; нужно поднимать ему права».
And on 14.09.2026, about the HR manager: «Добавить посаду «HR-менеджер»».

**This file is the second design of «Л-2c», and the first one is the reason it
exists.** The version approved on 12.09.2026 moved seniors off «Бригадир» onto
their post's own base, and raised «Груп лідер» beside it. The plant was read,
read-only, on 14.09.2026, and neither arm did anything:

- the only live wearer of `sub_admin` is the group leader herself, and both
  real seniors have worn `post_10` / `post_11` (rank 1, five rights,
  `long_session`) since D1 — so the senior arm had **0 movers**, and owner
  decision 25 is satisfied vacuously. The arm is not written here at all:
  since «К-N6» the repair for a senior found on «Бригадир» is one press of
  the button «Повернути права посади», with the «Л-0» dialog naming every
  right it takes — a human decision made with the facts on screen.
  `docs/database.md`'s old sentence that nothing else can move such a person
  expired on 11.09.2026.
- «Груп лідер»'s own base stood at rank 0 with the two rights of «Працівник»
  and **0 wearers**, because the group leader wears the builtin `sub_admin`
  outright. Raising a bundle nobody wears delivers none of the decision above
  — it is a line on a map with nobody standing on it, the same argument
  `b6e4d9a2c751` makes about the shift supervisor's chair.

So this migration does three things, and the person it is about is moved onto
the row it raises:

1. **the post's base is raised** to rank 4 — one step above «Бригадир» (3) —
   and given «Бригадир»'s whole permission set, its `is_management` and its
   `long_session`. Raise-only, copy-only: a rank a director set higher from
   «Права посади» is never lowered, a flag already true is never cleared, and
   a right ticked onto the post by hand is never removed. The set is read from
   the **live** `sub_admin` row rather than from a literal, so what the group
   leader inherits is the foreman the plant actually has; the literal below is
   used for one read-only line that says when the two have drifted apart.
2. **the HR manager gets the post «HR-менеджер»**, seeded the way
   `b6e4d9a2c751` seeded «Директор» and «Керівник зміни» — a dictionary row
   plus its own D1 clone, here cloned from `hr` so the post hands out exactly
   the bundle she already wears. Only her post string changes; her bundle,
   her nine rights and her password login are untouched. Until now the
   dictionary said «Груп лідер» about the head of HR, which is the same class
   of untruth as the org chart `b6e4d9a2c751` repaired.
3. **the group leader is seated** on the raised base, with the token bumped and
   the notice stamped so she reads «Бригадир → Груп лідер» once at her next
   sign-in.

**Why the personal overlay survives.** `apply_post_rights` empties both arrays
on a post change and `b6e4d9a2c751` emptied them on its chair move, and this
file deliberately does neither. Owner decision 26 of 12.09.2026 keeps the
control panel a per-person tick, and «К-N6» built the button that preserves a
tick across a post change; the plant's group leader carries exactly such a
tick (`access_control_panel`). Wiping it here would take by deploy the very
thing those two decisions exist to protect, so she lands on the raised base
holding the post's thirteen rights plus her own one.

**What this migration does NOT write**, so that nobody reads the difference as
an oversight — the three `b6e4d9a2c751` names, unchanged:

- no `worker_sessions.revoked_at`. The token bump locks every cookie already;
  a revocation reason would have to be invented, because the post did not
  change, the bundle under it did. «Пристрої» goes on naming her old phone
  until her next sign-in.
- no `worker_journal` row. That table is the dossier history of what a human
  did to a person; this is a deploy, and a deploy signs `admin_action_logs`.
  No migration in this tree has ever written the other one.
- no first-password window. She has had a password for months and the target
  bundle is `long_session` either way.

**Why the token is bumped at all**, given that she loses nothing: without it
`RoleChangeNotice` never asks — `/auth/role-notice` is read once per page load
with `staleTime: Infinity`, so the page she already has open would never say a
word, and `_land_on_bundle` bumps on every bundle move for the same reason.

**The order this ships in.** «Л-2d» goes to the plant FIRST and this file
follows in its own 06:30 window. Three client screens read the literal
`'sub_admin'` and every client rank comparison reads `SYSTEM_ROLE_RANK`, which
has no `post_*` entry — so moving her onto a post bundle before «Л-2d» would
send her phone to the desktop control panel, empty the warehouse issue-to list
and offer HR buttons the server answers 403. After «Л-2d» the client asks the
server for `landing`, `role_rank` and `runs_a_brigade`, and this change of code
is invisible to it.

**Two live behaviours change with rank 4, and both are intended.**
`trainee_policy` refuses a tablet promotion onto a post whose base outranks
«Працівник», so «Груп лідер» stops being an answer to the day-six question (no
promotion is open on the plant); and `admin_posts` refuses registering onto a
base at or above the registrar's own rank, so a new group leader is registered
by rank 5 or 6 and needs a phone or an e-mail on the card, `long_session`
being what the raise turns on. The third consequence is the one to tell HR
about the day before: rank 4 does not clear rank 4, so the HR manager can no
longer open the group leader's card, edit that post's «Права посади» or
register anybody onto it. «Керівник зміни» (5) and the top tier still can.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 16 September 2026 forever, and an import reproduces whatever the
other file says next year. Every post's bundle code is derived as
`'post_' || s.id` and never written as `post_12` — dev, the harness and the
plant carry different ids for the same dictionary row.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7e3a1d9b620"
down_revision: str | None = "f1b3c5e7a802"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LEAD_POST = "group_leader"
LEAD_LABEL = "Груп лідер"
# One step above «Бригадир» (3), which is the owner's instruction word for
# word. It ties the group leader with «HR-Менеджер», and that tie is the
# decision's price, stated in `docs/auth.md`: HR keeps every other card and
# loses this one.
LEAD_RANK = 4
SOURCE = "sub_admin"
SOURCE_LABEL = "Бригадир"
# «Працівник»: the floor every post's clone starts from, and what the
# downgrade must leave behind when it takes the copied rights off again.
FLOOR = "worker"
HR_BUNDLE = "hr"
HR_BUNDLE_LABEL = "HR-Менеджер"
HR_POST = "hr_manager"
HR_POST_LABEL = "HR-менеджер"
POST_PREFIX = "post_"
POST_DISPLAY_BASE = 900
JOURNAL_ADMIN = "Система (міграція)"
ROLE_ACTION = "Ролі"
POST_ACTION = "Посади"
NO_NUMBER = "—"

# «Бригадир» as the image carried it on 14.09.2026. NOT what is copied — the
# copy reads the live row, so a right the director has ticked onto the foreman
# since travels with it. This list exists so the deploy log can say out loud
# that the two have drifted apart, which is the one thing a set-difference can
# tell a human that a count cannot.
FOREMAN_SET_2026_09_14 = [
    "print_labels",
    "print_trainee_labels",
    "view_own_logs",
    "view_all_logs",
    "download_excel",
    "register_workers",
    "delete_workers",
    "archive_workers",
    "submit_reports",
    "view_warehouse",
    "print_for_others",
    "view_production",
    "manage_production",
]


def _post_base(bind, post_code: str) -> str | None:
    """The `post_{id}` bundle a dictionary row owns, or None with a reason.

    None means «this step cannot run», never «create something»: cutting a
    base out of nothing is a security decision, and `b8e2d4a7c951` refuses the
    same shape for the same reason. Three ways to answer None, and all three
    are shapes a human made by hand — a post pointed at a builtin bundle, a
    post whose base is somebody else's row, a post that is not there at all.
    """
    row = bind.execute(
        sa.text(
            "SELECT s.id, r.code, r.is_post_base FROM specializations s "
            "JOIN roles r ON r.code = s.default_role_code WHERE s.code = :code"
        ).bindparams(code=post_code)
    ).first()
    if row is None:
        return None
    if not row.is_post_base or row.code != f"{POST_PREFIX}{row.id}":
        return None
    return row.code


def upgrade() -> None:
    run_upgrade(op.get_bind())


def downgrade() -> None:
    run_downgrade(op.get_bind())


def run_upgrade(bind) -> None:
    """The whole upgrade, over a connection rather than over `op`.

    Split out for the same reason the batch «К» migrations split out
    `repair()`: `tests/test_ranks_follow_the_post.py` runs this against planted
    rows in a savepoint, and a body that reached for `op.get_bind()` could only
    ever be rehearsed by the harness, at six in the morning, once.
    """
    # --- 0. The post's own base, read before anything is written ------------
    base = _post_base(bind, LEAD_POST)
    if base is None:
        print(f"[МІГРАЦІЯ] Посада «{LEAD_LABEL}»: власного набору прав немає — крок пропущено: 0")

    # --- 1. The base carries what the post carries --------------------------
    if base is not None:
        # Raise-only. «Права посади» may have put this row above 4 already, and
        # a migration that writes the number flat would silently demote it.
        raised = bind.execute(
            sa.text(
                "UPDATE roles SET rank = :rank WHERE code = :base AND is_post_base AND rank < :rank"
            ).bindparams(rank=LEAD_RANK, base=base)
        ).rowcount
        print(f"[МІГРАЦІЯ] Набір посади «{LEAD_LABEL}» піднято до рівня {LEAD_RANK}: {raised}")

        # OR and never AND: without `long_session` the phone is answered with
        # no permission list at all and the password login dies, so a flag
        # already true stays true and a false one is raised to the foreman's.
        flagged = bind.execute(
            sa.text(
                "UPDATE roles t SET is_management = t.is_management OR s.is_management, "
                "long_session = t.long_session OR s.long_session "
                "FROM roles s WHERE t.code = :base AND s.code = :source "
                "AND (t.is_management < s.is_management OR t.long_session < s.long_session)"
            ).bindparams(base=base, source=SOURCE)
        ).rowcount
        print(f"[МІГРАЦІЯ] Прапорці набору «{LEAD_LABEL}» приведено до «{SOURCE_LABEL}»: {flagged}")

        # Add-only, from the live row. Nothing is deleted here, so a right the
        # director ticked onto this post by hand survives the deploy.
        copied = bind.execute(
            sa.text(
                "INSERT INTO role_permissions (role_code, permission_code) "
                "SELECT :base, rp.permission_code FROM role_permissions rp "
                "WHERE rp.role_code = :source ON CONFLICT DO NOTHING"
            ).bindparams(base=base, source=SOURCE)
        ).rowcount
        print(f"[МІГРАЦІЯ] Прав скопійовано з «{SOURCE_LABEL}» на «{LEAD_LABEL}»: {copied}")

        live_set = {
            row[0]
            for row in bind.execute(
                sa.text(
                    "SELECT permission_code FROM role_permissions WHERE role_code = :source"
                ).bindparams(source=SOURCE)
            ).fetchall()
        }
        frozen = set(FOREMAN_SET_2026_09_14)
        if live_set and live_set != frozen:
            extra = ", ".join(sorted(live_set - frozen)) or "—"
            missing = ", ".join(sorted(frozen - live_set)) or "—"
            print(
                f"[МІГРАЦІЯ] Увага: «{SOURCE_LABEL}» відрізняється від переліку "
                f"14.09.2026 — зайвих: {extra}, відсутніх: {missing}"
            )

        # Only when something actually moved: a second run of this file must
        # not sign everybody out again for a change it did not make.
        bumped = 0
        if raised or flagged:
            bumped = bind.execute(
                sa.text(
                    "UPDATE workers SET token_version = token_version + 1 WHERE system_role = :base"
                ).bindparams(base=base)
            ).rowcount
        print(f"[МІГРАЦІЯ] Носіям набору «{LEAD_LABEL}» оновлено версію токена: {bumped}")

    # --- 2. The HR manager's post -------------------------------------------
    # Runs whether or not step 0 found a base: the two halves of this file are
    # about two different people and neither needs the other.
    hr_exists = bind.execute(
        sa.text("SELECT 1 FROM roles WHERE code = :code").bindparams(code=HR_BUNDLE)
    ).scalar()
    if not hr_exists:
        # fk_specializations_default_role_code is RESTRICT: the post cannot be
        # written before the bundle it points at exists.
        print(f"[МІГРАЦІЯ] Посаду «{HR_POST_LABEL}» пропущено — немає набору «{HR_BUNDLE}»: 0")
    else:
        added = bind.execute(
            sa.text(
                "INSERT INTO specializations "
                "(code, label_uk, display_order, is_high_rate, is_retired, default_role_code) "
                "VALUES (:code, :label, 0, false, false, :source) "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(code=HR_POST, label=HR_POST_LABEL, source=HR_BUNDLE)
        ).rowcount
        # Repair, then rely on it: a hand-typed row could be retired, and a
        # retired post cannot be assigned to anybody.
        restored = bind.execute(
            sa.text(
                "UPDATE specializations SET is_retired = false "
                "WHERE code = :code AND is_retired IS NOT false"
            ).bindparams(code=HR_POST)
        ).rowcount
        print(
            f"[МІГРАЦІЯ] Посаду «{HR_POST_LABEL}» додано: {added}, повернуто в ужиток: {restored}"
        )

        spec = bind.execute(
            sa.text(
                "SELECT id, display_order, default_role_code FROM specializations "
                "WHERE code = :code"
            ).bindparams(code=HR_POST)
        ).one()
        post_code = f"{POST_PREFIX}{spec.id}"
        if spec.default_role_code == post_code:
            print(
                f"[МІГРАЦІЯ] Посада «{HR_POST_LABEL}» уже має власний набір ({post_code}), прав: 0"
            )
        else:
            # The D1 clone, cloned from `hr` and not from «Працівник»: the post
            # must hand out the bundle its one wearer already has, or the first
            # dossier save would demote the head of HR to a line worker.
            bind.execute(
                sa.text(
                    "INSERT INTO roles (code, label_uk, rank, display_order, "
                    "is_builtin, is_management, long_session, is_post_base) "
                    "SELECT :post, LEFT(:label, 60), r.rank, :place, "
                    "false, r.is_management, r.long_session, true "
                    "FROM roles r WHERE r.code = :source "
                    "ON CONFLICT (code) DO NOTHING"
                ).bindparams(
                    post=post_code,
                    label=HR_POST_LABEL,
                    place=POST_DISPLAY_BASE + (spec.display_order or 0),
                    source=HR_BUNDLE,
                )
            )
            cloned = bind.execute(
                sa.text(
                    "INSERT INTO role_permissions (role_code, permission_code) "
                    "SELECT :post, rp.permission_code FROM role_permissions rp "
                    "WHERE rp.role_code = :source ON CONFLICT DO NOTHING"
                ).bindparams(post=post_code, source=HR_BUNDLE)
            ).rowcount
            bind.execute(
                sa.text(
                    "UPDATE specializations SET default_role_code = :post WHERE id = :id"
                ).bindparams(post=post_code, id=spec.id)
            )
            print(
                f"[МІГРАЦІЯ] Набір прав посади «{HR_POST_LABEL}» створено "
                f"({post_code}), прав: {cloned}"
            )

        # The relabel, on two columns and nothing wider: the post the
        # dictionary got wrong AND the bundle that says which person this is.
        # `system_role` is deliberately untouched — she goes on wearing the
        # builtin «HR-Менеджер», the row the owner opens in «Системні ролі»,
        # for the reason `b6e4d9a2c751` leaves the director on `super_admin`.
        # No token bump and no notice either: a post label is not a right, and
        # the notice speaks about bundles.
        relabelled = bind.execute(
            sa.text(
                "UPDATE workers SET specialization = :hr_post "
                "WHERE archived_at IS NULL AND specialization = :lead_post "
                "AND system_role = :hr_bundle "
                "RETURNING full_name, unique_code"
            ).bindparams(hr_post=HR_POST, lead_post=LEAD_POST, hr_bundle=HR_BUNDLE)
        ).fetchall()
        for full_name, unique_code in relabelled:
            number = unique_code or NO_NUMBER
            print(f"[МІГРАЦІЯ]   {full_name} (№{number}): «{LEAD_LABEL}» → «{HR_POST_LABEL}»")
            bind.execute(
                sa.text(
                    "INSERT INTO admin_action_logs (admin_name, action_type, description) "
                    "VALUES (:a, :t, :d)"
                ).bindparams(
                    a=JOURNAL_ADMIN,
                    t=POST_ACTION,
                    d=(
                        f"Посада '{full_name}' (№{number}): «{LEAD_LABEL}» → "
                        f"«{HR_POST_LABEL}» — за набором прав «{HR_BUNDLE_LABEL}»"
                    ),
                )
            )
        print(f"[МІГРАЦІЯ] Переведено на посаду «{HR_POST_LABEL}»: {len(relabelled)}")

    # --- 3. The group leader sits on the row step 1 raised ------------------
    if base is not None:
        # Measured BEFORE the move below, and that placement is the whole
        # point: once the UPDATE lands, the person it moved wears the base
        # too, and the line would read «не чіпали» about somebody this file
        # had just touched. On the plant of 14.09.2026 that is the
        # difference between printing 0 and printing 1 about one woman.
        already = bind.execute(
            sa.text(
                "SELECT count(*) FROM workers WHERE archived_at IS NULL "
                "AND specialization = :post AND system_role = :base"
            ).bindparams(post=LEAD_POST, base=base)
        ).scalar()

        moved = bind.execute(
            sa.text(
                "UPDATE workers SET system_role = :base, "
                "token_version = token_version + 1, "
                "role_notice_from = :source, role_notice_at = NOW() "
                "WHERE archived_at IS NULL AND specialization = :post "
                "AND system_role = :source "
                "RETURNING full_name, unique_code"
            ).bindparams(base=base, source=SOURCE, post=LEAD_POST)
        ).fetchall()
        for full_name, unique_code in moved:
            number = unique_code or NO_NUMBER
            print(f"[МІГРАЦІЯ]   {full_name} (№{number}): {SOURCE} → {base}")
            bind.execute(
                sa.text(
                    "INSERT INTO admin_action_logs (admin_name, action_type, description) "
                    "VALUES (:a, :t, :d)"
                ).bindparams(
                    a=JOURNAL_ADMIN,
                    t=ROLE_ACTION,
                    d=(
                        f"Набір прав '{full_name}' (№{number}): «{SOURCE_LABEL}» → "
                        f"«{LEAD_LABEL}» — відповідно до посади"
                    ),
                )
            )
        print(f"[МІГРАЦІЯ] Переведено на набір своєї посади: {len(moved)}")

        # Three counts of people this file left where it found them. The house
        # habit is to print movers only; here the zeros are the point, because
        # every one of them is a shape a human chose and a deploy must not
        # sweep up — and a non-zero on the third line is a card for a person to
        # look at in the morning.
        print(f"[МІГРАЦІЯ] Уже на наборі своєї посади — не чіпали: {already}")

        elsewhere = bind.execute(
            sa.text(
                "SELECT count(*) FROM workers w JOIN roles r ON r.code = w.system_role "
                "WHERE w.archived_at IS NULL AND w.specialization = :post "
                "AND r.is_builtin AND w.system_role <> :base"
            ).bindparams(post=LEAD_POST, base=base)
        ).scalar()
        print(
            f"[МІГРАЦІЯ] Із посадою «{LEAD_LABEL}» на іншому вбудованому "
            f"наборі — не чіпали: {elsewhere}"
        )

        archived = bind.execute(
            sa.text(
                "SELECT count(*) FROM workers WHERE archived_at IS NOT NULL "
                "AND system_role = :source"
            ).bindparams(source=SOURCE)
        ).scalar()
        print(f"[МІГРАЦІЯ] В архіві на «{SOURCE_LABEL}» — не чіпали: {archived}")


def run_downgrade(bind) -> None:
    """Undo what can be undone, and say out loud what cannot.

    A rehearsal step rather than a rollback plan. Three shapes do not come
    back: the rank and the two flags, whose previous values this file never
    stored; a right that «Бригадир» holds and the post held before the deploy
    too, which is indistinguishable from a copied one; and the journal, which
    is kept on purpose — the deploy happened, and a rollback does not unhappen
    it.
    """
    base = _post_base(bind, LEAD_POST)
    if base is None:
        print(f"[МІГРАЦІЯ] Посада «{LEAD_LABEL}»: власного набору прав немає — крок пропущено: 0")
    else:
        # Found by the mark the upgrade left — the bundle it wrote AND the
        # notice it stamped, together. A hire registered onto the post after
        # the deploy carries no such notice and stays where the plant put him.
        returned = bind.execute(
            sa.text(
                "UPDATE workers SET system_role = :source, "
                "token_version = token_version + 1, "
                "role_notice_from = NULL, role_notice_at = NULL "
                "WHERE system_role = :base AND role_notice_from = :source"
            ).bindparams(source=SOURCE, base=base)
        ).rowcount
        print(f"[МІГРАЦІЯ] Повернуто на «{SOURCE_LABEL}»: {returned}")

        wearers = bind.execute(
            sa.text(
                "SELECT full_name, unique_code FROM workers "
                "WHERE system_role = :base AND archived_at IS NULL"
            ).bindparams(base=base)
        ).fetchall()
        floor_exists = bind.execute(
            sa.text("SELECT 1 FROM roles WHERE code = :code").bindparams(code=FLOOR)
        ).scalar()
        if wearers:
            # Somebody acknowledged the notice that morning (the ack route
            # clears the key), or was registered onto the post after the
            # deploy. A rollback never strips rights off a live person.
            for full_name, unique_code in wearers:
                print(f"[МІГРАЦІЯ]   {full_name} (№{unique_code or NO_NUMBER})")
            print(f"[МІГРАЦІЯ] Набір «{LEAD_LABEL}» хтось носить — права залишено: {len(wearers)}")
        elif not floor_exists:
            print(f"[МІГРАЦІЯ] Набору «{FLOOR}» немає — права залишено: 0")
        else:
            # «Бригадир»'s set minus «Працівник»'s floor: `print_labels` and
            # `view_own_logs` were the post's own before the deploy, and a
            # rollback that stripped them would leave the post barer than it
            # found it. A right outside «Бригадир»'s set is untouched.
            stripped = bind.execute(
                sa.text(
                    "DELETE FROM role_permissions WHERE role_code = :base "
                    "AND permission_code IN "
                    "(SELECT permission_code FROM role_permissions WHERE role_code = :source) "
                    "AND permission_code NOT IN "
                    "(SELECT permission_code FROM role_permissions WHERE role_code = :floor)"
                ).bindparams(base=base, source=SOURCE, floor=FLOOR)
            ).rowcount
            print(f"[МІГРАЦІЯ] Прав знято з набору «{LEAD_LABEL}»: {stripped}")

        print(
            f"[МІГРАЦІЯ] Рівень {LEAD_RANK} і прапорці набору «{LEAD_LABEL}» "
            f"залишено — попередніх значень міграція не зберігала."
        )

    # --- The HR manager's post, by the same two-column key ------------------
    back = bind.execute(
        sa.text(
            "UPDATE workers SET specialization = :lead_post "
            "WHERE specialization = :hr_post AND system_role = :hr_bundle"
        ).bindparams(lead_post=LEAD_POST, hr_post=HR_POST, hr_bundle=HR_BUNDLE)
    ).rowcount
    print(f"[МІГРАЦІЯ] Повернуто на посаду «{LEAD_LABEL}»: {back}")

    spec = bind.execute(
        sa.text("SELECT id FROM specializations WHERE code = :code").bindparams(code=HR_POST)
    ).first()
    if spec is None:
        print(f"[МІГРАЦІЯ] Посади «{HR_POST_LABEL}» немає — нічого повертати: 0")
        return

    post_code = f"{POST_PREFIX}{spec.id}"
    removed = bind.execute(
        sa.text(
            "DELETE FROM specializations WHERE code = :code "
            "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.specialization = :code)"
        ).bindparams(code=HR_POST)
    ).rowcount
    print(f"[МІГРАЦІЯ] Посаду «{HR_POST_LABEL}» вилучено: {removed}")
    if not removed:
        # Somebody registered onto it since the deploy. A post that stays is
        # retired rather than deleted, and it keeps its own bundle with it —
        # fk_specializations_default_role_code is RESTRICT.
        bind.execute(
            sa.text("UPDATE specializations SET is_retired = true WHERE code = :code").bindparams(
                code=HR_POST
            )
        )
        print(f"[МІГРАЦІЯ] Посаду «{HR_POST_LABEL}» знято з ужитку: 1")

    dropped = bind.execute(
        sa.text(
            "DELETE FROM roles WHERE code = :post "
            "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.system_role = :post) "
            "AND NOT EXISTS "
            "(SELECT 1 FROM specializations s WHERE s.default_role_code = :post)"
        ).bindparams(post=post_code)
    ).rowcount
    print(f"[МІГРАЦІЯ] Набір прав посади «{HR_POST_LABEL}» вилучено: {dropped}")
