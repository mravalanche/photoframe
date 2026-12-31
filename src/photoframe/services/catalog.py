"""Immutable catalogue generations. settings.toml is the atomic commit point."""

from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ..cache import DECODABILITY_VERSION
from ..models import AppSettings, Photo
from ..persistence import atomic_write


class Catalog(BaseModel):
    version: Literal[1] = 1
    pipeline: str = DECODABILITY_VERSION
    scope: str
    album_ids: list[str]
    photos: list[Photo] = Field(max_length=20_000)
    supported: dict[str, bool]


class CatalogStore:
    def __init__(self, directory: Path):
        self.directory = directory

    def stage(self, settings: AppSettings, photos: list[Photo], verdicts: dict[str, bool]) -> str:
        frame = settings.frame
        # Scope and asset ID are also the cache reference. Never persist provider
        # URLs, credentials or a searchable location archive with the catalogue.
        catalog = Catalog(
            scope=frame.photo_scope,
            album_ids=frame.album_ids,
            photos=photos,
            supported={photo.id: verdicts[photo.id] for photo in photos if photo.id in verdicts},
        )
        payload = catalog.model_dump_json(
            exclude_none=True,
            exclude={"photos": {"__all__": {"metadata": {"latitude", "longitude", "place"}}}},
        ).encode()
        digest = sha256(payload).hexdigest()
        atomic_write(self.directory / f"catalog-{digest}.json", payload, mode=0o600)
        return digest

    def read(self, settings: AppSettings) -> Catalog:
        digest = settings.refresh_status.catalog_digest
        data = (self.directory / f"catalog-{digest}.json").read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError("Damaged catalogue")
        catalog = Catalog.model_validate_json(data)
        ids = set(catalog.album_ids)
        if (
            catalog.scope != settings.frame.photo_scope
            or catalog.album_ids != settings.frame.album_ids
            or catalog.pipeline != DECODABILITY_VERSION
            or len({photo.id for photo in catalog.photos}) != len(catalog.photos)
            or any(
                not photo.album_ids or not ids.issuperset(photo.album_ids)
                for photo in catalog.photos
            )
        ):
            raise ValueError("Incompatible catalogue")
        return catalog

    def prune(self, keep: str | None = None) -> None:
        for path in self.directory.glob("catalog-*.json"):
            if path.name != f"catalog-{keep}.json":
                path.unlink(missing_ok=True)
