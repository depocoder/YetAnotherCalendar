// A cue can have an identifier, positioning settings and inline voice tags.
// React renders the decoded content as plain text.
const timestamp = /^(?:(\d+):)?([0-5]\d):([0-5]\d)\.\d{3}\s+-->\s+(?:\d+:)?[0-5]\d:[0-5]\d\.\d{3}/;
const entities = { amp: '&', lt: '<', gt: '>', nbsp: ' ', lrm: '', rlm: '' };
const fold = value => value.toLowerCase().replace(/ё/g, 'е');

export function timeLabel(seconds) {
    return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
        .map(n => String(n).padStart(2, '0')).join(':');
}

export function parseWebVtt(raw) {
    const blocks = raw.trim().split(/\r?\n[ \t]*\r?\n/);
    if (!/^WEBVTT(?:\s|$)/.test(blocks.shift())) return [];
    const cues = [];
    for (const block of blocks) {
        if (/^(NOTE|STYLE|REGION)(?:\s|$)/.test(block)) continue;
        const lines = block.split(/\r?\n/);
        const index = lines[0].includes('-->') ? 0 : 1;
        const match = timestamp.exec(lines[index]);
        if (!match) continue;
        const text = lines.slice(index + 1).join(' ').replace(/<[^>]*>/g, '')
            .replace(/&(amp|gt|lt|nbsp|lrm|rlm);/g, (_, key) => entities[key])
            .replace(/\s+/g, ' ').trim();
        const at = Number(match[1] || 0) * 3600 + Number(match[2]) * 60 + Number(match[3]);
        if (text && Number.isSafeInteger(at)) cues.push({ at, text });
    }
    return cues;
}

// Keep short captions together, but seek to the actual cue of a search hit.
export function passages(cues) {
    const rows = [];
    for (const cue of cues) {
        let row = rows[rows.length - 1];
        if (!row || cue.at - row.at >= 18 || row.text.length >= 220 ||
            (row.text.length >= 110 && /[.!?]$/.test(row.text))) {
            row = { at: cue.at, text: '', parts: [] };
            rows.push(row);
        }
        if (row.text) row.text += ' ';
        row.parts.push({ offset: row.text.length, at: cue.at });
        row.text += cue.text;
    }
    return rows;
}

export function findPassages(rows, search) {
    const query = fold(search.trim());
    if (!query) return rows;
    const matches = [];
    for (const row of rows) {
        const text = fold(row.text);
        const first = text.indexOf(query);
        if (first < 0) continue;
        const at = row.parts.filter(part => part.offset <= first).pop().at;
        const pieces = [];
        let offset = 0;
        for (let i = first; i !== -1; i = text.indexOf(query, offset)) {
            pieces.push(row.text.slice(offset, i), row.text.slice(i, i + query.length));
            offset = i + query.length;
        }
        pieces.push(row.text.slice(offset));
        matches.push({ at, pieces });
    }
    return matches;
}
