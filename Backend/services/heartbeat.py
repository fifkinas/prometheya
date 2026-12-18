"""A pulse sent out of the plant, and an alarm when a part of it goes quiet.

Sentry catches exceptions raised inside this process. A server that has lost
its network, lost its power, or been moved off the address the router forwards
to raises nothing at all — it simply stops, and on 24.08.2026 that is exactly
what happened: every container reported healthy, the plant could not reach any
of them, and the outage was found by people arriving at work.

Nothing inside the factory can notice that, because everything inside the
factory is on the wrong side of the failure. So the direction is reversed: the
backend pings an outside watchdog once a minute, and the watchdog raises the
alarm when the pings stop. A dead man's switch — the missing ping is the
signal, which is the one signal a dead machine can still send.

The other half is the failure that is quiet without being fatal. The rate
limiter deliberately fails open when Redis is unreachable, so the plant keeps
working and nothing tells anybody that the protection against password
guessing has switched itself off; the only trace is a line in a log file
inside a container. Since this job already knows what is up every minute, it
is also what says so out loud.

Setting the watchdog up is one owner action, written down in docs/monitoring.md:
create a free check with a one-minute period, point its notifications at
Telegram, and put the ping URL into the GitHub secret HEARTBEAT_URL. Until
that secret exists the ping half does nothing; the alarm half works regardless.
"""

import html
import os

import httpx

from core import http
from core.logger import logger
from core.quarantine import is_quarantined
from core.timeutils import now_kyiv
from services.health_service import health_snapshot
from services.telegram_service import management_chat_ids, notify_chats

# Shorter than the job's own minute, so a slow ping can never pile up behind
# the next one.
HEARTBEAT_TIMEOUT_S = 10.0

# What each component means to somebody who is not a programmer. A message
# saying «redis» tells the owner nothing he can act on.
COMPONENT_NAMES = {
    "database": "база даних",
    "redis": "Redis - сесії входу та захист від підбору пароля",
    "scheduler": "планувальник - експорт о 17:40 і нічні копії",
    # «Р-25». Watched only while a model has waited in the queue for two
    # minutes (`model_jobs.worker_check`): a plant with nothing to compress
    # never hears about a worker that is not running.
    "model_worker": "обробник 3D-моделей - стискає завантажені експорти",
    # «И-5a». Watched wherever VAULT_ALIVE_URL is set (docker-compose.yml).
    "vault": "сховище паролів (Vaultwarden) - спільні паролі заводу",
    # «В-32». The night's sealed copy, watched beside the vault itself; the
    # words carry the stamp (`_vault_copy_words`), so this is the fallback.
    "vault_copy": "нічна копія сховища паролів",
}

# «И-5a»: how long the vault gets to say it is alive. Shorter than the minute.
VAULT_TIMEOUT_S = 5.0

# «В-32»: what the last look at the vault's sealed copy found, for the alarm's words.
_vault_copy_words: str | None = None

# What was wrong last time this ran. `None` means «this process has not looked
# yet», which is different from «nothing was wrong»: after a restart the first
# look must be able to report a component that is already down, and must not
# announce a recovery that nobody was told about.
_previously_down: frozenset[str] | None = None


def _reset_component_watch() -> None:
    """For tests: forget what this process has already reported."""
    global _previously_down
    _previously_down = None


def _component_words(name: str) -> str:
    if name == "vault_copy" and _vault_copy_words:
        return _vault_copy_words
    return COMPONENT_NAMES.get(name, name)


async def report_component_changes(checks: dict[str, bool]) -> None:
    """
    Tell management when a component goes down, and when it comes back.

    On transitions only. This runs every minute, and a message every minute is
    a message nobody reads — which would leave the plant exactly where finding
    C-8 found it, except louder.
    """
    global _previously_down

    down = frozenset(name for name, ok in checks.items() if not ok)
    if down == _previously_down:
        return

    first_look = _previously_down is None
    _previously_down = down

    if first_look and not down:
        # A healthy start is not news.
        return

    if down:
        listed = "\n".join(f"• {_component_words(name)}" for name in sorted(down))
        message = (
            "🔴 <b>ЧАСТИНА СИСТЕМИ НЕ ВІДПОВІДАЄ</b>\n\n"
            f"{html.escape(listed)}\n\n"
            "<i>Сайт може працювати далі, але ця частина - ні.</i>"
        )
    else:
        message = "🟢 <b>Все відновилося</b> - усі частини системи знову відповідають."

    logger.warning("[HEALTH] components changed: down=%s", sorted(down) or "none")
    chat_ids = await management_chat_ids("component_down")
    if chat_ids:
        await notify_chats(chat_ids, message)


