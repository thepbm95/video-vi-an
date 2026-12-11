"""Loopback checks for bind addresses and client peers."""

import ipaddress


def is_loopback_host(host: str | None) -> bool:
    """True for `localhost` and loopback IP literals (`127.0.0.0/8`, `::1`, `[::1]`)."""
    if not host:
        return False
    name = host.strip().strip("[]").lower()
    if name == "localhost":
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped.is_loopback
    return address.is_loopback
