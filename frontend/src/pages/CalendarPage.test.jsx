import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { ToastContainer } from 'react-toastify';
import CalendarPage from './CalendarPage';
import LoginPage from './LoginPage';
import PrivateRoute from '../elements/PrivateRoute';
import * as api from '../services/api';
import { clearGradeSession } from '../services/gradeSession';

jest.mock('axios', () => ({interceptors: {response: {use: jest.fn()}}}));

jest.mock('../services/api', () => ({
    ...jest.requireActual('../services/api'),
    loginNetology: jest.fn(), getModeusPersonId: jest.fn(), loginLms: jest.fn(), getVaultStatus: jest.fn(),
    bulkEvents: jest.fn(), refreshBulkEvents: jest.fn(), getNetologyCourses: jest.fn(),
    getServicesHealth: jest.fn(), getMtsLinks: jest.fn(), getGrades: jest.fn(),
}));
jest.mock('../utils/dateUtils', () => ({
    ...jest.requireActual('../utils/dateUtils'),
    getCurrentWeekDates: () => ({start: '2026-10-12', end: '2026-10-18'}),
}));
jest.mock('../components/Calendar/DataPicker', () => () => null);
jest.mock('../components/Calendar/SimpleDatePicker', () => ({setDate}) => (
    <button onClick={() => setDate({start: '2026-10-19', end: '2026-10-25'})}>Следующая неделя</button>
));

beforeEach(() => {
    jest.clearAllMocks();
    clearGradeSession();
    localStorage.clear();
    window.history.replaceState({}, '', '/?cache_only=true');
    localStorage.setItem('modeus_person_id', '00000000-0000-0000-0000-000000000000');
    localStorage.setItem('calendarIds', '[45526]');
    api.getServicesHealth.mockResolvedValue({status: 'unknown', services: []});
    api.getVaultStatus.mockResolvedValue({active: false});
    api.getMtsLinks.mockResolvedValue({status: 200, data: {links: {}}});
});

test('cached mode works without tokens and prevents refresh, grades and course changes', async () => {
    api.bulkEvents.mockResolvedValue({data: {
        cached_at: '2026-10-10T12:00:00Z', failures: [],
        netology: {homework: [], webinars: []}, utmn: {modeus_events: [], lms_events: []},
    }});
    render(<BrowserRouter><PrivateRoute><CalendarPage /></PrivateRoute></BrowserRouter>);
    await waitFor(() => expect(api.bulkEvents).toHaveBeenCalledTimes(1));
    expect(api.bulkEvents.mock.calls[0][0]).toMatchObject({cacheOnly: true, sessionToken: null, lxpToken: null});
    expect(await screen.findByText('Просмотр сохраненного расписания')).toBeInTheDocument();
    screen.getAllByRole('button', {name: 'Мои оценки'}).forEach(button => expect(button).toBeDisabled());
    screen.getAllByText('Сбросить кэш').forEach(button => expect(button).toBeDisabled());
    screen.getAllByRole('button', {name: /Мои курсы/}).forEach(button => expect(button).toBeDisabled());
    screen.getAllByRole('button', {name: /Скачать \.ics|Подписка по URL/}).forEach(button => expect(button).toBeDisabled());
    expect(api.getNetologyCourses).not.toHaveBeenCalled();
    expect(api.getGrades).not.toHaveBeenCalled();
    expect(api.refreshBulkEvents).not.toHaveBeenCalled();
});

test('an uncached week shows an explanation and never triggers a live refresh', async () => {
    api.bulkEvents.mockResolvedValueOnce({data: {
        cached_at: '2026-10-10T12:00:00Z', netology: {homework: [], webinars: []},
        utmn: {modeus_events: [], lms_events: []},
    }}).mockRejectedValueOnce({response: {status: 404}});
    render(<BrowserRouter><CalendarPage /></BrowserRouter>);
    await waitFor(() => expect(api.bulkEvents).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByText('Следующая неделя'));
    expect(await screen.findByText(/Эта неделя не сохранена/)).toBeInTheDocument();
    expect(api.bulkEvents).toHaveBeenCalledTimes(2);
    expect(api.bulkEvents.mock.calls[1][0]).toMatchObject({cacheOnly: true, timeMin: '2026-10-19'});
    expect(api.refreshBulkEvents).not.toHaveBeenCalled();
});

const week = {
    netology: {
        webinars: [{id: 20, title: 'Вебинар по API', starts_at: '2026-10-13T10:00:00Z', ends_at: '2026-10-13T11:30:00Z'}],
        homework: [{id: 21, title: 'Контракт API', deadline: '2026-10-14T10:00:00Z'}],
    },
    utmn: {
        modeus_events: [{id: 'lecture', course_name: 'Архитектура', start: '2026-10-12T10:00:00Z', end: '2026-10-12T11:30:00Z'}],
        lms_events: [{id: 22, name: 'Модуль LMS', dt_end: '2026-10-15T10:00:00Z'}],
    },
};

