"""Small metadata-free renditions of completed output. Originals remain evictable."""

from io import BytesIO
from pathlib import Path

from PIL import Image

from ..models import DisplayEvent
from ..persistence import atomic_write


class HistoryImages:
    def __init__(self, directory: Path):
        self.directory = directory / "display-history"

    def path(self, event: DisplayEvent) -> Path:
        return self.directory / f"{event.id}.jpg"

    def save(self, event: DisplayEvent, preview: Image.Image) -> None:
        preview.thumbnail((192, 192), Image.Resampling.LANCZOS)
        preview.info.clear()
        buffer = BytesIO()
        preview.save(buffer, "JPEG", quality=82)
        atomic_write(self.path(event), buffer.getvalue(), mode=0o600)

    def prune(self, history: list[DisplayEvent] | None = None) -> None:
        keep = {self.path(event) for event in history or []}
        for path in self.directory.glob("*.jpg"):
            if path not in keep:
                path.unlink(missing_ok=True)
