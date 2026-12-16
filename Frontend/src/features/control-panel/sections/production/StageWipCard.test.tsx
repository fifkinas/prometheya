import type { ReactElement } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { productionApi, type ProductionDashboard } from '@/api/production.api';

import StageWipCard from './StageWipCard';

type WipRow = ProductionDashboard['wip'][number];

const row = (over: Partial<WipRow> = {}): WipRow => ({
    battery_id: 3,
    battery_name: 'ПА-48',
    assembled: 0,
    welded: 0,
    soldered: 0,
    ready: 0,
    defect: 0,
    ...over,
});

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return { ...actual, productionApi: { ...actual.productionApi, getRack: vi.fn() } };
});

function renderWithClient(ui: ReactElement) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

/** One article’s figures, in the order the head names them. */
function figures(article: string): string[] {
    const line = screen.getByRole('rowheader', { name: article }).closest('tr')!;
    const cells = within(line).getAllByRole('cell');
    return cells.map((cell) => cell.textContent ?? '');
}

describe('StageWipCard', () => {
    it('names five stages of work and no state of paper', () => {
        // «Зібрано» came off this card on 19.09.2026, when it counted labels
        // off the roll, and came back with «П-1», when it came to mean a
        // holder the assembly bench scanned. Paper is counted on «Столи»:
        // neither «Надруковано» nor «Викинуто» belongs on a board of racks.
        render(<StageWipCard rows={[row({ assembled: 1 })]} />);

        expect(
            screen.getAllByRole('columnheader').map((head) => head.firstChild?.textContent),
        ).toEqual(['Виріб', 'Зібрано', 'Зварено', 'Спаяно', 'Готово', 'Брак']);
    });

    it('names each rack by what its packs wait for («П-2»)', () => {
        render(<StageWipCard rows={[row({ assembled: 1 })]} />);

        for (const words of ['чекає на зварювання', 'чекає на паяння', 'чекає на ВТК']) {
            expect(screen.getByText(words)).toBeInTheDocument();
        }
    });

    it('says how long the oldest pack has stood, and how many stood past a week', () => {
        const eightDaysAgo = new Date(Date.now() - 8 * 24 * 3600 * 1000).toISOString();
        render(
            <StageWipCard
                rows={[
                    row({
                        welded: 3,
                        ages: {
                            assembled: { oldest_at: null, over_week: 0 },
                            welded: { oldest_at: eightDaysAgo, over_week: 2 },
                            soldered: { oldest_at: null, over_week: 0 },
                        },
                    }),
                ]}
            />,
        );

        const cell = screen.getByRole('button', {
            name: 'Показати вироби: ПА-48, чекає на паяння',
        });
        expect(cell).toHaveTextContent('3');
        expect(cell).toHaveTextContent('найстаріший: 8 дн');
        expect(cell).toHaveTextContent('понад тиждень: 2');
    });

    it('opens the rack’s packs from its count', async () => {
        vi.mocked(productionApi.getRack).mockResolvedValue({
            stage: 'welded',
            battery_id: 3,
            battery_name: 'ПА-48',
            total: 1,
            units: [
                {
                    serial: '0000000018',
                    since: new Date().toISOString(),
                    rework_pass: 1,
                    last_by_name: 'Шевчук Андрій',
                    last_workplace_code: 'w1_4',
                },
            ],
        });
        renderWithClient(<StageWipCard rows={[row({ welded: 1 })]} />);

        await userEvent.click(
            screen.getByRole('button', { name: 'Показати вироби: ПА-48, чекає на паяння' }),
        );

        expect(await screen.findByText('№ 18')).toBeInTheDocument();
        expect(screen.getByText('Шевчук Андрій · w1_4')).toBeInTheDocument();
        expect(productionApi.getRack).toHaveBeenCalledWith('welded', 3);
    });

    it('reads one article’s figures in the order of the line', () => {
        render(
            <StageWipCard
                rows={[row({ assembled: 4, welded: 2, soldered: 1, ready: 5, defect: 3 })]}
            />,
        );

        expect(figures('ПА-48')).toEqual(['4', '2', '1', '5', '3']);
    });

    it('draws a dash where nothing stands, so the racks that hold packs are the ones the eye finds', () => {
        // The dash rule holds for «Брак» too: a red nought on every row of a
        // clean day would be the loudest thing on the board.
        render(<StageWipCard rows={[row({ ready: 5 })]} />);

        expect(figures('ПА-48')).toEqual(['—', '—', '—', '5', '—']);
    });

    it('adds every article into the line «Разом»', () => {
        render(
            <StageWipCard
                rows={[
                    row({ assembled: 4, welded: 2, ready: 1 }),
                    row({ battery_id: 9, battery_name: 'ПА-96', assembled: 3, defect: 2 }),
                ]}
            />,
        );

        // The foot is arithmetic, so a stage empty on every article reads «0»
        // there while its cells read «—».
        expect(figures('Разом')).toEqual(['7', '2', '0', '1', '2']);
    });

    it('says the sections are empty instead of printing five noughts', () => {
        render(<StageWipCard rows={[]} />);

        expect(screen.getByText('На ділянках зараз нічого немає.')).toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
    });

    it('says these figures are not the day on screen', () => {
        // A pack assembled yesterday and welded today sits on the soldering
        // queue either way; without this line a director who picked last
        // Tuesday would read the racks as Tuesday’s.
        render(<StageWipCard rows={[row({ welded: 1 })]} />);

        expect(
            screen.getByText(/Де вироби стоять зараз, незалежно від обраного дня\./),
        ).toBeInTheDocument();
    });

    it('says the shipped packs are not counted (P-221)', () => {
        render(<StageWipCard rows={[row({ welded: 1 })]} />);

        expect(screen.getByText(/Без відвантажених\./)).toBeInTheDocument();
    });
});
