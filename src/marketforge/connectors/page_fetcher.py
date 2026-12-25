"""
Read one page from a website the project has not seen before (SPEC-003).

Every request has the same bounds: web addresses only, public hosts only, five
redirects, 5 MB, 30 seconds, and a pause between requests to one host. Whatever
goes wrong, the caller gets a PageFetchError with a machine-readable reason.

The host is looked up once per request, inside the network backend that opens
the connection, so the address that was checked is the address that is used.
httpcore still sees the original host name, and takes the Host header, the TLS
server name and the certificate check from it.
"""

from __future__ import annotations

import asyncio
import re
import socket
import ssl
import time
import zlib
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Sequence,
)
from contextlib import aclosing, asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from typing import Literal, NamedTuple, cast

import httpcore
import httpx

USER_AGENT = "MarketForgeBot/0.1"
HOST_INTERVAL_S = 2.0
_CONNECT_TIMEOUT_S = 15.0

Reason = Literal[
    "bad_url",
    "scheme_refused",
    "port_refused",
    "credentials_in_url",
    "address_refused",
    "dns_failed",
    "connection_failed",
    "timeout",
    "too_many_redirects",
    "too_large",
    "unsupported_type",
    "unsupported_encoding",
    "bad_response",
    "robots_refused",
    "robots_unavailable",
]
ROBOTS_REASONS: frozenset[Reason] = frozenset({"robots_refused", "robots_unavailable"})
RobotsCheck = Callable[[str], Awaitable[None]]  # raises PageFetchError to refuse a URL
Resolver = Callable[[str, int], Awaitable[Sequence[str]]]


class PageFetchError(Exception):
    """A page could not be read. `reason` is stable and safe to store or compare."""

    def __init__(self, reason: Reason, host: str = "") -> None:
        super().__init__(f"{reason}: {host}" if host else reason)
        self.reason: Reason = reason


@dataclass(frozen=True)
class Page:
    url: str  # after redirects
    status: int
    text: str  # empty unless status is 200
    content_type: str  # media type only, in lower case


@dataclass(frozen=True)
class Limits:
    max_bytes: int = 5 * 1024 * 1024  # after decompression
    timeout_s: float = 30.0  # for all redirects together, without the waits between requests
    max_redirects: int = 5


# ── Addresses ─────────────────────────────────────────────────────────────────

_REFUSED_V4 = (ip_network("192.0.0.0/24"), ip_network("192.88.99.0/24"))
_GLOBAL_V6 = ip_network("2000::/3")  # the only range IANA has given out for public use
_REFUSED_V6 = tuple(ip_network(n) for n in ("2001::/23", "2001:db8::/32", "3fff::/20"))
_NAT64 = ip_network("64:ff9b::/96")


def _embedded_v4(ip: IPv6Address) -> IPv4Address | None:
    """The IPv4 address that an IPv4-mapped, NAT64 or 6to4 address leads to."""
    if ip in _NAT64:
        return IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.ipv4_mapped or ip.sixtofour


def is_public_address(address: str) -> bool:
    """Whether an IP address is on the public internet. Anything unclear is not."""
    try:
        ip = ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, IPv6Address):
        if ip.scope_id is not None:
            return False
        embedded = _embedded_v4(ip)
        if embedded is None:
            listed = ip in _GLOBAL_V6 and not any(ip in net for net in _REFUSED_V6)
            return listed and ip.is_global
        ip = embedded
    special = ip.is_multicast or ip.is_reserved or any(ip in net for net in _REFUSED_V4)
    return ip.is_global and not special


def _ascii_host(url: httpx.URL) -> str:
    return url.raw_host.decode("ascii")


def _is_ip(host: str) -> bool:
    try:
        ip_address(host)
    except ValueError:
        return False
    return True


async def system_resolve(host: str, port: int) -> list[str]:
    """Every address the operating system gives for a host, in its order."""
    loop = asyncio.get_running_loop()
    found = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(entry[4][0]) for entry in found))


# ── Connection ────────────────────────────────────────────────────────────────


