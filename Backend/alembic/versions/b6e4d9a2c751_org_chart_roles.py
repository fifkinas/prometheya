"""The bundles become the plant's org chart

Revision ID: b6e4d9a2c751
Revises: d1a8c5f2b703
Create Date: 2026-09-05

The owner, 05.09.2026: «из главных только программист, нету бригадиров, нет директора».

The list in «Системні ролі» is the only place the shape of the plant is
written down, and it had stopped describing the plant. e5b2c8a41f36 retired
«Директор» because it held byte-for-byte the same rights as «Керівник», and it
retired «Керівник зміни» because nobody wore it. Both readings were true in
August. What they left behind is a map on which the director and the man who
runs the shift are one bundle at one rank, so the org chart says the plant has
one boss and no supervisors at all.

This puts the map back without undoing that repair:

- «Керівник» is relabelled «Директор». The code, the rank, the break-glass
  protection and the nineteen rights are untouched — only the word they appear
  under changes. `services/role_service.py` protects the code and never the
  label, which is what makes this one guarded UPDATE rather than a rewrite.
- a new builtin bundle for the shift, at rank 5. That number is not spare
  room: c8f3d1a7b264 moved `SUPERVISOR_RANK` to 5 so that raising the HR
  manager to 4 would not also hand her authority over shifts, and it has been
  an empty step ever since. A bundle standing exactly on it joins the five
  behaviours `supervisor_roles()` gates and gets nothing else automatically.
- the two job titles enter «Довідник посад» as ordinary rows, so that what a
  person does and what a person may do stop being two unrelated strings.

**Why the bundle code is `shift_lead` and not `shift_supervisor`.** Those are
two namespaces that happen to share a word. `shift_supervisor` is the POST code
two people already carry in `workers.specialization`, and it is also the code
of the bundle e5b2c8a41f36 deleted — `scripts/check_migration_repairs.py`
asserts that no `roles` row wears it any more, and the fixture worker demoted
off it was demoted on purpose. Reusing the string would make that assertion a
lie and would leave every future reader of a query unable to say which of the
two things a `shift_supervisor` in it meant. Nothing in the schema forces the
namespaces apart, so the names do it instead.

**Why display_order 35.** The column exists precisely so that a place left
empty by a retirement never has to be filled by renumbering the survivors:
e5b2c8a41f36 vacated 10 and 30, and «Програміст» took 30. Slot 10 is still
free, but it is ABOVE «Директор» at 20 — and the head of that list is asserted,
because a bundle that outranks nobody must not head the org chart. 35 puts the
shift between «Програміст» (30) and «Бригадир» (40), which reads down the page
as rank 6, 6, 5, 3.

**Why the chair move happens here and not on a screen.** Since D1 the only way
to put a bundle on a person is the post they hold: `PUT /admin/worker/{id}/role`
still exists, but nothing in the frontend calls it and the dossier has no
bundle picker at all. The shift supervisor's stored post string is already
`shift_supervisor`, so re-selecting that same post in his dossier is a no-op
(`services/admin_people.py`, `old_spec != new_spec`) and `apply_post_rights`
never runs. There is therefore no sequence of clicks anywhere in this system
that moves him off the bundle at the top. Step 4 does it, or nobody does.

**Whom step 4 moves, measured on the plant on 05.09.2026.** Exactly TWO people
carry either of the two job titles, and both of them wear `super_admin`: the
director (worker 57, post `director`) and the shift supervisor (worker 4, post
`shift_supervisor`). Those two are also the only wearers of `super_admin`
anywhere on the plant. So step 4 moves exactly one person, and the director's
row simply fails the predicate — as it should, because he stays where he is.

The predicate names `super_admin` as well as the post, and that second arm is
the point rather than belt-and-braces: somebody carrying either job title on a
NON-management bundle was put there by a human on purpose, and a migration
about titles does not get to sweep that decision up. The fixture worker 9010
is precisely that case — post `shift_supervisor`, bundle «Бригадир» since
e5b2c8a41f36 demoted him — and he is deliberately left alone.

**Which bundle he lands on: `shift_lead` itself, not the post's clone.** The
post «Керівник зміни» still gets its own `post_{id}` bundle in step 3 — every
post owns one, `scripts/check_migration_repairs.py` gates on it, and that
clone is what a FUTURE registration onto the post hands out. But the man wears
the named bundle, for the same reason the director goes on wearing
`super_admin` rather than `post_{director}`: those two rows ARE the org chart
this batch exists to write down. If he wore the clone, «Системні ролі» would
show «Керівник зміни» with zero holders while the man who runs the shift was
invisible on the one screen that claims to list who runs the plant, and a
right the owner ticked on that row would reach nobody — which is exactly the
confusion the owner reported. `specializations.default_role_code` still points
at the clone, because every post must own its bundle and because the clone is
what the next registration hands out; the column's own comment in
`database/models.py` calls it a DEFAULT and not a lock, and this is that.

Step 4 is a real rights change and is written like one: the personal overlay
arrays are wiped (they were deviations from a bundle he no longer wears),
`token_version` is bumped so every cookie he holds stops opening anything, and
`role_notice_from` / `role_notice_at` are stamped together so his next sign-in
shows the change once and lets him acknowledge it.

Three things `apply_post_rights` does that this migration deliberately does
not, so that nobody later reads the difference as an oversight:

- it stamps no `worker_sessions.revoked_at`. The token bump already locks the
  cookies out; what survives is a «Пристрої» list still naming devices nobody
  is signed in on, and it corrects itself at the next sign-in. A revocation
  reason here would have to be invented, because the post did not change — the
  bundle under it did.
- it writes no `worker_journal` row. That table is the dossier history of what
  a human did to a person; this is a deploy, and a deploy signs its name in
  `admin_action_logs`, exactly as e5b2c8a41f36 did.
- it opens no first-password window. `open_first_password_window` exists for
  somebody promoted onto a password bundle who has never had a password. This
  person has had one for months.

**What this migration will not do.** A bundle already coded `shift_lead` is
never rewritten — c8f3d1a7b264 wrote that refusal for «Програміст» and the
reason is unchanged. Here, though, leaving the stranger alone is only half an
answer, because step 3 clones a post's rights OUT of that row and step 4 seats
a live person ON it. `create_role` takes the code straight from the request
body and constrains only its charset, so a director could have typed
`shift_lead` in «Системні ролі» at any rank, with any flags and any rights —
up until this deploy, at least, because from here on that route refuses any
code already in `BUILTIN_ROLES` and `shift_lead` joins it in this same commit.
The window is narrow; what fits through it is a live person's authority. Such
a row at rank 6 holding `manage_system` would hand the shift supervisor the
director's keys during a deploy; one without `long_session` would leave him
unable to sign in or to bind Telegram at all (`auth_bot.py`). So the row is
read back and its rank, `is_management`, `long_session` and number of rights
are compared with the values frozen below. If they match, the deploy proceeds
exactly as if this file had written the row. If they do not, the log says
loudly what was found and what was expected, and BOTH the chair move and the
post «Керівник зміни» are skipped — that half of the plant is left exactly as
the director left it, and the lines under the refusal say what has to happen
by hand. `downgrade()` keeps the same distinction: it deletes the
bundle only when the row is marked `is_builtin`, a flag no screen can write.
The relabel and the post «Директор» are unaffected either way; they stand on
`super_admin`, which is protected and cannot have been substituted. Repair is
for damage with one obvious reading, and a stranger under this code is not
that.

**What this migration does not touch at all.** `super_admin` keeps its code,
its rank 6, its `is_builtin` protection and every one of its nineteen rights.
That protection is worth something only on a bundle somebody actually wears,
and after this the director is the one person wearing it.

Notes on the SQL:

- `keep_forever` is absent from the journal INSERT on purpose. It is GENERATED
  ALWAYS ... STORED since b2e7f4a9c135, so naming it in a column list makes
  PostgreSQL refuse the statement — and `action_type = 'Ролі'` already puts the
  row outside the purge predicate on its own.
- the overlay columns are `VARCHAR[]` NOT NULL, so the empty value written here
  is the SQL literal `'{}'` — the same literal their own DEFAULT holds.
- `token_version` is NOT NULL with a default of 0, so `token_version + 1` needs
  no COALESCE around it.
- `workers.unique_code` is nullable, so the payroll number is rendered through
  a dash when it is missing. A deploy log line reading `(№None)` is the kind of
  detail that makes an operator doubt the rest of the output.
- both post bundles land on `900 + specializations.display_order`, which is 900
  for both — the same place `post_{programmer}` already occupies since
  b4e9a1f2c703. The collision is deliberate. That expression is the formula
  `seed_post_bundle` uses for every post bundle the application itself creates,
  and agreeing with it matters more than a distinct number: all three rows are
  inserted at dictionary display_order 0 because they are pinned to the head of
  «Довідник посад», and the next drag-reorder rewrites the dictionary 1..N
  without touching the bundles, so these numbers drift apart or together with
  no meaning either way. Nothing reads them. «Системні ролі» filters
  `is_post_base` rows out in the query before it sorts what is left
  (`services/role_service.py`), and «Права посади» reaches a post's bundle
  through `default_role_code` and never through an ordering. The 900 exists so
  that a raw `SELECT ... ORDER BY display_order` puts these rows last instead
  of above «Директор», and three of them tied at the bottom does that.
- every code, label, rank, place and right is spelled out in this file rather
  than imported from `core.*`: a migration has to reproduce 5 September 2026
  forever, and an import reproduces whatever the application says next year.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b6e4d9a2c751"
down_revision: str | None = "d1a8c5f2b703"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# --- The bundle at the top, renamed and otherwise left alone ----------------
SUPER_ADMIN = "super_admin"
OLD_LABEL = "Керівник"
NEW_LABEL = "Директор"

# --- The bundle for the shift ----------------------------------------------
SHIFT_LEAD = "shift_lead"
SHIFT_LEAD_LABEL = "Керівник зміни"
# Exactly SUPERVISOR_RANK, the step c8f3d1a7b264 emptied and named.
SHIFT_LEAD_RANK = 5
# Between «Програміст» (30) and «Бригадир» (40). 10 is free and sits higher.
SHIFT_LEAD_DISPLAY_ORDER = 35

# The owner's answer of 05.09.2026 to «які права в керівника зміни»: shape A,
# «Операційний день» — everything one shift needs and none of the director's
# keys. Written in Permission declaration order so that a diff against the
# enum reads straight down. Not `assign_roles`, not `manage_system`, not
# `export_salary`, not `delete_workers`, not `manage_warehouse`, not
# `manage_posts`, not the two order rights, not `delete_action_logs`.
SHIFT_LEAD_PERMISSIONS = [
    "print_labels",
    "print_trainee_labels",
    "view_own_logs",
    "view_all_logs",
    "override_attendance",
    "download_excel",
    "register_workers",
    "archive_workers",
    "submit_reports",
    "view_warehouse",
    "access_control_panel",
]

# --- The two job titles -----------------------------------------------------
# (post code, the Ukrainian name every screen shows, the bundle its own
# `post_{id}` clone is cut from). The codes are written literally because they
# are the strings two people already carry in `workers.specialization`:
# `slugify_post_code` would have turned the labels into `dyrektor` and
# `kerivnyk_zminy`, and the dictionary row would then have described nobody.
POSTS = (
    ("director", NEW_LABEL, SUPER_ADMIN),
    ("shift_supervisor", SHIFT_LEAD_LABEL, SHIFT_LEAD),
)
SHIFT_SUPERVISOR_POST = "shift_supervisor"

# Mirrors core/role_registry.py POST_ROLE_PREFIX, spelled out on purpose.
POST_PREFIX = "post_"
# Post bundles sort behind every human-ordered bundle in «Системні ролі».
POST_DISPLAY_BASE = 900

# What the journal calls this, and who signs it. Both are the values the
# application itself writes: `services/admin_roles.py` logs a bundle change
# under «Ролі», and e5b2c8a41f36 signed its rows «Система (міграція)».
JOURNAL_ACTION = "Ролі"
JOURNAL_ADMIN = "Система (міграція)"

# Rendered in place of a missing `workers.unique_code`, which is nullable.
NO_NUMBER = "—"


def upgrade() -> None:
    bind = op.get_bind()

    # --- 1. The name at the head of the list --------------------------------
    # Guarded on the old label rather than written unconditionally: a plant
    # that has already renamed the bundle from «Системні ролі» made that choice
    # on purpose, and a deploy is not the place to overrule it.
    relabelled = bind.execute(
        sa.text(
            "UPDATE roles SET label_uk = :new WHERE code = :code AND label_uk = :old"
        ).bindparams(new=NEW_LABEL, code=SUPER_ADMIN, old=OLD_LABEL)
    ).rowcount
    print(f"[МІГРАЦІЯ] «{OLD_LABEL}» перейменовано на «{NEW_LABEL}»: {relabelled}")

    # --- 2. The bundle for the shift ----------------------------------------
    # The row is read back, not merely counted. Steps 3 and 4 both build on
    # this bundle — one clones a post's rights out of it, the other seats a
    # live person on it — so a stranger typed in under the same code from
    # «Системні ролі» is a security question and not a naming collision. The
    # four values below are the whole difference between a bundle that runs a
    # shift and one that runs the plant. See the docstring.
    existing = bind.execute(
        sa.text(
            "SELECT r.rank, r.is_management, r.long_session, "
            "(SELECT count(*) FROM role_permissions rp WHERE rp.role_code = r.code) AS rights "
            "FROM roles r WHERE r.code = :code"
        ).bindparams(code=SHIFT_LEAD)
    ).first()

    if existing is None:
        bind.execute(
            sa.text(
                "INSERT INTO roles (code, label_uk, rank, display_order, "
                "is_builtin, is_management, long_session, is_post_base) "
                "VALUES (:code, :label, :rank, :place, true, true, true, false)"
            ).bindparams(
                code=SHIFT_LEAD,
                label=SHIFT_LEAD_LABEL,
                rank=SHIFT_LEAD_RANK,
                place=SHIFT_LEAD_DISPLAY_ORDER,
            )
        )
        granted = bind.execute(
            sa.text(
                "INSERT INTO role_permissions (role_code, permission_code) "
                "SELECT :code, unnest(CAST(:rights AS text[])) "
                "ON CONFLICT DO NOTHING"
            ).bindparams(code=SHIFT_LEAD, rights=SHIFT_LEAD_PERMISSIONS)
        ).rowcount
        shift_lead_ready = True
        print(f"[МІГРАЦІЯ] Набір прав «{SHIFT_LEAD_LABEL}» створено, прав видано: {granted}")
    elif (
        int(existing.rank) == SHIFT_LEAD_RANK
        and bool(existing.is_management)
        and bool(existing.long_session)
        and int(existing.rights) == len(SHIFT_LEAD_PERMISSIONS)
    ):
        # Built by hand before the deploy reached here, and built to the same
        # shape down to the number of rights. The rest of the migration may
        # stand on it exactly as if this file had written the row.
        shift_lead_ready = True
        print(
            f"[МІГРАЦІЯ] Набір прав «{SHIFT_LEAD_LABEL}» уже існує і збігається з очікуваним "
            "— залишено без змін: 0"
        )
    else:
        # Not our bundle. Say so at the top of its own block of lines, because
        # this is the one outcome of this deploy that needs a human afterwards.
        shift_lead_ready = False
        found = (
            f"ранг {existing.rank}, "
            f"керівний: {'так' if existing.is_management else 'ні'}, "
            f"довга сесія: {'так' if existing.long_session else 'ні'}, "
            f"прав: {existing.rights}"
        )
        expected = (
            f"ранг {SHIFT_LEAD_RANK}, керівний: так, довга сесія: так, "
            f"прав: {len(SHIFT_LEAD_PERMISSIONS)}"
        )
        print(
            f"[МІГРАЦІЯ] УВАГА: набір прав «{SHIFT_LEAD}» уже існує, і це не «{SHIFT_LEAD_LABEL}»."
        )
        print(f"[МІГРАЦІЯ]   знайдено:    {found}")
        print(f"[МІГРАЦІЯ]   очікувалось: {expected}")
        print(
            f"[МІГРАЦІЯ] Тому посаду «{SHIFT_LEAD_LABEL}» не створено "
            "і жодної людини не переведено: 0"
        )
        print(
            f"[МІГРАЦІЯ]   Керівник зміни лишився на наборі «{NEW_LABEL}», "
            "решта деплою пройшла звичайно."
        )
        print(
            f"[МІГРАЦІЯ] Що зробити вручну: відкрити «Системні ролі» і подивитися «{SHIFT_LEAD}»."
        )
        print(
            f"[МІГРАЦІЯ]   Якщо це і має бути «{SHIFT_LEAD_LABEL}» — виставити ранг "
            f"{SHIFT_LEAD_RANK}, довгу сесію,"
        )
        print("[МІГРАЦІЯ]   ознаку керівного і рівно ці права:")
        print(f"[МІГРАЦІЯ]   {', '.join(SHIFT_LEAD_PERMISSIONS)}")
        print("[МІГРАЦІЯ]   Якщо це чужий набір — перейменувати або видалити його.")
        print("[МІГРАЦІЯ]   Далі потрібен програміст: перевести людину на інший набір прав")
        print("[МІГРАЦІЯ]   через інтерфейс не можна, це робить окрема міграція.")

    # --- 3. The two job titles, each owning its own rights ------------------
    for code, label, source in POSTS:
        if source == SHIFT_LEAD and not shift_lead_ready:
            # Step 2 refused to touch a stranger under this code, and a post
            # cut from that stranger would hand whatever it holds to every
            # future registration onto the post. The refusal above says what
            # to do about it.
            print(f"[МІГРАЦІЯ] Посаду «{label}» пропущено — набір «{source}» не той: 0")
            continue

        source_exists = bind.execute(
            sa.text("SELECT 1 FROM roles WHERE code = :code").bindparams(code=source)
        ).scalar()
        if not source_exists:
            # fk_specializations_default_role_code is RESTRICT, so the post
            # cannot be written before the bundle it points at exists. Cutting
            # a base out of nothing is a security decision, not a repair.
            print(f"[МІГРАЦІЯ] Посаду «{label}» пропущено — немає набору «{source}»: 0")
            continue

        # ON CONFLICT DO NOTHING against uq_specializations_code: a plant that
        # typed the post in by hand keeps its row, its holders and its bundle.
        added = bind.execute(
            sa.text(
                "INSERT INTO specializations "
                "(code, label_uk, display_order, is_high_rate, is_retired, default_role_code) "
                "VALUES (:code, :label, 0, false, false, :source) "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(code=code, label=label, source=source)
        ).rowcount
        # Repair, then rely on it, exactly as b4e9a1f2c703 does: a hand-typed
        # row could be retired, and a retired post cannot be assigned to
        # anybody — the instruction is that these two titles are usable.
        restored = bind.execute(
            sa.text(
                "UPDATE specializations SET is_retired = false "
                "WHERE code = :code AND is_retired IS NOT false"
            ).bindparams(code=code)
        ).rowcount
        print(f"[МІГРАЦІЯ] Посаду «{label}» додано: {added}, повернуто в ужиток: {restored}")

        spec = bind.execute(
            sa.text(
                "SELECT id, display_order, default_role_code FROM specializations "
                "WHERE code = :code"
            ).bindparams(code=code)
        ).one()
        post_code = f"{POST_PREFIX}{spec.id}"
        if spec.default_role_code == post_code:
            # Already a D1 post: its rights are whatever «Права посади» says
            # they are, and that screen is where they belong.
            print(f"[МІГРАЦІЯ] Посада «{label}» уже має власний набір ({post_code}), прав: 0")
            continue

        # The D1 clone, b8e2d4a7c951's shape. The clone source is the whole
        # safety of the thing: cloned from «Працівник», which is what
        # `seed_post_bundle` defaults to, the first dossier save would demote
        # the wearer of this post to rank 0.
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
                label=label,
                place=POST_DISPLAY_BASE + spec.display_order,
                source=source,
            )
        )
        copied = bind.execute(
            sa.text(
                "INSERT INTO role_permissions (role_code, permission_code) "
                "SELECT :post, rp.permission_code FROM role_permissions rp "
                "WHERE rp.role_code = :source "
                "ON CONFLICT DO NOTHING"
            ).bindparams(post=post_code, source=source)
        ).rowcount
        bind.execute(
            sa.text(
                "UPDATE specializations SET default_role_code = :post WHERE id = :id"
            ).bindparams(post=post_code, id=spec.id)
        )
        print(f"[МІГРАЦІЯ] Набір прав посади «{label}» створено ({post_code}), прав: {copied}")

    # --- 4. The shift supervisor's chair ------------------------------------
    # Onto `shift_lead` itself and not onto the post's `post_{id}` clone: the
    # named bundle is the row the owner opens in «Системні ролі», and a row
    # there with nobody on it would be a line on a map with nobody standing on
    # it. The post keeps its clone for whoever is registered onto it next.
    # Same shape as the director, who goes on wearing `super_admin`.
    if not shift_lead_ready:
        # The refusal in step 2 already said why and what to do; this line
        # keeps the count where a normal deploy log has it.
        print(f"[МІГРАЦІЯ] Керівників зміни переведено на набір «{SHIFT_LEAD_LABEL}»: 0")
    else:
        moved = bind.execute(
            sa.text(
                "UPDATE workers SET system_role = :lead, "
                "granted_permissions = '{}', revoked_permissions = '{}', "
                "token_version = token_version + 1, "
                "role_notice_from = :old, role_notice_at = NOW() "
                "WHERE specialization = :spec AND system_role = :old "
                "RETURNING full_name, unique_code"
            ).bindparams(lead=SHIFT_LEAD, spec=SHIFT_SUPERVISOR_POST, old=SUPER_ADMIN)
        ).fetchall()
        for full_name, unique_code in moved:
            number = unique_code or NO_NUMBER
            print(f"[МІГРАЦІЯ]   {full_name} (№{number}): {SUPER_ADMIN} → {SHIFT_LEAD}")
            bind.execute(
                sa.text(
                    "INSERT INTO admin_action_logs (admin_name, action_type, description) "
                    "VALUES (:a, :t, :d)"
                ).bindparams(
                    a=JOURNAL_ADMIN,
                    t=JOURNAL_ACTION,
                    d=(
                        f"Набір прав '{full_name}' (№{number}): "
                        f"«{NEW_LABEL}» → «{SHIFT_LEAD_LABEL}» — відповідно до посади"
                    ),
                )
            )
        print(f"[МІГРАЦІЯ] Керівників зміни переведено на набір «{SHIFT_LEAD_LABEL}»: {len(moved)}")


def downgrade() -> None:
    """Back to one bundle at the top, undoing exactly what the upgrade did.

    Two rules, and both of them are about doing no more than that. Only the
    people step 4 moved are moved back, found by the mark it left on them; and
    only rows nobody wears and nothing points at are deleted.

    The two dictionary rows are the part that usually stays: on the plant the
    director and the shift supervisor carry those codes in
    `workers.specialization`, and deleting a post out from under a person
    leaves the dossier showing a job title the dictionary cannot explain. A
    post that stays keeps its own `post_{id}` bundle with it, because
    `fk_specializations_default_role_code` is RESTRICT — that bundle then
    outlives «Керівник зміни» itself, which is the honest outcome rather than
    a failed downgrade at six in the morning.
    """
    bind = op.get_bind()

    # --- The chair, back where step 4 found it ------------------------------
    # Identified by the mark the upgrade left rather than by "everybody on
    # «Керівник зміни»": the bundle it wrote AND the `role_notice_from` it
    # stamped, together. Anybody registered onto the post after the deploy
    # wears his post's own `post_{id}` clone and carries a notice from that
    # clone, so he fails both arms and stays where the plant put him — a
    # downgrade must not promote a stranger onto the break-glass bundle.
    #
    # The overlay arrays are deliberately NOT rewritten here. The upgrade
    # emptied them, and emptying them a second time would silently discard
    # whatever a human has ticked since; the originals cannot be reconstructed
    # either way, so the reverse touches nothing it is unable to restore.
    returned = bind.execute(
        sa.text(
            "UPDATE workers SET system_role = :back, "
            "token_version = token_version + 1, "
            "role_notice_from = NULL, role_notice_at = NULL "
            "WHERE system_role = :lead AND role_notice_from = :back"
        ).bindparams(back=SUPER_ADMIN, lead=SHIFT_LEAD)
    ).rowcount
    print(f"[МІГРАЦІЯ] Повернуто на «{OLD_LABEL}» з набору «{SHIFT_LEAD_LABEL}»: {returned}")

    for code, label, _source in POSTS:
        spec = bind.execute(
            sa.text("SELECT id FROM specializations WHERE code = :code").bindparams(code=code)
        ).first()
        if spec is None:
            print(f"[МІГРАЦІЯ] Посади «{label}» немає — нічого повертати: 0")
            continue
        post_code = f"{POST_PREFIX}{spec.id}"

        removed = bind.execute(
            sa.text(
                "DELETE FROM specializations WHERE code = :code "
                "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.specialization = :code)"
            ).bindparams(code=code)
        ).rowcount
        print(f"[МІГРАЦІЯ] Посаду «{label}» вилучено: {removed}")

        # Its rights go with it: fk_role_permissions_role_code is CASCADE.
        # Nobody was ever put on these clones by this migration, but somebody
        # registered onto the post since the deploy may be wearing one, and
        # the surviving dictionary row still names it as its default.
        dropped = bind.execute(
            sa.text(
                "DELETE FROM roles WHERE code = :post "
                "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.system_role = :post) "
                "AND NOT EXISTS "
                "(SELECT 1 FROM specializations s WHERE s.default_role_code = :post)"
            ).bindparams(post=post_code)
        ).rowcount
        print(f"[МІГРАЦІЯ] Набір прав посади «{label}» вилучено: {dropped}")

    # The bundle itself, on the same two conditions: a worn bundle cannot
    # vanish (fk_workers_system_role is RESTRICT) and neither can one a post
    # still names as its default. Plus a third, `is_builtin`, which is the
    # other half of step 2's refusal: if this deploy found a stranger under
    # the code and left it alone, the downgrade has no business deleting it
    # either. Only a migration ever writes that flag — `create_role` hardcodes
    # False — so it reads as «this row is ours». What the owner has ticked ON
    # our row since is not protected by it, and should not be: extra rights on
    # «Керівник зміни» go when «Керівник зміни» goes.
    lead_dropped = bind.execute(
        sa.text(
            "DELETE FROM roles WHERE code = :code AND is_builtin "
            "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.system_role = :code) "
            "AND NOT EXISTS (SELECT 1 FROM specializations s WHERE s.default_role_code = :code)"
        ).bindparams(code=SHIFT_LEAD)
    ).rowcount
    print(f"[МІГРАЦІЯ] Набір прав «{SHIFT_LEAD_LABEL}» вилучено: {lead_dropped}")

    relabelled = bind.execute(
        sa.text(
            "UPDATE roles SET label_uk = :old WHERE code = :code AND label_uk = :new"
        ).bindparams(old=OLD_LABEL, code=SUPER_ADMIN, new=NEW_LABEL)
    ).rowcount
    print(f"[МІГРАЦІЯ] «{NEW_LABEL}» перейменовано назад на «{OLD_LABEL}»: {relabelled}")
