import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import ModelsPanel from './ModelsPanel';
import type { BatteryCell, BatteryConfig } from '@/api/director.api';

// The editor is a screen of its own with its own test file; what this file is
// about is the list in front of it — and the address that swaps the list for
// «Налаштування моделі».
vi.mock('@/features/control-panel/sections/batteries/BatteryCardModal', () => ({
    default: (props: { card: { id: number } | null; onOpenTuning?: (cardId: number) => void }) => (
        <div>
            card-modal-stub {props.card?.id}
            <button type="button" onClick={() => props.onOpenTuning?.(props.card?.id ?? 0)}>
                tune-from-card
            </button>
        </div>
    ),
}));

vi.mock('@/features/catalog-media/ModelTuningScreen', () => ({
    default: (props: { batteryId: number; name: string; onBack: () => void }) => (
        <div>
            tuning-stub {props.batteryId} {props.name}
            <button type="button" onClick={props.onBack}>
                back-from-tuning
            </button>
        </div>
    ),
}));

function battery(id: number, name: string, over: Partial<BatteryConfig> = {}): BatteryConfig {
    return {
        id,
        name,
        norm: 1,
        norm_weld: null,
        weight: null,
        weight_gross: null,
        weight_box: null,
        weight_unit: null,
        is_active: true,
        units_per_box: null,
        cells_series: null,
        cells_parallel: null,
        form_factor: null,
        cell_code: null,
        revision: null,
        display_name: null,
        modification: null,
        options: null,
        geometry: null,
        cell_layout: null,
        video_url: null,
        wire_length_mm: null,
        balancer_length_mm: null,
        weld_strip: null,
        label_lines: [],
        ...over,
    };
}

function cell(id: number, code: string, manufacturer: string): BatteryCell {
    return {
        id,
        code,
        manufacturer_code: manufacturer.toLowerCase(),
        manufacturer,
        model: code,
        form_factor: '21700',
        chemistry: 'Li-ion',
        capacity_mah: 5000,
        nominal_voltage_mv: 3600,
        max_discharge_ma: 10000,
        datasheet_url: null,
        is_active: true,
    };
}

const CELLS = [cell(1, 'EVE50E', 'EVE'), cell(2, 'EVE50PL', 'EVE'), cell(3, '50S', 'Samsung')];

// Two makers and a hand-named card, deliberately in an order that neither the
// grouping nor the within-group sort would leave alone.
const CATALOGUE = [
    battery(10, 'PRO-3S4P-21700-EVE50PL-01', { cell_code: 'EVE50PL' }),
    battery(11, 'PRO-6S3P-21700-50S-01', { cell_code: '50S' }),
    battery(12, 'Li-ion-3S4P'),
    battery(13, 'PRO-6S3P-21700-EVE50E-01', { cell_code: 'EVE50E' }),
    battery(14, 'PRO-6S3P-21700-EVE50E-02', { cell_code: 'EVE50E' }),
];

