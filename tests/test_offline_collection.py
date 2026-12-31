"""Simulated panel, real settings/catalogue/cache files, deterministic worker ticks."""

from datetime import UTC, datetime, timedelta
from io import BytesIO
from threading import Event
from time import monotonic

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photoframe.models import (
    Album,
    AppSettings,
    DisplayDriver,
    Photo,
    PhotoFraming,
    PhotoMetadata,
    PhotoOrder,
    ScheduleMode,
    ShuffleMode,
)
from photoframe.providers import AccessDenied, ProviderError
from photoframe.services.configuration import ConfigurationService
from photoframe.settings import SettingsRepository
from photoframe.web import create_app


class Library:
    def __init__(self):
        self.albums = {"a": list("abcd"), "b": list("bcdefg"), "c": ["x", "y"]}
        self.failure: ProviderError | None = None
        self.requests = []
        buffer = BytesIO()
        with Image.new("RGB", (24, 12), "blue") as image:
            image.save(buffer, "JPEG")
        self.source = buffer.getvalue()

    def validate_connection(self):
        return "Connected"

    def list_albums(self):
        return [Album(id=key, name=key) for key in self.albums]

    def list_photos(self, album_id):
        self.requests.append(album_id)
        if self.failure:
            raise self.failure
        return [
            Photo(
                id=key,
                filename="holiday.jpg",
                metadata=PhotoMetadata(place="Private", latitude=45, longitude=30),
            )
            for key in self.albums[album_id]
        ]

    def original(self, photo_id):
        self.requests.append(photo_id)
        if self.failure:
            raise self.failure
        return self.source, "image/jpeg"

    thumbnail = render_preview = original


class Panel:
    def __init__(self):
        self.calls = 0

    def show(self, image):
        assert image.size == (64, 32)
        self.calls += 1


def application(directory, library):
    app = create_app(directory, lambda _: library)
    runtime = app.state.runtime
    runtime.display = Panel()
    service = ConfigurationService(runtime.repository, runtime.secrets, runtime, directory)
    return runtime, service, TestClient(app, headers={"Origin": "http://testserver"})


def setup(directory, library):
    settings = AppSettings()
    settings.device.display_driver = DisplayDriver.MOCK
    settings.device.set_display_size(64, 32)
    settings.verification.ok = True
    settings.frame.schedule_mode = ScheduleMode.INTERVAL
    settings.frame.rotation_seconds = 30
    settings.frame.schedule_anchor = datetime(2026, 1, 1, tzinfo=UTC)
    settings.frame.photo_order = PhotoOrder.SHUFFLE
    settings.frame.shuffle_seed = 42
    settings.frame.shuffle_mode = ShuffleMode.ALBUM
    settings.refresh.cache_prefetch_count = 4
    settings.refresh.retry_seconds = 180
    SettingsRepository(directory).save(settings)
    runtime, service, client = application(directory, library)
    runtime.refresh_albums()
    service.select_album(["a", "b"])
    return runtime, service, client


def tick(runtime, slot):
    anchor = runtime.repository.load().frame.schedule_anchor
    runtime.refresh_lifecycle(anchor + timedelta(seconds=slot * 30))
    deadline = monotonic() + 5
    while runtime.renderer.hardware_busy:
        assert monotonic() < deadline
        Event().wait(0.005)
    return runtime.repository.load().refresh_status


