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

On-site devices that dial the public name still arrive through the router's
NAT hairpin with their 192.168.0.x source address, so they pass; the same
phone on mobile data does not.
"""

import os

import ipaddress

from fastapi import Request, WebSocket

from core.logger import logger
from core.ratelimit import _parse_networks, client_ip

# Loopback covers local development and the test suite; 192.168.0.0/24 is the
# plant's actual address plan. Override with FACTORY_LAN_CIDRS (comma-separated).
_DEFAULT_FACTORY_CIDRS = "127.0.0.0/8,::1/128,192.168.0.0/24"

_raw_cidrs = os.getenv("FACTORY_LAN_CIDRS") or _DEFAULT_FACTORY_CIDRS
FACTORY_NETWORKS = _parse_networks(_raw_cidrs, source="FACTORY_LAN_CIDRS")
if not FACTORY_NETWORKS:
    # An unparseable value must not turn into "nobody is on the LAN" — that
    # would lock every worker out and stop the plant. Fall back loudly.
    logger.critical(
        "[NETPOLICY] FACTORY_LAN_CIDRS не містить жодної коректної підмережі (%s) — "
        "використовую типовий перелік %s",
        _raw_cidrs,
        _DEFAULT_FACTORY_CIDRS,
    )
    FACTORY_NETWORKS = _parse_networks(_DEFAULT_FACTORY_CIDRS, source="FACTORY_LAN_CIDRS")

# Shown to a worker whose valid session is used from outside the plant.
WORKERS_LAN_ONLY_DETAIL = "Доступ можливий лише з мережі підприємства"
# Shown on the QR login/register endpoints, before anything else is revealed.
WORKER_LOGIN_LAN_ONLY_DETAIL = "Вхід працівників можливий лише з території заводу"


def ip_on_factory_lan(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in net for net in FACTORY_NETWORKS)


def connection_on_factory_lan(conn: Request | WebSocket) -> bool:
    """
    Whether this HTTP request or WebSocket arrived from the factory LAN.

    client_ip only reads `.client` and `.headers`, which Request and
    WebSocket share, so one helper serves both.
    """
    return ip_on_factory_lan(client_ip(conn))