async def send_heartbeat(checks: dict[str, bool]) -> bool | None:
    """Ping the watchdog. True/False: the ping went out and was answered or not; None: no ping.

    «И-14»: where a ping went out its answer is the minute's uplink probe
    (`uplink.check`), so no second connection is made.
    """
    if is_quarantined():
        # «И-2a»: the standby carries the plant's own URL. A ping from it
        # would tell the watchdog the plant is alive on the night it is not.
        # Silently, for the same reason as an unset URL below.
        return None
    url = os.getenv("HEARTBEAT_URL", "").strip()
    if not url:
        # Silently. This runs every minute, and a log line each time would bury
        # the log of a plant that has simply chosen not to use a watchdog. The
        # one-off warning at boot (main.py) is where an unset URL is said out
        # loud.
        return None

    if not all(checks.values()):
        # Deliberately do NOT ping. The whole value of a dead man's switch is
        # that a pulse means everything is well; a backend that cannot reach
        # its own database, reporting in as healthy, would keep the watchdog
        # quiet through exactly the failure it exists to catch.
        down = ", ".join(name for name, ok in checks.items() if not ok)
        logger.warning("[HEARTBEAT] not pinging the watchdog: %s down", down)
        return None

    try:
        resp = await http.get_client().get(url, timeout=HEARTBEAT_TIMEOUT_S)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        # Not re-raised, and this is the documented exception to invariant 22.
        # That invariant exists so a silent failure reaches Telegram; here the
        # silence IS the alarm — a ping that does not arrive is precisely what
        # the watchdog is waiting for. Re-raising would instead send management
        # a Telegram message every minute the plant uplink flickers, and that
        # is how people learn to ignore the channel.
        logger.warning("[HEARTBEAT] could not reach the watchdog: %s", exc)
        return False
    return True


async def vault_check() -> bool | None:
    """Is the password vault answering `/vault/alive`? None: nothing to watch here.

    The URL is set in docker-compose.yml for the plant's backend only; a laptop,
    the tests and the e2e stack have none, and a vault nobody runs is not news.
    Any answer but 200, a timeout or a refused connection counts as down.
    """
    url = os.getenv("VAULT_ALIVE_URL", "").strip()
    if not url:
        return None
    try:
        response = await http.get_client().get(url, timeout=VAULT_TIMEOUT_S)
    except Exception:
        # Any failure to ask is «down», never a stopped pulse.
        # No log line here: this runs every minute, and the transition is
        # already logged and sent once by `report_component_changes`.
        return False
    return response.status_code == 200


# «И-5a-fix-2», ported alone as «И-5a-quiet»: the sealed copy before the
# owner's step «Ш-15» -- no key on the standby, no Variable, so deploy.yml
# never starts the sidecar. That is the inert state the plant was installed
# in, not an outage: yellow on the card, no alarm.
VAULT_COPY_NOT_CONFIGURED = (
    "Копії сховища паролів не налаштовано: немає ключа VAULT_BACKUP_PUBLIC_KEY. "
    "Крок Ш-15 - ключ на резервному боксі, його відкритий рядок у змінну GitHub, деплой."
)


def vault_copy_state() -> tuple[str, str] | None:
    """('ok' | 'not_configured' | 'down', the words); None where no vault is watched.

    Watched where the vault is (VAULT_ALIVE_URL set, the plant's backend): the
    `vault_backup` sidecar writes `latest.meta.json` into /vault-backups every
    night at 02:20 («В-32»), and `sidecar.started` every time it starts
    («И-5a-quiet», `vault_backup.SIDECAR_STARTED`). The backend cannot see
    `vault/backup.pub` itself -- only the sidecar mounts it -- so a volume with
    neither file is a sidecar that never ran, which deploy.yml means exactly
    when the key is absent: not configured. A sidecar that ran but has no
    copy, or a copy older than STALE_AFTER, is down. A stat and a small read:
    cheap enough for the minute.
    """
    if not os.getenv("VAULT_ALIVE_URL", "").strip():
        return None
    from services import vault_backup

    folder = vault_backup.VAULT_BACKUPS_DIR
    meta = vault_backup.read_meta(folder / vault_backup.LATEST_META)
    moment = vault_backup.sealed_at(meta) if meta else None
    if moment is None:
        if not (folder / vault_backup.SIDECAR_STARTED).is_file():
            return "not_configured", VAULT_COPY_NOT_CONFIGURED
        return "down", (
            "копії сховища паролів немає - обробник копій запущено, але жодної копії він "
            "не зробив (docker logs prometheya_vault_backup)"
        )
    if now_kyiv() - moment > vault_backup.STALE_AFTER:
        return "down", f"копія сховища не робилася з {moment:%d.%m.%Y %H:%M}"
    return "ok", f"остання копія сховища паролів: {moment:%d.%m.%Y %H:%M}"