def test_online_stop_offline_restart_eviction_and_recovery(tmp_path):
    library = Library()
    runtime, service, client = setup(tmp_path, library)
    assert runtime.cache_stats().files == 4
    service.save_framing("b", PhotoFraming(fit_mode="fit", matte="blur"))
    service.set_hidden("g", True)
    (catalog,) = tmp_path.glob("catalog-*.json")
    assert b"Private" not in catalog.read_bytes() and b"latitude" not in catalog.read_bytes()
    assert not catalog.stat().st_mode & 0o077
    stamp = catalog.stat().st_mtime_ns
    first = tick(runtime, 1)
    assert len(first.history) == 1 and len(first.rotation.albums.seen) == 1
    assert stamp == catalog.stat().st_mtime_ns
    client.close()
    del runtime, service, client

    library.failure = ProviderError("offline")
    library.requests.clear()
    runtime, _service, client = application(tmp_path, library)
    assert runtime.offline and len(runtime.photos) == 7
    assert client.get("/partials/workspace").status_code == 200
    assert client.get("/thumbnail/a").status_code == 200
    assert library.requests == []
    assert tick(runtime, 1).rotation == first.rotation
    assert library.requests == ["a"]
    state = tick(runtime, 2)
    assert len(state.rotation.albums.seen) == 2
    assert state.last_rendered_photo_id != first.last_rendered_photo_id
    runtime.cache._file(runtime._cache_key("a")).unlink()
    runtime.cache._file(runtime._cache_key("b")).write_bytes(b"damaged")
    for slot in (3, 4, 5, 6):
        state = tick(runtime, slot)
        assert state.history[0].photo_id in {"c", "d"}
        assert state.history[0].photo_id != state.history[1].photo_id
    assert len(state.history) == 6 and library.requests == ["a"]
    assert "2 available offline" in client.get("/partials/frame-status").text
    assert "unavailable offline" in client.post("/photo/preview", data={"photo_id": "a"}).text
    library.failure = None
    library.albums = {"a": list("bh"), "b": list("bgdi")}
    state = tick(runtime, 10)
    assert not runtime.offline and state.last_error is None
    assert len(state.history) == 7
    assert tick(runtime, 10).history == state.history
    assert runtime.display.calls == 6
    assert len(runtime.photos) == 5 and runtime.photo("b").album_ids == ["a", "b"]
    assert runtime.photo("c") is None and client.get("/thumbnail/c").status_code == 404
    assert runtime.cache.intact(runtime._cache_key("b"))
    frame = runtime.repository.load().frame
    assert frame.preference("g").hidden and frame.preference("b").matte == "blur"
    assert runtime.offline_ids(frame, runtime.photos) == set("bhdi")
    assert len(list(tmp_path.glob("catalog-*.json"))) == 1


def test_catalog_damage_and_empty_authoritative_refresh(tmp_path):
    library = Library()
    runtime, _, _ = setup(tmp_path, library)
    (catalog,) = tmp_path.glob("catalog-*.json")
    catalog.write_bytes(b"{}")
    runtime, service, client = application(tmp_path, library)
    assert not runtime.photos
    assert "damaged" in client.get("/partials/workspace").text
    tick(runtime, 0)
    assert len(runtime.photos) == 7
    library.albums = {"a": [], "b": []}
    service.refresh_current_album()
    assert not runtime.photos
    assert "waiting for a usable photo" in client.get("/partials/frame-status").text
    again, _, _ = application(tmp_path, library)
    assert not again.photos and not again.catalog_error


def test_access_revocation_and_reset_clear_history_and_catalog(tmp_path):
    library = Library()
    runtime, service, client = setup(tmp_path, library)
    assert tick(runtime, 1).history
    library.failure = AccessDenied("access denied")
    with pytest.raises(AccessDenied):
        service.refresh_current_album()
    assert not runtime.photos and not runtime.repository.load().refresh_status.history
    assert not list(tmp_path.glob("catalog-*.json")) and not runtime.cache.stats().files
    assert client.get("/thumbnail/b").status_code == 404
    assert not runtime.restore_catalog()
    library.failure = None
    runtime.refresh_albums()
    service.select_album(["a", "b"])
    assert list(tmp_path.glob("catalog-*.json"))
    service.reset(can_restart=False)
    assert not runtime.photos and not list(tmp_path.glob("catalog-*.json"))
    assert not runtime.restore_catalog()


def test_failed_publication_and_full_cache_do_not_evict_the_working_set(tmp_path, monkeypatch):
    library = Library()
    runtime, service, _ = setup(tmp_path, library)
    before = runtime.repository.load()
    old = runtime.offline_ids(before.frame, runtime.photos)
    monkeypatch.setattr(runtime.cache, "set_max_bytes", lambda _: None)
    runtime.cache.max_bytes = runtime.cache.stats().bytes

    def fail(*args, **kwargs):
        raise OSError("no space")

    monkeypatch.setattr("photoframe.services.catalog.atomic_write", fail)
    with pytest.raises(OSError, match="no space"):
        service.select_album(["c"])
    assert runtime.repository.load() == before
    assert runtime.offline_ids(before.frame, runtime.photos) == old
    assert runtime.cache.stats().bytes == runtime.cache.max_bytes
    assert runtime.restore_catalog() and runtime.photo("b")


def test_full_cache_switch_refills_only_after_commit(tmp_path, monkeypatch):
    library = Library()
    runtime, service, _ = setup(tmp_path, library)
    monkeypatch.setattr(runtime.cache, "set_max_bytes", lambda _: None)
    runtime.cache.max_bytes = runtime.cache.stats().bytes
    service.select_album(["c"])
    assert runtime.offline_ids(runtime.repository.load().frame, runtime.photos) == {"x", "y"}
    assert runtime.cache.stats().files == 2


