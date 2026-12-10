"""Resolve every outbound HTTP hop once and connect to an approved address."""

import asyncio
import ipaddress
import re
import socket
from urllib.parse import SplitResult, urlsplit


def public_url(value: str) -> SplitResult:
    if len(value) > 2048 or any(ord(character) < 33 for character in value) or "\\" in value:
        raise ValueError("Invalid public website URL")
    parts = urlsplit(value)
    hostname = parts.hostname
    if (
        parts.scheme not in {"http", "https"} or not hostname or parts.username is not None or bool(parts.query)
        or parts.port not in {None, 443 if parts.scheme == "https" else 80}
        or not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", hostname)
        or hostname.endswith((".local", ".localhost", ".internal", ".onion", ".test", ".invalid"))
    ):
        raise ValueError("Enter a public HTTP or HTTPS website with a DNS hostname")
    return parts._replace(fragment="")


async def pinned_addresses(host: str, port: int) -> list[str]:
    records = await asyncio.wait_for(
        asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM), timeout=5,
    )
    addresses = list(dict.fromkeys(record[4][0] for record in records))
    if not addresses:
        raise ValueError("Website did not resolve")
    for value in addresses:
        address = ipaddress.ip_address(value)
        if isinstance(address, ipaddress.IPv6Address):
            address = address.ipv4_mapped or address
        if not address.is_global or address.is_multicast or address.is_reserved or "%" in value:
            raise ValueError("Website resolved to a non-public address")
        if address.version == 6 and address not in ipaddress.ip_network("2000::/3"):
            raise ValueError("Website resolved to a non-public address")
        if address.version == 6 and (address.sixtofour is not None or address.teredo is not None):
            raise ValueError("Website resolved to an IPv6 transition address")
    return addresses
