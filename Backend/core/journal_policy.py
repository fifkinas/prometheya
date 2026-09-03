"""How long a line in the action journal is kept.

The journal has never been purged — there is no deletion job in the history of
this repository — and the owner's instruction of 27.08.2026 is that it stays
that way for anything that matters: «журнал целиком не чистится никогда».

What may go is the noise that buries the rest. Two kinds of entry account for
more than a third of the plant's journal and neither answers a question anybody
asks a month later: somebody replaced a photograph, somebody corrected a
telephone number, somebody reset a password. They are useful the week they
happen and they are what makes «що сталося у серпні» unreadable.

**Everything not named here is kept forever.** That is the whole shape of this
module: an allow-list of what may be deleted rather than a list of what must be
kept, so a new kind of entry added next year is safe by default rather than
safe only if somebody remembered this file.

Two categories from the owner's list are deliberately NOT here:

- «Ролі» is not only «змінено набір прав «Бригадир»». In this codebase it is
  also «Змінено роль 'Іваненко': Бригадир → Керівник» — a person's authority.
- «Доступ» is «Надано доступ до Панелі керування: Іваненко», which is the same
  thing said another way.

Both are exactly what an audit journal exists to answer, and the audit of
26.08.2026 was about who could reach what. Deleting them after thirty days
would remove the record of when the plant handed somebody the panel. «Фото»
takes their place instead: the owner's own list said «Профіль (контакты/аватар)»
and an avatar change is logged here under its own type.
"""

# The action types a monthly pass may remove once they are old enough.
COSMETIC_ACTIONS: tuple[str, ...] = (
    # Contacts and the card's own fields — the telephone number that was
    # mistyped on Monday and fixed on Tuesday.
    "Профіль",
    # A reset password. The row never held the password itself, only that
    # somebody reset one.
    "Паролі",
    # A replaced photograph. The single biggest category in the plant's
    # journal, and the one nobody has ever gone looking for.
    "Фото",
)

# How old a cosmetic entry must be before the monthly pass may take it. Thirty
# days, from the owner's instruction — long enough that last week is still
# answerable in full, whatever kind of question is asked of it.
COSMETIC_RETENTION_DAYS = 30

# How long the PER-WORKER journal keeps a line — the owner's rule for the
# dossier's «Журнал» tab (03.09.2026): two months, and the whole tab lives by
# it. A different constant from the cosmetic one above on purpose: that one
# names what may go from a journal that otherwise never forgets, this one
# names how long a journal remembers at all. The plant-wide action journal is
# untouched by it — a payout line purged HERE at sixty days still stands
# THERE forever, so nothing about money or access is ever actually lost.
# `attendance_history` ages out on the same clock (the deliberate contract
# change recorded on its model): its rows feed the same tab, and two
# retention clocks over one screen would make «чому цього немає» unanswerable.
WORKER_JOURNAL_RETENTION_DAYS = 60

# The SQL predicate behind `admin_action_logs.keep_forever`, kept here so the
# column and this module cannot drift apart. It is spelled out as a literal
# rather than built from the tuple above because a GENERATED column's
# expression is frozen into the schema at migration time: changing this
# constant changes nothing in the database until a migration says so, and the
# two must be read together.
KEEP_FOREVER_SQL = "action_type NOT IN ('Профіль', 'Паролі', 'Фото')"
