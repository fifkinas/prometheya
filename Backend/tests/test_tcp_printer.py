"""The printer on the network («Т-3», 03.10.2026).

A Godex with Ethernet takes its bytes on TCP port 9100 straight from this
server: a tablet's table cannot drive a USB printer (Android's web view has no
WebUSB), so the printer at such a table is on the network.

The machine here is a fake one -- an asyncio server on 127.0.0.1 that answers
`~S,CHECK` the way the plant's G500 answered it over USB on 18.09.2026 and
keeps every byte it is sent. The port is the test's own, patched over
`TCP_PORT`, because nothing may listen on 9100 on a developer's machine.
"""

import asyncio
import ipaddress

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

import core.printer_registry as registry
import services.printer_service as ps
from core.errors import ConflictError, ValidationError
from core.permissions import Permission
from core.printer_registry import PrinterRecord
from database.models import Printer, Workplace
from services import printer_admin_service, production_service

READY = b"00\r\n"
COVER_OPEN = b"04\r\n"


class FakeGodex:
    """A raw-print port: answers the status query, keeps the rest."""

    def __init__(self, answer: bytes = READY) -> None:
        self.answer = answer
        self.connections = 0
        self.received: list[bytes] = []
        self.server: asyncio.base_events.Server | None = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        got = bytearray()
        answered = False
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            got += chunk
            if not answered and ps.STATUS_COMMAND in got:
                answered = True
                writer.write(self.answer)
                await writer.drain()
        self.received.append(bytes(got))
        writer.close()

    async def settled(self, connections: int) -> None:
        """The server reads until the client hangs up -- give it that moment."""
        async with asyncio.timeout(2):
            while len(self.received) < connections:
                await asyncio.sleep(0.01)

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        assert self.server is not None
        self.server.close()
        await self.server.wait_closed()


@pytest.fixture(autouse=True)
def no_network_memory():
    ps._network_failures.clear()
    ps._pending_conditions.clear()
    yield
    ps._network_failures.clear()
    ps._pending_conditions.clear()


@pytest.fixture
async def godex(monkeypatch):
    machine = FakeGodex()
    port = await machine.start()
    monkeypatch.setattr(ps, "TCP_PORT", port)
    yield machine
    await machine.stop()


async def a_closed_port(monkeypatch) -> None:
    """A port nothing listens on: bound, read, released."""
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    monkeypatch.setattr(ps, "TCP_PORT", port)


def a_network_card(code: str = "st_9", address: str = "127.0.0.1") -> PrinterRecord:
    return PrinterRecord(
        code,
        "Принтер столу «Збирання 2»",
        "",
        "",
        30,
        20,
        2,
        12,
        5,
        transport=ps.TRANSPORT_TCP,
        address=address,
    )


# ------------------------------------------------------------------- the wire


@pytest.mark.asyncio
async def test_the_run_arrives_whole_after_the_state_was_asked(godex):
    run = b"^Q20,2\r\n" + b"X" * 20000 + b"\r\nE\r\n"

    result = await ps._attempt_print(run, a_network_card(), None, "Етикетки")

    assert result == "success"
    await godex.settled(2)
    assert godex.connections == 2, "one connection for the state, one for the run"
    status, printed = godex.received
    assert status.endswith(ps.STATUS_COMMAND)
    assert status.startswith(b"^XSET,IMMEDIATE,1")
    assert printed == run


@pytest.mark.asyncio
async def test_an_open_cover_refuses_the_run_before_a_byte_is_sent(godex):
    godex.answer = COVER_OPEN

    with pytest.raises(ps.PrinterConditionError) as refused:
        await ps._attempt_print(b"^Q20,2\r\nE\r\n", a_network_card(), None)

    await godex.settled(1)
    assert godex.connections == 1, "the run never connected"
    assert "кришка" in str(refused.value)
    assert "«Друк» ще раз" in str(refused.value), "a network printer has no «Надрукувати решту»"


@pytest.mark.asyncio
async def test_a_closed_port_names_the_address_and_the_cable(monkeypatch):
    await a_closed_port(monkeypatch)

    with pytest.raises(ps.PrinterUnreachableError):
        await ps._attempt_print(b"E\r\n", a_network_card(), None)

    sentence = ps.unreachable_sentence("Принтер столу «Збирання 2»", "192.168.0.60")
    assert "192.168.0.60" in sentence
    assert "Ethernet" in sentence


