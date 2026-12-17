import React from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { toast } from 'react-toastify';
import ModeusDaySchedulePage from './ModeusDaySchedulePage';
import * as api from '../services/api';

jest.mock('../components/Calendar/ExitBtn', () => () => null);
jest.mock('react-toastify', () => ({toast: {
    info: jest.fn(), success: jest.fn(), error: jest.fn(), warning: jest.fn(),
}}));
jest.mock('../services/api', () => ({
    getDayEvents: jest.fn(), getModeusProfiles: jest.fn(), getMtsLinks: jest.fn(),
    saveLinkToEvent: jest.fn(), updateLinkToEvent: jest.fn(), deleteLinkFromEvent: jest.fn(),
    getTutorTokenFromLocalStorage: jest.fn(),
    getWeeklyUsersCount: jest.fn(), getLinkRedirectMetrics: jest.fn(),
}));

const lesson = (id, course, hour, code = 'unknown') => ({
    id, course_name: course, name: course, is_lxp: false,
    start: `2026-10-12T${hour}:00:00+03:00`,
    end: `2026-10-12T${hour}:45:00+03:00`,
    teacher_full_name: 'Иванов Иван Иванович',
    cycle_realization: {id, code, name: 'Лекционное занятие'},
    mts_url: `https://yetanothercalendar.ru/api/mts/${id}`,
});

beforeEach(() => {
    jest.clearAllMocks();
    localStorage.clear();
    localStorage.setItem('tutorToken', 'test-tutor');
    localStorage.setItem('autoGenerateMessage', 'true');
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
    api.updateLinkToEvent.mockResolvedValue({status: 200});
    api.deleteLinkFromEvent.mockResolvedValue({status: 204});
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
    api.getMtsLinks.mockResolvedValue({status: 200, data: {links: {}}});
    renderSchedule();
    fireEvent.change(screen.getByLabelText(/Выберите дату/), {target: {value: '2026-10-12'}});
    change(await screen.findByLabelText(/Ссылка на вебинар для занятия «Математика/), 'https://example.com/first');
    change(screen.getByLabelText(/Ссылка на вебинар для занятия «Физика/), 'https://example.com/second');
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

afterEach(() => jest.restoreAllMocks());

const change = (field, value) => fireEvent.change(field, {target: {value}});
const firstEditor = () => within(screen.getByRole('group', {name: /Математика/}));

test('filters a day and updates just the selected lesson in a shared group', async () => {
    api.getModeusProfiles.mockResolvedValue([{name: 'Информационные системы', specialtyId: '09.03.02'}]);
    api.getDayEvents.mockResolvedValue({status: 200, data: [
        lesson('second', 'Физика', '11', 'shared'), lesson('first', 'Математика', '09', 'shared'),
    ]});
    renderSchedule();
    change(screen.getByLabelText(/Выберите дату/), '2026-10-12');
    change(screen.getByLabelText(/Год поступления/), '2025');
    fireEvent.click(screen.getByRole('button', {name: /Расширенные настройки/}));
    await screen.findByRole('option', {name: 'Информационные системы'});
    change(screen.getByLabelText(/Профиль подготовки/), 'Информационные системы');
    await waitFor(() => expect(api.getDayEvents).toHaveBeenLastCalledWith(
        '2026-10-12', [2025], ['Информационные системы'], ['09.03.02']
    ));
    fireEvent.click(await screen.findByRole('button', {name: /Редактировать/}));
    const first = firstEditor().getByRole('textbox');
    const second = screen.getByDisplayValue('https://example.com/second');
    change(first, 'https://example.com/updated');
    expect(second).toHaveValue('https://example.com/second');
    fireEvent.click(firstEditor().getByText('Сохранить изменения'));
    await firstEditor().findByText('Сохранено');
    expect(api.updateLinkToEvent).toHaveBeenCalledTimes(1);
    expect(api.updateLinkToEvent).toHaveBeenCalledWith('first', 'https://example.com/updated', 'Математика');
    expect(api.saveLinkToEvent).not.toHaveBeenCalled();
    expect(second).toHaveValue('https://example.com/second');
});

test('cancelling or failing deletion keeps both links, then removes only the chosen one', async () => {
    const confirm = jest.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true);
    api.deleteLinkFromEvent.mockResolvedValueOnce({status: 500});
    renderSchedule();
    const first = await screen.findByDisplayValue('https://example.com/first');
    const second = screen.getByDisplayValue('https://example.com/second');
    const remove = firstEditor().getByText('Удалить ссылку');
    fireEvent.click(remove);
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('Математика'));
    expect(api.deleteLinkFromEvent).not.toHaveBeenCalled();
    fireEvent.click(remove);
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('Не удалось удалить')));
    expect(first).toHaveValue('https://example.com/first');
    fireEvent.click(remove);
    await waitFor(() => expect(first).toHaveValue(''));
    expect(api.deleteLinkFromEvent.mock.calls).toEqual([['first'], ['first']]);
    expect(second).toHaveValue('https://example.com/second');
    expect(firstEditor().queryByText('Удалить ссылку')).toBeNull();
    fireEvent.click(screen.getByText('Сформировать сообщение'));
    const message = screen.getAllByRole('textbox').find(input => input.readOnly).value;
    expect(message).not.toContain('/api/mts/first');
    expect(message).toContain('/api/mts/second');
    expect(api.updateLinkToEvent).not.toHaveBeenCalled();
});

