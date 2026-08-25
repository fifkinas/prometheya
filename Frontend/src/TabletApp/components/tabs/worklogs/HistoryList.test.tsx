import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import HistoryList from './HistoryList';

/**
 * The list at the bottom of the output form, before anything is in it.
 *
 * «Записів ще немає» is true and useless: a foreman on his first shift cannot
 * tell from it whether this panel is where output goes, whether he has to
 * press something else first, or whether the tablet has simply lost the day
 * (C-15).
 */
describe('HistoryList when the day has not started', () => {
    it('says what will land here and how to put it there', () => {
        render(<HistoryList logs={[]} onOpen={vi.fn()} />);

        expect(screen.getByText('Записів ще немає')).toBeInTheDocument();
        expect(screen.getByText(/натисніть «Додати»/)).toBeInTheDocument();
    });

    it('drops the explanation once there is something to read instead', () => {
        render(
            <HistoryList
                logs={[
                    {
                        key: 'k',
                        worker_id: 1,
                        worker_name: 'Тесленко Іван',
                        battery_name: 'PRO-6S3P-EVE50E',
                        task_type: 'Паяння',
                        total_good: 40,
                        total_defect: 0,
                        history: [],
                    },
                ]}
                onOpen={vi.fn()}
            />,
        );

        expect(screen.queryByText('Записів ще немає')).not.toBeInTheDocument();
        expect(screen.getByText('Тесленко Іван')).toBeInTheDocument();
    });
});
