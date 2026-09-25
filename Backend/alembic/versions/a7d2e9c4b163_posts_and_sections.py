"""Who may assign a post, what a bundle opens in the panel, and which group a post is in

Revision ID: a7d2e9c4b163
Revises: e4c9a7b2f150
Create Date: 2026-09-24

Batch «Р», the schema half of items «Р-15», «Р-16» and «Р-20». One file because
all three land in one 06:30 window and two of them touch the same two tables;
three migrations over one morning is three deploys over one dictionary.

**«Р-15». A senior may assign the posts of his own trade.** Today he may assign
nothing at all: the route is gated on `register_workers`, which the `senior`
bundle does not hold, so a senior who wants his welder made a welder walks to
the foreman. The right added here, `assign_trade_posts`, is deliberately NOT
`register_workers` cut smaller -- it opens one route for people already inside
that senior's reach, and the service is what refuses everything else. The seed
reaches the builtin `senior` and, the «F2» arm, every post base that is itself a
senior post: since «Д1» a live senior wears his post's own clone, so seeding the
builtin alone would change nothing for the two seniors on the floor.

**«Р-16». A bundle may open fewer sections than its rights allow.** The panel's
nav is gated per section by one permission each, and that cannot open one of two
sections whose gate is the same right -- «Огляд» and «Якість» both read
`view_all_logs`, so a bundle holding it opens both or neither. The new column is
that sentence: NULL means «every section this bundle's rights already allow»,
which is today's rule and what every existing row keeps, and a list narrows it
further. It never widens -- the permission stays the floor -- so a value here
can take a section away and can never hand one out.

Two gates move so the group leader's three sections are reachable at all:
«Принтери» leaves `manage_system` for the new `manage_printers`, and «Журнал»
leaves it for the new `view_action_logs` (the button that empties the journal
keeps `delete_action_logs`, so the reading and the erasing part company).
Amended in place on 24.09.2026, before this file reached the plant: the first
draft moved «Журнал» onto `view_all_logs`, which every foreman and the HR
manager hold, and the journal carries temporary passwords, role changes,
stealth reasons and plain-text phone and e-mail edits -- the audit of
26.08.2026 (L-1) keeps it off that key, and the owner chose a right of its own.
Both gates are code changes; what this file does is seed each new right to the
three full-authority builtins and everywhere `manage_system` already sits, so
nobody loses a screen on the morning of the deploy.

**«Р-16», amended in place on 25.09.2026, before this file reached the plant:
there is no post deletion to hand down.** The first draft said an accepted
request ends with the post gone from the dictionary; the code has never deleted
a post -- «Вивести з ужитку» retires it, keeps everybody wearing it and is
undone by «Повернути». The owner's answer of 25.09.2026: an accepted request
retires the post, and only rank 5 and above retire one directly. So the two
bundles that decide or ask gain `manage_posts`, the right the dictionary opens
on: «Керівник зміни» (rank 5 holds every right, and without this one he would
hold the decision and not the screen it is made on) and the group leader's own
base (she adds and edits the posts below her rank, and asks for the rest). The
request table gains `decision_note`: a decline carries one line, and the person
who asked reads it a day later on the panel rather than only in a Telegram
message they may have missed.

**«Р-20». Posts have groups.** Four trade groups and management. The dictionary
is backfilled only where the repository already knows the answer -- the two
trades from the post→trade map, management from the fixed head of every roster,
and the two groups whose default post carries the group's own name. Everything
else is left NULL and counted out loud, because inventing a group for
«Пакувальник» or «Комірник» is a decision the head of HR makes on the post card,
not one a migration makes at 06:30 on the plant's behalf.

`is_group_default` is what the trainee picker falls back to when somebody
chooses a group and no post inside it: one per group, enforced by a partial
unique index rather than by hope.

**The downgrade is honest about one thing.** Sections, groups and defaults are
values a person typed; dropping the columns drops them, and no rollback can
guess them back. They are printed row by row before the drop, so a morning that
goes backwards leaves the list in the log that a morning going forwards again
has to retype. The three rights are deleted from `role_permissions`, which is
reversible by re-running this file.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 24 September 2026 forever, and an import reproduces whatever the
other file says next year (`f1b3c5e7a802:61-63`).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7d2e9c4b163"
down_revision: str | None = "e4c9a7b2f150"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# -- «Р-15» and «Р-16»: the three rights ----------------------------------------

ASSIGN_TRADE_POSTS = "assign_trade_posts"
MANAGE_PRINTERS = "manage_printers"
VIEW_ACTION_LOGS = "view_action_logs"

# The three bundles that hold everything, by the rule of «Р-16»: rank 5 and
# above is the plant's full authority, and every right this batch adds reaches
# them on the same morning it is added, so no screen appears for a foreman
# before it appears for the people who answer for him.
FULL_AUTHORITY = ["shift_lead", "super_admin", "programmer"]

# `senior` joins them for `assign_trade_posts` and for nothing else.
TRADE_ASSIGNERS = [*FULL_AUTHORITY, "senior"]

# The posts a senior leads, spelled out. `foreman_service.SENIOR_TRADES` is the
# living copy; this is 24.09.2026's, frozen, because the seed has to reach the
# clones of exactly these two posts and no others.
SENIOR_POSTS = ["senior_welder", "senior_solderer"]

MANAGE_SYSTEM = "manage_system"
# Not a new right: it has opened the post dictionary since 21.08.2026. Seeded
# here to the two bundles «Р-16» made deciders and askers (see the docstring).
MANAGE_POSTS = "manage_posts"
DOWNLOAD_EXCEL = "download_excel"
VIEW_WAREHOUSE = "view_warehouse"

# -- «Р-16»: the sections ---------------------------------------------------------

SECTIONS_COLUMN = "control_panel_sections"

LEAD_POST = "group_leader"

# «Огляд», «Принтери», «Журнал» -- the owner's answer of 20.09.2026 to what a
# group leader's panel is for. Spelled as the nav's own ids, because that is
# what the client filters on.
LEAD_SECTIONS = ["main", "printers", "audit"]

# What the same decision takes away. Both are rights, not sections: a section
# list can only narrow, so the day export and the warehouse had to go from the
# bundle itself or they would still be one URL away.
LEAD_LOSES = [DOWNLOAD_EXCEL, VIEW_WAREHOUSE]

# -- «Р-20»: the groups -----------------------------------------------------------

GROUP_SOLDERER = "solderer"
GROUP_WELDER = "welder"
GROUP_HANDYMAN = "handyman"
GROUP_FEEDER = "feeder"
GROUP_MANAGEMENT = "management"

POST_GROUPS = (
    GROUP_SOLDERER,
    GROUP_WELDER,
    GROUP_HANDYMAN,
    GROUP_FEEDER,
    GROUP_MANAGEMENT,
)

# The backfill, and nothing beyond it. Two trades from `core/print_roles.py`'s
# map as it stands today, management from `spec_order._MANAGEMENT_HEAD` minus
# the three codes that are bundles rather than dictionary posts. A post absent
# here keeps NULL: see the module docstring.
GROUP_BY_POST = {
    "welder": GROUP_WELDER,
    "senior_welder": GROUP_WELDER,
    "solderer": GROUP_SOLDERER,
    "connector_solderer": GROUP_SOLDERER,
    "senior_solderer": GROUP_SOLDERER,
    "feeder": GROUP_FEEDER,
    "handyman": GROUP_HANDYMAN,
    "programmer": GROUP_MANAGEMENT,
    "director": GROUP_MANAGEMENT,
    "shift_supervisor": GROUP_MANAGEMENT,
    "hr_manager": GROUP_MANAGEMENT,
}

# The post a group falls back to when the picker is answered with a group and
# no post. Derived, not chosen: it is the post whose code IS the group's name,
# which is true for all four trade groups and for none of management -- and
# management is never offered to a trainee anyway.
GROUP_DEFAULT_POSTS = {
    GROUP_WELDER: "welder",
    GROUP_SOLDERER: "solderer",
    GROUP_FEEDER: "feeder",
    GROUP_HANDYMAN: "handyman",
}

GROUP_COLUMN = "group_code"
GROUP_DEFAULT_COLUMN = "is_group_default"
CK_GROUP = "ck_specializations_group"
CK_GROUP_DEFAULT = "ck_specializations_group_default_in_a_group"
UQ_GROUP_DEFAULT = "uq_specializations_group_default"

# -- «Р-16»: asking for a post to be deleted --------------------------------------

REQUESTS_TABLE = "post_deletion_requests"
REQUEST_STATUSES = ("open", "accepted", "declined")
CK_REQUEST_STATUS = "ck_post_deletion_requests_status"
UQ_REQUEST_OPEN = "uq_post_deletion_requests_open"


def _table_exists(conn, name: str) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{name}') IS NOT NULL").scalar())


def _constraints(conn, table: str) -> set[str]:
    rows = conn.execute(
        sa.text("SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:t)"),
        {"t": f"public.{table}"},
    ).fetchall()
    return {row[0] for row in rows}


def _drop_constraint(conn, table: str, name: str) -> None:
    if name in _constraints(conn, table):
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()

    _rights(conn)
    _sections(conn)
    _group_leader_bundle(conn)
    _deletion_requests(conn)
    _post_groups(conn)


def _rights(conn) -> None:
    """Seed `assign_trade_posts`, `manage_printers` and `view_action_logs`."""
    # Arm one, the builtins, by code and only while the row is still the
    # image's own (`f1b3c5e7a802`, through `e4c9a7b2f150`).
    trade = conn.execute(
        sa.text(
            "WITH added AS ("
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :right FROM roles r "
            "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
            "ON CONFLICT DO NOTHING RETURNING role_code"
            ") SELECT count(DISTINCT role_code) FROM added"
        ),
        {"right": ASSIGN_TRADE_POSTS, "codes": TRADE_ASSIGNERS},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «assign_trade_posts»: {trade}")

    # Arm two, the «F2» arm: a live senior wears his post's own clone, so the
    # builtin above reaches nobody on the floor by itself.
    clones = conn.execute(
        sa.text(
            "WITH added AS ("
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :right FROM roles r "
            "JOIN specializations s ON s.default_role_code = r.code "
            "WHERE r.is_post_base AND s.code = ANY(CAST(:posts AS text[])) "
            "ON CONFLICT DO NOTHING RETURNING role_code"
            ") SELECT count(DISTINCT role_code) FROM added"
        ),
        {"right": ASSIGN_TRADE_POSTS, "posts": SENIOR_POSTS},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Наборів посад старших, що отримали «assign_trade_posts»: {clones}")

    # The two rights split off `manage_system` on the same morning follow it
    # the same way: the printers and the journal.
    for right in (MANAGE_PRINTERS, VIEW_ACTION_LOGS):
        _follow_manage_system(conn, right)

    _manage_posts(conn)


def _manage_posts(conn) -> None:
    """`manage_posts` to «Керівник зміни» and to the group leader's base.

    The builtin arm names the three full-authority bundles, as every arm of
    this file does, although two of them have held the right since 21.08.2026:
    ON CONFLICT makes that free, and the count printed is the one that moved.
    """
    top = conn.execute(
        sa.text(
            "WITH added AS ("
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :right FROM roles r "
            "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
            "ON CONFLICT DO NOTHING RETURNING role_code"
            ") SELECT count(DISTINCT role_code) FROM added"
        ),
        {"right": MANAGE_POSTS, "codes": FULL_AUTHORITY},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{MANAGE_POSTS}»: {top}")

    lead = conn.execute(
        sa.text(
            "WITH added AS ("
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :right FROM roles r "
            "JOIN specializations s ON s.default_role_code = r.code "
            "WHERE r.is_post_base AND s.code = :post "
            "ON CONFLICT DO NOTHING RETURNING role_code"
            ") SELECT count(DISTINCT role_code) FROM added"
        ),
        {"right": MANAGE_POSTS, "post": LEAD_POST},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Набір посади «Груп лідер» отримав «{MANAGE_POSTS}»: {lead}")


def _follow_manage_system(conn, right: str) -> None:
    """Seed a right split off `manage_system`: top three, its holders, the lead.

    Arm one reaches the top three by code, because «Керівник зміни» never held
    `manage_system` and arm two would pass over him -- the rule of «Р-16»: rank
    5 and above hold every right this batch adds, on the morning it is added.
    Arm two follows `manage_system` wherever it already sits, so the split of a
    gate costs nobody a screen. Arm three is the group leader's own base, the
    bundle the split was made for.
    """
    top = conn.execute(
        sa.text(
            "WITH added AS ("
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :right FROM roles r "
            "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
            "ON CONFLICT DO NOTHING RETURNING role_code"
            ") SELECT count(DISTINCT role_code) FROM added"
        ),
        {"right": right, "codes": FULL_AUTHORITY},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{right}»: {top}")

    holders = conn.execute(
        sa.text(
            "WITH added AS ("
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT DISTINCT rp.role_code, :right FROM role_permissions rp "
            "WHERE rp.permission_code = :system "
            "ON CONFLICT DO NOTHING RETURNING role_code"
            ") SELECT count(DISTINCT role_code) FROM added"
        ),
        {"right": right, "system": MANAGE_SYSTEM},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Наборів із «manage_system», що отримали «{right}»: {holders}")

    lead = conn.execute(
        sa.text(
            "WITH added AS ("
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :right FROM roles r "
            "JOIN specializations s ON s.default_role_code = r.code "
            "WHERE r.is_post_base AND s.code = :post "
            "ON CONFLICT DO NOTHING RETURNING role_code"
            ") SELECT count(DISTINCT role_code) FROM added"
        ),
        {"right": right, "post": LEAD_POST},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Набір посади «Груп лідер» отримав «{right}»: {lead}")


def _sections(conn) -> None:
    """The column, and the one bundle that ships with a value in it.

    No CHECK: the ids are the client's nav, which gains and loses a section
    with a deploy, and a constraint over them would turn a frontend rename into
    a failed migration. An id nobody recognises is skipped when the nav filters
    -- the narrowing direction, which is the safe one.
    """
    op.execute(f"ALTER TABLE roles ADD COLUMN IF NOT EXISTS {SECTIONS_COLUMN} VARCHAR[]")
    op.execute(f"ALTER TABLE roles ALTER COLUMN {SECTIONS_COLUMN} DROP DEFAULT")

    # An empty array is «no sections at all», which is not a thing a director
    # can mean from the screen and is a shape a hand-made row can arrive in.
    emptied = conn.execute(
        sa.text(
            f"WITH fixed AS (UPDATE roles SET {SECTIONS_COLUMN} = NULL "
            f"WHERE {SECTIONS_COLUMN} IS NOT NULL AND cardinality({SECTIONS_COLUMN}) = 0 "
            "RETURNING 1) SELECT count(*) FROM fixed"
        )
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Порожніх переліків розділів очищено: {emptied}")

    seeded = conn.execute(
        sa.text(
            f"WITH fixed AS (UPDATE roles r SET {SECTIONS_COLUMN} = CAST(:sections AS varchar[]) "
            "FROM specializations s "
            f"WHERE s.default_role_code = r.code AND s.code = :post AND r.is_post_base "
            f"AND r.{SECTIONS_COLUMN} IS NULL RETURNING 1) SELECT count(*) FROM fixed"
        ),
        {"sections": LEAD_SECTIONS, "post": LEAD_POST},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Наборів із заданим переліком розділів: {seeded}")


def _group_leader_bundle(conn) -> None:
    """The two rights the owner's decision of 20.09.2026 takes off that post.

    Off the bundle, not off the person: a director who wants either of them
    back ticks it in «Права посади», and a personal override is untouched here.
    """
    removed = conn.execute(
        sa.text(
            "WITH gone AS (DELETE FROM role_permissions rp USING roles r, specializations s "
            "WHERE rp.role_code = r.code AND s.default_role_code = r.code "
            "AND r.is_post_base AND s.code = :post "
            "AND rp.permission_code = ANY(CAST(:rights AS text[])) RETURNING 1) "
            "SELECT count(*) FROM gone"
        ),
        {"post": LEAD_POST, "rights": LEAD_LOSES},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Прав знято з набору посади «Груп лідер»: {removed}")


def _deletion_requests(conn) -> None:
    """«Запросити видалення» below rank 5: a request somebody answers.

    An accepted request retires the post -- it is never deleted (amended
    25.09.2026, see the docstring). The post is still named by a text copy
    rather than a foreign key: the copy is what the request said at the time,
    and it survives a later rename of the post.
    """
    if _table_exists(conn, REQUESTS_TABLE):
        print(f"[МІГРАЦІЯ] Таблиця «{REQUESTS_TABLE}» вже існує — створення пропущено")
    else:
        op.create_table(
            REQUESTS_TABLE,
            sa.Column("id", sa.Integer(), primary_key=True, index=True),
            sa.Column("spec_code", sa.String(length=64), nullable=False),
            sa.Column("spec_label", sa.String(length=120), nullable=False),
            sa.Column(
                "requested_by_id",
                sa.Integer(),
                sa.ForeignKey(
                    "workers.id",
                    name="fk_post_deletion_requests_worker",
                    ondelete="SET NULL",
                ),
                nullable=True,
            ),
            sa.Column("requested_by_name", sa.String(length=120), nullable=False),
            sa.Column("reason", sa.String(length=300), nullable=False, server_default=""),
            sa.Column(
                "status",
                sa.String(length=16),
                nullable=False,
                server_default=REQUEST_STATUSES[0],
            ),
            sa.Column("decided_by_name", sa.String(length=120), nullable=True),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("decision_note", sa.String(length=300), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("NOW()"),
            ),
            sa.CheckConstraint(
                f"status IN ({_quoted(REQUEST_STATUSES)})",
                name=CK_REQUEST_STATUS,
            ),
        )
        op.create_index(
            "ix_post_deletion_requests_created_at",
            REQUESTS_TABLE,
            ["created_at"],
        )
        print("[МІГРАЦІЯ] Таблицю запитів на видалення посад створено порожньою: 0")

    # A table made by the first draft of this file carries no note column.
    op.execute(f"ALTER TABLE {REQUESTS_TABLE} ADD COLUMN IF NOT EXISTS decision_note VARCHAR(300)")

    # One open request per post, so two foremen asking twice is one question.
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {UQ_REQUEST_OPEN} "
        f"ON {REQUESTS_TABLE} (spec_code) WHERE status = '{REQUEST_STATUSES[0]}'"
    )


def _post_groups(conn) -> None:
    """`group_code` and `is_group_default` on the post dictionary."""
    _drop_constraint(conn, "specializations", CK_GROUP)
    _drop_constraint(conn, "specializations", CK_GROUP_DEFAULT)

    op.execute(f"ALTER TABLE specializations ADD COLUMN IF NOT EXISTS {GROUP_COLUMN} VARCHAR(16)")
    op.execute(f"ALTER TABLE specializations ALTER COLUMN {GROUP_COLUMN} DROP DEFAULT")
    op.execute(
        f"ALTER TABLE specializations ADD COLUMN IF NOT EXISTS {GROUP_DEFAULT_COLUMN} BOOLEAN"
    )
    op.execute(
        f"UPDATE specializations SET {GROUP_DEFAULT_COLUMN} = false "
        f"WHERE {GROUP_DEFAULT_COLUMN} IS NULL"
    )
    op.execute(f"ALTER TABLE specializations ALTER COLUMN {GROUP_DEFAULT_COLUMN} SET DEFAULT false")
    op.execute(f"ALTER TABLE specializations ALTER COLUMN {GROUP_DEFAULT_COLUMN} SET NOT NULL")

    # Repair, before either constraint: a hand-typed group outside the five.
    unknown = conn.execute(
        sa.text(
            f"WITH fixed AS (UPDATE specializations SET {GROUP_COLUMN} = NULL "
            f"WHERE {GROUP_COLUMN} IS NOT NULL "
            f"AND {GROUP_COLUMN} <> ALL(CAST(:groups AS text[])) RETURNING 1) "
            "SELECT count(*) FROM fixed"
        ),
        {"groups": list(POST_GROUPS)},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Невідомих груп посад очищено: {unknown}")

    filled = 0
    for post, group in GROUP_BY_POST.items():
        filled += conn.execute(
            sa.text(
                f"WITH fixed AS (UPDATE specializations SET {GROUP_COLUMN} = :group "
                f"WHERE code = :post AND {GROUP_COLUMN} IS NULL RETURNING 1) "
                "SELECT count(*) FROM fixed"
            ),
            {"group": group, "post": post},
        ).scalar_one()
    print(f"[МІГРАЦІЯ] Посад, яким проставлено групу: {filled}")

    ungrouped = conn.execute(
        sa.text(
            f"SELECT count(*) FROM specializations WHERE {GROUP_COLUMN} IS NULL AND NOT is_retired"
        )
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Посад без групи — заповнює відділ кадрів у картці посади: {ungrouped}")

    defaults = 0
    for group, post in GROUP_DEFAULT_POSTS.items():
        defaults += conn.execute(
            sa.text(
                f"WITH fixed AS (UPDATE specializations SET {GROUP_DEFAULT_COLUMN} = true "
                f"WHERE code = :post AND {GROUP_COLUMN} = :group RETURNING 1) "
                "SELECT count(*) FROM fixed"
            ),
            {"post": post, "group": group},
        ).scalar_one()
    print(f"[МІГРАЦІЯ] Груп, що отримали посаду за замовчуванням: {defaults}")

    # Repair: a default outside a group, and a second default inside one.
    stray = conn.execute(
        sa.text(
            f"WITH fixed AS (UPDATE specializations SET {GROUP_DEFAULT_COLUMN} = false "
            f"WHERE {GROUP_DEFAULT_COLUMN} AND {GROUP_COLUMN} IS NULL RETURNING 1) "
            "SELECT count(*) FROM fixed"
        )
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Посад за замовчуванням поза групою скасовано: {stray}")

    doubled = conn.execute(
        sa.text(
            f"WITH ranked AS (SELECT id, row_number() OVER ("
            f"PARTITION BY {GROUP_COLUMN} ORDER BY display_order, id) AS place "
            f"FROM specializations WHERE {GROUP_DEFAULT_COLUMN}), "
            f"fixed AS (UPDATE specializations s SET {GROUP_DEFAULT_COLUMN} = false "
            "FROM ranked WHERE s.id = ranked.id AND ranked.place > 1 RETURNING 1) "
            "SELECT count(*) FROM fixed"
        )
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Других посад за замовчуванням у групі скасовано: {doubled}")

    op.execute(
        f"ALTER TABLE specializations ADD CONSTRAINT {CK_GROUP} "
        f"CHECK ({GROUP_COLUMN} IS NULL OR {GROUP_COLUMN} IN ({_quoted(POST_GROUPS)}))"
    )
    op.execute(
        f"ALTER TABLE specializations ADD CONSTRAINT {CK_GROUP_DEFAULT} "
        f"CHECK (NOT {GROUP_DEFAULT_COLUMN} OR {GROUP_COLUMN} IS NOT NULL)"
    )
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {UQ_GROUP_DEFAULT} "
        f"ON specializations ({GROUP_COLUMN}) WHERE {GROUP_DEFAULT_COLUMN}"
    )


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()

    _print_what_cannot_come_back(conn)

    op.execute(f"DROP INDEX IF EXISTS {UQ_GROUP_DEFAULT}")
    _drop_constraint(conn, "specializations", CK_GROUP)
    _drop_constraint(conn, "specializations", CK_GROUP_DEFAULT)
    op.execute(f"ALTER TABLE specializations DROP COLUMN IF EXISTS {GROUP_DEFAULT_COLUMN}")
    op.execute(f"ALTER TABLE specializations DROP COLUMN IF EXISTS {GROUP_COLUMN}")

    op.execute(f"DROP INDEX IF EXISTS {UQ_REQUEST_OPEN}")
    op.execute(f"DROP TABLE IF EXISTS {REQUESTS_TABLE}")

    op.execute(f"ALTER TABLE roles DROP COLUMN IF EXISTS {SECTIONS_COLUMN}")

    # The rights go; the two the group leader lost do NOT come back. This file
    # is the only record that they were ever hers, and re-granting them here
    # would undo a decision rather than a schema change -- «Права посади» is
    # where that is done, by a person, with a journal line.
    gone = conn.execute(
        sa.text(
            "WITH removed AS (DELETE FROM role_permissions "
            "WHERE permission_code = ANY(CAST(:rights AS text[])) RETURNING 1) "
            "SELECT count(*) FROM removed"
        ),
        {"rights": [ASSIGN_TRADE_POSTS, MANAGE_PRINTERS, VIEW_ACTION_LOGS]},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Рядків прав видалено: {gone}")

    # `manage_posts` itself stays -- it is older than this file -- and comes
    # off only the two bundles this file gave it to.
    posts = conn.execute(
        sa.text(
            "WITH removed AS (DELETE FROM role_permissions rp WHERE rp.permission_code = :right "
            "AND (rp.role_code = 'shift_lead' OR rp.role_code IN ("
            "SELECT r.code FROM roles r JOIN specializations s ON s.default_role_code = r.code "
            "WHERE r.is_post_base AND s.code = :post)) RETURNING 1) "
            "SELECT count(*) FROM removed"
        ),
        {"right": MANAGE_POSTS, "post": LEAD_POST},
    ).scalar_one()
    print(f"[МІГРАЦІЯ] «{MANAGE_POSTS}» знято з «Керівник зміни» і «Груп лідер»: {posts}")
    print(
        "[МІГРАЦІЯ] Права «Завантажує Excel» і «Бачить склад» набору посади "
        "«Груп лідер» не повертаються — їх повертає людина у «Правах посади»."
    )


def _print_what_cannot_come_back(conn) -> None:
    """Every hand-typed value the drop is about to lose, one line each."""
    if _table_exists(conn, "roles"):
        rows = conn.execute(
            sa.text(
                f"SELECT code, array_to_string({SECTIONS_COLUMN}, ', ') FROM roles "
                f"WHERE {SECTIONS_COLUMN} IS NOT NULL ORDER BY code"
            )
        ).fetchall()
        print(f"[МІГРАЦІЯ] Наборів із переліком розділів, який буде втрачено: {len(rows)}")
        for code, sections in rows:
            print(f"[МІГРАЦІЯ]   {code}: {sections}")

    rows = conn.execute(
        sa.text(
            f"SELECT code, {GROUP_COLUMN}, {GROUP_DEFAULT_COLUMN} FROM specializations "
            f"WHERE {GROUP_COLUMN} IS NOT NULL ORDER BY code"
        )
    ).fetchall()
    print(f"[МІГРАЦІЯ] Посад із групою, яку буде втрачено: {len(rows)}")
    for code, group, is_default in rows:
        mark = " (за замовчуванням)" if is_default else ""
        print(f"[МІГРАЦІЯ]   {code}: {group}{mark}")

    if _table_exists(conn, REQUESTS_TABLE):
        pending = conn.execute(
            sa.text(f"SELECT count(*) FROM {REQUESTS_TABLE} WHERE status = :open"),
            {"open": REQUEST_STATUSES[0]},
        ).scalar_one()
        print(f"[МІГРАЦІЯ] Відкритих запитів на видалення посад буде втрачено: {pending}")
