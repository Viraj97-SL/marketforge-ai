"""
Tests for the bounded page fetcher (SPEC-003, PLAN-003 T6).

No external network. The address rules are never relaxed: a fake resolver names
public addresses, and a fake dialler notes the address it was given, then
connects to a server on loopback instead.
"""

from __future__ import annotations

import asyncio
import datetime
import gzip
import socket
import ssl
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpcore
import pytest

from marketforge.agents.data_collection import additional_agents, funding_news_agent
from marketforge.agents.data_collection.source_health import collect_fetches, record_error
from marketforge.connectors import page_fetcher
from marketforge.connectors.page_fetcher import (
    HostPacer,
    Limits,
    PageFetcher,
    PageFetchError,
    is_public_address,
    system_resolve,
)

PUBLIC = "93.184.215.14"
PUBLIC_2 = "1.1.1.1"
PUBLIC_V6 = "2606:4700:4700::1111"
MB = 1024 * 1024

Reply = Callable[[str, asyncio.StreamWriter], Awaitable[None]]


def reply(
    body: bytes = b"<p>hi</p>",
    status: str = "200 OK",
    length: int | None = None,
    **headers: str,
) -> bytes:
    fields = {"Content-Type": "text/html; charset=utf-8", "Connection": "close"}
    fields |= {name.replace("_", "-"): value for name, value in headers.items()}
    fields["Content-Length"] = str(len(body) if length is None else length)
    head = "".join(f"{k}: {v}\r\n" for k, v in fields.items() if v)
    return f"HTTP/1.1 {status}\r\n{head}\r\n".encode() + body


def redirect(location: str, **headers: str) -> bytes:
    return reply(b"", "302 Found", None, Location=location, **headers)


