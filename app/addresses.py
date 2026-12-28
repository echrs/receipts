import ipaddress
import os
from collections.abc import Iterable
from urllib.parse import SplitResult, urlsplit

HOME_NETWORK_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal", ".ts.net")
DEFAULT_PORTS = {"http": 80, "https": 443}


def configured_allowed_hosts() -> list[str]:
    entries = os.environ.get("RECEIPTS_ALLOWED_HOSTS", "").split(",")
    return [entry.strip() for entry in entries if entry.strip()]


def _split_host(host: str) -> SplitResult:
    return urlsplit(host if "://" in host else f"//{host}")


def _name(address: SplitResult) -> str:
    return (address.hostname or "").rstrip(".")


def _name_or_blank(host: str) -> str:
    try:
        return _name(_split_host(host))
    except ValueError:
        return ""


def _is_ip_address(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def is_known_host(host: str, allowed_hosts: Iterable[str]) -> bool:
    name = _name_or_blank(host)
    if not name:
        return False
    is_bare_machine_name = "." not in name
    return (
        is_bare_machine_name
        or _is_ip_address(name)
        or name.endswith(HOME_NETWORK_SUFFIXES)
        or name in map(_name_or_blank, allowed_hosts)
    )


def _is_same_site(origin: str, host: str) -> bool:
    try:
        page, app = urlsplit(origin), _split_host(host)
        default_port = DEFAULT_PORTS.get(page.scheme)
        return _name(page) == _name(app) and (page.port or default_port) == (app.port or default_port)
    except ValueError:
        return False


def is_own_origin(origin: str, host: str, allowed_hosts: Iterable[str]) -> bool:
    return any(_is_same_site(origin, own) for own in (host, *allowed_hosts))
