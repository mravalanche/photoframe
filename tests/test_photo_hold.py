from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from photoframe.models import AppSettings, ScheduleMode
from photoframe.providers import DemoProvider
from photoframe.schedule import hold_deadline
from photoframe.services.configuration import ConfigurationService
from photoframe.services.runtime import Runtime
from photoframe.settings import SecretStore, SettingsRepository
from photoframe.web import create_app


@pytest.mark.parametrize(("duration", "hours"), [("1h", 1), ("6h", 6), ("24h", 24)])
def test_hold_presets_measure_elapsed_time_across_dst(duration, hours):
    now = datetime(2026, 3, 29, 0, 30, tzinfo=UTC)
    assert hold_deadline(duration, "", "Europe/London", now) == now + timedelta(hours=hours)


def test_hold_uses_frame_timezone_and_rejects_uncertain_deadlines():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert hold_deadline("custom", "2026-07-01T13:00", "Europe/London", now) == datetime(
        2026, 7, 1, 12, tzinfo=UTC
    )
    for local in (
        "",
        "nonsense",
        "2026-01-01T00:00",
        "2025-12-31T23:59",
        "2026-03-29T01:30",
        "2026-10-25T01:30",
        "2026-07-01T13:00Z",
    ):
        with pytest.raises(ValueError):
            hold_deadline("custom", local, "Europe/London", now)
    with pytest.raises(ValueError):
        hold_deadline("other", "", "Europe/London", now)


def service_for(tmp_path: Path) -> ConfigurationService:
    repo, secrets = SettingsRepository(tmp_path), SecretStore(tmp_path)
    runtime = Runtime(repo, secrets, lambda _: DemoProvider(), DemoProvider())
    return ConfigurationService(repo, secrets, runtime, tmp_path)


def test_manual_pause_is_bound_to_completed_photo_and_survives_other_manual_actions(tmp_path):
    service = service_for(tmp_path)
    runtime = service.runtime
    runtime.set_preview("lake")
    with pytest.raises(ValueError, match="Show a photo"):
        service.hold_photo("lake", "manual", "", "Europe/London")

    def configure(settings: AppSettings):
        settings.frame.album_id = "demo-album"
        settings.device.set_display_size(320, 200)
        settings.refresh_status.last_rendered_photo_id = "forest"
        settings.refresh_status.display_snapshot_token = "completed-revision"

    before = service.repository.update(configure)
    with pytest.raises(ValueError, match="frame changed"):
        service.hold_photo("older-revision", "manual", "", "Europe/London")
    with pytest.raises(ValueError, match="timezone changed"):
        service.hold_photo("completed-revision", "manual", "", "UTC")
    runtime.renderer.start("lake")
    with pytest.raises(ValueError, match="Wait"):
        service.hold_photo("completed-revision", "manual", "", "Europe/London")
    runtime.renderer.reset()
    service.hold_photo("completed-revision", "manual", "", "Europe/London")
    with pytest.raises(ValueError, match="already paused"):
        service.hold_photo("completed-revision", "1h", "", "Europe/London")
    hold = service.repository.load().refresh_status.photo_hold
    assert hold and hold.resume_at is None
    assert runtime.preview_id() == "lake"
    runtime.refresh_photos()
    service.start_next_photo("next")
    started = runtime.renderer.snapshot().started_at
    assert started
    service.current_render_state(
        started + timedelta(seconds=before.device.expected_refresh_seconds)
    )
    after = service.repository.load()
    assert after.refresh_status.last_rendered_photo_id not in {"forest", None}
    assert after.refresh_status.photo_hold == hold

    restarted = service_for(tmp_path)
    with pytest.raises(ValueError, match="pause already changed"):
        restarted.resume_rotation("unrelated pause")
    assert restarted.repository.load().refresh_status.photo_hold == hold
    restarted.resume_rotation(hold.started_at.isoformat())
    resumed = restarted.repository.load()
    assert resumed.refresh_status.photo_hold
    assert not resumed.refresh_status.photo_hold.active(datetime.now(UTC))
    assert resumed.frame == before.frame
    with pytest.raises(ValueError, match="pause already changed"):
        restarted.resume_rotation(hold.started_at.isoformat())


def test_hold_routes_validate_origin_and_display_local_deadline(tmp_path):
    app = create_app(tmp_path, demo_mode=True)
    repo = app.state.runtime.repository

    def prepare(settings):
        settings.frame.schedule_mode = ScheduleMode.INTERVAL
        settings.frame.rotation_seconds = 30
        settings.frame.schedule_anchor = datetime.now(UTC)
        settings.refresh_status.last_rendered_photo_id = "forest"

    repo.update(prepare)
    data = dict(revision="forest", timezone="Europe/London", duration="custom")
    client = TestClient(app, headers={"Origin": "http://testserver"})
    assert "Keep this photo" in client.get("/partials/frame-status").text
    response = client.post("/photo/hold", data=data, headers={"Origin": "https://other.example"})
    assert response.status_code == 403
    invalid = client.post("/photo/hold", data=data)
    assert invalid.headers["HX-Retarget"] == "#photo-hold-error"
    assert repo.load().refresh_status.photo_hold is None
    year = datetime.now(UTC).year + 1
    data["resume_at"] = f"{year}-07-15T14:30"
    paused = client.post("/photo/hold", data=data)
    assert "Rotation paused" in paused.text
    assert f"15 Jul {year}, 14:30:00 BST" in paused.text
    assert 'data-frame-transition="scheduled"' not in paused.text
    assert "Next update" not in paused.text
    assert "Resume rotation" in client.get("/partials/frame-status").text
    assert "Paused · skipping" in client.get("/").text
    assert "Paused · skipping" in client.get("/partials/workspace").text
    preview = client.post(
        "/schedule/preview", data={"schedule_mode": "interval", "rotation_seconds": "30"}
    )
    assert "Paused · skipping" in preview.text
    hold = repo.load().refresh_status.photo_hold
    assert hold and hold.resume_at == datetime(year, 7, 15, 13, 30, tzinfo=UTC)
    resumed = client.post("/photo/resume", data={"started_at": hold.started_at.isoformat()})
    assert "Next update" in resumed.text
    assert "Rotation paused" not in resumed.text
    assert 'data-frame-transition="scheduled"' in resumed.text
