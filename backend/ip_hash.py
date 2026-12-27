"""Keyed hashing for caller identifiers (IP addresses, account ids).

Rate-limit buckets, the Turnstile counter, the anonymous AI budget and
the common-answer asker count all need a stable per-caller key, but none
of them needs the address itself. A plain sha256 of an IPv4 address can
be reversed by trying all 4 billion of them, so the hash is an HMAC keyed
by a server secret: IP_HASH_SECRET if set, else FLASK_SECRET_KEY (set in
production). Without either (local dev, tests) a fixed development key is
used, which keeps keys stable but offers no protection.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
from functools import lru_cache

_DEV_KEY = "shelah-dev-only-ip-hash-key"


@lru_cache(maxsize=1)
def _key() -> bytes:
    for name in ("IP_HASH_SECRET", "FLASK_SECRET_KEY"):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value.encode("utf-8")
    return _DEV_KEY.encode("utf-8")


def _network(value: str, v4_bits: int, v6_bits: int) -> str:
    """``value`` as its network when it is an IP address, else unchanged."""
    try:
        address = ipaddress.ip_address(value.partition("%")[0])
    except ValueError:
        return value
    address = getattr(address, "ipv4_mapped", None) or address
    bits = v4_bits if address.version == 4 else v6_bits
    if bits == address.max_prefixlen:
        return str(address)
    return str(ipaddress.ip_network((address, bits), strict=False))


def network_prefix(client_ip: str | None) -> str:
    """The wider network an address sits in (IPv4 /16, IPv6 /32), for limits
    on something many addresses share, such as a search engine's crawler."""
    return _network(client_ip or "", 16, 32)


def _caller(value: str) -> str:
    # One person controls a whole IPv6 /64, so every per-caller key is per /64.
    # IPv4 is unchanged; "ip:<address>" keeps its label.
    label = "ip:" if value.startswith("ip:") else ""
    address = value[len(label):]
    if ":" not in address:
        return value
    return label + _network(address, 32, 64)


def keyed_hash(value: str | None, length: int = 32) -> str:
    """Hex HMAC-SHA256 of *value*, truncated to *length* characters. An IPv6
    address is hashed as its /64."""
    digest = hmac.new(_key(), _caller(value or "").encode("utf-8"), hashlib.sha256)
    return digest.hexdigest()[:length]
