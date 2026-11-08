import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import HallCard from './HallCard';
import * as fx from './overviewFixtures';
import { computeHall } from './overviewMath';
import { answered, failed, pending } from './testQuery';
import type { HallReads } from './useHallLive';

const DAY = '2026-11-06';

function reads(
    withPlan: boolean,
    tables: { data: ReturnType<typeof fx.workplaces> | undefined } = answered(fx.workplaces(DAY)),
): HallReads {
    const live = tables.data
        ? computeHall(
              fx.hallItems(),
              tables.data,
              withPlan ? fx.board(DAY) : null,
              withPlan ? fx.doorDay(DAY) : null,
              fx.staff(),
          )
        : null;
    return {
        live,
        hall: answered(fx.hall()),
        tables,
        plan: withPlan ? answered(fx.board(DAY)) : pending(),
        door: withPlan ? answered(fx.doorDay(DAY)) : pending(),
        seesPlan: withPlan,
        today: DAY,
    } as unknown as HallReads;
}

describe('HallCard', () => {
    it('says who sits, what is free and who is expected, and opens the hall', async () => {
        const onOpen = vi.fn();
        const { container } = render(<HallCard hall={reads(true)} onOpen={onOpen} />);
        expect(container).toHaveTextContent('Зал: сидять 14');
        expect(container).toHaveTextContent('вільних 5');
        expect(container).toHaveTextContent('очікуються 3');
        await userEvent.click(screen.getByRole('button', { name: 'Хто де сидить' }));
        expect(onOpen).toHaveBeenCalledOnce();
    });

    it('does not say «очікуються» without the day’s plan', () => {
        const { container } = render(<HallCard hall={reads(false)} onOpen={vi.fn()} />);
        expect(container).toHaveTextContent('Зал: сидять 14');
        expect(container).not.toHaveTextContent('очікуються');
    });

    it('names a failed read of the tables', () => {
        render(<HallCard hall={reads(false, failed())} onOpen={vi.fn()} />);
        expect(screen.getByRole('alert')).toHaveTextContent('столи не прочитано');
    });
});
