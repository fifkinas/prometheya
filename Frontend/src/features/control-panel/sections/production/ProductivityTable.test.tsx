import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { ProductivityPerson, ProductivityStage } from '@/api/productivity.api';

import ProductivityTable from './ProductivityTable';
import { plainNumber } from './productivityWords';

/**
 * «У-3b», P-202: the tempo column reads packs an hour of work, whole from ten
 * up, with the time a pack takes on a muted line under it; no tempo is said in
 * words; the counts are grouped the way `uk-UA` groups them.
 */

function stage(overrides: Partial<ProductivityStage> = {}): ProductivityStage {
    return {
        stage: 'welded',
        packs: 40,
        days: 1,
        packs_a_day: 40,
        tempo: { median_seconds: 18, n: 39 },
        norm_days: null,
        ...overrides,
    };
}

function renderTable(stages: ProductivityStage[]) {
    const person: ProductivityPerson = {
        worker_id: 7,
        full_name: 'Коваль Іван',
        post_label: 'Зварник',
        stages,
    };
    return render(<ProductivityTable rows={[person]} withNorm={false} />);
}

describe('ProductivityTable', () => {
    it('names the column by the hour of work', () => {
        renderTable([stage()]);
        expect(screen.getByRole('columnheader', { name: 'За годину роботи' })).toBeInTheDocument();
        expect(screen.queryByText('Темп, хв/шт')).not.toBeInTheDocument();
    });

    it('reads 18 s a pack as 200 an hour', () => {
        renderTable([stage()]);
        const cell = screen.getByTitle('Медіана 39 проміжків між скануваннями');
        expect(cell).toHaveTextContent(/^20018 с на штуку$/);
        expect(screen.getByText('18 с на штуку')).toHaveClass('text-ink-muted');
    });

    it('reads 480 s a pack as 7,5 an hour, one decimal below ten', () => {
        renderTable([stage({ tempo: { median_seconds: 480, n: 4 } })]);
        const cell = screen.getByTitle('Медіана 4 проміжків між скануваннями');
        expect(cell).toHaveTextContent(/^7,58,0 хв на штуку$/);
    });

    it('says «мало даних» without a tempo, the reason on hover', () => {
        renderTable([stage({ tempo: null })]);
        const cell = screen.getByTitle('Темп рахується від двох сканувань підряд');
        expect(cell).toHaveTextContent(/^мало даних$/);
        expect(screen.queryByText('—')).not.toBeInTheDocument();
    });

    it('prints «За день» whole and groups the count', () => {
        renderTable([stage({ packs: 3385, days: 6, packs_a_day: 564.2 })]);
        const row = screen.getByText('Зварювання').closest('tr') as HTMLElement;
        const cells = Array.from(row.querySelectorAll('td')).map((td) => td.textContent);
        expect(cells.slice(0, 4)).toEqual(['Зварювання', plainNumber(3385), '6', '564']);
        expect(plainNumber(3385)).toBe('3 385');
    });
});
