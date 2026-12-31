import os
import secrets as secure_random
from collections.abc import Callable
from datetime import UTC, date, datetime
from html import escape
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.requests import ClientDisconnect

from .. import __version__
from ..image_processing import ImageProcessingError
from ..lifecycle import RefreshWorker, health_payload
from ..models import (
    AppSettings,
    ButtonAction,
    ButtonAssignments,
    NetworkAccess,
    PhotoFraming,
    PhotoOrder,
    ScheduleMode,
)
from ..providers import (
    AccessDenied,
    ConfiguredProviderResolver,
    DemoProvider,
    ProviderError,
    ProviderResolver,
)
from ..renderer import RenderPhase
from ..schedule import next_occurrence
from ..selector import active_selection, next_photo
from ..services.album_change import AlbumChangeJob
from ..services.configuration import ConfigurationService, ResetIncompleteError
from ..services.runtime import Runtime
from ..settings import SecretStore, SettingsRepository
from ..updater.auth import AuthenticationError, require_same_origin
from ..updater.maintenance import MaintenanceError
from .assets import ui_asset_revision
from .forms import (
    ConnectionForm,
    HardwareForm,
    NetworkForm,
    NextPhotoForm,
    PhotoForm,
    WorkflowForm,
    parse_rotation_seconds,
)
from .gallery import gallery_context
from .images import public_rendition
from .updates import register_updates

MAP_TILE_ORIGIN = "https://tiles.openfreemap.org"
MAP_CONNECTION_POLICY = f"connect-src 'self' {MAP_TILE_ORIGIN}"


def schedule_label(target: datetime | None, timezone: str, now: datetime | None = None) -> str:
    if not target:
        return "Not scheduled"
    zone = ZoneInfo(timezone)
    current = (now or datetime.now(UTC)).astimezone(zone)
    local_target = target.astimezone(zone)
    seconds = max(0, int((local_target - current).total_seconds()))
    if seconds < 60:
        relative = "in <1 min"
    elif seconds < 3600:
        relative = f"in {seconds // 60} min"
    elif seconds < 7200:
        relative = "in 1 hr"
    else:
        relative = f"in {seconds // 3600} hrs"
    prefix = local_target.strftime("%H:%M")
    if local_target.date() != current.date():
        date_format = "%a %#d %b · %H:%M" if os.name == "nt" else "%a %-d %b · %H:%M"
        prefix = local_target.strftime(date_format)
    return f"{prefix} · {relative}"


def rotation_label(settings: AppSettings, due_at: datetime, now: datetime) -> str:
    label = schedule_label(due_at, settings.device.timezone, now)
    hold = settings.refresh_status.photo_hold
    if hold and hold.active(now):
        if hold.resume_at is None:
            return "Paused until you resume"
        if due_at < hold.resume_at:
            return f"Paused · skipping {label}"
    return label


def photo_layout_label(framing: PhotoFraming) -> str:
    if framing.fit_mode == "fill":
        return "Fill frame"
    background = {
        "blur": "Soft photo",
        "colour": "Colour wash",
        "white": "White",
        "black": "Black",
    }[framing.matte]
    return f"Whole photo · {background}"


def photo_date_label(value: date | None) -> str | None:
    return f"{value.day} {value:%b %Y}" if value else None


