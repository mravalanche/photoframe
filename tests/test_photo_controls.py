from datetime import date, timedelta
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from photoframe.image_processing import prepare_for_display
from photoframe.models import Album, AppSettings, Photo, PhotoMetadata
from photoframe.persistence import atomic_write
from photoframe.web import create_app

PHOTOS_VIEW = {"X-Photoframe-View": "photos"}


class PhotoProvider:
    def validate_connection(self):
        return "Connected"

    def list_albums(self):
        return [Album(id="album", name="Test")]

    def list_photos(self, album_id):
        return [
            Photo(id="wide", filename="wide.jpg", width=120, height=80),
            Photo(id="tall", filename="tall.jpg", width=80, height=120),
        ]

    def original(self, photo_id):
        output = BytesIO()
        with Image.new("RGB", (80, 120) if photo_id == "tall" else (120, 80), "red") as image:
            image.save(output, "PNG")
        return output.getvalue(), "image/png"

    thumbnail = original
    render_preview = original


def frame(tmp_path):
    app = create_app(tmp_path, lambda _kind: PhotoProvider())
    runtime = app.state.runtime
    settings = runtime.repository.load()
    settings.provider.server_url = "https://photos.example"
    settings.verification.ok = True
    settings.frame.album_id = "album"
    settings.device.set_display_size(120, 80)
    runtime.repository.save(settings)
    runtime.refresh_albums()
    runtime.refresh_photos()
    return app, TestClient(app, headers={"Origin": "http://testserver"}), runtime


@pytest.mark.parametrize("background", ["black", "blur", "colour"])
def test_portrait_uses_default_automatically_and_can_save_custom_framing(tmp_path, background):
    _app, client, runtime = frame(tmp_path)
    assert {p.id for p in runtime.photo_eligibility(runtime.repository.load().frame).eligible} == {
        "wide",
        "tall",
    }
    initial_workspace = client.get("/partials/workspace?view=photos").text
    assert "tall.jpg" in initial_workspace
    assert "Hidden from this frame (0)" in initial_workspace
    client.post("/photo/preview", data={"photo_id": "tall"})
    assert runtime.preview_id() == "tall"
    assert not runtime.repository.load().frame.has_custom_framing("tall")
    response = client.post(
        "/photo/framing", data={"photo_id": "tall", "fit_mode": "fit", "matte": background}
    )
    assert "Framing saved" in response.text
    assert {p.id for p in runtime.photo_eligibility(runtime.repository.load().frame).eligible} == {
        "wide",
        "tall",
    }
    assert runtime.renderer.rendered_photo_id() is None
    with (
        Image.open(BytesIO(client.get("/photos/tall/prepared").content)) as preview,
        runtime.prepare_photo("tall") as hardware,
    ):
        assert preview.tobytes() == hardware.tobytes()
        if background == "black":
            assert preview.getpixel((0, 0)) == (0, 0, 0)
        else:
            assert preview.getpixel((0, 0)) != (255, 0, 0)
        assert preview.getpixel((60, 40)) == (255, 0, 0)
    assert runtime.repository.load().frame.preference("tall").matte == background


def test_unsaved_preview_does_not_modify_framing_or_enable_rotation(tmp_path):
    _app, client, runtime = frame(tmp_path)
    response = client.get("/photos/tall/prepared?fit_mode=fit&matte=black")
    assert response.status_code == 200
    assert not runtime.repository.load().frame.preference("tall").included
    assert client.get("/photos/tall/prepared?fit_mode=invalid").status_code == 422
    assert (
        client.post("/photo/framing", data={"photo_id": "tall", "fit_mode": "invalid"}).status_code
        == 200
    )
    assert not runtime.repository.load().frame.preference("tall").included


