"""
Sentry wiring for the backend.

Enabled only when SENTRY_DSN is present. Without that variable the module does
nothing and reaches for nothing over the network -- so the plant can run with no
external service at all, and turn it on later with one GitHub Variable.

Why: the nightly jobs (export at 17:40, backup at 04:00, cleanup at 03:00) run
with nobody watching. Until now the only trace of a failure was a line in a log
file inside the container -- meaning a broken night was discovered days later,
when a report did not add up.
"""

import os
from typing import TYPE_CHECKING

from core.logger import logger
from core.quarantine import is_quarantined

if TYPE_CHECKING:
    from sentry_sdk.types import Event, Hint

SENTRY_DSN = os.getenv("SENTRY_DSN", "").strip()

# Share of performance traces. Zero by default: the plant needs errors, not
# profiling, and the extra traffic serves nothing here.
SENTRY_TRACES_SAMPLE_RATE = float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0"))
SENTRY_ENVIRONMENT = os.getenv("SENTRY_ENVIRONMENT", "production")


def _scrub(event: "Event", _hint: "Hint") -> "Event | None":
    """
    Strips everything out of an event that must not leave the plant.

    Sentry attaches headers and cookies by default -- and those include our
    worker_code session cookie, i.e. a valid access token.
    """
    request = event.get("request") or {}

    headers = request.get("headers")
    if isinstance(headers, dict):
        for name in list(headers):
            if name.lower() in ("cookie", "authorization", "admin-code", "x-real-ip"):
                headers[name] = "[відрізано]"

    request.pop("cookies", None)
    if request:
        event["request"] = request

    return event


def init_sentry() -> bool:
    if not SENTRY_DSN:
        logger.info("[SENTRY] SENTRY_DSN не задано — моніторинг помилок вимкнено.")
        return False
    if is_quarantined():
        # «И-2a»: a standby's or a laptop's errors are not the plant's, and
        # would land in the plant's project as if they were.
        logger.info("[SENTRY] QUARANTINE=1 — моніторинг помилок вимкнено.")
        return False

    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration
    except ImportError:
        logger.warning("[SENTRY] Пакет sentry-sdk не встановлено — моніторинг вимкнено.")
        return False

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=SENTRY_ENVIRONMENT,
        traces_sample_rate=SENTRY_TRACES_SAMPLE_RATE,
        # No PII is sent: the requests carry people's names, phone numbers and payroll numbers.
        send_default_pii=False,
        # sentry-sdk defaults this to True, and `_scrub` below cannot reach what
        # it captures: local variables are attached to every exception FRAME,
        # not to `request`. What that means for this plant is specific and bad.
        # The backup job derives its key from BACKUP_ENCRYPTION_KEY and puts the
        # database password into a `dump_env` dict for pg_dump; both are plain
        # locals in the frames a failed backup raises through. So a night when
        # pg_dump fell over used to ship the passphrase that decrypts every copy
        # on Drive, and the Postgres password, to a third-party service — the one
        # secret whose whole job is to make the copies on Drive useless to
        # whoever holds them.
        include_local_variables=False,
        before_send=_scrub,
        integrations=[StarletteIntegration(), FastApiIntegration()],
    )
    logger.info("[SENTRY] Моніторинг помилок увімкнено (%s).", SENTRY_ENVIRONMENT)
    return True


def report(exc: BaseException, **context: object) -> None:
    """
    Report a background job failure.

    Called from the scheduler, where there is neither a request nor a user,
    so the context is added by hand. If Sentry is off we simply do nothing --
    the log line was already written at the call site.
    """
    if not SENTRY_DSN or is_quarantined():
        return
    try:
        import sentry_sdk

        with sentry_sdk.push_scope() as scope:
            for key, value in context.items():
                scope.set_tag(key, str(value))
            sentry_sdk.capture_exception(exc)
    except Exception as e:
        logger.debug("[SENTRY] Не вдалося надіслати подію: %s", e)
