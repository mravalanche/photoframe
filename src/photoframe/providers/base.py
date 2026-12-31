from typing import Protocol, runtime_checkable

from ..models import Album, Photo


class ProviderError(RuntimeError):
    pass


class AlbumUnavailable(ProviderError):
    """A particular album was deleted or unshared."""


class AccessDenied(ProviderError):
    """The provider explicitly denied access or confirmed a missing resource."""


@runtime_checkable
class PhotoProvider(Protocol):
    def validate_connection(self) -> str: ...
    def list_albums(self) -> list[Album]: ...
    def list_photos(self, album_id: str) -> list[Photo]: ...
    # Small rendition for album and photo rails in the web UI.
    def thumbnail(self, photo_id: str) -> tuple[bytes, str]: ...
    # Larger provider rendition used when an original cannot be decoded.
    def render_preview(self, photo_id: str) -> tuple[bytes, str]: ...
    def original(self, photo_id: str) -> tuple[bytes, str]: ...
