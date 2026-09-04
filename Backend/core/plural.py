"""«1 день», «2 дні», «5 днів» — the Ukrainian count form for a number.

The rule is the last digit's, with the teens as the exception that catches
everybody: 11 through 14 take the many-form even though they end in 1..4.

The frontend has carried this since the label counter printed «1 наклейок»
(`Frontend/src/lib/plural.ts`, same three-form signature deliberately). The
server had no copy because every counted sentence it wrote until now used a
constant — `SYNC_BACKDATE_DAYS`, a retention window, «за останні 7 днів» —
where one hardcoded form is always right. A refusal that counts somebody's
unpaid days is the first one whose number is whatever the data says, and it is
read by an HR manager at the moment they are being blocked — the wrong form
there («є 1 відпрацьованих неоплачених днів») is in front of the one person who
cannot dismiss it.

Whole forms rather than a stem plus endings, because the number governs more
than the noun: «1 робочий день», «2 робочі дні», «5 робочих днів» declines the
adjective too, and a helper that only pluralised the noun would quietly get
those wrong.
"""


def plural(n: int, one: str, few: str, many: str) -> str:
    """Pick the form of `one`/`few`/`many` that agrees with `n`.

    The number itself is not included — callers write it, because some of them
    want it formatted and some want it beside a name.
    """
    if 11 <= n % 100 <= 14:
        return many
    last = n % 10
    if last == 1:
        return one
    if 2 <= last <= 4:
        return few
    return many