def test_hide_last_photo_is_local_restorable_and_blocks_stale_actions(tmp_path):
    _app, client, runtime = frame(tmp_path)
    runtime.repository.update(
        lambda saved: setattr(saved.refresh_status, "last_rendered_photo_id", "wide")
    )
    client.post("/photo/hide", data={"photo_id": "tall"})
    client.post("/photo/preview", data={"photo_id": "wide"})
    response = client.post("/photo/hide", headers=PHOTOS_VIEW, data={"photo_id": "wide"})
    assert "Hidden from this frame (2)" in response.text
    assert "No photos remain in rotation" in response.text
    assert runtime.repository.load().refresh_status.last_rendered_photo_id == "wide"
    assert runtime.preview_id() is None
    assert runtime.photo_eligibility(runtime.repository.load().frame).eligible == []
    assert "hidden" in client.post("/photo/preview", data={"photo_id": "wide"}).text
    assert "not eligible" in client.post("/photo/start", data={"photo_id": "wide"}).text
    assert client.get("/photos/wide/prepared").status_code == 422
    assert (
        "Photo restored"
        in client.post("/photo/unhide", headers=PHOTOS_VIEW, data={"photo_id": "wide"}).text
    )
    assert [p.id for p in runtime.photo_eligibility(runtime.repository.load().frame).eligible] == [
        "wide"
    ]


def test_preferences_persist_and_are_scoped_to_source(tmp_path):
    _app, client, runtime = frame(tmp_path)
    client.post("/photo/framing", data={"photo_id": "tall", "fit_mode": "fit", "matte": "black"})
    client.post("/photo/hide", data={"photo_id": "tall"})
    original_key = runtime._cache_key("tall")
    runtime.repository.update(
        lambda saved: setattr(saved.provider, "server_url", "https://other.example")
    )
    assert not runtime.repository.load().frame.preference("tall").hidden
    assert not runtime.repository.load().frame.preference("tall").included
    assert runtime._cache_key("tall") != original_key
    runtime.repository.update(
        lambda saved: setattr(saved.provider, "server_url", "https://photos.example")
    )
    saved = runtime.repository.load().frame.preference("tall")
    assert saved.hidden and saved.included and saved.fit_mode == "fit" and saved.matte == "black"
    assert AppSettings().frame.photo_preferences == {}


def test_default_layout_applies_to_unsaved_photos_and_preserves_custom_choices(tmp_path):
    _app, client, runtime = frame(tmp_path)
    client.post("/photo/framing", data={"photo_id": "tall", "fit_mode": "fit", "matte": "black"})
    before = runtime.repository.load().frame.schedule_anchor
    response = client.post("/photo/default-layout", data={"fit_mode": "fit", "matte": "blur"})
    assert "Default photo layout saved" in response.text
    saved = runtime.repository.load().frame
    assert saved.schedule_anchor == before
    assert (saved.preference("wide").fit_mode, saved.preference("wide").matte) == ("fit", "blur")
    assert (saved.preference("tall").fit_mode, saved.preference("tall").matte) == ("fit", "black")
    assert not saved.has_custom_framing("wide")
    assert saved.has_custom_framing("tall")
    with (
        Image.open(BytesIO(client.get("/photos/wide/prepared").content)) as preview,
        runtime.prepare_photo("wide") as hardware,
    ):
        assert preview.tobytes() == hardware.tobytes()
    page = client.get("/partials/workspace?view=photos").text
    assert "Photo layouts" in page and "2 photos" in page
    assert "Whole photo · Soft photo" in page
    assert "Whole photo · Black" in page


def test_hidden_unsaved_photo_follows_changed_default_after_restore(tmp_path):
    _app, client, runtime = frame(tmp_path)
    client.post("/photo/hide", data={"photo_id": "wide"})
    client.post("/photo/default-layout", data={"fit_mode": "fit", "matte": "colour"})
    hidden = runtime.repository.load().frame.preference("wide")
    assert hidden.hidden and not hidden.included
    assert (hidden.fit_mode, hidden.matte) == ("fit", "colour")
    page = client.get("/partials/workspace?view=photos").text
    assert "Default" in page and "Hidden" in page
    client.post("/photo/unhide", data={"photo_id": "wide"})
    restored = runtime.repository.load().frame.preference("wide")
    assert not restored.hidden and (restored.fit_mode, restored.matte) == ("fit", "colour")
    assert {p.id for p in runtime.photo_eligibility(runtime.repository.load().frame).eligible} == {
        "wide",
        "tall",
    }


