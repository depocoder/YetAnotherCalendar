"""Resolve the Russian WebVTT track only when a student requests it."""
import asyncio
import hmac
import json
import re
from urllib.parse import urljoin

import httpx

from yet_another_calendar.settings import settings

_ORIGIN = "https://kinescope.io"
_SHORT = r"[a-zA-Z0-9_-]{22}"
_UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
_VIDEO = re.compile(rf"https://kinescope\.io/(?:embed/)?({_SHORT}|{_UUID})/?(?:[?#][^\s]*)?")
_TRACK = re.compile(rf"https://kinescope\.io/({_SHORT})/subtitles/[\w-]+/[\w-]+\.vtt(?:\?[^\s#]*)?", re.ASCII)
_CONFIG = re.compile(r"\bvar\s+playerOptions\s*=\s*")
_CUE = re.compile(r"(?m)^(?:\d+:)?\d\d:\d\d\.\d{3}[ \t]+-->[ \t]+(?:\d+:)?\d\d:\d\d\.\d{3}")
_MAX_BYTES = 2 * 1024 * 1024


class InvalidTrackError(Exception):
    """The player or its advertised file could not be verified."""


def _signature(video: str) -> str:
    # Scope access to video IDs actually returned by Netology. Stable across cache reads.
    return hmac.digest(settings.tutor_secret_key.encode(), f"kinescope-vtt:{video}".encode(), "sha256").hex()


def subtitle_url(url: str | None) -> str | None:
    match = _VIDEO.fullmatch(url or "")
    if not match:
        return None
    video = match[1]
    return f"/api/netology/subtitles/{video}.vtt?key={_signature(video)}"


def valid_request(video: str, key: str) -> bool:
    return bool(
        re.fullmatch(rf"{_SHORT}|{_UUID}", video) and key.isascii()
        and hmac.compare_digest(_signature(video), key),
    )


def _russian_track(html: str, video: str) -> str | None:
    match = _CONFIG.search(html)
    if not match:
        raise InvalidTrackError
    # Decode just the JSON value. Never run player JavaScript or follow a supplied URL.
    config, _ = json.JSONDecoder().raw_decode(html, match.end())
    items = config.get("playlist") if isinstance(config, dict) else None
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise InvalidTrackError
    item = items[0]
    tracks = item.get("vtt") or []
    if not isinstance(tracks, list):
        raise InvalidTrackError
    russian = [track for track in tracks if isinstance(track, dict)
               and re.match(r"^ru(?:-|$)", str(track.get("srcLang")), re.I)]
    if not russian:
        return None
    preferred = [t for t in russian if not re.search("автомат|auto", str(t.get("label")), re.I)]
    choices = preferred or russian
    if len(choices) > 1:
        choices = [t for t in choices if t.get("default") is True]
    if len(choices) != 1 or not isinstance(choices[0].get("src"), str):
        raise InvalidTrackError
    url = urljoin(_ORIGIN, choices[0]["src"])
    path = _TRACK.fullmatch(url)
    # The UUID form resolves to a short path. In that case the playlist verifies the UUID.
    if not path:
        raise InvalidTrackError
    expected = path[1] if re.fullmatch(_SHORT, video) else item.get("id")
    if video != expected:
        raise InvalidTrackError
    return url


async def _read(client: httpx.AsyncClient, url: str) -> bytes:
    async with client.stream("GET", url) as response:
        response.raise_for_status()
        data = bytearray()
        async for part in response.aiter_bytes(chunk_size=65536):
            if len(data) + len(part) > _MAX_BYTES:
                raise InvalidTrackError
            data.extend(part)
    return bytes(data)


async def fetch_subtitles(video: str) -> bytes | None:
    """Public player requests never receive calendar credentials or Netology cookies."""
    try:
        async with asyncio.timeout(15), httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            page = await _read(client, f"{_ORIGIN}/embed/{video}")
            track = _russian_track(page.decode("utf-8"), video)
            if track is None:
                return None
            raw = await _read(client, track)
            text = raw.decode("utf-8-sig")
            if not re.match(r"WEBVTT(?:\s|$)", text) or not _CUE.search(text):
                raise InvalidTrackError
            return raw
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
        raise InvalidTrackError from None
