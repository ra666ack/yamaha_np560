"""Artwork lookup and secure image fetching."""

from __future__ import annotations

import asyncio
import datetime as dt
import ssl
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from custom_components.yamaha_np560 import artwork as A

PNG = A.DEFAULT_IMAGE.read_bytes()


def _make_cert(directory: Path) -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = directory / "c.pem", directory / "k.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return str(cert_file), str(key_file)


@pytest.fixture
async def server(tmp_path: Path, socket_enabled):
    """A local HTTPS server with misbehaving endpoints."""
    app = web.Application()

    def route(path: str, handler: Any) -> None:
        app.router.add_get(path, handler)

    route("/img", lambda r: web.Response(body=PNG, content_type="image/png"))
    route("/html", lambda r: web.Response(text="<html>", content_type="text/html"))
    route("/svg", lambda r: web.Response(text="<svg/>", content_type="image/svg+xml"))
    route("/big", lambda r: web.Response(body=b"0" * (A.MAX_IMAGE_BYTES + 10), content_type="image/png"))
    route("/redir", lambda r: web.HTTPFound("/img"))
    route("/loop", lambda r: web.HTTPFound("/loop"))
    route("/noloc", lambda r: web.Response(status=302))
    route("/missing", lambda r: web.Response(status=404))
    route("/json", lambda r: web.json_response({"ok": True}))
    route("/short", lambda r: _short(r))

    async def _short(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "image/png", "Content-Length": "500"})
        await resp.prepare(request)
        await resp.write(b"x" * 10)
        request.transport.close()
        return resp

    cert, key = _make_cert(tmp_path)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=ctx)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False))
    yield session, f"https://127.0.0.1:{port}"
    await session.close()
    await runner.cleanup()


@pytest.fixture
def net_resolver(server) -> A.ArtworkResolver:
    return A.ArtworkResolver(server[0], "192.168.1.50", allow_private=True)


@pytest.fixture
def resolver() -> A.ArtworkResolver:
    """No network: tests patch the fetching layer."""
    return A.ArtworkResolver(MagicMock(), "192.168.1.50", allow_private=True)


async def test_fetch_image_ok_and_redirect(net_resolver, server) -> None:
    base = server[1]
    assert await net_resolver.async_fetch_image(f"{base}/img") == (PNG, "image/png")
    assert await net_resolver.async_fetch_image(f"{base}/redir") == (PNG, "image/png")
    assert await net_resolver.async_fetch_image(f"{base.replace('https', 'http')}/img") == (PNG, "image/png")


@pytest.mark.parametrize("path", ["html", "svg", "big", "loop", "noloc", "missing", "short"])
async def test_fetch_image_rejected(net_resolver, server, path) -> None:
    assert await net_resolver.async_fetch_image(f"{server[1]}/{path}") is None


async def test_fetch_image_unsafe_urls(net_resolver, server) -> None:
    base = server[1]
    assert await net_resolver.async_fetch_image(base.replace("https://", "https://user:pw@") + "/img") is None
    assert await net_resolver.async_fetch_image("ftp://example.com/x.png") is None
    assert await net_resolver.async_fetch_image("https:///x.png") is None
    strict = A.ArtworkResolver(server[0], "192.168.1.50")
    assert await strict.async_fetch_image(f"{base}/img") is None  # port + private address


async def test_public_check(server) -> None:
    strict = A.ArtworkResolver(server[0], "h")
    answers = {
        "127.0.0.1": [(0, 0, 0, "", ("127.0.0.1", 0))],
        "example.com": [(0, 0, 0, "", ("93.184.216.34", 0))],
    }

    async def fake_getaddrinfo(host: str, *args: Any, **kwargs: Any) -> Any:
        if host not in answers:
            raise OSError("no such host")
        return answers[host]

    with patch.object(asyncio.get_running_loop(), "getaddrinfo", fake_getaddrinfo):
        with pytest.raises(A.UnsafeURL):
            await strict._check_public("127.0.0.1")
        with pytest.raises(A.UnsafeURL):
            await strict._check_public("no-such-host.invalid")
        await strict._check_public("example.com")


