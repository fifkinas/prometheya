"""`E2E_2FA_TO_LOG` -- the browser-flow stack's Telegram, and nowhere else's («CI-2»).

A management login is a password and then a button in Telegram
(docs/auth.md, «Management — password + real Telegram 2FA»). The e2e stack
(docker-compose.e2e.yml) has no bot token by design, so `send_tg_confirmation`
returns False there and `request-auth` answers 502: nobody -- no spec, no
reviewer -- could sign in as the director on that stack with a password.

Under the switch the confirmation is still the real thing: the same two
tokens, the same single use, the same five minutes, the same
`POST /foreman/confirm-auth/{confirm_token}` that approves it. Only the
delivery moves: the confirm token is written to the backend's own log instead
of a Telegram chat. The HTTP answer is unchanged, so the client that started
the login still holds the poll token alone and still cannot confirm itself --
reading the log takes `docker compose logs`, the stack's equivalent of holding
the phone.

Four refusals make it impossible anywhere but a throwaway stack:

  * `COOKIE_SECURE=true` -- the plant serves https and sets it since 18.09.2026;
  * a bot token (`AUTH_BOT_TOKEN`) -- the plant has one, and with a token the
    real delivery exists, so a second one would only be a leak;
  * `APP_ENV=production` -- deploy.yml writes it on every deploy, whatever the
    other two variables say;
  * `QUARANTINE` (core/quarantine.py) -- the standby server: its compose file
    blanks the bot token and its COOKIE_SECURE falls back to `false`, so the
    first two alone would leave a box that holds the plant's real accounts.

The backend refuses to start when the switch is on under any of them
(`check_at_startup`, from main.py's lifespan), and `enabled()` re-checks all
four on every call, so a process that skipped the lifespan (the bot, a script,
a test) cannot deliver to the log either. Only docker-compose.e2e.yml sets the
variable; no other compose file, `.env.example`, nor either workflow names it
(tests/test_e2e_two_factor.py holds that).

The COOKIE_SECURE reading here is deliberately wider than core/security.py's:
it strips and also takes `on`, so anything security.py treats as https is
refused here too, and a value security.py would read as off may still refuse.

Read at every call, never cached at import, for the reason core/quarantine.py
gives.
"""

import os

from core.logger import logger
from core.quarantine import is_quarantined

SWITCH_ENV = "E2E_2FA_TO_LOG"

# The marker a spec searches the log for (Frontend/e2e/fixtures.ts,
# `confirmTokens`). Changing it is changing that helper.
LOG_MARKER = "[E2E 2FA]"

_ON_VALUES = frozenset({"1", "true", "yes", "on"})


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in _ON_VALUES


def requested() -> bool:
    """Whether the variable is set to on, before the refusals are asked."""
    return _flag(SWITCH_ENV)


def refusal() -> str | None:
    """Why the switch may not be on in this process, or None when it may."""
    if _flag("COOKIE_SECURE"):
        return "COOKIE_SECURE is on, which means a plant behind https"
    if os.getenv("AUTH_BOT_TOKEN", "").strip():
        return "a Telegram bot token is configured, so the real delivery exists"
    if os.getenv("APP_ENV", "").strip().lower() == "production":
        return "APP_ENV is production, which every deploy writes"
    if is_quarantined():
        return "QUARANTINE is on, which means the standby server with the plant's data"
    return None


def enabled() -> bool:
    """Deliver the 2FA confirm token to the log instead of Telegram?"""
    return requested() and refusal() is None


def check_at_startup() -> None:
    """Refuse to boot with the switch on under either refusal; say so when it is on.

    A raise, not a warning: a plant that somehow carries the variable must not
    come up at all, and the deploy's health check then rolls it back.
    """
    if not requested():
        return
    reason = refusal()
    if reason is not None:
        raise RuntimeError(
            f"{SWITCH_ENV} is set, but {reason}; this switch exists for the e2e stack only"
        )
    logger.warning(
        "%s %s is on: 2FA confirm tokens go to this log, not to Telegram (the e2e stack only)",
        LOG_MARKER,
        SWITCH_ENV,
    )


def deliver(chat_id: str, confirm_token: str) -> bool:
    """Write the confirm token where a spec reads it. True: it was delivered."""
    logger.warning("%s chat=%s confirm_token=%s", LOG_MARKER, chat_id, confirm_token)
    return True


def deliver_bind_link(worker_id: int, link: str) -> None:
    """«СК-53»: the bind link of an account with no chat, for a spec to read beside the token.

    The link is in the HTTP answer too (the screen draws it); the log line is
    what lets a spec on a stack with no bot find it by the same marker.
    """
    logger.warning("%s worker=%s bind_link=%s", LOG_MARKER, worker_id, link)


def deliver_bind_code(worker_id: int, code: str) -> None:
    """P-197.1: the four digits a chat is sent for its binding, logged the way the link is.

    Never in an HTTP answer: the code is what proves the chat's holder sits at
    the browser, and reading this log is the stack's equivalent of holding the
    phone, as it is for the confirm token.
    """
    logger.warning("%s worker=%s bind_code=%s", LOG_MARKER, worker_id, code)
