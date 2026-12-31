"""Resolve a complete selection before publishing any of its photos."""

from ..models import Album, AlbumLabel, Photo
from ..providers import PhotoProvider, ProviderError
from .album_load import AlbumLoad

# Albums may overlap completely, so a unique-photo limit alone cannot bound memory.
MAX_MEMBERSHIPS = 100_000


def selection(albums: list[Album], requested: str | list[str]) -> list[AlbumLabel]:
    ids = [requested] if isinstance(requested, str) else list(dict.fromkeys(requested))
    by_id = {album.id: album for album in albums}
    if not ids or any(key not in by_id for key in ids):
        raise ValueError("Choose an album from the loaded list")
    return [AlbumLabel(id=key, name=by_id[key].name) for key in ids]


def fetch_collection(
    provider: PhotoProvider, ids: list[str], load: AlbumLoad | None
) -> list[Photo]:
    by_id: dict[str, Photo] = {}
    memberships = 0
    for index, album_id in enumerate(ids, 1):
        if load:
            load.stage("loading", f"Loading album {index} of {len(ids)}")
        for photo in provider.list_photos(album_id):
            if photo.id not in by_id:
                if len(by_id) >= 20_000:
                    raise ProviderError("This collection exceeds the frame's safe photo limit")
                by_id[photo.id] = photo.model_copy(update={"album_ids": [album_id]})
            elif by_id[photo.id].album_ids[-1] != album_id:
                by_id[photo.id].album_ids.append(album_id)
            else:
                continue
            memberships += 1
            if memberships > MAX_MEMBERSHIPS:
                raise ProviderError("Too many album memberships. Choose fewer albums.")
    return list(by_id.values())
