import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import GradesModal from './GradesModal';
import LmsCard from './LmsCard';
import { clearGradeSession } from '../../services/gradeSession';
import { fetchGrades, getLessonGrades } from '../../services/modeusGrades';
import { fetchLmsCourseGrades } from '../../services/lmsGrades';
import * as api from '../../services/api';

jest.mock('axios', () => ({interceptors: {response: {use: jest.fn()}}}));
jest.mock('../../services/api', () => ({
    ...jest.requireActual('../../services/api'),
    getLmsGrades: jest.fn(), getNetologyGrades: jest.fn(), getGrades: jest.fn(), getVaultStatus: jest.fn(),
}));

beforeEach(() => {
    jest.clearAllMocks();
    clearGradeSession();
    localStorage.clear();
    localStorage.setItem('modeus_person_id', '00000000-0000-0000-0000-000000000001');
    localStorage.setItem('lms-id', '1');
});

test('Netology shows the review status, verbal grade and latest expert feedback without a Modeus session', async () => {
    api.getGrades.mockResolvedValue({status: 401});
    api.getNetologyGrades.mockResolvedValue({status: 200, data: {
        programs: [{title: 'Сети', semester: 5, complete: true, done: 1, tasks: [
            {id: 20, title: 'HTTP', status: 'accepted', score: 'excellent', task_type: 'common'},
        ]}],
        feedback: {semester: 5, program_title: 'Сети', content: 'Проверены оба запроса.'},
    }});
    render(<GradesModal isOpen onClose={jest.fn()} />);
    expect(await screen.findByText('«Запомнить меня»')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', {name: 'Нетология'}));
    const task = within(await screen.findByRole('listitem'));
    expect(task.getByText('HTTP')).toBeInTheDocument();
    expect(task.getByText('принято')).toBeInTheDocument();
    expect(task.getByText('отлично')).toBeInTheDocument();
    expect(screen.getByText('Проверены оба запроса.')).toBeInTheDocument();
});

test('changing the semester replaces the course list and attendance together', async () => {
    const periods = [{id: 'autumn', name: 'Осень'}, {id: 'spring', name: 'Весна'}];
    const semester = (id, name, present) => ({status: 200, data: {
        period_id: id, periods, attendance: {present, absent: 1 - present},
        courses: [{id: 1, name, results: [], lessons: []}],
    }});
    api.getGrades.mockResolvedValueOnce(semester('autumn', 'Архитектура', 0.75))
        .mockResolvedValueOnce(semester('spring', 'Алгоритмы', 0.9));
    render(<GradesModal isOpen onClose={jest.fn()} />);
    expect(await screen.findByText('Архитектура')).toBeInTheDocument();
    expect(screen.getByText('75%')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', {name: 'Семестр'}), {target: {value: 'spring'}});
    expect(await screen.findByText('Алгоритмы')).toBeInTheDocument();
    expect(api.getGrades).toHaveBeenLastCalledWith('spring');
    expect(screen.getByText('90%')).toBeInTheDocument();
    expect(screen.queryByText('Архитектура')).not.toBeInTheDocument();
});

test('the LMS card selects the right module and clears points for a closed gradebook', async () => {
    api.getLmsGrades.mockResolvedValueOnce({status: 200, data: {
        15: {grade: 4, text: '4 из 10'}, 16: {grade: 9, text: '9 из 10'},
    }}).mockResolvedValueOnce({status: 200, data: {}});
    const {rerender} = render(<LmsCard event={{course_id: 1, id: 16}} />);
    expect(await screen.findByText('9 из 10')).toBeInTheDocument();
    expect(screen.queryByText('4 из 10')).not.toBeInTheDocument();
    rerender(<LmsCard event={{course_id: 2, id: 16}} />);
    await waitFor(() => expect(api.getLmsGrades).toHaveBeenLastCalledWith(2));
    expect(screen.queryByText(/из 10/)).not.toBeInTheDocument();
});

test('another student in the same tab cannot reuse the previous LMS or Modeus session', async () => {
    const lesson = {id: 'lesson', start: '2026-10-12'};
    api.getVaultStatus.mockResolvedValueOnce({active: true}).mockResolvedValueOnce({active: false});
    api.getGrades.mockResolvedValueOnce({status: 200, data: {periods: []}});
    api.getLmsGrades.mockResolvedValueOnce({status: 200, data: {16: {grade: 9}}})
        .mockResolvedValueOnce({status: 200, data: {}});
    await expect(getLessonGrades(lesson)).resolves.toEqual({status: 'unknown-period'});
    await expect(fetchLmsCourseGrades(1)).resolves.toMatchObject({data: {16: {grade: 9}}});

    localStorage.setItem('modeus_person_id', '00000000-0000-0000-0000-000000000002');
    localStorage.setItem('lms-id', '2');
    await expect(getLessonGrades(lesson)).resolves.toEqual({status: 'no-vault'});
    await expect(fetchLmsCourseGrades(1)).resolves.toEqual({status: 200, data: {}});
    expect(api.getLmsGrades).toHaveBeenCalledTimes(2);
    expect(api.getGrades).toHaveBeenCalledTimes(1);
});

test('a late semester response cannot refill the cache after logout', async () => {
    api.getGrades.mockResolvedValueOnce({status: 200, data: {period_id: 'autumn'}})
        .mockResolvedValueOnce({status: 401});
    const previous = fetchGrades();
    clearGradeSession();
    await expect(previous).resolves.toEqual({status: 0});
    await expect(fetchGrades('autumn')).resolves.toEqual({status: 401});
});

test('a saved calendar cannot reveal previously loaded gradebooks', async () => {
    api.getLmsGrades.mockResolvedValue({status: 200, data: {16: {grade: 9}}});
    api.getGrades.mockResolvedValue({status: 200, data: {period_id: 'autumn'}});
    await fetchLmsCourseGrades(1);
    await fetchGrades('autumn');
    window.history.replaceState({}, '', '/?cache_only=true');
    try {
        await expect(fetchLmsCourseGrades(1)).resolves.toEqual({status: 0});
        await expect(fetchGrades('autumn')).resolves.toEqual({status: 0});
        expect(api.getLmsGrades).toHaveBeenCalledTimes(1);
        expect(api.getGrades).toHaveBeenCalledTimes(1);
    } finally {
        window.history.replaceState({}, '', '/');
    }
});
