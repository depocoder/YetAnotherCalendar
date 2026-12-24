import datetime
import re
from typing import Annotated, Any
from urllib.parse import urljoin

from collections.abc import Iterable

from fastapi import Header, Query
from pydantic import AfterValidator, BaseModel, Field, computed_field, model_validator, ConfigDict
from loguru import logger

from yet_another_calendar.settings import settings
from yet_another_calendar.web.api.modeus.schema import ModeusTimeBody
from yet_another_calendar.web.api.validators import OptionalUTCDate
from .subtitles import subtitle_url

_DATE_PATTERN = re.compile(r"(?<!\d)(\d{2})[^\w]+(\d{2})[^\w]+(?:\d{2})?(\d{2})(?!\d)")


def _assume_utc(value: datetime.datetime) -> datetime.datetime:
    """Unzoned Netology times use the same UTC clock as the weekly filter."""
    return value.replace(tzinfo=datetime.UTC) if value.tzinfo is None else value


Deadline = Annotated[datetime.datetime, AfterValidator(_assume_utc)]


def deadline_from_title(title: str) -> datetime.datetime | None:
    """The "DD.MM.YY(YY)" date Netology writes into homework titles ("дедлайн 09.09.2026")."""
    match = _DATE_PATTERN.search(title)
    if not match:
        return None
    try:
        day, month, year = match.groups()
        day = "01" if day == "00" else day
        month = "01" if month == "00" else month
        normalized_date = f"{day}.{month}.{year}"
        return datetime.datetime.strptime(normalized_date, "%d.%m.%y").replace(tzinfo=datetime.UTC)
    except (OverflowError, ValueError) as e:
        logger.exception(f"Error in deadline validation: {title}. Exception: {e}")
        return None


def review_status(
        item_type: str | None, passed: bool | None, task_type: str | None,
        expert_status: str | None, has_solutions: bool,
) -> str | None:
    """What became of a homework: None while nothing was sent.

    An expert's own statuses (accepted, rework...) pass through. Otherwise:
    "review" - sent to an expert, not reviewed yet; "submitted" - self-study
    homework sent (nobody reviews it); "passed" - a test done.
    """
    if expert_status:
        return expert_status
    if task_type == "common" and has_solutions:
        return "review"
    if passed:
        return "submitted" if item_type == "task" else "passed"
    return None


class NetologyCreds(BaseModel):
    """Netology creds."""

    username: str
    password: str = Field(repr=False)


class NetologyCookies(BaseModel):
    rails_session: str = Field(alias="_netology-on-rails_session")


async def get_cookies_from_headers(
        rails_session: Annotated[str, Header(alias="_netology-on-rails_session")],
) -> NetologyCookies:
    return NetologyCookies.model_validate({
        "_netology-on-rails_session": rails_session,
    })


def normalize_calendar_ids(calendar_ids: Iterable[int]) -> int | tuple[int, ...]:
    """Normalize calendar ids to a canonical cache-friendly value.

    A single id stays a plain int, so cache keys for existing
    single-course users don't change. Multiple ids become a sorted
    unique tuple, so the key doesn't depend on the order of query params.
    """
    unique_ids = sorted(set(calendar_ids))
    if len(unique_ids) == 1:
        return unique_ids[0]
    return tuple(unique_ids)


async def get_calendar_ids_from_query(
        calendar_id: Annotated[list[int] | None, Query()] = None,
) -> int | tuple[int, ...]:
    """Parse one or more repeated calendar_id query params."""
    if not calendar_id:
        return settings.netology_default_course_id
    return normalize_calendar_ids(calendar_id)


class NetologyProgramId(BaseModel):
    """Netology program id."""
    id: int
    title: str
    url_code: str | None = Field(default=None, alias="urlcode")
    type: str | None = Field(default=None)
    # Some listed programs (e.g. "Вводный курс") are not professions and
    # have no schedule endpoint - the frontend disables those in the picker.
    has_schedule: bool | None = None


