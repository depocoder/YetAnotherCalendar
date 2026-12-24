"""Read public Yandex calendars and match MTS webinars to Modeus lessons."""
import asyncio
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import cached_property
from itertools import pairwise
from time import perf_counter
from typing import cast
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from .. import upstream_health
from ..modeus import integration as modeus
from ..modeus.schema import DayEventsRequest, FullEvent
from .schema import MtsLinkBody

MOSCOW = ZoneInfo("Europe/Moscow")
_ORIGIN = "https://calendar.360.yandex.ru"
_JOIN = re.compile(r"https://my\.mts-link\.ru/j/[0-9]+/[0-9]+(?:/session/[0-9]+)?")
_JOIN_MENTION = re.compile(r"my\.mts-link\.ru/j/", re.IGNORECASE)
_CANCELLED = re.compile(r"\b(?:отмена|отменен[аоы]?)\b")
_GROUP = re.compile(r"(?<!\w)(?:[0-9]{2}\.[0-9]{2,3}|(?:ат|п|лб|к)-[0-9]{2,3})(?!\w|\.\d|-\w)")
_GROUP_LABEL = re.compile(r"\b(?:группа|группы)\b")
_LEVEL = re.compile(
    r"(?<![a-z])(pre[- ]?int|upper[- ]?int|int\+?|elem|advanced|basic|beginner)(\d+|i{1,3})?(?![a-z0-9])",
)


@dataclass(frozen=True)
class Webinar:
    start: datetime
    end: datetime
    title: str
    url: str | None
    external_id: str | None = None

    def __post_init__(self) -> None:
        # A copied event can carry the same UUID with a different spelling.
        if self.external_id is not None:
            try:
                value = str(UUID(self.external_id.strip())) if isinstance(self.external_id, str) else None
            except ValueError:
                value = None
            object.__setattr__(self, "external_id", value)

    @cached_property
    def words(self) -> str:
        # Keep the original title for group codes, where dots and hyphens matter.
        return _words(self.title)


def _words(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold().replace("ё", "е")))  # noqa: RUF001


