"""F06 acceptance: the API must keep both live sources when LMS times out."""
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from yet_another_calendar.tests import test_bulk_degradation as sample
from yet_another_calendar.web.api.bulk import integration, schema
from yet_another_calendar.web.api.modeus.schema import FullEvent

# Use the existing per-test memory cache and the three isolated upstream mocks.
_init_cache = sample._init_cache
upstreams = sample.upstreams


@pytest.mark.parametrize("cached", [False, True], ids=["empty-lms", "stale-lms"])
async def test_refresh_on_lms_timeout(
    client: httpx.AsyncClient, fastapi_app: FastAPI, upstreams: SimpleNamespace, cached: bool,
) -> None:
    fastapi_app.dependency_overrides[integration.modeus_integration.get_donor_token] = lambda: "offline"
    lesson = FullEvent.model_validate({
        "id": "00000000-0000-4000-8000-000000000006", "name": "Workshop", "description": None,
        "start": "2025-01-08T10:00:00Z", "end": "2025-01-08T11:30:00Z",
        "teacher_full_name": "Demo", "course_name": "Course", "cycle_realization": "Lab",
    })
    upstreams.modeus.return_value = [lesson]
    upstreams.lms.side_effect = httpx.ReadTimeout("simulated delay")
    if cached:
        await integration.store_calendar(
            sample.BODY, sample.CALENDAR_ID, sample.PERSON_ID, sample._calendar(lms_events=[sample.LMS_EVENT]),
        )

    response = await client.get(
        "/api/bulk/refresh_events/",
        params={
            "timeMin": "2025-01-06", "timeMax": "2025-01-12", "calendar_id": sample.CALENDAR_ID, "time_zone": "UTC",
        },
        headers={
            "modeus-person-id": sample.PERSON_ID, "lxp-id": "123", "lxp-token": "offline",
            "_netology-on-rails_session": "offline",
        },
    )

    assert response.status_code == 200
    result = schema.RefreshedCalendarResponse.model_validate(response.json())
    assert result.netology.webinars == [sample.WEBINAR]
    assert result.utmn.modeus_events == [lesson]
    assert result.utmn.lms_events == ([sample.LMS_EVENT] if cached else [])
    assert result.failures == [schema.ServiceFailure(
        service="lms", error="Upstream timed out", from_cache=cached, cached_at=sample.T0 if cached else None,
    )]
    for service in (upstreams.modeus, upstreams.netology, upstreams.lms):
        service.assert_awaited_once()
