"""Strict Yandex matches and adversarial examples using synthetic schedules."""
import uuid
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from yet_another_calendar.web import yandex_sync
from yet_another_calendar.web.api.modeus.schema import CycleRealization, LessonTeam, ModeusCalendar, ShortPerson
from yet_another_calendar.web.api.mts import integration as mts
from yet_another_calendar.web.api.mts import yandex
from yet_another_calendar.tests.test_yandex_sync import JOIN, OTHER, TODAY, lesson, webinar

JAVA = "Бэкенд разработка: разработка серверной части программного приложения на Java"
JAVA_EVENT = "Бэкенд. Разработка серверной части программного приложения на Java"
ENGLISH = "Иностранный язык: английский (предпороговый уровень I)"
PHILOSOPHY = 'Философия: технологии мышления (мастерская "Человек: природа и этика")'
FACULTY = ("Соколова Анна Викторовна", "Волков Иван Петрович", "Лебедева Вера Андреевна")


def person(name):
    return ShortPerson(id=uuid.uuid4(), fullName=name)


def team(name):
    return LessonTeam(id=uuid.uuid4(), name=name)


def cycle(code):
    return CycleRealization(id=uuid.uuid4(), code=code, name="Цикл")


def test_realization_team_and_all_teachers_are_private_and_role_filtered():
    event, course, group = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    people = [person(name) for name in (*FACULTY, "Не преподаватель")]
    staff = [{"roleName": "Преподаватель" if p != people[-1] else "Студент", "_links": {
        "self": {"href": str(uuid.uuid4())}, "event": {"href": str(event)}, "person": {"href": str(p.id)},
    }} for p in people]
    calendar = ModeusCalendar.model_validate({"_embedded": {
        "events": [{"id": event, "name": "Пара", "description": None,
                    "start": lesson().start_time, "end": lesson().end_time, "_links": {
                        "lesson-realization-team": {"href": str(group)},
                        "course-unit-realization": {"href": str(course)},
                    }}],
        "event-locations": [{"eventId": event, "customLocation": "Нетология"}],
        "course-unit-realizations": [{"id": course, "name": ENGLISH}],
        "lesson-realization-teams": [{"id": group, "name": "АЯ_Pre-int1_26.03"}],
        "event-attendees": [*staff, staff[0]], "persons": [p.model_dump(by_alias=True) for p in people],
    }})
    result, = calendar.serialize_modeus_response()
    assert {p.full_name for p in result.instructors} == set(FACULTY)
    assert len(result.instructors) == 3
    assert result.lesson_team.id == group and result.course_id == course
    assert not {"lesson_team", "course_id", "instructors"}.intersection(result.model_dump())
    calendar.embedded.attendees.pop()
    result, = calendar.serialize_modeus_response()
    assert result.teacher_full_name in FACULTY
    calendar.embedded.people.pop(0)
    result, = calendar.serialize_modeus_response()
    assert result.instructors == ()


@pytest.mark.parametrize("practice", [False, True])
def test_bare_java_requires_unique_id_course_and_exact_time(practice):
    item = lesson(title=JAVA)
    item.cycle_realization = cycle("BE:JAVA П-01" if practice else "BE:JAVA Л-01")
    title = JAVA_EVENT + (". Группа П-01" if practice else ".")
    meeting = replace(webinar(name=title, end="17:10"), external_id=str(item.id))
    assert [m.lesson_id for m in yandex.match([item], [meeting])] == [item.id]
    for bad in (
        replace(meeting, external_id=None), replace(meeting, external_id=str(uuid.uuid4())),
        replace(meeting, start=meeting.start - timedelta(minutes=5)),
        replace(meeting, end=meeting.end - timedelta(minutes=1)),
        replace(meeting, title=title + " Сидоров"), replace(meeting, title="Отмена. " + title),
        replace(meeting, title=JAVA_EVENT + ". Группа П-02"),
        replace(meeting, title="Архитектура Java"), replace(meeting, url=None),
    ):
        assert not yandex.match([item], [bad])
    for competitor in (
        replace(meeting, url=None, external_id=None),
        replace(meeting, title="Другое занятие", url=OTHER),
        replace(meeting, title="Другое занятие", external_id=None),
    ):
        assert not yandex.match([item], [meeting, competitor])
    assert not yandex.match([item, lesson(title=JAVA)], [meeting])


