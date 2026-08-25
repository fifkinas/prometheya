"""Talking to MPD, which is what plays the radio in the workshop.

The music is not this application's job and deliberately stays that way. MPD
runs as a system service on the factory server with a one-line watchdog in
cron, and between them they keep the shop floor's radio playing through a
deploy, a crash of this backend and a rebuild of its image. What this module
adds is the one thing that used to need an SSH session: choosing the station,
and setting the volume it plays at.

The protocol is why there is no library here. MPD speaks line-based text over a
socket — it greets with `OK MPD 0.23.5`, takes one command per line, and answers
either `key: value` lines terminated by `OK`, or a single `ACK [...]` line. The
whole client is the sixty lines below; python-mpd2 would be a dependency, a
licence and a synchronous socket to wrap in a thread.

Reachability, which is the part that bites: the backend is in a container and
MPD listens on the host, so `MPD_HOST` is `host.docker.internal` (mapped to the
gateway in docker-compose.yml) and the host firewall has to allow 6600 from the
docker subnet. It does not by default — port 22 is open from there and 6600 is
not, which is exactly how this presented: `ssh` worked from inside the
container and `mpc` did not. Every failure in here therefore has to be an
ordinary, expected outcome rather than an exception someone forgot to catch.
Nothing the shop floor hears depends on this port: the announcements duck the
radio through the PulseAudio socket, so an unreachable MPD costs the panel its
station buttons and costs the workshop nothing.
"""

import asyncio
import contextlib
import os

from core.logger import logger

MPD_HOST = os.getenv("MPD_HOST", "host.docker.internal")
MPD_PORT = int(os.getenv("MPD_PORT", "6600"))

# Short on purpose. Everything here happens either while a director is watching
# a panel or in the second before an announcement plays; a stalled socket must
# lose the race rather than hold either of them up.
TIMEOUT_S = 3.0


class RadioUnavailableError(Exception):
    """MPD did not answer, or answered with an error.

    Callers that are about to speak swallow it; the panel turns it into a 503
    with a sentence the director can act on.
    """


class _Connection:
    """One MPD conversation: connect, greet, run commands, close.

    Not pooled. A command or two every few seconds does not justify keeping a
    socket alive across the plant's network, and a dead pooled connection is a
    failure that arrives at the worst possible moment — mid-announcement.
    """

    def __init__(self) -> None:
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def __aenter__(self) -> "_Connection":
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(MPD_HOST, MPD_PORT), timeout=TIMEOUT_S
            )
            self._reader, self._writer = reader, writer
            greeting = await asyncio.wait_for(reader.readline(), timeout=TIMEOUT_S)
        except (OSError, TimeoutError) as exc:
            raise RadioUnavailableError(f"{MPD_HOST}:{MPD_PORT} не відповідає ({exc})") from exc

        if not greeting.startswith(b"OK MPD"):
            raise RadioUnavailableError(f"Це не MPD: {greeting[:40]!r}")
        return self

    async def __aexit__(self, *_exc_info: object) -> None:
        if self._writer is not None:
            self._writer.close()
            # The far end may have hung up first: nothing left to close, and
            # nothing worth reporting.
            with contextlib.suppress(OSError):
                await self._writer.wait_closed()

    async def command(self, *parts: str) -> dict[str, str]:
        """One command, its answer parsed into a dict.

        MPD quotes arguments with double quotes and backslash escapes; a stream
        URL with a space in it is the realistic case, and a URL with a quote in
        it is the one that would otherwise end up as a second command.

        A newline is refused rather than escaped, because the protocol has no
        way to carry one: a command ends at the newline, so an argument holding
        one is two commands however it is quoted. Stream URLs come from a form
        in the panel, which makes this reachable input and not a hypothetical.
        """
        assert self._reader is not None and self._writer is not None  # noqa: S101 — inside `async with`

        head, *args = parts
        line = head
        for arg in args:
            if "\n" in arg or "\r" in arg:
                raise RadioUnavailableError("Адреса потоку не може містити переносу рядка")
            escaped = arg.replace("\\", "\\\\").replace('"', '\\"')
            line += f' "{escaped}"'

        self._writer.write(line.encode("utf-8") + b"\n")
        await self._writer.drain()

        values: dict[str, str] = {}
        while True:
            try:
                raw = await asyncio.wait_for(self._reader.readline(), timeout=TIMEOUT_S)
            except TimeoutError as exc:
                raise RadioUnavailableError(f"MPD не відповів на «{head}»") from exc
            if not raw:
                raise RadioUnavailableError(f"MPD закрив з'єднання на «{head}»")

            answer = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if answer == "OK":
                return values
            if answer.startswith("ACK"):
                raise RadioUnavailableError(f"MPD відхилив «{head}»: {answer}")
            key, _, value = answer.partition(": ")
            # Last one wins, which matters for nothing we read: `status` and
            # `currentsong` both answer with unique keys.
            values[key] = value


async def status() -> dict[str, str]:
    """`status` and `currentsong` merged — what is playing, and how loudly."""
    async with _Connection() as mpd:
        state = await mpd.command("status")
        song = await mpd.command("currentsong")
    return {**song, **state}


async def play_stream(url: str) -> None:
    """Switch the shop floor to this stream.

    `clear` before `add` because MPD's queue is a queue: adding the new station
    without it would leave the old one to resume when this stream drops, which
    on a radio stream is a matter of minutes.
    """
    async with _Connection() as mpd:
        await mpd.command("clear")
        await mpd.command("add", url)
        await mpd.command("play")
    logger.info(f"[РАДІО] Перемкнено на {url}")


async def set_volume(percent: int) -> None:
    """MPD's own volume, 0–100: the radio's resting level, set from the panel.

    Not the ducking. An announcement turns the radio down through PulseAudio
    (`set-sink-input-volume` in broadcast_service), which keeps the breaks
    working on a server where 6600 is firewalled off — and turning the sink
    itself down is the 21.08.2026 bug, where the announcement was ducked along
    with the radio it was talking over.
    """
    async with _Connection() as mpd:
        await mpd.command("setvol", str(max(0, min(100, percent))))