def _moscow_time(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    return stamp.astimezone(MOSCOW) if stamp.tzinfo else stamp.replace(tzinfo=MOSCOW)


def _single_url(description: str) -> str | None:
    # Punctuation, HTML or a query can hide another link from the strict token parser.
    mentions = [part for part in description.split() if _JOIN_MENTION.search(part)]
    if not mentions or not all(_JOIN.fullmatch(part) for part in mentions):
        return None
    return mentions[0] if len(set(mentions)) == 1 else None


@contextmanager
def _request_stats(outcomes: list[upstream_health.Outcome] | None) -> Iterator[None]:
    """Include response validation. Anonymous widget errors never mean an expired user session."""
    started = perf_counter()
    category = "ok"
    try:
        yield
    except httpx.HTTPStatusError as exc:
        category = f"http:{exc.response.status_code}"
        raise
    except (TimeoutError, asyncio.CancelledError):
        category = "timeout"
        raise
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        category = "format"
        raise
    except Exception as exc:
        category = upstream_health.classify(exc)
        raise
    finally:
        if outcomes is not None:
            outcomes.append(upstream_health.Outcome("yandex", category, round((perf_counter() - started) * 1000)))


async def fetch_webinars(
    layer: int, first: date, last: date, *, outcomes: list[upstream_health.Outcome] | None = None,
) -> list[Webinar]:
    """Use a fresh anonymous widget session. Never request a tutor-supplied URL."""
    async with httpx.AsyncClient(base_url=_ORIGIN, timeout=15) as client:
        with _request_stats(outcomes):
            page = await client.get("/embed/week", params={"layer_ids": layer, "tz_id": MOSCOW.key})
            page.raise_for_status()
            session = BeautifulSoup(page.content, "lxml").find("script", id="session-config")
            if not session or not session.string:
                raise ValueError("Missing calendar session")
            config = json.loads(session.string)
            headers = {
                "Origin": _ORIGIN, "Referer": str(page.url), "x-yandex-maya-timezone": MOSCOW.key,
                "x-yandex-maya-ckey": config["ckey"], "x-yandex-maya-cid": config["connectionId"],
                "x-yandex-maya-locale": config["locale"],
            }
        params = {
            "layerId": [layer], "from": first.isoformat(), "to": last.isoformat(),
            "limitAttendees": True, "showDeclined": False,
        }
        with _request_stats(outcomes):
            response = await client.post(
                "/embed/models?_models=get-events&withTasks=1", headers=headers,
                json={"models": [{"name": "get-events", "params": params}]},
            )
            response.raise_for_status()
            return _parse_webinars(response, layer)


def _parse_webinars(response: httpx.Response, layer: int) -> list[Webinar]:
    model = response.json()["models"][0]
    if "error" in model or not isinstance(model.get("data", {}).get("events"), list):
        raise ValueError("Yandex rejected get-events")
    result = []
    for event in model["data"]["events"]:
        if event["isAllDay"] or int(event["layerId"]) != layer or event["timezone"] != MOSCOW.key:
            continue
        # A second event without a link is still a competing match for the same lesson.
        result.append(Webinar(
            _moscow_time(event["startTs"]), _moscow_time(event["endTs"]),
            event["name"], _single_url(event.get("description") or ""),
            event.get("externalId"),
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


def _teachers(lesson: FullEvent) -> list[str]:
    # A missing roster is a legacy event. An explicitly empty roster has no teacher.
    if lesson.instructors is None:
        return [_words(lesson.teacher_full_name)] if lesson.teacher_full_name != "unknown" else []
    return [_words(person.full_name) for person in lesson.instructors if person.full_name.strip()]


def _named_teachers(lesson: FullEvent, item: Webinar) -> set[tuple[UUID | None, str]]:
    """Only unambiguous full names count as corroboration for the stricter rules."""
    names = Counter(_teachers(lesson))
    ids = {_words(p.full_name): p.id for p in lesson.instructors or ()}
    return {(ids.get(name), name) for name, count in names.items()
            if count == 1 and len(name.split()) >= 3 and f" {name} " in f" {item.words} "}


def _possible(lesson: FullEvent, webinars: list[Webinar]) -> list[Webinar]:
    course = _course_pattern(lesson)
    if not course:
        return []
    return [
        item for item in webinars
        if item.start <= lesson.start_time < lesson.end_time <= item.end + timedelta(minutes=5)
        and not _CANCELLED.search(item.words)
        and course.search(item.words)
    ]


def _group_text(text: str) -> str:
    return re.sub(r"[\u2010-\u2014]", "-", text.casefold()).replace("_", " ")


def _listed_groups(title: str) -> list[str] | None:
    """None means an ordinary event. An empty list blocks an unclear group list."""
    text = _group_text(title)
    labels = list(_GROUP_LABEL.finditer(text))
    codes = _GROUP.findall(text)
    if not labels:
        return None if len(codes) < 2 else []
    # The widget also uses singular "Группа" for multiple groups. Parse the entire
    # clause so a malformed third code cannot silently turn into a two-group match.
    clauses = [re.split(r"\.(?=\s|$)", text[m.end():].strip(), maxsplit=1)[0] for m in labels]
    if len(clauses) == 1:
        if labels[0].group() == "группа" and len(codes) < 2 and not re.search(r"[,/;+&]|\bи\b", clauses[0]):
            return None
        parts = re.split(r"\s*,\s*|\s+и\s+", clauses[0])
    else:
        parts = clauses
    if len(codes) < 2 or len(set(codes)) != len(codes) or parts != codes:
        return []
    return codes


def _cycle_groups(lesson: FullEvent) -> set[str]:
    cycle = lesson.cycle_realization
    code = cycle if isinstance(cycle, str) else cycle.code
    return set(_GROUP.findall(_group_text(f"{lesson.name} {code}")))


def _team_groups(lesson: FullEvent) -> set[str]:
    return set(_GROUP.findall(_group_text(lesson.lesson_team.name))) if lesson.lesson_team else set()


def _title_agrees_with_team(lesson: FullEvent) -> bool:
    """An explicit but unreadable group is not the same as an omitted group."""
    title = _group_text(lesson.name)
    codes = set(_GROUP.findall(title))
    if _GROUP_LABEL.search(title) and not codes:
        return False
    return codes.issubset(_team_groups(lesson))


def _java_match(lesson: FullEvent, item: Webinar, anchored: bool) -> bool:
    """An ID alone is unsafe after a reschedule. Only allow a bare, exact Java title."""
    groups = _cycle_groups(lesson) | _team_groups(lesson)
    if len(groups) > 1:
        return False
    title = _group_text(item.title)
    if _named_teachers(lesson, item):
        stated = set(_GROUP.findall(title))
        if _GROUP_LABEL.search(title) and not stated:
            return False
        # A class number (YY.NN) and a practice code are not interchangeable.
        return not stated or stated == groups or (
            anchored and len(stated) == 1 and "." in next(iter(stated)) and not any("." in code for code in groups)
        )
    if not anchored or item.start != lesson.start_time or item.end != lesson.end_time:
        return False
    subject = _words(lesson.course_name.split(":")[-1])
    suffix = f" группа {_words(next(iter(groups)))}" if groups else ""
    return item.words in {subject + suffix, f"бэкенд {subject}{suffix}"}


def _is_java(lesson: FullEvent) -> bool:
    return _words(lesson.course_name).endswith("разработка серверной части программного приложения на java")


def _is_english(lesson: FullEvent) -> bool:
    return _words(lesson.course_name).startswith("иностранный язык английский")


def _covers_session(item: Webinar, ordered: list[FullEvent]) -> bool:
    return (
        ordered[0].start_time == item.start and ordered[-1].end_time == item.end
        and item.start.astimezone(MOSCOW).date() == item.end.astimezone(MOSCOW).date()
        and all(a.end_time <= b.start_time for a, b in pairwise(ordered))
    )


def _levels(text: str) -> list[tuple[str, str]]:
    return [(re.sub("[- ]", "", level), part) for level, part in _LEVEL.findall(text)]


def _levels_agree(team: str, title: str) -> bool:
    label = _GROUP_LABEL.search(title)
    if label and (code := _GROUP.search(title, label.end())):
        prefix = title[label.end():code.start()].strip()
        if prefix and not _LEVEL.fullmatch(prefix):
            return False
    advertised = _levels(title)
    if not advertised:
        return True
    official = _levels(team)
    if len(advertised) != 1 or len(official) != 1:
        return False
    level, part = advertised[0]
    target, semester = official[0]
    return level == target and (not part or part == semester)


def _english_team_agrees(lesson: FullEvent, item: Webinar) -> bool:
    """Compare like-for-like group IDs and levels. Never infer a group from its last digits."""
    team = _group_text(lesson.lesson_team.name) if lesson.lesson_team else ""
    title = _group_text(item.title)
    source, target = _team_groups(lesson), set(_GROUP.findall(title))
    if len(source) > 1 or (len(_teachers(lesson)) > 1 and (not source or not target)):
        return False
    if (_GROUP_LABEL.search(title) and not target) or not _levels_agree(team, title):
        return False
    class_numbers = {code for code in _cycle_groups(lesson) if "." in code}
    if class_numbers and not class_numbers.issubset(target):
        return False
    if source and target and not source.issubset(target):
        # A numbered class can have a separate assessment code. Do not equate
        # those codes. Require independent confirmation for the assessment.
        if not (
            "зачет" in item.words.split() and item.external_id == str(lesson.id)
            and len(target) == 1 and "." in next(iter(target)) and next(iter(source)).startswith("ат-")
        ):
            return False
    return True


def _same_class_session(item: Webinar, lessons: list[FullEvent]) -> bool:
    """Successive lessons must belong to one class and span the entire meeting."""
    first = lessons[0]
    return (
        first.course_id is not None and first.lesson_team is not None
        and not isinstance(first.cycle_realization, str)
        and all(
            lesson.course_id == first.course_id and lesson.course_name == first.course_name
            and lesson.lesson_team == first.lesson_team and lesson.cycle_realization == first.cycle_realization
            for lesson in lessons
        )
        and _covers_session(item, sorted(lessons, key=lambda lesson: lesson.start_time))
    )


def _shared_codes(item: Webinar, lessons: list[FullEvent], anchored: bool) -> list[str]:
    """Use one numbering system for the entire webinar. Never mix teams and cycles."""
    shared = set.intersection(*(_named_teachers(lesson, item) for lesson in lessons))
    if not shared and (
        any(lesson.instructors is not None for lesson in lessons)
        or len({lesson.teacher_full_name for lesson in lessons}) != 1
    ):
        return []
    codes = [_cycle_groups(lesson) for lesson in lessons]
    if any(lesson.lesson_team for lesson in lessons):
        teams = [_team_groups(lesson) for lesson in lessons]
        if len({lesson.lesson_team.id for lesson in lessons if lesson.lesson_team}) != len(lessons):
            return []
        if not all(_title_agrees_with_team(lesson) for lesson in lessons):
            return []
        # A cycle code can differ from the actual team. Require independent confirmation.
        if teams != codes and not (anchored and shared):
            return []
        codes = teams
    if any(len(code) != 1 for code in codes):
        return []
    return [next(iter(code)) for code in codes]


def _complete_group_match(item: Webinar, groups: list[str], lessons: list[FullEvent], anchored: bool) -> bool:
    """Require one distinct Modeus lesson per listed group, with no extra candidates."""
    if (
        not groups or len(lessons) != len(groups)
        or len({lesson.id for lesson in lessons}) != len(groups)
        or len({lesson.course_name for lesson in lessons}) != 1
        or lessons[0].course_name == "unknown"
        or len({lesson.course_id for lesson in lessons}) != 1
    ):
        return False
    ordered = sorted(lessons, key=lambda lesson: lesson.start_time)
    actual = _shared_codes(item, ordered, anchored)
    if len(_GROUP_LABEL.findall(_group_text(item.title))) == 1:
        return (
            all(lesson.start_time == item.start and lesson.end_time == item.end for lesson in lessons)
            and set(actual) == set(groups)
        )
    # Separate labels can describe a practice followed by a consultation. Keep
    # sharing only for non-overlapping lessons in the stated order, never in parallel.
    return actual == groups and _covers_session(item, ordered)


def _anchors(lessons: list[FullEvent], webinars: list[Webinar]) -> dict[Webinar, FullEvent]:
    """Only one-to-one external IDs with a unique URL can corroborate an assignment."""
    counts = Counter(lesson.id for lesson in lessons)
    by_id = {str(lesson.id): lesson for lesson in lessons if counts[lesson.id] == 1}
    external_ids = Counter(item.external_id for item in webinars if item.external_id)
    urls = Counter(item.url for item in webinars if item.url)
    return {
        item: by_id[item.external_id] for item in webinars
        if item.external_id and item.external_id in by_id and external_ids[item.external_id] == 1
        and item.url and urls[item.url] == 1
    }


def _different_level(lesson: FullEvent, hit: Webinar, item: Webinar, anchors: dict[Webinar, FullEvent]) -> bool:
    """Two English levels can reuse a number. Require positive evidence for the other class."""
    own_levels = _levels(_group_text(lesson.lesson_team.name)) if lesson.lesson_team else []
    advertised = _levels(_group_text(item.title))
    if not lesson.lesson_team or len(own_levels) != 1:
        return False
    if len(advertised) == 1 and advertised[0][0] != own_levels[0][0]:
        return True
    own, other = anchors.get(hit), anchors.get(item)
    if not (own and own.lesson_team == lesson.lesson_team and other and other.lesson_team and _is_english(other)):
        return False
    other_levels = _levels(_group_text(other.lesson_team.name))
    return (
        len(other_levels) == 1 and own_levels[0][0] != other_levels[0][0]
        and lesson.lesson_team.id != other.lesson_team.id
        and item.start <= other.start_time < other.end_time <= item.end
        and bool(_named_teachers(other, item)) and _english_team_agrees(other, item)
    )


def _competing_event(
    lesson: FullEvent, webinars: list[Webinar], options: list[Webinar],
    hit: Webinar, anchors: dict[Webinar, FullEvent],
) -> bool:
    # A different title may still claim this particular lesson.
    if any(
        item is not hit and item.external_id == str(lesson.id) and not _CANCELLED.search(item.words)
        and item.start < lesson.end_time and lesson.start_time < item.end
        for item in webinars
    ):
        return True
    # A webinar naming the same class but omitting the teacher must not be
    # discarded before checking whether the class has more than one meeting.
    codes = _team_groups(lesson) or _cycle_groups(lesson)
    for item in options:
        title = _group_text(item.title)
        if item is hit or not codes.intersection(_GROUP.findall(title)):
            continue
        if not _is_english(lesson) or not _different_level(lesson, hit, item, anchors):
            return True
    return False


def _collect_candidates(
    lessons: list[FullEvent], webinars: list[Webinar], anchors: dict[Webinar, FullEvent],
) -> tuple[dict[Webinar, list[FullEvent]], set[UUID]]:
    by_webinar: dict[Webinar, list[FullEvent]] = defaultdict(list)
    ambiguous = {key for key, count in Counter(lesson.id for lesson in lessons).items() if count > 1}
    for lesson in lessons:
        options = _possible(lesson, webinars)
        surnames = {name.split()[0] for name in _teachers(lesson) if name}
        # A bare Java title competes even with a named webinar, including one
        # that has no URL. Resolve the teacher and the ID only after counting.
        if _is_java(lesson):
            hits = options
        else:
            hits = [item for item in options if any(f" {name} " in f" {item.words} " for name in surnames)]
        if not surnames or len(hits) != 1 or _competing_event(lesson, webinars, options, hits[0], anchors):
            ambiguous.add(lesson.id)
        for item in hits:
            by_webinar[item].append(lesson)
    return by_webinar, ambiguous


def _named_class(item: Webinar, lessons: list[FullEvent], anchored: bool) -> bool:
    if not set.intersection(*(_named_teachers(lesson, item) for lesson in lessons)):
        return False
    if len(lessons) > 1:
        return anchored and _same_class_session(item, lessons)
    return len(_teachers(lessons[0])) == 1 or (anchored and _covers_session(item, lessons))


def _philosophy_match(item: Webinar, lessons: list[FullEvent]) -> bool:
    title = _group_text(item.title)
    stated = set(_GROUP.findall(title))
    if _GROUP_LABEL.search(title) and not stated:
        return False
    return all(
        _named_teachers(lesson, item) and (not stated or stated == _team_groups(lesson))
        and _title_agrees_with_team(lesson)
        for lesson in lessons
    )


def _verified(item: Webinar, lessons: list[FullEvent], groups: list[str] | None, anchored: bool) -> bool:
    english = [lesson for lesson in lessons if _is_english(lesson) and lesson.instructors is not None]
    if english and (
        len(english) != len(lessons) or not all(_english_team_agrees(lesson, item) for lesson in english)
    ):
        return False
    if groups is not None:
        return _complete_group_match(item, groups, lessons, anchored)
    java = any(_is_java(lesson) for lesson in lessons)
    if java and not all(_java_match(lesson, item, anchored) for lesson in lessons):
        return False
    if english or (java and len(lessons) > 1):
        return _named_class(item, lessons, anchored)
    if any(lesson.instructors is not None and _words(lesson.course_name).startswith("философия технологии мышления")
           for lesson in lessons):
        return _philosophy_match(item, lessons)
    return all(len(_teachers(lesson)) == 1 or _named_teachers(lesson, item) for lesson in lessons)


def match(lessons: list[FullEvent], webinars: list[Webinar]) -> list[MtsLinkBody]:
    """Share a meeting only across consecutive lessons or an exact list of parallel groups."""
    anchors = _anchors(lessons, webinars)
    by_webinar, ambiguous = _collect_candidates(lessons, webinars, anchors)
    result = []
    for item, candidates in by_webinar.items():
        if not item.url or any(lesson.id in ambiguous for lesson in candidates):
            continue
        reference = anchors.get(item)
        anchored = any(lesson is reference for lesson in candidates)
        if reference and not anchored and reference.start_time < item.end and item.start < reference.end_time:
            continue
        groups = _listed_groups(item.title)
        if not _verified(item, candidates, groups, anchored):
            continue
        for lesson in candidates:
            if groups is None and any(
                other.id != lesson.id and other.start_time < lesson.end_time and lesson.start_time < other.end_time
                for other in candidates
            ):
                continue
            result.append(MtsLinkBody.model_validate({
                "lessonId": lesson.id, "url": item.url,
                "course": lesson.course_name if lesson.course_name != "unknown" else None,
            }))
    return result
