import React from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { toast } from 'react-toastify';
import ModeusDaySchedulePage from './ModeusDaySchedulePage';
import * as api from '../services/api';

jest.mock('../components/Calendar/ExitBtn', () => () => null);
jest.mock('react-toastify', () => ({toast: {
    info: jest.fn(), success: jest.fn(), error: jest.fn(), warning: jest.fn(),
}}));
jest.mock('../services/api', () => ({
    getDayEvents: jest.fn(), getModeusProfiles: jest.fn(), getMtsLinks: jest.fn(),
    saveLinkToEvent: jest.fn(), getTutorTokenFromLocalStorage: jest.fn(),
    getWeeklyUsersCount: jest.fn(), getLinkRedirectMetrics: jest.fn(),
}));

beforeEach(() => {
    jest.clearAllMocks();
    localStorage.clear();
    localStorage.setItem('tutorToken', 'test-tutor');
    localStorage.setItem('autoGenerateMessage', 'true');
    const lesson = (id, course, hour) => ({
        id, course_name: course, name: course, is_lxp: false,
        start: `2026-10-12T${hour}:00:00+03:00`,
        end: `2026-10-12T${hour}:45:00+03:00`,
        teacher_full_name: 'Иванов Иван Иванович',
        cycle_realization: {id, code: 'unknown', name: 'Лекционное занятие'},
        mts_url: `https://yetanothercalendar.ru/api/mts/${id}`,
    });
    api.getTutorTokenFromLocalStorage.mockReturnValue('test-tutor');
    api.getDayEvents.mockResolvedValue({status: 200, data: [
        lesson('second', 'Физика', '11'), lesson('first', 'Математика', '09'),
    ]});
    api.getModeusProfiles.mockResolvedValue([]);
    api.getWeeklyUsersCount.mockResolvedValue({weekly_users: 1});
    api.getLinkRedirectMetrics.mockResolvedValue({week: {}, month: {}});
    api.getMtsLinks.mockResolvedValue({status: 200, data: {links: {
        first: 'https://example.com/first', second: 'https://example.com/second',
    }}});
    api.saveLinkToEvent.mockResolvedValue({status: 200});
});

function renderSchedule() {
    render(<MemoryRouter initialEntries={['/admin/calendar-links']}>
        <Routes>
            <Route path="/admin/calendar-links" element={<ModeusDaySchedulePage />} />
            <Route path="/admin/login" element={<div>Вход преподавателя</div>} />
        </Routes>
    </MemoryRouter>);
}

async function saveLinks() {
    renderSchedule();
    fireEvent.change(screen.getByLabelText(/Выберите дату/), {target: {value: '2026-10-12'}});
    const save = await screen.findByRole('button', {name: /Сохранить все ссылки/});
    await waitFor(() => expect(save).toBeEnabled());
    fireEvent.click(save);
}

test.each([401, 403])('keeps the tutor session on an upstream Modeus %i', async status => {
    api.getDayEvents.mockResolvedValue({status, data: 'Unexpected exception: Modeus'});
    renderSchedule();
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('Не удалось загрузить события')));
    expect(localStorage.getItem('tutorToken')).toBe('test-tutor');
    expect(screen.queryByText('Вход преподавателя')).not.toBeInTheDocument();
});

test.each([401, 403])('stops saving links and requests a fresh tutor login on %i', async status => {
    api.saveLinkToEvent.mockResolvedValueOnce({status});
    await saveLinks();
    expect(await screen.findByText('Вход преподавателя')).toBeInTheDocument();
    expect(api.saveLinkToEvent).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem('tutorToken')).toBeNull();
});

test('schedule messages keep individual lessons in time order with their own links', async () => {
    await saveLinks();
    await screen.findByText(/Сгенерированное сообщение/);
    const message = screen.getAllByRole('textbox').find(input => input.readOnly).value;
    expect(message).toContain('**12 октября, понедельник**: \n');
    expect(message).toContain('**09:00 (мск)**');
    expect(message).toContain('**11:00 (мск)**');
    expect(message.indexOf('Математика')).toBeLessThan(message.indexOf('Физика'));
    expect(message).toContain('https://yetanothercalendar.ru/api/mts/first\n');
    expect(message).toContain('https://yetanothercalendar.ru/api/mts/second\n');
    expect(message).not.toContain('https://example.com/');
    expect(api.saveLinkToEvent).toHaveBeenCalledTimes(2);
});
