"""The proxy behind a room's door: the HTTP proxy a room's commands reach at its own loopback, which
carries a connection to a host the agent's network grants, or to an endpoint its session needs, and
refuses every other.

A request is a CONNECT to ``host:port``, or one whose target is an absolute ``http`` URL, which is
sent on with its path alone, and alone on its connection: it and its answer say ``Connection:
close``, so that a client that keeps its connections asks its next request on another. Its host
is granted by name (``granted``): a network that is off grants none, a list the hosts it names (a
pattern's ``*`` stands for any labels), open any, and none is ever a host it denies. Every
address the host resolves to must then be public (``public``): never loopback, private,
link-local (a cloud's metadata service's among them), shared or reserved, so that no name reaches
this computer or its network. The proxy connects to an address it checked, so a name cannot resolve
again elsewhere. The session's endpoints, its model's or its Git host's, are let through by host and
port alone, whatever the network. A refusal is a 403 that says why. It runs outside the room, in
its starter's process.
"""

from __future__ import annotations

import fnmatch
import ipaddress
import re
import socket
from contextlib import suppress
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit

from durin.session.door import Carried, accept, both, pump

if TYPE_CHECKING:
    from durin.session.session_program import Network

# The most a request's head may hold, and how long it may take to arrive.
_HEAD_BYTES = 64 * 1024
_HEAD_SECONDS = 30
_ESTABLISHED = b"HTTP/1.1 200 Connection established\r\n\r\n"
# The fields of a head that speak of its connection, which the proxy says itself.
_CONNECTION = {b"connection", b"proxy-connection", b"keep-alive"}
_HOST = re.compile(r"[a-z0-9._-]+")
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")


class Refused(Exception):
    """A request the proxy does not carry: its status and why."""

    def __init__(self, status: str, why: str) -> None:
        super().__init__(why)
        self.status = status


def granted(network: Network, host: str) -> bool:
    """Whether ``network`` reaches ``host`` by its name."""
    name = host.rstrip(".").lower()

    def named(patterns: tuple[str, ...]) -> bool:
        return any(fnmatch.fnmatchcase(name, pattern.rstrip(".").lower()) for pattern in patterns)

    return named(network.reach) and not named(network.denied)


def public(address: str) -> bool:
    """Whether ``address`` is one of a public host, an IPv4 address mapped into IPv6 as itself."""
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64 or ip.is_site_local:
            return False
    return ip.is_global and not ip.is_multicast


def _this_network(address: str) -> bool:
    """Whether ``address`` is this computer's own, or on its local IPv6 /64 link."""
    target = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(target, ipaddress.IPv6Address) and target.ipv4_mapped is not None:
        target = target.ipv4_mapped
    family = socket.AF_INET6 if isinstance(target, ipaddress.IPv6Address) else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.connect((str(target), 80))
            source = ipaddress.ip_address(probe.getsockname()[0].partition("%")[0])
    except OSError:
        return False
    if source == target:
        return True
    if isinstance(target, ipaddress.IPv6Address) and isinstance(source, ipaddress.IPv6Address):
        return (int(source) >> 64) == (int(target) >> 64)
    return False


def _valid_host(host: str) -> bool:
    if _HOST.fullmatch(host):
        return True
    if "%" in host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def serve(
    listener: socket.socket,
    carried: Carried,
    network: Network,
    model: frozenset[tuple[str, int]],
) -> None:
    """Carry each connection ``listener`` accepts as its request asks, until the listener is
    shut; ``model`` is the session's endpoints, each a host in lower case and its port."""
    accept(listener, carried, _carry, carried, network, model)


