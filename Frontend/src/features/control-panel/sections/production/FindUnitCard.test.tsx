import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { productionApi, type UnitTimeline } from '@/api/production.api';

import FindUnitCard from './FindUnitCard';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return { ...actual, productionApi: { ...actual.productionApi, getUnitTimeline: vi.fn() } };
});

const TIMELINE: UnitTimeline = {
    unit: {
        serial: '0000012345',
        battery_id: 3,
        battery_name: 'ПА-48',
        current_stage: 'defect',
        rework_pass: 1,
        defect_reason: 'Погана пайка',
        defect_stage: 'Паяння',
        printed_at: '2026-09-26T05:00:00Z',
        printed_by_name: 'Коваль Ірина',
        discarded_at: null,
        discarded_by_name: null,
    },
    erased: null,
    events: [
        {
            stage: 'assembled',
            pass_no: 1,
            worker_name: 'Коваль Ірина',
            workplace_code: 'a1_1',
            scanned_at: '2026-09-26T05:30:00Z',
            source: 'station',
            defect_reason: null,
            defect_stage: null,
            delta_seconds: 1800,
        },
        {
            stage: 'tested_defect',
            pass_no: 1,
            worker_name: 'Бойко Олег',
            workplace_code: 't1_1',
            scanned_at: '2026-09-26T07:00:00Z',
            source: 'station',
            defect_reason: 'Погана пайка',
            defect_stage: 'Паяння',
            delta_seconds: 5400,
        },
    ],
};

function renderCard() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <FindUnitCard />
        </QueryClientProvider>,
    );
}

describe('FindUnitCard', () => {
    beforeEach(() => {
        vi.mocked(productionApi.getUnitTimeline).mockReset();
    });

    it('finds a typed serial and draws its steps with who, where and how long', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(TIMELINE);
        renderCard();

        await userEvent.type(screen.getByLabelText('Серійний номер'), '00000 12345{Enter}');

        expect(await screen.findByText('ВТК: брак')).toBeInTheDocument();
        expect(productionApi.getUnitTimeline).toHaveBeenCalledWith('0000012345');
        expect(screen.getByText('Бойко Олег')).toBeInTheDocument();
        expect(screen.getByText('+1 год 30 хв')).toBeInTheDocument();
        expect(screen.getByText('Брак: Погана пайка, етап: Паяння')).toBeInTheDocument();
    });

    it('refuses a table sticker before asking the server', async () => {
        renderCard();

        await userEvent.type(
            screen.getByLabelText('Серійний номер'),
            'https://svarog.net.ua/w/s4_8{Enter}',
        );

        expect(screen.getByRole('alert')).toHaveTextContent(
            'Це наклейка столу, а не етикетка виробу.',
        );
        expect(productionApi.getUnitTimeline).not.toHaveBeenCalled();
    });

    it('shows the server’s sentence for a serial nobody printed', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockRejectedValue(
            new ApiError(404, {
                detail: 'Виріб 0000099999 не знайдено — перевірте цифри на етикетці.',
            }),
        );
        renderCard();

        await userEvent.type(screen.getByLabelText('Серійний номер'), '0000099999{Enter}');

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Виріб 0000099999 не знайдено — перевірте цифри на етикетці.',
        );
    });
});
