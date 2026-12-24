import axios from 'axios';
import { debug } from '../utils/debug';

// env variable
const BACKEND_URL = process.env.REACT_APP_BACKEND_URL || `https://yetanothercalendar.ru`;

export const isCacheOnlyView = () => new URLSearchParams(window.location.search).get('cache_only') === 'true';

export async function fetchWebinarSubtitles(path, signal) {
    if (!path.startsWith('/api/netology/subtitles/')) throw new Error('Invalid subtitles path');
    const response = await fetch(BACKEND_URL + path, { signal, credentials: 'omit', redirect: 'error' });
    if (response.status === 404) return null;
    if (!response.ok) throw new Error('Subtitles unavailable');
    return response.text();
}


export function getTokenFromLocalStorage() {
    return localStorage.getItem('token')
}
export function getModeusPersonIdFromLocalStorage() {
    const personId = localStorage.getItem('modeus_person_id');
    // Самоизлечение: из-за старого бага бэкенда (ошибка со статусом 200)
    // тут мог сохраниться "[object Object]" — считаем такое значение отсутствующим,
    // чтобы пользователя отправило на повторный логин.
    if (!personId || !/^[0-9a-fA-F-]{16,64}$/.test(personId)) {
        return null;
    }
    return personId;
}
export function getCalendarIdLocalStorage() {
    return localStorage.getItem('calendarId')
}
// Выбранные курсы Нетологии (массив id).
// Старый одиночный calendarId сознательно НЕ используется как fallback:
// пользователи, заходившие до мультикурсов, при первом заходе получат
// полный список курсов с автоматическим выбором всех (см. CalendarPage).
export function getCalendarIdsLocalStorage() {
    try {
        const raw = localStorage.getItem('calendarIds');
        if (raw) {
            const parsed = JSON.parse(raw);
            if (Array.isArray(parsed)) {
                const ids = parsed.map(Number).filter(Number.isFinite);
                if (ids.length > 0) return ids;
            }
        }
    } catch (e) {
        debug.error('Не удалось прочитать calendarIds из localStorage:', e);
    }
    return [];
}
export function setCalendarIdsLocalStorage(ids) {
    const cleanIds = (ids || []).map(Number).filter(Number.isFinite);
    localStorage.setItem('calendarIds', JSON.stringify(cleanIds));
    // Поддерживаем старый ключ для обратной совместимости.
    if (cleanIds.length > 0) {
        localStorage.setItem('calendarId', cleanIds[0]);
    }
}
// Список всех доступных курсов Нетологии (для выбора в модалке).
export function getNetologyCoursesLocalStorage() {
    try {
        const parsed = JSON.parse(localStorage.getItem('netologyCourses'));
        return Array.isArray(parsed) ? parsed : [];
    } catch (e) {
        return [];
    }
}
export function setNetologyCoursesLocalStorage(courses) {
    localStorage.setItem('netologyCourses', JSON.stringify(courses || []));
}

// Дефолтный выбор курсов: только те, у которых реально есть расписание
// (бэкенд пробует schedule каждого курса и ставит has_schedule).
// Курсы без флага (старые данные) считаем доступными.
export function defaultCalendarIds(programs) {
    const available = (programs || []).filter(program => program.has_schedule !== false);
    const chosen = available.length > 0 ? available : (programs || []);
    return chosen.map(program => program.id);
}
export function getLMSTokenFromLocalStorage() {
    return localStorage.getItem('lms-token')
}
export function getLMSIdFromLocalStorage() {
    return localStorage.getItem('lms-id')
}
export function getTutorTokenFromLocalStorage() {
    return localStorage.getItem('tutorToken')
}

// login Netology
export async function loginNetology(username, password) {
    try {
        return await axios.post(`${BACKEND_URL}/api/netology/auth`, {username, password});
    } catch (e) {
        return e.response;
    }
}
// get Modeus person ID
export async function getModeusPersonId(username, password) {
    try {
        return await axios.post(`${BACKEND_URL}/api/modeus/person-id/`, {username, password}, {withCredentials: true});
    } catch (e) {
        return e.response;
    }
}
// login lms
export async function loginLms(username, password, service = "test") {
    try {
        return await axios.post(`${BACKEND_URL}/api/lms/auth`, {username, password, service});
    } catch (e) {
        return e.response;
    }
}

// tutor login
export async function tutorLogin(password) {
    const response = await axios.post(`${BACKEND_URL}/api/auth/tutor/login`, {password});
    return response.data;
}


// calendar_id
export async function getNetologyCourse(sessionToken) {
    try {
        const response = await axios.get(`${BACKEND_URL}/api/netology/course/`, {
            headers: {
                "_netology-on-rails_session": sessionToken, // Токен сессии передается в заголовке
                "Content-Type": "application/json"
            }
        });
        return response.data; // Возвращаем данные
    } catch (e) {
        return e.response;
    }
}


