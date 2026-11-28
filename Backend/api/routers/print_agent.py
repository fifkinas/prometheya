"""The three routes a station's print agent speaks to, and nothing else.

Batch «М», item «М-1». This is the whole surface a mini-PC on the shop floor is
given: trade a one-time code for a key, ask for work, say whether paper came
out. An agent cannot mint a unit, scan anything, read a person or a list, or
reach a printer other than its own.

**Four gates on every one of them, in this order:**

1. **https, enforced rather than assumed.** The port-80 vhost proxies `/api/`
   too (`nginx.conf`), so without this an agent misconfigured with `http://`
   would put its key on the wire in the clear on a LAN the owner is about to
   put three station PCs on. nginx sets `X-Forwarded-Proto` itself on both
   vhosts, so a client cannot forge it through the proxy.
2. **The factory LAN.** A mini-PC that walks out of the plant cannot print from
   a café, whatever it still holds.
3. **The key**, for the two routes that have one -- by sha256, which is the
   indexed column.
4. **A rate bucket keyed on the key's own fingerprint**, stacked on the address
   bucket, because every station sits behind one LAN address and the first 429
   would otherwise land on whoever polled second.

The refusals are the agent's own, not the worker-login ones: an installer who
meets «вхід працівників можливий лише з території заводу» while setting up a
printer has been told about the wrong thing.
"""

import contextlib
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.netpolicy import connection_on_factory_lan
from core.ratelimit import RateLimit, client_ip
from database.config import get_db
from database.models import PrintAgent
from services import agent_release, device_inventory, pc_wake, station_commands
from services import print_agent_service as agents

logger = logging.getLogger(f"prometheya.{__name__}")

router = APIRouter(prefix="/api/v1/agent", tags=["print-agent"])


AGENT_PLAIN_HTTP_DETAIL = (
    "Агент друку приймається лише через https. Виправте `server` у "
    "/etc/prometheya-agent/agent.toml на https://svarog.net.ua."
)
AGENT_OFF_LAN_DETAIL = (
    "Агент друку приймається лише із заводської мережі. Перевірте мережу ПК столу "
    "і те, що на роутері svarog.net.ua веде на 192.168.0.109."
)
AGENT_REVOKED_DETAIL = "Цей принтер відкликано в панелі. Зареєструйте його знову новим кодом."
AGENT_UNKNOWN_KEY_DETAIL = "Ключ агента не діє. Зареєструйте агент новим кодом із панелі."
AGENT_BAD_CODE_DETAIL = (
    "Код реєстрації невірний або прострочений. Створіть новий у панелі: Принтери → Принтери столів."
)
AGENT_ENROLL_UNAVAILABLE_DETAIL = "Реєстрацію принтера зараз не виконати — спробуйте за хвилину."


def agent_transport_gate(request: Request) -> None:
    """https first, then the LAN. Neither says anything about a key."""
    # Behind nginx the scheme is in the header it sets; `request.url.scheme` is
    # the proxy's own hop and is http on both vhosts. A direct connection with
    # no proxy in front (a developer's uvicorn) sets neither, and is allowed to
    # be plain -- there is no nginx there to have stripped anything.
    forwarded = request.headers.get("x-forwarded-proto")
    if forwarded is not None and forwarded.split(",")[0].strip().lower() != "https":
        raise HTTPException(status_code=403, detail=AGENT_PLAIN_HTTP_DETAIL)
    if not connection_on_factory_lan(request):
        raise HTTPException(status_code=403, detail=AGENT_OFF_LAN_DETAIL)