class CoursesResponse(BaseModel):
    """Program id."""
    programs: list[NetologyProgramId]

    @staticmethod
    def _unify_it_spelling(text: str) -> str:
        """Netology titles mix Latin 'IT' and Cyrillic 'ИТ' — unify for matching.

        Both compared strings get the same replacement, so matching works
        regardless of which spelling the title or the setting uses.
        """
        return text.lower().replace("ит", "it")

    def get_utmn_program(self) -> NetologyProgramId | None:
        course_name = self._unify_it_spelling(settings.netology_course_name)
        for program in self.programs:
            title_lower = program.title.lower()
            if course_name in self._unify_it_spelling(title_lower):
                if "вводный" in title_lower:
                    continue
                return program


class BaseLesson(BaseModel):
    id: int
    lesson_id: int
    type: str
    title: str
    block_title: str


class LessonWebinar(BaseLesson):
    starts_at: datetime.datetime | None = Field(default=None)
    ends_at: datetime.datetime | None = Field(default=None)
    status: str | None = Field(default=None)
    experts: list[dict[str, Any]] | None = Field(default=None)
    video_url: str | None = None
    webinar_url: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def subtitles_url(self) -> str | None:
        """On-demand Russian WebVTT download. No player requests during calendar loading."""
        return subtitle_url(self.video_url)

    def is_suitable_time(self, time_min: datetime.datetime, time_max: datetime.datetime) -> bool:
        """Check if lesson have suitable time"""
        if not self.starts_at or time_min > self.starts_at:
            return False
        if not self.ends_at or self.ends_at > time_max:
            return False
        return True