def rotation_interval_label(seconds: int) -> str:
    """Return a compact, human-readable saved rotation interval."""
    for unit_seconds, unit_name in ((86_400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= unit_seconds and seconds % unit_seconds == 0:
            amount = seconds // unit_seconds
            return f"{amount} {unit_name}{'' if amount == 1 else 's'}"
    return f"{seconds} second{'' if seconds == 1 else 's'}"


def create_app(
    data_dir: Path | None = None,
    provider_factory: ProviderResolver | None = None,
    demo_mode: bool | None = None,
    restart_callback: Callable[[], None] | None = None,
) -> FastAPI:
    package = Path(__file__).parent.parent
    target = data_dir or Path(os.getenv("PHOTOFRAME_DATA_DIR", "data"))
    repository, secrets = SettingsRepository(target), SecretStore(target)
    provider_resolver = provider_factory or ConfiguredProviderResolver(repository, secrets)
    is_demo = demo_mode if demo_mode is not None else os.getenv("PHOTOFRAME_DEMO_MODE") == "1"
    runtime = Runtime(repository, secrets, provider_resolver, DemoProvider() if is_demo else None)
    configuration = ConfigurationService(repository, secrets, runtime, target)
    album_change = AlbumChangeJob(configuration)
    if not is_demo:
        runtime.initialise_display()
        runtime.restore_catalog()
    templates = Jinja2Templates(
        directory=package / "templates",
        # Source-checkout previews can rebuild assets without restarting the app.
        context_processors=[
            lambda _request: {"ui_revision": ui_asset_revision(package / "static")}
        ],
    )

    if is_demo:

        def configure_demo(settings):
            settings.verification.ok = True
            settings.verification.message = "Local demo library ready"
            if (
                not settings.frame.albums
                or str(settings.provider.server_url) != "http://demo.local/"
            ):
                settings.frame.album_id = "demo-album"
                settings.frame.album_name = "Quiet places"
            settings.provider.server_url = "http://demo.local"
            settings.device.expected_refresh_seconds = int(
                os.getenv("PHOTOFRAME_DEMO_REFRESH_SECONDS", "8")
            )
            # This only configures the mock preview. Production installations
            # must set their actual panel dimensions in workflow settings.
            settings.device.set_display_size(1200, 750)

        repository.update(configure_demo)
        runtime.refresh_albums()
        runtime.refresh_photos()
        runtime.refresh_lifecycle()

    app = FastAPI(title="Photoframe", version=__version__)

    @app.get("/static/vendor/maplibre/maplibre-gl-worker.mjs", include_in_schema=False)
    def map_worker() -> FileResponse:
        return FileResponse(
            package / "static/vendor/maplibre/maplibre-gl-worker.mjs",
            media_type="text/javascript",
            headers={
                "Content-Security-Policy": MAP_CONNECTION_POLICY,
                "Referrer-Policy": "no-referrer",
            },
        )

    app.mount("/static", StaticFiles(directory=package / "static"), name="static")
    app.state.runtime = runtime
    app.state.album_change = album_change
    register_updates(app, templates, runtime, target)

    @app.middleware("http")
    async def maintenance_guard(request: Request, call_next):
        async def admitted_request():
            if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                try:
                    origin = request.headers.get("origin")
                    if origin is None and (referer := request.headers.get("referer")):
                        parsed = urlsplit(referer)
                        origin = f"{parsed.scheme}://{parsed.netloc}"
                    require_same_origin(
                        origin,
                        request.url.scheme,
                        request.headers.get("host", ""),
                    )
                except AuthenticationError:
                    return JSONResponse(
                        {"message": "Request origin is not allowed"}, status_code=403
                    )
            if request.method == "POST" and request.url.path not in {
                "/album/select",
                "/api/album/select",
                "/api/album/cancel",
                "/api/album/refresh",
                "/schedule/preview",
                "/album/refresh",
                "/hardware",
            }:
                try:
                    with runtime.interactive_operation():
                        return await call_next(request)
                except ValueError as exc:
                    return JSONResponse({"message": str(exc)}, status_code=409)
            return await call_next(request)

        if not request.url.path.startswith(
            (
                "/api/updates/",
                "/api/activity",
                "/updates",
                "/settings",
                "/health",
                "/static/",
                "/diagnostics",
                "/partials/diagnostics",
            )
        ):
            try:
                with runtime.maintenance_gate.operation():
                    return await admitted_request()
            except MaintenanceError as exc:
                return JSONResponse({"message": str(exc)}, status_code=503)
        return await admitted_request()

    @app.middleware("http")
    async def record_unexpected_request_failure(request: Request, call_next):
        try:
            return await call_next(request)
        except Exception as exc:
            runtime.diagnostics.record("request.failed", exc)
            raise

    worker = RefreshWorker(runtime.refresh_lifecycle, runtime.record_worker_failure)

    @app.on_event("startup")
    def start_refresh_worker() -> None:
        runtime.diagnostics.record("app.started")
        runtime.set_button_handler(configuration.press_button)
        worker.start()

    @app.on_event("shutdown")
    def stop_refresh_worker() -> None:
        runtime.set_button_handler(None)
        worker.stop()
        runtime.diagnostics.record("app.stopped")

    def workspace_context(
        request: Request, notice: str | None = None, error: str | None = None
    ) -> dict:
        current = datetime.now(UTC)
        settings = repository.load()
        if (
            not runtime.maintenance_gate.maintenance
            and not runtime.loaded
            and settings.verification.ok
        ):
            try:
                runtime.refresh_albums()
                # The refresh worker owns photo loading. Keep this request free
                # to show the album picker while its counted job runs.
            except (ProviderError, RuntimeError) as exc:
                error = str(exc)
                runtime.loaded = True
        render_state = configuration.current_render_state(current)
        settings, albums, photos = runtime.workspace_snapshot()
        current_album_available = bool(
            settings.frame.album_id
            and set(settings.frame.album_ids) <= {album.id for album in albums}
        )
        eligibility = runtime.photo_eligibility(settings.frame, photos)
        eligible = eligibility.eligible
        selection = active_selection(eligible, settings.frame, current)
        hold = settings.refresh_status.photo_hold
        active_hold = hold if hold and hold.active(current) else None
        resume_label = None
        if active_hold and active_hold.resume_at:
            local_resume = active_hold.resume_at.astimezone(ZoneInfo(settings.device.timezone))
            resume_label = local_resume.strftime("%d %b %Y, %H:%M:%S %Z")
        automatic_next = next_occurrence(settings.frame, settings.device.timezone, current)
        selection.next_change_at = automatic_next.due_at
        selected_photo = runtime.photo(runtime.preview_id())
        rendered_photo = runtime.photo(
            runtime.renderer.rendered_photo_id() or settings.refresh_status.last_rendered_photo_id
        )
        if not rendered_photo:
            rendered_photo = runtime.preserved_display_photo()
        display_snapshot = runtime.displayed_snapshot(settings)
        snapshot_photo = display_snapshot.photo if display_snapshot else None
        display_metadata = snapshot_photo.metadata if snapshot_photo else None
        displayed_photo = snapshot_photo or rendered_photo
        render_photo = runtime.photo(render_state.photo_id)
        completion_age_seconds = (
            max(0.0, (current - render_state.finished_at).total_seconds())
            if render_state.phase == RenderPhase.COMPLETE and render_state.finished_at
            else None
        )
        completion_visible_seconds = configuration.COMPLETED_RENDER_ACKNOWLEDGEMENT_SECONDS
        render_completion_visible = bool(
            completion_age_seconds is not None
            and completion_age_seconds < completion_visible_seconds
        )
        render_ack_delay_ms = (
            max(1, int((completion_visible_seconds - completion_age_seconds) * 1000))
            if render_completion_visible and completion_age_seconds is not None
            else 0
        )
        request_operation_id = request.headers.get("x-photoframe-render-intent")
        render_intent_matches = bool(
            render_state.operation_id and request_operation_id == render_state.operation_id
        )
        seconds_until_change = (
            max(0, int((selection.next_change_at - current).total_seconds()))
            if selection.next_change_at
            else None
        )
        available = runtime.offline_ids(settings.frame, eligible)
        last_sync = settings.refresh_status.last_success_at
        following_photo = next_photo(
            [p for p in eligible if p.id in available] if runtime.offline else eligible,
            settings.frame,
            displayed_photo.id if displayed_photo else None,
        )
        proposal = runtime.scheduled_candidate(settings, eligible, available)
        scheduled_photo = proposal[0] if proposal else None
        scheduled_transition_soon = bool(
            not active_hold
            and seconds_until_change is not None
            and seconds_until_change <= 60
            and scheduled_photo
        )
        phases = [
            (RenderPhase.PREPARING, "Preparing image"),
            (RenderPhase.SENDING, "Sending to frame"),
            (RenderPhase.WAITING, "Waiting for e-ink refresh"),
            (RenderPhase.COMPLETE, "Complete"),
        ]
        return {
            "request": request,
            "thumbnail_revision": getattr(app.state, "thumbnail_revision", ""),
            "settings": settings,
            "weekday_names": [
                "Monday",
                "Tuesday",
                "Wednesday",
                "Thursday",
                "Friday",
                "Saturday",
                "Sunday",
            ],
            "credential_saved": secrets.exists(),
            "albums": albums,
            "offline": runtime.offline,
            "offline_ids": available,
            "catalog_error": runtime.catalog_error,
            "last_sync": last_sync.astimezone(ZoneInfo(settings.device.timezone)).strftime(
                "%d %b %Y, %H:%M %Z"
            )
            if last_sync
            else None,
            "current_album_available": current_album_available,
            "photos": photos,
            "photo_layout_label": photo_layout_label,
            **(
                gallery_context(request, settings, photos, eligible, runtime.known_unsupported)
                if requested_view(request) == "photos"
                else {}
            ),
            "eligible": eligible,
            "browse_photos": eligible[:5],
            "hidden_photos": [
                photo for photo in photos if settings.frame.preference(photo.id).hidden
            ],
            "selected_framing": settings.frame.preference(selected_photo.id)
            if selected_photo
            else PhotoFraming(),
            "photo_editor_open": request.url.path
            in {"/photo/preview", "/photo/framing", "/photo/start"},
            "photo_editor_source": request.query_params.get("source", ""),
            "photo_layouts_open": request.query_params.get("source") == "layouts"
            or request.url.path == "/photo/layouts/all",
            "selected_rotation_eligible": bool(
                selected_photo and selected_photo.id in {photo.id for photo in eligible}
            ),
            "wrong_orientation_count": eligibility.wrong_orientation,
            "unsupported_count": eligibility.unsupported,
            "selection": selection,
            "displayed_photo": displayed_photo,
            "active_hold": active_hold,
            "resume_label": resume_label,
            "hold_revision": settings.refresh_status.display_snapshot_token
            or settings.refresh_status.last_rendered_photo_id,
            "display_snapshot_available": display_snapshot is not None,
            "displayed_revision": display_snapshot.revision if display_snapshot else None,
            "displayed_date_label": photo_date_label(
                display_metadata.photo_date if display_metadata else None
            ),
            "display_scope": settings.frame.photo_scope,
            "selected_photo": selected_photo,
            "render_photo": render_photo,
            "next_photo": scheduled_photo,
            "next_photo_disabled_reason": (
                "Wait for the current frame update to finish"
                if render_state.active
                else "Choose an album first"
                if not settings.frame.album_id
                else "No eligible photos are available"
                if not eligible
                else "Add another eligible photo to use Next photo"
                if following_photo is None
                else None
            ),
            "seconds_until_change": seconds_until_change,
            "scheduled_transition_soon": scheduled_transition_soon,
            "render_state": render_state,
            "render_completion_visible": render_completion_visible,
            "render_ack_delay_ms": render_ack_delay_ms,
            "render_intent_matches": render_intent_matches,
            "next_request_id": secure_random.token_urlsafe(18),
            "render_phases": phases,
            "RenderPhase": RenderPhase,
            "next_change": rotation_label(settings, automatic_next.due_at, current),
            "schedule_summary": (
                f"Every {rotation_interval_label(settings.frame.rotation_seconds)}"
                if settings.frame.schedule_mode == ScheduleMode.INTERVAL
                else f"Daily at {settings.frame.daily_time}"
                if settings.frame.schedule_mode == ScheduleMode.DAILY
                else ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][
                    settings.frame.weekly_day
                ]
                + f" at {settings.frame.weekly_time}"
            ),
            "source_name": "Demo library" if is_demo else settings.provider.kind.value.title(),
            "source_detail": (
                "Demo photos" if is_demo else str(settings.provider.server_url or "Not configured")
            ),
            "notice": notice,
            "error": error,
            "demo_mode": is_demo,
            "app_version": __version__,
            "schedule_order": (
                "Shuffle" if settings.frame.photo_order == PhotoOrder.SHUFFLE else "Album order"
            ),
            "network_summary": (
                f"{'This device only' if settings.network.access == NetworkAccess.DEVICE_ONLY else 'Local network'}"
                f" · {settings.network.protocol.value.upper()} · {settings.network.port}"
            ),
            "network_address": settings.network.display_address,
            "display_summary": (
                (
                    f"Every {rotation_interval_label(settings.frame.rotation_seconds)}"
                    if settings.frame.schedule_mode == ScheduleMode.INTERVAL
                    else f"Daily at {settings.frame.daily_time}"
                    if settings.frame.schedule_mode == ScheduleMode.DAILY
                    else f"Weekly at {settings.frame.weekly_time}"
                )
                + " · "
                f"{'Shuffle' if settings.frame.photo_order == PhotoOrder.SHUFFLE else 'In album order'}"
                f" · {settings.frame.orientation.value.title()}"
            ),
        }

    def requested_view(request: Request) -> str:
        if request.url.path == "/photo/replay":
            return "photos"
        candidate = request.headers.get("x-photoframe-view") or request.query_params.get("view")
        return candidate if candidate in {"frame", "photos"} else "frame"

    def workspace(
        request: Request, notice: str | None = None, error: str | None = None
    ) -> HTMLResponse:
        section = request.headers.get("x-settings-section") or request.query_params.get("section")
        button_post = request.url.path == "/hardware/buttons"
        if button_post:
            section = "hardware"
        view = requested_view(request)
        if section in {"provider", "hardware", "advanced"}:
            settings = repository.load()
            context = {
                "settings": settings,
                "notice": None if button_post else notice,
                "error": None if button_post else error,
                "button_status": runtime.button_status(),
                "button_assignments": settings.device.buttons.model_dump(mode="json"),
                "button_actions": {
                    ButtonAction.NEXT: "Next photo",
                    ButtonAction.PREVIOUS: "Previous photo",
                    ButtonAction.RANDOM: "Random photo",
                    ButtonAction.OFF: "Off",
                },
                "button_notice": notice if button_post else None,
                "button_error": error if button_post else None,
                "credential_saved": secrets.exists(),
                "demo_mode": is_demo,
                "network_address": settings.network.display_address,
                "network_summary": (
                    f"{'This device only' if settings.network.access == NetworkAccess.DEVICE_ONLY else 'Local network'}"
                    f" · {settings.network.protocol.value.upper()} · {settings.network.port}"
                ),
                "diagnostic_events": runtime.diagnostics.recent(),
                "diagnostic_storage_error": runtime.diagnostics.storage_error,
            }
        else:
            context = workspace_context(request, notice=notice, error=error)
        context["settings_section"] = (
            section if section in {"provider", "hardware", "advanced"} else None
        )
        context["view"] = view
        context["thumbnail_revision"] = getattr(app.state, "thumbnail_revision", "")
        return templates.TemplateResponse(
            request,
            "_workspace.html",
            context,
            headers={"Cache-Control": "no-store"} if section == "advanced" else None,
        )

    def render_operation_id(request: Request) -> str | None:
        value = request.headers.get("x-photoframe-render-intent")
        try:
            return str(UUID(value)) if value else None
        except ValueError:
            return None

    @app.get("/", response_class=HTMLResponse)
    @app.get("/photos", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        settings = repository.load()
        view = "photos" if request.url.path == "/photos" else "frame"
        current = datetime.now(UTC)
        occurrence = next_occurrence(settings.frame, settings.device.timezone, current)
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "initial_settings": settings,
                "initial_next_change": rotation_label(settings, occurrence.due_at, current),
                "view": view,
                "version": __version__,
            },
            headers={
                "Referrer-Policy": "same-origin",
                "Content-Security-Policy": (
                    f"{MAP_CONNECTION_POLICY}; img-src 'self' data: blob: {MAP_TILE_ORIGIN}; "
                    "worker-src 'self'"
                ),
            }
            if view == "frame"
            else None,
        )

    @app.get("/ui/showcase", response_class=HTMLResponse)
    def ui_showcase(request: Request, theme: str = "photoframe-light") -> HTMLResponse:
        chosen = theme if theme in {"photoframe-light", "photoframe-dark"} else "photoframe-light"
        return templates.TemplateResponse(request, "showcase.html", {"theme": chosen})

    @app.get("/settings", response_class=HTMLResponse)
    @app.get("/settings/{section}", response_class=HTMLResponse)
    def settings_page(request: Request, section: str = "provider") -> HTMLResponse:
        titles = {
            "updates": "Software updates",
            "provider": "Photo provider",
            "hardware": "Display hardware",
            "advanced": "Advanced & recovery",
        }
        if section not in titles:
            raise HTTPException(status_code=404)
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "settings_section": section,
                "settings_title": titles[section],
                "version": __version__,
            },
        )

    @app.get("/partials/workspace", response_class=HTMLResponse)
    def workspace_partial(request: Request) -> HTMLResponse:
        return workspace(request)

    @app.get("/partials/diagnostics", response_class=HTMLResponse)
    def diagnostics_partial(request: Request, level: str = "all") -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "_diagnostics.html",
            {
                "diagnostic_events": runtime.diagnostics.recent(failures_only=level == "errors"),
                "diagnostic_storage_error": runtime.diagnostics.storage_error,
                "diagnostic_level": "errors" if level == "errors" else "all",
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/diagnostics/download")
    def diagnostics_download() -> Response:
        return Response(
            runtime.diagnostics.text(),
            media_type="text/plain",
            headers={
                "Content-Disposition": 'attachment; filename="photoframe-diagnostics.txt"',
                "Cache-Control": "no-store",
            },
        )

    def frame_status(request: Request, *, hold_error: str | None = None) -> HTMLResponse:
        context = workspace_context(request)
        context["hold_error"] = hold_error
        return templates.TemplateResponse(
            request,
            "_frame_status.html",
            context,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/partials/frame-status", response_class=HTMLResponse)
    def frame_status_partial(request: Request) -> HTMLResponse:
        return frame_status(request)

    @app.post("/photo/hold", response_class=HTMLResponse)
    async def hold_photo(request: Request) -> HTMLResponse:
        form = await request.form()
        try:
            await run_in_threadpool(
                configuration.hold_photo,
                str(form.get("revision", "")),
                str(form.get("duration", "")),
                str(form.get("resume_at", "")),
                str(form.get("timezone", "")),
            )
        except ValueError as exc:
            return HTMLResponse(
                escape(str(exc)),
                headers={"HX-Retarget": "#photo-hold-error", "HX-Reswap": "innerHTML"},
            )
        response = await run_in_threadpool(frame_status, request)
        response.headers["HX-Trigger-After-Settle"] = "photoHoldChanged"
        return response

    @app.post("/photo/resume", response_class=HTMLResponse)
    async def resume_rotation(request: Request) -> HTMLResponse:
        form = await request.form()
        error = None
        try:
            await run_in_threadpool(configuration.resume_rotation, str(form.get("started_at", "")))
        except ValueError as exc:
            error = str(exc)
        response = await run_in_threadpool(frame_status, request, hold_error=error)
        response.headers["HX-Trigger-After-Settle"] = "photoHoldChanged"
        return response

    @app.get("/partials/photo-details", response_class=HTMLResponse)
    def photo_details(request: Request, revision: str) -> HTMLResponse:
        headers = {"Cache-Control": "no-store"}
        settings = repository.load()
        snapshot = runtime.displayed_snapshot(settings)
        if not snapshot or snapshot.revision != revision:
            return HTMLResponse(
                "The frame changed. Open Photo details again.", status_code=409, headers=headers
            )
        photo = snapshot.photo
        metadata = photo.metadata
        return templates.TemplateResponse(
            request,
            "_photo_details.html",
            {
                "photo": photo,
                "show_photo_location": settings.frame.show_photo_location,
                "photo_date_label": photo_date_label(metadata.photo_date if metadata else None),
                "photo_time_label": (
                    metadata.photo_time.strftime("%H:%M")
                    if metadata and metadata.photo_time is not None
                    else None
                ),
            },
            headers=headers,
        )

    @app.get("/partials/render-status", response_class=HTMLResponse)
    def render_status_partial(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request, "_render_status.html", workspace_context(request)
        )

    @app.post("/connection", response_class=HTMLResponse)
    async def save_connection(request: Request) -> HTMLResponse:
        try:
            form = ConnectionForm.parse(await request.form())
            message = await run_in_threadpool(configuration.save_connection, form)
            return await run_in_threadpool(workspace, request, notice=message)
        except Exception as exc:
            return await run_in_threadpool(workspace, request, error=str(exc))

    @app.post("/albums/refresh", response_class=HTMLResponse)
    def refresh_albums(request: Request) -> HTMLResponse:
        try:
            return workspace(request, notice=configuration.refresh_albums())
        except Exception as exc:
            return workspace(request, error=str(exc))

    @app.post("/album/refresh", response_class=HTMLResponse)
    def refresh_current_album(request: Request) -> HTMLResponse:
        try:
            notice = configuration.refresh_current_album()
            app.state.thumbnail_revision = secure_random.token_hex(8)
            return workspace(request, notice=notice)
        except (ProviderError, ValueError, RuntimeError) as exc:
            return workspace(request, error=str(exc))

    @app.post("/hardware/buttons", response_class=HTMLResponse)
    async def save_buttons(request: Request) -> HTMLResponse:
        form = await request.form()
        try:
            assignments = ButtonAssignments.model_validate(
                {letter: form.get(f"button_{letter}") for letter in ButtonAssignments.model_fields}
            )
        except ValueError:
            return workspace(request, error="Choose a valid action for every button.")
        notice = await run_in_threadpool(configuration.save_buttons, assignments)
        return await run_in_threadpool(workspace, request, notice=notice)

    @app.post("/hardware", response_class=HTMLResponse)
    async def save_hardware(request: Request) -> HTMLResponse:
        try:
            form = HardwareForm.parse(await request.form())
            notice = await run_in_threadpool(configuration.save_hardware, form)
            return await run_in_threadpool(workspace, request, notice=notice)
        except (ValueError, RuntimeError) as exc:
            return await run_in_threadpool(workspace, request, error=str(exc))

    @app.post("/album/select", response_class=HTMLResponse)
    async def select_album(request: Request) -> HTMLResponse:
        try:
            form = await request.form()
            ids = [str(value).strip() for value in form.getlist("album_id")]
            notice = await run_in_threadpool(configuration.select_album, ids)
            return await run_in_threadpool(workspace, request, notice=notice)
        except Exception as exc:
            return workspace(request, error=str(exc))

    @app.post("/api/album/select")
    async def start_album_change(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError("Choose an album from the loaded list")
            ids = payload.get("album_ids", [payload.get("album_id")])
            if not isinstance(ids, list) or not all(isinstance(value, str) for value in ids):
                raise ValueError("Choose albums from the loaded list")
            state = album_change.start(ids)
        except ValueError as exc:
            return JSONResponse({"message": str(exc)}, status_code=409)
        return JSONResponse(state, status_code=202)

    @app.post("/api/album/cancel")
    async def cancel_album_load(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse({"message": "Send an album operation identifier"}, status_code=400)
        job_id = payload.get("id") if isinstance(payload, dict) else None
        if not isinstance(job_id, str):
            return JSONResponse({"message": "Choose an active album operation"}, status_code=400)
        if not album_change.cancel(job_id) and not runtime.cancel_library_load(job_id):
            return JSONResponse(
                {"message": "This album operation has already changed; refresh its status"},
                status_code=409,
            )
        return JSONResponse({"message": "Cancellation requested"}, status_code=202)

    @app.post("/api/album/refresh")
    def start_album_refresh() -> JSONResponse:
        try:
            album_id = repository.load().frame.album_ids
            if not album_id:
                raise ValueError("Choose an album before refreshing its photos")
            state = album_change.start(album_id, refresh=True)
            # A new revision is safe before preparation completes: catalog and
            # settings remain atomic, and cached failures can be retried.
            app.state.thumbnail_revision = secure_random.token_hex(8)
        except ValueError as exc:
            return JSONResponse({"message": str(exc)}, status_code=409)
        return JSONResponse(state, status_code=202)

    @app.get("/api/activity")
    def activity_status() -> JSONResponse:
        state = configuration.current_render_state()
        return JSONResponse(
            jsonable_encoder(
                {
                    "album": album_change.snapshot(),
                    "library": runtime.library_load_snapshot(),
                    "render": {**state.model_dump(), "active": state.active},
                }
            )
        )

    @app.post("/workflow", response_class=HTMLResponse)
    async def save_workflow(request: Request) -> HTMLResponse:
        try:
            form = WorkflowForm.parse(await request.form(), saved_frame=repository.load().frame)
            notice = await run_in_threadpool(configuration.save_workflow, form)
            return await run_in_threadpool(workspace, request, notice=notice)
        except Exception as exc:
            return await run_in_threadpool(workspace, request, error=str(exc))

    @app.post("/photo/default-layout", response_class=HTMLResponse)
    async def save_default_layout(request: Request) -> HTMLResponse:
        try:
            form = await request.form()
            framing = PhotoFraming.model_validate(dict(form))
            notice = await run_in_threadpool(configuration.save_default_framing, framing)
            return await run_in_threadpool(workspace, request, notice=notice)
        except (ValueError, RuntimeError) as exc:
            return await run_in_threadpool(workspace, request, error=str(exc))

    @app.post("/photo/layouts/all", response_class=HTMLResponse)
    async def apply_all_layouts(request: Request) -> HTMLResponse:
        try:
            framing = PhotoFraming.model_validate(dict(await request.form()))
            notice = await run_in_threadpool(configuration.apply_layout_to_all, framing)
            return await run_in_threadpool(workspace, request, notice=notice)
        except (ValueError, RuntimeError) as exc:
            return await run_in_threadpool(workspace, request, error=str(exc))

    @app.post("/network", response_class=HTMLResponse)
    async def save_network(request: Request, background_tasks: BackgroundTasks) -> HTMLResponse:
        try:
            result = configuration.save_network(
                NetworkForm.parse(await request.form()), can_restart=restart_callback is not None
            )
            if result.restart_required and restart_callback:
                background_tasks.add_task(restart_callback)
            return workspace(request, notice=result.message)
        except (OSError, ValueError) as exc:
            return workspace(request, error=f"Network settings were not saved: {exc}")

    @app.post("/photo/preview", response_class=HTMLResponse)
    async def preview_photo(request: Request) -> HTMLResponse:
        try:
            form = PhotoForm.parse(await request.form())
            await run_in_threadpool(configuration.preview_photo, form.photo_id)
            return await run_in_threadpool(workspace, request)
        except (ValueError, ProviderError, RuntimeError) as exc:
            return await run_in_threadpool(workspace, request, error=str(exc))

    @app.post("/photo/framing", response_class=HTMLResponse)
    async def save_photo_framing(request: Request) -> HTMLResponse:
        try:
            form = await request.form()
            framing = PhotoFraming.model_validate(dict(form))
            notice = await run_in_threadpool(
                configuration.save_framing, str(form.get("photo_id", "")), framing
            )
            return await run_in_threadpool(workspace, request, notice=notice)
        except (ValueError, ProviderError, RuntimeError) as exc:
            return await run_in_threadpool(workspace, request, error=str(exc))

    @app.post("/photo/hide", response_class=HTMLResponse)
    @app.post("/photo/unhide", response_class=HTMLResponse)
    async def hide_photo(request: Request) -> HTMLResponse:
        try:
            form = PhotoForm.parse(await request.form())
            notice = await run_in_threadpool(
                configuration.set_hidden, form.photo_id, request.url.path == "/photo/hide"
            )
            context = await run_in_threadpool(workspace_context, request, notice=notice)
            context["just_hidden_photo"] = (
                runtime.photo(form.photo_id) if request.url.path == "/photo/hide" else None
            )
            context["view"] = requested_view(request)
            context["thumbnail_revision"] = getattr(app.state, "thumbnail_revision", "")
            return templates.TemplateResponse(request, "_workspace.html", context)
        except (ValueError, ProviderError, RuntimeError) as exc:
            return await run_in_threadpool(workspace, request, error=str(exc))

    @app.get("/photos/displayed")
    def displayed_snapshot(revision: str | None = None) -> Response:
        png = runtime.displayed_snapshot_png(revision)
        if png is None:
            return Response(status_code=404)
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/photo/information", response_class=HTMLResponse)
    async def save_photo_information(request: Request) -> HTMLResponse:
        form = await request.form()
        location_enabled = form.get("show_photo_location") == "on"
        await run_in_threadpool(
            repository.update,
            lambda settings: setattr(settings.frame, "show_photo_location", location_enabled),
        )
        message = "Photo locations are shown" if location_enabled else "Photo locations are hidden"
        return await run_in_threadpool(workspace, request, notice=message)

    @app.get("/photos/{photo_id}/prepared")
    def prepared_photo(
        photo_id: str, fit_mode: str | None = None, matte: str | None = None
    ) -> Response:
        try:
            scope = repository.load().frame.photo_scope
            configuration.require_browsable(photo_id)
            saved = repository.load().frame.preference(photo_id)
            framing = PhotoFraming(fit_mode=fit_mode or saved.fit_mode, matte=matte or saved.matte)
            image = runtime.prepare_photo(photo_id, framing, preview=True)
            try:
                output = BytesIO()
                image.info.clear()
                image.save(output, format="PNG")
                if scope != repository.load().frame.photo_scope:
                    return Response(status_code=404)
                configuration.require_browsable(photo_id)
                return Response(
                    output.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"}
                )
            finally:
                image.close()
        except (ValueError, ProviderError, RuntimeError) as exc:
            return Response(str(exc), status_code=422, media_type="text/plain")

    @app.post("/photo/preview/clear", response_class=HTMLResponse)
    def clear_preview(request: Request) -> HTMLResponse:
        configuration.clear_preview()
        return workspace(request)

    @app.post("/photo/start", response_class=HTMLResponse)
    async def start_photo(request: Request) -> HTMLResponse:
        try:
            form = PhotoForm.parse(await request.form())
            return workspace(request, notice=configuration.start_from_photo(form.photo_id))
        except ValueError as exc:
            return workspace(request, error=str(exc))

    @app.post("/reset", response_class=HTMLResponse)
    def reset_photoframe(request: Request, background_tasks: BackgroundTasks) -> HTMLResponse:
        try:
            result = configuration.reset(can_restart=restart_callback is not None)
            response = workspace(request, notice=result.message)
            if result.restart_required and restart_callback:
                background_tasks.add_task(restart_callback)
            return response
        except ResetIncompleteError as exc:
            return workspace(request, error=str(exc))
        except ValueError as exc:
            if str(exc) == "Photoframe reset is already in progress":
                return workspace(request, error=str(exc))
            return workspace(request, error=f"Photoframe could not be reset: {exc}")
        except (OSError, RuntimeError) as exc:
            return workspace(request, error=f"Photoframe could not be reset: {exc}")

    @app.post("/render/start", response_class=HTMLResponse)
    def render_start(request: Request) -> HTMLResponse:
        try:
            configuration.start_render(operation_id=render_operation_id(request))
        except (ValueError, ProviderError, RuntimeError) as exc:
            return workspace(request, error=str(exc))
        return workspace(request)

    @app.get("/history/{event_id}/thumbnail")
    def history_thumbnail(event_id: str) -> Response:
        try:
            return Response(
                runtime.history_thumbnail(event_id),
                media_type="image/jpeg",
                headers={"Cache-Control": "private, no-store"},
            )
        except (ValueError, OSError):
            return Response(status_code=404)

    @app.post("/photo/replay", response_class=HTMLResponse)
    async def replay_photo(request: Request) -> HTMLResponse:
        form = await request.form()
        try:
            await run_in_threadpool(
                configuration.replay, str(form.get("event_id", "")), render_operation_id(request)
            )
            return await run_in_threadpool(workspace, request, notice="Showing this photo again")
        except (ValueError, RuntimeError, OSError) as exc:
            return await run_in_threadpool(workspace, request, error=str(exc))

    @app.post("/photo/next", response_class=HTMLResponse)
    async def next_photo_now(request: Request) -> HTMLResponse:
        try:
            form = NextPhotoForm.parse(await request.form())
            notice = await run_in_threadpool(
                configuration.start_next_photo,
                form.request_id,
                operation_id=render_operation_id(request),
            )
            return await run_in_threadpool(workspace, request, notice=notice)
        except (ValueError, ProviderError, RuntimeError) as exc:
            return workspace(request, error=str(exc))

    @app.post("/schedule/preview", response_class=HTMLResponse)
    async def schedule_preview(request: Request) -> HTMLResponse:
        try:
            form = await request.form()
            settings = repository.load()
            frame = settings.frame.model_copy(deep=True)
            frame.schedule_mode = ScheduleMode(str(form.get("schedule_mode", "interval")))
            frame.rotation_seconds = parse_rotation_seconds(
                form, default=settings.frame.rotation_seconds
            )
            frame.daily_time = str(form.get("daily_time", "03:00"))
            frame.weekly_day = int(str(form.get("weekly_day", "0")))
            frame.weekly_time = str(form.get("weekly_time", "03:00"))
            current = datetime.now(UTC)
            occurrence = next_occurrence(frame, settings.device.timezone, current)
            return HTMLResponse(rotation_label(settings, occurrence.due_at, current))
        except ClientDisconnect:
            # Navigating away or changing inputs can cancel an in-flight preview.
            return HTMLResponse(status_code=204)
        except (TypeError, ValueError):
            return HTMLResponse("Check the schedule values.", status_code=422)

    @app.post("/render/reset", response_class=HTMLResponse)
    def render_reset(request: Request) -> HTMLResponse:
        configuration.reset_render()
        return workspace(request)

    @app.post("/render/dismiss", response_class=HTMLResponse)
    def render_dismiss() -> HTMLResponse:
        configuration.dismiss_render()
        return HTMLResponse("")

    thumbnail_slots = BoundedSemaphore(2)

    @app.get("/thumbnail/{photo_id}")
    def thumbnail(
        photo_id: str, size: Literal["thumbnail", "preview"] = "thumbnail", cover: str | None = None
    ) -> Response:
        def authorised_scope() -> str | None:
            settings, albums, photos = runtime.workspace_snapshot()
            if not settings.verification.ok:
                return None
            if cover:
                allowed = size == "thumbnail" and any(
                    album.id == cover and album.thumbnail_asset_id == photo_id for album in albums
                )
            else:
                allowed = any(photo.id == photo_id for photo in photos)
            return settings.frame.photo_scope if allowed else None

        scope = authorised_scope()
        if not scope:
            return Response(status_code=404)
        if not thumbnail_slots.acquire(timeout=10):
            return Response(status_code=503)
        try:
            if runtime.offline:
                content, media_type = runtime.offline_rendition(photo_id, preview=size == "preview")
            else:
                provider = runtime.provider()
                content, media_type = (
                    provider.render_preview(photo_id)
                    if size == "preview"
                    else provider.thumbnail(photo_id)
                )
                if provider is not runtime.demo_provider:
                    with runtime.image_decode():
                        content, media_type = public_rendition(content)
            if scope != authorised_scope():
                return Response(status_code=404)
            return Response(
                content, media_type=media_type, headers={"Cache-Control": "private, no-store"}
            )
        except AccessDenied:
            runtime.deny_access(scope)
            return Response(status_code=404)
        except (ProviderError, ImageProcessingError):
            return Response("Photo unavailable", status_code=502, media_type="text/plain")

        finally:
            thumbnail_slots.release()

    @app.get("/health/live")
    @app.head("/health/live")
    def liveness() -> JSONResponse:
        return JSONResponse(
            {"status": "alive", "version": __version__},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/health")
    @app.head("/health")
    def health() -> JSONResponse:
        # Uptime Kuma can use the HTTP code, while the JSON body gives an
        # operator the retry, cache, and stale-health context.
        settings = repository.load()
        body, healthy = health_payload(settings, version=__version__)
        return JSONResponse(
            jsonable_encoder(body),
            status_code=200 if healthy else 503,
            headers={"Cache-Control": "no-store"},
        )

    return app


app = create_app()
