import { addDays, format, startOfWeek } from 'date-fns';

export const getCurrentWeekDates = () => {
    const monday = startOfWeek(new Date(), { weekStartsOn: 1 });
    return {
        start: format(monday, 'yyyy-MM-dd'),
        end: format(addDays(monday, 6), 'yyyy-MM-dd'),
    };
};


export const formatDate = (dateString) => {
    const dateObj = new Date(dateString);
    const day = dateObj.getUTCDate().toString().padStart(2, '0');
    const month = (dateObj.getUTCMonth() + 1).toString().padStart(2, '0');
    return `${day}.${month}`; // Возвращаем строку в формате "дд.мм"
};

export const formatHours = (date) => {
    const hours = String(date.getHours()).padStart(2, '0');
    const minutes = String(date.getMinutes()).padStart(2, '0');

    return `${hours}:${minutes}`;
};
