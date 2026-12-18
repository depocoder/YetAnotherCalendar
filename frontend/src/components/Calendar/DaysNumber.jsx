import React from 'react';
import { format, parseISO } from 'date-fns';

const DaysNumber = ({ date }) => {
    return (
        <tr className="days-row">
            <th className="days"></th>
            {["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"].map((day, index) => {
                const dayDate = parseISO(date.start);
                dayDate.setDate(dayDate.getDate() + index);

                const today = new Date(); // Получаем сегодняшнюю дату
                today.setHours(0, 0, 0, 0); // Устанавливаем время на начало дня для корректного сравнения

                // Сравниваем даты и определяем нужный класс
                let dayClass = "";
                if (dayDate < today) {
                    dayClass = "prev";
                } else if (dayDate.toDateString() === today.toDateString()) {
                    dayClass = "now";
                } else {
                    dayClass = "next";
                }
                const formattedDate = format(dayDate, 'dd.MM');
                return (
                    <th key={index} className={`days ${dayClass}`}>
                        {`${day} ${formattedDate}`}
                    </th>
                );
            })}
        </tr>
    );
};

export default DaysNumber;
