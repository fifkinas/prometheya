"""One press, one order: the form's token on the order («У-9b», P-167 D7)

Revision ID: b4e8a2d6c915
Revises: e5b8c2d7f413
Create Date: 2026-11-25

The partner places orders from outside the plant, over the internet. A
response lost on the way back made the form's second press a second order and
a second Telegram to everybody. The form now mints a UUID when it opens and
sends it as `client_token`; the second POST of the same token returns the
first order.

- **`production_orders.client_token`** -- `VARCHAR(36)`, NULL: every order
  placed before «У-9b», and every one placed without a token, carries none.
- **`uq_production_orders_client_token`** -- Postgres never counts two NULLs as
  equal, so the old orders sit under it untouched. The placement inserts
  against it with `ON CONFLICT DO NOTHING` and reads the order that holds the
  token (invariant 8).

**Nothing to repair (invariant 10).** The column is new: before this file no
code and no form wrote it, so every row arrives NULL and the constraint holds
on the first try. A column of that name made by hand is not adopted -- there
was never a reason to make one, and `ADD COLUMN` failing on it stops the
deploy loudly, which is the right answer to a schema nobody here wrote.

The downgrade drops both and counts the orders that lose their token: a
repeated press on one of them would place a second order again.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4e8a2d6c915"
down_revision: str | None = "e5b8c2d7f413"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORDERS = "production_orders"
COLUMN = "client_token"
UQ_ONE_PRESS = "uq_production_orders_client_token"


def upgrade() -> None:
    op.add_column(ORDERS, sa.Column(COLUMN, sa.String(36), nullable=True))
    op.create_unique_constraint(UQ_ONE_PRESS, ORDERS, [COLUMN])


def downgrade() -> None:
    bind = op.get_bind()
    tokened = bind.execute(
        sa.text(f"SELECT count(*) FROM {ORDERS} WHERE {COLUMN} IS NOT NULL")
    ).scalar_one()
    op.drop_constraint(UQ_ONE_PRESS, ORDERS, type_="unique")
    op.drop_column(ORDERS, COLUMN)
    print(f"[МІГРАЦІЯ] {ORDERS}.{COLUMN} прибрано: замовлень із ключем натискання {tokened}")
