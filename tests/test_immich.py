import gzip
import json
from datetime import UTC, date, datetime, time

import httpx
import pytest

from photoframe.providers import ProviderError
from photoframe.providers.immich import ImmichProvider


def test_legacy_album_assets_are_parsed():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.startswith("/api/")
        if request.url.path.endswith("/albums"):
            return httpx.Response(200, json=[{"id": "album", "albumName": "Trip", "assetCount": 1}])
        return httpx.Response(
            200,
            json={
                "assets": [
                    {
                        "id": "photo",
                        "type": "IMAGE",
                        "originalFileName": "one.jpg",
                        "localDateTime": "2024-12-31T23:59:00Z",
                        "exifInfo": {
                            "exifImageWidth": 1200,
                            "exifImageHeight": 800,
                            "dateTimeOriginal": "2025-01-01T07:59:00Z",
                            "timeZone": "America/Los_Angeles",
                            "make": "Canon",
                            "model": " Canon   EOS R ",
                            "latitude": 35,
                            "longitude": -118.42,
                            "city": " Los Angeles ",
                            "state": "California",
                            "country": " United States ",
                        },
                    }
                ]
            },
        )

    client = httpx.Client(
        base_url="https://immich.test/api/", transport=httpx.MockTransport(handler)
    )
    provider = ImmichProvider("https://immich.test", "key", client)
    assert provider.validate_connection().startswith("Connected")
    photo = provider.list_photos("album")[0]
    assert photo.width == 1200
    assert photo.taken_at == datetime(2024, 12, 31, 23, 59, tzinfo=UTC)
    assert photo.metadata is not None
    assert photo.metadata.photo_date == date(2024, 12, 31)
    assert photo.metadata.photo_time == time(23, 59)
    assert photo.metadata.timezone_label == "America/Los_Angeles"
    assert photo.metadata.camera == "Canon EOS R"
    assert photo.metadata.place == "Los Angeles, California, United States"
    assert (photo.metadata.latitude, photo.metadata.longitude) == (35, -118.42)


def test_new_album_shape_uses_metadata_search():
    pages: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/api/albums/album"
            return httpx.Response(200, json={"id": "album", "albumName": "Trip"})
        assert request.url.path == "/api/search/metadata"
        payload = json.loads(request.content)
        page = payload["page"]
        pages.append(page)
        assert payload == {
            "albumIds": ["album"],
            "type": "IMAGE",
            "page": page,
            "size": 1000,
            "withExif": True,
        }
        if page == 1:
            return httpx.Response(
                200,
                json={
                    "assets": {
                        "items": [{"id": "file", "fileCreatedAt": "2024-01-01T10:00:00Z"}],
                        "nextPage": 2,
                    }
                },
            )
        assert page == 2
        return httpx.Response(
            200,
            json={
                "assets": {
                    "items": [
                        {
                            "id": "photo",
                            "type": "IMAGE",
                            "originalFileName": "new.jpg",
                            "width": 800,
                            "height": 1200,
                            "createdAt": "2024-03-30T18:00:00Z",
                            "exifInfo": {
                                "dateTimeOriginal": "2024-03-30T23:30:00Z",
                                "timeZone": "UTC+2",
                                "city": "Rome",
                                "state": "rome",
                                "country": "Italy",
                            },
                        }
                    ],
                    "nextPage": None,
                }
            },
        )

    client = httpx.Client(
        base_url="https://immich.test/api/", transport=httpx.MockTransport(handler)
    )
    photos = ImmichProvider("https://immich.test", "key", client).list_photos("album")
    assert pages == [1, 2]
    file_photo, photo = photos
    assert file_photo.taken_at == datetime(2024, 1, 1, 10, tzinfo=UTC)
    assert file_photo.metadata is None
    assert (photo.filename, photo.height) == ("new.jpg", 1200)
    assert photo.taken_at == datetime(2024, 3, 30, 18, tzinfo=UTC)
    assert photo.metadata is not None
    assert photo.metadata.photo_date == date(2024, 3, 31)
    assert photo.metadata.photo_time == time(1, 30)
    assert photo.metadata.timezone_label == "UTC+02:00"
    assert photo.metadata.place == "Rome, Italy"
    assert photo.metadata.latitude is None
    assert photo.metadata.longitude is None


@pytest.mark.parametrize(
    ("latitude", "longitude", "expected"),
    [
        (0, 30, (0, 30)),
        (-10.25, 0, (-10.25, 0)),
        (-90, 180, (-90, 180)),
        (0, 0, (None, None)),
        (1, None, (None, None)),
        (90.01, 180, (None, None)),
        (90, -180.01, (None, None)),
        (True, 1, (None, None)),
        (1, "2", (None, None)),
        (float("nan"), 2, (None, None)),
        (1, float("inf"), (None, None)),
    ],
)
def test_immich_gps_requires_a_complete_valid_pair(latitude, longitude, expected):
    photo = ImmichProvider._photo(
        {
            "id": "photo",
            "exifInfo": {"latitude": latitude, "longitude": longitude, "city": "Whitby"},
        }
    )
    assert photo.metadata is not None
    assert (photo.metadata.latitude, photo.metadata.longitude) == expected
    assert photo.metadata.place == "Whitby"


