"""Configuration mutation and user-driven application workflows."""

from __future__ import annotations

import secrets as secure_random
from collections import deque
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Protocol

from pydantic import HttpUrl

from ..image_processing import ImageProcessingError
from ..models import (
    AppSettings,
    ButtonAction,
    ButtonAssignments,
    DisplayDriver,
    NetworkSettings,
    Orientation,
    PhotoFraming,
    PhotoHold,
    PhotoOrder,
    PhotoPreference,
    ProviderKind,
    RefreshStatus,
    ScheduleMode,
    ShuffleMode,
)
from ..providers import AccessDenied, AlbumUnavailable
from ..renderer import RenderPhase, RenderState
from ..rotation import RotationState, reconcile
from ..schedule import hold_deadline
from ..selector import active_selection, next_photo, shuffled_photo_ids
from ..settings import SecretStore, SettingsRepository
from ..tls import tls_paths
from ..updater.maintenance import MaintenanceError
from .album_load import AlbumLoad, AlbumLoadCancelled
from .collection import fetch_collection, selection
from .runtime import Runtime


class ConnectionInput(Protocol):
    @property
    def server_url(self) -> str: ...

    @property
    def api_key(self) -> str: ...


class HardwareInput(Protocol):
    @property
    def expected_refresh_seconds(self) -> int: ...

    @property
    def render_timeout_seconds(self) -> int: ...

    @property
    def display_driver(self) -> DisplayDriver: ...

    @property
    def display_model(self) -> str | None: ...

    @property
    def display_size(self) -> tuple[int, int] | None: ...


class WorkflowInput(Protocol):
    @property
    def orientation(self) -> Orientation: ...

    @property
    def rotation_seconds(self) -> int: ...

    @property
    def schedule_mode(self) -> ScheduleMode: ...

    @property
    def daily_time(self) -> str: ...

    @property
    def weekly_day(self) -> int: ...

    @property
    def weekly_time(self) -> str: ...

    @property
    def photo_order(self) -> PhotoOrder | None: ...

    @property
    def shuffle_mode(self) -> ShuffleMode | None: ...

    @property
    def timezone(self) -> str | None: ...

    @property
    def hardware(self) -> HardwareInput | None: ...


class NetworkInput(Protocol):
    @property
    def candidate(self) -> NetworkSettings: ...

    @property
    def confirmed(self) -> bool: ...


@dataclass(frozen=True)
class ServiceResult:
    message: str
    restart_required: bool = False


class ResetIncompleteError(RuntimeError):
    """Configuration reset succeeded but local cache cleanup did not."""