def vault_copy_check() -> bool | None:
    """Was the vault's sealed copy made in the last 26 hours? None: nothing to alarm on.

    `vault_copy_state` decides; not configured is None like no vault at all --
    the card says it in yellow, and Telegram stays quiet until there is a key.
    """
    global _vault_copy_words
    state = vault_copy_state()
    if state is None or state[0] == "not_configured":
        _vault_copy_words = None
        return None
    status, words = state
    _vault_copy_words = None if status == "ok" else words
    return status == "ok"


async def pulse() -> None:
    """
    The minute job: look once, then both things that follow from the answer.

    One snapshot for both, because two would mean two round trips to Postgres
    and Redis every minute for the same question, and could report two
    different answers in the same breath.
    """
    checks = await health_snapshot()
    # The model worker joins the alarm and never the ping: the watchdog and
    # `/health` answer «is the plant up», and a worker nobody needs right now
    # must not decide that. Asked only when Postgres and Redis both answer —
    # its key lives in Redis, and a Redis outage is already on the list.
    watched = dict(checks)
    if checks.get("database") and checks.get("redis"):
        from services.model_jobs import worker_check

        try:
            alive = await worker_check()
        except Exception:
            logger.exception("[МОДЕЛІ] Перевірка обробника моделей не вдалася")
            alive = None
        if alive is not None:
            watched["model_worker"] = alive
    # «И-5a»: the vault joins the alarm the same way and never the ping. The
    # watchdog and `/health` answer «is the plant up», and the plant works
    # without its password vault -- a vault that is down is a Telegram line to
    # management, never a silent watchdog or a deploy rolled back over it.
    vault = await vault_check()
    if vault is not None:
        watched["vault"] = vault
    try:
        vault_copy = vault_copy_check()
    except Exception:
        logger.exception("[HEALTH] The vault copy check failed")
        vault_copy = None
    if vault_copy is not None:
        watched["vault_copy"] = vault_copy
    await report_component_changes(watched)
    pinged = await send_heartbeat(checks)
    # «И-14», P-172 D1-D2: the uplink witness, every minute and before the
    # device watch reads it. Never able to stop the pulse.
    from services import uplink

    try:
        await uplink.check(ping=pinged)
    except Exception:
        logger.exception("[ЗВ'ЯЗОК] The uplink check failed")
    if checks.get("database"):
        # «С-2»: the station PC that went silent in shift hours. After the
        # heartbeat, and never able to stop it: a failure here is logged, and
        # the watchdog still hears that the backend is alive.
        from services.station_watch import watch_stations

        try:
            await watch_stations()
        except Exception:
            logger.exception("[ПРИСТРОЇ] Перевірка ПК столів не вдалася")
        # «ПГ-1», P-168 D3: ten minutes past the start of shift, the planned
        # and seated tables whose printer is still dark. The same rule.
        from services.table_printer_alert import check_pending, check_shift_start

        try:
            await check_shift_start()
        except Exception:
            logger.exception("[PRINTER ALERT] The shift-start check failed")
        # «ПГ-7», P-189: the seats and refused prints that have waited their
        # five minutes. After the shift check, so a table its list has just
        # told is not told again by a seat due the same minute. The same rule.
        try:
            await check_pending()
        except Exception:
            logger.exception("[PRINTER ALERT] The pending check failed")
        # «M2-20f»: who gained power since the last minute. The same rule —
        # after the heartbeat, and a failure is a log line, never a stopped pulse.
        from services.power_watch import watch_power

        try:
            await watch_power()
        except Exception:
            logger.exception("[БЕЗПЕКА] Перепис влади не вдався")