async def test_lookup_host_allowlist(net_resolver, server) -> None:
    with pytest.raises(A.UnsafeURL):
        await net_resolver._json(f"{server[1]}/json")
    body, _ = await net_resolver._fetch(
        f"{server[1]}/json", allowed=None, limit=1000, kind="json"
    )
    assert b"ok" in body
    with pytest.raises(aiohttp.ClientError, match="too large"):
        await net_resolver._fetch(f"{server[1]}/json", allowed=None, limit=2, kind="json")


async def test_device_image(server) -> None:
    session, _ = server
    resolver = A.ArtworkResolver(session, "127.0.0.1", allow_private=True)
    # device pictures come over plain http from the player itself
    assert resolver._is_device_url("http://127.0.0.1/a.png")
    assert not resolver._is_device_url("https://other/a.png")
    assert resolver.device_icon_url() == "http://127.0.0.1:8080/BCO_device_lrg_icon.png"


async def test_device_image_download(aiohttp_server, socket_enabled) -> None:
    app = web.Application()
    app.router.add_get("/ok", lambda r: web.Response(body=PNG, content_type="image/png"))
    app.router.add_get("/text", lambda r: web.Response(text="hi", content_type="text/plain"))
    app.router.add_get("/empty", lambda r: web.Response(body=b"", content_type="image/png"))
    app.router.add_get("/gone", lambda r: web.Response(status=404))
    app.router.add_get(
        "/big", lambda r: web.Response(body=b"0" * (A.MAX_IMAGE_BYTES + 1), content_type="image/png")
    )
    srv = await aiohttp_server(app)
    async with aiohttp.ClientSession() as session:
        resolver = A.ArtworkResolver(session, "127.0.0.1")
        base = f"http://127.0.0.1:{srv.port}"
        assert await resolver.async_fetch_image(f"{base}/ok") == (PNG, "image/png")
        for path in ("text", "empty", "gone", "big"):
            assert await resolver.async_fetch_image(f"{base}/{path}") is None
        with patch.object(A, "_length_mismatch", return_value=True):
            assert await resolver.async_fetch_image(f"{base}/ok") is None


def test_length_mismatch() -> None:
    class R:
        def __init__(self, enc: str, length: int | None) -> None:
            self.headers = {"Content-Encoding": enc}
            self.content_length = length

    assert A._length_mismatch(R("gzip", 5), b"123456789") is False
    assert A._length_mismatch(R("identity", None), b"1") is False
    assert A._length_mismatch(R("identity", 3), b"12") is True
    assert A._length_mismatch(R("identity", 2), b"12") is False


def test_art_query() -> None:
    tuner = {"meta": {"station": "BBC"}}
    assert A.art_query("tuner", tuner) == ("logo", "BBC")
    assert A.art_query("tuner", {"meta": {}}) is None
    radio = {"meta": {"station": "Bayern 1", "track_artist": "Queen", "track_title": "X"}}
    assert A.art_query("netradio", radio) == ("radio", "Queen|X|Bayern 1")
    assert A.art_query("netradio", {"meta": {"station": "Bayern 1"}}) == ("logo", "Bayern 1")
    assert A.art_query("netradio", {"meta": {}}) is None
    cd = {"meta": {"album": "Disc", "artist": "Art"}, "track": 2, "total_tracks": 10}
    assert A.art_query("cd", cd) == ("disc", "Art|Disc|2|10")
    assert A.art_query("cd", {"meta": {}, "track": 1}) is None
    assert A.art_query("spotify", {"meta": {"artist": "A", "song": "S"}}) == ("cover", "A|S")
    assert A.art_query("spotify", {"meta": {"artist": "A"}}) is None
    assert A.art_query("other", {"meta": {}}) is None


