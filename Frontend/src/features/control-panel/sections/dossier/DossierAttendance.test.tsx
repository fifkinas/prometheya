import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { LiveAttendanceMark, LiveAttendanceRow } from '@/api/director.api';
import DossierAttendance from './DossierAttendance';
import { groupMarks } from './attendance.utils';

let nextId = 1;

function mark(foreman: string, fields: Partial<LiveAttendanceMark>): LiveAttendanceMark {
    return {
        att_id: nextId++,
        foreman,
        is_present: true,
        hours: 9,
        minutes: 0,
        live_hours: 9,
        live_minutes: 0,
        absence_reason: null,
        comment: null,
        ...fields,
    };
}

function row(
    marks: LiveAttendanceMark[],
    extra: Partial<LiveAttendanceRow> = {},
): LiveAttendanceRow {
    return {
        worker_id: 7,
        worker_name: 'Спірна Працівниця',
        specialization: 'Паяльник',
        marks,
        has_conflict: true,
        ...extra,
    };
}

function renderBlock(record: LiveAttendanceRow | undefined) {
    return render(
        <DossierAttendance
            record={record}
            history={[]}
            attDate="2026-09-25"
            canOverride={false}
            onRefresh={vi.fn()}
            onReset={vi.fn()}
            isResetting={false}
            draft={null}
            setDraft={vi.fn()}
            onSubmitOverride={vi.fn()}
            isSubmitting={false}
        />,
    );
}

const SICK = { is_present: false, hours: 0, absence_reason: 'sick' } as const;

describe('groupMarks («Р-22»)', () => {
    it('puts foremen who entered the same value in one group', () => {
        const groups = groupMarks(
            row([
                mark('Шпак Жанна Іванівна', {}),
                mark('Ковальова Наталія Петрівна', SICK),
                mark('Бражник Станіслав Олегович', {}),
            ]),
        );

        expect(groups.map((g) => g.marks.map((m) => m.foreman))).toEqual([
            ['Шпак Жанна Іванівна', 'Бражник Станіслав Олегович'],
            ['Ковальова Наталія Петрівна'],
        ]);
    });

    it('reads a blank absence reason as «Прогул», as the merge does', () => {
        const groups = groupMarks(
            row(
                [
                    mark('А', { is_present: false, absence_reason: null }),
                    mark('Б', { is_present: false, absence_reason: 'truancy' }),
                ],
                { has_conflict: false },
            ),
        );

        expect(groups).toHaveLength(1);
    });

    it('marks the group the server settled the day to', () => {
        const groups = groupMarks(
            row([mark('А', {}), mark('Б', SICK)], {
                merged: { is_present: false, hours: 0, minutes: 0, absence_reason: 'sick' },
            }),
        );

        expect(groups.map((g) => g.wins)).toEqual([false, true]);
    });

    it('marks nothing when everyone agrees or the server sent no answer', () => {
        const agreed = groupMarks(
            row([mark('А', {}), mark('Б', {})], {
                has_conflict: false,
                merged: { is_present: true, hours: 9, minutes: 0, absence_reason: null },
            }),
        );
        const older = groupMarks(row([mark('А', {}), mark('Б', SICK)]));

        expect(agreed.some((g) => g.wins)).toBe(false);
        expect(older.some((g) => g.wins)).toBe(false);
    });
});

describe('DossierAttendance («Р-22»)', () => {
    it('draws one row per value with every foreman named, and marks the winner', () => {
        renderBlock(
            row(
                [
                    mark('Шпак Жанна Іванівна', {}),
                    mark('Бражник Станіслав Олегович', {}),
                    mark('Ковальова Наталія Петрівна', { hours: 4, minutes: 30 }),
                ],
                { merged: { is_present: true, hours: 4, minutes: 30, absence_reason: null } },
            ),
        );

        expect(
            screen.getByText(/У звіт піде позначений варіант — так вирішує правило злиття явки/),
        ).toBeInTheDocument();
        const badge = screen.getByText('У звіт піде');
        const winner = badge.closest<HTMLElement>('div.rounded-md')!;
        expect(within(winner).getByText(/Ковальова/)).toBeInTheDocument();
        expect(screen.getByText(/Шпак Ж\..*, Бражник С\./)).toBeInTheDocument();
    });

    it('keeps each foreman’s comment, named, inside a shared row', () => {
        renderBlock(
            row(
                [
                    mark('Шпак Жанна Іванівна', { comment: 'пішла о 15:00' }),
                    mark('Бражник Станіслав Олегович', { comment: 'була до кінця' }),
                ],
                { has_conflict: false },
            ),
        );

        expect(screen.getByText(/Шпак Ж\. І\.: пішла о 15:00/)).toBeInTheDocument();
        expect(screen.getByText(/Бражник С\. О\.: була до кінця/)).toBeInTheDocument();
    });

    it('falls back to the rule’s name when the server sent no answer', () => {
        renderBlock(row([mark('А', {}), mark('Б', SICK)]));

        expect(screen.getByText(/У звіт піде варіант за правилом злиття явки/)).toBeInTheDocument();
        expect(screen.queryByText('У звіт піде')).not.toBeInTheDocument();
    });

    it('says nobody has marked the person yet', () => {
        renderBlock(undefined);

        expect(
            screen.getByText('Ніхто з бригадирів ще не відмітив працівника.'),
        ).toBeInTheDocument();
    });
});