class ConfigurationService:
    COMPLETED_RENDER_RELEVANCE_SECONDS = 30
    COMPLETED_RENDER_ACKNOWLEDGEMENT_SECONDS = 6

    def __init__(
        self,
        repository: SettingsRepository,
        secrets: SecretStore,
        runtime: Runtime,
        data_dir: Path,
    ) -> None:
        self.repository = repository
        self.secrets = secrets
        self.runtime = runtime
        self.data_dir = data_dir
        self._reset_lock = Lock()
        self._album_selection_lock = Lock()
        self._next_lock = Lock()
        self._next_request_ids: deque[str] = deque()
        self._next_request_id_set: set[str] = set()

    def save_connection(self, form: ConnectionInput) -> str:
        candidate_url = HttpUrl(form.server_url)
        previous_url = self.repository.load().provider.server_url
        source_changed = previous_url != candidate_url or bool(form.api_key)
        if previous_url != candidate_url and not form.api_key:
            raise ValueError("Enter an API key when changing the server address")
        try:
            if source_changed:
                self.runtime.wait_for_refresh()
                with self.runtime.photo_edit():

                    def invalidate(settings: AppSettings) -> None:
                        settings.verification.ok = False
                        settings.provider.server_url = None
                        settings.frame.album_id = None
                        settings.frame.album_name = None
                        settings.frame.starting_photo_id = None
                        settings.frame.shuffle_photo_ids = []
                        settings.frame.shuffle_seed = 0
                        settings.frame.photo_preferences.clear()
                        settings.refresh_status = RefreshStatus()

                    self.repository.update(invalidate)
                    self.runtime.clear_account_data()
                    if form.api_key:
                        self.secrets.set_api_key(form.api_key)

                    def connection_change(settings: AppSettings) -> None:
                        settings.provider.kind = ProviderKind.IMMICH
                        settings.provider.server_url = candidate_url
                        settings.provider.source_epoch = secure_random.token_hex(16)

                    self.repository.update(connection_change)
            scope = self.repository.load().frame.photo_scope
            try:
                message = self.runtime.provider().validate_connection()
            except AccessDenied:
                self.runtime.deny_access(scope)
                raise
            checked_at = datetime.now(UTC)

            def record_success(settings: AppSettings) -> None:
                settings.verification.ok = True
                settings.verification.message = message
                settings.verification.last_checked_at = checked_at

            self.repository.update(record_success)
            self.runtime.refresh_albums()
            if source_changed:
                self.runtime.clear_photos()
            self.runtime.diagnostics.record("provider.connected")
            return message
        except Exception as exc:
            self.runtime.diagnostics.record("provider.failed", exc)
            checked_at = datetime.now(UTC)
            message = str(exc)

            revoked = isinstance(exc, AccessDenied)

            def record_failure(settings: AppSettings) -> None:
                # A timeout while checking the same key must not disable offline access.
                if revoked:
                    settings.verification.ok = False
                settings.verification.message = message
                settings.verification.last_checked_at = checked_at

            self.repository.update(record_failure)
            raise

    def refresh_albums(self) -> str:
        albums = self.runtime.refresh_albums()
        return f"Loaded {len(albums)} albums"

    def refresh_current_album(self) -> str:
        """Recover the catalog and failed decode checks without advancing the frame."""
        with self.runtime.maintenance_gate.operation(), self._album_selection_lock:
            self.runtime.claim_album_change()
            try:
                return self._refresh_current_album()
            finally:
                self.runtime.release_album_change()

    def _refresh_current_album(self, load: AlbumLoad | None = None) -> str:
        self.runtime.wait_for_refresh(checkpoint=load.checkpoint if load else None)
        generation = self.runtime.account_generation
        previous = self.repository.load()
        if not previous.frame.album_id:
            raise ValueError("Choose an album before refreshing its photos")
        displayed = (
            self.runtime.photo(
                self.runtime.renderer.rendered_photo_id()
                or previous.refresh_status.last_rendered_photo_id
            )
            or self.runtime.preserved_display_photo()
        )
        try:
            if load:
                load.stage("loading", "Getting the latest photo list from your library")
            photos = fetch_collection(self.runtime.provider(), previous.frame.album_ids, load)
            eligible, verdicts = self.runtime.prepare_collection(
                previous, photos, load, generation=generation, retry=True
            )
            cache = self.runtime.cache_stats()
        except (AccessDenied, AlbumUnavailable):
            self.runtime.deny_access(previous.frame.photo_scope)
            raise
        except AlbumLoadCancelled:
            raise
        except Exception as exc:
            self.runtime.diagnostics.record("catalog.failed", exc)
            raise RuntimeError(
                "The album could not be refreshed. Your current photos are unchanged; "
                "check the photo source and try again."
            ) from exc
        eligible_ids = {photo.id for photo in eligible}
        preview_id = self.runtime.preview_id()
        refreshed_at = datetime.now(UTC)

        def record_refresh(settings: AppSettings) -> None:
            if (
                generation != self.runtime.account_generation
                or settings.provider != previous.provider
                or settings.frame != previous.frame
            ):
                raise ValueError("Configuration changed while refreshing; try again")
            if settings.frame.starting_photo_id not in eligible_ids:
                settings.frame.starting_photo_id = None
            if settings.frame.photo_order == PhotoOrder.SHUFFLE:
                settings.frame.shuffle_photo_ids = shuffled_photo_ids(eligible, settings.frame)
            status = settings.refresh_status
            status.rotation = reconcile(eligible, settings.frame, status.rotation)
            status.last_attempt_at = refreshed_at
            status.last_success_at = refreshed_at
            status.next_attempt_at = refreshed_at + timedelta(
                seconds=settings.refresh.catalog_refresh_seconds
            )
            status.consecutive_failures = 0
            status.last_error = None
            status.cached_photo_count, status.cached_bytes = cache.files, cache.bytes

        with load.committing() if load else nullcontext():
            self.runtime.commit_album(
                photos,
                displayed,
                record_refresh,
                verdicts=verdicts,
                preview_id=preview_id if preview_id in eligible_ids else None,
            )
        self.runtime.refill_after_switch(eligible, generation)
        self.runtime.diagnostics.record("catalog.refreshed")
        return (
            f"Refreshed {len(photos)} photos; {len(eligible)} available for this frame. "
            "The picture on your frame and its schedule are unchanged."
        )

    def select_album(self, album_id: str | list[str]) -> str:
        with self._album_selection_lock:
            self.runtime.claim_album_change()
            try:
                return self._select_album(album_id)
            finally:
                self.runtime.release_album_change()

    def _select_album(
        self,
        album_id: str | list[str],
        progress: Callable[[int, int], None] | None = None,
        *,
        load: AlbumLoad | None = None,
    ) -> str:
        if load:
            load.stage("waiting", "Waiting for any previous photo request to finish")
        self.runtime.wait_for_refresh(checkpoint=load.checkpoint if load else None)
        albums, _photos = self.runtime.catalog_snapshot()
        chosen = selection(albums, album_id)

        generation = self.runtime.account_generation
        previous = self.repository.load()
        rendered_before = (
            self.runtime.photo(
                self.runtime.renderer.rendered_photo_id()
                or previous.refresh_status.last_rendered_photo_id
            )
            or self.runtime.preserved_display_photo()
        )
        eligible_before = self.runtime.photo_eligibility(
            previous.frame, _photos, checkpoint=load.checkpoint if load else None
        ).eligible
        displayed_before = (
            rendered_before
            or active_selection(eligible_before, previous.frame, datetime.now(UTC)).photo
        )
        candidate_frame = previous.frame.model_copy(deep=True)
        candidate_frame.albums = chosen
        try:
            if load:
                load.stage("loading", "Getting the photo list from your library")
            photos = fetch_collection(self.runtime.provider(), candidate_frame.album_ids, load)
            eligible, verdicts = self.runtime.prepare_collection(
                previous, photos, load, generation=generation, progress=progress
            )
        except AlbumLoadCancelled:
            raise
        except AccessDenied:
            self.runtime.deny_access(previous.frame.photo_scope)
            raise
        except Exception as exc:
            self.runtime.diagnostics.record("catalog.failed", exc)
            raise RuntimeError(
                f"Could not use {candidate_frame.album_name}. Your current album is unchanged; "
                "check the photo source and try again."
            ) from exc

        if not eligible:
            raise ValueError("No usable photos found. Your current album is unchanged.")

        def choose_album(settings: AppSettings) -> None:
            if (
                generation != self.runtime.account_generation
                or settings.provider != previous.provider
                or settings.frame != previous.frame
            ):
                raise ValueError("Configuration changed while loading the album; try again")
            settings.frame.albums = chosen
            settings.refresh_status.rotation = reconcile(
                eligible, settings.frame, settings.refresh_status.rotation
            )
            if settings.frame.starting_photo_id not in {photo.id for photo in eligible}:
                settings.frame.starting_photo_id = None
            if settings.frame.photo_order == PhotoOrder.SHUFFLE:
                settings.frame.shuffle_photo_ids = shuffled_photo_ids(eligible, settings.frame)
            selected_at = datetime.now(UTC)
            settings.refresh_status.last_attempt_at = selected_at
            settings.refresh_status.last_success_at = selected_at
            settings.refresh_status.next_attempt_at = selected_at + timedelta(
                seconds=settings.refresh.catalog_refresh_seconds
            )
            settings.refresh_status.consecutive_failures = 0
            settings.refresh_status.last_error = None

        with load.committing() if load else nullcontext():
            self.runtime.commit_album(photos, displayed_before, choose_album, verdicts=verdicts)
        self.runtime.refill_after_switch(eligible, generation)
        self.runtime.diagnostics.record("catalog.refreshed")
        return f"Selected {candidate_frame.album_name}; found {len(photos)} images, {len(eligible)} in rotation"

    def save_workflow(self, form: WorkflowInput) -> str:
        with self.runtime.photo_edit():
            return self._save_workflow(form)

    def _save_workflow(self, form: WorkflowInput) -> str:
        _albums, photos = self.runtime.catalog_snapshot()
        anchor = datetime.now(UTC)

        def workflow_change(settings: AppSettings) -> None:
            previous_order = settings.frame.photo_order
            previous_mode = settings.frame.shuffle_mode
            if form.shuffle_mode and len(settings.frame.albums) > 1:
                settings.frame.shuffle_mode = form.shuffle_mode
            settings.frame.orientation = form.orientation
            settings.frame.rotation_seconds = form.rotation_seconds
            settings.frame.schedule_mode = form.schedule_mode
            settings.frame.daily_time = form.daily_time
            settings.frame.weekly_day = form.weekly_day
            settings.frame.weekly_time = form.weekly_time
            settings.frame.photo_order = form.photo_order or settings.frame.photo_order
            if (
                previous_order != settings.frame.photo_order
                or previous_mode != settings.frame.shuffle_mode
            ):
                settings.refresh_status.rotation = RotationState(started=True)
            settings.device.timezone = form.timezone or settings.device.timezone
            if form.hardware is not None:
                self._apply_hardware(settings, form.hardware)
            settings.frame.schedule_anchor = anchor
            settings.refresh_status.last_completed_schedule_key = None
            settings.refresh_status.last_attempted_schedule_key = None
            if not any(
                photo.id == settings.frame.starting_photo_id and settings.frame.allows(photo)
                for photo in photos
            ):
                settings.frame.starting_photo_id = None
            if settings.frame.photo_order == PhotoOrder.ALBUM:
                settings.frame.shuffle_photo_ids = []
                settings.frame.shuffle_seed = 0
            elif previous_order != PhotoOrder.SHUFFLE:
                settings.frame.shuffle_seed = secure_random.randbits(63)
                settings.frame.shuffle_photo_ids = []

        self.repository.update(workflow_change)
        saved_frame = self.repository.load().frame
        eligible_ids = {
            photo.id for photo in self.runtime.photo_eligibility(saved_frame, photos).eligible
        }
        if saved_frame.starting_photo_id not in eligible_ids:
            self.repository.update(lambda saved: setattr(saved.frame, "starting_photo_id", None))
        if self.runtime.preview_id() not in eligible_ids:
            self.runtime.set_preview(None)
        self.runtime.reconcile_shuffle()
        if form.hardware is not None:
            self.runtime.initialise_display()
        return "Frame settings saved"

    @staticmethod
    def _apply_hardware(settings: AppSettings, form: HardwareInput) -> None:
        settings.device.expected_refresh_seconds = form.expected_refresh_seconds
        settings.device.render_timeout_seconds = form.render_timeout_seconds
        settings.device.display_driver = form.display_driver
        settings.device.display_model = form.display_model
        settings.device.set_display_size(*(form.display_size or (None, None)))

    def save_hardware(self, form: HardwareInput) -> str:
        with self.runtime.maintenance_gate.operation():
            self.runtime.claim_album_change()
            try:
                self.runtime.wait_for_refresh()
                self.repository.update(lambda settings: self._apply_hardware(settings, form))
                self.runtime.initialise_display()
            finally:
                self.runtime.release_album_change()
        return "Display hardware settings saved; your slideshow schedule is unchanged"

    def save_network(self, form: NetworkInput, *, can_restart: bool) -> ServiceResult:
        candidate = form.candidate
        current = self.repository.load().network
        listener_changed = candidate != current
        if listener_changed and not form.confirmed:
            raise ValueError(
                "Confirm the listener change before saving; Photoframe must restart and the "
                f"new address will be {candidate.display_address}"
            )
        tls_paths(self.data_dir, candidate)
        self.repository.update(lambda settings: setattr(settings, "network", candidate))
        if not listener_changed:
            return ServiceResult("Network settings are already up to date")
        if can_restart:
            return ServiceResult(
                "Network settings saved. Photoframe is restarting; open "
                f"{candidate.display_address} when it is ready.",
                restart_required=True,
            )
        return ServiceResult(
            f"Network settings saved. Restart Photoframe, then open {candidate.display_address}."
        )

    def preview_photo(self, photo_id: str) -> None:
        self.require_browsable(photo_id)
        self.runtime.set_preview(photo_id)
        self.runtime.renderer.reset()

    def require_browsable(self, photo_id: str) -> None:
        photo = self.runtime.photo(photo_id)
        settings = self.repository.load()
        if (
            not settings.verification.ok
            or photo is None
            or settings.frame.preference(photo_id).hidden
        ):
            raise ValueError("That photo is unavailable or hidden from this frame")
        if self.runtime.offline and not self.runtime.cache.intact(
            f"{settings.frame.photo_scope}:{photo_id}"
        ):
            raise ValueError("This photo is unavailable offline. Reconnect and refresh photos.")
        if not self.runtime.photo_is_decodable(photo_id):
            raise ValueError("That image is not eligible or cannot be decoded by this PhotoFrame")

    def save_framing(self, photo_id: str, framing: PhotoFraming) -> str:
        with self.runtime.photo_edit():
            self.require_browsable(photo_id)

            def save(settings: AppSettings) -> None:
                preferences = settings.frame.photo_preferences.setdefault(
                    settings.frame.photo_scope, {}
                )
                previous = settings.frame.preference(photo_id)
                preferences[photo_id] = PhotoPreference(
                    fit_mode=framing.fit_mode,
                    matte=framing.matte,
                    hidden=previous.hidden,
                    included=True,
                )

            self.repository.update(save)
            self.runtime.reconcile_shuffle()
        return "Framing saved; photo added to rotation"

    def save_default_framing(self, framing: PhotoFraming) -> str:
        with self.runtime.photo_edit():
            self.repository.update(
                lambda settings: setattr(settings.frame, "default_framing", framing)
            )
        return "Default photo layout saved"

    def apply_layout_to_all(self, framing: PhotoFraming) -> str:
        """Set the default and reset only this album's custom layouts atomically."""
        with self.runtime.photo_edit():
            _albums, photos = self.runtime.catalog_snapshot()
            current = self.repository.load()
            if not current.verification.ok or not current.frame.album_id or not photos:
                raise ValueError("Choose a loaded album before setting all photo layouts")
            photo_ids = {photo.id for photo in photos}

            def save(settings: AppSettings) -> None:
                settings.frame.default_framing = framing
                preferences = settings.frame.photo_preferences.setdefault(
                    settings.frame.photo_scope, {}
                )
                for photo_id in photo_ids:
                    previous = preferences.get(photo_id)
                    if previous is not None:
                        preferences[photo_id] = PhotoPreference(
                            fit_mode=framing.fit_mode,
                            matte=framing.matte,
                            hidden=previous.hidden,
                            included=False,
                        )

            self.repository.update(save)
            self.runtime.reconcile_shuffle()
        return "Default layout applied to all selected albums; custom layouts reset"

    def set_hidden(self, photo_id: str, hidden: bool) -> str:
        with self.runtime.photo_edit():
            if self.runtime.photo(photo_id) is None:
                raise ValueError("Choose a photo from the current album")

            def save(settings: AppSettings) -> None:
                preferences = settings.frame.photo_preferences.setdefault(
                    settings.frame.photo_scope, {}
                )
                preference = settings.frame.preference(photo_id).model_copy(deep=True)
                preference.hidden = hidden
                preferences[photo_id] = preference
                if hidden and settings.frame.starting_photo_id == photo_id:
                    settings.frame.starting_photo_id = None

            self.repository.update(save)
            if hidden and self.runtime.preview_id() == photo_id:
                self.runtime.set_preview(None)
            self.runtime.reconcile_shuffle()
            settings = self.repository.load()
            remaining = self.runtime.photo_eligibility(settings.frame).eligible
        if hidden:
            return (
                "Photo hidden. No photos remain in rotation; restore one to resume."
                if not remaining
                else "Photo hidden. Restore it under Hidden photos."
            )
        return "Photo restored"

    def clear_preview(self) -> None:
        self.runtime.set_preview(None)
        self.runtime.renderer.reset()

    def start_from_photo(self, photo_id: str) -> str:
        with self.runtime.photo_edit():
            return self._start_from_photo(photo_id)

    def _start_from_photo(self, photo_id: str) -> str:
        settings = self.repository.load()
        self._require_eligible(photo_id)
        anchor = datetime.now(UTC)

        def save_start(saved: AppSettings) -> None:
            saved.refresh_status.rotation = RotationState()
            saved.frame.starting_photo_id = photo_id
            saved.frame.schedule_anchor = anchor

        self.repository.update(save_start)
        if settings.frame.photo_order == PhotoOrder.SHUFFLE:
            self.runtime.reconcile_shuffle(anchor_id=photo_id, fresh=True)
            return "A new shuffled round now starts from the selected image"
        return "Rotation now starts from the selected image"

    def reset(self, *, can_restart: bool) -> ServiceResult:
        if not self._reset_lock.acquire(blocking=False):
            raise ValueError("Photoframe reset is already in progress")
        try:
            listener_changed = self.repository.load().network != NetworkSettings()
            if self.runtime.reset_to_defaults():
                raise ResetIncompleteError(
                    "Reset incomplete. Your configuration was cleared, but some local photo "
                    "data could not be removed. Retry cleanup before reconnecting."
                )
            if listener_changed and can_restart:
                return ServiceResult(
                    "Photoframe was reset to defaults and is restarting at http://127.0.0.1:8000.",
                    restart_required=True,
                )
            return ServiceResult(
                "Photoframe was reset to defaults. Connect a photo provider to begin."
            )
        finally:
            self._reset_lock.release()

    def _manual_render_completed(self, photo_id: str) -> None:
        self.runtime.record_display_snapshot(photo_id)
        self.runtime.diagnostics.record("display.completed")

    def _manual_render_failed(self, message: str) -> None:
        self.repository.update(
            lambda saved: setattr(saved.refresh_status, "last_render_error", message[:500])
        )
        self.runtime.diagnostics.record("display.failed", message)

    def start_render(self, operation_id: str | None = None) -> None:
        with self.runtime.photo_edit():
            return self._start_render(operation_id)

    def _start_render(self, operation_id: str | None = None) -> None:
        if self.runtime.maintenance_gate.maintenance:
            raise ValueError("Photoframe is preparing to restart for an update")
        if self.runtime.renderer.snapshot().active or self.runtime.renderer.hardware_busy:
            raise ValueError("Wait for the current frame update before showing another photo")
        photo = self.runtime.photo(self.runtime.preview_id())
        if not photo:
            raise ValueError("Select an image preview before sending it to the frame")

        self._require_eligible(photo.id)

        try:
            self.runtime.render_service.start(
                photo.id,
                operation_id=operation_id,
                on_complete=self._manual_render_completed,
                on_failure=self._manual_render_failed,
                simulate=not self.runtime.has_display(),
            )
        except ImageProcessingError:
            self.runtime.set_preview(None)
            raise

    def replay(self, event_id: str, operation_id: str | None = None) -> None:
        with self.runtime.photo_edit():
            event = self.runtime.history_event(event_id)
            self.require_browsable(event.photo_id)
            self.runtime.set_preview(None)
            self.runtime.render_service.start(
                event.photo_id,
                operation_id=operation_id,
                on_complete=self._manual_render_completed,
                on_failure=self._manual_render_failed,
                simulate=not self.runtime.has_display(),
            )

    def hold_photo(self, revision: str, duration: str, local_time: str, timezone: str) -> None:
        def save(settings: AppSettings) -> None:
            status = settings.refresh_status
            now = datetime.now(UTC)
            if not status.last_rendered_photo_id:
                raise ValueError("Show a photo on the frame before keeping it.")
            if revision != (status.display_snapshot_token or status.last_rendered_photo_id):
                raise ValueError(
                    "The frame changed. Close this dialog and check the current photo."
                )
            if status.photo_hold and status.photo_hold.active(now):
                raise ValueError("Rotation is already paused.")
            if timezone != settings.device.timezone:
                raise ValueError("The frame timezone changed. Close this dialog and try again.")
            status.photo_hold = PhotoHold(
                started_at=now,
                resume_at=hold_deadline(duration, local_time, timezone, now),
            )

        with self.runtime.photo_edit():
            self.repository.update(save)

    def resume_rotation(self, started_at: str) -> None:
        def save(settings: AppSettings) -> None:
            hold = settings.refresh_status.photo_hold
            now = datetime.now(UTC)
            if not hold or not hold.active(now) or hold.started_at.isoformat() != started_at:
                raise ValueError("The pause already changed. Check the current frame.")
            hold.resume_at = now

        with self.runtime.photo_edit():
            self.repository.update(save)

    def save_buttons(self, assignments: ButtonAssignments) -> str:
        self.repository.update(lambda saved: setattr(saved.device, "buttons", assignments))
        return "Display buttons saved"

    def press_button(self, letter: str) -> None:
        # Reserve the idle frame only through admission. The renderer then
        # owns the hardware lock until the blocking panel refresh returns.
        try:
            with (
                self.runtime.maintenance_gate.operation(),
                self.runtime.interactive_operation(),
            ):
                display = self.runtime.display
                if not display or not display.profile.supports_buttons:
                    return
                buttons = self.repository.load().device.buttons
                action = buttons.model_dump().get(letter, ButtonAction.OFF)
                if action != ButtonAction.OFF:
                    press_id = secure_random.token_hex(16)
                    self.start_next_photo(
                        press_id,
                        operation_id=press_id,
                        action=action,
                        cancelled=self.runtime.buttons_stopped,
                    )
        except (MaintenanceError, ValueError):
            # Busy frames and incomplete albums should never queue a later press.
            return

    def start_next_photo(
        self,
        request_id: str,
        operation_id: str | None = None,
        *,
        action: ButtonAction = ButtonAction.NEXT,
        cancelled: Callable[[], bool] | None = None,
    ) -> str:
        """Start one manual successor without touching automatic schedule state."""
        if self.runtime.maintenance_gate.maintenance:
            raise ValueError("Photoframe is preparing to restart for an update")
        if not self._next_lock.acquire(blocking=False):
            raise ValueError("Another Next photo request is already being handled")
        try:
            if request_id in self._next_request_id_set:
                raise ValueError("This Next photo request was already handled")
            if len(self._next_request_ids) == 500:
                self._next_request_id_set.discard(self._next_request_ids.popleft())
            self._next_request_ids.append(request_id)
            self._next_request_id_set.add(request_id)
            state = self.runtime.renderer.snapshot()
            if state.active or self.runtime.renderer.hardware_busy:
                raise ValueError("Wait for the current frame update before choosing Next photo")
            with self.runtime.photo_edit(wait_for_tick=cancelled is None):
                settings = self.repository.load()
                if not settings.frame.album_id:
                    raise ValueError("Choose an album before using Next photo")
                _albums, photos = self.runtime.catalog_snapshot()
                eligible = self.runtime.photo_eligibility(settings.frame, photos).eligible
                if self.runtime.offline:
                    available = self.runtime.offline_ids(settings.frame, eligible)
                    eligible = [photo for photo in eligible if photo.id in available]
                current_id = (
                    self.runtime.renderer.rendered_photo_id()
                    or settings.refresh_status.last_rendered_photo_id
                )
                if current_id is None:
                    selection = active_selection(eligible, settings.frame)
                    current_id = selection.photo.id if selection.photo else None
                candidate = next_photo(eligible, settings.frame, current_id, action=action)
                if candidate is None:
                    raise ValueError("Next photo needs at least two distinct eligible photos")
                if cancelled and cancelled():
                    raise ValueError("Display buttons stopped during photo selection")
                cleared_preview = self.runtime.preview_id() is not None
                self.runtime.set_preview(None)

                started = self.runtime.render_service.start(
                    candidate.id,
                    operation_id=operation_id,
                    on_complete=self._manual_render_completed,
                    on_failure=self._manual_render_failed,
                    simulate=not self.runtime.has_display(),
                )
                if started.photo_id != candidate.id:
                    raise ValueError(
                        "Another frame update started first; retry Next photo when it finishes"
                    )
                prefix = "The pending preview was cleared. " if cleared_preview else ""
                return prefix + "Showing the next photo now; the automatic schedule is unchanged"
        finally:
            self._next_lock.release()

    def reset_render(self) -> None:
        self.runtime.renderer.reset()
        self.runtime.set_preview(None)

    def dismiss_render(self) -> None:
        if self.runtime.renderer.snapshot().phase == RenderPhase.COMPLETE:
            self.reset_render()

    def current_render_state(self, now: datetime | None = None) -> RenderState:
        """Return current state, expiring only stale successful acknowledgements."""
        current = now or datetime.now(UTC)
        state = self.runtime.renderer.update(self.repository.load().device, current)
        if (
            state.phase == RenderPhase.COMPLETE
            and state.finished_at
            and (current - state.finished_at).total_seconds()
            >= self.COMPLETED_RENDER_RELEVANCE_SECONDS
        ):
            self.reset_render()
            return self.runtime.renderer.snapshot()
        return state

    def _require_eligible(self, photo_id: str) -> None:
        settings = self.repository.load()
        _albums, photos = self.runtime.catalog_snapshot()
        eligible_ids = {
            photo.id for photo in self.runtime.photo_eligibility(settings.frame, photos).eligible
        }
        if photo_id not in eligible_ids:
            raise ValueError("That image is not eligible or cannot be decoded by this PhotoFrame")
