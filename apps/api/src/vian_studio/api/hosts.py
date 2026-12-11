"""The Host allow-list (DNS-rebinding guard): which names may reach the app.

The app only answers this computer, so the list is `VIAN_ALLOWED_HOSTS` (the loopback names by
default). Any other Host header is refused, which stops a rebound attacker domain
(`Host: evil.example`) from reaching the login or the API through the owner's browser.
"""

from vian_studio.config import Settings


def normalize_host(raw: str) -> str:
    """A Host / allow-list entry without port, lower case (`Vian.LAN:8000` -> `vian.lan`)."""
    value = raw.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        return value[: end + 1] if end != -1 else value
    if value.count(":") > 1:  # bare IPv6 literal
        return f"[{value}]"
    return value.split(":", 1)[0]


def build_allowed_hosts(settings: Settings) -> frozenset[str]:
    """The accepted Host names (no ports) for this configuration."""
    return frozenset(n for n in (normalize_host(raw) for raw in settings.allowed_hosts) if n)
