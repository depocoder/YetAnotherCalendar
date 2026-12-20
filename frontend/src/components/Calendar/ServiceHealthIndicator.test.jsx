import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { getServicesHealth, servicesHealthSocketUrl } from '../../services/api';
import ServiceHealthIndicator from './ServiceHealthIndicator';

jest.mock('axios', () => ({ interceptors: { response: { use: jest.fn() } } }));
jest.mock('../../services/api', () => ({
    ...jest.requireActual('../../services/api'),
    getServicesHealth: jest.fn(),
}));

const snapshot = status => ({ status, services: [{ service: 'modeus', status }] });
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