def test_java_bare_and_named_webinars_compete_even_when_one_lacks_a_link():
    item = lesson(title=JAVA)
    item.instructors = (person(FACULTY[1]),)
    bare = replace(webinar(name=JAVA_EVENT, end="17:10"), external_id=str(item.id))
    named = webinar(OTHER, name=f"{JAVA_EVENT}. {FACULTY[1]}", end="17:10")
    assert not yandex.match([item], [named, bare])
    assert not yandex.match([item], [replace(bare, url=None), named])
    assert not yandex.match([item], [replace(named, title=JAVA_EVENT + ". Волков Андрей Андреевич")])
    assert not yandex.match([item], [bare, replace(named, title="Другое", external_id=str(item.id).upper())])
    assert not yandex.match([item], [replace(bare, external_id=[])])
    item.lesson_team = team("JAVA 26.03")
    assert not yandex.match([item], [replace(named, title=named.title + ". Группа 26.04", external_id=str(item.id))])


@pytest.mark.parametrize("extra", [f"({OTHER})", f'<a href="{OTHER}">ещё</a>', f"{OTHER}?key=test"])
def test_additional_embedded_link_blocks_import(extra):
    assert yandex._single_url(f"{JOIN} {extra}") is None


def test_java_consecutive_labs_require_one_teacher_and_same_team():
    first = lesson(title=JAVA)
    first.instructors = (person(FACULTY[1]),)
    first.lesson_team = team("JAVA П-01")
    first.cycle_realization, first.course_id = cycle("JAVA П-01"), uuid.uuid4()
    second = first.model_copy(update={
        "id": uuid.uuid4(), "start_time": lesson("19:20").start_time, "end_time": lesson("19:20").end_time,
    })
    name = f"{JAVA_EVENT}. Группа П-01. {FACULTY[1]}"
    meeting = replace(webinar(name=name), external_id=str(first.id))
    assert len(yandex.match([first, second], [meeting])) == 2
    assert not yandex.match([first, second], [replace(meeting, title=name.replace("П-01", "П-02"))])
    second.instructors = (person(FACULTY[1]),)
    assert not yandex.match([first, second], [meeting])


def english():
    first = lesson(title=ENGLISH)
    first.instructors = tuple(map(person, FACULTY))
    first.lesson_team = team("АЯ_Pre-int1_26.03_практика")
    first.course_id = uuid.uuid4()
    first.cycle_realization = cycle("АЯ ЛБ-91")
    second = first.model_copy(update={
        "id": uuid.uuid4(), "start_time": lesson("19:20").start_time, "end_time": lesson("19:20").end_time,
        "instructors": first.instructors[::-1],
    })
    meeting = replace(webinar(name=f"Ин. яз. Группа Pre-int 26.03. {FACULTY[1]}"), external_id=str(first.id))
    return first, second, meeting


def test_english_checks_any_number_of_teachers_independent_of_order():
    first, second, meeting = english()
    for name in (*FACULTY, ", ".join(FACULTY)):
        current = replace(meeting, title=meeting.title.replace(FACULTY[1], name))
        assert {m.lesson_id for m in yandex.match([second, first], [current])} == {first.id, second.id}
    for extra in (None, OTHER):
        rival = replace(meeting, title=meeting.title.replace(FACULTY[1], FACULTY[2]), url=extra, external_id=None)
        assert not yandex.match([first, second], [meeting, rival])
    second.instructors = ()
    assert not yandex.match([first, second], [meeting])


