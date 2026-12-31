"""Typed parsing for Photoframe's HTML form inputs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..models import (
    CertificateMode,
    DisplayDriver,
    FrameSettings,
    NetworkAccess,
    NetworkSettings,
    Orientation,
    PhotoOrder,
    ScheduleMode,
    ShuffleMode,
    WebProtocol,
)


def _text(form: Mapping[str, object], key: str, default: str = "") -> str:
    return str(form.get(key, default)).strip()


def parse_rotation_seconds(form: Mapping[str, object], *, default: int | None = None) -> int:
    """Parse the human interval and legacy seconds without rounding durations."""
    if "interval_value" in form or "interval_unit" in form:
        units = {"seconds": 1, "minutes": 60, "hours": 3600, "days": 86400}
        unit = _text(form, "interval_unit")
        if unit not in units:
            raise ValueError("Choose seconds, minutes, hours or days for the interval")
        raw = _text(form, "interval_value")
        multiplier = units[unit]
    else:
        raw = _text(form, "rotation_seconds", str(default) if default is not None else "")
        multiplier = 1
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 7:
        raise ValueError("Enter a whole-number interval between 30 seconds and 30 days")
    seconds = int(raw) * multiplier
    if not 30 <= seconds <= 2_592_000:
        raise ValueError("Choose an interval between 30 seconds and 30 days")
    return seconds


@dataclass(frozen=True)
class ConnectionForm:
    server_url: str
    api_key: str

    @classmethod
    def parse(cls, form: Mapping[str, object]) -> ConnectionForm:
        return cls(_text(form, "server_url"), _text(form, "api_key"))


@dataclass(frozen=True)
class AlbumForm:
    album_id: str

    @classmethod
    def parse(cls, form: Mapping[str, object]) -> AlbumForm:
        return cls(_text(form, "album_id"))


@dataclass(frozen=True)
class PhotoForm:
    photo_id: str

    @classmethod
    def parse(cls, form: Mapping[str, object]) -> PhotoForm:
        return cls(_text(form, "photo_id"))


@dataclass(frozen=True)
class NextPhotoForm:
    request_id: str

    @classmethod
    def parse(cls, form: Mapping[str, object]) -> NextPhotoForm:
        request_id = _text(form, "request_id")
        if not request_id or len(request_id) > 100:
            raise ValueError("This Next photo request is invalid; reload and try again")
        return cls(request_id)


@dataclass(frozen=True)
class HardwareForm:
    expected_refresh_seconds: int
    render_timeout_seconds: int
    display_driver: DisplayDriver
    display_model: str | None
    display_size: tuple[int, int] | None

    @classmethod
    def parse(cls, form: Mapping[str, object]) -> HardwareForm:
        width = _text(form, "display_width_px")
        height = _text(form, "display_height_px")
        if bool(width) != bool(height):
            raise ValueError("Enter both native display dimensions, or leave both blank")
        model = _text(form, "display_model")
        return cls(
            expected_refresh_seconds=int(_text(form, "expected_refresh_seconds")),
            render_timeout_seconds=int(_text(form, "render_timeout_seconds")),
            display_driver=DisplayDriver(_text(form, "display_driver", "auto")),
            display_model=model or None,
            display_size=(int(width), int(height)) if width else None,
        )


@dataclass(frozen=True)
class WorkflowForm:
    orientation: Orientation
    rotation_seconds: int
    schedule_mode: ScheduleMode
    daily_time: str
    weekly_day: int
    weekly_time: str
    photo_order: PhotoOrder | None
    timezone: str | None
    hardware: HardwareForm | None
    shuffle_mode: ShuffleMode | None = None

    @classmethod
    def parse(
        cls, form: Mapping[str, object], *, saved_frame: FrameSettings | None = None
    ) -> WorkflowForm:
        mode = ScheduleMode(_text(form, "schedule_mode", "interval"))
        previous = saved_frame or FrameSettings()
        interval_default = previous.rotation_seconds if mode != ScheduleMode.INTERVAL else None
        daily_default = previous.daily_time if mode != ScheduleMode.DAILY else "03:00"
        weekly_day_default = previous.weekly_day if mode != ScheduleMode.WEEKLY else 0
        weekly_time_default = previous.weekly_time if mode != ScheduleMode.WEEKLY else "03:00"
        order = _text(form, "photo_order")
        timezone = _text(form, "timezone")
        hardware_keys = {
            "expected_refresh_seconds",
            "render_timeout_seconds",
            "display_driver",
            "display_model",
            "display_width_px",
            "display_height_px",
        }
        return cls(
            orientation=Orientation(_text(form, "orientation")),
            rotation_seconds=parse_rotation_seconds(form, default=interval_default),
            schedule_mode=mode,
            daily_time=_text(form, "daily_time", daily_default),
            weekly_day=int(_text(form, "weekly_day", str(weekly_day_default))),
            weekly_time=_text(form, "weekly_time", weekly_time_default),
            photo_order=PhotoOrder(order) if order else None,
            shuffle_mode=ShuffleMode(_text(form, "shuffle_mode"))
            if "shuffle_mode" in form
            else None,
            timezone=timezone or None,
            hardware=HardwareForm.parse(form) if hardware_keys.intersection(form) else None,
        )


@dataclass(frozen=True)
class NetworkForm:
    candidate: NetworkSettings
    confirmed: bool

    @classmethod
    def parse(cls, form: Mapping[str, object]) -> NetworkForm:
        raw_port = _text(form, "network_port")
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise ValueError("Listening port must be a whole number from 1 to 65535") from exc
        if not 1 <= port <= 65535:
            raise ValueError("Listening port must be between 1 and 65535")
        return cls(
            candidate=NetworkSettings(
                access=NetworkAccess(_text(form, "network_access", "device_only")),
                port=port,
                protocol=WebProtocol(_text(form, "web_protocol", "http")),
                certificate_mode=CertificateMode(_text(form, "certificate_mode", "automatic")),
                certificate_path=_text(form, "certificate_path") or None,
                private_key_path=_text(form, "private_key_path") or None,
            ),
            confirmed=_text(form, "confirm_endpoint_change") == "yes",
        )