@pytest.mark.parametrize(
    ("local", "exif", "expected_time", "expected_zone"),
    [
        ("2024-12-31T02:30:00Z", None, time(2, 30), None),
        ("2024-12-31", {"dateTimeOriginal": "2024-12-31T02:30:00Z"}, None, None),
        ("invalid", {"dateTimeOriginal": "2024-12-31T02:30:00Z"}, time(2, 30), "UTC"),
        (None, {"dateTimeOriginal": "2024-12-31T02:30:00+05:30"}, time(2, 30), "UTC+05:30"),
        (None, {"dateTimeOriginal": "2024-12-31T02:30:00"}, None, None),
        (None, {"dateTimeOriginal": "2024-12-31"}, None, None),
    ],
)
def test_capture_date_never_assumes_immich_wall_clock_is_utc(
    local, exif, expected_time, expected_zone
):
    photo = ImmichProvider._photo({"id": "photo", "localDateTime": local, "exifInfo": exif})
    assert photo.metadata is not None
    assert photo.metadata.photo_date == date(2024, 12, 31)
    assert photo.metadata.photo_time == expected_time
    assert photo.metadata.timezone_label == expected_zone


@pytest.mark.parametrize("exif", [[], "invalid", {"city": 5, "make": {}, "dateTimeOriginal": []}])
def test_invalid_optional_metadata_does_not_break_album(exif):
    photo = ImmichProvider._photo({"id": "photo", "localDateTime": 5, "exifInfo": exif})
    assert photo.metadata is None
    assert photo.taken_at is None


def test_compressed_responses_are_decoded_once():
    def handler(request):
        return httpx.Response(
            200,
            headers={"Content-Encoding": "gzip"},
            content=gzip.compress(b'[{"id":"album","albumName":"Trip"}]'),
        )

    with httpx.Client(
        base_url="https://immich.test/api/", transport=httpx.MockTransport(handler)
    ) as client:
        provider = ImmichProvider("https://immich.test", "key", client)
        assert provider.list_albums()[0].name == "Trip"


def test_ui_thumbnail_uses_small_immich_rendition_without_changing_render_fallback():
    sizes: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sizes.append(request.url.params.get("size"))
        return httpx.Response(
            200,
            headers={"content-type": "image/webp"},
            content=request.url.params["size"].encode(),
        )

    with httpx.Client(
        base_url="https://immich.test/api/", transport=httpx.MockTransport(handler)
    ) as client:
        provider = ImmichProvider("https://immich.test", "key", client)
        assert provider.thumbnail("photo") == (b"thumbnail", "image/webp")
        assert provider.render_preview("photo") == (b"preview", "image/webp")

    assert sizes == ["thumbnail", "preview"]


def test_download_bound_applies_without_content_length(monkeypatch):
    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            yield b"x" * 64
            yield b"x" * 64

    def handler(request):
        return httpx.Response(200, stream=Chunks())

    monkeypatch.setattr(ImmichProvider, "MAX_RESPONSE_BYTES", 100)
    with (
        httpx.Client(
            base_url="https://immich.test/api/", transport=httpx.MockTransport(handler)
        ) as client,
        pytest.raises(ProviderError, match="safe download limit"),
    ):
        ImmichProvider("https://immich.test", "key", client).original("photo")


def test_metadata_search_rejects_repeated_page():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"id": "album"})
        return httpx.Response(200, json={"assets": {"items": [{"id": "photo"}], "nextPage": 1}})

    with (
        httpx.Client(
            base_url="https://immich.test/api/", transport=httpx.MockTransport(handler)
        ) as client,
        pytest.raises(ProviderError, match="repeated a page"),
    ):
        ImmichProvider("https://immich.test", "key", client).list_photos("album")


@pytest.mark.parametrize("status", [401, 403, 404, 500, 503])
def test_authoritative_denial_distinct_from_outage(status):
    from photoframe.providers import AccessDenied, AlbumUnavailable

    with (
        httpx.Client(
            base_url="https://immich.test/api/",
            transport=httpx.MockTransport(lambda _: httpx.Response(status)),
        ) as client,
        pytest.raises(ProviderError) as failure,
    ):
        ImmichProvider("https://immich.test", "key", client).list_photos("album")
    assert isinstance(failure.value, AccessDenied) == (status == 401)
    assert isinstance(failure.value, AlbumUnavailable) == (status in {403, 404})


def test_incomplete_search_is_not_an_empty_album():
    with (
        httpx.Client(
            base_url="https://immich.test/api/",
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})),
        ) as client,
        pytest.raises(ProviderError),
    ):
        ImmichProvider("https://immich.test", "key", client).list_photos("album")
