import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import TempoByArticleCard from './TempoByArticleCard';

describe('TempoByArticleCard', () => {
    it('says a day without three scans in a row has no tempo yet, never a zero', () => {
        render(<TempoByArticleCard rows={[]} />);

        expect(
            screen.getByText(
                'За цей день темп ще не порахувати: потрібно щонайменше три скани поспіль за одним столом.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByText(/хв\/шт/)).not.toBeInTheDocument();
    });

    it('reads each article at each stage with how many intervals and people it stands on', () => {
        render(
            <TempoByArticleCard
                rows={[
                    {
                        battery_id: 3,
                        battery_name: 'ПА-48',
                        stage: 'welded',
                        median_seconds: 180,
                        n: 4,
                        people: 2,
                    },
                    {
                        battery_id: 3,
                        battery_name: 'ПА-48',
                        stage: 'testing',
                        median_seconds: 45,
                        n: 21,
                        people: 1,
                    },
                ]}
            />,
        );

        expect(screen.getByText('3,0 хв/шт')).toBeInTheDocument();
        expect(screen.getByText('Зварювання · 4 проміжки, 2 людини')).toBeInTheDocument();
        expect(screen.getByText('45 с/шт')).toBeInTheDocument();
        expect(screen.getByText('Перевірка · 21 проміжок, 1 людина')).toBeInTheDocument();
    });
});