@pytest.mark.asyncio
async def test_a_test_print_names_the_address_when_nothing_answers(monkeypatch):
    await a_closed_port(monkeypatch)
    registry.reset_printers()
    registry._printers["st_9"] = a_network_card()

    with pytest.raises(HTTPException) as refused:
        await ps.queue_test_print(None, "st_9")

    assert refused.value.status_code == 503
    assert "127.0.0.1" in refused.value.detail
    assert "порту" in refused.value.detail


# -------------------------------------------------------------------- the poller


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.mark.asyncio
async def test_three_silent_sweeps_say_lost_once_and_the_card_reads_unreachable(db, monkeypatch):
    await a_closed_port(monkeypatch)
    card = a_network_card()
    registry.reset_printers()
    registry._printers[card.code] = card
    monkeypatch.setattr(ps, "AsyncSessionLocal", lambda: _Handle(db))
    told: list = []

    async def capture(_db, notices):
        told.extend(notices)

    import services.device_inventory as inventory

    monkeypatch.setattr(inventory, "deliver", capture)

    for _ in range(ps.TCP_LOST_AFTER_CHECKS - 1):
        await ps._poll_conditions_once()
    assert told == []
    assert ps.network_probe(card)["state"] == ps.PROBE_NETWORK

    await ps._poll_conditions_once()
    await ps._poll_conditions_once()

    assert [n.code for n in told] == ["printer_lost"], "said once, not on every sweep"
    assert told[0].audience == Permission.MANAGE_PRINTERS
    assert "127.0.0.1" in told[0].text
    assert ps.network_probe(card)["state"] == ps.PROBE_UNREACHABLE


@pytest.mark.asyncio
async def test_an_answer_resets_the_count(godex):
    card = a_network_card()
    ps._network_failures[card.code] = ps.TCP_LOST_AFTER_CHECKS

    condition, gone = await ps._sweep_network(card)

    assert (condition, gone) == ("ready", False)
    assert ps.network_probe(card)["state"] == ps.PROBE_NETWORK


# ---------------------------------------------------------------------- the card


@pytest.fixture
def plant_lan(monkeypatch):
    monkeypatch.setattr(
        printer_admin_service,
        "FACTORY_NETWORKS",
        [
            ipaddress.ip_network("127.0.0.0/8"),
            ipaddress.ip_network("192.168.0.0/24"),
            ipaddress.ip_network("95.46.73.84/32"),
        ],
    )


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",  # the server itself
        "169.254.10.10",  # link-local
        "8.8.8.8",  # the internet
        "95.46.73.84",  # the router's public side, in the list as a single host
        "192.168.0.0",  # the network address
        "192.168.0.255",  # the broadcast
        "192.168.1.20",  # private, but not the plant's
        "printer.local",  # a name, not an address
        "",
    ],
)
def test_the_card_takes_only_an_address_on_the_plant_floor(plant_lan, address):
    with pytest.raises(ValidationError) as refused:
        printer_admin_service.check_network_address(address)
    assert "192.168.0.0/24" in str(refused.value)
    assert "127.0.0.0/8" not in str(refused.value)


def test_a_floor_address_is_taken_and_trimmed(plant_lan):
    assert printer_admin_service.check_network_address(" 192.168.0.60 ") == "192.168.0.60"


@pytest.mark.asyncio
async def test_a_network_printer_is_added_with_a_station_code_and_no_device(
    db, make_worker, plant_lan
):
    director = await make_worker(role="super_admin")

    card = await printer_admin_service.create_network_printer(
        db, "", "192.168.0.60", "30x20", director
    )

    assert card["code"].startswith("st_")
    assert card["transport"] == "tcp"
    assert card["address"] == "192.168.0.60"
    assert card["label_uk"] == "Мережевий принтер 192.168.0.60"
    assert card["probe"]["device"].startswith("192.168.0.60:")
    row = (await db.execute(select(Printer).where(Printer.code == card["code"]))).scalar_one()
    assert (row.usb_serial, row.device_fallback, row.width_mm) == ("", "", 30)


@pytest.mark.asyncio
async def test_two_cards_cannot_share_an_address(db, make_worker, plant_lan):
    director = await make_worker(role="super_admin")
    await printer_admin_service.create_network_printer(
        db, "Перший", "192.168.0.60", "30x20", director
    )

    with pytest.raises(ConflictError) as refused:
        await printer_admin_service.create_network_printer(
            db, "Другий", "192.168.0.60", "30x20", director
        )
    assert "Перший" in str(refused.value)


@pytest.mark.asyncio
async def test_an_unknown_roll_is_refused(db, make_worker, plant_lan):
    director = await make_worker(role="super_admin")
    with pytest.raises(ValidationError):
        await printer_admin_service.create_network_printer(
            db, "", "192.168.0.60", "100x100", director
        )


