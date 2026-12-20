import datetime
import hashlib
from typing import Self

import pytz
from pydantic import BaseModel, Field
from starlette import status
from starlette.exceptions import HTTPException

from ..modeus import schema as modeus_schema
from ..lms import schema as lms_schema
from ..netology import schema as netology_schema
from ..upstream_health import ServiceName


def now_dt_utc() -> datetime.datetime:
    return datetime.datetime.now(tz=datetime.UTC)


class UtmnResponse(BaseModel):
    modeus_events: list[modeus_schema.FullEvent]
    lms_events: list[lms_schema.ModuleResponse]


class ServiceFailure(BaseModel):
    """One upstream service that failed while this calendar was built."""
    service: ServiceName
    error: str
    # True when the service's part of the calendar is stale data from an
    # earlier successful fetch, False when there was nothing to fall back on
    # and the part is empty.
    from_cache: bool = False
    # When that stale data was actually fetched from the service.
    cached_at: datetime.datetime | None = None


class BulkResponse(BaseModel):
    netology: netology_schema.SerializedEvents
    utmn: UtmnResponse

    def change_timezone(self, timezone_name: str, *, week: modeus_schema.ModeusTimeBody | None = None) -> Self:
        try:
            timezone = pytz.timezone(timezone_name)
        except pytz.exceptions.UnknownTimeZoneError:
            raise HTTPException(detail="Wrong timezone", status_code=status.HTTP_400_BAD_REQUEST) from None
        if week is not None:
            # Compare calendar days for date-only tasks, local instants for exact deadlines.
            first, last = week.time_min.date(), week.time_max.date()
            self.netology.homework = [
                task for task in self.netology.homework if task.deadline is not None
                and first <= task.deadline.astimezone(
                    datetime.UTC if task.deadline_is_date_only else timezone,
                ).date() <= last
            ]
        for homework in self.netology.homework:
            if homework.deadline:
                homework.deadline = homework.deadline.astimezone(timezone)
        for webinar in self.netology.webinars:
            if webinar.starts_at:
                webinar.starts_at = webinar.starts_at.astimezone(timezone)
            if webinar.ends_at:
                webinar.ends_at = webinar.ends_at.astimezone(timezone)

        for modeus_event in self.utmn.modeus_events:
            modeus_event.start_time = modeus_event.start_time.astimezone(timezone)
            modeus_event.end_time = modeus_event.end_time.astimezone(timezone)

        for lms_event in self.utmn.lms_events:
            lms_event.dt_start = lms_event.dt_start.astimezone(timezone)
            lms_event.dt_end = lms_event.dt_end.astimezone(timezone)
        return self


class CalendarResponse(BulkResponse):
    cached_at: datetime.datetime = Field(default_factory=now_dt_utc, alias="cached_at")
    # Upstream services that were down when this calendar was built. The
    # frontend warns the user instead of silently showing an incomplete week.
    failures: list[ServiceFailure] = Field(default_factory=list)

    def get_hash(self) -> str:
        # BulkResponse ignores cached_at and failures: only the events count.
        dump = BulkResponse(**self.model_dump(by_alias=True)).model_dump_json(by_alias=True)
        return hashlib.md5(dump.encode()).hexdigest()


class RefreshedCalendarResponse(CalendarResponse):
    changed: bool
