from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from photoframe.display import DisplayProfile, InkyDisplay
from photoframe.models import (
    ButtonAction,
    ButtonAssignments,
    DisplayDriver,
    FrameSettings,
    Photo,
    PhotoOrder,
    PhotoPreference,
)
from photoframe.providers import DemoProvider
from photoframe.selector import next_photo
from photoframe.services.configuration import ConfigurationService
from photoframe.services.runtime import Runtime
from photoframe.settings import SecretStore, SettingsRepository
from photoframe.web import create_app

PROFILE = DisplayProfile(
    DisplayDriver.INKY, "Impression", (640, 400), True, "Detected", (5, 6, 16, 24)
)
PHOTOS = [Photo(id=i, filename=i) for i in "abcd"]


def test_legacy_settings_and_atomic_button_form(tmp_path, monkeypatch):
    repository = SettingsRepository(tmp_path)
    repository.path.write_text(
        '[frame]\nschedule_mode = "daily"\nschedule_anchor = 2025-01-01T00:00:00Z\n[device]\ndisplay_driver = "mock"\n'
    )
    before = repository.load()
    assert before.device.buttons.model_dump(mode="json") == dict(
        a="next", b="previous", c="random", d="off"
    )
    app = create_app(tmp_path)
    monkeypatch.setattr(
        app.state.runtime, "initialise_display", lambda: pytest.fail("unexpected probe")
    )
    client = TestClient(app, headers={"Origin": "http://testserver"})
    url = "/hardware/buttons"
    data = dict(button_a="off", button_b="next", button_c="next", button_d="random")
    assert (
        client.post(url, data=data, headers={"Origin": "https://untrusted.example"}).status_code
        == 403
    )
    for invalid in [dict(button_a="off"), {**data, "button_b": "delete"}]:
        assert "Choose a valid action" in client.post(url, data=invalid).text
        assert repository.load().device.buttons == before.device.buttons
    response = client.post(url, data=data)
    assert "Display buttons saved" in response.text
    assert "No supported Inky Impression" in response.text
    after = repository.load()
    assert after.device.buttons.model_dump(mode="json") == dict(
        a="off", b="next", c="next", d="random"
    )
    assert after.frame == before.frame


def test_navigation_keeps_shuffle_and_excludes_hidden_and_current():
    frame = FrameSettings(photo_order=PhotoOrder.SHUFFLE, shuffle_photo_ids=list("badc"))
    frame.photo_preferences[""] = {"c": PhotoPreference(hidden=True)}
    assert next_photo(PHOTOS, frame, "b", action=ButtonAction.PREVIOUS) == PHOTOS[3]
    assert next_photo(PHOTOS, frame, "b") == PHOTOS[0]
    assert next_photo(PHOTOS[:2], frame, "b", action=ButtonAction.RANDOM) == PHOTOS[0]
    assert frame.shuffle_photo_ids == list("badc")
    for action in ButtonAction:
        assert next_photo(PHOTOS[:1], frame, "a", action=action) is None
        assert next_photo([], frame, None, action=action) is None


def test_live_dispatch_obeys_interlocks_and_preserves_schedule(tmp_path, monkeypatch):
    repo = SettingsRepository(tmp_path)
    runtime = Runtime(repo, SecretStore(tmp_path), lambda _: DemoProvider())
    service = ConfigurationService(repo, runtime.secrets, runtime, tmp_path)
    runtime.set_button_handler(service.press_button)
    runtime.display = InkyDisplay(Mock(), PROFILE)
    runtime.replace_photos(PHOTOS)
    monkeypatch.setattr(runtime, "photo_is_decodable", lambda photo_id, **_: photo_id != "b")
    start = Mock()
    start.return_value.photo_id = "c"
    monkeypatch.setattr(runtime.render_service, "start", start)
    service.press_button("a")
    saved = repo.load()
    saved.frame.album_id = "album"
    saved.refresh_status.last_rendered_photo_id = "d"
    saved.refresh_status.last_completed_schedule_key = "slot"
    repo.save(saved)
    runtime.renderer.last_rendered_photo_id = "a"
    runtime.set_preview("b")
    service.press_button("d")
    runtime.claim_album_change()
    service.press_button("a")
    runtime.release_album_change()
    with runtime.interactive_operation():
        service.press_button("b")
    assert runtime.maintenance_gate.enter_and_drain(0)
    service.press_button("a")
    runtime.maintenance_gate.cancel()
    runtime.renderer.start("a")
    service.press_button("a")
    runtime.renderer.reset()
    start.assert_not_called()
    assert runtime.preview_id() == "b"
    service.press_button("a")
    assert start.call_args.args == ("c",)
    assert start.call_args.kwargs["simulate"] is False
    assert runtime.preview_id() is None
    service.save_buttons(ButtonAssignments(a=ButtonAction.PREVIOUS))
    start.return_value.photo_id = "d"
    service.press_button("a")
    assert start.call_args.args == ("d",)
    assert start.call_args.kwargs["operation_id"]
    original = runtime.photo_eligibility

    def stop_during_selection(*args):
        runtime.set_button_handler(None)
        return original(*args)

    monkeypatch.setattr(runtime, "photo_eligibility", stop_during_selection)
    service.press_button("a")
    assert start.call_count == 2
    assert repo.load().frame == saved.frame
    assert repo.load().refresh_status == saved.refresh_status


def test_listener_lifetime_and_reconfiguration(tmp_path, monkeypatch):
    display = InkyDisplay(Mock(), PROFILE)
    monkeypatch.setattr("photoframe.services.runtime.discover_inky", lambda _: (display, PROFILE))
    listener = Mock()
    monkeypatch.setattr("photoframe.services.runtime.ButtonListener", listener)
    app = create_app(tmp_path)
    runtime = app.state.runtime
    listener.assert_not_called()
    with TestClient(app):
        assert listener.call_args.args[0] == PROFILE.button_pins
        listener.return_value.start.assert_called_once()
        assert "connected" in runtime.button_status()
        runtime.initialise_display()
        listener.return_value.stop.assert_called_once()
        listener.return_value.running = False
        listener.call_args.args[2](PermissionError("sensitive message"))
        assert "Check GPIO" in runtime.button_status()
        assert "sensitive message" not in str(runtime.diagnostics.recent())
        runtime.reset_to_defaults()
        assert listener.return_value.stop.call_count == 2
        assert "No supported" in runtime.button_status()
        runtime.initialise_display()
    assert listener.return_value.stop.call_count == 3