class Site:
    """A loopback server, plus the resolver and dialler that lead to it."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.dialled: list[tuple[str, int]] = []
        self.lookups: list[str] = []
        self.dns: dict[str, list[list[str]]] = {}  # successive answers per host
        self.pages: dict[str, bytes | Reply] = {}
        self.dead: set[str] = set()
        self.port = 0
        self.active = self.most_active = 0

    async def resolve(self, host: str, port: int) -> list[str]:
        self.lookups.append(host)
        answers = self.dns.get(host, [[PUBLIC]])
        return answers.pop(0) if len(answers) > 1 else answers[0]

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.active += 1
        self.most_active = max(self.active, self.most_active)
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            self.requests.append(head)
            page = self.pages.get(head.split(" ")[1], reply())
            if isinstance(page, bytes):
                writer.write(page)
                await writer.drain()
            else:
                await page(head, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass  # the fetcher hung up, which many tests expect
        finally:
            self.active -= 1
            writer.close()


class Dialler(httpcore.AnyIOBackend):
    def __init__(self, site: Site) -> None:
        self.site = site

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        self.site.dialled.append((host, port))
        if host in self.site.dead:
            raise httpcore.ConnectError("unreachable")
        return await super().connect_tcp("127.0.0.1", self.site.port, timeout)


@asynccontextmanager
async def running(site: Site, tls: ssl.SSLContext | None = None) -> AsyncIterator[Site]:
    server = await asyncio.start_server(site.serve, "127.0.0.1", 0, ssl=tls)
    site.port = server.sockets[0].getsockname()[1]
    try:
        yield site
    finally:
        server.close()


@pytest.fixture
async def site() -> AsyncIterator[Site]:
    async with running(Site()) as started:
        yield started


class FakeTime:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 3))
        self.now += seconds
        await asyncio.sleep(0)


def fetcher(site: Site, time: FakeTime | None = None, **options: Any) -> PageFetcher:
    time = time or FakeTime()
    pacer = HostPacer(clock=time.clock, sleep=time.sleep)
    return PageFetcher(resolve=site.resolve, backend=Dialler(site), pacer=pacer, **options)


async def refusal(site: Site, url: str, **options: Any) -> str:
    with pytest.raises(PageFetchError) as caught:
        await fetcher(site, **options).get(url)
    return caught.value.reason


class TestPage:
    async def test_a_normal_page(self, site: Site) -> None:
        site.pages["/jobs?a=1"] = reply("<p>£ é</p>".encode())
        page = await fetcher(site).get("http://acme.com/jobs?a=1")
        assert page.url == "http://acme.com/jobs?a=1"
        assert (page.status, page.text, page.content_type) == (200, "<p>£ é</p>", "text/html")
        assert "Host: acme.com\r\n" in site.requests[0]
        assert "User-Agent: MarketForgeBot/0.1\r\n" in site.requests[0]
        assert site.dialled == [(PUBLIC, 80)]

    async def test_the_declared_charset_is_used(self, site: Site) -> None:
        site.pages["/"] = reply("é".encode("latin-1"), Content_Type="text/html; charset=latin-1")
        assert (await fetcher(site).get("http://acme.com/")).text == "é"

    @pytest.mark.parametrize("charset", ["nonsense", "zlib", "punycode", "undefined"])
    async def test_an_unusable_charset_is_read_as_utf8(self, site: Site, charset: str) -> None:
        site.pages["/"] = reply("é".encode(), Content_Type=f"text/html; charset={charset}")
        assert (await fetcher(site).get("http://acme.com/")).text == "é"

    async def test_an_error_page_gives_its_status_whatever_its_type(self, site: Site) -> None:
        site.pages["/"] = reply(b"x", "403 Forbidden", Content_Type="image/png")
        page = await fetcher(site).get("http://acme.com/")
        assert (page.status, page.text) == (403, "")

    async def test_environment_proxies_are_ignored(
        self, site: Site, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, "http://10.9.9.9:3128")
        assert (await fetcher(site).get("http://acme.com/")).status == 200
        assert site.dialled == [(PUBLIC, 80)]


class TestUrlRules:
    @pytest.mark.parametrize(
        ("url", "reason"),
        [
            ("ftp://acme.com/", "scheme_refused"),
            ("file:///etc/passwd", "scheme_refused"),
            ("//acme.com/", "scheme_refused"),
            ("http://acme.com:8080/", "port_refused"),
            ("http://acme.com:0/", "port_refused"),
            ("http://user:pw@acme.com/", "credentials_in_url"),
            ("http://user@acme.com/", "credentials_in_url"),
            ("http:///jobs", "bad_url"),
            ("http://a b/", "bad_url"),
            ("http://acme.com%00.x/", "bad_url"),
            ("http://[::1/", "bad_url"),
            ("not a url", "scheme_refused"),
        ],
    )
    async def test_refused_before_any_lookup(self, site: Site, url: str, reason: str) -> None:
        assert await refusal(site, url) == reason
        assert not site.lookups and not site.dialled

    @pytest.mark.parametrize(
        "host",
        ["2130706433", "134744072", "0x7f000001", "0x7f.1", "127.1", "0177.0.0.1", "8.8.8.8."],
    )
    async def test_decimal_hex_and_octal_hosts_are_refused(self, site: Site, host: str) -> None:
        assert await refusal(site, f"http://{host}/") == "bad_url"
        assert not site.lookups and not site.dialled

    async def test_port_80_and_443_are_accepted_when_written_out(self, site: Site) -> None:
        await fetcher(site).get("http://acme.com:80/")
        await fetcher(site).get("http://acme.com:443/")
        assert [port for _, port in site.dialled] == [80, 443]

    async def test_an_idn_host_is_looked_up_and_sent_in_ascii(self, site: Site) -> None:
        await fetcher(site).get("http://münchen.de/")
        assert site.lookups == ["xn--mnchen-3ya.de"]
        assert "Host: xn--mnchen-3ya.de\r\n" in site.requests[0]

    async def test_unicode_dots_do_not_hide_an_address(self, site: Site) -> None:
        assert await refusal(site, "http://127。0。0。1/") == "address_refused"

    async def test_a_malformed_idn_host_gives_the_typed_error(self, site: Site) -> None:
        site.pages["/"] = redirect("http://xn--a/")
        with pytest.raises(PageFetchError):
            await fetcher(site).get("http://acme.com/")


REFUSED = [
    "0.0.0.0", "10.1.2.3", "100.64.0.1", "127.0.0.1", "169.254.169.254", "172.16.0.1",
    "192.0.0.9", "192.0.2.1", "192.88.99.1", "192.168.1.1", "198.18.0.1", "203.0.113.9",
    "224.0.0.1", "239.1.1.1", "240.0.0.1", "255.255.255.255",
    "::", "::1", "::127.0.0.1", "fe80::1", "fe80::1%eth0", "fc00::1", "fd12::1", "fec0::1",
    "ff02::1", "2001:db8::1", "2001:0:1::1", "3fff::1", "4000::1", "100::1",
    "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:169.254.169.254", "::ffff:224.0.0.1",
    "64:ff9b::7f00:1", "64:ff9b::a00:1", "64:ff9b::a9fe:a9fe", "64:ff9b:1::808:808",
    "2002:7f00:1::", "2002:a00:1::1", "2002:a9fe:a9fe::1", "2606:4700::1%eth0", "", "acme.com",
]  # fmt: skip


class TestAddressRules:
    @pytest.mark.parametrize("address", REFUSED)
    def test_not_public(self, address: str) -> None:
        assert not is_public_address(address)

    @pytest.mark.parametrize(
        "address",
        [PUBLIC, PUBLIC_V6, "::ffff:8.8.8.8", "64:ff9b::808:808", "2002:808:808::1"],
    )
    def test_public(self, address: str) -> None:
        assert is_public_address(address)

    @pytest.mark.parametrize("bad", ["10.0.0.1", "::1", "::ffff:127.0.0.1", "100.64.0.1"])
    @pytest.mark.parametrize("bad_first", [True, False])
    async def test_one_private_address_refuses_the_host(
        self, site: Site, bad: str, bad_first: bool
    ) -> None:
        site.dns["acme.com"] = [[bad, PUBLIC] if bad_first else [PUBLIC, bad]]
        assert await refusal(site, "http://acme.com/") == "address_refused"
        assert site.dialled == []

    @pytest.mark.parametrize("host", ["127.0.0.1", "[::1]", "[::ffff:10.0.0.1]", "[fe80::1%25lo]"])
    async def test_a_literal_address_is_checked_too(self, site: Site, host: str) -> None:
        assert await refusal(site, f"http://{host}/") == "address_refused"
        assert site.dialled == []

    async def test_no_addresses_and_failed_lookups(self, site: Site) -> None:
        site.dns["acme.com"] = [[]]
        assert await refusal(site, "http://acme.com/") == "dns_failed"

        async def broken(host: str, port: int) -> list[str]:
            raise socket.gaierror("no such host")

        with pytest.raises(PageFetchError, match="dns_failed"):
            await PageFetcher(resolve=broken, backend=Dialler(site)).get("http://acme.com/")

    async def test_the_next_checked_address_is_tried(self, site: Site) -> None:
        site.dns["acme.com"] = [[PUBLIC_V6, PUBLIC]]
        site.dead = {PUBLIC_V6}
        assert (await fetcher(site).get("http://acme.com/")).status == 200
        assert [host for host, _ in site.dialled] == [PUBLIC_V6, PUBLIC]


class TestPinning:
    async def test_an_address_that_changes_is_looked_up_once_and_pinned(
        self, site: Site, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The real resolver, with DNS that turns private after the first answer."""
        answers = iter([PUBLIC, "127.0.0.1", "127.0.0.1"])
        asked = []

        def changing(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
            asked.append(host)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (next(answers), port))]

        monkeypatch.setattr(socket, "getaddrinfo", changing)
        fetch = PageFetcher(backend=Dialler(site), pacer=HostPacer(interval_s=0))
        assert (await fetch.get("http://acme.com/")).status == 200
        assert asked == ["acme.com"]
        assert site.dialled == [(PUBLIC, 80)]
        with pytest.raises(PageFetchError, match="address_refused"):
            await fetch.get("http://acme.com/")
        assert len(site.dialled) == 1

    async def test_the_real_dialler_makes_no_lookup_for_an_address(
        self, site: Site, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def unexpected(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("second lookup")

        monkeypatch.setattr(socket, "getaddrinfo", unexpected)
        stream = await httpcore.AnyIOBackend().connect_tcp("127.0.0.1", site.port)
        assert stream.get_extra_info("server_addr") == ("127.0.0.1", site.port)
        await stream.aclose()

    async def test_defaults_refuse_loopback_names(self) -> None:
        with pytest.raises(PageFetchError, match="address_refused"):
            await PageFetcher().get("http://localhost/")
        assert set(await system_resolve("localhost", 80)) <= {"127.0.0.1", "::1"}


def certificate(tmp_path: Path, name: str) -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """Server and client contexts for a throwaway certificate."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder(subject, subject, key.public_key(), x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
    )
    secret = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    pem = tmp_path / "server.pem"
    pem.write_bytes(secret + cert)
    server = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    server.load_cert_chain(pem)
    return server, ssl.create_default_context(cadata=cert.decode())


class TestTls:
    async def test_host_name_is_kept_for_sni_certificate_and_host_header(
        self, tmp_path: Path
    ) -> None:
        server, client = certificate(tmp_path, "jobs.acme.com")
        names = []
        server.sni_callback = lambda sock, name, context: names.append(name)
        async with running(Site(), server) as site:
            page = await fetcher(site, ssl_context=client).get("https://jobs.acme.com/")
            assert page.status == 200
            assert names == ["jobs.acme.com"]
            assert site.dialled == [(PUBLIC, 443)]
            assert "Host: jobs.acme.com\r\n" in site.requests[0]

    async def test_a_certificate_for_another_name_is_refused(self, tmp_path: Path) -> None:
        server, client = certificate(tmp_path, "other.com")
        async with running(Site(), server) as site:
            reason = await refusal(site, "https://jobs.acme.com/", ssl_context=client)
            assert reason == "connection_failed"
            assert site.requests == []

    async def test_an_untrusted_certificate_is_refused_by_default(self, tmp_path: Path) -> None:
        server, _ = certificate(tmp_path, "jobs.acme.com")
        async with running(Site(), server) as site:
            assert await refusal(site, "https://jobs.acme.com/") == "connection_failed"


class TestRedirects:
    async def test_five_are_followed_and_the_last_url_is_returned(self, site: Site) -> None:
        for step in range(5):
            site.pages[f"/{step}"] = redirect(f"/{step + 1}")
        page = await fetcher(site).get("http://acme.com/0")
        assert (page.url, page.status) == ("http://acme.com/5", 200)

    async def test_a_sixth_is_refused(self, site: Site) -> None:
        site.pages["/"] = redirect("/")
        assert await refusal(site, "http://acme.com/") == "too_many_redirects"
        assert len(site.requests) == 6

    @pytest.mark.parametrize(
        ("location", "reason"),
        [
            ("http://internal.acme.com/", "address_refused"),
            ("http://169.254.169.254/latest/meta-data/", "address_refused"),
            ("http://[::1]/", "address_refused"),
            ("http://2130706433/", "bad_url"),
            ("http://acme.com:6379/", "port_refused"),
            ("http://a:b@acme.com/", "credentials_in_url"),
            ("file:///etc/passwd", "scheme_refused"),
        ],
    )
    async def test_every_check_is_repeated(self, site: Site, location: str, reason: str) -> None:
        site.dns["internal.acme.com"] = [["10.0.0.5"]]
        site.pages["/"] = redirect(location)
        assert await refusal(site, "http://acme.com/") == reason
        assert len(site.dialled) == 1

    async def test_the_same_host_is_checked_again(self, site: Site) -> None:
        site.dns["acme.com"] = [[PUBLIC], ["127.0.0.1"]]
        site.pages["/"] = redirect("/next", Connection="keep-alive")
        assert await refusal(site, "http://acme.com/") == "address_refused"
        assert site.lookups == ["acme.com", "acme.com"]

    async def test_cookies_stay_on_their_host_and_page(self, site: Site) -> None:
        cookie = "seen=1; Domain=acme.com; Path=/"
        site.pages["/"] = redirect("/again", Set_Cookie=cookie)
        site.pages["/again"] = redirect("http://www.acme.com/www")
        site.pages["/www"] = redirect("http://acme.com/back")
        fetch = fetcher(site)
        await fetch.get("http://acme.com/")
        await fetch.get("http://acme.com/later")
        with_cookie = [r.split(" ")[1] for r in site.requests if "cookie:" in r.lower()]
        assert with_cookie == ["/again"]


async def drip(head: str, writer: asyncio.StreamWriter) -> None:
    writer.write(reply(b"", length=10_000))
    for _ in range(10_000):
        writer.write(b"x")
        await writer.drain()
        await asyncio.sleep(0.01)


class Flood:
    """Sends far more than the limit and counts what was accepted."""

    def __init__(self, length: int) -> None:
        self.length = length
        self.sent = 0

    async def __call__(self, head: str, writer: asyncio.StreamWriter) -> None:
        writer.write(reply(b"", length=self.length))
        for _ in range(200):
            writer.write(b"x" * MB)
            await writer.drain()
            self.sent += MB


class TestLimits:
    def test_the_agreed_defaults(self) -> None:
        assert Limits() == Limits(max_bytes=5 * MB, timeout_s=30.0, max_redirects=5)
        assert page_fetcher.HOST_INTERVAL_S == 2.0

    @pytest.mark.parametrize(("extra", "allowed"), [(0, True), (1, False)])
    async def test_the_size_limit_is_exact(self, site: Site, extra: int, allowed: bool) -> None:
        site.pages["/"] = reply(b"x" * (5 * MB + extra))
        if allowed:
            assert len((await fetcher(site).get("http://acme.com/")).text) == 5 * MB
        else:
            assert await refusal(site, "http://acme.com/") == "too_large"

    async def test_reading_stops_early(self, site: Site) -> None:
        flood = Flood(length=200 * MB)
        site.pages["/"] = flood
        assert await refusal(site, "http://acme.com/") == "too_large"
        assert flood.sent < 50 * MB  # what fits in socket buffers, not 200 MB

    @pytest.mark.parametrize("encoding", ["gzip", "deflate"])
    async def test_a_decompression_bomb_is_stopped_early(
        self, site: Site, encoding: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        compress = gzip.compress if encoding == "gzip" else zlib.compress
        site.pages["/"] = reply(compress(b"\0" * (100 * MB)), Content_Encoding=encoding)
        produced = []
        feed = page_fetcher._Inflater.feed

        def counting(self: page_fetcher._Inflater, data: bytes, room: int) -> bytes:
            out = feed(self, data, room)
            produced.append(len(out))
            return out

        monkeypatch.setattr(page_fetcher._Inflater, "feed", counting)
        assert await refusal(site, "http://acme.com/") == "too_large"
        assert sum(produced) == 5 * MB + 1

    async def test_compressed_pages_are_read(self, site: Site) -> None:
        body = b"<p>jobs</p>" * 100
        raw = zlib.compressobj(wbits=-zlib.MAX_WBITS)
        site.pages["/gzip"] = reply(gzip.compress(body), Content_Encoding="gzip")
        site.pages["/zlib"] = reply(zlib.compress(body), Content_Encoding="deflate")
        site.pages["/raw"] = reply(raw.compress(body) + raw.flush(), Content_Encoding="deflate")
        for path in ("/gzip", "/zlib", "/raw"):
            page = await fetcher(site).get(f"http://acme.com{path}")
            assert page.text == body.decode()
        assert "Accept-Encoding: gzip, deflate\r\n" in site.requests[0]

    @pytest.mark.parametrize(
        ("encoding", "reason"),
        [
            ("br", "unsupported_encoding"),
            ("zstd", "unsupported_encoding"),
            ("gzip, gzip", "unsupported_encoding"),
            ("gzip", "bad_response"),
        ],
    )
    async def test_encodings_that_cannot_be_bounded_or_read(
        self, site: Site, encoding: str, reason: str
    ) -> None:
        site.pages["/"] = reply(b"not compressed", Content_Encoding=encoding)
        assert await refusal(site, "http://acme.com/") == reason

    async def test_a_slow_drip_is_stopped(self, site: Site) -> None:
        site.pages["/"] = drip
        limits = Limits(timeout_s=0.2)
        assert await refusal(site, "http://acme.com/", limits=limits) == "timeout"

    async def test_redirects_share_one_time_limit(self, site: Site) -> None:
        async def slow(head: str, writer: asyncio.StreamWriter) -> None:
            await asyncio.sleep(0.15)
            writer.write(redirect("/"))

        site.pages["/"] = slow
        limits = Limits(timeout_s=0.4)
        assert await refusal(site, "http://acme.com/", limits=limits) == "timeout"
        assert len(site.requests) == 3

    async def test_a_slow_lookup_counts(self, site: Site) -> None:
        async def slow(host: str, port: int) -> list[str]:
            await asyncio.sleep(5)
            return [PUBLIC]

        fetch = PageFetcher(resolve=slow, backend=Dialler(site), limits=Limits(timeout_s=0.05))
        with pytest.raises(PageFetchError, match="timeout"):
            await fetch.get("http://slow.acme.com/")

    async def test_content_length_longer_than_the_body(self, site: Site) -> None:
        site.pages["/"] = reply(b"short", length=500)
        assert await refusal(site, "http://acme.com/") == "bad_response"

    async def test_content_length_shorter_than_the_body(self, site: Site) -> None:
        site.pages["/"] = reply(b"12345678", length=4)
        assert (await fetcher(site).get("http://acme.com/")).text == "1234"

    async def test_content_length_that_is_not_a_number(self, site: Site) -> None:
        site.pages["/"] = reply().replace(b"Content-Length: 9", b"Content-Length: many")
        assert await refusal(site, "http://acme.com/") == "bad_response"

    async def test_size_is_counted_not_taken_from_the_header(self, site: Site) -> None:
        site.pages["/"] = reply(b"x" * (6 * MB)).replace(b"Content-Length", b"X-Length")
        assert await refusal(site, "http://acme.com/") == "too_large"

    @pytest.mark.parametrize(
        ("kind", "allowed"),
        [
            ("text/html", True),
            ("TEXT/HTML ; charset=utf-8", True),
            ("text/plain", True),
            ("application/xhtml+xml", True),
            ("application/xml", True),
            ("application/rss+xml", True),
            ("application/json", True),
            ("application/ld+json", True),
            ("application/pdf", False),
            ("application/octet-stream", False),
            ("image/svg+xml", False),
            ("video/mp4", False),
            ("", False),
        ],
    )
    async def test_content_types(self, site: Site, kind: str, allowed: bool) -> None:
        site.pages["/"] = reply(Content_Type=kind)
        if allowed:
            assert (await fetcher(site).get("http://acme.com/")).status == 200
        else:
            assert await refusal(site, "http://acme.com/") == "unsupported_type"


class TestPacing:
    async def test_one_host_gets_one_request_at_a_time_two_seconds_apart(self, site: Site) -> None:
        time = FakeTime()
        fetch = fetcher(site, time)
        await asyncio.gather(*[fetch.get(f"http://acme.com/{n}") for n in range(3)])
        assert time.sleeps == [2.0, 2.0]
        assert site.most_active == 1

    async def test_time_already_passed_counts(self, site: Site) -> None:
        time = FakeTime()
        fetch = fetcher(site, time)
        await fetch.get("http://acme.com/")
        time.now += 1.5
        await fetch.get("http://ACME.com/")
        assert time.sleeps == [0.5]

    async def test_other_hosts_do_not_wait(self, site: Site) -> None:
        both = asyncio.Event()

        async def together(head: str, writer: asyncio.StreamWriter) -> None:
            if site.active == 2:
                both.set()
            await asyncio.wait_for(both.wait(), 2)
            writer.write(reply())

        site.pages["/"] = together
        time = FakeTime()
        fetch = fetcher(site, time)
        await asyncio.gather(fetch.get("http://a.com/"), fetch.get("http://b.com/"))
        assert time.sleeps == []

    async def test_a_failed_request_is_followed_by_the_same_wait(self, site: Site) -> None:
        time = FakeTime()
        fetch = fetcher(site, time)
        site.pages["/"] = reply(Content_Type="image/png")
        with pytest.raises(PageFetchError):
            await fetch.get("http://acme.com/")
        await fetch.get("http://acme.com/ok")
        assert time.sleeps == [2.0]

    def test_fetchers_share_one_pacer_that_outlives_an_event_loop(self) -> None:
        assert PageFetcher()._pacer is PageFetcher()._pacer
        pacer = HostPacer(interval_s=0)

        async def turns() -> None:
            async def one() -> None:
                async with pacer.turn("acme.com"):
                    await asyncio.sleep(0)

            await asyncio.gather(one(), one(), one())

        asyncio.run(turns())
        asyncio.run(turns())


JOB = (
    '<script type="application/ld+json">{"@type":"JobPosting","title":"Machine Learning Engineer",'
    '"jobLocation":{"address":{"addressLocality":"London","addressCountry":"GB"}},'
    '"description":"' + "Build models. " * 30 + '"}</script>'
).encode()


class TestCallers:
    @pytest.fixture(autouse=True)
    def use_the_loopback_site(self, site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(additional_agents, "PageFetcher", lambda: fetcher(site))

    async def test_the_careers_crawler_reads_pages_and_reports_each_request(
        self, site: Site
    ) -> None:
        site.pages["/careers"] = reply(JOB)
        site.pages["/blocked"] = reply(b"no", "403 Forbidden")
        site.dns["inside.com"] = [["10.0.0.1"]]
        watchlist = [
            {"company": "Acme", "careers_url": "http://acme.com/careers"},
            {"company": "Shut", "careers_url": "http://shut.com/blocked"},
            {"company": "Inside", "careers_url": "http://inside.com/"},
        ]
        agent = additional_agents.CareerPagesDeepCrawlerAgent()
        with collect_fetches() as log:
            result = await agent.execute({"watchlist": watchlist, "strategy_log": {}}, {})
        assert [job.company for job in result["jobs"]] == ["Acme"]
        assert result["jobs"][0].url == "http://acme.com/careers"
        assert sorted(log) == [
            ("blocked", "Shut HTTP 403"),
            ("failed", "Inside address_refused"),
            ("ok", ""),
        ]

    async def test_the_funding_agent_probes_paths_until_one_has_jobs(self, site: Site) -> None:
        missing = reply(b"no", "404 Not Found")
        site.pages |= {"/careers": missing, "/jobs": reply(JOB)}
        company = {"company": "Acme", "website": "http://acme.com"}
        agent = funding_news_agent.FundingNewsDeepDiscoveryAgent()
        jobs = await agent._probe_careers(fetcher(site), company)
        assert [job.source for job in jobs] == ["funding_news"]
        assert company["careers_url"] == "http://acme.com/jobs"
        assert [r.split(" ")[1] for r in site.requests] == ["/careers", "/jobs"]

    def test_the_reason_is_reported_without_the_url(self) -> None:
        with collect_fetches() as log:
            record_error(PageFetchError("timeout", "acme.com"), "Acme")
        assert log == [("failed", "Acme timeout")]
