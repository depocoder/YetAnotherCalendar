import re
import uuid
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, Field, HttpUrl, field_validator

# Long enough for any Modeus course name, short enough to keep the Redis
# fields of the metric sane.
COURSE_NAME_LIMIT = 200


def calendar_url(layer: int) -> str:
    """Keep only the layer identifier. Shared links may contain the owner's uid."""
    return f"https://calendar.360.yandex.ru/embed/week?layer_ids={layer}&tz_id=Europe/Moscow"


def layer_id(url: str) -> int:
    """Only the public numeric layer is used in requests to the fixed widget host."""
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.netloc not in {"calendar.360.yandex.ru", "calendar.yandex.ru"}
        or not re.fullmatch(r"/(?:embed/)?(?:week|month|day)/?", parts.path)
        or parts.fragment or any(char.isspace() for char in url)
    ):
        raise ValueError("Expected a public Yandex Calendar widget URL")
    query = parse_qs(parts.query, keep_blank_values=True)
    ids = query.get("layer_ids", [])
    if len(ids) != 1 or not re.fullmatch(r"[1-9][0-9]{0,17}", ids[0]) or "private_token" in query:
        raise ValueError("Expected a single public layer_ids value")
    return int(ids[0])


class YandexCalendars(BaseModel, extra="forbid"):
    """One public calendar per admission year of the IT programme."""

    calendars: dict[int, str] = Field(max_length=12)

    @field_validator("calendars")
    @classmethod
    def validate_calendars(cls, values: dict[int, str]) -> dict[int, str]:
        seen: set[int] = set()
        cleaned = {}
        for year, url in values.items():
            if not 2000 <= year <= 2100 or len(url) > 2048:
                raise ValueError("Invalid admission year or URL length")
            layer = layer_id(url.strip())
            if layer in seen:
                raise ValueError("Each cohort needs its own calendar")
            seen.add(layer)
            cleaned[year] = calendar_url(layer)
        return cleaned


class MtsLinkPatch(BaseModel, extra="forbid"):
    """Change the webinar URL without changing the course."""

    url: HttpUrl = Field(examples=["https://webinar.example.org/room/42"])


class MtsLinkPut(MtsLinkPatch):
    """Replace all editable fields. An omitted course clears the attribution."""

    # The course this lesson belongs to, remembered so that follow-throughs
    # can be counted per course. Optional: links saved before the metric
    # existed, and lessons Modeus gives no course for, stay unattributed.
    course: str | None = Field(default=None, max_length=COURSE_NAME_LIMIT)


class MtsLinkBody(MtsLinkPut, extra="ignore"):
    lesson_id: uuid.UUID = Field(alias="lessonId")


class MtsLinkSaved(BaseModel):
    status: Literal["ok"] = "ok"


class MtsLinkRequest(BaseModel):
    lesson_ids: list[uuid.UUID] = Field(alias='lessonIds')


class MtsLinkResponse(BaseModel):
    links: dict[str, str]


class RedirectWindow(BaseModel):
    """Follow-throughs over one time window."""

    redirects: int = 0
    # Per course, biggest first. Lessons saved without a course are missing
    # here, so the courses can add up to less than `redirects`.
    courses: dict[str, int] = Field(default_factory=dict)


class MtsRedirectMetrics(BaseModel):
    """
    Anonymous usage of the links left on the lessons.

    Follow-throughs, not people: only counters are stored, so there is
    nobody to deduplicate by and every follow-through counts.
    """

    week: RedirectWindow
    month: RedirectWindow