// Список всех курсов пользователя в Нетологии
export async function getNetologyCourses(sessionToken) {
    try {
        const response = await axios.get(`${BACKEND_URL}/api/netology/courses/`, {
            headers: {
                "_netology-on-rails_session": sessionToken,
                "Content-Type": "application/json"
            }
        });
        return response.data;
    } catch (e) {
        return e.response;
    }
}


// --- Vault: «Запомнить меня» (httpOnly-cookie, креды зашифрованы на сервере) ---
export async function rememberMe(payload) {
    try {
        return await axios.post(`${BACKEND_URL}/api/vault/`, payload, {withCredentials: true});
    } catch (e) {
        return e.response;
    }
}

export async function getVaultStatus() {
    try {
        const response = await axios.get(`${BACKEND_URL}/api/vault/`, {withCredentials: true});
        return response.data;
    } catch (e) {
        return {active: false};
    }
}

export async function refreshVaultSession(force = false) {
    // Бросает при неуспехе — вызывающий решает, что делать с 401.
    // force=true сбрасывает серверный кэш токенов: используется, когда токены
    // только что не сработали, чтобы не получить обратно те же мертвые.
    const response = await axios.post(
        `${BACKEND_URL}/api/vault/refresh${force ? '?force=true' : ''}`,
        null,
        {withCredentials: true}
    );
    return response.data;
}

// Оценки из Модеуса: читаются токеном самого студента, который сервер
// получает по сохраненному в vault паролю, — поэтому только с «Запомнить меня».
// Возвращает ответ axios (или e.response): статус разбирает модалка.
export async function getGrades(periodId = null) {
    if (isCacheOnlyView()) return {status: 0};
    try {
        return await axios.get(`${BACKEND_URL}/api/grades/`, {
            params: periodId ? {period_id: periodId} : {},
            withCredentials: true,
        });
    } catch (e) {
        return e.response || {status: 0};
    }
}

// Баллы по элементам одного курса LMS (по module id): те же заголовки, что у bulk-запроса.
// Возвращает ответ axios (или e.response): 200 {} — журнал курса закрыт, 401 — токен LMS истек.
export async function getLmsGrades(courseId) {
    if (isCacheOnlyView()) return {status: 0};
    try {
        return await axios.get(`${BACKEND_URL}/api/grades/lms/`, {
            params: {course_id: courseId},
            headers: {
                'lxp-token': getLMSTokenFromLocalStorage(),
                'lxp-id': getLMSIdFromLocalStorage(),
            },
        });
    } catch (e) {
        return e.response || {status: 0};
    }
}

// Статусы домашних заданий Нетологии: хватает обычной сессии Нетологии.
export async function getNetologyGrades() {
    if (isCacheOnlyView()) return {status: 0};
    try {
        return await axios.get(`${BACKEND_URL}/api/grades/netology/`, {
            headers: {'_netology-on-rails_session': getTokenFromLocalStorage()},
        });
    } catch (e) {
        return e.response || {status: 0};
    }
}

export async function forgetMe() {
    try {
        return await axios.delete(`${BACKEND_URL}/api/vault/`, {withCredentials: true});
    } catch (e) {
        return e.response;
    }
}

// Кладем свежие токены из vault в localStorage (формат ответа /api/vault/refresh)
export function applyVaultSession(session) {
    const samePerson = getModeusPersonIdFromLocalStorage() === session.modeus_person_id;
    localStorage.setItem('token', session.netology_session);
    localStorage.setItem('lms-id', session.lms_id);
    localStorage.setItem('lms-token', session.lms_token);
    localStorage.setItem('modeus_person_id', session.modeus_person_id);
    if ((!samePerson || !getCalendarIdsLocalStorage().length)
        && Array.isArray(session.calendar_ids) && session.calendar_ids.length > 0) {
        setCalendarIdsLocalStorage(session.calendar_ids);
    }
}

// Автопродление: на 401/403 от bulk-запросов пробуем один раз обновить
// сессию через vault и повторить исходный запрос.
let vaultRefreshInFlight = null;
axios.interceptors.response.use(
    response => response,
    async (error) => {
        const status = error?.response?.status;
        const url = error?.config?.url || '';
        const isBulk = url.includes('/api/bulk/');
        if ((status === 401 || status === 403) && isBulk && !isCacheOnlyView() && !error.config.__vaultRetried) {
            try {
                if (!vaultRefreshInFlight) {
                    // Токены только что не сработали — форсируем реаутентификацию.
                    vaultRefreshInFlight = refreshVaultSession(true).finally(() => {
                        vaultRefreshInFlight = null;
                    });
                }
                const session = await vaultRefreshInFlight;
                applyVaultSession(session);
                const retryConfig = {...error.config, __vaultRetried: true};
                retryConfig.headers = {
                    ...retryConfig.headers,
                    '_netology-on-rails_session': session.netology_session,
                    'lxp-token': session.lms_token,
                    'lxp-id': session.lms_id,
                    'modeus-person-id': session.modeus_person_id
                };
                debug.log('🔁 Сессия продлена через vault, повторяем запрос');
                return axios.request(retryConfig);
            } catch (refreshError) {
                debug.log('Vault недоступен или отвязан — обычный выход на логин');
            }
        }
        throw error;
    }
);

