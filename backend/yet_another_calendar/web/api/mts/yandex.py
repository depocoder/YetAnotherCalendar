"""Read public Yandex calendars and match MTS webinars to Modeus lessons."""
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import cast
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from ..modeus import integration as modeus
from ..modeus.schema import DayEventsRequest, FullEvent
from .schema import MtsLinkBody

MOSCOW = ZoneInfo("Europe/Moscow")
_ORIGIN = "https://calendar.360.yandex.ru"
_JOIN = re.compile(r"https://my\.mts-link\.ru/j/[0-9]+/[0-9]+(?:/session/[0-9]+)?")
_CANCELLED = re.compile(r"\b(?:отмена|отменен[аоы]?)\b")


@dataclass(frozen=True)
class Webinar:
    start: datetime
    end: datetime
    title: str
    url: str | None


def _words(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold().replace("ё", "е")))  # noqa: RUF001


def _moscow_time(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    return stamp.astimezone(MOSCOW) if stamp.tzinfo else stamp.replace(tzinfo=MOSCOW)


async def fetch_webinars(layer: int, first: date, last: date) -> list[Webinar]:
    """Use a fresh anonymous widget session. Never request a tutor-supplied URL."""
    async with httpx.AsyncClient(base_url=_ORIGIN, timeout=15) as client:
        page = await client.get("/embed/week", params={"layer_ids": layer, "tz_id": MOSCOW.key})
        page.raise_for_status()
        session = BeautifulSoup(page.content, "lxml").find("script", id="session-config")
        if not session or not session.string:
            raise ValueError("Missing calendar session")
        config = json.loads(session.string)
        params = {
            "layerId": [layer], "from": first.isoformat(), "to": last.isoformat(),
            "limitAttendees": True, "showDeclined": False,
        }
        response = await client.post(
            "/embed/models?_models=get-events&withTasks=1",
            headers={
                "Origin": _ORIGIN, "Referer": str(page.url), "x-yandex-maya-timezone": MOSCOW.key,
                "x-yandex-maya-ckey": config["ckey"], "x-yandex-maya-cid": config["connectionId"],
                "x-yandex-maya-locale": config["locale"],
            },
            json={"models": [{"name": "get-events", "params": params}]},
        )
        response.raise_for_status()
    model = response.json()["models"][0]
    if "error" in model or "events" not in model.get("data", {}):
        raise ValueError("Yandex rejected get-events")
    result = []
    for event in model["data"]["events"]:
        if event["isAllDay"] or int(event["layerId"]) != layer or event["timezone"] != MOSCOW.key:
            continue
        urls = {part for part in (event.get("description") or "").split() if _JOIN.fullmatch(part)}
        # A second event without a link is still a competing match for the same lesson.
        result.append(Webinar(
            _moscow_time(event["startTs"]), _moscow_time(event["endTs"]),
            _words(event["name"]), urls.pop() if len(urls) == 1 else None,
        ))
    return result


async def fetch_lessons(year: int, first: date, last: date) -> list[FullEvent]:
    request = DayEventsRequest(date=first, learningStartYear=[year])
    payload = request.to_search_payload()
    payload["timeMin"] = datetime.combine(first, time.min, MOSCOW).astimezone(UTC).isoformat()
    payload["timeMax"] = datetime.combine(last, time(23, 59, 59), MOSCOW).astimezone(UTC).isoformat()
    payload["profileName"] = await modeus.resolve_profile_names(request.profile_name)
    token = cast(str, await modeus.get_donor_token())
    try:
        calendar = await modeus.search_calendar(token, payload)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != httpx.codes.UNAUTHORIZED:
            raise
        calendar = await modeus.search_calendar(await modeus.refresh_donor_token(token), payload)
    if calendar.page and calendar.page.total_elements > len(calendar.embedded.events):
        # An omitted parallel group would make a match look unambiguous.
        raise ValueError("Incomplete Modeus schedule")
    lessons = calendar.serialize_modeus_response(skip_lxp=True, skip_not_netology=True)
    return [lesson for lesson in lessons if first <= lesson.start_time.astimezone(MOSCOW).date() <= last]


def _course_pattern(lesson: FullEvent) -> re.Pattern[str] | None:
    """Translate known Modeus naming conventions, keeping whole-word boundaries."""
    name = _words(lesson.course_name)
    if name == "unknown":
        # Some assessments have no course record. Require the complete assessment title.
        name = _words(lesson.name)
        if not name.startswith(("первая ппа ", "основная па ")):
            return None
    elif name.startswith("иностранный язык английский "):
        return re.compile(r"\b(?:ин яз|иностранный язык английский|английский язык)\b")
    elif name.startswith("мастерская "):
        name = name.removeprefix("мастерская ")
    elif " мастерская " in name:
        # The workshop subtitle can itself contain a colon.
        name = name.partition(" мастерская ")[0]
    else:
        name = _words(re.sub(r"\s+[IVX]+$", "", lesson.course_name.split(":")[-1].strip()))
        # These subjects omit the semester in the widget. Reject a conflicting explicit number.
        subject, _, number = name.rpartition(" ")
        if number in {"1", "2"} and subject in {
            "дискретная математика", "статическое и динамическое моделирование",
            "базы данных и визуализация данных",
        }:
            return re.compile(rf"\b{subject}\b(?: {number}\b|(?! \d))")
    return re.compile(rf"\b{re.escape(name)}\b") if name else None


def _candidates(lesson: FullEvent, webinars: list[Webinar]) -> list[Webinar]:
    course = _course_pattern(lesson)
    surname = _words(lesson.teacher_full_name.strip().partition(" ")[0])
    if not course or not surname or surname == "unknown":
        return []
    return [
        item for item in webinars
        if item.start <= lesson.start_time < lesson.end_time <= item.end + timedelta(minutes=5)
        and not _CANCELLED.search(item.title)
        and course.search(item.title)
        and f" {surname} " in f" {item.title} "
    ]


def match(lessons: list[FullEvent], webinars: list[Webinar]) -> list[MtsLinkBody]:
    """Allow consecutive pairs to share one meeting, but never guess between parallel groups."""
    matches = [(lesson, _candidates(lesson, webinars)) for lesson in lessons]
    result = []
    for lesson, hits in matches:
        if len(hits) != 1 or not hits[0].url:
            continue
        if any(
            other.id != lesson.id and other.start_time < lesson.end_time and lesson.start_time < other.end_time
            and hits[0] in candidates for other, candidates in matches
        ):
            continue
        result.append(MtsLinkBody.model_validate({
            "lessonId": lesson.id, "url": hits[0].url,
            "course": lesson.course_name if lesson.course_name != "unknown" else None,
        }))
    return result