def test_default_layout_includes_opposite_orientation_without_custom_framing(tmp_path):
    _app, client, runtime = frame(tmp_path)
    client.post("/photo/default-layout", data={"fit_mode": "fit", "matte": "blur"})
    assert not runtime.repository.load().frame.preference("tall").included
    assert {p.id for p in runtime.photo_eligibility(runtime.repository.load().frame).eligible} == {
        "wide",
        "tall",
    }
    client.post("/photo/preview", data={"photo_id": "tall"})
    page = client.get("/partials/workspace?view=photos").text
    assert 'name="matte"' in page
    assert "Ready to show" in page
    assert "Default framing" in page and "Native orientation" in page
    assert "Needs framing" not in page
    assert 'aria-label="Frame photo tall.jpg"' in page


def test_bulk_layout_resets_current_album_customs_and_preserves_hidden_and_schedule(tmp_path):
    _app, client, runtime = frame(tmp_path)
    client.post("/photo/framing", data={"photo_id": "tall", "fit_mode": "fit", "matte": "black"})
    client.post("/photo/hide", data={"photo_id": "wide"})
    from photoframe.models import PhotoPreference

    def add_outside_photo(settings):
        settings.frame.photo_preferences[settings.frame.photo_scope]["outside-album"] = (
            PhotoPreference(fit_mode="fit", matte="colour", included=True)
        )

    runtime.repository.update(add_outside_photo)
    before = runtime.repository.load()
    cache_before = runtime.cache.stats()
    response = client.post(
        "/photo/layouts/all", headers=PHOTOS_VIEW, data={"fit_mode": "fit", "matte": "blur"}
    )
    after = runtime.repository.load()
    assert "custom layouts reset" in response.text
    assert 'id="photo-workspace"' in response.text
    assert after.frame.schedule_anchor == before.frame.schedule_anchor
    assert after.frame.preference("wide").hidden
    assert not after.frame.has_custom_framing("wide")
    assert not after.frame.has_custom_framing("tall")
    assert after.frame.preference("tall").matte == "blur"
    assert after.frame.has_custom_framing("outside-album")
    assert after.frame.preference("outside-album").matte == "colour"
    assert runtime.cache.stats() == cache_before


def test_bulk_layout_invalid_or_busy_request_keeps_saved_preferences(tmp_path):
    _app, client, runtime = frame(tmp_path)
    before = runtime.repository.load()
    response = client.post("/photo/layouts/all", data={"fit_mode": "invalid", "matte": "blur"})
    assert 'data-notice-kind="error"' in response.text
    assert runtime.repository.load() == before
    runtime.renderer.start("wide")
    response = client.post("/photo/layouts/all", data={"fit_mode": "fit", "matte": "blur"})
    assert "Wait for the current frame update" in response.text
    assert runtime.repository.load() == before


def test_table_preview_opens_local_editor_and_preserves_table_context(tmp_path):
    _app, client, _runtime = frame(tmp_path)
    response = client.post(
        "/photo/preview?source=layouts", headers=PHOTOS_VIEW, data={"photo_id": "tall"}
    )
    assert 'data-photo-editor-dialog data-editor-open="true"' in response.text
    assert "data-photo-editor-close autofocus" in response.text
    assert 'hx-post="/photo/framing?source=layouts"' in response.text
    assert 'id="photo-layouts" open' in response.text
    assert 'aria-label="Frame photo tall.jpg"' in response.text
    initial = client.get("/partials/workspace?view=photos")
    assert 'data-photo-editor-dialog data-editor-open="false"' in initial.text


def test_table_hide_and_undo_keep_the_layout_table_open(tmp_path):
    _app, client, runtime = frame(tmp_path)
    client.post("/photo/preview?source=layouts", headers=PHOTOS_VIEW, data={"photo_id": "tall"})
    hidden = client.post(
        "/photo/hide?source=layouts", headers=PHOTOS_VIEW, data={"photo_id": "tall"}
    )
    assert runtime.repository.load().frame.preference("tall").hidden
    assert 'id="photo-layouts" open' in hidden.text
    # Both the immediate notice and the affected table row keep the source.
    assert hidden.text.count('hx-post="/photo/unhide?source=layouts"') >= 2
    table = hidden.text.split('id="photo-layout-table"', 1)[1].split("</table>", 1)[0]
    assert "Undo hide" in table
    restored = client.post(
        "/photo/unhide?source=layouts", headers=PHOTOS_VIEW, data={"photo_id": "tall"}
    )
    assert not runtime.repository.load().frame.preference("tall").hidden
    assert 'id="photo-layouts" open' in restored.text
    assert 'aria-label="Frame photo tall.jpg"' in restored.text
    assert "Undo hide" not in restored.text


