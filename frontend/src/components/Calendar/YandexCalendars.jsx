import React, { useState } from 'react';
import { getYandexCalendars, saveYandexCalendars } from '../../services/api';

export default function YandexCalendars({ years, onUnauthorized }) {
    const [open, setOpen] = useState(false);
    const [saved, setSaved] = useState(null);
    const [draft, setDraft] = useState({});
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [notice, setNotice] = useState('');

    const cohorts = [...new Set([...years, ...Object.keys(draft).map(Number)])].sort((a, b) => a - b);
    const changed = cohorts.some(year => (draft[year] || '').trim() !== (saved?.[year] || ''));

    const request = async (save = false) => {
        setBusy(true);
        setError('');
        setNotice('');
        try {
            const calendars = Object.fromEntries(cohorts
                .filter(year => draft[year]?.trim())
                .map(year => [year, draft[year].trim()]));
            const response = await (save ? saveYandexCalendars(calendars) : getYandexCalendars());
            if ([401, 403].includes(response?.status)) {
                onUnauthorized('Для настройки календарей войдите как преподаватель.');
                return;
            }
            if (response?.status === 422) {
                setError('Проверьте ссылки. Для каждого потока нужен отдельный публичный календарь Яндекса с одним layer_ids.');
                return;
            }
            if (response?.status !== 200 || !response.data?.calendars) {
                setError(save ? 'Не удалось сохранить календари.' : 'Не удалось загрузить календари.');
                return;
            }
            setSaved(response.data.calendars);
            setDraft(response.data.calendars);
            if (save) setNotice('Настройки сохранены. Изменения вступят в силу при следующей синхронизации.');
        } catch {
            setError('Ошибка сети. Попробуйте ещё раз.');
        } finally {
            setBusy(false);
        }
    };

    const change = (year, url) => {
        setDraft(current => ({ ...current, [year]: url }));
        setNotice('');
        setError('');
    };

    return (
        <section className="yandex-calendars">
            <button type="button" className="yandex-toggle" aria-expanded={open} aria-controls="yandex-settings"
                onClick={() => {
                    if (!open && !saved && !busy) request();
                    setOpen(!open);
                }}>
                Яндекс Календарь по потокам <span aria-hidden="true">{open ? '−' : '+'}</span>
            </button>
            <div id="yandex-settings" hidden={!open}>
                <p>Каждые 15 минут календарь ищет ссылки МТС Линк на ближайшие 7 дней для профиля «Разработка IT-продуктов и информационных систем». Ручные ссылки сохраняются.</p>
                <p>Вставьте публичную ссылку на виджет для каждого года поступления. Чтобы отключить поток, очистите поле и сохраните настройки.</p>
                {busy && !saved && <p role="status">Загрузка календарей…</p>}
                {error && <p role="alert">{error}</p>}
                {!busy && !saved && error && <button type="button" onClick={() => request()}>Повторить</button>}
                {saved && <form onSubmit={event => {
                    event.preventDefault();
                    if (changed && !busy) request(true);
                }}>
                    {cohorts.map(year => (
                        <div className="yandex-row" key={year}>
                            <label htmlFor={`yandex-${year}`}>Поток {year}</label>
                            <input type="url" id={`yandex-${year}`} disabled={busy} maxLength={2048}
                                placeholder="https://calendar.360.yandex.ru/embed/week?…"
                                value={draft[year] || ''} onChange={event => change(year, event.target.value)} />
                            <button type="button" disabled={busy || !draft[year]} aria-label={`Очистить календарь ${year}`}
                                onClick={() => change(year, '')}>Очистить</button>
                        </div>
                    ))}
                    <div className="yandex-actions">
                        <button type="submit" disabled={!changed || busy}>{busy ? 'Сохранение…' : 'Сохранить календари'}</button>
                        {changed && <button type="button" disabled={busy} onClick={() => {
                            setDraft(saved);
                            setError('');
                        }}>Отменить изменения</button>}
                        {notice && <span role="status">{notice}</span>}
                    </div>
                </form>}
            </div>
        </section>
    );
}
