import { getLMSIdFromLocalStorage, getModeusPersonIdFromLocalStorage } from './api';

let session;

// The same tab can outlive a login. Replace the maps so a late response from
// the previous student cannot populate the next student's cache.
export function gradeSession() {
    const personId = getModeusPersonIdFromLocalStorage();
    const lmsId = getLMSIdFromLocalStorage();
    if (!session || session.personId !== personId || session.lmsId !== lmsId) {
        session = { personId, lmsId, lms: new Map(), modeus: new Map(), vault: null };
    }
    return session;
}

export function clearGradeSession() {
    session = undefined;
}
