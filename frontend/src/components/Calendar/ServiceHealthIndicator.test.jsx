import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { getServicesHealth, servicesHealthSocketUrl } from '../../services/api';
import ServiceHealthIndicator from './ServiceHealthIndicator';

jest.mock('axios', () => ({ interceptors: { response: { use: jest.fn() } } }));
jest.mock('../../services/api', () => ({
    ...jest.requireActual('../../services/api'),
    getServicesHealth: jest.fn(),
}));

const snapshot = status => ({ status, services: [{ service: 'modeus', status }] });
const withYandex = (overall, sync, primary = 'ok') => ({
    status: overall,
    services: [
        { service: 'modeus', status: primary },
        { service: 'netology', status: 'ok' },
        { service: 'lms', status: 'ok' },
        { service: 'yandex', ...sync },
    ],
});
const sockets = [];
class FakeSocket {
    constructor(url) {
        this.url = url;
        this.close = jest.fn();
        sockets.push(this);
    }

    push(status) {
        this.onmessage({ data: JSON.stringify(snapshot(status)) });
    }
}

beforeEach(() => {
    jest.useFakeTimers();
    window.WebSocket = FakeSocket;
    getServicesHealth.mockReset().mockResolvedValue(snapshot('ok'));
});

afterEach(() => {
    window.WebSocket = undefined;
    sockets.length = 0;
    jest.useRealTimers();
});

test.each([
    ['http://127.0.0.1:8765', 'ws://127.0.0.1:8765'],
    ['https://calendar.example/', 'wss://calendar.example'],
    ['/proxy/', 'ws://localhost/proxy'],
])('uses the API origin and prefix for %s', (base, expected) => {
    expect(servicesHealthSocketUrl(base)).toBe(expected + '/api/health/services/ws');
});

test('a live snapshot supersedes late HTTP and replaces polling without reconnecting on refresh', async () => {
    let finish;
    getServicesHealth.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const { rerender, unmount } = render(<ServiceHealthIndicator refreshKey="first" />);
    const first = sockets[0];
    expect(first.url).toBe(servicesHealthSocketUrl());
    act(() => first.push('down'));
    expect(getServicesHealth.mock.calls[0][0].aborted).toBe(true);
    await act(async () => finish(snapshot('ok')));
    expect(screen.getByText('Сервис недоступен')).toBeInTheDocument();
    expect(screen.getByText(/WebSocket ·/)).toBeInTheDocument();
    act(() => first.push('degraded'));
    expect(screen.getByText('Есть сбои')).toBeInTheDocument();
    act(() => jest.advanceTimersByTime(120000));
    expect(getServicesHealth).toHaveBeenCalledTimes(1);
    rerender(<ServiceHealthIndicator refreshKey="second" />);
    expect(await screen.findByText('Сервисы работают')).toBeInTheDocument();
    expect(sockets).toHaveLength(1);
    expect(getServicesHealth).toHaveBeenCalledTimes(2);
    unmount();
    expect(first.close).toHaveBeenCalledTimes(1);
    expect(first.onmessage).toBeNull();
});

test('disconnect resumes HTTP immediately, retries once and ignores callbacks from the old socket', async () => {
    render(<ServiceHealthIndicator inline />);
    const first = sockets[0];
    const oldMessage = first.onmessage;
    const oldClose = first.onclose;
    act(() => first.push('down'));
    await act(async () => {
        first.onerror();
        oldClose();
    });
    expect(screen.getByText(/HTTP ·/)).toBeInTheDocument();
    expect(screen.getByText('работает')).toBeInTheDocument();
    act(() => jest.advanceTimersByTime(1000));
    expect(sockets).toHaveLength(2);
    act(() => {
        sockets[1].push('degraded');
        oldMessage({ data: JSON.stringify(snapshot('ok')) });
        oldClose();
    });
    expect(screen.getByText('сбоит')).toBeInTheDocument();
    expect(screen.getByText(/WebSocket ·/)).toBeInTheDocument();
    act(() => jest.advanceTimersByTime(60000));
    expect(sockets).toHaveLength(2);
    expect(getServicesHealth).toHaveBeenCalledTimes(2);
});

test('HTTP is polled every minute without WebSocket support and stops on unmount', async () => {
    window.WebSocket = undefined;
    const { unmount } = render(<ServiceHealthIndicator />);
    await act(async () => jest.advanceTimersByTime(60000));
    expect(getServicesHealth).toHaveBeenCalledTimes(2);
    expect(screen.getByText(/HTTP ·/)).toBeInTheDocument();
    unmount();
    act(() => jest.advanceTimersByTime(60000));
    expect(getServicesHealth).toHaveBeenCalledTimes(2);
});

