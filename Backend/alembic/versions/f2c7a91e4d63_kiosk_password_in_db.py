"""The kiosk password moves to the database

Revision ID: f2c7a91e4d63
Revises: b9e4c2a7d158
Create Date: 2026-08-28

TABLET_KIOSK_PASSWORD is a GitHub secret, which means changing the tablets'
password is a request to whoever holds the repository, plus a deploy. The
owner asked (28.08.2026) to change it from the panel. One singleton row,
bcrypt like every management password, and a `version_tag` that the kiosk
cookies carry as `kiosk_ver`.

The seeding is the delicate half. Three wall tablets hold year-long cookies
whose `kiosk_ver` is the legacy HMAC fingerprint of the env password —
`hmac(JWT_SECRET_KEY, password)`, first 16 hex characters, exactly what
`core.security.kiosk_password_fingerprint` derives when it has no database
row. Seeding `version_tag` with that same value is what keeps those cookies
valid across the cutover: nobody walks the shop floor re-entering a password
because the storage moved. A fresh random tag would have been simpler and
would have logged every tablet out for nothing.

With the variable unset there are no cookies to preserve — no password means
`kiosk_ver` was never checked — so the row seeds open (NULL hash) with a
random tag.

The env variable itself stays set for THIS release: this migration reads it,
and a rollback would need it back. Removing the GitHub secret is the release
after, once the row is proven in production.
"""

import hashlib
import hmac
import os
import secrets

import sqlalchemy as sa

from alembic import op
from core.passwords import hash_secret

revision = "f2c7a91e4d63"
down_revision = "b9e4c2a7d158"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_kiosk_settings_singleton"


def _legacy_fingerprint(password: str) -> str:
    # Byte-for-byte the derivation in core.security.kiosk_password_fingerprint,
    # inlined so the migration states its own contract: JWT secret as the key,
    # password as the message, first 16 hex characters of the SHA-256 HMAC.
    secret_key = os.getenv("JWT_SECRET_KEY", "").strip()
    digest = hmac.new(secret_key.encode("utf-8"), password.encode("utf-8"), hashlib.sha256)
    return digest.hexdigest()[:16]


def upgrade() -> None:
    conn = op.get_bind()

    if conn.exec_driver_sql("SELECT to_regclass('public.kiosk_settings') IS NOT NULL").scalar():
        print("[МІГРАЦІЯ] Таблиця kiosk_settings вже є")
    else:
        op.create_table(
            "kiosk_settings",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("password_hash", sa.String(), nullable=True),
            sa.Column("version_tag", sa.String(length=32), nullable=False),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=True,
            ),
        )
        print("[МІГРАЦІЯ] Таблиця пароля планшетів готова: kiosk_settings")

    # Repair before constrain (invariant 10): a hand-made table may hold more
    # than one row, and the CHECK below would refuse to attach over it. The
    # first row by id is the one the application would have been reading.
    extra = conn.exec_driver_sql("DELETE FROM kiosk_settings WHERE id <> 1").rowcount
    if extra:
        print(f"[МІГРАЦІЯ] Прибрано зайві записи пароля планшетів: {extra}")

    existing = {c["name"] for c in sa.inspect(conn).get_check_constraints("kiosk_settings")}
    if CONSTRAINT in existing:
        print("[МІГРАЦІЯ] Обмеження одного запису вже стоїть")
    else:
        op.create_check_constraint(CONSTRAINT, "kiosk_settings", "id = 1")

    seeded = conn.exec_driver_sql("SELECT 1 FROM kiosk_settings WHERE id = 1").scalar()
    if seeded:
        print("[МІГРАЦІЯ] Пароль планшетів уже в базі — env більше не читається")
        return

    env_password = os.getenv("TABLET_KIOSK_PASSWORD", "").strip()
    if env_password:
        conn.execute(
            sa.text(
                "INSERT INTO kiosk_settings (id, password_hash, version_tag) "
                "VALUES (1, :hash, :tag)"
            ),
            {"hash": hash_secret(env_password), "tag": _legacy_fingerprint(env_password)},
        )
        print("[МІГРАЦІЯ] Пароль планшетів перенесено з env — куки планшетів лишаються чинними")
    else:
        conn.execute(
            sa.text(
                "INSERT INTO kiosk_settings (id, password_hash, version_tag) "
                "VALUES (1, NULL, :tag)"
            ),
            {"tag": secrets.token_hex(8)},
        )
        print("[МІГРАЦІЯ] Пароль планшетів не заданий — кіоск лишається відкритим")


def downgrade() -> None:
    conn = op.get_bind()
    if not conn.exec_driver_sql("SELECT to_regclass('public.kiosk_settings') IS NOT NULL").scalar():
        return
    # The env variable is still set in this release (see the docstring), so
    # dropping the table hands the checks straight back to the floor it seeds
    # from. A password changed via the panel after the upgrade is lost — that
    # is what rolling back a migration that owns the storage means.
    op.drop_table("kiosk_settings")
