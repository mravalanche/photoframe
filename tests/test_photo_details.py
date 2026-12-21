from datetime import timedelta
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from photoframe.services.runtime import Runtime
from photoframe.web import create_app


def display(client: TestClient, runtime: Runtime, photo_id: str) -> str:
    assert client.post("/photo/preview", data={"photo_id": photo_id}).status_code == 200
    assert client.post("/render/start").status_code == 200
    started = runtime.renderer.snapshot().started_at
    assert started is not None
    runtime.renderer.update(runtime.repository.load().device, started + timedelta(seconds=30))
    snapshot = runtime.displayed_snapshot()
    assert snapshot and snapshot.photo.id == photo_id
    return snapshot.revision


def test_location_requires_opt_in_and_the_exact_displayed_revision(tmp_path: Path):
    app = create_app(tmp_path, demo_mode=True)
    runtime: Runtime = app.state.runtime
    client = TestClient(app, headers={"Origin": "http://testserver"})
    assert client.get("/").headers["referrer-policy"] == "same-origin"
    worker = client.get("/static/vendor/maplibre/maplibre-gl-worker.mjs")
    assert worker.headers["content-security-policy"] == (
        "connect-src 'self' https://tiles.openfreemap.org"
    )
    assert "data-photo-details-trigger" not in client.get("/partials/frame-status").text

    coast = display(client, runtime, "coast")
    details_url = f"/partials/photo-details?revision={coast}"
    before = client.get(details_url)
    assert before.status_code == 200
    assert before.headers["cache-control"] == "no-store"
    assert "1 Aug 2026" in before.text
    assert "Demo camera" in before.text
    assert "1600 \N{MULTIPLICATION SIGN} 1000 px" in before.text
    assert "Bamburgh" not in before.text
    assert "55.6085" not in before.text
    assert "data-load-photo-map" not in before.text

    client.post("/photo/information", data={"show_photo_location": "on"})
    frame = client.get("/partials/frame-status")
    assert frame.headers["cache-control"] == "no-store"
    assert "1 Aug 2026" in frame.text
    assert "Bamburgh" in frame.text
    assert "55.6085" not in frame.text
    assert f"/photos/displayed?revision={coast}" in frame.text
    details = client.get(details_url)
    assert "Bamburgh" in details.text
    assert 'data-latitude="55.6085"' in details.text
    assert 'data-longitude="-1.7099"' in details.text
    assert "data-load-photo-map" in details.text
    assert "Open area in" not in details.text

    image = client.get(f"/photos/displayed?revision={coast}")
    assert image.status_code == 200
    with Image.open(BytesIO(image.content)) as photo:
        assert photo.info == {}
    assert b"55.6085" not in image.content

    client.post("/photo/information", data={})
    assert not runtime.repository.load().frame.show_photo_location
    assert "Bamburgh" not in client.get("/partials/frame-status").text
    assert "55.6085" not in client.get(details_url).text

    client.post("/photo/information", data={"show_photo_location": "on"})
    forest = display(client, runtime, "forest")
    assert coast != forest
    stale = client.get(details_url)
    assert stale.status_code == 409
    assert "The frame changed." in stale.text
    assert "55.6085" not in stale.text
    assert client.get(f"/photos/displayed?revision={coast}").status_code == 404
    assert (
        "data-load-photo-map" not in client.get(f"/partials/photo-details?revision={forest}").text
    )
