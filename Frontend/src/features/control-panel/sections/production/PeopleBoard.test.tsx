import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import PeopleBoard from './PeopleBoard';
import { person } from './productionFixtures';

describe('PeopleBoard', () => {
    it('shows each person with their post, stage counts and norm', () => {
        render(
            <PeopleBoard
                people={[
                    person({ worker_id: 1, full_name: 'Коваль Марія', post_label: 'Зварник' }),
                    person({
                        worker_id: 2,
                        full_name: 'Шевченко Іван',
                        post_label: 'Паяльник',
                        workplace_code: 'sold_1',
                        counts: {
                            printed: 0,
                            assembled: 0,
                            welded: 0,
                            soldered: 31,
                            tested_ok: 0,
                            tested_defect: 2,
                        },
                        norm: { percent: null, without_norm: 31 },
                    }),
                ]}
                unattributed={0}
            />,
        );

        const rows = screen.getAllByRole('row').slice(1);
        expect(rows).toHaveLength(2);

        const maria = within(rows[0]!);
        expect(maria.getByText('Коваль Марія')).toBeInTheDocument();
        expect(maria.getByText('Зварник, weld_1')).toBeInTheDocument();
        expect(maria.getByText('12')).toBeInTheDocument();
        expect(maria.getByText('80%')).toBeInTheDocument();

        const ivan = within(rows[1]!);
        expect(ivan.getByText('Паяльник, sold_1')).toBeInTheDocument();
        expect(ivan.getByText('31')).toBeInTheDocument();
        expect(ivan.getByText('2')).toBeInTheDocument();
        // A card nobody timed is said in words, never as a zero bar.
        expect(ivan.getByText('норму не задано')).toBeInTheDocument();
        expect(ivan.queryByRole('meter')).not.toBeInTheDocument();
    });

    it('charges «Брак» to whoever made it and calls the tester’s work «Перевірено»', () => {
        render(
            <PeopleBoard
                people={[
                    person({ worker_id: 1, defects_made: 3 }),
                    person({
                        worker_id: 2,
                        full_name: 'Петренко Петро',
                        post_label: 'Контролер',
                        workplace_code: 'test_1',
                        counts: {
                            printed: 0,
                            assembled: 0,
                            welded: 0,
                            soldered: 0,
                            tested_ok: 7,
                            tested_defect: 3,
                        },
                        defects_made: 0,
                    }),
                ]}
                unattributed={0}
            />,
        );

        const heads = screen.getAllByRole('columnheader').map((th) => th.textContent);
        expect(heads).toContain('Перевірено');
        expect(heads).toContain('Брак');
        expect(heads).not.toContain('Готово');

        const rows = screen.getAllByRole('row').slice(1);
        const column = (label: string) => heads.indexOf(label);
        const cell = (row: HTMLElement, label: string) =>
            within(row).getAllByRole('cell')[column(label) - 1]!;
        // The welder's three failed packs are on the welder's row, in red.
        expect(cell(rows[0]!, 'Брак')).toHaveTextContent('3');
        expect(cell(rows[0]!, 'Брак')).toHaveClass('text-danger');
        // The tester found them: ten verdicts in all, and no defect of their own.
        expect(cell(rows[1]!, 'Перевірено')).toHaveTextContent('10');
        expect(cell(rows[1]!, 'Брак')).toHaveTextContent('—');
    });

    it('reads each person’s tempo, and says why a row has none', () => {
        render(
            <PeopleBoard
                people={[
                    person({
                        worker_id: 1,
                        tempo: {
                            stage: 'welded',
                            n: 14,
                            median_seconds: 252,
                            threshold_seconds: 756,
                            active_seconds: 3528,
                            break_seconds: 1920,
                            breaks: 1,
                        },
                    }),
                    person({ worker_id: 2, full_name: 'Шевченко Іван', tempo: null }),
                ]}
                unattributed={0}
            />,
        );

        const heads = screen.getAllByRole('columnheader').map((th) => th.textContent);
        const column = heads.indexOf('Темп');
        const rows = screen.getAllByRole('row').slice(1);
        const first = within(rows[0]!).getAllByRole('cell')[column - 1]!;
        const second = within(rows[1]!).getAllByRole('cell')[column - 1]!;

        expect(first).toHaveTextContent('4,2 хв/шт');
        expect(first).toHaveAttribute('title', 'Зварювання: медіана з 14 проміжків між сканами');
        expect(second).toHaveTextContent('—');
        expect(second).toHaveAttribute('title', 'Замало сканів поспіль, щоб порахувати темп');
    });

    it('says what is left to the norm, and why a row has nothing («У-5»)', () => {
        render(
            <PeopleBoard
                people={[
                    person({
                        worker_id: 1,
                        norm: {
                            percent: 70,
                            without_norm: 0,
                            clock: {
                                task: 'welding' as const,
                                battery_id: 7,
                                battery_name: '8S4P',
                                norm: 90,
                                packs_left: 28,
                                seconds_left: 3900,
                                tempo_seconds: 138,
                                packs_to_premium: null,
                                finish_at: '2026-10-02T13:40:00+00:00',
                                segments: [
                                    {
                                        task: 'welding',
                                        battery_id: 3,
                                        battery_name: '3S4P',
                                        start: '2026-10-02T05:05:00+00:00',
                                        end: '2026-10-02T11:30:00+00:00',
                                        packs: 60,
                                        fraction: 0.4,
                                    },
                                    {
                                        task: 'welding',
                                        battery_id: 7,
                                        battery_name: '8S4P',
                                        start: '2026-10-02T11:32:00+00:00',
                                        end: '2026-10-02T12:35:00+00:00',
                                        packs: 27,
                                        fraction: 0.3,
                                    },
                                ],
                            },
                        },
                    }),
                    person({ worker_id: 2, full_name: 'Шевченко Іван' }),
                ]}
                unattributed={0}
            />,
        );

        const heads = screen.getAllByRole('columnheader').map((th) => th.textContent);
        const column = heads.indexOf('До норми');
        const rows = screen.getAllByRole('row').slice(1);
        const first = within(rows[0]!).getAllByRole('cell')[column - 1]!;
        const second = within(rows[1]!).getAllByRole('cell')[column - 1]!;

        expect(first).toHaveTextContent('≈ 1 год 5 хв');
        expect(first).toHaveAttribute('title', 'До норми ≈ 1 год 5 хв — о 16:40');
        expect(second).toHaveTextContent('—');
        expect(second).toHaveAttribute('title', 'Сьогодні ще не сканував');
    });

    it('says how many defects name nobody, and nothing when none do', () => {
        const { rerender } = render(
            <PeopleBoard people={[person()]} unattributed={0} defectsUnattributed={2} />,
        );
        expect(
            screen.getByText(
                'Брак без винуватця: 2 — етап не вказано або стіл не був закріплений.',
            ),
        ).toBeInTheDocument();

        rerender(<PeopleBoard people={[person()]} unattributed={0} defectsUnattributed={0} />);
        expect(screen.queryByText(/Брак без винуватця/)).not.toBeInTheDocument();
    });

    it('says how many scans went to nobody', () => {
        render(<PeopleBoard people={[person()]} unattributed={3} />);

        expect(screen.getByText(/Не зараховано нікому: 3/)).toBeInTheDocument();
    });

    it('marks who sits past the idle threshold, and counts them under the board', () => {
        render(
            <PeopleBoard
                people={[
                    person({ worker_id: 1, idle_minutes: 150 }),
                    person({ worker_id: 2, full_name: 'Шевченко Іван', idle_minutes: null }),
                ]}
                unattributed={0}
                idle={{ after_minutes: 120, count: 1 }}
            />,
        );

        const rows = screen.getAllByRole('row').slice(1);
        expect(within(rows[0]!).getByText('простій 2 год 30 хв')).toBeInTheDocument();
        expect(within(rows[1]!).queryByText(/простій/)).not.toBeInTheDocument();
        expect(
            screen.getByText('Без сканувань понад 2 год: 1 людина за столами.'),
        ).toBeInTheDocument();
    });

    it('says nothing about idleness on a day with none, or on a past day', () => {
        const { rerender } = render(
            <PeopleBoard
                people={[person()]}
                unattributed={0}
                idle={{ after_minutes: 120, count: 0 }}
            />,
        );
        expect(screen.queryByText(/Без сканувань/)).not.toBeInTheDocument();

        rerender(<PeopleBoard people={[person()]} unattributed={0} idle={null} />);
        expect(screen.queryByText(/Без сканувань/)).not.toBeInTheDocument();
    });

    it('reads each person’s norm balance in days, short in red and ahead in green («КЯ-5»)', () => {
        const balance = (workerId: number, days: number | null) => ({
            worker_id: workerId,
            balance_percent: days === null ? null : days * 100,
            balance_days: days,
            balance_units: days === null ? null : Math.round(days * 20),
            unit_article: 'PRO-6S3P',
            unit_task: 'welding',
            since: '2026-10-20',
            unpaid_days: 3,
            paid_days: 0,
            text: days === null ? null : `${days} дня`,
        });
        render(
            <PeopleBoard
                people={[
                    person({ worker_id: 1, full_name: 'Коваль Марія' }),
                    person({ worker_id: 2, full_name: 'Бондар Іван' }),
                    person({ worker_id: 3, full_name: 'Ткач Петро' }),
                    person({ worker_id: 4, full_name: 'Шевченко Олена' }),
                ]}
                unattributed={0}
                balances={
                    new Map([
                        [1, balance(1, -0.4)],
                        [2, balance(2, 1.2)],
                        [3, balance(3, null)],
                    ])
                }
            />,
        );

        expect(screen.getByRole('columnheader', { name: 'Баланс' })).toBeInTheDocument();
        const short = screen.getByText('−0,4 дня');
        expect(short).toHaveClass('text-danger');
        expect(short).toHaveAttribute('title', 'з 20.10.2026: -0.4 дня');
        expect(screen.getByText('+1,2 дня')).toHaveClass('text-success');
        // No norm day and no answer at all both read «—», never a zero.
        const row = (name: string) => screen.getByText(name).closest('tr') as HTMLElement;
        expect(within(row('Ткач Петро')).getAllByText('—').length).toBeGreaterThan(0);
        expect(within(row('Шевченко Олена')).queryByText(/дня|днів/)).not.toBeInTheDocument();
    });

    it('draws «—» in the balance column while the balance is not read', () => {
        render(<PeopleBoard people={[person()]} unattributed={0} />);
        const cells = screen.getByText('Коваль Марія').closest('tr') as HTMLElement;
        expect(within(cells).queryByText(/дня|днів/)).not.toBeInTheDocument();
    });
});
