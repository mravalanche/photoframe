"""Run `uv run python scripts/measure_collection.py` on Linux or macOS.

The online worker exits before the offline runtime starts. Restart timing includes
settings, catalogue and availability checks, excluding Python imports, hardware
probing and network access. The OS filesystem cache may still be warm.
"""

import json
import platform
import resource
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO
from multiprocessing import get_context
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import UUID

import PIL
from PIL import Image

from photoframe.models import Album, AppSettings, Photo, PhotoOrder, ShuffleMode
from photoframe.services.configuration import ConfigurationService
from photoframe.services.runtime import Runtime
from photoframe.settings import SecretStore, SettingsRepository

ALBUMS = {"small": range(2000), "large": range(1000, 5000)}
UNIQUE = 5000
SIZE = (256, 192)
CACHE_LIMIT = 100 * 1024**2
PREFETCH = 30


class SyntheticProvider:
    def __init__(self) -> None:
        # Repeat one deterministic JPEG under distinct IDs without retaining
        # hundreds of megabytes of fixture data in the measured process.
        source = BytesIO()
        pixels = Random(42).randbytes(SIZE[0] * SIZE[1] * 3)
        with Image.frombytes("RGB", SIZE, pixels) as image:
            image.save(source, format="JPEG", quality=85)
        self.jpeg = source.getvalue()
        self.calls = 0

    def validate_connection(self) -> str:
        return "Synthetic library"

    def list_albums(self) -> list[Album]:
        return [Album(id=k, name=k, asset_count=len(v)) for k, v in ALBUMS.items()]

    def list_photos(self, album_id: str) -> list[Photo]:
        return [
            Photo(
                id=str(UUID(int=i + 1)),
                filename=f"photo-{i}.jpg",
                taken_at=datetime(2020, 1, 1, tzinfo=UTC) + timedelta(hours=i),
                width=SIZE[0],
                height=SIZE[1],
            )
            for i in ALBUMS[album_id]
        ]

    def original(self, photo_id: str) -> tuple[bytes, str]:
        self.calls += 1
        return self.jpeg, "image/jpeg"

    thumbnail = render_preview = original


def peak_rss_bytes() -> int:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss if sys.platform == "darwin" else rss * 1024


def prepare(directory: Path) -> dict[str, int | float]:
    provider = SyntheticProvider()
    source_bytes = len(provider.jpeg) * UNIQUE
    if source_bytes <= CACHE_LIMIT:
        raise RuntimeError("Fixture must exceed the cache budget")
    repo, secrets = SettingsRepository(directory), SecretStore(directory)
    settings = AppSettings()
    settings.refresh.cache_max_bytes = CACHE_LIMIT
    settings.refresh.cache_prefetch_count = PREFETCH
    settings.frame.photo_order = PhotoOrder.SHUFFLE
    settings.frame.shuffle_mode = ShuffleMode.ALBUM
    settings.frame.shuffle_seed = 42
    settings.verification.ok = True
    repo.save(settings)
    runtime = Runtime(repo, secrets, lambda _: provider)
    service = ConfigurationService(repo, secrets, runtime, directory)
    started = perf_counter()
    runtime.refresh_albums()
    service.select_album(list(ALBUMS))
    elapsed = perf_counter() - started
    peak = peak_rss_bytes()
    cache = runtime.cache_stats()
    if len(runtime.photos) != UNIQUE or cache.bytes > CACHE_LIMIT:
        raise RuntimeError("Unexpected collection size or cache budget exceeded")
    return {
        "source_bytes": source_bytes,
        "provider_image_requests": provider.calls,
        "preparation_seconds": elapsed,
        "preparation_peak_rss_bytes": peak,
        "cached_image_bytes": cache.bytes,
        "cached_images": cache.files,
    }


def restart(directory: Path) -> dict[str, int | float]:
    def disconnected(_kind: object) -> SyntheticProvider:
        raise RuntimeError("Offline restore attempted to contact the provider")

    started = perf_counter()
    repo = SettingsRepository(directory)
    runtime = Runtime(repo, SecretStore(directory), disconnected)
    if not runtime.restore_catalog():
        raise RuntimeError("Offline catalogue failed to load")
    available = runtime.offline_ids(repo.load().frame, runtime.photos)
    elapsed = perf_counter() - started
    if len(runtime.photos) != UNIQUE or not available:
        raise RuntimeError("Offline collection is incomplete or unusable")
    return {
        "offline_images": len(available),
        "restart_seconds": elapsed,
        "restart_peak_rss_bytes": peak_rss_bytes(),
    }


def main() -> None:
    with TemporaryDirectory(prefix="photoframe-measure-") as temporary:
        directory = Path(temporary)
        with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as pool:
            online = pool.submit(prepare, directory).result()
        offline = restart(directory)
        files = [directory, *directory.rglob("*")]
        report = {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "pillow": PIL.__version__,
            "album_sizes": {k: len(v) for k, v in ALBUMS.items()},
            "unique_assets": UNIQUE,
            "jpeg_dimensions": SIZE,
            "cache_max_bytes": CACHE_LIMIT,
            "cache_prefetch_count": PREFETCH,
            **online,
            **offline,
            "data_file_bytes": sum(p.stat().st_size for p in files if p.is_file()),
            "disk_allocated_bytes": sum(p.stat().st_blocks * 512 for p in files),
        }
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
