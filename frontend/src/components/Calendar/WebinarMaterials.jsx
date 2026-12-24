import React, { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { BookOpen, Download, Play, Search, X } from 'lucide-react';
import { fetchWebinarSubtitles } from '../../services/api';
import { findPassages, parseWebVtt, passages, timeLabel } from '../../utils/webinarText';
import '../../style/webinarMaterials.scss';

function saveFile(name, content, type) {
    const url = URL.createObjectURL(new Blob([content], { type: type + ';charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    // Let mobile browsers start the download before releasing the blob.
    setTimeout(() => URL.revokeObjectURL(url), 30000);
}

function Transcript({ event, fileName, track, close }) {
    const dialog = useRef(null);
    const list = useRef(null);
    const titleId = useId();
    const [query, setQuery] = useState('');
    const rows = useMemo(() => passages(track.cues), [track]);
    const results = useMemo(() => findPassages(rows, query), [rows, query]);
    const player = new URL(event.video_url);
    player.pathname = '/embed/' + player.pathname.split('/').filter(Boolean).pop();
    player.hash = '';
    player.search = '';

    useLayoutEffect(() => {
        const element = dialog.current;
        const opener = document.activeElement;
        const original = document.body.style.overflow;
        if (element.showModal) element.showModal();
        else element.setAttribute('open', '');
        document.body.style.overflow = 'hidden';
        return () => {
            element.close?.();
            document.body.style.overflow = original;
            if (opener?.isConnected) opener.focus({ preventScroll: true });
        };
    }, []);

    function downloadText() {
        const text = track.cues.map(cue => '[' + timeLabel(cue.at) + '] ' + cue.text).join('\n');
        saveFile(fileName + '.txt', text + '\n', 'text/plain');
    }

    return createPortal(
        <dialog ref={dialog} className="webinar-reader" aria-labelledby={titleId}
            onClick={e => { if (e.target === e.currentTarget) close(); }}
            onCancel={e => { e.preventDefault(); close(); }}
            onKeyDown={e => {
                if (e.key === 'Escape') {
                    e.preventDefault();
                    e.stopPropagation();
                    close();
                }
            }}>
            <div className="webinar-reader__panel">
                <div className="webinar-reader__heading">
                    <div>
                        <span>Расшифровка · Kinescope</span>
                        <h2 id={titleId}>{event.title || event.block_title || 'Вебинар'}</h2>
                    </div>
                    <button type="button" aria-label="Закрыть текст" onClick={close}><X size={21}/></button>
                </div>
                <label className="webinar-reader__search">
                    <Search size={18} aria-hidden="true"/>
                    <input type="search" aria-label="Поиск по тексту" placeholder="Поиск по тексту"
                        value={query} maxLength={120} onChange={e => {
                            setQuery(e.target.value);
                            list.current.scrollTop = 0;
                        }} />
                </label>
                <div className="webinar-reader__hint" role="status">
                    {query.trim() ? 'Найдено фрагментов — ' + results.length : 'Нажмите на время, чтобы открыть запись с этого места'}
                </div>
                <div className="webinar-reader__rows" ref={list} tabIndex={0} role="region" aria-label="Текст вебинара">
                    {!results.length && <p>Совпадений нет. Попробуйте часть слова.</p>}
                    {results.map((row, i) => <div key={i} className="webinar-reader__line">
                        <a href={player.href + '?t=' + row.at} target="_blank" rel="noopener noreferrer"
                            aria-label={'Открыть запись с ' + timeLabel(row.at)}>{timeLabel(row.at)}</a>
                        <p>{row.pieces ? row.pieces.map((part, j) => j % 2 ? <mark key={j}>{part}</mark> : part) : row.text}</p>
                    </div>)}
                </div>
                <div className="webinar-reader__footer">
                    <a href={event.video_url} target="_blank" rel="noopener noreferrer"><Play size={16}/>К записи</a>
                    <button type="button" onClick={downloadText}><Download size={17}/>Скачать TXT</button>
                </div>
            </div>
        </dialog>, document.body,
    );
}

function Materials({ event }) {
    const [track, setTrack] = useState(null);
    const [pending, setPending] = useState(null);
    const [error, setError] = useState('');
    const [reading, setReading] = useState(false);
    const request = useRef(null);
    const fileName = (event.title || 'Вебинар').replace(/[<>:"/\\|?*]/g, '-').slice(0, 100) + '-' + event.id;

    useEffect(() => () => request.current?.abort(), []);

    async function open(action) {
        if (request.current) return;
        const controller = new AbortController();
        request.current = controller;
        setPending(action);
        setError('');
        try {
            let current = track;
            if (!current) {
                const raw = await fetchWebinarSubtitles(event.subtitles_url, controller.signal);
                if (controller.signal.aborted) return;
                if (raw === null) {
                    setError('Русских субтитров пока нет. Попробуйте позже.');
                    return;
                }
                const cues = parseWebVtt(raw);
                if (!cues.length) throw new Error('Empty captions');
                current = { raw, cues };
                setTrack(current);
            }
            if (action === 'read') setReading(true);
            else saveFile(fileName + '.vtt', current.raw, 'text/vtt');
        } catch {
            if (!controller.signal.aborted) setError('Не удалось загрузить субтитры. Попробуйте ещё раз.');
        } finally {
            request.current = null;
            if (!controller.signal.aborted) setPending(null);
        }
    }

    return <>
        <div className="webinar-materials" aria-busy={!!pending}>
            <button type="button" aria-disabled={!!pending} onClick={() => open('read')}>
                <BookOpen size={17} aria-hidden="true"/>{pending === 'read' ? 'Загрузка…' : 'Читать текст'}
            </button>
            <button type="button" aria-disabled={!!pending} onClick={() => open('download')}>
                <Download size={17} aria-hidden="true"/>{pending === 'download' ? 'Загрузка…' : 'Скачать субтитры'}
            </button>
            {error && <span role="alert">{error}</span>}
        </div>
        {reading && <Transcript event={event} track={track} fileName={fileName} close={() => setReading(false)} />}
    </>;
}

export default function WebinarMaterials({ event }) {
    if (!event.subtitles_url || !event.video_url) return null;
    return <Materials key={event.subtitles_url} event={event}/>;
}
