import datetime
import typing
import uuid
from collections import defaultdict
from typing import Self, Annotated

import jwt
from fastapi import HTTPException, Query
from fastapi import Header
from pydantic import BaseModel, Field, computed_field, model_validator, field_validator
from starlette import status

from yet_another_calendar.web.api.validators import OptionalUTCDate
from yet_another_calendar.settings import settings
from yet_another_calendar.web.api.utmn import schema as utmn_schema


class Creds(BaseModel):
    """Modeus creds."""

    username: str
    password: str = Field(repr=False)

    @field_validator("username")
    @classmethod
    def validate_time_min(cls, username: str) -> str:
        if "@" not in username and username.count('@') == 1:
            raise ValueError("Email must contain one @.")

        name, mail = username.split("@")
        if mail == "utmn.ru":
            mail = "study.utmn.ru"
        if mail != "study.utmn.ru":
            raise ValueError("Email must contain @study.utmn.ru.")
        return f"{name}@{mail}"


class ModeusTimeBody(BaseModel):
    time_min: datetime.datetime = Field(alias="timeMin")
    time_max: datetime.datetime = Field(alias="timeMax")

    @field_validator("time_min")
    @classmethod
    def validate_time_min(cls, time_min: datetime.datetime) -> datetime.datetime:
        time_min = time_min.replace(tzinfo=datetime.UTC)
        if time_min.weekday() != 0:
            raise ValueError("Weekday time_min must be Monday.")
        if time_min.second or time_min.hour or time_min.minute:
            raise ValueError("Time must me 00:00:00.")
        if time_min.tzinfo != datetime.UTC:
            raise ValueError("Time must be UTC.")
        return time_min

    @field_validator("time_max")
    @classmethod
    def validate_time_max(cls, time_max: datetime.datetime) -> datetime.datetime:
        time_max = time_max.replace(tzinfo=datetime.UTC)
        time_max += datetime.timedelta(hours=23, minutes=59, seconds=59)
        if time_max.weekday() != 6:
            raise ValueError("Weekday time_max must be Sunday.")
        if time_max.hour != 23 or time_max.second != 59 or time_max.minute != 59:
            raise ValueError("Time must me 23:59:59.")
        if time_max.tzinfo != datetime.UTC:
            raise ValueError("Time must be UTC.")
        return time_max

    def create_dump_date(self) -> dict[str, datetime.date]:
        """Create dump with date."""
        return {'timeMax': self.time_max.date(), 'timeMin': self.time_min.date()}


# noinspection PyNestedDecorators
class ModeusEventsBody(ModeusTimeBody):
    """Modeus search events body."""
    # A student's week fits one page this size, the way the Modeus UI asks;
    # a smaller page silently cut busy weeks short.
    size: int = Field(default=settings.modeus_search_page_size)
    attendee_person_id: list[uuid.UUID] = Field(alias="attendeePersonId")

    @model_validator(mode='after')
    def check_delta_days(self) -> Self:
        """
        Check delta between dates. It must be 7 days.
        """
        delta = self.time_max - self.time_min
        if delta.days != 6:
            raise ValueError("Defence between dates must be 7 days.")
        return self


class FullModeusPersonSearch(BaseModel):
    """Modeus search events body."""
    full_name: str = Field(alias="fullName", examples=["Комаев Азамат Олегович"])
    sort: str = Field(default="+fullName")
    size: int = Field(default=10)
    page: int = Field(default=0)


class Page(BaseModel):
    """Paging info Modeus attaches to search responses."""
    size: int
    total_elements: int = Field(alias="totalElements")
    total_pages: int = Field(alias="totalPages")
    number: int


class ProfilesSearchBody(BaseModel):
    """Modeus curriculum profiles search body (name is a substring filter)."""
    name: list[str] = Field(default=[])
    sort: str = Field(default="+name")
    size: int = Field(default=settings.modeus_search_page_size)
    page: int = Field(default=0)


class Profile(BaseModel):
    """Curriculum profile (профиль подготовки) as Modeus spells it."""
    id: str  # looks like a UUID, but a few real ones are not ("...fdqqq")
    name: str
    specialty_code: str | None = Field(alias="specialtyId", default=None)


class ProfilesEmbedded(BaseModel):
    profiles: list[Profile] = Field(default=[])


class ProfilesSearchResponse(BaseModel):
    """Modeus profiles search response (no _embedded at all when nothing matched)."""
    embedded: ProfilesEmbedded = Field(alias="_embedded", default_factory=ProfilesEmbedded)
    page: Page | None = None


# Latin letters folded into the Cyrillic ones they get confused with: the
# look-alikes (Latin a, c, o, ... typed inside a Russian word) plus i, so
# that "IT" and "ИТ" compare equal.
_LATIN_TO_CYRILLIC = str.maketrans("abcehikmoptxy", "авсеникмортху")


