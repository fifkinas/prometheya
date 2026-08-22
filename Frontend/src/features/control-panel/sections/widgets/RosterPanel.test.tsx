import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import RosterPanel from './RosterPanel';
import type { StaffMember } from '@/api/admin.api';
import type { RosterStatusFilter } from '@/features/control-panel/sections/director.utils';

/**
 * «Список не відображається повністю, половина не показується.»
 *
 * Three rewrites of this card went after the rendering — window virtualization,
 * scroll offsets, row heights — and the complaint survived all three, because
 * nothing on screen ever said whether people were missing or merely filtered
 * out. These tests hold both ends: every worker really is painted, and the card
 * states what it is showing (owner report, 19.08.2026).
 */
function makeWorker(n: number, overrides: Partial<StaffMember> = {}): StaffMember {
    return {
        id: n,
        unique_code: `W-${String(n).padStart(3, '0')}`,
        full_name: `Працівник ${String(n).padStart(3, '0')}`,
        specialization: 'solderer',
        system_role: 'worker',
        is_hidden: false,
        hourly_rate: 0,
        rate_solder: 0,
        rate_weld: 0,
        rate_assemble: 0,
        today_total: 0,
        today_output: 0,
        ...overrides,
    };
}

/** The status filter lives in MainTab, so the harness owns it here too. */
function renderRoster(workers: StaffMember[]) {
    function Harness() {
        const [statusFilter, setStatusFilter] = useState<RosterStatusFilter>('all');
        return (
            <RosterPanel
                workers={workers}
                liveAttendance={[]}
                onSelectWorker={vi.fn()}
                attDate="2026-08-21"
                viewerCode={null}
                statusFilter={statusFilter}
                setStatusFilter={setStatusFilter}
            />
        );
    }
    return render(<Harness />);
}

const cards = () => screen.getAllByRole('button', { name: /^Відкрити досьє:/ });

describe('RosterPanel paints the whole roster', () => {
    it('draws a card for every worker, not for the first screenful', () => {
        renderRoster(Array.from({ length: 60 }, (_, i) => makeWorker(i + 1)));

        expect(cards()).toHaveLength(60);
        expect(screen.getByText('Працівник 060')).toBeInTheDocument();
    });

    it('says how many of how many are on screen', () => {
        renderRoster(Array.from({ length: 60 }, (_, i) => makeWorker(i + 1)));

        expect(screen.getByText('Показано 60 з 60')).toBeInTheDocument();
    });

    it('counts the stealth section separately instead of losing it', () => {
        const workers = [
            ...Array.from({ length: 5 }, (_, i) => makeWorker(i + 1)),
            makeWorker(6, { is_hidden: true }),
            makeWorker(7, { is_hidden: true }),
        ];

        renderRoster(workers);

        expect(screen.getByText('Показано 5 з 5')).toBeInTheDocument();
        expect(screen.getByText('· 2 у стелс-відділі нижче')).toBeInTheDocument();
    });
});

describe('RosterPanel says when a filter is holding people back', () => {
    it('reports the narrowed count and offers the way back', async () => {
        const user = userEvent.setup();
        renderRoster(Array.from({ length: 60 }, (_, i) => makeWorker(i + 1)));

        await user.type(screen.getByLabelText('Пошук працівника за іменем або номером'), '007');

        expect(cards()).toHaveLength(1);
        expect(screen.getByText('Показано 1 з 60')).toBeInTheDocument();
        expect(screen.getByText('· фільтр увімкнено')).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Показати всіх' }));

        expect(cards()).toHaveLength(60);
        expect(screen.queryByRole('button', { name: 'Показати всіх' })).not.toBeInTheDocument();
    });

    // The status filter is set by clicking a counter ABOVE this card, so a
    // director can land in a narrowed roster without choosing one here.
    it('marks the state filter as pressed and undoes it', async () => {
        const user = userEvent.setup();
        renderRoster(Array.from({ length: 4 }, (_, i) => makeWorker(i + 1)));

        await user.click(screen.getByRole('button', { name: 'Присутні' }));

        expect(screen.getByRole('button', { name: 'Присутні' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(screen.getByText('Показано 0 з 4')).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Показати всіх' }));

        expect(cards()).toHaveLength(4);
        expect(screen.getByText('Показано 4 з 4')).toBeInTheDocument();
    });
});

/**
 * «Оба числа рядом» — owner decision, 22.08.2026.
 *
 * The card carried no output figure at all, and the one number the plant DID
 * see elsewhere («Друк») is labels printed, not work done. They disagree all
 * day by design: the label goes on before the battery is built, the work is
 * written up after it. Showing either one alone is what taught the shop to
 * read the wrong one as production.
 */
describe('RosterPanel shows the day as two counts, each named', () => {
    it('draws the printed and the recorded figure side by side', () => {
        renderRoster([makeWorker(1, { today_total: 40, today_output: 25 })]);

        const card = cards()[0];

        expect(card).toHaveTextContent('Друк: 40');
        expect(card).toHaveTextContent('Записано: 25');
    });

    it('shows a zero for work nobody has written up yet, not the printed figure', () => {
        // The ordinary state for most of a shift, and the case where one
        // number would have been silently wrong rather than merely incomplete.
        renderRoster([makeWorker(2, { today_total: 30, today_output: 0 })]);

        const card = cards()[0];

        expect(card).toHaveTextContent('Друк: 30');
        expect(card).toHaveTextContent('Записано: 0');
    });
});