def test_clean_and_sanitize() -> None:
    assert A._clean("Song (Live) [Remastered] feat. Someone") == "Song"
    assert A._sanitize("a\x00b\x07c" + "x" * 300, 10) == "abcxxxxxxx"
    assert A._sanitize(None) == ""
    assert A._host_allowed("API.MusicBrainz.org.", A.LOOKUP_HOSTS)
    assert not A._host_allowed("evilmusicbrainz.org", A.LOOKUP_HOSTS)


async def test_resolve_cover_and_cache(resolver) -> None:
    reply = {"results": [{}, {"artworkUrl100": "https://x/a/100x100bb.jpg"}]}
    with patch.object(resolver, "_json", AsyncMock(return_value=reply)) as j:
        url = await resolver.async_resolve(("cover", "Artist|Song"))
        assert url == "https://x/a/600x600bb.jpg"
        assert await resolver.async_resolve(("cover", "Artist|Song")) == url
        assert j.await_count == 1
    assert resolver.cached(("cover", "Artist|Song")) == url
    assert resolver.cached(("cover", "nope")) is None


async def test_resolve_cover_gives_duration_for_exact_match(resolver) -> None:
    reply = {
        "results": [
            {"artistName": "Other", "trackName": "Song", "trackTimeMillis": 111000},
            {
                "artistName": "ARTIST",
                "trackName": "Song (Remastered)",
                "trackTimeMillis": 215400,
                "artworkUrl100": "https://x/a/100x100bb.jpg",
            },
        ]
    }
    with patch.object(resolver, "_json", AsyncMock(return_value=reply)):
        await resolver.async_resolve(("cover", "Artist|Song"))
    assert resolver.durations[("cover", "Artist|Song")] == 215


async def test_resolve_no_duration_without_exact_match(resolver) -> None:
    for reply in (
        {"results": [{"artistName": "Artist", "trackName": "Other Song", "trackTimeMillis": 200000}]},
        {"results": [{"artistName": "Artist", "trackName": "Song", "trackTimeMillis": 1000}]},
        {"results": [{"artistName": "Artist", "trackName": "Song"}]},
    ):
        resolver.durations.clear()
        resolver._cache.clear()
        with patch.object(resolver, "_json", AsyncMock(return_value=reply)):
            await resolver.async_resolve(("cover", "Artist|Song"))
        assert resolver.durations == {}


async def test_resolve_no_results_is_cached_miss(resolver) -> None:
    with patch.object(resolver, "_json", AsyncMock(return_value={"results": [{}]})):
        assert await resolver.async_resolve(("cover", "A|B")) == ""
    assert resolver.cached(("cover", "A|B")) == ""


async def test_resolve_failure_not_cached(resolver) -> None:
    with patch.object(resolver, "_json", AsyncMock(side_effect=aiohttp.ClientError("x"))):
        assert await resolver.async_resolve(("cover", "A|B")) == ""
    assert resolver.cached(("cover", "A|B")) is None


async def test_resolve_radio_falls_back_to_logo(resolver) -> None:
    async def fake_json(url: str) -> Any:
        if "itunes" in url:
            return {"results": []}
        return [{"favicon": ""}, {"favicon": "http://logo/x.png"}]

    with patch.object(resolver, "_json", fake_json):
        assert await resolver.async_resolve(("radio", "Q|S|Bayern 1")) == "https://logo/x.png"
        assert await resolver.async_resolve(("logo", "Other")) == "https://logo/x.png"
        assert await resolver._radio_logo("  ") == ""
    with patch.object(resolver, "_json", AsyncMock(return_value=[{"favicon": "ftp://x"}])):
        assert await resolver._radio_logo("Name") == ""


async def test_radio_logo_second_host_and_all_fail(resolver) -> None:
    calls: list[str] = []

    async def flaky(url: str) -> Any:
        calls.append(url)
        if len(calls) == 1:
            raise aiohttp.ClientError("down")
        return [{"favicon": "https://logo/y.png"}]

    with patch.object(resolver, "_json", flaky):
        assert await resolver._radio_logo("Name") == "https://logo/y.png"
    with patch.object(resolver, "_json", AsyncMock(side_effect=aiohttp.ClientError("down"))):
        with pytest.raises(aiohttp.ClientError):
            await resolver._radio_logo("Name")


