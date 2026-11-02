"""
Network geography: which side of the factory fence a request comes from.

HTTPS on svarog.net.ua exposes the backend to the whole internet. Management
keeps working from anywhere — their login is password plus Telegram 2FA. A
worker's entire identity, though, is a QR scan with no password and no second
factor, so a worker session must only ever be usable from inside the factory
LAN. nginx cannot make that call (it does not know whose cookie it is
proxying), so the split is enforced here, per request, by the backend.

The client address comes from core.ratelimit.client_ip, which honours
X-Forwarded-For only when the immediate peer is one of our own proxies — a
forged header from an outside client cannot fake a LAN address.

**The NAT hairpin does NOT preserve the source address on this router.** This
module used to claim the opposite. Measured from 192.168.0.208 on 19.08.2026,
the same moment, the same route: through http://192.168.0.109 the backend saw
the LAN address and got as far as the QR check (401), while through
https://svarog.net.ua it saw the router's WAN address and answered 403 with
WORKER_LOGIN_LAN_ONLY_DETAIL. So a phone standing in the plant, dialling the
public name, is *off-LAN* as far as this module is concerned, and every
worker-facing route refuses it.

Two ways out, and they are the plant's decision, not this file's: resolve
svarog.net.ua to 192.168.0.109 inside the plant (split-horizon DNS on the
router, so internal traffic never leaves and keeps its source), or list the
router's WAN address in FACTORY_LAN_CIDRS as a single host — nothing but
hairpinned traffic from inside can arrive bearing it. The breadth check below
permits the second deliberately.
"""

import ipaddress
import os

from fastapi import HTTPException, Request, WebSocket

from core.logger import logger
from core.ratelimit import _parse_networks, client_ip

# Loopback covers local development and the test suite; 192.168.0.0/24 is the
# plant's actual address plan. Override with FACTORY_LAN_CIDRS (comma-separated).
_DEFAULT_FACTORY_CIDRS = "127.0.0.0/8,::1/128,192.168.0.0/24"

_raw_cidrs = os.getenv("FACTORY_LAN_CIDRS") or _DEFAULT_FACTORY_CIDRS
FACTORY_NETWORKS = _parse_networks(_raw_cidrs, source="FACTORY_LAN_CIDRS")


# A typo here is silent in a way the parse failure below is not. `0.0.0.0/0`
# parses perfectly and declares the entire internet to be the factory LAN,
# which switches off every check in this module at once — worker sessions
# would work from anywhere and nothing would be logged.
#
# What makes that dangerous is breadth, not publicness: the plant legitimately
# needs its own WAN address here (see the hairpin note above), and that address
# is public by definition. So a public entry is allowed as a single host and
# nothing wider — `95.46.73.84/32` passes, `95.46.0.0/16` and `0.0.0.0/0` do
# not. Private ranges keep their full freedom: `is_private` covers loopback,
# link-local and the RFC1918/ULA space, which is the whole of what a plant LAN
# can be, and none of it is reachable from the internet anyway.
def _is_too_broad(net: ipaddress.IPv4Network | ipaddress.IPv6Network) -> bool:
    return not net.is_private and net.num_addresses > 1


_too_broad = [net for net in FACTORY_NETWORKS if _is_too_broad(net)]
if _too_broad:
    logger.critical(
        "[NETPOLICY] FACTORY_LAN_CIDRS містить публічні діапазони (%s) — їх відкинуто. "
        "Публічну адресу можна вказати лише як окремий вузол (/32 або /128), "
        "наприклад зовнішню адресу заводського роутера.",
        ", ".join(str(net) for net in _too_broad),
    )
    FACTORY_NETWORKS = [net for net in FACTORY_NETWORKS if not _is_too_broad(net)]

if not FACTORY_NETWORKS:
    # A value that is unparseable, or that survived the filter above with
    # nothing left, must not turn into "nobody is on the LAN" — that would
    # lock every worker out and stop the plant. Fall back loudly.
    logger.critical(
        "[NETPOLICY] FACTORY_LAN_CIDRS не містить жодної придатної підмережі (%s) — "
        "використовую типовий перелік %s",
        _raw_cidrs,
        _DEFAULT_FACTORY_CIDRS,
    )
    FACTORY_NETWORKS = _parse_networks(_DEFAULT_FACTORY_CIDRS, source="FACTORY_LAN_CIDRS")

# Shown to a worker whose valid session is used from outside the plant.
WORKERS_LAN_ONLY_DETAIL = "Доступ можливий лише з мережі підприємства"
# Shown on the QR login/register endpoints, before anything else is revealed.
WORKER_LOGIN_LAN_ONLY_DETAIL = "Вхід працівників можливий лише з території заводу"

# The STATION gate's three sentences (batch «З», 11.09.2026). One place for
# them because two doors ask the same question: the station's HTTP routes
# (api/routers/production.py) and the /ws `subscribe` action. A tablet turned
# away by either must read the same words, and two copies would drift.
# Network first; a missing cookie and a refused one differ because the repairs
# differ: the first is the tablet's own password screen, the second means the
# password was rotated and a foreman has to bring the new one.
STATION_OFF_LAN_DETAIL = (
    "Ця станція приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi станції."
)
STATION_LOCKED_DETAIL = "Станцію заблоковано. Введіть пароль планшета."
# M2-21a: no kiosk password in force, so no typed word opens the lock screen.
KIOSK_UNSET_DETAIL = (
    "Пароль планшетів ще не встановлено. Попросіть керівника встановити його "
    "в панелі: «Система» → «Пароль планшетів»."
)
STATION_STALE_COOKIE_DETAIL = "Пароль планшета змінено. Попросіть бригадира ввести новий."

# The BIND gate's refusal: a worker's phone scanned a table's QR from outside
# the plant's network (the hairpin note at the top of this module is the usual
# reason). It names the Wi-Fi, because that is the repair.
BIND_OFF_LAN_DETAIL = (
    "Заводська мережа не бачить цей телефон. "
    "Підключіться до заводського Wi-Fi і відскануйте код ще раз."
)


def ip_on_factory_lan(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in net for net in FACTORY_NETWORKS)


def connection_on_factory_lan(conn: Request | WebSocket) -> bool:
    """
    Whether this HTTP request or WebSocket arrived from the factory LAN.

    client_ip takes the shared HTTPConnection base, so one helper serves both.
    """
    return ip_on_factory_lan(client_ip(conn))


def require_factory_lan(request: Request) -> None:
    """
    Worker login is LAN-only. Checked BEFORE the QR session: an internet
    client must not even learn whether a QR session id is valid. Management
    logs in through /foreman/request-auth (password + Telegram 2FA), which
    deliberately stays reachable from anywhere.

    Lifted here from api/routers/auth.py on 11.09.2026 (batch «З»), which
    re-imports it: the production router's gates are the same question with
    their own sentences, and the network answer belongs to this module.
    """
    if not connection_on_factory_lan(request):
        raise HTTPException(status_code=403, detail=WORKER_LOGIN_LAN_ONLY_DETAIL)