def normalize_profile_name(name: str) -> str:
    """Matching key for a profile name.

    Modeus and Netology keep renaming the programme between Latin "IT" and
    Cyrillic "ИТ", while the events search wants the exact current spelling.
    Comparing names by this key (case, punctuation, spacing and mixed
    scripts ignored) resolves either spelling to the real Modeus profile.
    """
    folded = name.casefold().translate(_LATIN_TO_CYRILLIC)
    return "".join(char for char in folded if char.isalnum())


class Location(BaseModel):
    id: uuid.UUID = Field(alias="eventId")
    custom_location: str | None = Field(alias="customLocation", default=None)

    @computed_field  # type: ignore
    @property
    def is_lxp(self) -> float:
        if not self.custom_location:
            return True
        return self.custom_location == 'LXP'


class Event(BaseModel):
    name: str = Field(alias="name")
    name_short: str | None = Field(alias="nameShort", default=None)
    description: str | None = Field(alias="description")
    start_time: datetime.datetime = Field(alias="start")
    end_time: datetime.datetime = Field(alias="end")
    id: uuid.UUID


class Href(BaseModel):
    href: str

    @computed_field  # type: ignore
    @property
    def id(self) -> uuid.UUID:
        return uuid.UUID(self.href.replace('/', ''))


class EventLinks(BaseModel):
    course_unit_realization: Href | None = Field(alias="course-unit-realization", default=None)
    cycle_realization: Href | None = Field(alias="cycle-realization", default=None)
    lesson_team: Href | None = Field(alias="lesson-realization-team", default=None)


class EventWithLinks(Event):
    links: EventLinks = Field(alias="_links")


class AttenderLink(BaseModel):
    self: Href
    event: Href
    person: Href


class Attender(BaseModel):
    links: AttenderLink = Field(alias="_links")
    role_name: str | None = Field(alias="roleName", default=None)


class ShortPerson(BaseModel):
    id: uuid.UUID
    full_name: str = Field(alias="fullName")


class Course(BaseModel):
    id: uuid.UUID
    name: str


class LessonTeam(BaseModel):
    id: uuid.UUID
    name: str


class CycleRealization(BaseModel):
    id: uuid.UUID
    name: str
    code: str


class CalendarEmbedded(BaseModel):
    events: list[EventWithLinks] = Field(alias="events", default=[])
    locations: list[Location] = Field(alias="event-locations", default=[])
    attendees: list[Attender] = Field(alias="event-attendees", default=[])
    people: list[ShortPerson] = Field(alias="persons", default=[])
    courses: list[Course] | None = Field(alias="course-unit-realizations", default=[])
    cycle_realizations: list[CycleRealization] = Field(alias="cycle-realizations", default=[])
    lesson_teams: list[LessonTeam] | None = Field(alias="lesson-realization-teams", default=None)


class FullEvent(Event, Location):
    teacher_full_name: str
    course_name: str
    cycle_realization: CycleRealization | str
    teacher_profile: utmn_schema.Teacher | None = Field(default=None)
    # Internal matching data. Do not expose the roster or change the calendar response.
    instructors: tuple[ShortPerson, ...] | None = Field(default=None, exclude=True, repr=False)
    lesson_team: LessonTeam | None = Field(default=None, exclude=True, repr=False)
    course_id: uuid.UUID | None = Field(default=None, exclude=True)

    @computed_field  # type: ignore
    @property
    def mts_url(self) -> str:
        return f"{settings.app_domain}/api/mts/{self.id}"


class ModeusCalendar(BaseModel):
    """Modeus calendar response."""
    embedded: CalendarEmbedded = Field(alias="_embedded")
    page: Page | None = None

    def serialize_modeus_response(
        self, skip_lxp: bool = True, skip_not_netology: bool = False,
        teachers_profiles: dict[str, utmn_schema.Teacher] | None = None,
    ) -> list[FullEvent]:
        """Serialize calendar api response from modeus."""
        locations = {location.id: location for location in self.embedded.locations}
        teachers = {teacher.id: teacher for teacher in self.embedded.people}
        courses = {course.id: course for course in self.embedded.courses} if self.embedded.courses else {}
        cycle_realizations = {cycle_realization.id: cycle_realization for cycle_realization in
                              self.embedded.cycle_realizations}
        teams = {team.id: team for team in self.embedded.lesson_teams or []}
        instructors: dict[uuid.UUID, dict[uuid.UUID, ShortPerson]] = defaultdict(dict)
        legacy_teachers: dict[uuid.UUID, ShortPerson] = {}
        incomplete = set()
        for attendee in self.embedded.attendees:
            event_id = attendee.links.event.id
            person = teachers.get(attendee.links.person.id)
            if (attendee.role_name or "").strip().casefold() == "преподаватель":
                if person and person.full_name.strip():
                    instructors[event_id][person.id] = person
                else:
                    incomplete.add(event_id)
            elif attendee.role_name is None and person:
                # Older responses without roles only support the display name.
                legacy_teachers[event_id] = person
        full_events = []
        for event in self.embedded.events:
            course_id = event.links.course_unit_realization.id if event.links.course_unit_realization else None
            cycle_id = event.links.cycle_realization.id if event.links.cycle_realization else None

            teacher_full_name = 'unknown'
            teacher_profile = None
            cycle_realization: CycleRealization | str = 'unknown'
            course_name = 'unknown'

            roster = tuple(instructors[event.id].values())
            if cycle_id:
                cycle_realization = cycle_realizations.get(cycle_id, cycle_realization)
            if course_id and course_id in courses:
                course_name = courses[course_id].name
            teacher = roster[-1] if roster else legacy_teachers.get(event.id)
            if teacher:
                teacher_full_name = teacher.full_name
                teacher_profile = teachers_profiles.get(teacher_full_name) if teachers_profiles else None
            location = locations[event.id]
            if skip_lxp and location.is_lxp:
                continue
            is_filtered_lesson = location.custom_location != settings.netology_location_name and skip_not_netology
            if not location.is_lxp and is_filtered_lesson:
                #  skip not netology lessons but not lxp
                continue
            full_events.append(FullEvent(**{
                "teacher_full_name": teacher_full_name, "course_name": course_name,
                "cycle_realization": cycle_realization,
                "instructors": () if event.id in incomplete else roster, "course_id": course_id,
                "lesson_team": teams.get(event.links.lesson_team.id) if event.links.lesson_team else None,
                "teacher_profile": teacher_profile,
                **event.model_dump(by_alias=True), **location.model_dump(by_alias=True),
            }))
        return full_events