def test_fit_applies_exif_before_layout_and_preserves_white_matte():
    output = BytesIO()
    with Image.new("RGB", (120, 80), "red") as image:
        exif = Image.Exif()
        exif[274] = 6
        image.save(output, "JPEG", exif=exif)
    with prepare_for_display(
        output.getvalue(), (120, 80), fit_mode="fit", matte="white"
    ) as prepared:
        assert prepared.size == (120, 80)
        assert prepared.getpixel((0, 40)) == (255, 255, 255)
        center = prepared.getpixel((60, 40))
        assert isinstance(center, tuple) and center[0] > 240


def test_edits_are_rejected_during_render_and_album_change(tmp_path):
    _app, client, runtime = frame(tmp_path)
    runtime.renderer.start("wide")
    assert (
        "Wait for the current frame update"
        in client.post("/photo/hide", data={"photo_id": "wide"}).text
    )
    assert not runtime.repository.load().frame.preference("wide").hidden
    runtime.renderer.reset()
    runtime.claim_album_change()
    try:
        assert client.post("/photo/hide", data={"photo_id": "wide"}).status_code == 409
    finally:
        runtime.release_album_change()


def test_hidden_photos_are_not_counted_as_wrong_orientation(tmp_path):
    _app, client, runtime = frame(tmp_path)
    client.post("/photo/hide", data={"photo_id": "tall"})
    assert runtime.photo_eligibility(runtime.repository.load().frame).wrong_orientation == 0


def test_failed_source_switch_cannot_store_old_photo_preferences(tmp_path):
    _app, client, runtime = frame(tmp_path)

    class BrokenProvider(PhotoProvider):
        def validate_connection(self):
            raise RuntimeError("Offline")

    runtime.provider_resolver = lambda _kind: BrokenProvider()
    client.post(
        "/connection",
        data={"server_url": "https://other.example", "api_key": "new"},  # pragma: allowlist secret
    )
    assert runtime.catalog_snapshot()[1] == []
    client.post("/photo/hide", data={"photo_id": "wide"})
    assert runtime.repository.load().frame.photo_preferences == {}


def test_same_server_new_key_clears_old_account_even_if_validation_fails(tmp_path):
    _app, client, runtime = frame(tmp_path)
    client.post("/photo/framing", data={"photo_id": "tall", "fit_mode": "fit", "matte": "black"})
    client.post("/photo/preview", data={"photo_id": "tall"})
    client.post("/render/start")
    started = runtime.renderer.snapshot().started_at
    assert started is not None
    runtime.renderer.update(runtime.repository.load().device, started + timedelta(seconds=30))
    assert client.get("/photos/displayed").status_code == 200
    old_cache_key = runtime._cache_key("tall")

    class BrokenProvider(PhotoProvider):
        def validate_connection(self):
            raise RuntimeError("Offline")

    runtime.provider_resolver = lambda _kind: BrokenProvider()
    replacement_key = "new"
    response = client.post(
        "/connection", data={"server_url": "https://photos.example", "api_key": replacement_key}
    )
    assert "Offline" in response.text
    saved = runtime.repository.load()
    assert not saved.verification.ok
    assert saved.frame.album_id is None
    assert saved.frame.album_name is None
    assert saved.frame.photo_preferences == {}
    assert saved.refresh_status.last_rendered_photo_id is None
    assert saved.refresh_status.display_snapshot_token is None
    assert runtime.catalog_snapshot() == ([], [])
    assert runtime.preview_id() is None
    assert runtime.preserved_display_photo() is None
    assert runtime.renderer.rendered_photo_id() is None
    assert runtime.cache_stats().files == 0
    assert runtime._cache_key("tall") != old_cache_key
    assert client.get("/photos/displayed").status_code == 404
    assert client.get("/photos/tall/prepared").status_code == 422
    assert client.get("/thumbnail/tall").status_code == 404