@pytest.mark.parametrize(("part", "replacement"), [
    ("26.03", "26.031"), ("26.03", "26.02"), ("Pre-int", "Int"), ("Pre-int", "Int+"),
    ("26.03", ""), ("26.03", "26.03a"), ("26.03", "АТ-08"), ("Pre-int", "Advanced"),
    ("Pre-int", "Upper Intermediate"), ("Pre-int", "Intermediate"), ("Pre-int", "B2"), ("Pre-int", "Pre-int2"),
    (FACULTY[1], "Волков Иван Николаевич"), (FACULTY[1], "Волков"),
])
def test_english_rejects_near_misses(part, replacement):
    first, second, meeting = english()
    bad = replace(meeting, title=meeting.title.replace(part, replacement))
    assert not yandex.match([first, second], [bad])


def test_english_rejects_duplicate_or_wrong_identity():
    first, second, meeting = english()
    assert not yandex.match([first, second], [replace(meeting, external_id=str(uuid.uuid4()))])
    assert not yandex.match([first, second], [meeting, replace(meeting, url=OTHER, title="Физика")])
    second.lesson_team = team(first.lesson_team.name)
    assert not yandex.match([first, second], [meeting])
    first.instructors += (person(FACULTY[1]),)
    assert not yandex.match([first], [replace(meeting, end=first.end_time)])


def test_english_rejects_conflicting_lesson_group_and_incomplete_teacher_name():
    first, second, meeting = english()
    second.name = "Практика 26.04"
    assert not yandex.match([first, second], [meeting])
    second.name = first.name
    first.instructors = second.instructors = (person("Волков Иван"), person("Волков Иван Николаевич"))
    assert not yandex.match([first, second], [meeting])


def test_english_consecutive_pairs_must_form_one_class():
    first, second, meeting = english()
    for update in (
        {"cycle_realization": cycle("АЯ ЛБ-92")}, {"course_id": uuid.uuid4()},
        {"instructors": tuple(map(person, FACULTY))},
    ):
        assert not yandex.match([first, second.model_copy(update=update)], [meeting])
    second.start_time += timedelta(days=1)
    second.end_time += timedelta(days=1)
    assert not yandex.match([first, second], [replace(meeting, end=second.end_time)])


def test_parallel_english_levels_reusing_the_same_number_need_independent_evidence():
    first, second, meeting = english()
    a, b, rival = english()
    a.lesson_team = b.lesson_team = team("АЯ_Int1_26.03")
    a.instructors = b.instructors = (person("Рогова Вера Петровна"),)
    meeting = replace(meeting, title=f"Ин. яз. Группа 26.03. {FACULTY[1]}")
    rival = replace(rival, title="Ин. яз. Группа 26.03. Рогова Вера Петровна", url=OTHER)
    lessons = [first, second, a, b]
    assert {link.lesson_id: str(link.url) for link in yandex.match(lessons, [meeting, rival])} == {
        first.id: JOIN, second.id: JOIN, a.id: OTHER, b.id: OTHER,
    }
    assert not yandex.match(lessons, [meeting, replace(rival, external_id=None)])
    first.instructors = (first.instructors[1],)
    for missing in (None, str(uuid.uuid4()), str(second.id)):
        singles = [replace(meeting, end=first.end_time, external_id=missing), replace(rival, end=a.end_time)]
        assert not yandex.match([first, a], singles)
    for spelling in ("Pre-int1", "Preint1", "Pre int1"):
        a.lesson_team = b.lesson_team = team(f"АЯ_{spelling}_26.03")
        assert not yandex.match(lessons, [meeting, rival])


def test_combined_english_does_not_bypass_the_level_check():
    first, second, meeting = english()
    second.start_time, second.end_time = first.start_time, first.end_time
    second.lesson_team = team("АЯ_Pre-int1_26.04_практика")
    meeting = replace(meeting, end=first.end_time, title=f"Ин. яз. Группы 26.03 и 26.04. Int. {FACULTY[1]}")
    assert not yandex.match([first, second], [meeting])


