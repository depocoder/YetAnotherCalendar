import { getServicesHealth, servicesHealthSocketUrl } from './api';
import { debug } from '../utils/debug';

const POLL_MS = 60_000;
const INITIAL_SNAPSHOT_MS = 10_000;
const FIRST_RETRY_MS = 1_000;
const MAX_RETRY_MS = 30_000;
const statuses = new Set(['ok', 'degraded', 'down', 'unknown']);

const isSnapshot = data => statuses.has(data?.status) && Array.isArray(data.services) &&
    data.services.every(item => typeof item?.service === 'string' && statuses.has(item.status));

// Один экземпляр на смонтированный индикатор. Сервер посылает начальный
// снимок, а затем только изменения, поэтому таймаут нужен лишь до первого кадра.
export function subscribeToHealth(onSnapshot) {
    let stopped = false;
    let live = false;
    let socket;
    let retryTimer;
    let snapshotTimer;
    let retryDelay = FIRST_RETRY_MS;
    let request;

    async function refresh() {
        if (stopped) return;
        request?.abort();
        const controller = new AbortController();
        request = controller;
        try {
            const data = await getServicesHealth(controller.signal);
            if (!controller.signal.aborted && isSnapshot(data)) {
                onSnapshot(data, live ? 'WebSocket' : 'HTTP');
            }
        } catch (error) {
            if (!controller.signal.aborted) debug.error('Не удалось получить статус сервисов:', error);
        } finally {
            if (request === controller) request = undefined;
        }
    }

    function releaseSocket() {
        clearTimeout(snapshotTimer);
        if (!socket) return;
        socket.onmessage = socket.onerror = socket.onclose = null;
        socket.close();
        socket = undefined;
    }

    function reconnect() {
        releaseSocket();
        if (live) {
            live = false;
            refresh();
        }
        retryTimer = setTimeout(connect, retryDelay);
        retryDelay = Math.min(MAX_RETRY_MS, retryDelay * 2);
    }

    function connect() {
        if (stopped || !window.WebSocket) return;
        try {
            socket = new window.WebSocket(servicesHealthSocketUrl());
        } catch {
            reconnect();
            return;
        }
        const current = socket;
        const isCurrent = () => !stopped && current === socket;
        const disconnect = () => { if (isCurrent()) reconnect(); };
        socket.onerror = socket.onclose = disconnect;
        snapshotTimer = setTimeout(disconnect, INITIAL_SNAPSHOT_MS);
        socket.onmessage = event => {
            if (!isCurrent()) return;
            let data;
            try {
                data = JSON.parse(event.data);
            } catch {
                disconnect();
                return;
            }
            if (!isSnapshot(data)) {
                disconnect();
                return;
            }
            clearTimeout(snapshotTimer);
            // Не даём запоздалому HTTP-ответу затереть новый снимок.
            request?.abort();
            live = true;
            retryDelay = FIRST_RETRY_MS;
            onSnapshot(data, 'WebSocket');
        };
    }

    connect();
    const poll = setInterval(() => { if (!live) refresh(); }, POLL_MS);
    return {
        refresh,
        close() {
            stopped = true;
            clearInterval(poll);
            clearTimeout(retryTimer);
            request?.abort();
            releaseSocket();
        },
    };
}