def test_server_change_requires_fresh_key_before_settings_or_network_call(tmp_path, monkeypatch):
    from unittest.mock import Mock

    _app, client, runtime = frame(tmp_path)
    before = runtime.repository.load()
    provider = Mock()
    monkeypatch.setattr(runtime, "provider", provider)
    response = client.post(
        "/connection", data={"server_url": "https://other.example", "api_key": ""}
    )
    assert "Enter an API key when changing the server address" in response.text
    assert runtime.repository.load() == before
    provider.assert_not_called()


def test_successful_display_snapshot_survives_drafts_failure_hide_and_restart(tmp_path):
    _app, client, runtime = frame(tmp_path)
    client.post("/photo/framing", data={"photo_id": "tall", "fit_mode": "fit", "matte": "black"})
    client.post("/photo/preview", data={"photo_id": "tall"})
    client.post("/render/start")
    started = runtime.renderer.snapshot().started_at
    assert started is not None
    runtime.renderer.update(runtime.repository.load().device, started + timedelta(seconds=30))
    original = client.get("/photos/displayed").content
    snapshot = runtime.displayed_snapshot_photo()
    assert snapshot is not None and snapshot.id == "tall"
    client.post("/photo/framing", data={"photo_id": "tall", "fit_mode": "fill", "matte": "white"})
    client.get("/photos/tall/prepared?fit_mode=fit&matte=white")
    client.post("/photo/preview", data={"photo_id": "wide"})
    client.post("/render/start")
    failed_start = runtime.renderer.snapshot().started_at
    assert failed_start is not None
    failed = runtime.renderer.update(
        runtime.repository.load().device, failed_start + timedelta(seconds=90)
    )
    assert failed.phase.value == "failed"
    assert client.get("/photos/displayed").content == original
    client.post("/photo/hide", data={"photo_id": "tall"})
    assert client.get("/photos/displayed").content == original
    restarted = create_app(tmp_path, lambda _kind: PhotoProvider())
    assert (
        TestClient(restarted, headers={"Origin": "http://testserver"})
        .get("/photos/displayed")
        .content
        == original
    )
    assert "/photos/displayed" in client.get("/partials/frame-status").text


def test_snapshot_keeps_prepared_photo_details_private_and_rejects_old_revision(tmp_path):
    _app, _client, runtime = frame(tmp_path)
    photo = runtime.photo("wide")
    assert photo is not None
    photo.metadata = PhotoMetadata(
        photo_date=date(2024, 8, 1),
        latitude=54.123456,
        longitude=-1.987654,
    )
    started = runtime.render_service.start(
        "wide", simulate=True, on_complete=runtime.record_display_snapshot
    ).started_at
    assert started is not None

    # An Immich catalog refresh during the render must not relabel the pixels.
    runtime.replace_photos(PhotoProvider().list_photos("album"))
    runtime.renderer.update(runtime.repository.load().device, started + timedelta(seconds=30))
    snapshot = runtime.displayed_snapshot()
    assert snapshot is not None and snapshot.photo.metadata == photo.metadata
    assert runtime.repository.load().refresh_status.display_snapshot_metadata == photo.metadata
    restarted = create_app(tmp_path, lambda _kind: PhotoProvider()).state.runtime
    assert restarted.displayed_snapshot() == snapshot
    assert b"54.123456" not in runtime.display_snapshot_path.read_bytes()

    served = runtime.displayed_snapshot_png(snapshot.revision)
    assert served is not None
    assert b"54.123456" not in served
    assert snapshot.revision.encode() not in served
    with (
        Image.open(BytesIO(served)) as public_image,
        Image.open(runtime.display_snapshot_path) as private_image,
    ):
        assert public_image.info == {}
        assert '"metadata"' not in private_image.info["photoframe_photo"]
        assert public_image.tobytes() == private_image.tobytes()

    started = runtime.render_service.start(
        "tall", simulate=True, on_complete=runtime.record_display_snapshot
    ).started_at
    assert started is not None
    runtime.renderer.update(runtime.repository.load().device, started + timedelta(seconds=30))
    latest = runtime.displayed_snapshot()
    assert latest is not None and latest.photo.id == "tall"
    assert latest.revision != snapshot.revision
    assert latest.photo.metadata is None
    assert runtime.repository.load().refresh_status.display_snapshot_metadata is None
    assert runtime.displayed_snapshot_png(snapshot.revision) is None
    assert runtime.displayed_snapshot_png(latest.revision) is not None