@pytest.mark.asyncio
async def test_a_usb_card_takes_no_address_and_a_network_card_no_serial(db, make_worker, plant_lan):
    director = await make_worker(role="super_admin")
    card = await printer_admin_service.create_network_printer(
        db, "", "192.168.0.60", "30x20", director
    )

    class Patch:
        def __init__(self, **values):
            self.values = values

        def model_dump(self):
            return self.values

    with pytest.raises(ValidationError):
        await printer_admin_service.update_printer(
            db, "spec", Patch(address="192.168.0.61"), director
        )
    with pytest.raises(ValidationError):
        await printer_admin_service.update_printer(
            db, card["code"], Patch(usb_serial="AAAA1111"), director
        )

    moved = await printer_admin_service.update_printer(
        db, card["code"], Patch(address="192.168.0.61", device_fallback=""), director
    )
    assert moved["address"] == "192.168.0.61"


@pytest.mark.asyncio
async def test_the_database_refuses_a_network_card_without_an_address(db):
    db.add(
        Printer(
            code="st_77",
            label_uk="Без адреси",
            usb_serial="",
            device_fallback="",
            width_mm=30,
            height_mm=20,
            gap_mm=2,
            darkness=12,
            speed=5,
            transport="tcp",
            address=None,
        )
    )
    with pytest.raises(IntegrityError) as refused:
        await db.flush()
    assert "ck_printers_tcp_address" in str(refused.value)
    await db.rollback()


# --------------------------------------------------------------------- the table


@pytest.mark.asyncio
async def test_a_table_can_be_pointed_at_a_network_printer(db, make_worker, plant_lan):
    director = await make_worker(role="super_admin")
    card = await printer_admin_service.create_network_printer(
        db, "Принтер збирання", "192.168.0.60", "30x20", director
    )
    listed = await production_service.list_table_printers(db)
    assert "Принтер збирання" in {p["label_uk"] for p in listed["printers"]}

    row = (await db.execute(select(Printer).where(Printer.code == card["code"]))).scalar_one()
    table = Workplace(code="t3_a", station_kind="assembly", label_uk="Збирання Т-3")
    db.add(table)
    await db.flush()

    said = await production_service._point_at_printer(db, table, row.id)

    assert table.printer_id == row.id
    assert "Принтер збирання" in said


@pytest.mark.asyncio
async def test_two_assembly_tables_share_one_network_printer(db, make_worker, plant_lan):
    """«Ф-6» (03.10.2026): one G500 UES on a shelf between a pair of assembly
    benches. `workplaces.printer_id` carries no unique, and pointing the second
    table at the card the first one holds is the same act as pointing the first."""
    director = await make_worker(role="super_admin")
    card = await printer_admin_service.create_network_printer(
        db, "Принтер пари 1", "192.168.0.60", "30x20", director
    )
    row = (await db.execute(select(Printer).where(Printer.code == card["code"]))).scalar_one()
    left = Workplace(code="f6_a", station_kind="assembly", label_uk="Збирання Ф-6 ліворуч")
    right = Workplace(code="f6_b", station_kind="assembly", label_uk="Збирання Ф-6 праворуч")
    db.add_all([left, right])
    await db.flush()

    for table in (left, right):
        view = await production_service.update_workplace(
            db, director, table.id, {"printer_id": row.id}
        )
        assert (view["printer_id"], view["printer_label"]) == (row.id, "Принтер пари 1")

    for table in (left, right):
        state = await production_service.printer_state(db, table)
        assert (state["own"], state["state"]) == (True, "ok")


@pytest.mark.asyncio
async def test_the_table_tab_names_a_silent_network_printer(db, make_worker, plant_lan):
    director = await make_worker(role="super_admin")
    card = await printer_admin_service.create_network_printer(
        db, "Принтер збирання", "192.168.0.60", "30x20", director
    )
    row = (await db.execute(select(Printer).where(Printer.code == card["code"]))).scalar_one()
    table = Workplace(
        code="t3_b", station_kind="assembly", label_uk="Збирання Т-3", printer_id=row.id
    )
    db.add(table)
    await db.flush()

    healthy = await production_service.printer_state(db, table)
    assert (healthy["own"], healthy["state"], healthy["detail"]) == (True, "ok", None)

    ps._network_failures[card["code"]] = ps.TCP_LOST_AFTER_CHECKS
    silent = await production_service.printer_state(db, table)
    assert silent["state"] == ps.PROBE_UNREACHABLE
    assert "192.168.0.60" in silent["detail"]
