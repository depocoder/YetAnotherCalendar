import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import CalendarExportMenu from './CalendarExportMenu';
import SubscriptionModal from './SubscriptionModal';
import * as api from '../../services/api';

jest.mock('axios', () => ({interceptors: {response: {use: jest.fn()}}}));
jest.mock('../../services/api', () => ({
    ...jest.requireActual('../../services/api'),
    exportICS: jest.fn(), createIcsSubscription: jest.fn(), deleteIcsSubscription: jest.fn(), getVaultStatus: jest.fn(),
}));

beforeEach(() => {
    localStorage.clear();
    jest.clearAllMocks();
});

test('download uses the selected week and courses, then releases the calendar blob', async () => {
    api.setCalendarIdsLocalStorage([101]);
    api.exportICS.mockResolvedValue({data: 'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n'});
    const download = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    URL.createObjectURL = jest.fn(() => 'blob:calendar');
    URL.revokeObjectURL = jest.fn();
    try {
        render(<MemoryRouter future={{v7_startTransition: true, v7_relativeSplatPath: true}}>
            <CalendarExportMenu date={{start: '2026-10-12', end: '2026-10-18'}} />
        </MemoryRouter>);
        fireEvent.click(screen.getByRole('button', {name: /Экспорт/}));
        fireEvent.click(screen.getByRole('button', {name: /Скачать \.ics/}));
        await waitFor(() => expect(download).toHaveBeenCalledTimes(1));
        expect(api.exportICS).toHaveBeenCalledWith(expect.objectContaining({
            calendarIds: [101], timeMin: '2026-10-12', timeMax: '2026-10-18',
        }));
        expect(URL.createObjectURL).toHaveBeenCalledWith(expect.objectContaining({type: 'text/calendar'}));
        expect(download.mock.instances[0].download).toBe('schedule_week-2026-10-12.ics');
        expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:calendar');
    } finally {
        download.mockRestore();
        delete URL.createObjectURL;
        delete URL.revokeObjectURL;
    }
});

test('a remembered student can subscribe without sending passwords and revoke the same link', async () => {
    const url = 'https://calendar.example.org/subscription/calendar.ics';
    api.getVaultStatus.mockResolvedValue({active: true, broken: false});
    api.createIcsSubscription.mockResolvedValue({status: 200, data: {url}});
    api.deleteIcsSubscription.mockResolvedValue({status: 200});
    render(<SubscriptionModal isOpen selectedIds={[101]} courses={[{id: 101, title: 'Сети'}]} />);
    fireEvent.click(await screen.findByRole('button', {name: 'Создать подписку в один клик'}));
    expect(await screen.findByDisplayValue(url)).toBeInTheDocument();
    expect(api.createIcsSubscription).toHaveBeenCalledWith({calendar_ids: [101], time_zone: expect.any(String)});
    expect(api.getIcsSubscriptionUrlLocalStorage()).toBe(url);

    fireEvent.click(screen.getByRole('button', {name: 'Удалить подписку'}));
    await waitFor(() => expect(screen.queryByDisplayValue(url)).not.toBeInTheDocument());
    expect(api.deleteIcsSubscription).toHaveBeenCalledWith(url);
    expect(api.getIcsSubscriptionUrlLocalStorage()).toBeNull();
});
