import re
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from threading import BoundedSemaphore
from time import monotonic
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from ..models import Album, Photo, PhotoMetadata
from .base import AccessDenied, AlbumUnavailable, ProviderError


def _api_root(server_url: str) -> str:
    parts = urlsplit(server_url.strip().rstrip("/"))
    path = parts.path.rstrip("/")
    if not path.endswith("/api"):
        path += "/api"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _calendar_value(value: object) -> date | datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return _timestamp(value)


def _time_zone(value: object) -> tuple[tzinfo | None, str | None]:
    if not isinstance(value, str) or len(value) > 80:
        return None, None
    if match := re.fullmatch(r"UTC([+-])([0-9]{1,2})(?::([0-9]{2}))?", value):
        sign, hours, minutes = match.groups()
        hour, minute = int(hours), int(minutes or 0)
        if hour < 24 and minute < 60:
            offset = timedelta(hours=hour, minutes=minute)
            zone = timezone(-offset if sign == "-" else offset)
            return zone, zone.tzname(None)
        return None, None
    try:
        return ZoneInfo(value), value
    except (ValueError, ZoneInfoNotFoundError):
        return None, None


def _capture_details(
    local_value: object, exif: dict[str, Any]
) -> tuple[date | None, time | None, str | None]:
    local_date = _calendar_value(local_value)
    zone, label = _time_zone(exif.get("timeZone"))
    if isinstance(local_date, datetime):
        # Immich represents the photographer's wall time, often with a synthetic Z.
        return local_date.date(), local_date.time(), label
    if local_date is not None:
        return local_date, None, None

    original = _calendar_value(exif.get("dateTimeOriginal"))
    if not isinstance(original, datetime):
        return original, None, None
    if zone:
        try:
            captured = original.astimezone(zone) if original.tzinfo else original
        except OverflowError:
            return None, None, None
        return captured.date(), captured.time(), label
    if original.tzinfo is not None:
        return original.date(), original.time(), original.tzname()
    return original.date(), None, None


def _labels(exif: dict[str, Any], *keys: str) -> list[str]:
    labels: list[str] = []
    seen: set[str] = set()
    for key in keys:
        value = exif.get(key)
        if isinstance(value, str):
            label = " ".join(value[:120].replace("\0", "").split())
            folded = label.casefold()
            if label and folded not in seen:
                labels.append(label)
                seen.add(folded)
    return labels


def _photo_metadata(local_value: object, exif: dict[str, Any]) -> PhotoMetadata | None:
    photo_date, photo_time, timezone_label = _capture_details(local_value, exif)
    camera = _labels(exif, "make", "model")
    if len(camera) == 2 and camera[1].casefold().startswith(camera[0].casefold() + " "):
        camera = camera[1:]
    latitude, longitude = exif.get("latitude"), exif.get("longitude")
    if latitude == 0 and longitude == 0:  # Immich uses this pair for missing GPS.
        latitude = longitude = None
    metadata = PhotoMetadata(
        photo_date=photo_date,
        photo_time=photo_time,
        timezone_label=timezone_label,
        camera=" ".join(camera) or None,
        place=", ".join(_labels(exif, "city", "state", "country")) or None,
        latitude=latitude,
        longitude=longitude,
    )
    if metadata.photo_date or metadata.camera or metadata.place or metadata.latitude is not None:
        return metadata
    return None


