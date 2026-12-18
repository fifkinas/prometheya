import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi, type MyProduction } from '@/api/authService';
import type { StationKind } from '@/api/production.api';
import LatestScanCard from './LatestScanCard';

vi.mock('@/api/authService', () => ({
    authApi: { getMyProduction: vi.fn() },
}));

vi.mock('@/features/catalog-media/ModelViewer', () => ({
    default: ({ url, stage }: { url: string; stage?: string | null }) => (
        <div data-testid="model-viewer" data-stage={stage ?? ''}>
            {url}
        </div>
    ),
}));

const CARD = {
    id: 5,
    name: 'PRO-6S3P-21700-EVE50E-01',
    display_name: null,
    cell_code: 'EVE50E',
    cells_series: 6,
    cells_parallel: 3,
    media: { photo: null, model3d: 'abc', model3d_thumb: null },
};

function event(serial: string, battery_name: string, stage: 'welded' | 'reprint' = 'welded') {
    return {
        serial,
        battery_name,
        stage,
        workplace_code: '2_1',
        scanned_at: '2026-10-03T08:20:00+03:00',
        defect_reason: null,
        defect_stage: null,
    };
}

function day(over: Partial<MyProduction> = {}): MyProduction {
    return {
        date: '2026-10-03',
        counts: {
            printed: 0,
            assembled: 0,
            welded: 1,
            soldered: 0,
            tested_ok: 0,
            tested_defect: 0,
        },
        printed_by_battery: [],
        labels: {
            printed: 0,
            scanned: 0,
            discarded: 0,
            erased: 0,
            unused: 0,
            unused_serials: [],
        },
        events: [event('0000000041', CARD.name)],
        norm: { percent: null, without_norm: 0, source: 'scans', tasks: [] },
        latest: {
            serial: '0000000041',
            stage: 'welded',
            scanned_at: '2026-10-03T08:20:00+03:00',
            battery: CARD,
        },
        ...over,
    };
}

function renderCard(stage: StationKind | null = null) {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={queryClient}>
            <LatestScanCard stage={stage} />
        </QueryClientProvider>,
    );
}

describe('LatestScanCard — the phone after a scan («У-4»)', () => {
    beforeEach(() => vi.clearAllMocks());

    it('draws the newest scan with its model and the question', async () => {
        vi.mocked(authApi.getMyProduction).mockResolvedValue(day());
        renderCard();

        expect(await screen.findByText('Перевірте: той самий виріб?')).toBeInTheDocument();
        expect(screen.getByText(/^№ 41 - /)).toBeInTheDocument();
        expect(await screen.findByTestId('model-viewer')).toHaveTextContent(
            '/api/v1/catalog/battery/5/model3d?v=abc',
        );
        expect(screen.queryByText(/Інший виріб/)).not.toBeInTheDocument();
    });

    it('opens the model in the stage of the table the person is bound to («Р-25g-c»)', async () => {
        vi.mocked(authApi.getMyProduction).mockResolvedValue(day());
        renderCard('soldering');

        expect(await screen.findByTestId('model-viewer')).toHaveAttribute(
            'data-stage',
            'soldering',
        );
    });

    it('says the serial was assigned on an assembly scan', async () => {
        vi.mocked(authApi.getMyProduction).mockResolvedValue(
            day({
                latest: {
                    serial: '0000000041',
                    stage: 'assembled',
                    scanned_at: '2026-10-03T08:20:00+03:00',
                    battery: CARD,
                },
            }),
        );
        renderCard();

        expect(await screen.findByText('Присвоєно № 41')).toBeInTheDocument();
    });

    it('names the article change against the scan before, reprints skipped', async () => {
        vi.mocked(authApi.getMyProduction).mockResolvedValue(
            day({
                events: [
                    event('0000000041', CARD.name),
                    event('0000000040', 'PRO-6S3P-21700-EVE50E-01', 'reprint'),
                    event('0000000039', 'PRO-8S4P-21700-50S-01'),
                ],
            }),
        );
        renderCard();

        expect(
            await screen.findByText(
                'Інший виріб, ніж попередній: було PRO-8S4P-21700-50S-01, зараз PRO-6S3P-21700-EVE50E-01',
            ),
        ).toBeInTheDocument();
    });

    it('draws nothing before the first scan of the day', async () => {
        vi.mocked(authApi.getMyProduction).mockResolvedValue(day({ events: [], latest: null }));
        const { container } = renderCard();

        await vi.waitFor(() => expect(authApi.getMyProduction).toHaveBeenCalled());
        expect(container).toBeEmptyDOMElement();
    });
});
