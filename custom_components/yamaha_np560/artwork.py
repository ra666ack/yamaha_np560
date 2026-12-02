"""Cover art and station logos from the Internet, with a bundled default picture."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any
from io import BytesIO
from urllib.parse import quote, urljoin, urlsplit

import aiohttp

_LOGGER = logging.getLogger(__name__)

DEFAULT_IMAGE = Path(__file__).parent / "default_cover.png"
DEVICE_ICON_PATH = ":8080/BCO_device_lrg_icon.png"
DEFAULT_KEY = "yamaha_np560:default"

MIN_TRACK_MS = 10_000  # a lookup result outside 10 s .. 3 h is not a song length
MAX_TRACK_MS = 3 * 3600 * 1000
ITUNES_URL = "https://itunes.apple.com/search?media=music&entity=song&limit=5&term={term}"
RADIO_BROWSER_HOSTS = ("de1.api.radio-browser.info", "nl1.api.radio-browser.info")
RADIO_BROWSER_PATH = (
    "/json/stations/byname/{name}?limit=5&hidebroken=true&order=clickcount&reverse=true"
)
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=6)
HEADERS = {"User-Agent": "HomeAssistant-yamaha_np560/0.1 (+https://github.com/ra666ack/yamaha_np560)"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
CACHE_SIZE = 256

_NOISE_RE = re.compile(r"[\(\[].*?[\)\]]|\b(feat|ft)\.?\b.*", re.IGNORECASE)


def _clean(term: str) -> str:
    return re.sub(r"\s+", " ", _NOISE_RE.sub("", term)).strip()


def art_query(kind: str, play: dict[str, Any]) -> tuple[str, str] | None:
    """What to look up: ('cover', 'artist|song') or ('logo', 'name').

    Net radio tries the track cover first and falls back to the station logo
    (kind 'radio', term 'artist|song|station').
    """
    meta = play.get("meta", {})
    station, artist, song = meta.get("station"), meta.get("artist"), meta.get("song")
    if kind == "tuner":
        return ("logo", station) if station else None
    if kind == "netradio":
        artist, song = meta.get("track_artist"), meta.get("track_title")
        if artist and song:
            return ("radio", f"{artist}|{song}|{station or ''}")
        return ("logo", station) if station else None
    if kind == "cd":
        album, track = meta.get("album"), play.get("track")
        if (album or artist) and track:
            return ("disc", f"{artist or ''}|{album or ''}|{track}|{play.get('total_tracks') or ''}")
        return None
    if kind in ("server", "spotify", "usb", "airplay") and artist and song:
        return ("cover", f"{artist}|{song}")
    return None


# Hosts the metadata lookups may talk to (exact name or any sub-domain).
LOOKUP_HOSTS = (
    "itunes.apple.com",
    "radio-browser.info",
    "musicbrainz.org",
    "coverartarchive.org",
    "archive.org",
)
MAX_JSON_BYTES = 1024 * 1024
MAX_REDIRECTS = 3
MB_MIN_INTERVAL = 1.1  # MusicBrainz asks for at most one request per second
MB_SEARCH = "https://musicbrainz.org/ws/2/release?fmt=json&limit=5&query={query}"
MB_RELEASE = "https://musicbrainz.org/ws/2/release/{mbid}?fmt=json&inc=recordings+artist-credits"
CAA_FRONT = "https://coverartarchive.org/release/{mbid}/front-500"
_MBID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


class UnsafeURL(aiohttp.ClientError):
    """The URL (or a redirect target) is not allowed to be fetched."""


def _sanitize(text: Any, limit: int = 200) -> str:
    """Text from the Internet: no control characters, bounded length."""
    return _CTRL_RE.sub("", str(text or "")).strip()[:limit]


def _length_mismatch(resp: aiohttp.ClientResponse, body: bytes) -> bool:
    """True if the body is shorter than announced. Compressed replies are skipped:
    Content-Length is the compressed size there, the body is already decompressed."""
    if resp.headers.get("Content-Encoding", "identity").lower() != "identity":
        return False
    return resp.content_length is not None and len(body) != resp.content_length


def _host_allowed(host: str, allowed: tuple[str, ...]) -> bool:
    host = host.lower().rstrip(".")
    return any(host == a or host.endswith("." + a) for a in allowed)


class ArtworkResolver:
    """Looks up artwork and track info on the Internet and caches the results.

    Everything fetched from the Internet goes through ``_fetch``: https only, no
    credentials, public IP addresses only (never the local network), redirects
    re-checked at every hop, strict size and time limits. Metadata lookups are
    additionally restricted to a fixed list of hosts.
    """

    def __init__(
        self, session: aiohttp.ClientSession, host: str, allow_private: bool = False
    ) -> None:
        self._session = session
        self.host = host
        self._allow_private = allow_private  # tests only
        self._cache: OrderedDict[tuple[str, str], str] = OrderedDict()
        self.info: dict[tuple[str, str], dict[str, str]] = {}
        # Track length in seconds, from an exact artist and title match
        self.durations: dict[tuple[str, str], int] = {}
        self._mb_lock = asyncio.Lock()
        self._mb_last = 0.0

    def cached(self, query: tuple[str, str]) -> str | None:
        """URL, '' for a known miss, None when never looked up."""
        if query in self._cache:
            self._cache.move_to_end(query)
            return self._cache[query]
        return None

    async def async_resolve(self, query: tuple[str, str]) -> str:
        if (hit := self.cached(query)) is not None:
            return hit
        kind, term = query
        try:
            if kind == "cover":
                url, seconds = await self._itunes_lookup(term)
                if seconds:
                    self.durations[query] = seconds
            elif kind == "radio":
                artist, song, station = term.split("|", 2)
                url = await self._itunes(f"{artist}|{song}") or await self._radio_logo(station)
            elif kind == "disc":
                url = await self._disc(query, term)
            else:
                url = await self._radio_logo(term)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError) as err:
            _LOGGER.debug("Artwork lookup %s failed: %s", query, err)
            return ""  # transient: not cached, retried on the next change
        self._cache[query] = url
        while len(self._cache) > CACHE_SIZE:
            old, _ = self._cache.popitem(last=False)
            self.info.pop(old, None)
            self.durations.pop(old, None)
        return url

    # ------------------------------------------------------------ fetching

    async def _check_public(self, host: str) -> None:
        if self._allow_private:
            return
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(
                host, None, type=socket.SOCK_STREAM
            )
        except OSError as err:
            raise UnsafeURL(f"cannot resolve {host}") from err
        for info in infos:
            if not ipaddress.ip_address(info[4][0]).is_global:
                raise UnsafeURL(f"{host} is not a public address")

    async def _fetch(
        self,
        url: str,
        *,
        allowed: tuple[str, ...] | None,
        limit: int,
        kind: str,
    ) -> tuple[bytes, str]:
        """GET ``url`` safely. ``kind`` is 'json' or 'image'. Raises ClientError."""
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(url)
            host = parts.hostname or ""
            if (
                parts.scheme != "https"
                or not host
                or parts.username
                or parts.password
                or (parts.port not in (None, 443) and not self._allow_private)
                or (allowed is not None and not _host_allowed(host, allowed))
            ):
                raise UnsafeURL(f"blocked URL: {parts.scheme}://{host}")
            await self._check_public(host)
            async with self._session.get(
                url, headers=HEADERS, timeout=REQUEST_TIMEOUT, allow_redirects=False
            ) as resp:
                if resp.status in (301, 302, 303, 307, 308):
                    location = resp.headers.get("Location")
                    if not location:
                        raise aiohttp.ClientError("redirect without Location")
                    url = urljoin(url, location)
                    continue
                if resp.status != 200:
                    raise aiohttp.ClientError(f"HTTP {resp.status}")
                ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if kind == "image" and not ctype.startswith("image/"):
                    raise aiohttp.ClientError(f"not an image: {ctype}")
                if kind == "image" and ctype == "image/svg+xml":
                    raise aiohttp.ClientError("SVG is not accepted")
                if resp.content_length is not None and resp.content_length > limit:
                    raise aiohttp.ClientError("response too large")
                chunks: list[bytes] = []
                size = 0
                # content.read(n) returns only what has arrived so far, so read it all.
                async for chunk in resp.content.iter_chunked(64 * 1024):
                    size += len(chunk)
                    if size > limit:
                        raise aiohttp.ClientError("response too large")
                    chunks.append(chunk)
                body = b"".join(chunks)
                if _length_mismatch(resp, body):
                    raise aiohttp.ClientError("truncated download")
                return body, ctype
        raise aiohttp.ClientError("too many redirects")

    async def _json(self, url: str) -> Any:
        body, _ = await self._fetch(url, allowed=LOOKUP_HOSTS, limit=MAX_JSON_BYTES, kind="json")
        return json.loads(body)

    async def _musicbrainz_json(self, url: str) -> Any:
        async with self._mb_lock:
            wait = self._mb_last + MB_MIN_INTERVAL - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                return await self._json(url)
            finally:
                self._mb_last = time.monotonic()

    # ------------------------------------------------------------- lookups

    async def _itunes(self, term: str) -> str:
        return (await self._itunes_lookup(term))[0]

    async def _itunes_lookup(self, term: str) -> tuple[str, int | None]:
        """Cover URL and, for an exact artist and title match, the track length (s)."""
        artist, _, song = term.partition("|")
        search = quote(f"{_clean(artist)} {_clean(song)}")
        data = await self._json(ITUNES_URL.format(term=search))
        results = data.get("results", [])
        url = ""
        for item in results:
            if art := item.get("artworkUrl100"):
                url = re.sub(r"/\d+x\d+bb", "/600x600bb", art)
                break
        want = (_clean(artist).casefold(), _clean(song).casefold())
        for item in results:
            got = (
                _clean(str(item.get("artistName", ""))).casefold(),
                _clean(str(item.get("trackName", ""))).casefold(),
            )
            millis = item.get("trackTimeMillis")
            if got == want and isinstance(millis, int) and MIN_TRACK_MS <= millis <= MAX_TRACK_MS:
                return url, round(millis / 1000)
        return url, None

    async def _radio_logo(self, name: str) -> str:
        name = _clean(name)
        if not name:
            return ""
        last: Exception | None = None
        for host in RADIO_BROWSER_HOSTS:
            try:
                data = await self._json(
                    f"https://{host}{RADIO_BROWSER_PATH.format(name=quote(name))}"
                )
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                last = err
                continue
            for station in data:
                favicon = (station.get("favicon") or "").strip()
                if favicon.startswith("http://"):
                    favicon = "https://" + favicon[len("http://") :]  # https only
                if favicon.startswith("https://"):
                    return favicon
            return ""
        raise aiohttp.ClientError(str(last))

    async def _disc(self, query: tuple[str, str], term: str) -> str:
        """CD: find the release on MusicBrainz, then take track title and cover from it."""
        artist, album, track, total = (term.split("|") + ["", "", "", ""])[:4]
        artist, album = _clean(artist).replace('"', ""), _clean(album).replace('"', "")
        if not album and not artist:
            return ""
        lucene = " AND ".join(
            part
            for part in (
                f'release:"{album}"' if album else "",
                f'artist:"{artist}"' if artist else "",
            )
            if part
        )
        found = await self._musicbrainz_json(MB_SEARCH.format(query=quote(lucene)))
        releases = [r for r in found.get("releases", []) if _MBID_RE.match(r.get("id", ""))]
        if not releases:
            return ""
        wanted = int(total) if total.isdigit() else None
        pick = next(
            (r for r in releases if wanted and r.get("track-count") == wanted), releases[0]
        )
        mbid = pick["id"]
        info: dict[str, str] = {"album": _sanitize(pick.get("title"))}
        if track.isdigit():
            release = await self._musicbrainz_json(MB_RELEASE.format(mbid=mbid))
            tracks = [t for m in release.get("media", []) for t in m.get("tracks", [])]
            if 1 <= int(track) <= len(tracks):
                entry = tracks[int(track) - 1]
                info["title"] = _sanitize(entry.get("title"))
                credit = "".join(
                    f"{c.get('name', '')}{c.get('joinphrase', '')}"
                    for c in entry.get("artist-credit", [])
                )
                info["artist"] = _sanitize(credit)
        self.info[query] = {k: v for k, v in info.items() if v}
        return CAA_FRONT.format(mbid=mbid)

    # -------------------------------------------------------------- images

    def _is_device_url(self, url: str) -> bool:
        return (urlsplit(url).hostname or "") == self.host.split(":")[0]

    async def async_fetch_image(self, url: str) -> tuple[bytes, str] | None:
        """Download an image; None if unreachable, unsafe or not an image."""
        try:
            if self._is_device_url(url):  # the player itself, plain http on the LAN
                async with self._session.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT) as resp:
                    ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip()
                    if resp.status != 200 or not ctype.startswith("image/"):
                        return None
                    body = await resp.read()
                    if not body or len(body) > MAX_IMAGE_BYTES:
                        return None
                    if _length_mismatch(resp, body):
                        return None
                    return body, ctype
            if url.startswith("http://"):
                url = "https://" + url[len("http://") :]  # Internet pictures: https only
            return await self._fetch(url, allowed=None, limit=MAX_IMAGE_BYTES, kind="image")
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            _LOGGER.debug("Image fetch %s failed: %s", url, err)
            return None

    def device_icon_url(self) -> str:
        return f"http://{self.host}{DEVICE_ICON_PATH}"


def default_image() -> tuple[bytes, str]:
    return DEFAULT_IMAGE.read_bytes(), "image/png"


MIN_SIDE = 300


def make_square(image: bytes) -> tuple[bytes, str] | None:
    """Fit any picture onto a square canvas so the media card cannot crop it.

    Wide station logos are letterboxed on a background taken from the picture's
    corners; square covers pass through unchanged. Returns None if undecodable.
    """
    try:
        from PIL import Image

        with Image.open(BytesIO(image)) as src:
            src.load()
            picture = src.convert("RGBA")
    except Exception:  # noqa: BLE001 - any decoder failure means "use the fallback"
        return None

    width, height = picture.size
    if width == height and width >= MIN_SIDE:
        return None  # already fine, serve the original bytes
    side = max(width, height, MIN_SIDE)
    scale = side / max(width, height) if max(width, height) < MIN_SIDE else 1
    if scale != 1:
        picture = picture.resize((round(width * scale), round(height * scale)))
        width, height = picture.size

    flat = Image.alpha_composite(Image.new("RGBA", picture.size, (255, 255, 255, 255)), picture)
    rgb = flat.convert("RGB")
    corners = [
        rgb.getpixel(p)
        for p in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1))
    ]
    background = (
        sum(int(c[0]) for c in corners if isinstance(c, tuple)) // 4,
        sum(int(c[1]) for c in corners if isinstance(c, tuple)) // 4,
        sum(int(c[2]) for c in corners if isinstance(c, tuple)) // 4,
    )
    canvas = Image.new("RGB", (side, side), background)
    canvas.paste(flat.convert("RGB"), ((side - width) // 2, (side - height) // 2))
    out = BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue(), "image/png"