test('a calendar left open refreshes the webinar links without reloading the week', async () => {
    window.history.replaceState({}, '', '/');
    localStorage.setItem('token', 'session');
    localStorage.setItem('lms-id', '12');
    localStorage.setItem('lms-token', 'lms');
    api.bulkEvents.mockResolvedValue({data: week});
    const intervals = jest.spyOn(window, 'setInterval');
    const clear = jest.spyOn(window, 'clearInterval');
    try {
        const view = render(<BrowserRouter><CalendarPage /></BrowserRouter>);
        await waitFor(() => expect(api.getMtsLinks).toHaveBeenCalledWith(['lecture']));
        const index = intervals.mock.calls.findIndex(([, delay]) => delay === 900000);
        expect(index).toBeGreaterThanOrEqual(0);
        api.getMtsLinks.mockResolvedValue({status: 200, data: {links: {lecture: 'https://my.mts-link.ru/j/100/900'}}});
        await act(async () => { await intervals.mock.calls[index][0](); });
        expect(api.getMtsLinks).toHaveBeenCalledTimes(2);
        expect(api.bulkEvents).toHaveBeenCalledTimes(1);
        view.unmount();
        expect(clear).toHaveBeenCalledWith(intervals.mock.results[index].value);
    } finally {
        intervals.mockRestore();
        clear.mockRestore();
    }
});

async function submitLogin(email) {
    fireEvent.change(await screen.findByPlaceholderText(/Email/), {target: {value: email}});
    fireEvent.change(screen.getByPlaceholderText('Пароль'), {target: {value: 'test-password'}});
    fireEvent.click(screen.getByRole('button', {name: /Далее|Войти/}));
}

test('a rejected LMS login stays on step two and a retry opens the selected calendars', async () => {
    localStorage.clear();
    window.history.replaceState({}, '', '/login');
    api.loginNetology.mockResolvedValue({status: 200, data: {'_netology-on-rails_session': 'session'}});
    api.getNetologyCourses.mockResolvedValue({programs: [{id: 101, title: 'Программирование'}, {id: 202, title: 'Проектирование'}]});
    api.getModeusPersonId.mockResolvedValue({status: 200, data: '00000000-0000-0000-0000-000000000001'});
    api.loginLms.mockResolvedValueOnce({status: 401}).mockResolvedValueOnce({status: 200, data: {id: 12, token: 'lms'}});
    api.bulkEvents.mockResolvedValueOnce({data: week}).mockResolvedValueOnce({data: {
        ...week, netology: {...week.netology, webinars: []},
    }});
    render(<BrowserRouter>
        <ToastContainer autoClose={false} />
        <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/" element={<PrivateRoute><CalendarPage /></PrivateRoute>} />
        </Routes>
    </BrowserRouter>);
    await submitLogin('student@example.org');
    await screen.findByPlaceholderText('Email @study.utmn.ru');
    expect(api.getModeusPersonId).not.toHaveBeenCalled();
    await submitLogin('student@study.utmn.ru');
    expect(await screen.findByText(/LMS: неверный/)).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Email @study.utmn.ru')).toBeInTheDocument();
    expect(localStorage.getItem('token')).toBeNull();
    expect(api.bulkEvents).not.toHaveBeenCalled();

    await submitLogin('student@study.utmn.ru');
    expect(await screen.findByText('Контракт API')).toBeInTheDocument();
    const table = within(screen.getByRole('table'));
    expect(api.bulkEvents).toHaveBeenCalledWith(expect.objectContaining({
        calendarIds: [101, 202], timeMin: '2026-10-12', timeMax: '2026-10-18', sessionToken: 'session', lxpToken: 'lms',
    }));
    expect(table.getByRole('columnheader', {name: 'Пн 12.10'})).toBeInTheDocument();
    expect(await table.findByText('Архитектура')).toBeInTheDocument();
    expect(table.getByText('Вебинар по API')).toBeInTheDocument();
    expect(screen.getByText('Модуль LMS')).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole('button', {name: /Ещё/})[0]);
    fireEvent.click(screen.getAllByRole('button', {name: /Мои курсы/})[0]);
    fireEvent.click(screen.getByRole('checkbox', {name: /Проектирование/}));
    fireEvent.click(screen.getByRole('button', {name: 'Сохранить'}));
    expect(await screen.findByText('Контракт API')).toBeInTheDocument();
    expect(api.bulkEvents).toHaveBeenLastCalledWith(expect.objectContaining({calendarIds: [101]}));
    expect(screen.queryByText('Вебинар по API')).not.toBeInTheDocument();
});

test.each([true, false])('an LMS outage keeps the other events and describes cache availability (%s)', async fromCache => {
    window.history.replaceState({}, '', '/');
    localStorage.setItem('token', 'session');
    localStorage.setItem('lms-id', '12');
    localStorage.setItem('lms-token', 'lms');
    api.bulkEvents.mockResolvedValue({data: {
        ...week, failures: [{service: 'lms', error: 'timeout', from_cache: fromCache}],
        utmn: {...week.utmn, lms_events: fromCache ? week.utmn.lms_events : []},
    }});
    render(<BrowserRouter><CalendarPage /></BrowserRouter>);
    expect(await screen.findByText(fromCache ? /могут быть неактуальны/ : /данных нет/)).toBeInTheDocument();
    const table = within(screen.getByRole('table'));
    expect(await table.findByText('Архитектура')).toBeInTheDocument();
    expect(table.getByText('Вебинар по API')).toBeInTheDocument();
    expect(screen.queryAllByText('Модуль LMS')).toHaveLength(fromCache ? 1 : 0);

    api.refreshBulkEvents.mockResolvedValue({data: {...week, changed: true, failures: []}});
    fireEvent.click(screen.getByRole('button', {name: 'Проверить сейчас'}));
    await waitFor(() => expect(screen.queryByText('Один из сервисов сейчас недоступен')).not.toBeInTheDocument());
    expect(api.refreshBulkEvents).toHaveBeenCalledWith(expect.objectContaining({calendarIds: [45526], timeMin: '2026-10-12'}));
    expect(screen.getByText('Модуль LMS')).toBeInTheDocument();
});
