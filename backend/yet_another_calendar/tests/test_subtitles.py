"""Calendar and player integration, with synthetic Kinescope identifiers."""
import json
from datetime import UTC, datetime

import httpx
import pytest

from yet_another_calendar.log import mask_secrets
from yet_another_calendar.web.api.netology import schema, subtitles

SHORT = "aB" * 11
UUID = "12345678-1234-1234-1234-123456789abc"
RECORDING = "https://kinescope.io/" + SHORT
TRACK = f"/{SHORT}/subtitles/russian/sample.vtt"
RU = {"srcLang": "ru", "src": TRACK, "label": "Русский"}
WEBVTT = "WEBVTT\n\n1\n00:01.100 --> 00:04.800\nНачало лекции\n".encode()


def lesson(url):
    return schema.LessonWebinar(
        id=1, lesson_id=2, type="webinar", title="Тема", block_title="Курс", video_url=url,
    )


def player(*tracks, video=UUID):
    options = {"playlist": [{"id": video, "vtt": tracks}]}
    return "<script>var playerOptions = " + json.dumps(options, indent=2) + ";</script>"


def upstream(monkeypatch, page, data=WEBVTT, *, status=200):
    requests = []

    def handle(request):
        requests.append(request)
        assert request.url.host == "kinescope.io"
        assert not {"authorization", "cookie", "_netology-on-rails_session"}.intersection(request.headers)
        if request.url.path.startswith("/embed/"):
            return httpx.Response(200, text=page)
        assert request.url.path == TRACK
        return httpx.Response(status, content=data, headers={"Location": "https://example.org/"})

    real = httpx.AsyncClient
    monkeypatch.setattr(subtitles.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))
    return requests


@pytest.mark.parametrize("url", [
    None, "", "https://other.invalid/example", RECORDING + "/other",
    RECORDING.replace(".io/", ".io.evil.invalid/"), RECORDING.replace("https:", "http:"),
    RECORDING.replace(".io/", ".io@localhost/"),
])
def test_no_subtitle_link_for_missing_or_unsupported_recording(url):
    assert lesson(url).model_dump()["subtitles_url"] is None


def test_separate_recording_requires_one_explicitly_linked_video_and_webinar():
    webinar = {
        "id": 1, "type": "webinar", "lesson_id": 11, "title": "Lecture", "webinar_id": 20,
        "starts_at": "2026-03-01T10:00:00Z", "ends_at": "2026-03-01T11:00:00Z",
    }
    video = {"type": "video", "id": 2, "lesson_id": 11, "webinar_id": 20, "video_url": RECORDING}

    def listed(*items):
        program = schema.NetologyProgram(lesson_items=list(items))
        return schema.CalendarResponse.filter_lessons(
            "Course", program, datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 3, 2, tzinfo=UTC),
        )[1]

    result, = listed(video, webinar)
    assert result.video_url == RECORDING and result.subtitles_url == lesson(RECORDING).subtitles_url
    for candidate in (
        dict(video, webinar_id=None), dict(video, locked=True), dict(video, lesson_id=12),
        dict(video, starts_at="2026-03-01T11:30:00Z"), dict(video, video_url="https://example.org/"),
    ):
        assert listed(webinar, candidate)[0].subtitles_url is None
    assert listed(webinar, video, dict(video, id=3))[0].subtitles_url is None
    assert all(not w.subtitles_url for w in listed(webinar, dict(webinar, id=4), video))
    own = f"https://kinescope.io/{UUID}"
    assert listed(dict(webinar, video_url=own), video)[0].video_url == own


@pytest.mark.parametrize("video", [SHORT, UUID])
async def test_calendar_download_is_lazy_and_reusable(client, monkeypatch, video):
    auto = dict(RU, label="Русский (Автоматические)", src="/unwanted.vtt")
    requests = upstream(monkeypatch, player(auto, dict(RU, srcLang="ru-RU")))
    event = lesson(f"https://kinescope.io/embed/{video}?t=8")
    cached = event.model_dump()
    url = cached.pop("subtitles_url")
    assert schema.LessonWebinar.model_validate(cached).subtitles_url == url
    assert requests == []
    assert video not in mask_secrets(f"GET {url} HTTP/1.1")
    assert url.split("key=")[1] not in mask_secrets(url)
    assert SHORT not in mask_secrets("https://kinescope.io" + TRACK)
    response = await client.get(url, headers={"Authorization": "Bearer example", "Cookie": "example=test"})
    assert response.status_code == 200 and response.content == WEBVTT
    assert response.headers["content-type"].startswith("text/vtt")
    assert "attachment" in response.headers["content-disposition"]
    assert "private" in response.headers["cache-control"]
    assert [r.url.path for r in requests] == ["/embed/" + video, TRACK]


async def test_tampering_does_not_initiate_player_requests(client, monkeypatch):
    requests = upstream(monkeypatch, player(RU))
    original = lesson(RECORDING).subtitles_url
    for bad in (original + "1", original.replace(SHORT, UUID), original.replace(SHORT, "x")):
        assert (await client.get(bad)).status_code == 403
    assert not requests


@pytest.mark.parametrize(("html", "status"), [
    (player(), 404), (player(dict(RU, srcLang="en")), 404),
    (player(dict(RU, src="https://example.org" + TRACK)), 502),
    (player(dict(RU, src="//localhost" + TRACK)), 502),
    (player(dict(RU, src=TRACK.replace(SHORT, "b" * 22))), 502),
    (player(RU, RU), 502), (player(dict(RU, src=None)), 502),
    ("<html>login</html>", 502), ("var playerOptions = broken", 502),
    ("var playerOptions = {\"playlist\": [{}, {}]};", 502),
])
async def test_no_guessing_or_external_requests(client, monkeypatch, html, status):
    requests = upstream(monkeypatch, html)
    response = await client.get(lesson(RECORDING).subtitles_url)
    assert response.status_code == status
    assert len(requests) == 1
    assert SHORT not in response.text


@pytest.mark.parametrize(("data", "code"), [
    (b"<html>not a subtitle</html>", 200), (b"WEBVTT\n\n", 200), (WEBVTT, 302),
    (WEBVTT, 503), (WEBVTT + b"x" * subtitles._MAX_BYTES, 200),
], ids=["html", "empty", "redirect", "offline", "oversize"])
async def test_invalid_or_unavailable_file(client, monkeypatch, data, code):
    requests = upstream(monkeypatch, player(RU), data, status=code)
    assert (await client.get(lesson(RECORDING).subtitles_url)).status_code == 502
    assert len(requests) == 2
