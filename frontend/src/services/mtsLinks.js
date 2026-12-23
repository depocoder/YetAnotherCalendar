import { getMtsLinks } from './api';

// Keep an open calendar current without reloading the full schedule.
export function watchMtsLinks(ids, onRefresh, { immediate = false } = {}) {
    let active = true;
    let request = 0;
    const refresh = async () => {
        const current = ++request;
        const response = await getMtsLinks(ids).catch(() => undefined);
        if (active && current === request && response?.status === 200 && response.data?.links) {
            onRefresh(response.data.links);
        }
    };
    if (immediate) refresh();
    const timer = setInterval(refresh, 15 * 60 * 1000);
    return () => {
        active = false;
        clearInterval(timer);
    };
}