// --- ICS-подписка по URL ---
export function getIcsSubscriptionUrlLocalStorage() {
    return localStorage.getItem('icsSubscriptionUrl');
}

export function setIcsSubscriptionUrlLocalStorage(url) {
    if (url) {
        localStorage.setItem('icsSubscriptionUrl', url);
    } else {
        localStorage.removeItem('icsSubscriptionUrl');
    }
}

export async function createIcsSubscription(payload) {
    try {
        // withCredentials: при «Запомнить меня» подписка создается по vault-cookie
        // вообще без паролей в payload.
        return await axios.post(`${BACKEND_URL}/api/subscription/`, payload, {
            headers: {'Content-Type': 'application/json'},
            withCredentials: true
        });
    } catch (e) {
        return e.response;
    }
}

export async function deleteIcsSubscription(subscriptionUrl) {
    // URL подписки: .../api/subscription/{id}/{secret}/calendar.ics
    const deleteUrl = subscriptionUrl.replace(/\/calendar\.ics$/, '');
    try {
        return await axios.delete(deleteUrl);
    } catch (e) {
        return e.response;
    }
}


const apiRequest = async (endpoint, {
    calendarId,
    calendarIds,
    timeZone,
    timeMin,
    timeMax,
    sessionToken,
    modeusPersonId,
    lxpToken,
    lxpId,
    no_cache = true,
    cacheOnly = false,
    withCredentials = true
}) => {
    // Формируем тело запроса
    const headers = {
        'Content-Type': 'application/json',
        '_netology-on-rails_session': sessionToken,
        'modeus-person-id': modeusPersonId,
        'lxp-token': lxpToken, // Добавляем заголовок для LXP
        'lxp-id': lxpId       // Добавляем заголовок для LXP ID
    };

    if (no_cache) {
        headers['Cache-Control'] = 'no-cache, no-store, must-revalidate';
        headers['Pragma'] = 'no-cache';
        headers['Expires'] = '0';
    }

    // Один и тот же параметр calendar_id повторяется для каждого выбранного курса
    const params = new URLSearchParams();
    const ids = Array.isArray(calendarIds) && calendarIds.length > 0
        ? calendarIds
        : (calendarId ? [calendarId] : []);
    ids.forEach(id => params.append('calendar_id', id));
    params.append('time_zone', timeZone);
    params.append('timeMin', timeMin);
    params.append('timeMax', timeMax);
    if (cacheOnly) params.append('cache_only', 'true');

    try {
        const response = await axios.get(
            `${BACKEND_URL}${endpoint}?${params.toString()}`,
            {
                headers,
                withCredentials,
            }
        );
        return response;
    } catch (error) {
        throw error;
    }
};

export const bulkEvents = (params) => {
    // Не логируем params целиком: там токены сессий.
    debug.log('bulkEvents', {
        calendarIds: params.calendarIds,
        timeMin: params.timeMin,
        timeMax: params.timeMax,
        timeZone: params.timeZone
    });
    return apiRequest('/api/bulk/events/', params);
};

export const refreshBulkEvents = (params) => {
    return apiRequest('/api/bulk/refresh_events/', params);
};

export const exportICS = (params) => {
    // withCredentials: у «запомненного» браузера в .ics попадут посещаемость и оценки пар
    return apiRequest('/api/bulk/export_ics/', {...params, withCredentials: true});
};

