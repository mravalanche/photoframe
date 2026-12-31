from datetime import UTC, datetime
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from photoframe.models import Album, Photo, PhotoFraming
from photoframe.providers import DemoProvider, ProviderError
from photoframe.settings import SecretStore, SettingsRepository
from photoframe.web import create_app


def test_upgrade_real_single_album_twice(tmp_path):
    secrets = SecretStore(tmp_path)
    secrets.set_api_key("test-only")
    encrypted = secrets.value_path.read_bytes()
    repo = SettingsRepository(tmp_path)
    scope = sha256(b"immich:https://photos.example:original").hexdigest()
    repo.path.write_text(f"""
schema_version = 2
[provider]
kind = "immich"
server_url = "https://photos.example/"
source_epoch = "original"
[verification]
ok = true
[frame]
album_id = "family"
album_name = "Family"
schedule_mode = "interval"
schedule_anchor = 2026-01-01T00:00:00Z
rotation_seconds = 300
photo_order = "shuffle"
shuffle_seed = 17
shuffle_photo_ids = ["b", "a", "c"]
[frame.photo_preferences.{scope}.a]
included = true
fit_mode = "fit"
matte = "blur"
[frame.photo_preferences.{scope}.d]
hidden = true
[refresh_status]
last_rendered_photo_id = "a"
last_completed_schedule_slot = 7
last_completed_schedule_anchor = 2026-01-01T00:00:00Z
last_attempted_schedule_key = "slot-7"
last_completed_schedule_key = "slot-7"
display_snapshot_token = "test"
[refresh_status.photo_hold]
started_at = 2026-01-01T00:36:00Z
""")
    first = repo.load()
    payload = repo.path.read_bytes()
    assert b"album_id =" not in payload
    assert first == repo.load()
    assert repo.path.read_bytes() == payload
    assert secrets.value_path.read_bytes() == encrypted and secrets.get_api_key() == "test-only"
    frame, status = first.frame, first.refresh_status
    assert frame.album_ids == ["family"] and frame.albums[0].name == "Family"
    assert frame.photo_scope == scope and frame.preference("d").hidden
    assert frame.preference("a").matte == "blur" and frame.preference("a").fit_mode == "fit"
    assert frame.shuffle_seed == 17 and frame.shuffle_photo_ids == ["b", "a", "c"]
    assert (
        frame.schedule_anchor
        == status.last_completed_schedule_anchor
        == datetime(2026, 1, 1, tzinfo=UTC)
    )
    assert status.last_completed_schedule_slot == 7
    assert status.last_completed_schedule_key == status.last_attempted_schedule_key == "slot-7"
    assert status.rotation.union.seen == ["b", "a"]
    assert status.last_rendered_photo_id == "a" and status.display_snapshot_token == "test"
    assert status.photo_hold and status.photo_hold.active(datetime(2026, 2, 1, tzinfo=UTC))


class Overlap(DemoProvider):
    def __init__(self):
        super().__init__()
        self.downloads = []

    def list_albums(self):
        return [Album(id=i, name=i.upper()) for i in ("a", "b", "empty", "broken", "bad")]

    def list_photos(self, album_id):
        if album_id == "broken":
            raise ProviderError("unreachable")
        ids = [] if album_id == "empty" else ["bad"] if album_id == "bad" else [album_id, "same"]
        return [Photo(id=i, filename="duplicate.jpg") for i in ids]

    def original(self, photo_id):
        self.downloads.append(photo_id)
        if photo_id == "bad":
            return b"invalid", "image/jpeg"
        return super().original(photo_id)


def test_union_and_rejected_replacements(tmp_path):
    from photoframe.services.configuration import ConfigurationService

    provider = Overlap()
    app = create_app(tmp_path, lambda _: provider)
    runtime = app.state.runtime
    service = ConfigurationService(runtime.repository, runtime.secrets, runtime, tmp_path)
    runtime.repository.update(lambda s: setattr(s.verification, "ok", True))
    runtime.refresh_albums()
    service.select_album(["b", "a", "empty", "b"])
    before = runtime.repository.load()
    assert before.frame.album_ids == ["b", "a", "empty"]
    assert provider.downloads == ["b", "same", "a"]
    assert runtime.photo("same").album_ids == ["b", "a"]
    assert len(runtime.photos) == 3
    for ids in ([], ["a", "broken"], ["unknown"], ["empty"], ["bad"]):
        with pytest.raises((ValueError, RuntimeError)):
            service.select_album(ids)
        assert runtime.repository.load() == before
        assert [photo.id for photo in runtime.photos] == ["b", "same", "a"]
    service.save_framing("same", PhotoFraming(fit_mode="fit", matte="blur"))
    service.set_hidden("same", True)
    service.select_album("a")
    preference = runtime.repository.load().frame.preference("same")
    assert preference.hidden and preference.matte == "blur"
    client = TestClient(app, headers={"Origin": "http://testserver"})
    for invalid in ([], [None], ["a", []], "a"):
        assert client.post("/api/album/select", json={"album_ids": invalid}).status_code == 409


def test_shared_memberships_are_bounded(monkeypatch):
    from photoframe.services import collection

    monkeypatch.setattr(collection, "MAX_MEMBERSHIPS", 4)
    assert len(collection.fetch_collection(Overlap(), ["a", "b"], None)) == 3
    with pytest.raises(ProviderError, match="memberships"):
        collection.fetch_collection(Overlap(), ["a", "b", "c"], None)
