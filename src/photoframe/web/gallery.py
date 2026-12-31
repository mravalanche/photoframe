"""Server paged Photos view, retaining the browser URL through HTMX edits."""

from collections.abc import Callable
from datetime import date
from urllib.parse import parse_qs, urlencode
from zoneinfo import ZoneInfo

from fastapi import Request

from ..models import AppSettings, Photo

PAGE_SIZE = 36


def capture_date(photo: Photo) -> date | None:
    if photo.metadata and photo.metadata.photo_date:
        return photo.metadata.photo_date
    return photo.taken_at.date() if photo.taken_at else None


def gallery_context(
    request: Request,
    settings: AppSettings,
    photos: list[Photo],
    eligible: list[Photo],
    unsupported: Callable[[str], bool],
) -> dict:
    frame = settings.frame
    query = parse_qs(request.headers.get("hx-current-url", "").partition("?")[2].split("#")[0])

    def param(name: str) -> str:
        return request.query_params.get(name, query.get(name, [""])[0])

    selected = param("album")
    raw_page = param("page")
    page = int(raw_page) if raw_page.isascii() and raw_page.isdecimal() and len(raw_page) < 7 else 1
    items = [photo for photo in photos if not selected or selected in photo.album_ids]
    # Keep hidden records in their original page slot, even after a visibility edit.
    items.sort(key=lambda p: (capture_date(p) or date.max, p.id))
    total = len(items)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(page, pages))
    items = items[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]

    def link(number: int) -> str:
        return "/photos?" + urlencode({"album": selected, "page": number})

    groups: dict[str, list[Photo]] = {}
    eligible_ids = {photo.id for photo in eligible}
    for photo in items:
        if photo.id in eligible_ids:
            captured = capture_date(photo)
            label = captured.strftime("%B %Y") if captured else "Unknown date"
            groups.setdefault(label, []).append(photo)
    zone = ZoneInfo(settings.device.timezone)
    by_id = {p.id: p for p in eligible}
    recent = param("recent") == "1" or request.url.path == "/photo/replay"
    return {
        "album_filter": selected,
        "album_options": [("", "All albums"), *((a.id, a.name or a.id) for a in frame.albums)],
        "page": page,
        "pages": pages,
        "filtered_total": total,
        "previous_page": link(page - 1) if page > 1 else None,
        "next_page": link(page + 1) if page < pages else None,
        "groups": groups,
        "recent": recent,
        "history_rows": [
            (event, by_id[event.photo_id], event.displayed_at.astimezone(zone))
            for event in settings.refresh_status.history
            if event.photo_id in by_id and settings.verification.ok
        ]
        if recent
        else [],
        "page_hidden": [photo for photo in items if not frame.allows(photo)],
        "layout_rows": [
            {
                "photo": photo,
                "framing": frame.preference(photo.id),
                "custom": frame.has_custom_framing(photo.id),
                "native": photo.matches(frame.orientation),
                "unavailable": unsupported(photo.id),
            }
            for photo in items
        ],
    }