def test_legacy_snapshot_remains_readable_and_its_png_text_is_private(tmp_path):
    _app, _client, runtime = frame(tmp_path)
    revision = "a" * 32
    text = PngInfo()
    text.add_text("photoframe_token", revision)
    text.add_text(
        "photoframe_photo",
        '{"id":"old","filename":"old.jpg","width":2,"height":2,'
        '"metadata":{"latitude":54.123456,"longitude":-1.987654}}',
    )
    buffer = BytesIO()
    with Image.new("RGB", (2, 2), "blue") as image:
        image.save(buffer, "PNG", pnginfo=text)
    atomic_write(runtime.display_snapshot_path, buffer.getvalue(), mode=0o600)
    runtime.repository.update(
        lambda saved: setattr(saved.refresh_status, "display_snapshot_token", revision)
    )

    snapshot = runtime.displayed_snapshot()
    assert snapshot is not None and snapshot.photo.id == "old"
    assert snapshot.photo.metadata is None
    served = runtime.displayed_snapshot_png(revision)
    assert served is not None
    with Image.open(BytesIO(served)) as image:
        assert image.info == {}
        assert image.getpixel((0, 0)) == (0, 0, 255)


def test_catalog_refresh_preserves_a_snapshot_completed_during_refresh(tmp_path, monkeypatch):
    _app, _client, runtime = frame(tmp_path)
    started = runtime.render_service.start(
        "wide", simulate=True, on_complete=runtime.record_display_snapshot
    ).started_at
    assert started is not None
    completed = started + timedelta(seconds=30)

    def refresh(settings, _now):
        runtime.renderer.update(settings.device, completed)
        settings.refresh_status.last_success_at = completed
        return True

    monkeypatch.setattr(runtime.refresh_coordinator, "run_if_due", refresh)
    assert runtime.refresh_lifecycle(completed)
    assert runtime.repository.load().refresh_status.last_success_at == completed
    snapshot = runtime.displayed_snapshot()
    assert snapshot is not None and snapshot.photo.id == "wide"


def test_preparation_serializes_large_decodes(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    _app, _client, runtime = frame(tmp_path)
    entered, release = Event(), Event()
    calls = []
    original = runtime.render_source

    def blocked(photo_id):
        calls.append(photo_id)
        entered.set()
        assert release.wait(5)
        return original(photo_id)

    monkeypatch.setattr(runtime, "render_source", blocked)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(runtime.prepare_photo, "wide", preview=True)
        assert entered.wait(5)
        second = executor.submit(runtime.prepare_photo, "tall", preview=True)
        assert calls == ["wide"]
        with pytest.raises(ValueError, match="Another photo preview is loading"):
            second.result()
        release.set()
        first.result().close()
    assert calls == ["wide"]


def test_prepared_web_preview_is_bounded_without_changing_native_render(tmp_path):
    _app, client, runtime = frame(tmp_path)
    runtime.repository.update(lambda saved: saved.device.set_display_size(4000, 2500))
    with (
        Image.open(BytesIO(client.get("/photos/wide/prepared").content)) as preview,
        runtime.prepare_photo("wide") as render,
    ):
        assert preview.size == (1200, 750)
        assert render.size == (4000, 2500)


def test_snapshot_write_failure_does_not_undo_successful_render(tmp_path, monkeypatch):
    _app, client, runtime = frame(tmp_path)
    client.post("/photo/preview", data={"photo_id": "wide"})
    client.post("/render/start")

    def no_space(*args, **kwargs):
        raise OSError("Disk full")

    monkeypatch.setattr("photoframe.services.runtime.atomic_write", no_space)
    started = runtime.renderer.snapshot().started_at
    assert started is not None
    state = runtime.renderer.update(
        runtime.repository.load().device, started + timedelta(seconds=30)
    )
    assert state.phase.value == "complete"
    assert runtime.repository.load().refresh_status.last_rendered_photo_id == "wide"
    assert runtime.displayed_snapshot_photo() is None
    assert client.get("/photos/displayed").status_code == 404