def _open(
    network: Network, model: frozenset[tuple[str, int]], host: str, port: int
) -> socket.socket:
    """A connection to ``host`` at ``port``, made only if the request may have it."""
    endpoint = (host.rstrip(".").lower(), port) in model
    if not endpoint and not granted(network, host):
        raise Refused("403 Forbidden", f"{host} is not a host this agent's network reaches")
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise Refused("502 Bad Gateway", f"{host} does not resolve: {error}") from None
    addresses = list(dict.fromkeys(info[4][:2] for info in found))
    if not endpoint:
        for address, _port in addresses:
            if not public(address) or _this_network(address):
                raise Refused(
                    "403 Forbidden", f"{host} is at {address}, an address of no public host"
                )
    failure: OSError | None = None
    for address in addresses:
        try:
            connection = socket.create_connection(address, timeout=_HEAD_SECONDS)
            connection.settimeout(None)
            return connection
        except OSError as error:
            failure = error
    raise Refused("502 Bad Gateway", f"{host} does not answer: {failure}")


def _closing(head: bytes) -> bytes:
    """``head``, a request's or an answer's without its blank line, ending its connection after
    it: its own fields of the connection replaced by ``Connection: close``."""
    line, *fields = head.split(b"\r\n")
    kept = [
        field
        for field in fields
        if field and field.partition(b":")[0].strip().lower() not in _CONNECTION
    ]
    return b"\r\n".join((line, *kept, b"Connection: close")) + b"\r\n\r\n"


def _head(connection: socket.socket) -> tuple[bytes, bytes]:
    """A head read from ``connection``, without its blank line, and what came after it; an empty
    head if the connection ended first."""
    head = b""
    while b"\r\n\r\n" not in head:
        if len(head) > _HEAD_BYTES:
            raise Refused("431 Request Header Fields Too Large", "the request's head is too long")
        data = connection.recv(65536)
        if not data:
            return b"", head
        head += data
    head, _, rest = head.partition(b"\r\n\r\n")
    return head, rest


def _request(head: bytes) -> tuple[str, int, bytes, bytes]:
    """The host and port a request's head asks for, what answers the client before its bytes are
    carried, and what is sent on before them."""
    line, _, rest = head.partition(b"\r\n")
    try:
        method, target, version = line.decode("ascii").split(" ")
        address = urlsplit(f"//{target}" if method == "CONNECT" else target)
        host, port = address.hostname, address.port
    except (UnicodeDecodeError, ValueError):
        raise Refused("400 Bad Request", f"a request names a host it may reach: {line!r}") from None
    if host is None or not _valid_host(host) or (method != "CONNECT" and address.scheme != "http"):
        raise Refused("400 Bad Request", f"a request CONNECTs or names an http URL: {target}")
    if method == "CONNECT":
        if port is None:
            raise Refused("400 Bad Request", f"a CONNECT names its port: {target}")
        return host, port, _ESTABLISHED, b""
    path = urlunsplit(("", "", address.path or "/", address.query, ""))
    return host, port or 80, b"", _closing(f"{method} {path} {version}\r\n".encode() + rest)


def _carry(
    client: socket.socket,
    carried: Carried,
    network: Network,
    model: frozenset[tuple[str, int]],
) -> None:
    try:
        client.settimeout(_HEAD_SECONDS)
        head, early = _head(client)
        if not head:
            return
        host, port, answer, sent = _request(head)
        upstream = _open(network, model, host, port)
    except Refused as refusal:
        why = f"{refusal}\n".encode()
        try:
            client.sendall(
                f"HTTP/1.1 {refusal.status}\r\nContent-Type: text/plain\r\n"
                f"Content-Length: {len(why)}\r\nConnection: close\r\n\r\n".encode()
                + why
            )
        except OSError:
            pass
        return
    except OSError:
        return
    with carried.holding(upstream):
        client.settimeout(None)
        try:
            client.sendall(answer)
            upstream.sendall(sent + early)
        except OSError:
            return
        both(client, upstream, pump if answer else _answered)


def _answered(upstream: socket.socket, client: socket.socket) -> None:
    """``pump`` of a plain request's answer, which ends its connection as its request does. The
    rest of the request goes on meanwhile: a server may answer only once it has it all."""
    try:
        said, rest = _head(upstream)
        client.sendall((_closing(said) if said else b"") + rest)
    except (OSError, Refused):
        for each in (upstream, client):
            with suppress(OSError):
                each.shutdown(socket.SHUT_RDWR)
        return
    pump(upstream, client)


__all__ = ["Refused", "granted", "public", "serve"]
