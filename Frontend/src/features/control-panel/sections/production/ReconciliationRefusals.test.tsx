import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { REFUSALS_UNAVAILABLE } from '@/features/production/refusals';

import ReconciliationRefusals from './ReconciliationRefusals';

describe('ReconciliationRefusals', () => {
    it('lists the refused tables in the order the server sorted them, with their classes', () => {
        render(
            <ReconciliationRefusals
                refusals={{
                    kept: true,
                    available: true,
                    tables: [
                        {
                            code: 's1_4',
                            label_uk: 'Пайка 4',
                            total: 5,
                            by_reason: { stage: 2, duplicate: 3 },
                        },
                        { code: 'w1_1', label_uk: 'Зварка 1', total: 1, by_reason: { badge: 1 } },
                    ],
                }}
            />,
        );

        const block = screen.getByRole('region', { name: 'Відмови сканування' });
        const items = within(block).getAllByRole('listitem');
        expect(items.map((item) => item.textContent)).toEqual([
            '«Пайка 4»5дублікат 3, не той етап 2',
            '«Зварка 1»1бейдж не діє 1',
        ]);
    });

    it('says no table refused rather than drawing an empty list', () => {
        render(<ReconciliationRefusals refusals={{ kept: true, available: true, tables: [] }} />);
        expect(
            screen.getByText('Жоден стіл цього дня не відмовив у скануванні.'),
        ).toBeInTheDocument();
    });

    it('says a day past the week is no longer kept', () => {
        render(<ReconciliationRefusals refusals={{ kept: false, available: true, tables: [] }} />);
        expect(screen.getByText(/зберігаються 7 днів/)).toBeInTheDocument();
    });

    it('says Redis could not answer', () => {
        render(<ReconciliationRefusals refusals={{ kept: true, available: false, tables: [] }} />);
        expect(screen.getByText(REFUSALS_UNAVAILABLE)).toBeInTheDocument();
    });

    it('draws nothing for a server that sends no block', () => {
        const { container } = render(<ReconciliationRefusals refusals={null} />);
        expect(container).toBeEmptyDOMElement();
    });
});