# noinspection PyNestedDecorators
class LessonTask(BaseLesson):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    path: str
    deadline: Deadline | None = Field(default=None)
    # Keep this distinction through cache round trips, including deadlines exactly at midnight.
    deadline_is_date_only: bool = False
    passed: bool = Field()
    # "common" homework goes to an expert, "independent" is self-check;
    # None for tests and for calendars cached before this was read.
    task_type: str | None = None
    review_status: str | None = None
    # The expert's word ("good"), when the homework is graded.
    score: str | None = None

    @model_validator(mode='before')
    @classmethod
    def review_validation(cls, data: Any) -> Any:
        """Read the review of the homework from its lesson_task (a cached calendar has it read already)."""
        if not isinstance(data, dict) or 'review_status' in data:
            return data
        lesson_task = data.get('lesson_task') or {}
        homework = lesson_task.get('homework') or {}
        return {
            **data,
            'task_type': lesson_task.get('task_type'),
            'score': homework.get('score'),
            'review_status': review_status(
                data.get('type'), data.get('passed'), lesson_task.get('task_type'),
                homework.get('status'), bool(homework.get('solutions')),
            ),
        }

    @computed_field  # type: ignore
    @property
    def url(self) -> str:
        return urljoin(settings.netology_url, self.path)

    @model_validator(mode='before')
    @classmethod
    def deadline_validation(cls, data: Any) -> Any:
        """Prefer the provider's deadline over the date printed in a task title."""
        if not isinstance(data, dict) or 'deadline_is_date_only' in data:
            return data
        deadline = (data.get('lesson_task') or {}).get('deadline')
        # Older cached tasks stored the date from the title as a midnight timestamp.
        if not deadline and 'review_status' not in data:
            deadline = data.get('deadline')
        if isinstance(deadline, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', deadline):
            midnight = datetime.datetime.fromisoformat(deadline).replace(tzinfo=datetime.UTC)
            return {**data, 'deadline': midnight, 'deadline_is_date_only': True}
        if deadline:
            return {**data, 'deadline': deadline}
        day = deadline_from_title(str(data.get('title', '')))
        if day is not None:
            return {**data, 'deadline': day, 'deadline_is_date_only': True}
        return data

    def is_suitable_time(self, time_min: datetime.datetime, time_max: datetime.datetime) -> bool:
        """Check if lesson has suitable time"""
        return self.deadline is not None and _assume_utc(time_min) <= self.deadline <= _assume_utc(time_max)


class NetologyProgram(BaseModel):
    lesson_items: list[dict[str, Any]]

    def recording_for(self, webinar: dict[str, Any]) -> str | None:
        """A lesson can have multiple parallel webinars and unrelated video lectures."""
        reference = webinar.get("webinar_id")
        if not reference or webinar.get("locked"):
            return None
        related = [
            item for item in self.lesson_items
            if item.get("lesson_id") == webinar.get("lesson_id") and item.get("webinar_id") == reference
        ]
        videos = [item for item in related if item.get("type") == "video"]
        if len(videos) != 1 or sum(item.get("type") == "webinar" for item in related) != 1:
            return None
        video = videos[0]
        if video.get("locked") or any(
            video.get(key) and video[key] != webinar.get(key) for key in ("starts_at", "ends_at")
        ):
            return None
        url = video.get("video_url")
        return url if isinstance(url, str) and subtitle_url(url) else None


class CalendarResponse(BaseModel):
    lessons: list[NetologyProgram]
    block_title: str = Field(alias="title")

    @staticmethod
    def filter_lessons(
            block_title: str,
            program: NetologyProgram, time_min: datetime.datetime, time_max: datetime.datetime,
            *, include_boundary_days: bool = False,
    ) -> tuple[list[LessonTask], list[LessonWebinar]]:
        """Filter lessons by time and status."""
        homework_events, webinars = [], []
        # A cached week serves all time zones. A deadline on either adjacent UTC
        # day may belong to this week locally. The standalone API still uses UTC.
        margin = datetime.timedelta(days=int(include_boundary_days))
        homework_start = time_min - margin
        homework_end = time_max.replace(microsecond=999999) + margin
        for lesson in program.lesson_items:
            if lesson['type'] in ["task", "test", "quiz"]:
                homework = LessonTask(**lesson, block_title=block_title)
                if homework.is_suitable_time(homework_start, homework_end):
                    homework_events.append(homework)
                    continue
            if lesson['type'] == "webinar":
                webinar = LessonWebinar(**lesson, block_title=block_title)
                if webinar.is_suitable_time(time_min, time_max):
                    if not webinar.video_url:
                        webinar.video_url = program.recording_for(lesson)
                    webinars.append(webinar)
                    continue
        return homework_events, webinars

    def get_serialized_lessons(
            self, body: ModeusTimeBody, *, include_boundary_days: bool = False,
    ) -> tuple[list[Any], list[Any]]:
        filtered_webinars = []
        filtered_homework = []
        time_min = body.time_min
        time_max = body.time_max
        for lesson in self.lessons:
            homework_events, webinars_events = self.filter_lessons(
                self.block_title, lesson, time_min, time_max, include_boundary_days=include_boundary_days,
            )
            filtered_homework.extend(homework_events)
            filtered_webinars.extend(webinars_events)
        return filtered_homework, filtered_webinars


class ExtendedLesson(LessonWebinar):
    passed: bool
    experts: list[dict[str, Any]] | None = Field(default=None)


class ExtendedLessonResponse(BaseModel):
    lesson_items: list[ExtendedLesson]

    def exclude_attachment(self) -> list[ExtendedLesson]:
        excluded_lessons = []
        for lesson in self.lesson_items:
            if lesson.type != 'attachment':
                excluded_lessons.append(lesson)
        return excluded_lessons


class DetailedProgram(BaseModel):
    id: int
    name: str
    start_date: OptionalUTCDate = Field(default=None)
    finish_date: OptionalUTCDate = Field(default=None)


class Program(BaseModel):
    # Netology lists some profession modules without a nested "program"
    # (e.g. upsell/family blocks) - they carry no schedule and are skipped.
    detailed_program: DetailedProgram | None = Field(default=None, alias='program')


class ProfessionResponse(BaseModel):
    """Professions modules info from Netology."""
    profession_modules: list[Program]

    def get_lesson_ids(self) -> set[int]:
        program_ids = set()
        for program in self.profession_modules:
            if program.detailed_program is not None:
                program_ids.add(program.detailed_program.id)
        return program_ids


class SerializedEvents(BaseModel):
    """Structure for displaying frontend."""
    homework: list[LessonTask]
    webinars: list[LessonWebinar]