def bearer_key(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        return ""
    return authorization[7:].strip()


def agent_bucket_subject(request: Request) -> str:
    """The first 16 hex of sha256(key) -- never the key.

    The subject lands in a Redis key and in the 429 log line, and a log line
    that carries a working credential is worse than no rate limit at all.
    """
    key = bearer_key(request.headers.get("authorization"))
    if not key:
        from core.ratelimit import client_ip

        return "anonymous:" + client_ip(request)
    return agents._hash_key(key)[:16]


async def authenticated_agent(
    request: Request,
    authorization: str | None = Header(None),
    db: AsyncSession = Depends(get_db),
) -> PrintAgent:
    """The row this bearer identifies, refusing a revoked one by name.

    «Відкликано» and «невірний ключ» are different things for the person
    standing at the station: one is a code away from working, the other means
    the key on this disk was never ours.

    «ПГ-2»: a revoked row's refusal leaves a knock (`note_knock`), so the panel
    can say the PC is switched on and asking -- best effort, the 401 is the same.
    """
    agent = await agents.agent_for_key(db, bearer_key(authorization))
    if agent is None:
        raise HTTPException(status_code=401, detail=AGENT_UNKNOWN_KEY_DETAIL)
    if agent.revoked_at is not None:
        with contextlib.suppress(Exception):
            await agents.note_knock(agent.id, client_ip(request))
        raise HTTPException(status_code=401, detail=AGENT_REVOKED_DETAIL)
    return agent


# ==========================================
# THE BODIES
# ==========================================


class EnrollIn(BaseModel):
    code: str = Field(min_length=4, max_length=32)
    hostname: str = Field(default="", max_length=80)
    agent_version: str = Field(default="", max_length=20)


class PrinterReport(BaseModel):
    present: bool = False
    device: str = Field(default="", max_length=120)
    serial: str = Field(default="", max_length=120)


class PollIn(BaseModel):
    printer: PrinterReport = PrinterReport()
    agent_version: str = Field(default="", max_length=20)
    # Agent 1.1 («С-2»): the PC's own facts and every device on it. Absent from
    # a 1.0 agent, which then syncs nothing. Typed loosely on purpose and
    # cleaned in `core/devices.py`: one malformed device must cost that device,
    # not the heartbeat of the whole PC.
    station: dict | None = None
    devices: list | None = Field(default=None, max_length=64)


class AckIn(BaseModel):
    status: str = Field(pattern="^(printed|failed)$")
    error: str = Field(default="", max_length=300)


class CommandAckIn(BaseModel):
    status: str = Field(pattern="^(done|failed)$")
    error: str = Field(default="", max_length=300)


class UpdateAckIn(BaseModel):
    """«ПГ-6b»: what came of an offered update (P-175 «The wire»)."""

    attempt: int = Field(ge=1)
    version: str = Field(pattern=r"^[0-9]{1,4}(\.[0-9]{1,4}){0,3}$", max_length=20)
    status: str = Field(pattern="^(refused|staged|running|rolled_back)$")
    reason: str = Field(default="", max_length=16)


UPDATE_UNKNOWN_DETAIL = "Такого оновлення для цього ПК немає."


# ==========================================
# THE ROUTES
# ==========================================


@router.post("/enroll", dependencies=[Depends(RateLimit("agent_enroll", limit=10, window=600))])
async def enroll(
    payload: EnrollIn,
    _gate: None = Depends(agent_transport_gate),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Trade a one-time code for the key this station keeps. Shown once, here.

    The key is generated, hashed and stored; the plaintext exists in this
    response and nowhere else, which is why the agent writes it to
    `/etc/prometheya-agent/agent.key` before it does anything else and why
    re-enrolment mints a new one rather than reading the old.
    """
    try:
        claim = await agents.consume_enrollment_code(payload.code)
    except Exception as exc:  # Redis down: say so, do not pretend the code is wrong.
        logger.error(f"[АГЕНТ] Реєстрацію не виконано, Redis не відповів: {exc}")
        raise HTTPException(status_code=503, detail=AGENT_ENROLL_UNAVAILABLE_DETAIL) from exc
    if claim is None:
        raise HTTPException(status_code=404, detail=AGENT_BAD_CODE_DETAIL)

    agent = await db.get(PrintAgent, claim["agent_id"])
    if agent is None:
        # The row was deleted between minting and enrolling -- «Забути ПК» on
        # «Пристрої» is the only way. The code is already consumed.
        raise HTTPException(status_code=404, detail=AGENT_BAD_CODE_DETAIL)

    key = agents.new_key()
    agent.key_hash = agents._hash_key(key)
    agent.enrolled_at = datetime.now(UTC)
    # A revoke followed by a new code is a re-enrolment of the same row, so the
    # revocation is lifted as a pair -- the CHECK refuses one without the other.
    agent.revoked_at = None
    agent.revoked_by_name = None
    if payload.hostname:
        agent.hostname = payload.hostname
    if payload.agent_version:
        agent.agent_version = payload.agent_version
    await db.commit()

    logger.info(f"[АГЕНТ] Зареєстровано агент #{agent.id} ({payload.hostname or 'без імені'})")
    return {"status": "success", "data": {"agent_id": agent.id, "key": key}}


@router.post(
    "/poll",
    dependencies=[
        Depends(RateLimit("agent_poll", limit=1200, window=600, key_by=agent_bucket_subject)),
        Depends(RateLimit("agent_poll_addr", limit=4000, window=600)),
    ],
)
async def poll(
    payload: PollIn,
    request: Request,
    _gate: None = Depends(agent_transport_gate),
    agent: PrintAgent = Depends(authenticated_agent),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The heartbeat and the fetch in one call.

    One call rather than two because they are the same fact: an agent that is
    asking for work is an agent that is alive, and a separate heartbeat would
    be a second thing to keep in step with the first. The request is held until
    there is a job or until the hold expires, so a phone's «Друкувати» reaches
    the head in well under a second.
    """
    notices = await device_inventory.record_poll(
        db,
        agent,
        printer_report=payload.printer.model_dump(),
        agent_version=payload.agent_version,
        station=payload.station,
        devices=payload.devices,
        address=client_ip(request),
    )
    await device_inventory.deliver(db, notices)
    # «ПГ-6b» S5: polls without a gap are what «a steady PC» means.
    agents.note_poll(agent.id)
    # «ПГ-3a»: the first poll after a wake from the panel is its answer.
    await pc_wake.note_poll(agent.id)
    # A command waiting for this PC («С-4») goes out now rather than after the
    # hold; one sent during the hold wakes it, and is taken on the way out. A
    # neighbour's wake to relay («ПГ-3a») is handed out the same way.
    commands = station_commands.take(agent.id)
    relay = pc_wake.take_relay(agent.id)
    jobs = [] if commands or relay else await agents.wait_for_jobs(agent.id)
    if not commands:
        commands = station_commands.take(agent.id)
    if not relay:
        relay = pc_wake.take_relay(agent.id)
    data: dict = {"jobs": jobs, "commands": commands}
    if relay:
        data["wake"] = relay
    if not jobs and not commands and not relay:
        # «ПГ-6b»: an update is offered only on a poll that brought nothing else,
        # and a fault in the offer never costs the heartbeat or a print.
        try:
            offer = await agent_release.offer_for(db, agent)
        except Exception:
            logger.exception(f"[АГЕНТ] Пропозицію оновлення для ПК #{agent.id} не зібрано")
            await db.rollback()
            offer = None
        if offer is not None:
            data["update"] = offer
    return {"status": "success", "data": data}


@router.post(
    "/jobs/{job_id}/ack",
    dependencies=[
        Depends(RateLimit("agent_ack", limit=1200, window=600, key_by=agent_bucket_subject)),
        Depends(RateLimit("agent_ack_addr", limit=4000, window=600)),
    ],
)
async def ack_job(
    job_id: str,
    payload: AckIn,
    _gate: None = Depends(agent_transport_gate),
    agent: PrintAgent = Depends(authenticated_agent),
) -> dict:
    """Say whether paper came out. A job id this agent was not handed is a 404.

    404 with nothing in it: an agent that could learn whether some other id
    exists could map the plant's runs by guessing, and there is no honest
    reason for it to ask about an id it was not given.
    """
    if not agents.ack(agent.id, job_id, payload.status, payload.error or None):
        raise HTTPException(status_code=404, detail="Такого завдання для цього принтера немає.")
    return {"status": "success", "data": {"job_id": job_id}}


@router.post(
    "/commands/{command_id}/ack",
    dependencies=[
        Depends(RateLimit("agent_ack", limit=1200, window=600, key_by=agent_bucket_subject)),
        Depends(RateLimit("agent_ack_addr", limit=4000, window=600)),
    ],
)
async def ack_command(
    command_id: str,
    payload: CommandAckIn,
    _gate: None = Depends(agent_transport_gate),
    agent: PrintAgent = Depends(authenticated_agent),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The PC says what came of a restart or a reboot («С-4»). Same 404 as a job's.

    A reboot is acked before the PC acts on it, so «done» there means «accepted»;
    the panel then sees the PC go quiet and come back.
    """
    if not await station_commands.answer(db, agent, command_id, payload.status, payload.error):
        raise HTTPException(status_code=404, detail="Такої команди для цього ПК немає.")
    return {"status": "success", "data": {"command_id": command_id}}


# ==========================================
# THE AGENT'S OWN UPDATE («ПГ-6b», P-175)
# ==========================================


def _release_or_404() -> agent_release.Release:
    rel = agent_release.release()
    if not rel.signed:
        raise HTTPException(status_code=404, detail=agent_release.UNSIGNED)
    return rel


_RELEASE_LIMITS = [
    # A PC downloads two files per release; a few retries on a bad line fit easily.
    Depends(RateLimit("agent_release", limit=30, window=600, key_by=agent_bucket_subject)),
    Depends(RateLimit("agent_release_addr", limit=600, window=600)),
]


@router.get("/release/agent.py", dependencies=_RELEASE_LIMITS)
async def release_file(
    _gate: None = Depends(agent_transport_gate),
    agent: PrintAgent = Depends(authenticated_agent),
) -> Response:
    """The agent this build carries, byte for byte. The PC verifies it; the server vouches for nothing."""
    rel = _release_or_404()
    return Response(content=rel.body, media_type="application/octet-stream")


@router.get("/release/agent.py.sig", dependencies=_RELEASE_LIMITS)
async def release_signature(
    _gate: None = Depends(agent_transport_gate),
    agent: PrintAgent = Depends(authenticated_agent),
) -> Response:
    """The detached signature of that file, as `ssh-keygen -Y sign` wrote it."""
    rel = _release_or_404()
    return Response(content=rel.signature, media_type="application/octet-stream")


@router.post(
    "/update/ack",
    dependencies=[
        Depends(RateLimit("agent_ack", limit=1200, window=600, key_by=agent_bucket_subject)),
        Depends(RateLimit("agent_ack_addr", limit=4000, window=600)),
    ],
)
async def ack_update(
    payload: UpdateAckIn,
    _gate: None = Depends(agent_transport_gate),
    agent: PrintAgent = Depends(authenticated_agent),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """`refused` / `staged` / `running` / `rolled_back` for an attempt this PC was offered.

    An attempt that is not this PC's, or a version other than the one offered,
    is the same 404 as a job's. `running` is the new version's first act on
    trial: its 200 is what lets the launcher promote it.
    """
    ok = await agent_release.ack(
        db, agent, payload.attempt, payload.version, payload.status, payload.reason
    )
    if not ok:
        raise HTTPException(status_code=404, detail=UPDATE_UNKNOWN_DETAIL)
    return {"status": "success", "data": {"attempt": payload.attempt}}