async def test_resolve_disc(resolver) -> None:
    mbid = "11111111-2222-3333-4444-555555555555"

    async def mb(url: str) -> Any:
        if "/release?" in url:
            return {"releases": [
                {"id": "bad id", "title": "x"},
                {"id": mbid, "title": "Discovery", "track-count": 14},
            ]}
        return {"media": [{"tracks": [
            {"title": "One More Time", "artist-credit": [{"name": "Daft Punk", "joinphrase": ""}]},
            {"title": "Aero\x00dynamic", "artist-credit": [{"name": "Daft", "joinphrase": " & "}, {"name": "Punk"}]},
        ]}]}

    query = ("disc", "Daft Punk|Discovery|2|14")
    with patch.object(resolver, "_musicbrainz_json", mb):
        url = await resolver.async_resolve(query)
    assert url == f"https://coverartarchive.org/release/{mbid}/front-500"
    assert resolver.info[query] == {"album": "Discovery", "title": "Aerodynamic", "artist": "Daft & Punk"}


async def test_disc_edge_cases(resolver) -> None:
    mbid = "11111111-2222-3333-4444-555555555555"
    assert await resolver._disc(("disc", "x"), "||1|") == ""
    with patch.object(resolver, "_musicbrainz_json", AsyncMock(return_value={"releases": []})):
        assert await resolver._disc(("disc", "x"), 'A"rt|Alb"um|1|') == ""
    with patch.object(
        resolver, "_musicbrainz_json",
        AsyncMock(return_value={"releases": [{"id": mbid, "title": "T"}]}),
    ) as mb:
        assert await resolver._disc(("disc", "y"), "|Album|x|") != ""  # track not numeric
        assert mb.await_count == 1
    assert resolver.info[("disc", "y")] == {"album": "T"}
    answers = [{"releases": [{"id": mbid, "title": "T"}]}, {"media": [{"tracks": []}]}]
    with patch.object(resolver, "_musicbrainz_json", AsyncMock(side_effect=answers)):
        await resolver._disc(("disc", "z"), "A|B|5|")  # track out of range
    assert resolver.info[("disc", "z")] == {"album": "T"}


async def test_musicbrainz_rate_limit(resolver) -> None:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    with (
        patch.object(resolver, "_json", AsyncMock(return_value={})),
        patch.object(A.asyncio, "sleep", fake_sleep),
    ):
        await resolver._musicbrainz_json("https://musicbrainz.org/x")
        await resolver._musicbrainz_json("https://musicbrainz.org/x")
    assert len(sleeps) == 1 and 0 < sleeps[0] <= A.MB_MIN_INTERVAL


async def test_cache_eviction(resolver, monkeypatch) -> None:
    monkeypatch.setattr(A, "CACHE_SIZE", 2)
    with patch.object(resolver, "_json", AsyncMock(return_value={"results": []})):
        for n in range(3):
            await resolver.async_resolve(("cover", f"a|{n}"))
    assert resolver.cached(("cover", "a|0")) is None
    assert resolver.cached(("cover", "a|2")) == ""


def test_images() -> None:
    assert A.default_image()[1] == "image/png"
    assert A.make_square(b"not an image") is None
    from io import BytesIO

    from PIL import Image

    def png(size: tuple[int, int], mode: str = "RGB") -> bytes:
        out = BytesIO()
        Image.new(mode, size, (200, 10, 10, 128) if mode == "RGBA" else (200, 10, 10)).save(out, "PNG")
        return out.getvalue()

    assert A.make_square(png((400, 400))) is None  # square and large enough
    wide = A.make_square(png((600, 200)))
    assert wide is not None
    assert Image.open(BytesIO(wide[0])).size == (600, 600)
    small = A.make_square(png((50, 50), "RGBA"))
    assert Image.open(BytesIO(small[0])).size == (300, 300)