// Modeus API functions
export async function getDayEvents(date, learningStartYear, profileName, specialtyCode) {
    try {
        const tutorToken = getTutorTokenFromLocalStorage();
        debug.log('Tutor token found:', !!tutorToken);
        
        if (!tutorToken) {
            throw new Error('Tutor token not found');
        }

        const requestBody = {
            date: date,
            learningStartYear: learningStartYear || [2024],
            profileName: profileName || ["Разработка IT-продуктов и информационных систем"],
            specialtyCode: specialtyCode || ["09.03.02"]
        };

        debug.log('Отправляем запрос к Modeus API:', {
            url: `${BACKEND_URL}/api/modeus/day-events/`,
            body: requestBody,
            hasToken: !!tutorToken
        });

        const response = await axios.post(`${BACKEND_URL}/api/modeus/day-events/`, requestBody, {
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${tutorToken}`
            }
        });

        debug.log('Получен ответ от Modeus API:', response.status, response.data);
        return response;
    } catch (e) {
        debug.error('Ошибка в getDayEvents:', e.response?.status, e.response?.data, e.message);
        return e.response;
    }
}

// Профили подготовки так, как их сейчас называет Modeus: поиск событий
// требует точного имени, а его уже переименовывали (IT ↔ ИТ).
export async function getModeusProfiles() {
    try {
        const tutorToken = getTutorTokenFromLocalStorage();

        if (!tutorToken) {
            throw new Error('Tutor token not found');
        }

        const response = await axios.get(`${BACKEND_URL}/api/modeus/profiles/`, {
            headers: {
                'Authorization': `Bearer ${tutorToken}`
            }
        });

        return Array.isArray(response.data) ? response.data : [];
    } catch (e) {
        debug.error('Error fetching Modeus profiles:', e.response?.status, e.response?.data, e.message);
        return [];
    }
}

// MTS API functions
// course — название курса занятия. Нужно только для анонимной статистики
// переходов по ссылкам: по нему считается разбивка по курсам.
const mtsLinkEndpoint = `${BACKEND_URL}/api/mts/link`;

async function tutorRequest(send) {
    const tutorToken = getTutorTokenFromLocalStorage();
    if (!tutorToken) return { status: 401 };
    try {
        return await send({
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${tutorToken}`
            }
        });
    } catch (e) {
        return e.response;
    }
}

export function saveLinkToEvent(lessonId, url, course) {
    return tutorRequest(config => axios.post(mtsLinkEndpoint, {
        lessonId, url, ...(course ? { course } : {})
    }, config));
}

export function updateLinkToEvent(lessonId, url, course) {
    const endpoint = `${mtsLinkEndpoint}/${encodeURIComponent(lessonId)}`;
    // При отсутствии названия сохраняем привязку к курсу на сервере.
    return tutorRequest(config => course
        ? axios.put(endpoint, { url, course }, config)
        : axios.patch(endpoint, { url }, config));
}

export function deleteLinkFromEvent(lessonId) {
    return tutorRequest(config => axios.delete(`${mtsLinkEndpoint}/${encodeURIComponent(lessonId)}`, config));
}

const yandexCalendarsEndpoint = `${BACKEND_URL}/api/mts/yandex-calendars`;

export function getYandexCalendars() {
    return tutorRequest(config => axios.get(yandexCalendarsEndpoint, config));
}

export function saveYandexCalendars(calendars) {
    return tutorRequest(config => axios.put(yandexCalendarsEndpoint, { calendars }, config));
}

export async function getMtsLinks(lessonIds) {
    try {
        const requestBody = {
            lessonIds: lessonIds
        };

        return await axios.post(`${BACKEND_URL}/api/mts/links`, requestBody, {
            headers: {
                'Content-Type': 'application/json'
            }
        });
    } catch (e) {
        return e.response;
    }
}

// Состояние сервисов (Нетология / Модеус / LMS): анонимные счетчики
// успешных и неудачных обращений за 15 минут, час и сутки.
// Бросает при ошибке — индикатор сам решает, что показать.
const servicesHealthUrl = (base) => `${base.replace(/\/+$/, '')}/api/health/services/`;

export function servicesHealthSocketUrl(base = BACKEND_URL) {
    const url = new URL(servicesHealthUrl(base) + 'ws', window.location.origin);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    return url.href;
}

export async function getServicesHealth(signal) {
    const response = await axios.get(servicesHealthUrl(BACKEND_URL), { signal, timeout: 10000 });
    return response.data;
}

// Statistics API functions
export async function getWeeklyUsersCount() {
    try {
        const tutorToken = getTutorTokenFromLocalStorage();

        if (!tutorToken) {
            throw new Error('Tutor token not found');
        }

        const response = await axios.get(`${BACKEND_URL}/api/bulk/user_metrix/`, {
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${tutorToken}`
            }
        });

        return response.data;
    } catch (e) {
        debug.error('Error fetching weekly users count:', e);
        return { weekly_users: 0 };
    }
}

// Анонимная статистика переходов по ссылкам, которые преподаватели оставляют
// к занятиям: сколько раз по ним перешли за неделю и за месяц, с разбивкой по
// курсам. Считаются переходы, а не люди — в Redis лежат только счетчики.
export async function getLinkRedirectMetrics() {
    const emptyWindow = { redirects: 0, courses: {} };
    try {
        const tutorToken = getTutorTokenFromLocalStorage();

        if (!tutorToken) {
            throw new Error('Tutor token not found');
        }

        const response = await axios.get(`${BACKEND_URL}/api/mts/metrics/`, {
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${tutorToken}`
            }
        });

        return response.data;
    } catch (e) {
        debug.error('Error fetching link redirect metrics:', e);
        return { week: emptyWindow, month: emptyWindow };
    }
}
