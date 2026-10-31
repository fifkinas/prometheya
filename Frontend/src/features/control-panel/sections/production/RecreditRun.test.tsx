import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type CreditablePerson,
    type RecreditRunResult,
    type UnattributedDay,
} from '@/api/production.api';

import PeopleBoard from './PeopleBoard';
import { person } from './productionFixtures';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getUnattributed: vi.fn(),
            getCreditable: vi.fn(),
            recreditRun: vi.fn(),
        },
    };
});

const DAY = '2026-10-28';

// The owner's case: thirteen welds at w1_0 from 08:51 to 09:56, Kyiv time.
const RUNS: UnattributedDay = {
    date: DAY,
    total: 13,
    without_table: 0,
    gap_minutes: 30,
    tables: [
        {
            workplace_id: 4,
            workplace_code: 'w1_0',
            workplace_label: 'w1_0',
            count: 13,
            runs: [
                {
                    start: '2026-10-28T06:51:00Z',
                    end: '2026-10-28T07:56:00Z',
                    count: 13,
                    stages: { welded: 13 },
                    event_ids: [101, 102, 103],
                },
            ],
        },
    ],
};

// The server's house order («посада → прізвище»), deliberately not alphabetical.
const PEOPLE: CreditablePerson[] = [
    { worker_id: 5, full_name: 'Петренко Олег', post_label: 'Зварник', production_role: 'welding' },
    {
        worker_id: 6,
        full_name: 'Авраменко Іван',
        post_label: 'Зварник',
        production_role: 'welding',
    },
];

function verdicts(preview: boolean): RecreditRunResult {
    return {
        preview,
        workplace_id: 4,
        workplace_label: 'w1_0',
        to_worker_name: 'Петренко Олег',
        credited: 1,
        refused: 1,
        rows: [
            {
                event_id: 101,
                serial: '0000000101',
                battery_name: 'ПА-48',
                stage: 'welded',
                scanned_at: '2026-10-28T06:51:00Z',
                refusal: null,
            },
            {
                event_id: 102,
                serial: '0000000102',
                battery_name: 'ПА-48',
                stage: 'welded',
                scanned_at: '2026-10-28T06:58:00Z',
                refusal: 'День уже виплачено — зарахування закрите.',
            },
        ],
    };
}

function renderBoard() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(<PeopleBoard people={[person()]} unattributed={13} day={DAY} canCorrect />, {
        wrapper,
    });
}

async function openDialog() {
    renderBoard();
    await userEvent.click(screen.getByRole('button', { name: /Не зараховано нікому: 13/ }));
    await userEvent.click(await screen.findByRole('button', { name: 'Зарахувати людині…' }));
    return screen.findByRole('dialog');
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getUnattributed).mockResolvedValue(RUNS);
    vi.mocked(productionApi.getCreditable).mockResolvedValue(PEOPLE);
});

describe('«Нічиї скани» — a run credited to one person («КЯ-13»)', () => {
    it('opens the day’s runs by table from the board’s line', async () => {
        renderBoard();

        await userEvent.click(screen.getByRole('button', { name: /Не зараховано нікому: 13/ }));

        const panel = await screen.findByRole('region', { name: 'Нічиї скани' });
        expect(productionApi.getUnattributed).toHaveBeenCalledWith(DAY);
        expect(within(panel).getByText('Стіл «w1_0»')).toBeInTheDocument();
        expect(within(panel).getByText('08:51–09:56')).toBeInTheDocument();
    });

    it('keeps the line plain for a reader who cannot correct', () => {
        render(<PeopleBoard people={[person()]} unattributed={13} day={DAY} />);

        expect(screen.queryByRole('button', { name: /Не зараховано нікому/ })).toBeNull();
        expect(screen.getByText(/Не зараховано нікому: 13/)).toBeInTheDocument();
    });

    it('offers the people in the order the server sends', async () => {
        const dialog = await openDialog();
        const list = await within(dialog).findByRole('list', { name: 'Кому зарахувати' });

        expect(
            within(list)
                .getAllByRole('button')
                .map((b) => b.textContent),
        ).toEqual(['Петренко ОлегЗварник', 'Авраменко ІванЗварник']);
    });

    it('previews every scan’s verdict and writes nothing until «Зарахувати»', async () => {
        vi.mocked(productionApi.recreditRun).mockResolvedValue(verdicts(true));
        const dialog = await openDialog();

        expect(within(dialog).getByRole('button', { name: 'Зарахувати' })).toBeDisabled();
        await userEvent.click(await within(dialog).findByText('Петренко Олег'));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Переглянути' }));

        expect(productionApi.recreditRun).toHaveBeenCalledWith({
            workplace_id: 4,
            start: `${DAY}T08:51:00`,
            end: `${DAY}T09:56:59.999`,
            to_worker_id: 5,
            reason: 'Людина працювала за столом без входу',
            preview: true,
        });
        const list = await within(dialog).findByRole('list', { name: 'Що буде зараховано' });
        expect(within(list).getByText('зарахується')).toBeInTheDocument();
        expect(
            within(list).getByText('День уже виплачено — зарахування закрите.'),
        ).toBeInTheDocument();
        expect(within(dialog).getByRole('button', { name: 'Зарахувати 1' })).toBeEnabled();
    });

    it('shows the commit’s own answer as a list that stays until «Закрити»', async () => {
        vi.mocked(productionApi.recreditRun)
            .mockResolvedValueOnce(verdicts(true))
            .mockResolvedValueOnce(verdicts(false));
        const dialog = await openDialog();
        await userEvent.click(await within(dialog).findByText('Петренко Олег'));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Переглянути' }));
        await userEvent.click(await within(dialog).findByRole('button', { name: 'Зарахувати 1' }));

        const done = await screen.findByRole('list', { name: 'Що зараховано' });
        expect(within(done).getByText('зараховано')).toBeInTheDocument();
        expect(screen.getByText(/Зараховано 1 скан: Петренко Олег/)).toBeInTheDocument();
        expect(screen.getByText(/Не зараховано 1 скан/)).toBeInTheDocument();
        expect(vi.mocked(productionApi.recreditRun).mock.calls[1]?.[0].preview).toBe(false);
    });

    it('says the server’s refusal of the whole call and reports nothing done', async () => {
        const sentence = 'Забагато сканів (201) — звузьте проміжок, за раз не більше 200';
        vi.mocked(productionApi.recreditRun)
            .mockResolvedValueOnce(verdicts(true))
            .mockRejectedValueOnce(new ApiError(422, { detail: sentence }));
        const dialog = await openDialog();
        await userEvent.click(await within(dialog).findByText('Петренко Олег'));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Переглянути' }));
        await userEvent.click(await within(dialog).findByRole('button', { name: 'Зарахувати 1' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(sentence);
        expect(screen.queryByRole('list', { name: 'Що зараховано' })).toBeNull();
        expect(screen.queryByText(/Зараховано 1 скан/)).toBeNull();
    });
});
