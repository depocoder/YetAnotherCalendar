import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import DeadLine from './DeadLine';
import EventsDetail from './EventsDetail';
import EventModal from './EventModal';
import MobileCalendarView from './MobileCalendarView';
import { netologyDeadline } from '../../utils/netologyDeadline';
import { getCurrentWeekDates } from '../../utils/dateUtils';
import SimpleDatePicker from './SimpleDatePicker';
import DaysNumber from './DaysNumber';

jest.mock('axios', () => ({ interceptors: { response: { use: jest.fn() } } }));

beforeEach(() => { jest.useFakeTimers(); });
afterEach(() => { jest.useRealTimers(); });

function showTask(fields) {
    const task = { id: 32, title: 'Проверка API', type: 'task', ...fields };
    const events = { netology: { homework: [task] } };
    const date = { start: '2026-12-14', end: '2026-12-20' };
    const select = jest.fn();
    render(<>
        <table><tbody><DeadLine date={date} events={events} setSelectedEvent={select} /></tbody></table>
        <MobileCalendarView date={date} events={events} setSelectedEvent={select} />
        <EventsDetail event={task} />
        <EventModal isOpen event={{ ...task, type: 'homework' }} onClose={jest.fn()} />
    </>);
    return select;
}

function expectWednesday(select) {
    expect(screen.getAllByRole('cell')[2]).toHaveTextContent('Нетология');
    expect(screen.getByText('Ср 16.12')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Дедлайн'));
    expect(select).toHaveBeenCalledWith(expect.objectContaining({ dayOfWeek: 2 }));
}

test('the header and picker open the new week at local midnight on Monday', () => {
    jest.setSystemTime(new Date(2026, 11, 13, 23, 59));
    expect(getCurrentWeekDates().start).toBe('2026-12-07');
    jest.setSystemTime(new Date(2026, 11, 14, 0, 1));
    const date = getCurrentWeekDates();
    expect(date).toEqual({start: '2026-12-14', end: '2026-12-20'});
    const setDate = jest.fn();
    render(<>
        <table><thead><DaysNumber date={date} /></thead></table>
        <SimpleDatePicker initialDate={date} setDate={setDate} />
    </>);
    expect(screen.getByText('Пн 14.12')).toHaveClass('now');
    fireEvent.click(screen.getByRole('button', {name: 'Следующая неделя'}));
    expect(setDate).toHaveBeenCalledWith({start: '2026-12-21', end: '2026-12-27'});
});

test('a precise midnight stays on Wednesday and expires immediately in both calendars and cards', () => {
    const midnight = new Date(2026, 11, 16, 0, 0, 0);
    jest.setSystemTime(midnight.getTime() + 1000);
    const select = showTask({ deadline: midnight.toISOString(), deadline_is_date_only: false });
    expectWednesday(select);
    expect(screen.getByText('Нетология', { selector: '.deadline-info.past .source-tag' })).toBeInTheDocument();
    expect(screen.getByText('Дедлайн', { selector: '.mobile-event-past .mobile-event-deadline-label' })).toBeInTheDocument();
    expect(screen.getAllByText('16.12 00:00')).toHaveLength(2);
    expect(screen.getAllByText('не сдано')).toHaveLength(2);
});

test.each([true, undefined])('a date without a time stays active until the Moscow evening (flag %s)', flag => {
    jest.setSystemTime(new Date('2026-12-16T23:59:58+03:00'));
    // The server can return UTC midnight converted to the browser's time zone.
    const event = { deadline: '2026-12-15T16:00:00-08:00', deadline_is_date_only: flag };
    expect(netologyDeadline(event).due.toISOString()).toBe('2026-12-16T20:59:59.000Z');
    const select = showTask(event);
    expectWednesday(select);
    expect(screen.queryByText('Нетология', { selector: '.deadline-info.past .source-tag' })).not.toBeInTheDocument();
    expect(screen.queryByText('Дедлайн', { selector: '.mobile-event-past .mobile-event-deadline-label' })).not.toBeInTheDocument();
    expect(screen.getAllByText('16.12')).toHaveLength(2);
    expect(screen.getAllByText('впереди')).toHaveLength(2);
});

test.each([false, undefined])('a provider deadline with an offset never gets an extra day (flag %s)', flag => {
    jest.setSystemTime(new Date('2026-12-16T17:46:00Z'));
    showTask({ deadline: '2026-12-16T20:45:00+03:00', deadline_is_date_only: flag });
    expect(screen.getAllByText('не сдано')).toHaveLength(2);
});

test('midnight UTC with an explicit time is distinct from a calendar date', () => {
    const event = { deadline: '2026-12-16T00:00:00Z', deadline_is_date_only: false };
    expect(netologyDeadline(event).due.toISOString()).toBe('2026-12-16T00:00:00.000Z');
});