class _CheckedBackend(httpcore.AsyncNetworkBackend):
    """Looks the host up, checks every address, then connects to one of those."""

    def __init__(self, resolve: Resolver, dialler: httpcore.AsyncNetworkBackend) -> None:
        self._resolve = resolve
        self._dialler = dialler

    async def _addresses(self, host: str, port: int) -> Sequence[str]:
        if _is_ip(host):
            addresses: Sequence[str] = [host]
        else:
            try:
                addresses = await self._resolve(host, port)
            except TimeoutError:
                raise
            except (OSError, UnicodeError) as exc:
                raise PageFetchError("dns_failed", host) from exc
        if not addresses:
            raise PageFetchError("dns_failed", host)
        if not all(is_public_address(address) for address in addresses):
            raise PageFetchError("address_refused", host)
        return addresses

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        addresses = await self._addresses(host, port)
        # Shared between addresses, so one that never answers leaves time for the next.
        each = None if timeout is None else timeout / len(addresses)
        failure: Exception | None = None
        for address in addresses:
            try:
                return await self._dialler.connect_tcp(
                    address, port, each, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failure = exc
        raise failure or PageFetchError("connection_failed", host)


class _Body(httpx.AsyncByteStream):
    def __init__(self, response: httpcore.Response) -> None:
        self._response = response

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._response.aiter_stream():
            yield chunk

    async def aclose(self) -> None:
        await self._response.aclose()


class _Transport(httpx.AsyncBaseTransport):
    """httpx's own transport has no public way to set the network backend."""

    def __init__(self, backend: httpcore.AsyncNetworkBackend, tls: ssl.SSLContext) -> None:
        self._pool = httpcore.AsyncConnectionPool(ssl_context=tls, network_backend=backend)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        response = await self._pool.handle_async_request(
            httpcore.Request(
                method=request.method,
                url=httpcore.URL(
                    scheme=url.raw_scheme, host=url.raw_host, port=url.port, target=url.raw_path
                ),
                headers=request.headers.raw,
                extensions=request.extensions,
            )
        )
        return httpx.Response(response.status, headers=response.headers, stream=_Body(response))

    async def aclose(self) -> None:
        await self._pool.aclose()


# ── Pacing ────────────────────────────────────────────────────────────────────


@dataclass
class _Slot:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: int = 0
    last_end: float | None = None


class HostPacer:
    """One request at a time per host, with a pause after each. For one thread."""

    def __init__(
        self,
        interval_s: float = HOST_INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._interval_s = interval_s
        self._clock = clock
        self._sleep = sleep
        self._slots: dict[str, _Slot] = {}

    @asynccontextmanager
    async def turn(self, host: str) -> AsyncIterator[None]:
        slot = self._slots.setdefault(host, _Slot())
        slot.users += 1
        try:
            async with slot.lock:
                if slot.last_end is not None:
                    wait = slot.last_end + self._interval_s - self._clock()
                    if wait > 0:
                        await self._sleep(wait)
                try:
                    yield
                finally:
                    slot.last_end = self._clock()
        finally:
            slot.users -= 1
            if not slot.users:  # a used lock belongs to its event loop; the next run has another
                slot.lock = asyncio.Lock()


_shared_pacer = HostPacer()  # so that two agents in one run do not double up on a host


# ── Response body ─────────────────────────────────────────────────────────────


class _Inflater:
    """gzip or deflate with a ceiling on each step's output, which httpx does not offer."""

    def __init__(self, encoding: str) -> None:
        self._may_be_raw = encoding == "deflate"  # some servers leave out the zlib header
        self._stream = zlib.decompressobj(zlib.MAX_WBITS | (0 if self._may_be_raw else 16))

    def feed(self, data: bytes, room: int) -> bytes:
        """At most `room` bytes of output. `room` must be above zero."""
        may_be_raw, self._may_be_raw = self._may_be_raw, False
        try:
            return self._stream.decompress(data, room)
        except zlib.error as exc:
            if not may_be_raw:
                raise PageFetchError("bad_response") from exc
            self._stream = zlib.decompressobj(-zlib.MAX_WBITS)
            return self.feed(data, room)


def _inflater(response: httpx.Response) -> _Inflater | None:
    named = response.headers.get_list("content-encoding", split_commas=True)
    known = {"gzip", "x-gzip", "deflate", "br", "zstd", "compress"}
    used = [name for name in (n.strip().lower() for n in named) if name in known]
    if not used:
        return None
    if len(used) > 1 or used[0] not in {"gzip", "x-gzip", "deflate"}:
        raise PageFetchError("unsupported_encoding", _ascii_host(response.url))
    return _Inflater(used[0])


async def _read_body(response: httpx.Response, max_bytes: int) -> bytes:
    inflater = _inflater(response)
    body = bytearray()
    received = 0
    raw = cast(AsyncGenerator[bytes, None], response.aiter_raw())
    async with aclosing(raw) as chunks:
        async for chunk in chunks:
            received += len(chunk)
            # One byte over the limit is enough to know that there is more.
            body += inflater.feed(chunk, max_bytes - len(body) + 1) if inflater else chunk
            if max(received, len(body)) > max_bytes:
                raise PageFetchError("too_large", _ascii_host(response.url))
    return bytes(body)


def _media_type(response: httpx.Response) -> str:
    return str(response.headers.get("content-type", "")).partition(";")[0].strip().lower()


def _is_readable(media_type: str) -> bool:
    kind, _, name = media_type.partition("/")
    return kind == "text" or (
        kind == "application" and (name in {"json", "xml"} or name.endswith(("+json", "+xml")))
    )


def _decode(body: bytes, charset: str | None) -> str:
    if charset and charset.lower() != "punycode":  # takes minutes on a large body
        try:
            return body.decode(charset, "replace")
        except (LookupError, ValueError):  # unknown, or not a text encoding
            pass
    return body.decode("utf-8", "replace")


# ── Fetcher ───────────────────────────────────────────────────────────────────

_HOST_NAME = re.compile(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)*\.?")
# "127.1", "0x7f.1" and "2130706433" are addresses to some resolvers.
_NUMERIC_HOST = re.compile(r"(?:.*\.)?(?:\d+|0x[0-9a-f]*)\.?")


def _check_url(url: httpx.URL) -> None:
    host = _ascii_host(url)
    if url.scheme not in {"http", "https"}:
        raise PageFetchError("scheme_refused", host)
    if url.userinfo:
        raise PageFetchError("credentials_in_url", host)
    if url.port not in {None, 80, 443}:
        raise PageFetchError("port_refused", host)
    if _is_ip(host):
        return
    if not _HOST_NAME.fullmatch(host) or _NUMERIC_HOST.fullmatch(host):
        raise PageFetchError("bad_url", host)


@contextmanager
def _typed_errors(host: str = "") -> Iterator[None]:
    """Turn every expected failure into the one error callers handle."""
    try:
        yield
    except (TimeoutError, httpx.TimeoutException, httpcore.TimeoutException) as exc:
        raise PageFetchError("timeout", host) from exc
    except (httpx.ProtocolError, httpcore.ProtocolError) as exc:
        raise PageFetchError("bad_response", host) from exc
    except (httpx.InvalidURL, UnicodeError) as exc:
        raise PageFetchError("bad_url", host) from exc
    except (httpx.NetworkError, httpcore.NetworkError, OSError) as exc:
        raise PageFetchError("connection_failed", host) from exc


class _Redirect(NamedTuple):
    url: httpx.URL
    cookies: httpx.Cookies | None


class PageFetcher:
    """`await PageFetcher().get(url)` gives a Page or raises PageFetchError."""

    def __init__(
        self,
        *,
        resolve: Resolver = system_resolve,
        backend: httpcore.AsyncNetworkBackend | None = None,
        ssl_context: ssl.SSLContext | None = None,
        pacer: HostPacer | None = None,
        limits: Limits | None = None,
        robots: RobotsCheck | None = None,
    ) -> None:
        self._backend = _CheckedBackend(resolve, backend or httpcore.AnyIOBackend())
        self._tls = ssl_context or httpx.create_ssl_context(trust_env=False)
        self._pacer = pacer or _shared_pacer
        self._limits = limits or Limits()
        self._robots = robots

    async def get(self, url: str) -> Page:
        """Read a page, following redirects. Any HTTP status is a Page, not an error."""
        with _typed_errors():
            target = httpx.URL(url)
        cookies: httpx.Cookies | None = None
        time_left = self._limits.timeout_s
        loop = asyncio.get_running_loop()
        for _ in range(self._limits.max_redirects + 1):
            _check_url(target)
            # Only new kinds of fetching pass a check (connectors/robots.py). Whether the
            # older sources should is a separate decision (SPEC-005).
            if self._robots is not None:
                await self._robots(str(target))
            host = _ascii_host(target)
            async with self._pacer.turn(host.rstrip(".")):
                started = loop.time()
                with _typed_errors(host):
                    async with asyncio.timeout(time_left):
                        result = await self._request(target, cookies)
                time_left -= loop.time() - started
            if isinstance(result, Page):
                return result
            target, cookies = result
        raise PageFetchError("too_many_redirects", _ascii_host(target))

    async def _request(self, url: httpx.URL, cookies: httpx.Cookies | None) -> Page | _Redirect:
        """One request on a new client, so that no connection or cookie is left over."""
        async with (
            httpx.AsyncClient(
                transport=_Transport(self._backend, self._tls),
                trust_env=False,
                follow_redirects=False,
                cookies=cookies,
                timeout=httpx.Timeout(self._limits.timeout_s, connect=_CONNECT_TIMEOUT_S),
                headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"},
            ) as client,
            client.stream("GET", url) as response,
        ):
            if response.next_request is not None:
                following = response.next_request.url
                same_host = following.raw_host == url.raw_host
                return _Redirect(following, client.cookies if same_host else None)
            return await self._page(response)

    async def _page(self, response: httpx.Response) -> Page:
        media_type = _media_type(response)
        text = ""
        if response.status_code == 200:
            if not _is_readable(media_type):
                raise PageFetchError("unsupported_type", _ascii_host(response.url))
            body = await _read_body(response, self._limits.max_bytes)
            text = _decode(body, response.charset_encoding)
        return Page(str(response.url), response.status_code, text, media_type)