class ImmichProvider:
    """Compatibility adapter for Immich's evolving, server-generated OpenAPI contract."""

    def __init__(self, server_url: str, api_key: str, client: httpx.Client | None = None):
        self.base_url = _api_root(server_url)
        self.client = client
        self._api_key = api_key

    MAX_RESPONSE_BYTES = 32 * 1024 * 1024
    MAX_ALBUM_PHOTOS = 20_000
    _request_slots = BoundedSemaphore(2)

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if not self._request_slots.acquire(timeout=15):
            raise ProviderError("The photo source is busy; try again shortly")
        try:
            return self._bounded_request(method, path, **kwargs)
        finally:
            self._request_slots.release()

    def _bounded_request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        client = self.client or httpx.Client(
            base_url=self.base_url + "/",
            headers={"x-api-key": self._api_key, "accept": "application/json"},
            timeout=15,
            follow_redirects=False,
        )
        try:
            started = monotonic()
            with client.stream(method, path.lstrip("/"), **kwargs) as response:
                response.raise_for_status()
                content = bytearray()
                for chunk in response.iter_bytes(chunk_size=64 * 1024):
                    if len(content) + len(chunk) > self.MAX_RESPONSE_BYTES:
                        raise ProviderError(
                            "Immich response exceeds the frame's safe download limit"
                        )
                    if monotonic() - started > 60:
                        raise ProviderError("Immich download took too long; try again")
                    content.extend(chunk)
                return httpx.Response(
                    response.status_code,
                    headers={
                        key: value
                        for key, value in response.headers.items()
                        if key.lower() not in {"content-encoding", "content-length"}
                    },
                    content=bytes(content),
                    request=response.request,
                )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (403, 404) and path.startswith("/albums/"):
                raise AlbumUnavailable("Album unavailable. Check the selected albums.") from exc
            if exc.response.status_code == 401 or (
                exc.response.status_code == 403 and path == "/albums"
            ):
                raise AccessDenied(
                    f"Immich returned {exc.response.status_code}. Check album access and the API key."
                ) from exc
            raise ProviderError(f"Immich returned {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Could not reach Immich: {exc}") from exc
        finally:
            if self.client is None:
                client.close()

    def validate_connection(self) -> str:
        albums = self.list_albums()
        return f"Connected to Immich; {len(albums)} album(s) visible"

    def list_albums(self) -> list[Album]:
        try:
            return self._list_albums()
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ProviderError("Invalid Immich album response") from exc

    def _list_albums(self) -> list[Album]:
        payload = self._request("GET", "/albums").json()
        if not isinstance(payload, list):
            raise ProviderError(
                "Immich album response was not a list; check server API compatibility"
            )
        return [
            Album(
                id=str(item["id"]),
                name=item.get("albumName") or item.get("name") or "Untitled album",
                asset_count=int(item.get("assetCount") or len(item.get("assets") or [])),
                thumbnail_asset_id=item.get("albumThumbnailAssetId"),
            )
            for item in payload
            if item.get("id")
        ]

    def list_photos(self, album_id: str) -> list[Photo]:
        try:
            return self._list_photos(album_id)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ProviderError("Invalid Immich photo response") from exc

    def _list_photos(self, album_id: str) -> list[Photo]:
        album = self._request("GET", f"/albums/{album_id}").json()
        assets = album.get("assets") if isinstance(album, dict) else None
        if assets is None:
            assets = self._search_album(album_id)
        if not isinstance(assets, list):
            raise ProviderError(
                "Immich assets response was not a list; check server API compatibility"
            )
        if len(assets) > self.MAX_ALBUM_PHOTOS:
            raise ProviderError("This album exceeds the frame's safe photo limit")
        if any(not isinstance(item, dict) or not item.get("id") for item in assets):
            raise ProviderError("Incomplete Immich album response")
        photos = [self._photo(item) for item in assets if item.get("type", "IMAGE") == "IMAGE"]
        earliest = datetime.min.replace(tzinfo=UTC)
        return sorted(photos, key=lambda p: ((p.taken_at or earliest).isoformat(), p.id))

    def _search_album(self, album_id: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        page = 1
        while True:
            payload = self._request(
                "POST",
                "/search/metadata",
                json={
                    "albumIds": [album_id],
                    "type": "IMAGE",
                    "page": page,
                    "size": 1000,
                    "withExif": True,
                },
            ).json()
            section = payload.get("assets", payload) if isinstance(payload, dict) else payload
            items = section.get("items") if isinstance(section, dict) else section
            if not isinstance(items, list):
                raise ProviderError("Immich metadata search shape is unsupported")
            found.extend(items)
            if len(found) > self.MAX_ALBUM_PHOTOS:
                raise ProviderError("This album exceeds the frame's safe photo limit")
            next_page = section.get("nextPage") if isinstance(section, dict) else None
            if not next_page:
                break
            if not items:
                raise ProviderError("Immich metadata search returned an incomplete page")
            following_page = int(next_page)
            if following_page <= page:
                raise ProviderError("Immich metadata search repeated a page")
            page = following_page
        return found

    @staticmethod
    def _photo(item: dict[str, Any]) -> Photo:
        raw_exif = item.get("exifInfo")
        exif = raw_exif if isinstance(raw_exif, dict) else {}
        local_date = item.get("localDateTime")
        raw_date = local_date or item.get("fileCreatedAt") or item.get("createdAt")
        return Photo(
            id=str(item["id"]),
            filename=item.get("originalFileName") or item.get("filename") or str(item["id"]),
            width=exif.get("exifImageWidth") or item.get("width"),
            height=exif.get("exifImageHeight") or item.get("height"),
            taken_at=_timestamp(raw_date),
            metadata=_photo_metadata(local_date, exif),
        )

    def thumbnail(self, photo_id: str) -> tuple[bytes, str]:
        response = self._request(
            "GET", f"/assets/{photo_id}/thumbnail", params={"size": "thumbnail"}
        )
        return response.content, response.headers.get("content-type", "image/jpeg")

    def render_preview(self, photo_id: str) -> tuple[bytes, str]:
        response = self._request("GET", f"/assets/{photo_id}/thumbnail", params={"size": "preview"})
        return response.content, response.headers.get("content-type", "image/jpeg")

    def original(self, photo_id: str) -> tuple[bytes, str]:
        """Return the full-resolution image used for an e-ink refresh."""
        response = self._request("GET", f"/assets/{photo_id}/original")
        return response.content, response.headers.get("content-type", "image/jpeg")