def test_delayed_thumbnail_cannot_survive_refresh(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    library = Library()
    runtime, service, client = setup(tmp_path, library)
    entered, release = Event(), Event()

    def blocked(key):
        entered.set()
        assert release.wait(5)
        return library.original(key)

    monkeypatch.setattr(library, "thumbnail", blocked)
    with ThreadPoolExecutor() as pool:
        response = pool.submit(client.get, "/thumbnail/a")
        assert entered.wait(5)
        try:
            library.albums["a"].remove("a")
            service.refresh_current_album()
        finally:
            release.set()
        assert response.result(5).status_code == 404
    assert not runtime.photo("a")


def complete_manual(runtime):
    started = runtime.renderer.snapshot().started_at
    assert started
    for _ in range(3):
        runtime.renderer.update(runtime.repository.load().device, started + timedelta(seconds=30))


def test_successful_history_bounded_private_and_replay_revalidated(tmp_path):
    library = Library()
    runtime, service, client = setup(tmp_path, library)
    runtime.display = None
    service.preview_photo("a")
    assert not runtime.repository.load().refresh_status.history
    ids = []
    for i in range(52):
        service.preview_photo("a" if i % 2 else "b")
        service.start_render()
        complete_manual(runtime)
        event = runtime.repository.load().refresh_status.history[0]
        ids.insert(0, event.id)
    status = runtime.repository.load().refresh_status
    assert [event.id for event in status.history] == ids[:50]
    assert len(list((tmp_path / "display-history").glob("*.jpg"))) == 50
    assert client.get(f"/history/{ids[-1]}/thumbnail").status_code == 404
    assert "holiday.jpg" not in client.get("/diagnostics/download").text
    service.hold_photo(status.display_snapshot_token, "manual", "", "Europe/London")
    runtime.repository.update(lambda s: s.device.set_display_size(64, 64))
    service.save_framing("a", PhotoFraming(fit_mode="fit", matte="white"))
    runtime, service, client = application(tmp_path, library)
    runtime.display = None
    response = client.get("/partials/workspace?view=photos&recent=1")
    assert response.text.count("data-display-event=") == 50
    assert response.text.index(ids[0]) < response.text.index(ids[1])
    assert "Europe/London" in response.text
    replay = {"event_id": ids[0]}
    assert (
        client.post(
            "/photo/replay", data=replay, headers={"Origin": "https://other.example"}
        ).status_code
        == 403
    )
    assert "Showing this photo again" in client.post("/photo/replay", data=replay).text
    assert runtime.prepared_image.getpixel((0, 0)) == (255, 255, 255)
    complete_manual(runtime)
    after = runtime.repository.load().refresh_status
    assert after.history[1:] == status.history[:49] and after.history[0].photo_id == "a"
    assert (
        after.rotation == status.rotation
        and after.photo_hold
        and after.photo_hold.active(datetime.now(UTC))
    )
    thumb = f"/history/{ids[0]}/thumbnail"
    assert client.get(thumb).status_code == 200
    runtime.cache._file(runtime._cache_key("a")).unlink()
    assert "Unavailable offline" in client.get("/partials/workspace?view=photos&recent=1").text
    assert "unavailable offline" in client.post("/photo/replay", data=replay).text
    assert client.get(thumb).status_code == 200
    service.set_hidden("a", True)
    assert ids[0] not in client.get("/partials/workspace?view=photos&recent=1").text
    assert client.get(thumb).status_code == 404
    assert "no longer available" in client.post("/photo/replay", data=replay).text
    service.set_hidden("a", False)
    library.albums["a"].remove("a")
    service.refresh_current_album()
    assert client.get(thumb).status_code == 404
    assert "no longer available" in client.post("/photo/replay", data=replay).text
    assert runtime.repository.load().refresh_status.history == after.history
    service.reset(can_restart=False)
    assert not list((tmp_path / "display-history").glob("*.jpg"))


def test_gallery_filters_unknown_and_edits_preserve_position(tmp_path):
    library = Library()
    library.albums["a"] = [f"photo-{index:03}" for index in range(75)]
    runtime, _service, client = setup(tmp_path, library)
    headers = {
        "HX-Current-URL": "http://testserver/photos?album=a&page=2",
        "X-Photoframe-View": "photos",
    }
    body = client.get("/partials/workspace", headers=headers).text
    assert "Page 2 of 3" in body and "Unknown date" in body
    assert body.count("data-gallery-photo=") == 36
    assert 'data-gallery-photo="photo-074"' not in body
    assert 'data-gallery-photo="photo-036"' in body
    assert 'data-gallery-photo="photo-035"' not in body
    assert 'data-gallery-photo="b"' not in body
    for path in ("preview", "framing", "hide", "unhide"):
        body = client.post(
            f"/photo/{path}",
            data={"photo_id": "photo-036", "fit_mode": "fit", "matte": "blur"},
            headers=headers,
        ).text
        assert "Page 2 of 3" in body
        assert 'value="a" selected' in body
        assert ('data-gallery-photo="photo-036"' in body) == (path != "hide")
    assert runtime.repository.load().frame.preference("photo-036").matte == "blur"
    body = client.get("/partials/workspace?view=photos&album=a&page=999").text
    assert "Page 3 of 3" in body and body.count("data-gallery-photo=") == 3


def test_connection_timeout_keeps_verified_replay_access(tmp_path, monkeypatch):
    from photoframe.web.forms import ConnectionForm

    library = Library()
    runtime, service, client = setup(tmp_path, library)
    form = ConnectionForm("https://immich.test", "")
    runtime.repository.update(lambda s: setattr(s.provider, "server_url", form.server_url))
    event = tick(runtime, 1).history[0]
    url = f"/history/{event.id}/thumbnail"

    def verify():
        raise ProviderError("temporarily unreachable")

    monkeypatch.setattr(library, "validate_connection", verify)
    with pytest.raises(ProviderError):
        service.save_connection(form)
    assert runtime.repository.load().verification.ok
    assert client.get(url).status_code == 200


def test_revoke_during_selection_prevents_stale_cache_refill(tmp_path, monkeypatch):
    from photoframe.services.album_load import AlbumLoadCancelled

    library = Library()
    runtime, service, _ = setup(tmp_path, library)
    original = library.list_photos
    generation = runtime.account_generation

    def revoke(album_id):
        photos = original(album_id)
        runtime.deny_access(runtime.repository.load().frame.photo_scope)
        return photos

    monkeypatch.setattr(library, "list_photos", revoke)
    with pytest.raises(AlbumLoadCancelled):
        service.select_album("c")
    runtime.refill_after_switch(original("c"), generation)
    assert runtime.cache.stats().files == 0
    assert not runtime.photos
    assert "x" not in library.requests and "y" not in library.requests


def test_bad_source_skipped_until_explicit_retry(tmp_path, monkeypatch):
    library = Library()
    runtime, service, _ = setup(tmp_path, library)
    runtime.cache.clear()
    original = library.original
    monkeypatch.setattr(library, "original", lambda _: (b"broken", "image/jpeg"))
    monkeypatch.setattr(library, "render_preview", library.original)
    settings = runtime.repository.load()
    first, _ = runtime.scheduled_candidate(settings, runtime.photos)
    failed = tick(runtime, 1)
    assert not failed.history and failed.rotation == settings.refresh_status.rotation
    assert runtime.known_unsupported(first.id)
    monkeypatch.setattr(library, "original", original)
    assert tick(runtime, 2).history[0].photo_id != first.id
    service.refresh_current_album()
    assert not runtime.known_unsupported(first.id)


def test_schedule_admission_excludes_changes_to_cursor(tmp_path):
    runtime, service, _ = setup(tmp_path, Library())
    runtime.set_preview("b")
    before = runtime.repository.load()
    runtime._lifecycle_inflight = True
    try:
        for action in (
            lambda: service.start_from_photo("a"),
            service.start_render,
            lambda: service.start_next_photo("race"),
        ):
            with pytest.raises(ValueError, match="busy"):
                action()
    finally:
        runtime._lifecycle_inflight = False
    assert runtime.repository.load() == before
    assert not runtime.renderer.snapshot().active


def test_web_edit_waits_for_short_startup_tick_but_button_does_not(tmp_path, monkeypatch):
    runtime, service, _ = setup(tmp_path, Library())
    runtime._lifecycle_inflight = True
    runtime._refresh_idle.clear()

    def finish_tick(timeout):
        assert 0 < timeout < 1
        runtime._lifecycle_inflight = False
        runtime._refresh_idle.set()
        return True

    monkeypatch.setattr(runtime._refresh_idle, "wait", finish_tick)
    with pytest.raises(ValueError, match="busy"):
        service.start_next_photo("press", cancelled=lambda: False)
    with runtime.interactive_operation():
        service.start_from_photo("a")
    assert runtime.repository.load().frame.starting_photo_id == "a"