class StudentsSpeciality(BaseModel):
    id: uuid.UUID = Field(alias="personId")
    flow_code: str | None = Field(alias="flowCode")
    learning_start_date: OptionalUTCDate = Field(alias="learningStartDate")
    learning_end_date: OptionalUTCDate = Field(alias="learningEndDate")
    specialty_code: str | None = Field(alias="specialtyCode")
    specialty_name: str | None = Field(alias="specialtyName")
    specialty_profile: str | None = Field(alias="specialtyProfile")


class ExtendedPerson(StudentsSpeciality, ShortPerson):
    pass


class PeopleEmbedded(BaseModel):
    persons: list[ShortPerson] = Field(default=[])
    students: list[StudentsSpeciality] = Field(default=[])


class SearchPeople(BaseModel):
    embedded: PeopleEmbedded = Field(alias="_embedded")

    def serialize_modeus_response(self) -> list[ExtendedPerson]:
        """Serialize search people response."""
        speciality_ids = {student.id: student for student in self.embedded.students}
        extended_people = []
        for person in self.embedded.persons:
            try:
                teacher_event = speciality_ids[person.id]
            except KeyError:
                continue
            extended_people.append(ExtendedPerson(**{
                **teacher_event.model_dump(by_alias=True), **person.model_dump(by_alias=True),
            }))
        return extended_people


def get_person_id(__jwt: str) -> str:
    try:
        decoded_token = jwt.decode(__jwt, options={"verify_signature": False})
        return decoded_token['person_id']
    except jwt.exceptions.DecodeError:
        raise HTTPException(
            detail="Modeus error. Can't decode token", status_code=status.HTTP_400_BAD_REQUEST,
        ) from None


def get_cookies_from_headers(modeus_jwt_token: Annotated[str, Header()]) -> str:
    return get_person_id(modeus_jwt_token)


async def get_time_from_query(
        time_min: Annotated[datetime.datetime, Query(alias="timeMin")],
        time_max: Annotated[datetime.datetime, Query(alias="timeMax")],
) -> ModeusTimeBody:
    return ModeusTimeBody.model_validate({
        "timeMin": time_min,
        "timeMax": time_max,
    })


class DayEventsRequest(BaseModel):
    date: datetime.date
    learning_start_year: list[int] = Field(alias="learningStartYear", examples=[[2024]])
    # Spelled as Modeus does today (Latin "IT", unlike the Netology course);
    # names are resolved against the live profile list anyway, see
    # integration.resolve_profile_names.
    profile_name: list[str] = Field(
        alias="profileName",
        examples=[["Разработка IT-продуктов и информационных систем"]],
        default=["Разработка IT-продуктов и информационных систем"],
    )
    specialty_code: list[str] = Field(alias="specialtyCode", examples=[["09.03.02"]], default=["09.03.02"])

    def to_search_payload(self) -> dict[str, typing.Any]:
        utc = datetime.UTC
        t_min = datetime.datetime.combine(self.date, datetime.time.min, tzinfo=utc)
        t_max = datetime.datetime.combine(self.date, datetime.time.max.replace(microsecond=0), tzinfo=utc)
        return {
            "timeMin": t_min.isoformat(),
            "timeMax": t_max.isoformat(),
            "learningStartYear": self.learning_start_year,
            "profileName": self.profile_name,
            "specialtyCode": self.specialty_code,
            "size": settings.modeus_search_page_size,
        }
