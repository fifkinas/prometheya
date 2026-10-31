import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { productionApi, type UnitTimeline } from '@/api/production.api';
import { ToastProvider } from '@/components/ui';

import FindUnitCard from './FindUnitCard';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getUnitTimeline: vi.fn(),
            deleteTestUnit: vi.fn(),
        },
    };
});

const SERIAL = '0000012345';

const TIMELINE: UnitTimeline = {
    unit: {
        serial: SERIAL,
        battery_id: 3,
        battery_name: 'ПА-48',
        current_stage: 'welded',
        rework_pass: 1,
        defect_reason: null,
        defect_stage: null,
        printed_at: '2026-10-20T05:00:00Z',
        printed_by_name: 'Коваль Ірина',
        discarded_at: null,
        discarded_by_name: null,
    },
    erased: null,
    refusals: [
        {
            id: 7,
            at: '2026-10-20T05:40:00Z',
            workplace_code: 'a1_1',
            workplace_label: 'Збірка 1',
            worker_id: 4,
            worker_name: 'Бойко Олег',
            serial: SERIAL,
            scanned_text: null,
            route: 'scan',
            reason: 'duplicate',
            detail: 'Цей виріб уже зібрано.',
            source: 'station',
        },
    ],
    events: [
        {
            stage: 'assembled',
            pass_no: 1,
            worker_name: 'Коваль Ірина',
            workplace_code: 'a1_1',
            scanned_at: '2026-10-20T05:30:00Z',
            source: 'station',
            defect_reason: null,
            defect_stage: null,
            delta_seconds: 1800,
        },
        {
            stage: 'welded',
            pass_no: 1,
            worker_name: 'Шевченко Марія',
            workplace_code: 'w1_1',
            scanned_at: '2026-10-20T06:00:00Z',
            source: 'station',
            defect_reason: null,
            defect_stage: null,
            delta_seconds: 1800,
        },
    ],
};

const TOMBSTONE: UnitTimeline = {
    unit: null,
    erased: {
        serial: SERIAL,
        battery_name: 'ПА-48',
        printed_at: '2026-10-20T05:00:00Z',
        printed_by_name: 'Коваль Ірина',
        discarded_at: '2026-10-25T09:00:00Z',
        discarded_by_name: 'Стас Програміст',
        erased_at: '2026-10-25T09:00:00Z',
        erased_by_name: 'Стас Програміст',
        deleted_whole: true,
    },
    refusals: [],
    events: [],
};

function renderCard(isProgrammer: boolean) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <FindUnitCard isProgrammer={isProgrammer} />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

async function find() {
    await userEvent.type(screen.getByLabelText('Серійний номер'), `${SERIAL}{Enter}`);
    await screen.findByText('ПА-48');
}

