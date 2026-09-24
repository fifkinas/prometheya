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
});
