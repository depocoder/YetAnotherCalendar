import axios from 'axios';
import { saveLinkToEvent, updateLinkToEvent, deleteLinkFromEvent, getMtsLinks, getYandexCalendars, saveYandexCalendars } from './api';

jest.mock('axios', () => ({
    get: jest.fn(), post: jest.fn(), put: jest.fn(), patch: jest.fn(), delete: jest.fn(),
    interceptors: {response: {use: jest.fn()}},
}));

beforeEach(() => {
    jest.clearAllMocks();
    localStorage.clear();
});

test('calendar configuration always requires tutor authorization', async () => {
    await expect(getYandexCalendars()).resolves.toMatchObject({status: 401});
    await expect(saveYandexCalendars({})).resolves.toMatchObject({status: 401});
    expect(axios.get).not.toHaveBeenCalled();
    expect(axios.put).not.toHaveBeenCalled();
    localStorage.setItem('tutorToken', 'test-tutor');
    const endpoint = expect.stringMatching(/\/api\/mts\/yandex-calendars$/);
    const config = {headers: {'Content-Type': 'application/json', Authorization: 'Bearer test-tutor'}};
    const calendars = {2025: 'https://calendar.360.yandex.ru/embed/week?layer_ids=123'};
    await getYandexCalendars();
    await saveYandexCalendars(calendars);
    expect(axios.get).toHaveBeenCalledWith(endpoint, config);
    expect(axios.put).toHaveBeenCalledWith(endpoint, {calendars}, config);
});

test('only writing a link sends tutor authorization', async () => {
    localStorage.setItem('tutorToken', 'test-tutor');
    await saveLinkToEvent('lesson', 'https://example.org/class', 'РКСП');
    expect(axios.post).toHaveBeenCalledWith(
        expect.stringMatching(/\/api\/mts\/link$/),
        {lessonId: 'lesson', url: 'https://example.org/class', course: 'РКСП'},
        {headers: {'Content-Type': 'application/json', Authorization: 'Bearer test-tutor'}},
    );
    await getMtsLinks(['lesson']);
    expect(axios.post.mock.calls[1][2].headers).not.toHaveProperty('Authorization');
});

test('without a tutor session no link is sent', async () => {
    await expect(saveLinkToEvent('lesson', 'https://example.org/class')).resolves.toMatchObject({status: 401});
    await expect(updateLinkToEvent('lesson', 'https://example.org/class')).resolves.toMatchObject({status: 401});
    await expect(deleteLinkFromEvent('lesson')).resolves.toMatchObject({status: 401});
    expect(axios.post).not.toHaveBeenCalled();
    expect(axios.patch).not.toHaveBeenCalled();
    expect(axios.delete).not.toHaveBeenCalled();
});

test('PUT, PATCH and DELETE use the selected lesson and tutor session', async () => {
    localStorage.setItem('tutorToken', 'test-tutor');
    const endpoint = expect.stringMatching(/\/api\/mts\/link\/first$/);
    const auth = {headers: {'Content-Type': 'application/json', Authorization: 'Bearer test-tutor'}};
    const url = 'https://example.org/updated';
    await updateLinkToEvent('first', url, 'РКСП');
    expect(axios.put).toHaveBeenCalledWith(endpoint, {url, course: 'РКСП'}, auth);
    await updateLinkToEvent('first', url);
    expect(axios.patch).toHaveBeenCalledWith(endpoint, {url}, auth);
    await deleteLinkFromEvent('first');
    expect(axios.delete).toHaveBeenCalledWith(endpoint, auth);
    expect(axios.post).not.toHaveBeenCalled();
});
