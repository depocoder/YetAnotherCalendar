import { format, parseISO } from 'date-fns';
import { zonedTimeToUtc } from 'date-fns-tz';

// Старый кэш без флага кодировал дату из заголовка как полночь UTC.
// Явный false отличает от неё точный срок, в том числе в полночь.
export function netologyDeadline(event) {
    if (!event?.deadline) return null;
    const instant = new Date(event.deadline);
    if (Number.isNaN(instant.getTime())) return null;
    const iso = instant.toISOString();
    const dateOnly = event.deadline_is_date_only ?? iso.endsWith('T00:00:00.000Z');
    if (!dateOnly) return { day: instant, due: instant, dateOnly };

    // Название дня не зависит от часового пояса браузера. В ведомости
    // Нетологии для такого задания действует конец дня по Москве.
    const date = iso.slice(0, 10);
    return {
        day: parseISO(date),
        due: zonedTimeToUtc(date + 'T23:59:59', 'Europe/Moscow'),
        dateOnly,
    };
}

export function formatNetologyDeadline(event) {
    const deadline = netologyDeadline(event);
    return deadline ? format(deadline.day, deadline.dateOnly ? 'dd.MM' : 'dd.MM HH:mm') : '';
}