test('malformed messages and missing snapshots trigger backoff and unmount cancels retries', async () => {
    const { unmount } = render(<ServiceHealthIndicator />);
    await act(async () => sockets[0].onmessage({ data: 'invalid' }));
    expect(screen.getByText('Сервисы работают')).toBeInTheDocument();
    act(() => jest.advanceTimersByTime(1000));
    act(() => sockets[1].onmessage({ data: '{"status":"ok","services":[null]}' }));
    act(() => jest.advanceTimersByTime(1999));
    expect(sockets).toHaveLength(2);
    act(() => jest.advanceTimersByTime(10001));
    expect(sockets[2].close).toHaveBeenCalledTimes(1);
    unmount();
    act(() => jest.advanceTimersByTime(60000));
    expect(sockets).toHaveLength(3);
});

test('a short outage is visible without changing the healthy button, then a prolonged outage turns it red', async () => {
    const failure = {
        status: 'degraded',
        last_attempt_at: '2026-12-24T12:15:00Z',
        last_success_at: '2026-12-23T12:00:00Z',
        failure_since: '2026-12-23T12:15:00Z',
        windows: {
            '1h': { ok: 0, errors: { 503: 12 } },
            '24h': { ok: 0, errors: { 503: 288 } },
        },
    };
    getServicesHealth.mockResolvedValue(withYandex('ok', failure));
    render(<ServiceHealthIndicator />);
    const button = await screen.findByRole('button', { name: /Сервисы работают/ });
    fireEvent.mouseEnter(button);
    const row = screen.getByRole('group', { name: 'Яндекс Календарь' });
    expect(within(row).getByText('есть ошибки')).toBeInTheDocument();
    expect(row).not.toHaveClass('service-health__row--degraded');
    expect(within(row).getByText('HTTP 503')).toHaveTextContent('×12');
    expect(within(row).getByText('288')).toBeInTheDocument();
    expect(within(row).getAllByRole('time').map(t => t.dateTime))
        .toEqual([failure.last_attempt_at, failure.last_success_at, failure.failure_since]);

    const push = data => act(() => sockets[0].onmessage({ data: JSON.stringify(data) }));
    push(withYandex('down', { ...failure, status: 'down', last_attempt_at: '2026-12-24T12:30:00Z' }));
    expect(button).toHaveAccessibleName(/Сервис недоступен/);
    expect(within(row).getByText('недоступен')).toBeInTheDocument();
    push(withYandex('ok', { status: 'ok', last_attempt_at: '2026-12-24T12:45:00Z' }));
    expect(button).toHaveAccessibleName(/Сервисы работают/);
    expect(within(row).queryByText('Сбой с')).not.toBeInTheDocument();
    push(withYandex('degraded', { status: 'degraded' }, 'degraded'));
    expect(button).toHaveAccessibleName(/Есть сбои/);
    expect(within(screen.getByRole('group', { name: 'Модеус' })).getByText('сбоит')).toBeInTheDocument();
});

test('inline details explain the optional sync, show real request counts and handle missing timestamps', async () => {
    getServicesHealth.mockResolvedValue(withYandex('ok', {
        status: 'degraded', last_attempt_at: '2026-12-24T12:15:00Z', failure_since: null,
        windows: { '1h': { ok: 23, errors: { timeout: 1 }, avg_latency_ms: 160 }, '24h': { ok: 570 } },
    }));
    render(<ServiceHealthIndicator inline />);
    const row = await screen.findByRole('group', { name: 'Яндекс Календарь' });
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(row).toHaveTextContent('Дополнительный сервис');
    expect(row).toHaveTextContent('Каждые 15 минут автоматически получаем ссылки МТС Линк для пар');
    expect(row).toHaveTextContent('только при полной недоступности дольше 24 часов');
    expect(row).toHaveTextContent('23 успешных · 1 ошибка · ~160 мс');
    expect(row).toHaveTextContent('570 успешных');
    expect(within(row).getAllByRole('time')).toHaveLength(1);
    act(() => sockets[0].onmessage({ data: JSON.stringify(withYandex('ok', { status: 'unknown' })) }));
    expect(row).toHaveTextContent('нет данных');
    expect(within(row).queryByRole('time')).not.toBeInTheDocument();
});
