import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { WorkerInfo } from '@/types';
import MyAttendanceBlock from './MyAttendanceBlock';
import type { AttendanceRecord } from './AttendanceTab';

/**
 * The block draws a question or an answer, and it used to draw the answer
 * either way.
 *
 * With no row it read `record?.isPresent ?? true`: switched on, nine hours,
 * indistinguishable from a day the person had actually typed. That was
 * survivable while the submit wrote those nine hours anyway. It is not
 * survivable now the submit refuses an unanswered day — the one block on the
 * screen the reader has to fill in would be the one block that looks filled.
 */

const ME: WorkerInfo = {
    id: 7,
    unique_code: 'S1',
    full_name: 'Ткаченко Олег',
    system_role: 'senior',
    specialization: 'senior_welder',
    is_hidden: false,
};

const MINUTES = [
    { value: 0, label: '00' },
    { value: 30, label: '30' },
];

function renderBlock(record: AttendanceRecord | undefined) {
    return render(
        <MyAttendanceBlock
            me={ME}
            record={record}
            minuteOptions={MINUTES}
            toggleAttendance={vi.fn()}
            handleHoursChange={vi.fn()}
            handleHoursBlur={vi.fn()}
            handleMinutesChange={vi.fn()}
        />,
    );
}

describe('MyAttendanceBlock', () => {
    it('asks for the day rather than answering it when there is no row', () => {
        renderBlock(undefined);

        expect(screen.getByText('Відмітьте свою явку')).toBeInTheDocument();
        expect(screen.getByRole('switch')).not.toBeChecked();
        // The hours only appear once presence has been said — an empty day has
        // no hours to correct.
        expect(screen.queryByLabelText('Мої години')).not.toBeInTheDocument();
    });

    it('says what the refusal at «Зберегти зміну» will say, before the end of the day', () => {
        renderBlock(undefined);

        expect(screen.getByText(/зміну здати не вийде/)).toBeInTheDocument();
    });

    it('shows the answer once it exists', () => {
        renderBlock({
            isPresent: true,
            hours: 4,
            minutes: 30,
            absence_reason: null,
            comment: null,
            lockedAt: null,
        });

        expect(screen.getByText('Моя явка')).toBeInTheDocument();
        expect(screen.getByRole('switch')).toBeChecked();
        expect(screen.getByLabelText('Мої години')).toHaveValue('4');
        expect(screen.queryByText(/зміну здати не вийде/)).not.toBeInTheDocument();
    });

    it('counts an absence as an answer', () => {
        renderBlock({
            isPresent: false,
            hours: 0,
            minutes: 0,
            absence_reason: 'Лікарняний',
            comment: null,
            lockedAt: null,
        });

        expect(screen.getByText('Моя явка')).toBeInTheDocument();
        expect(screen.queryByText(/зміну здати не вийде/)).not.toBeInTheDocument();
    });

    it('does not nag about a day the director has already settled', () => {
        // A locked row is a row: the warning would be advice about a control
        // this person no longer has.
        renderBlock({
            isPresent: true,
            hours: 9,
            minutes: 0,
            absence_reason: null,
            comment: null,
            lockedAt: '2026-08-28T06:00:00+03:00',
        });

        expect(screen.getByText(/закріпив керівник/)).toBeInTheDocument();
        expect(screen.queryByText(/зміну здати не вийде/)).not.toBeInTheDocument();
    });
});
