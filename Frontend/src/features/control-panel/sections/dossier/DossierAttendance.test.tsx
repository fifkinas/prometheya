import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import type { LiveAttendanceMark, LiveAttendanceRow } from '@/api/director.api';
import { markAuthor } from '@/features/control-panel/sections/director.utils';
import DossierAttendance from './DossierAttendance';
import { draftFromMark, groupMarks, type OverrideDraft } from './attendance.utils';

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

function renderBlock(
    record: LiveAttendanceRow | undefined,
    options: {
        canOverride?: boolean;
        onPickVariant?: (draft: OverrideDraft) => void;
        isSubmitting?: boolean;
    } = {},
) {
    return render(
        <DossierAttendance
            record={record}
            history={[]}
            attDate="2026-09-25"
            canOverride={options.canOverride ?? false}
            onRefresh={vi.fn()}
            onReset={vi.fn()}
            isResetting={false}
            draft={null}
            setDraft={vi.fn()}
            onSubmitOverride={vi.fn()}
            onPickVariant={options.onPickVariant ?? vi.fn()}
            isSubmitting={options.isSubmitting ?? false}
        />,
    );
}

const PICK = /Закріпити цей варіант/;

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

describe('draftFromMark («Р-22»)', () => {
    it('carries a blank reason as an empty string, the form’s own «none»', () => {
        expect(draftFromMark(mark('А', { is_present: false, hours: 0 }))).toEqual({
            is_present: false,
            hours: 0,
            minutes: 0,
            absence_reason: '',
        });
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

    it('offers the pick in every variant row to whoever may override', () => {
        renderBlock(
            row([mark('Шпак Жанна Іванівна', {}), mark('Ковальова Наталія Петрівна', SICK)]),
            {
                canOverride: true,
            },
        );

        expect(screen.getAllByRole('button', { name: /Закріпити варіант/ })).toHaveLength(2);
        expect(
            screen.getByText(/закріпіть інший варіант кнопкою в його рядку/),
        ).toBeInTheDocument();
    });

    it('a pick sends that row’s values, not the newest mark’s', async () => {
        const onPickVariant = vi.fn();
        renderBlock(
            row([
                mark('Шпак Жанна Іванівна', { hours: 8, minutes: 30 }),
                mark('Ковальова Наталія Петрівна', SICK),
            ]),
            { canOverride: true, onPickVariant },
        );

        await userEvent.click(
            screen.getByRole('button', { name: /Закріпити варіант .* Ковальова/ }),
        );

        expect(onPickVariant).toHaveBeenCalledTimes(1);
        expect(onPickVariant).toHaveBeenCalledWith({
            is_present: false,
            hours: 0,
            minutes: 0,
            absence_reason: 'sick',
        });
    });

    it('offers no pick without the right, and says who has it', () => {
        renderBlock(row([mark('А', {}), mark('Б', SICK)]));

        expect(screen.queryByRole('button', { name: PICK })).not.toBeInTheDocument();
        expect(
            screen.getByText(/Закріпити інший варіант може той, хто має право/),
        ).toBeInTheDocument();
    });

    it('offers no pick when the foremen agree or the day is already settled', () => {
        // A lock clears `has_conflict` on the server; one answer is no choice.
        renderBlock(row([mark('А', {}), mark('Б', {})], { has_conflict: false }), {
            canOverride: true,
        });

        expect(screen.queryByRole('button', { name: PICK })).not.toBeInTheDocument();
    });

    it('holds the pick while a write is in flight', () => {
        renderBlock(row([mark('А', {}), mark('Б', SICK)]), {
            canOverride: true,
            isSubmitting: true,
        });

        for (const button of screen.getAllByRole('button', { name: /Закріпити варіант/ })) {
            expect(button).toBeDisabled();
        }
    });

    it('names who overwrote a locked day («Х-8»)', () => {
        renderBlock(
            row(
                [
                    mark('Шпак Жанна Іванівна', {
                        ...SICK,
                        locked_at: '2026-09-25T10:15:00+03:00',
                        locked_by_name: 'Директор Перезапису Петрович',
                    }),
                ],
                { has_conflict: false },
            ),
        );

        expect(screen.getByText(/Перезаписано: Директор П\. П\./)).toBeInTheDocument();
    });

    it('reads «керівництво» on a lock whose writer is unknown', () => {
        renderBlock(
            row(
                [
                    mark('Шпак Жанна Іванівна', {
                        ...SICK,
                        locked_at: '2026-09-25T10:15:00+03:00',
                        locked_by_name: null,
                    }),
                ],
                { has_conflict: false },
            ),
        );

        expect(screen.getByText(/Перезаписано: керівництво/)).toBeInTheDocument();
    });

    it('says nobody has marked the person yet', () => {
        renderBlock(undefined);

        expect(
            screen.getByText('Ніхто з бригадирів ще не відмітив працівника.'),
        ).toBeInTheDocument();
    });
});

// «ДФ-3», D6: a supervisor's own mark lives in the management shift as well.
describe('markAuthor for a mark in the management shift', () => {
    it("reads «власна відмітка» for the person's own mark", () => {
        expect(
            markAuthor({
                foreman: 'Корекція керівництва',
                is_management: true,
                corrected_by_name: 'Тестовий Програміст Іванович',
                is_own: true,
            }),
        ).toBe('власна відмітка');
    });

    it('keeps «корекція керівництва» with its author for anything else', () => {
        expect(
            markAuthor({
                foreman: 'Корекція керівництва',
                is_management: true,
                corrected_by_name: 'Тестовий Директор Петрович',
                is_own: false,
            }),
        ).toBe('корекція керівництва (Тестовий Д. П.)');
    });
});

/**
 * The page's state around the block, the way `useWorkerDossier` holds it: the
 * draft, the seed, and the submit that calls the override route.
 */
function Harness({
    record,
    onSubmit,
}: {
    record: LiveAttendanceRow | undefined;
    onSubmit: (draft: OverrideDraft | null) => void;
}) {
    const [draft, setDraft] = useState<OverrideDraft | null>(null);
    return (
        <DossierAttendance
            record={record}
            history={[]}
            attDate="2026-11-16"
            canOverride
            onRefresh={vi.fn()}
            onReset={vi.fn()}
            isResetting={false}
            draft={draft}
            setDraft={setDraft}
            onSeedDraft={() =>
                setDraft({ is_present: true, hours: 9, minutes: 0, absence_reason: '' })
            }
            onSubmitOverride={() => onSubmit(draft)}
            onPickVariant={vi.fn()}
            isSubmitting={false}
        />
    );
}

// «ДФ-3», D8: one person can be counted without a hand-in, from the card.
describe('DossierAttendance on a day nobody marked («ДФ-3»)', () => {
    it('opens a seeded form from the button and writes the day', async () => {
        const user = userEvent.setup();
        const onSubmit = vi.fn();
        render(<Harness record={undefined} onSubmit={onSubmit} />);

        expect(screen.queryByText('Явка за 16.11.2026')).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Поставити явку за 16.11.2026' }));

        expect(screen.getByText('Явка за 16.11.2026')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Присутній' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(screen.getByLabelText('Годин:')).toHaveValue(9);
        expect(
            screen.queryByRole('button', { name: 'Поставити явку за 16.11.2026' }),
        ).not.toBeInTheDocument();
        expect(screen.queryByText(/Корекція явки/)).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Записати явку за 16.11.2026' }));

        expect(onSubmit).toHaveBeenCalledWith({
            is_present: true,
            hours: 9,
            minutes: 0,
            absence_reason: '',
        });
    });

    it('offers no button to somebody who may not correct attendance', () => {
        renderBlock(undefined, { canOverride: false });

        expect(screen.queryByRole('button', { name: /Поставити явку/ })).not.toBeInTheDocument();
    });

    it("keeps today's labels when the day has marks", () => {
        render(
            <DossierAttendance
                record={row([mark('Шпак Жанна Іванівна', {})], { has_conflict: false })}
                history={[]}
                attDate="2026-11-16"
                canOverride
                onRefresh={vi.fn()}
                onReset={vi.fn()}
                isResetting={false}
                draft={draftFromMark(mark('Шпак Жанна Іванівна', {}))}
                setDraft={vi.fn()}
                onSeedDraft={vi.fn()}
                onSubmitOverride={vi.fn()}
                onPickVariant={vi.fn()}
                isSubmitting={false}
            />,
        );

        expect(screen.getByText('Корекція явки за 16.11.2026 (всі бригадири)')).toBeInTheDocument();
        expect(
            screen.getByRole('button', {
                name: 'Перезаписати явку за 16.11.2026 в усіх бригадирів',
            }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Поставити явку/ })).not.toBeInTheDocument();
        expect(screen.queryByText('Явка за 16.11.2026')).not.toBeInTheDocument();
    });
});