describe('«Видалити назавжди (тестовий виріб)»', () => {
    beforeEach(() => {
        vi.mocked(productionApi.getUnitTimeline).mockReset();
        vi.mocked(productionApi.deleteTestUnit).mockReset();
    });

    it('draws the pack’s refused scan between the steps, muted, with table and person', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(TIMELINE);
        renderCard(false);
        await find();

        const items = screen.getAllByRole('listitem').map((li) => li.textContent ?? '');
        const refusal = items.findIndex((t) =>
            t.includes('відмова · Цей виріб уже зібрано. · Збірка 1 · Бойко Олег'),
        );
        expect(refusal).toBeGreaterThan(-1);
        expect(items[refusal - 1]).toContain('Коваль Ірина');
        expect(items[refusal + 1]).toContain('Шевченко Марія');
    });

    it('is not offered to anyone but the programmer', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(TIMELINE);
        renderCard(false);
        await find();

        expect(
            screen.queryByRole('button', { name: 'Видалити назавжди (тестовий виріб)' }),
        ).not.toBeInTheDocument();
    });

    it('names what goes and what stays, and stays shut until the ten digits match', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(TIMELINE);
        renderCard(true);
        await find();

        await userEvent.click(
            screen.getByRole('button', { name: 'Видалити назавжди (тестовий виріб)' }),
        );

        expect(screen.getByText(/2 події сканування/)).toBeInTheDocument();
        expect(screen.getByText(/Залишиться запис, що така етикетка існувала/)).toBeInTheDocument();
        const confirm = screen.getByRole('button', { name: 'Видалити назавжди' });
        expect(confirm).toBeDisabled();

        await userEvent.type(
            screen.getByLabelText('Введіть номер виробу ще раз, усі десять цифр'),
            '0000012346',
        );
        expect(confirm).toBeDisabled();
        expect(
            screen.getByText('Введіть номер виробу ще раз — цифри не збігаються.'),
        ).toBeInTheDocument();
        expect(productionApi.deleteTestUnit).not.toHaveBeenCalled();
    });

    it('says «1 подія», not «1 подію», for a pack scanned once («КЯ-10»)', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue({
            ...TIMELINE,
            events: TIMELINE.events.slice(0, 1),
        });
        renderCard(true);
        await find();

        await userEvent.click(
            screen.getByRole('button', { name: 'Видалити назавжди (тестовий виріб)' }),
        );

        expect(screen.getByText(/1 подія сканування/)).toBeInTheDocument();
        expect(screen.queryByText(/1 подію/)).not.toBeInTheDocument();
    });

    it('names the corrections that go with the scans («КЯ-8b»)', async () => {
        const correction = {
            from_worker_name: 'Коваль Ірина',
            to_worker_name: 'Шевченко Марія',
            reason: 'Зварювала вона',
            corrected_at: '2026-10-20T07:00:00Z',
            corrected_by_name: 'Старший Іван',
        };
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue({
            ...TIMELINE,
            events: TIMELINE.events.map((event, i) =>
                i === 1 ? { ...event, corrections: [correction] } : event,
            ),
        });
        renderCard(true);
        await find();

        await userEvent.click(
            screen.getByRole('button', { name: 'Видалити назавжди (тестовий виріб)' }),
        );

        expect(screen.getByText(/а з ними 1 виправлення зарахування/)).toBeInTheDocument();
    });

    it('names a changed article among what goes with the test pack', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue({
            ...TIMELINE,
            article_changes: [
                {
                    from_battery_name: 'ПА-48',
                    to_battery_name: 'ПА-52',
                    reason: 'Працівник обрав не той виріб',
                    corrected_at: '2026-10-20T06:00:00Z',
                    corrected_by_name: 'Директор Петро',
                },
            ],
        });
        renderCard(true);
        await find();

        await userEvent.click(
            screen.getByRole('button', { name: 'Видалити назавжди (тестовий виріб)' }),
        );

        expect(screen.getByText(/і 1 виправлення артикула/)).toBeInTheDocument();
    });

    it('deletes on the matching digits and the card answers the tombstone', async () => {
        vi.mocked(productionApi.getUnitTimeline)
            .mockResolvedValueOnce(TIMELINE)
            .mockResolvedValue(TOMBSTONE);
        vi.mocked(productionApi.deleteTestUnit).mockResolvedValue({
            serial: SERIAL,
            battery_name: 'ПА-48',
            stage: 'welded',
            events: 2,
            corrections: 0,
            article_changes: 0,
        });
        renderCard(true);
        await find();

        await userEvent.click(
            screen.getByRole('button', { name: 'Видалити назавжди (тестовий виріб)' }),
        );
        await userEvent.type(
            screen.getByLabelText('Введіть номер виробу ще раз, усі десять цифр'),
            SERIAL,
        );
        await userEvent.click(screen.getByRole('button', { name: 'Видалити назавжди' }));

        expect(productionApi.deleteTestUnit).toHaveBeenCalledWith(SERIAL, SERIAL);
        expect(await screen.findByText(/видалено назавжди як тестовий/)).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Видалити назавжди (тестовий виріб)' }),
        ).not.toBeInTheDocument();
    });

    it('says the server’s sentence when the delete is refused and keeps the pack', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(TIMELINE);
        vi.mocked(productionApi.deleteTestUnit).mockRejectedValue(
            new ApiError(403, { detail: 'Тестовий виріб видаляє назавжди лише програміст' }),
        );
        renderCard(true);
        await find();

        await userEvent.click(
            screen.getByRole('button', { name: 'Видалити назавжди (тестовий виріб)' }),
        );
        await userEvent.type(
            screen.getByLabelText('Введіть номер виробу ще раз, усі десять цифр'),
            SERIAL,
        );
        await userEvent.click(screen.getByRole('button', { name: 'Видалити назавжди' }));

        await waitFor(() =>
            expect(screen.getByRole('alert')).toHaveTextContent(
                'Тестовий виріб видаляє назавжди лише програміст',
            ),
        );
        expect(screen.getByRole('button', { name: 'Видалити назавжди' })).toBeInTheDocument();
    });
});
