import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import DefectCard from './DefectCard';
import * as fx from './overviewFixtures';
import { answered, failed } from './testQuery';

describe('DefectCard', () => {
    it('draws the day’s scrap rate and its two counts', () => {
        const { container } = render(<DefectCard scrap={answered(fx.qualityToday())} />);
        expect(screen.getByText('Брак сьогодні')).toBeInTheDocument();
        expect(screen.getByText('1,8 %')).toBeInTheDocument();
        expect(container).toHaveTextContent('5 з 281 записаних');
    });

    it('says nothing is recorded yet instead of «0 %»', () => {
        const { container } = render(
            <DefectCard scrap={answered({ good: 0, defect: 0, defect_rate: 0 })} />,
        );
        expect(screen.getByText('ще не записано')).toBeInTheDocument();
        expect(container).not.toHaveTextContent('%');
    });

    it('offers to read again when the read failed', () => {
        render(<DefectCard scrap={failed()} />);
        expect(screen.getByText('не прочитано')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });
});
