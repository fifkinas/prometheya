import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import RosterPanel from './RosterPanel';
import type { StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow } from '@/api/director.api';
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
        today_total: 0,
        today_output: 0,
        ...overrides,
    };
}

/** The status filter lives in MainTab, so the harness owns it here too. */
function renderRoster(
    workers: StaffMember[],
    showTint = true,
    liveAttendance: LiveAttendanceRow[] = [],
) {
    function Harness() {
        const [statusFilter, setStatusFilter] = useState<RosterStatusFilter>('all');
        return (
            <RosterPanel
                workers={workers}
                liveAttendance={liveAttendance}
                onSelectWorker={vi.fn()}
                attDate="2026-08-21"
                viewerCode={null}
                statusFilter={statusFilter}
                setStatusFilter={setStatusFilter}
                showDrafts
                setShowDrafts={() => undefined}
                showTint={showTint}
            />
        );
    }
    return render(<Harness />);
}

/** The wash layer inside one card — `aria-hidden`, so no role finds it. */
const washesIn = (card: HTMLElement) => card.querySelectorAll('span[aria-hidden="true"].absolute');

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

/**
 * «Персонал та явка» gets the same «Оформлення» filter as the HR calendar.
 *
 * Two screens, one question: the owner, 27.08.2026, asked for the filter on
 * both, because whichever one somebody happens to have open is the one they
 * will look for it on.
 *
 * The control appears only when the column has been filled in for somebody.
 * The whole roster starts NULL — nothing is backfilled, because the database
 * holds no evidence of how anybody is employed — and a filter whose every
 * choice empties the screen is worse than no filter.
 */
describe('RosterPanel filters by how somebody is employed', () => {
    it('stays out of the way until the office has said so about somebody', () => {
        renderRoster(Array.from({ length: 3 }, (_, i) => makeWorker(i + 1)));

        expect(screen.queryByLabelText('Оформлення')).not.toBeInTheDocument();
    });

    it('narrows to one kind and counts what it left', async () => {
        const user = userEvent.setup();
        renderRoster([
            makeWorker(1, { employment_kind: 'official' }),
            makeWorker(2, { employment_kind: 'unofficial' }),
            makeWorker(3),
        ]);

        await user.selectOptions(screen.getByLabelText('Оформлення'), 'official');

        expect(cards()).toHaveLength(1);
        expect(screen.getByText('Показано 1 з 3')).toBeInTheDocument();
    });

    it('offers «Стажер» as a third kind and narrows to it', async () => {
        // D2: the paper status, beside the two the filter was built for. It
        // has to be a choice here as well — a tint on the card that no filter
        // can single out is a colour, not a state.
        const user = userEvent.setup();
        renderRoster([
            makeWorker(1, { employment_kind: 'official' }),
            makeWorker(2, { employment_kind: 'trainee' }),
            makeWorker(3, { employment_kind: 'unofficial' }),
        ]);

        await user.selectOptions(screen.getByLabelText('Оформлення'), 'trainee');

        expect(cards()).toHaveLength(1);
        expect(cards()[0]).toHaveTextContent('Працівник 002');
    });

    it('is one of the filters «Показати всіх» undoes', async () => {
        // The reset button is the only way out of a narrowed roster, and a
        // filter it does not clear is a screen that stays empty for reasons
        // nobody can see.
        const user = userEvent.setup();
        renderRoster([
            makeWorker(1, { employment_kind: 'official' }),
            makeWorker(2, { employment_kind: 'unofficial' }),
        ]);

        await user.selectOptions(screen.getByLabelText('Оформлення'), 'official');
        await user.click(screen.getByRole('button', { name: 'Показати всіх' }));

        expect(cards()).toHaveLength(2);
        expect(screen.getByLabelText('Оформлення')).toHaveValue('');
    });
});

/**
 * «Підсвічувати оформлення» — batch «Д7». The owner asked on 29.08.2026 for the
 * green-and-red wash to be somebody's own choice rather than everybody's, and
 * the setting reaches this panel as a prop from the account's own settings.
 */
describe('RosterPanel washes the cards only if the viewer asked for it', () => {
    it('paints the wash behind a card when the setting is on', () => {
        renderRoster([makeWorker(1, { employment_kind: 'official' })]);

        expect(washesIn(cards()[0]!)).toHaveLength(1);
    });

    it('paints nothing when the viewer has turned it off', () => {
        renderRoster([makeWorker(1, { employment_kind: 'official' })], false);

        expect(washesIn(cards()[0]!)).toHaveLength(0);
    });

    it('keeps the «Оформлення» filter offered with the wash turned off', () => {
        // The colours and the question are two different things: somebody who
        // stopped wanting the board painted still has to be able to ask who is
        // unofficial.
        renderRoster(
            [
                makeWorker(1, { employment_kind: 'official' }),
                makeWorker(2, { employment_kind: 'unofficial' }),
            ],
            false,
        );

        expect(screen.getByLabelText('Оформлення')).toBeInTheDocument();
    });

    it('leaves the stealth cards unwashed too', () => {
        // Two card layouts, one setting. The stealth card below the divider is
        // a separate block of markup and has drifted from the ordinary one
        // before.
        renderRoster([makeWorker(1, { is_hidden: true, employment_kind: 'unofficial' })], false);

        expect(washesIn(cards()[0]!)).toHaveLength(0);
    });
});

/**
 * «Карточки людей очень большие, много пустого пространства» — the owner,
 * 29.08.2026, looking at a roster of fifty. Batch «Д10».
 *
 * The tightening itself is padding and gaps, which no test can hold honestly.
 * What is worth pinning is the one line that was structural: every card in the
 * plant reserved a row for «Відмітив: …» whether or not anybody had marked
 * that person, kept invisible so the footers of a row lined up. `mt-auto` on
 * the footer already lines them up, so the reservation was pure height — and
 * on a morning roster nobody has touched yet, that is a blank line on all
 * fifty cards.
 */
describe('RosterPanel spends a line on who marked somebody only when one did', () => {
    const markedBy = (workerId: number, foreman: string): LiveAttendanceRow => ({
        worker_id: workerId,
        worker_name: `Працівник ${String(workerId).padStart(3, '0')}`,
        specialization: 'solderer',
        has_conflict: false,
        marks: [
            {
                att_id: 1,
                foreman,
                is_present: true,
                hours: 9,
                minutes: 0,
                live_hours: 9,
                live_minutes: 0,
                marked_at: '2026-08-21T09:14:23+03:00',
            },
        ],
    });

    it('names the foreman who marked the day', () => {
        renderRoster([makeWorker(1)], true, [markedBy(1, 'Бражник Станіслав')]);

        expect(screen.getByText(/Відмітив:/)).toBeInTheDocument();
        expect(screen.getByText('Бражник С.')).toBeInTheDocument();
    });

    it('draws no such line at all for somebody nobody has marked', () => {
        // Not «Відмітив: Ніхто» hidden behind `invisible` — absent. A card that
        // reserves height for a sentence it will not say is the empty space the
        // owner was pointing at.
        renderRoster([makeWorker(1)]);

        expect(screen.queryByText(/Відмітив:/)).not.toBeInTheDocument();
        expect(screen.queryByText('Ніхто')).not.toBeInTheDocument();
    });
});
