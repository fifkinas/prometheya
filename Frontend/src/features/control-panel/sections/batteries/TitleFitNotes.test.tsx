import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi, type TitleFit } from '@/api/director.api';
import TitleFitNotes from './TitleFitNotes';

vi.mock('@/api/director.api', () => ({
    directorApi: { getBatteryTitleFit: vi.fn() },
}));

/**
 * «НЛ-3b» (P-176 D3): under the article, one line per sticker in the server's
 * words — the roll and the line count, the estimate marked «Приблизно», or
 * the engine's refusal — and a saved card asked with its id, since its rows
 * bound the big sticker's name.
 */

const LONG = 'PRO-3S4P-21700-EVE50PL-01';
const WARN =
    'Приблизно: Назва може не влізти на наклейку 58×40: у режимі «Шрифт принтера» літери різної ширини.';

const ANSWER: TitleFit = {
    chars: LONG.length,
    by_scheme: true,
    problem: null,
    labels: [
        {
            kind: 'battery_spec',
            caption: 'Характеристики',
            lines: 1,
            note: 'Характеристики 58×40: 1 рядок',
            fit: WARN,
            fit_state: 'warn',
        },
        {
            kind: 'battery_small',
            caption: 'Батарея (мала)',
            lines: 1,
            note: 'Батарея (мала) 65×20: 1 рядок',
            fit: '65×20 — в один рядок',
            fit_state: 'one',
        },
        {
            kind: 'box',
            caption: 'Коробка',
            lines: null,
            note: 'Не вміщається',
            fit: 'Артикул не вміщається на наклейку 20×40 навіть у два рядки.',
            fit_state: 'refused',
        },
    ],
};

function draw(batteryId: number | null) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <TitleFitNotes name={LONG} batteryId={batteryId} />
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getBatteryTitleFit).mockResolvedValue(ANSWER);
});

describe('TitleFitNotes — the card line per sticker («НЛ-3b»)', () => {
    it('names each sticker with its line, the estimate marked «Приблизно»', async () => {
        draw(41);

        expect(await screen.findByText(`Характеристики · ${WARN}`)).toBeInTheDocument();
        expect(screen.getByText('Батарея (мала) · 65×20 — в один рядок')).toBeInTheDocument();
        expect(
            screen.getByText(
                'Коробка · Артикул не вміщається на наклейку 20×40 навіть у два рядки.',
            ),
        ).toHaveClass('text-danger');
    });

    it('asks with the saved card, so its rows bound the big sticker', async () => {
        draw(41);
        await waitFor(() =>
            expect(directorApi.getBatteryTitleFit).toHaveBeenCalledWith(
                LONG,
                { break: null, font: null },
                41,
            ),
        );
    });
});
