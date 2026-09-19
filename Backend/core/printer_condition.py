"""What the Godex says about itself, as one word a person can act on.

Batch «О», item «О-7». The plant's printers answer `~S,CHECK` over usblp with
two digits. That is the whole channel -- there is no second command, no error
nibble, no job-complete event. What this module does is turn those two digits
into one literal and one Ukrainian sentence, and refuse to pretend they say more
than they do.

**Measured on the bench, 18.09.2026, on the plant's own `spec` machine** (the
numbers are readings, not a datasheet):

* `00` -- ready.
* `04` -- the head cover open **and** the roll pulled. One code for both: the
  printer cannot tell them apart, so neither can we, and the sentence names both
  repairs rather than guessing one.
* `01` -- seen once, after the roll was put back and FEED was pressed. What it
  means is unconfirmed, so it is carried as `busy` and refuses nothing.
* an empty read -- once in 135 reads over 170 seconds. That is **no change**,
  never a state: a printer that answered «00» a second ago has not become
  unknowable because one read came back short.

**The rule this module exists to serve.** A state may refuse a job *before* any
byte is written; it may never resolve one that was. `label_runs.printed` comes
from a completed write and from nothing here. A status query is itself a write
and stalls in exactly the states it probes, so everything that reads one does so
under its own short deadline -- see `services/printer_service.py`.

`unknown` and «never read» are different facts and are kept apart: `None` is a
printer nobody has asked yet, `unknown` is a printer that was asked and said
nothing. A card that shows the first as the second makes every fresh install
look broken.
"""

from __future__ import annotations

# The command the bench answered. Spelled out here rather than in the caller:
# both transports send the same bytes, and a divergence between them would only
# show up as one machine being silent.
STATUS_COMMAND = b"~S,CHECK"

CONDITION_READY = "ready"
CONDITION_ATTENTION = "attention"
CONDITION_BUSY = "busy"
CONDITION_UNKNOWN = "unknown"

# The order the database CHECK carries, and the order the card's switch covers.
CONDITIONS = (CONDITION_READY, CONDITION_ATTENTION, CONDITION_BUSY, CONDITION_UNKNOWN)

# Two digits to one word. Anything outside this map is a firmware this plant has
# not met, which is `unknown` -- a fact worth showing, not worth guessing about.
RAW_CODES = {
    "00": CONDITION_READY,
    "04": CONDITION_ATTENTION,
    "01": CONDITION_BUSY,
}

# What the state stops. Only one of them does, and that is the point: `busy`
# means «seen once, meaning unconfirmed» and `unknown` means «the channel is
# quiet», and neither is a reason to stop a shift from printing.
REFUSING = frozenset({CONDITION_ATTENTION})


def parse_condition(raw: bytes | str | None) -> str | None:
    """Two digits to one literal. `None` means «no change», never a state.

    An empty answer is the one reading this function refuses to turn into a
    state. It happened once in 135 reads on the bench, and treating it as
    `unknown` would make a healthy printer flicker on the card every few
    minutes between «готовий» and «не відповідає».
    """
    if raw is None:
        return None
    text = raw.decode("ascii", "replace") if isinstance(raw, bytes) else raw
    # NULs and CR/LF come back from the node depending on how much of the
    # previous answer was still in the read buffer; neither is part of the code.
    code = "".join(ch for ch in text if ch.isalnum())
    if not code:
        return None
    return RAW_CODES.get(code[:2], CONDITION_UNKNOWN)


def refuses(condition: str | None) -> bool:
    """Does this state stop a job before its first byte?"""
    return condition in REFUSING


def condition_sentence(condition: str | None, label: str, *, transport: str) -> str | None:
    """The Ukrainian a person reads. `None` when there is nothing to say.

    `transport` changes one clause and nothing else: on a station printer the
    run is finished with «Надрукувати решту», and on a machine in the server
    room there is no such button -- the person presses «Друк» again. Naming the
    wrong one sends somebody looking for a button that is not on their screen.
    """
    if condition is None or condition == CONDITION_READY:
        return None
    if condition == CONDITION_ATTENTION:
        again = (
            "Потім натисніть «Надрукувати решту»."
            if transport == "agent"
            else "Потім натисніть «Друк» ще раз."
        )
        return (
            f"Принтер «{label}» повідомляє про папір або кришку: перевірте, чи є рулон "
            f"і чи закрита кришка головки до клацання. {again}"
        )
    if condition == CONDITION_BUSY:
        return f"Принтер «{label}» зайнятий (подає папір). Зачекайте кілька секунд."
    return (
        f"Принтер «{label}» не відповідає на запит стану — друк це не зупиняє. "
        f"Якщо етикетка не виїхала, подивіться на принтер: папір, кришка."
    )
