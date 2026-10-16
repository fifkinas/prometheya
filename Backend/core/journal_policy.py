"""Which lines in the action journal are cosmetic — a class, no longer a clock.

**Nothing in the journal is deleted** («Ш-1», owner 16.10.2026, in his words:
«журнал на сайті повний, абсолютно повний; нічого не видаляється»).
Until then the
monthly pass `journal_retention.purge_cosmetic_entries` removed the rows this
module names once they were thirty days old; the pass, its module and its
window left the code with «Ш-1».

What stays is the classification. `admin_action_logs.keep_forever` is a
generated column computed from `KEEP_FOREVER_SQL` below and stays in the
schema, and the owner's reasoning of 27.08.2026 for it still reads true: a
replaced photograph, a corrected telephone number, a reset password are noise
beside the lines that answer «хто, що і коли». The list is an allow-list of
what is cosmetic rather than a list of what matters, so a new kind of entry
added next year lands on the «matters» side by default.

Two categories from the owner's list are deliberately NOT here:

- «Ролі» is not only «змінено набір прав «Бригадир»». In this codebase it is
  also «Змінено роль 'Іваненко': Бригадир → Керівник» — a person's authority.
- «Доступ» is «Надано доступ до Панелі керування: Іваненко», which is the same
  thing said another way.

Both are exactly what an audit journal exists to answer, and the audit of
26.08.2026 was about who could reach what. Calling them noise would have put
the record of when the plant handed somebody the panel among the purgeable. «Фото»
takes their place instead: the owner's own list said «Профіль (контакты/аватар)»
and an avatar change is logged here under its own type.
"""

# The action types the journal classes as cosmetic. Kept for all time like
# every other line since «Ш-1» (16.10.2026); the class is a label, not a deadline.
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

# The SQL predicate behind `admin_action_logs.keep_forever`, kept here so the
# column and this module cannot drift apart. It is spelled out as a literal
# rather than built from the tuple above because a GENERATED column's
# expression is frozen into the schema at migration time: changing this
# constant changes nothing in the database until a migration says so, and the
# two must be read together.
KEEP_FOREVER_SQL = "action_type NOT IN ('Профіль', 'Паролі', 'Фото')"
