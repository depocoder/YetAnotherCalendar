import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import EventModal from './EventModal';
import EventsDetail from './EventsDetail';
import { parseWebVtt } from '../../utils/webinarText';

jest.mock('axios', () => ({ interceptors: { response: { use: jest.fn() } } }));

const event = {
    type: 'netology', id: 45, title: 'Вебинар', block_title: 'Курс',
    video_url: 'https://kinescope.io/' + 'a'.repeat(22),
    subtitles_url: '/api/netology/subtitles/example.vtt?key=test',
    webinar_url: 'https://example.org/live',
};
const raw = '\uFEFFWEBVTT\r\n\r\nNOTE skip me\r\n\r\n' +
    '1\r\n00:01.100 --> 00:02.500\r\n<v Иван>Начало &amp; тема\r\n\r\n' +
    '2\r\n00:00:04.100 --> 00:00:06.500 align:start\r\n<b>Ёлка</b> и\r\nсосна.\r\n\r\n' +
    '01:10:08.001 --> 01:10:10.000\r\n&lt;img src=x&gt; Конец';
const ok = { status: 200, ok: true, text: async () => raw };
const originalFetch = global.fetch;
const originalCreate = URL.createObjectURL;
let saves;

beforeEach(() => {
    global.fetch = jest.fn().mockResolvedValue(ok);
    URL.createObjectURL = jest.fn(() => 'blob:example');
    saves = [];
    jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
        saves.push(this.download);
    });
});

afterEach(() => {
    global.fetch = originalFetch;
    URL.createObjectURL = originalCreate;
    jest.restoreAllMocks();
});

test('decodes multiline cues with headers, entities and timing settings as plain text', () => {
    expect(parseWebVtt(raw)).toEqual([
        { at: 1, text: 'Начало & тема' },
        { at: 4, text: 'Ёлка и сосна.' },
        { at: 4208, text: '<img src=x> Конец' },
    ]);
    expect(parseWebVtt('not webvtt')).toEqual([]);
});

test.each(['mobile', 'desktop'])('%s reads, searches, seeks and saves the same recording once', async layout => {
    const close = jest.fn();
    render(layout === 'mobile' ? <EventModal isOpen event={event} onClose={close}/> : <EventsDetail event={event}/>);
    const read = await screen.findByRole('button', { name: 'Читать текст' });
    expect(screen.getByRole('link', { name: /Смотреть запись/ })).toHaveAttribute('href', event.video_url);
    expect(global.fetch).not.toHaveBeenCalled();
    fireEvent.click(read);
    const search = await screen.findByRole('searchbox');
    expect(global.fetch).toHaveBeenCalledWith(expect.stringContaining(event.subtitles_url),
        expect.objectContaining({ credentials: 'omit', redirect: 'error' }));
    expect(screen.getByText('<img src=x> Конец')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Открыть запись с 01:10:08' })).toBeInTheDocument();
    fireEvent.change(search, { target: { value: 'елка' } });
    expect(screen.getByText('Ёлка', { selector: 'mark' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Открыть запись с 00:00:04' }))
        .toHaveAttribute('href', event.video_url.replace('.io/', '.io/embed/') + '?t=4');
    fireEvent.change(search, { target: { value: 'нет совпадений' } });
    expect(screen.getByText(/Совпадений нет/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Скачать TXT' }));
    fireEvent.keyDown(search, { key: 'Escape' });
    expect(close).not.toHaveBeenCalled();
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Скачать субтитры' }));
    expect(global.fetch).toHaveBeenCalledTimes(1);
    expect(saves).toEqual(['Вебинар-45.txt', 'Вебинар-45.vtt']);
});

test('missing tracks and service failures keep the video available and allow retry', async () => {
    global.fetch.mockResolvedValueOnce({ status: 404 }).mockResolvedValueOnce({ status: 502 });
    render(<EventModal isOpen event={event} onClose={jest.fn()}/>);
    const button = screen.getByRole('button', { name: 'Скачать субтитры' });
    fireEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('Русских субтитров пока нет');
    expect(screen.getByRole('link', { name: /Смотреть запись/ })).toBeInTheDocument();
    fireEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить');
    expect(saves).toEqual([]);
    fireEvent.click(button);
    await waitFor(() => expect(saves).toEqual(['Вебинар-45.vtt']));
});

test('switching events cancels a late download and hides actions for live meetings', async () => {
    let finish;
    global.fetch.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const { rerender } = render(<EventModal isOpen event={event} onClose={jest.fn()}/>);
    fireEvent.click(screen.getByRole('button', { name: 'Скачать субтитры' }));
    const signal = global.fetch.mock.calls[0][1].signal;
    rerender(<EventModal isOpen event={{ ...event, video_url: null, subtitles_url: null }} onClose={jest.fn()}/>);
    expect(signal.aborted).toBe(true);
    expect(screen.queryByRole('button', { name: 'Читать текст' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Перейти к событию' })).toHaveAttribute('href', event.webinar_url);
    finish(ok);
    await Promise.resolve();
    expect(saves).toEqual([]);
});
