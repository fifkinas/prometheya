"""The MPD client, against a socket that answers like MPD does.

A fake server rather than mocks, because what is worth testing here is the
protocol: the greeting, one command per line, `OK` versus `ACK`, and the
quoting of an argument. A mock of `asyncio.open_connection` would test that the
code calls the functions it calls.

Nothing in here touches the plant's MPD. The fake binds 127.0.0.1 on a port the
OS picks.
"""

import asyncio

import pytest

import services.radio_service as rs


class FakeMPD:
    """A socket that speaks just enough of the protocol, and records what it heard."""

    def __init__(self, greeting: bytes = b"OK MPD 0.23.5\n", answers: dict | None = None):
        self.greeting = greeting
        self.answers = answers or {}
        self.received: list[str] = []
        self._server: asyncio.AbstractServer | None = None
        self.port = 0

    async def __aenter__(self) -> "FakeMPD":
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_exc: object) -> None:
        assert self._server is not None
        self._server.close()
        await self._server.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(self.greeting)
        await writer.drain()
        while True:
            line = await reader.readline()
            if not line:
                break
            command = line.decode().rstrip("\n")
            self.received.append(command)
            head = command.split(" ", 1)[0]
            writer.write(self.answers.get(head, "OK\n").encode())
            await writer.drain()
        writer.close()


@pytest.fixture
def point_at(monkeypatch):
    """Aim the module at a fake server for the duration of one test."""

    def aim(server: FakeMPD) -> None:
        monkeypatch.setattr(rs, "MPD_HOST", "127.0.0.1")
        monkeypatch.setattr(rs, "MPD_PORT", server.port)

    return aim


@pytest.mark.asyncio
async def test_status_merges_what_is_playing_with_how_it_is_playing(point_at):
    async with FakeMPD(
        answers={
            "status": "volume: 100\nstate: play\nOK\n",
            "currentsong": "file: http://stream/one\nTitle: Something\nOK\n",
        }
    ) as server:
        point_at(server)

        state = await rs.status()

    assert state["volume"] == "100"
    assert state["state"] == "play"
    assert state["file"] == "http://stream/one"
    assert state["Title"] == "Something"


@pytest.mark.asyncio
async def test_switching_station_clears_the_queue_first(point_at):
    """Without `clear`, the old station resumes when the new stream drops."""
    async with FakeMPD() as server:
        point_at(server)

        await rs.play_stream("http://online.radioroks.ua/RadioROKS_HD")

    assert server.received == [
        "clear",
        'add "http://online.radioroks.ua/RadioROKS_HD"',
        "play",
    ]


@pytest.mark.asyncio
async def test_a_quote_in_a_url_is_escaped_not_passed_through(point_at):
    async with FakeMPD() as server:
        point_at(server)

        await rs.play_stream('http://x/a"b')

    assert server.received == ["clear", 'add "http://x/a\\"b"', "play"]


@pytest.mark.asyncio
async def test_a_newline_cannot_smuggle_in_a_second_command(point_at):
    """The protocol ends a command at the newline, so quoting cannot save this.

    Stream URLs are typed into a form in the panel, which makes this reachable
    input rather than a thought experiment.
    """
    async with FakeMPD() as server:
        point_at(server)

        with pytest.raises(rs.RadioUnavailableError, match="переносу рядка"):
            await rs.play_stream("http://x/\nkill")

    assert "kill" not in server.received


@pytest.mark.asyncio
async def test_the_volume_is_clamped_to_what_mpd_accepts(point_at):
    async with FakeMPD() as server:
        point_at(server)

        await rs.set_volume(300)
        await rs.set_volume(-5)

    assert server.received == ['setvol "100"', 'setvol "0"']


@pytest.mark.asyncio
async def test_a_refused_command_is_reported_not_swallowed(point_at):
    async with FakeMPD(answers={"setvol": "ACK [50@0] {setvol} No mixer\n"}) as server:
        point_at(server)

        with pytest.raises(rs.RadioUnavailableError, match="setvol"):
            await rs.set_volume(50)


@pytest.mark.asyncio
async def test_something_that_is_not_mpd_is_not_treated_as_mpd(point_at):
    async with FakeMPD(greeting=b"SSH-2.0-OpenSSH_9.6\n") as server:
        point_at(server)

        with pytest.raises(rs.RadioUnavailableError, match="Це не MPD"):
            await rs.status()


@pytest.mark.asyncio
async def test_a_closed_port_is_an_ordinary_answer(monkeypatch):
    """What the factory server does today: 6600 is firewalled off from docker.

    It has to arrive as RadioUnavailableError rather than an OSError escaping into
    a request handler — the panel turns this into a sentence about the firewall
    and the announcements carry on regardless.
    """
    monkeypatch.setattr(rs, "MPD_HOST", "127.0.0.1")
    # Port 1 needs privileges to bind, so nothing is listening on it.
    monkeypatch.setattr(rs, "MPD_PORT", 1)

    with pytest.raises(rs.RadioUnavailableError):
        await rs.status()


@pytest.mark.asyncio
async def test_a_mixerless_mpd_still_answers_a_status(point_at):
    """MPD says `volume: -1` when it has no mixer; the panel shows what it says."""
    async with FakeMPD(
        answers={"status": "volume: -1\nstate: play\nOK\n", "currentsong": "OK\n"}
    ) as server:
        point_at(server)

        assert (await rs.status())["volume"] == "-1"
