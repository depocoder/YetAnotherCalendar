import axios from 'axios';
import { saveLinkToEvent, getMtsLinks } from './api';

jest.mock('axios', () => ({post: jest.fn(), interceptors: {response: {use: jest.fn()}}}));

beforeEach(() => {
    jest.clearAllMocks();
    localStorage.clear();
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
    expect(axios.post).not.toHaveBeenCalled();
});