function draw(batteries = CATALOGUE, entry = '/panel/production/batteries') {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={[entry]}>
                <ModelsPanel
                    batteries={batteries}
                    isLoading={false}
                    cells={CELLS}
                    canManage
                    canManageRates
                    canViewWarehouse={false}
                    canManageWarehouse={false}
                />
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

/** The order the group headings appear in, top to bottom. */
function makers() {
    return screen
        .getAllByRole('heading', { level: 3 })
        .map((h) => h.textContent?.replace(/\d+$/, '').trim());
}

/**
 * Eighteen cards in one flat grid ordered by article is what the owner was
 * reading with his finger on the screen (20.09.2026, «Р-3»).
 */
describe('ModelsPanel groups the catalogue by the maker of the cell', () => {
    it('puts the biggest maker first and the cardless cards last', () => {
        draw();

        // EVE has three cards, Samsung one, and «Інші» is last whatever it holds.
        expect(makers()).toEqual(['EVE', 'Samsung', 'Інші']);
    });

    it('keeps one cell’s modifications adjacent, newest last', () => {
        draw();

        const eve = screen.getByRole('heading', { level: 3, name: /EVE/ }).parentElement!;
        const names = within(eve)
            .getAllByRole('button')
            .map((b) => b.textContent);

        // EVE50E before EVE50PL by cell code; inside EVE50E, id 13 before 14.
        expect(names[0]).toContain('PRO-6S3P-21700-EVE50E-01');
        expect(names[1]).toContain('PRO-6S3P-21700-EVE50E-02');
        expect(names[2]).toContain('PRO-3S4P-21700-EVE50PL-01');
    });

    it('files a card named by hand under «Інші» rather than inventing a maker', () => {
        draw();

        const others = screen.getByRole('heading', { level: 3, name: /Інші/ }).parentElement!;
        expect(within(others).getByRole('button', { name: /Li-ion-3S4P/ })).toBeInTheDocument();
    });
});

describe('ModelsPanel search', () => {
    it('narrows to the cards that match and says how many of how many', async () => {
        const user = userEvent.setup();
        draw();
        expect(screen.getByText('Усього 5')).toBeInTheDocument();

        await user.type(screen.getByRole('searchbox'), 'eve50e');

        expect(screen.getByText('Знайдено 2 з 5')).toBeInTheDocument();
        expect(makers()).toEqual(['EVE']);
        expect(screen.queryByRole('button', { name: /50S/ })).not.toBeInTheDocument();
    });

    it('matches a card by its cell code and by its hand-typed name', async () => {
        const user = userEvent.setup();
        draw();

        await user.type(screen.getByRole('searchbox'), 'li-ion');

        expect(screen.getByText('Знайдено 1 з 5')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Li-ion-3S4P/ })).toBeInTheDocument();
    });

    it('says nothing was found instead of drawing an empty grid', async () => {
        const user = userEvent.setup();
        draw();

        await user.type(screen.getByRole('searchbox'), 'ніякої');

        expect(screen.getByText('Нічого не знайдено')).toBeInTheDocument();
        expect(screen.getByText(/За запитом «ніякої»/)).toBeInTheDocument();
        // «Нічого не знайдено» is itself an h3, so the grid is proven gone by
        // the cards, not by the headings.
        expect(screen.queryByRole('button', { name: /PRO-/ })).not.toBeInTheDocument();
    });

    it('draws no search field over an empty catalogue', () => {
        draw([]);

        expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
        expect(screen.getByText('Батарей ще немає')).toBeInTheDocument();
    });
});

describe('ModelsPanel colours («Ж-8»)', () => {
    it('draws every card with its colour dot', () => {
        draw([
            battery(11, 'PRO-6S3P-21700-50S-01', {
                cell_code: '50S',
                color: { bg: '#226e36', fg: '#ffffff' },
            }),
            battery(12, 'Li-ion-3S4P'),
        ]);

        const dots = screen.getAllByTestId('battery-dot');
        expect(dots).toHaveLength(2);
        expect(dots.filter((dot) => dot.getAttribute('style') === null)).toHaveLength(1);
        expect(dots.find((dot) => dot.getAttribute('style') !== null)).toHaveStyle({
            backgroundColor: '#226e36',
        });
    });
});

describe('ModelsPanel and «Налаштування моделі» («Р-25g-b»)', () => {
    it('opens the screen cold from the address, and its back opens the card', async () => {
        draw(CATALOGUE, '/panel/production/batteries?model=11');

        expect(await screen.findByText(/tuning-stub 11 PRO-6S3P-21700-50S-01/)).toBeInTheDocument();
        expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'back-from-tuning' }));

        expect(screen.queryByText(/tuning-stub/)).not.toBeInTheDocument();
        expect(screen.getByText(/card-modal-stub 11/)).toBeInTheDocument();
    });

    it('opens the card a link on «Принтери та формати» names («НЛ-3b»)', async () => {
        draw(CATALOGUE, '/panel/catalog/batteries?card=13');

        expect(await screen.findByText(/card-modal-stub 13/)).toBeInTheDocument();
        // The list stays under it: the link opens the card, not a screen.
        expect(screen.getByRole('searchbox')).toBeInTheDocument();
    });

    it('says the card is not found for an unknown id, with a way back to the list', async () => {
        draw(CATALOGUE, '/panel/production/batteries?model=999');

        expect(screen.getByText('Виріб не знайдено')).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'До списку батарей' }));

        expect(screen.getByRole('searchbox')).toBeInTheDocument();
    });

    it('returns from a screen opened on the card to the same card', async () => {
        draw();

        await userEvent.click(screen.getByRole('button', { name: /PRO-6S3P-21700-50S-01/ }));
        await userEvent.click(screen.getByRole('button', { name: 'tune-from-card' }));

        expect(await screen.findByText(/tuning-stub 11/)).toBeInTheDocument();
        expect(screen.queryByText(/card-modal-stub/)).not.toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'back-from-tuning' }));

        expect(await screen.findByText(/card-modal-stub 11/)).toBeInTheDocument();
    });
});
