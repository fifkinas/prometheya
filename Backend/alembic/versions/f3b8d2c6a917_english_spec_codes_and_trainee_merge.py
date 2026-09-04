"""English spec codes everywhere, and one «trainee» post instead of three

Revision ID: f3b8d2c6a917
Revises: e1a9d7c3b204
Create Date: 2026-09-03

The owner's rule of 03.09.2026: the database stores English codes only —
Ukrainian is what people read, never what rows hold. Two things violated it.
Director-typed posts («Стажер паяльщик», «Стажер зварник», anything added by
hand) live in `specializations.code` as Cyrillic, and the same strings are
stamped into `workers.specialization`, `attendances.spec_code`,
`paid_days.spec_code`, `trainee_promotions.spec_code` and
`trainee_promotions.chosen_spec`.

Four steps, repair before constrain:

1.  `label_uk` joins the dictionary: what a person reads moves into its own
    column, translated for the seeded English codes through a snapshot frozen
    here (a data migration must produce the same result five years from now,
    so it never imports the live map), and equal to the old code for the
    director-typed rows — for those the code WAS the label.
2.  Every trainee post merges into the single English `trainee` row: the
    5-day trial belongs to the PERSON, not to a solder/weld flavour of being
    new (owner decision, 03.09.2026). All six stamp sites move in the same
    transaction, wearers of the dead posts' `post_{id}` bundles move onto the
    trainee post's bundle (with a token bump — the bundles could have been
    edited apart), and the dead rows and bundles go. The merged row's
    `trainee_next_posts` becomes NULL: «ask, offer everything ordinary»,
    which is the promotion flow the owner chose.
3.  Every remaining non-slug code is transliterated to one, same six sites,
    label kept in `label_uk`. `is_high_rate` travels with its row and the
    stamps move with their days, so `day_amount` prices every historic day
    exactly as before — the migration ASSERTS the trainee sources are
    low-rate AND that the `trainee` row they pour into is, and aborts loudly
    rather than repricing anybody. It never writes that flag itself: the
    director owns it from «Довідник посад».
4.  Only then the constraint: `specializations.code` must match
    `^[a-z0-9_]+$`. Orphan free text in `workers.specialization` and old
    attendance stamps that match no dictionary row are left alone — they
    already price LOW and display verbatim, and no CHECK lands on them.

`salary_report_runs.high_rate_codes` is deliberately untouched: it is the
frozen record of what a finished report was computed FROM, and rewriting
inputs after the fact would make the archive lie about itself.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f3b8d2c6a917"
down_revision: str | None = "e1a9d7c3b204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen 03.09.2026 from core.schemas.ROLE_TRANSLATIONS — the labels of the
# seeded English codes. Copied whole, like e1a9d7c3b204 did and for the same
# reason: this file and the seeder must not disagree later.
SEEDED_LABELS = {
    "solderer": "Паяльник",
    "welder": "Зварник",
    "handyman": "Різноробочий",
    "packer": "Пакувальник",
    "preparator": "Препаратор",
    "feeder": "Фідер",
    "assembler": "Оператор позиції комплектування",
    "trainee": "Стажер",
    "connector_solderer": "Паяльник конекторів",
    "storekeeper": "Комірник",
    "student": "Студент",
    "senior_solderer": "Старший паяльник",
    "senior_welder": "Старший зварник",
    "group_leader": "Груп лідер",
    "industrial_engineer": "Індастріал інженер",
    "product_engineer": "Продукт інженер",
    "programmer": "Програміст",
    "shift_supervisor": "Керівник зміни",
    "director": "Директор",
    "worker": "Різноробочий",
    "sub_admin": "Бригадир",
    "super_admin": "Керівник",
    "hr": "HR-Менеджер",
}

# Frozen transliteration, Ukrainian first with the Russian-only letters after:
# the two hand-typed trainee posts are Russian spelling («паяльщик»), and a
# director's keyboard produces either language. Lossy on purpose — the slug is
# an identifier, `label_uk` keeps the spelling.
TRANSLIT = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "h",
    "ґ": "g",
    "д": "d",
    "е": "e",
    "є": "ie",
    "ж": "zh",
    "з": "z",
    "и": "y",
    "і": "i",
    "ї": "i",
    "й": "i",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "kh",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ь": "",
    "ю": "iu",
    "я": "ia",
    "ё": "e",
    "ъ": "",
    "ы": "y",
    "э": "e",
}

# The places a specialization code is stored outside the dictionary itself:
# these five columns, plus the `trainee_next_posts` array `_repoint` handles
# separately. `chosen_spec` is the post a resolved promotion moved somebody
# INTO — a code stamped exactly like the others, and a resolved question is
# read back on the dossier long after it was answered. Anything new that
# stores codes must join this list — the repair scripts test exactly these.
STAMP_SITES = (
    ("workers", "specialization"),
    ("attendances", "spec_code"),
    ("paid_days", "spec_code"),
    ("trainee_promotions", "spec_code"),
    ("trainee_promotions", "chosen_spec"),
)

SLUG_RE = "^[a-z0-9_]+$"


def _slugify(code: str) -> str:
    out: list[str] = []
    for ch in code.lower():
        if ch in TRANSLIT:
            out.append(TRANSLIT[ch])
        elif ch.isascii() and (ch.isalnum() or ch == "_"):
            out.append(ch)
        else:
            out.append("_")
    slug = "".join(out)
    while "__" in slug:
        slug = slug.replace("__", "_")
    slug = slug.strip("_")
    # A code of only punctuation still has to become SOMETHING unique; the
    # collision loop below appends the suffix that makes it so.
    return slug or "post"


def _repoint(bind, old: str, new: str) -> dict[str, int]:
    """Move one code across every stamp site. Returns per-site row counts."""
    moved = {}
    for table, column in STAMP_SITES:
        # f-string SQL is safe here: table/column come from the frozen list above.
        moved[f"{table}.{column}"] = bind.execute(
            sa.text(f"UPDATE {table} SET {column} = :new WHERE {column} = :old").bindparams(
                new=new, old=old
            )
        ).rowcount
    # Array elements: a trainee post may name the old code as a landing post.
    moved["trainee_next_posts"] = bind.execute(
        sa.text(
            "UPDATE specializations "
            "SET trainee_next_posts = array_replace(trainee_next_posts, "
            "CAST(:old AS VARCHAR), CAST(:new AS VARCHAR)) "
            "WHERE :old = ANY(trainee_next_posts)"
        ).bindparams(old=old, new=new)
    ).rowcount
    return moved


def _ensure_trainee_row(bind) -> int:
    """The English `trainee` row, flagged and carrying its own post bundle."""
    bind.execute(
        sa.text(
            "INSERT INTO specializations "
            "(code, is_retired, is_high_rate, is_trainee, label_uk) "
            "VALUES ('trainee', false, false, true, 'Стажер') "
            # Column inference, not a constraint name: the unique arrived with
            # the table and its name differs between create_all and alembic.
            "ON CONFLICT (code) DO NOTHING"
        )
    )
    # Rows that predate the flags: the seeded `trainee` exists on production
    # with is_trainee already true (c4d8b1f7a293), but this migration must
    # also hold on a database where that repair never ran. Only the trial flag
    # is written. `is_high_rate` belongs to the director — the toggle is in
    # «Довідник посад» — and forcing it to false would reprice every
    # attendance and paid day already stamped 'trainee' downward, which is the
    # exact harm the source-row assert in upgrade() aborts over. A row this
    # INSERT just created already carries the low rate.
    bind.execute(sa.text("UPDATE specializations SET is_trainee = true WHERE code = 'trainee'"))
    # The same payroll invariant from the other side: the merge pours the
    # low-rate flavours' history INTO this row, so a high-rate target reprices
    # those days upward. Nothing here can guess which rate the plant meant.
    if bind.execute(
        sa.text("SELECT is_high_rate FROM specializations WHERE code = 'trainee'")
    ).scalar():
        raise RuntimeError(
            "The merge target 'trainee' is flagged high-rate; merging the low-rate "
            "trainee history into it would change historic pay — every day stamped "
            "'trainee' would price at the high rate. Set the flag by hand (the toggle "
            "is «Довідник посад»), then re-run the migration."
        )
    trainee_id = bind.execute(
        sa.text("SELECT id FROM specializations WHERE code = 'trainee'")
    ).scalar()

    post_code = f"post_{trainee_id}"
    has_bundle = bind.execute(
        sa.text("SELECT 1 FROM roles WHERE code = :code").bindparams(code=post_code)
    ).scalar()
    if not has_bundle:
        # The clone b8e2d4a7c951 would have made, from the same source a fresh
        # trainee post would get at runtime: the `worker` floor.
        bind.execute(
            sa.text(
                "INSERT INTO roles (code, label_uk, rank, display_order, "
                "is_builtin, is_management, long_session, is_post_base) "
                "SELECT :post, 'Стажер', r.rank, r.display_order, "
                "false, r.is_management, r.long_session, true "
                "FROM roles r WHERE r.code = 'worker'"
            ).bindparams(post=post_code)
        )
        bind.execute(
            sa.text(
                "INSERT INTO role_permissions (role_code, permission_code) "
                "SELECT :post, permission_code FROM role_permissions "
                "WHERE role_code = 'worker'"
            ).bindparams(post=post_code)
        )
        bind.execute(
            sa.text(
                "UPDATE specializations SET default_role_code = :post WHERE id = :id"
            ).bindparams(post=post_code, id=trainee_id)
        )
    return trainee_id


def upgrade() -> None:
    bind = op.get_bind()

    # --- 1. label_uk ---------------------------------------------------------
    # Both backfills below fill NULLs only, and that is load-bearing rather
    # than tidy: the downgrade keeps the column and its data, so a downgrade
    # followed by a re-upgrade meets labels a director typed. Evidence fills
    # blanks; it never overwrites a name a person wrote.
    op.execute("ALTER TABLE specializations ADD COLUMN IF NOT EXISTS label_uk VARCHAR")
    for code, label in SEEDED_LABELS.items():
        bind.execute(
            sa.text(
                "UPDATE specializations SET label_uk = :label "
                "WHERE code = :code AND label_uk IS NULL"
            ).bindparams(label=label, code=code)
        )
    # For everything a director typed, the code has been the label all along.
    labelled = bind.execute(
        sa.text("UPDATE specializations SET label_uk = code WHERE label_uk IS NULL")
    ).rowcount
    print(f"[МІГРАЦІЯ] Посад отримали label_uk з власного коду: {labelled}")
    op.execute("ALTER TABLE specializations ALTER COLUMN label_uk SET NOT NULL")

    # --- 2. one trainee post -------------------------------------------------
    trainee_id = _ensure_trainee_row(bind)
    trainee_post = f"post_{trainee_id}"

    doomed = bind.execute(
        sa.text(
            "SELECT id, code, is_high_rate FROM specializations "
            "WHERE is_trainee AND code <> 'trainee'"
        )
    ).all()
    for row in doomed:
        # The payroll invariant this whole file bends around: a merged stamp
        # must price exactly as it did. Every trainee flavour is LOW rate; a
        # database where one is not is a database this migration does not
        # understand, and guessing here would reprice somebody's history.
        if row.is_high_rate:
            raise RuntimeError(
                f"Trainee post «{row.code}» is flagged high-rate; merging it into "
                "'trainee' (low-rate) would change historic pay. Fix the row "
                "by hand, then re-run the migration."
            )

    for row in doomed:
        moved = _repoint(bind, row.code, "trainee")
        old_post = f"post_{row.id}"
        # Rights first, dictionary second, bundle last: the FK under
        # default_role_code is RESTRICT, so a wearer this UPDATE misses fails
        # the migration loudly instead of losing their login silently.
        wearers = bind.execute(
            sa.text(
                "UPDATE workers SET system_role = :new_post, "
                "token_version = token_version + 1 "
                "WHERE system_role = :old_post"
            ).bindparams(new_post=trainee_post, old_post=old_post)
        ).rowcount
        bind.execute(sa.text("DELETE FROM specializations WHERE id = :id").bindparams(id=row.id))
        bind.execute(sa.text("DELETE FROM roles WHERE code = :code").bindparams(code=old_post))
        stamps = ", ".join(f"{site}: {n}" for site, n in moved.items() if n)
        print(
            f"[МІГРАЦІЯ] «{row.code}» → trainee (носіїв набору: {wearers}; {stamps or 'без стемпів'})"
        )

    # The merged post's endings are a per-flavour idea; the single trainee has
    # none, which the promotion flow reads as «ask, and offer every ordinary
    # post» — the owner's chosen behaviour.
    op.execute("UPDATE specializations SET trainee_next_posts = NULL WHERE code = 'trainee'")

    # --- 3. slugs for the rest -----------------------------------------------
    foreign = bind.execute(
        sa.text("SELECT id, code FROM specializations WHERE code !~ :re ORDER BY id").bindparams(
            re=SLUG_RE
        )
    ).all()
    taken = {r.code for r in bind.execute(sa.text("SELECT code FROM specializations")).all()}
    for row in foreign:
        slug = base = _slugify(row.code)
        n = 2
        while slug in taken:
            slug = f"{base}_{n}"
            n += 1
        taken.add(slug)
        moved = _repoint(bind, row.code, slug)
        bind.execute(
            sa.text("UPDATE specializations SET code = :slug WHERE id = :id").bindparams(
                slug=slug, id=row.id
            )
        )
        stamps = ", ".join(f"{site}: {n}" for site, n in moved.items() if n)
        print(f"[МІГРАЦІЯ] «{row.code}» → {slug} ({stamps or 'без стемпів'})")

    # --- 4. the constraint ---------------------------------------------------
    op.execute("ALTER TABLE specializations DROP CONSTRAINT IF EXISTS ck_specializations_code_slug")
    op.execute(
        "ALTER TABLE specializations ADD CONSTRAINT ck_specializations_code_slug "
        f"CHECK (code ~ '{SLUG_RE}')"
    )


def downgrade() -> None:
    """The constraints come off; every word a person reads stays.

    The merge and the transliteration are one-way: which trainee flavour a
    stamp used to carry is gone, and the previous revision reads slug codes
    perfectly well (every reader falls back to displaying the code). A
    downgrade that invented Cyrillic back would be fiction.

    `label_uk` is NOT dropped. For a post a director typed by hand the
    original Ukrainian name survives the upgrade ONLY in that column — the
    code beside it became a latin slug («мотальник» -> 'motalnyk') — so the
    column holds the last copy of a name nothing else can reconstruct.
    Dropping it and coming back up would leave latin slugs on every screen a
    worker reads, permanently. Only the NOT NULL comes off, because the
    revision below writes dictionary rows without a label; the upgrade's
    backfill fills those NULLs and overwrites nothing.
    """
    op.execute("ALTER TABLE specializations DROP CONSTRAINT IF EXISTS ck_specializations_code_slug")
    op.execute("ALTER TABLE specializations ALTER COLUMN label_uk DROP NOT NULL")
    print("[МІГРАЦІЯ] Злиття стажерських посад і транслітерація кодів незворотні — лишаються")
    print("[МІГРАЦІЯ] Колонку label_uk збережено: для посад, доданих вручну, це єдина копія назви")
