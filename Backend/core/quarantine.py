"""`QUARANTINE=1` -- a backend that reads and answers and sends nothing («И-2a»).

The warm standby (docs/backups.md, «The second machine») restores the plant's
newest database every night and starts the whole stack from it, to prove the
copy, the images and the `.env` start together. A second backend is the one
thing that can make that rehearsal an outage: it is a second APScheduler that
runs the 17:40 export and the 04:00 backup against a stale copy and writes to
the real Google Drive and the real Telegram chat (docs/staging.md). The same is
true of a laptop that starts the stack with the plant's `.env` on it.

Under the flag:
  * the scheduler is not started (main.py) -- no export, no backup, no slots;
  * the printer condition poller is not started -- it opens the floor's
    network printers every twenty seconds, and the plant's own server is
    already the one doing that;
  * `telegram_service.send_message`, the one door to Telegram, returns False
    after a log line;
  * every Google Drive call raises before a byte leaves;
  * every Hik-Connect call raises before a byte leaves (`services/hik_gateway.py`,
    and `hik_sync.reconcile` refuses before it reaches the gateway) -- the
    standby holds the plant's keys, and its copy of the staff would open or
    close the plant's door;
  * the outside watchdog is not pinged -- a standby pinging the plant's URL
    would keep it quiet through the plant's own death;
  * Sentry is not initialised, and the office paper copy of an export is not
    sent;
  * the Telegram bot does not poll (two pollers on one token steal each
    other's updates);
  * `/health` reports the scheduler as «quarantine» and stays 200.

One flag, not three (`SCHEDULER_ENABLED`, `TELEGRAM_ENABLED`, ...): three to
remember, and the one forgotten is the real export sent twice. The standby's
compose override also blanks the URLs and the tokens; the flag is the law, the
blanks are the proof that nothing could leave even through a hole in it.

Read at every call, never cached at import: the tests flip it per test, and a
value cached at import is one more place a hole could hide.
"""

import os

from core.logger import logger

QUARANTINE_ENV = "QUARANTINE"

# The values that mean «off». Anything else that is set means «on»: a box
# somebody meant to quarantine with `QUARANTINE=true` or `QUARANTINE=yes` must
# not come up sending, and a value nobody recognises is resolved toward
# silence -- the direction a mistake costs nothing in.
_OFF_VALUES = frozenset({"", "0", "false", "no", "off"})

# Said at CRITICAL on every start under the flag, so a production box that
# somehow carries it cannot be quiet about it. Ukrainian: it is read in
# `docker logs` by whoever is looking at the box.
QUARANTINE_BANNER = (
    "QUARANTINE=1: планувальник вимкнено, Telegram і Drive не надсилаються — "
    "це резервний сервер або локальна копія, не завод"
)


class QuarantineRefusalError(RuntimeError):
    """An outbound call refused because this process is under quarantine."""


def is_quarantined() -> bool:
    return os.getenv(QUARANTINE_ENV, "").strip().lower() not in _OFF_VALUES


def refuse_in_quarantine(what: str) -> None:
    """Raise before `what` leaves the machine, when the flag is set.

    A raise and not a quiet return: the callers (the Drive uploads above all)
    report what they did, and an upload that «succeeded» with no file behind
    it is a lie the export would then write into its own records.
    """
    if is_quarantined():
        logger.warning("[КАРАНТИН] %s не виконано: QUARANTINE=1", what)
        raise QuarantineRefusalError("QUARANTINE")