test('a failed edit can be cancelled and clearing the input never deletes a saved link', async () => {
    api.updateLinkToEvent.mockResolvedValueOnce({status: 422});
    renderSchedule();
    const first = await screen.findByDisplayValue('https://example.com/first');
    change(first, 'ftp://example.com/webinar');
    fireEvent.click(firstEditor().getByText('Сохранить изменения'));
    expect(api.updateLinkToEvent).not.toHaveBeenCalled();
    change(first, 'https://example.com/updated');
    fireEvent.click(screen.getByText('Сохранить все ссылки'));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('Не удалось сохранить')));
    expect(first).toHaveValue('https://example.com/updated');
    expect(api.updateLinkToEvent).toHaveBeenCalledTimes(1);
    change(first, '');
    expect(firstEditor().getByText('Сохранить изменения')).toBeDisabled();
    fireEvent.click(firstEditor().getByText('Отменить'));
    expect(first).toHaveValue('https://example.com/first');
    expect(api.deleteLinkFromEvent).not.toHaveBeenCalled();
});

test('a failed lookup blocks writes instead of treating existing links as new', async () => {
    api.getMtsLinks.mockResolvedValue({status: 503});
    renderSchedule();
    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить сохранённые ссылки');
    expect(firstEditor().getByRole('textbox')).toBeDisabled();
    expect(screen.queryByText('Сохранить все ссылки')).toBeNull();
});

test('a tutor session is required to load the classroom schedule', async () => {
    api.getTutorTokenFromLocalStorage.mockReturnValue(null);
    renderSchedule();
    expect(await screen.findByText('Вход преподавателя')).toBeInTheDocument();
    expect(api.getDayEvents).not.toHaveBeenCalled();
    expect(api.getMtsLinks).not.toHaveBeenCalled();
});

test('bulk save only writes the changed address, keeping the other lesson in the message', async () => {
    renderSchedule();
    const first = await screen.findByDisplayValue('https://example.com/first');
    change(first, 'https://example.com/revised');
    fireEvent.click(screen.getByText('Сохранить все ссылки'));
    await screen.findByText(/Сгенерированное сообщение/);
    expect(api.updateLinkToEvent.mock.calls).toEqual([['first', 'https://example.com/revised', 'Математика']]);
    expect(api.saveLinkToEvent).not.toHaveBeenCalled();
    const message = screen.getAllByRole('textbox').find(input => input.readOnly).value;
    expect(message).toContain('/api/mts/first');
    expect(message).toContain('/api/mts/second');
});

test('a late response for the previous filter cannot replace the current links', async () => {
    let finish;
    api.getMtsLinks.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    renderSchedule();
    await waitFor(() => expect(api.getMtsLinks).toHaveBeenCalledTimes(1));
    change(screen.getByLabelText(/Год поступления/), '2025');
    await screen.findByDisplayValue('https://example.com/first');
    await act(async () => finish({status: 200, data: {links: {first: 'https://example.com/old'}}}));
    expect(firstEditor().getByRole('textbox')).toHaveValue('https://example.com/first');
});