def philosophy():
    teacher, course = person(FACULTY[0]), uuid.uuid4()
    first, second = lesson(title=PHILOSOPHY), lesson(title=PHILOSOPHY)
    for index, item in enumerate((first, second)):
        item.instructors = (teacher,)
        item.course_id = course
        item.lesson_team = team(f"ФТМ-4 АТ-{15 + index} зачёт")
        item.cycle_realization = cycle(f"ФТМ-4 АТ-0{8 + index}")
    title = f"Зачет. Философия: технологии мышления. Группа АТ-15 и АТ-16. {FACULTY[0]}"
    return first, second, replace(webinar(name=title, end="17:10"), external_id=str(first.id))


def test_team_overrides_cycle_only_for_a_complete_anchored_set():
    first, second, meeting = philosophy()
    assert {m.lesson_id for m in yandex.match([second, first], [meeting])} == {first.id, second.id}
    assert not yandex.match([first], [meeting])
    assert not yandex.match([first, second], [replace(meeting, external_id=None)])
    assert not yandex.match([first, second], [replace(meeting, external_id=str(uuid.uuid4()))])
    for team_value in (None, first.lesson_team, team("АТ-15"), team("АТ-16 АТ-17"), team("АТ-160")):
        second.lesson_team = team_value
        assert not yandex.match([first, second], [meeting])


def test_conflicting_title_or_two_different_teachers_with_same_name_block_both_groups():
    first, second, meeting = philosophy()
    for code in ("АТ-19", "АТ-19а", "AT-19"):
        second.name = f"Зачёт группы {code}"
        assert not yandex.match([first, second], [meeting])
    second.name = "Зачёт"
    second.instructors = (person(FACULTY[0]),)
    assert not yandex.match([first, second], [meeting])


def test_single_philosophy_requires_full_name_and_consistent_group():
    first, _, meeting = philosophy()
    single = replace(meeting, title=meeting.title.replace(" и АТ-16", ""))
    assert len(yandex.match([first], [single])) == 1
    for wrong in (single.title.replace("АТ-15", "АТ-16"), single.title.replace("Анна", "Алёна")):
        assert not yandex.match([first], [replace(single, title=wrong)])
    for bad_code in ("АТ-16а", "АТ-16.2", "AT-16"):
        assert not yandex.match([first], [replace(single, title=single.title.replace("АТ-15", bad_code))])
    for code in ("АТ-19", "АТ-19а", "AT-19"):
        first.name = f"Аттестация группы {code}"
        assert not yandex.match([first], [single])


@pytest.mark.parametrize(("make", "title"), [
    (english, "Ин. яз. Группа Pre-int 26.03."),
    (philosophy, "Философия: технологии мышления. Группа АТ-16."),
])
def test_competing_event_with_only_group_or_id_blocks_the_whole_meeting(make, title):
    first, second, meeting = make()
    other = replace(meeting, title=title, start=second.start_time, url=OTHER, external_id=None)
    for rival in (other, replace(other, url=None), replace(other, title="Другое", external_id=str(second.id))):
        assert not yandex.match([first, second], [meeting, rival])


@pytest.mark.parametrize("make", [english, philosophy])
async def test_manual_links_and_deletions_win_for_new_matches(make, fake_redis_pool, monkeypatch):
    first, second, meeting = make()
    pool = fake_redis_pool
    monkeypatch.setattr(mts.settings, "yandex_layers", {2026: 123})
    monkeypatch.setattr(yandex, "fetch_webinars", AsyncMock(return_value=[meeting]))
    monkeypatch.setattr(yandex, "fetch_lessons", AsyncMock(return_value=[first, second]))
    await mts.save_link(pool, first.id, OTHER, "Ручной курс")
    assert await yandex_sync.sync_once(pool, TODAY) == 1
    assert await mts.get_links(pool, [first.id, second.id]) == {str(first.id): OTHER, str(second.id): JOIN}
    await mts.delete_link(pool, second.id)
    assert await yandex_sync.sync_once(pool, TODAY) == 0
    assert await mts.get_links(pool, [first.id, second.id]) == {str(first.id): OTHER}
    assert await mts.get_course(pool, first.id) == "Ручной курс"
