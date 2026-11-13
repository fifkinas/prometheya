/**
 * «Зміна › Брак» («Р-27d» 3d-2): the defect form that left «Виробіток»'s
 * history modal for a tab of its own.
 *
 * The write must be the one the modal made — `addWorkLog` with `isDefect`,
 * onto the worker × battery × process row of the chosen phase — so the
 * reports and the merge read it as before. A refused write keeps its number
 * (invariant 29); today's scrap is listed by person and deleted with the same
 * way back the output has.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import { useAuthStore } from '@/store/useAuthStore';
import DefectsTab from './DefectsTab';

/** Only the network is replaced; the queries, mutations and toasts are real. */
const api = vi.hoisted(() => ({
    getWorkers: vi.fn(),
    getCurrentShift: vi.fn(),
    getActiveBatteries: vi.fn(),
    getDefectOptions: vi.fn(),
    addWorkLog: vi.fn(),
    deleteWorkLog: vi.fn(),
}));

vi.mock('@/api/foreman.api', () => ({ foremanApi: api }));

const WELDER = {
    id: 12,
    unique_code: 'W-12',
    full_name: 'Олійник Дмитро',
    system_role: 'worker',
    specialization: 'welder',
    spec_order: 2,
};
const SOLDERER = {
    id: 11,
    unique_code: 'W-11',
    full_name: 'Ковальчук Олена',
    system_role: 'worker',
    specialization: 'solderer',
    spec_order: 1,
};

const OUTPUT = {
    id: 900,
    worker_id: WELDER.id,
    order_id: null,
    battery_name: 'PRO-6S3P-EVE50E',
    task_type: 'Зварювання',
    amount: 38,
    time_period: 'MORNING',
    is_defect: false,
    defect_reason: null,
    defect_stage: null,
};
const SOLDER_OUTPUT = {
    ...OUTPUT,
    id: 901,
    worker_id: SOLDERER.id,
    task_type: 'Паяння',
    amount: 25,
};
const DEFECT = {
    ...OUTPUT,
    id: 950,
    amount: 2,
    time_period: 'AFTERNOON',
    is_defect: true,
    defect_reason: 'непровар',
    defect_stage: 'Зварювання',
};

function shiftWith(logs: unknown[]) {
    return {
        status: 'success',
        shift_id: 42,
        shift_status: 'draft',
        attendances: [],
        others_comments: [],
        work_logs: logs,
    };
}

const AMOUNT_FIELD = 'Кількість браку, шт.';

function renderTab(onOpenOutput?: () => void) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<DefectsTab {...(onOpenOutput && { onOpenOutput })} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    useAuthStore.setState({ workerCode: 'F-1', workerName: 'Бригадир', role: 'foreman' });
    api.getWorkers.mockResolvedValue([WELDER, SOLDERER]);
    api.getCurrentShift.mockResolvedValue(shiftWith([OUTPUT, SOLDER_OUTPUT, DEFECT]));
    api.getActiveBatteries.mockResolvedValue([]);
    api.getDefectOptions.mockResolvedValue({
        reasons: [{ id: 1, code: 'непровар' }],
        stages: ['Зварювання', 'ВТК'],
    });
    api.addWorkLog.mockResolvedValue({ status: 'success' });
    api.deleteWorkLog.mockResolvedValue({ status: 'success' });
});

const rowGroup = () => screen.getByRole('group', { name: 'Рядок виробітку' });

describe('writing a defect', () => {
    it('lists the phase’s output rows in the order of people: «посада → прізвище»', async () => {
        renderTab();

        await screen.findByText('Ковальчук Олена', { selector: 'span' });
        const rows = within(rowGroup()).getAllByRole('button');
        expect(rows.map((row) => row.textContent)).toEqual([
            expect.stringContaining('Ковальчук Олена'),
            expect.stringContaining('Олійник Дмитро'),
        ]);
    });

    it('writes the same defect row the history modal wrote', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(
            await within(await screen.findByRole('group', { name: 'Рядок виробітку' })).findByRole(
                'button',
                { name: /Олійник Дмитро/ },
            ),
        );
        await user.type(screen.getByLabelText(AMOUNT_FIELD), '3');
        await user.click(screen.getByRole('button', { name: /Деталі/ }));
        await user.selectOptions(screen.getByLabelText('Причина'), 'непровар');
        await user.selectOptions(screen.getByLabelText('Де виявлено'), 'ВТК');
        expect(screen.getByText(/Записуємо брак: Олійник Дмитро/)).toHaveTextContent(
            'Записуємо брак: Олійник Дмитро · PRO-6S3P-EVE50E · Зварювання · Ранок',
        );
        await user.click(screen.getByRole('button', { name: 'Додати брак' }));

        await waitFor(() =>
            expect(api.addWorkLog).toHaveBeenCalledWith({
                shiftId: 42,
                workerId: WELDER.id,
                orderId: null,
                batteryName: OUTPUT.battery_name,
                taskType: 'Зварювання',
                amount: 3,
                timePeriod: 'MORNING',
                isDefect: true,
                defectReason: 'непровар',
                defectStage: 'ВТК',
            }),
        );
        expect(await screen.findByText('Брак зафіксовано: 3 шт')).toBeInTheDocument();
        await waitFor(() => expect(screen.getByLabelText(AMOUNT_FIELD)).toHaveValue(''));
    });

    it('keeps the number and says the server’s words when the write is refused', async () => {
        api.addWorkLog.mockRejectedValue(new Error('Зміну вже здано'));
        const user = userEvent.setup();
        renderTab();

        await user.click(
            await within(await screen.findByRole('group', { name: 'Рядок виробітку' })).findByRole(
                'button',
                { name: /Олійник Дмитро/ },
            ),
        );
        await user.type(screen.getByLabelText(AMOUNT_FIELD), '4');
        await user.click(screen.getByRole('button', { name: 'Додати брак' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Зміну вже здано');
        expect(screen.getByLabelText(AMOUNT_FIELD)).toHaveValue('4');
    });

    it('keeps «Додати брак» off until a row and a number are given', async () => {
        const user = userEvent.setup();
        renderTab();

        await screen.findByRole('group', { name: 'Рядок виробітку' });
        const add = screen.getByRole('button', { name: 'Додати брак' });
        expect(add).toBeDisabled();
        expect(screen.getByText('Оберіть рядок виробітку, щоб записати брак.')).toBeInTheDocument();
        await user.click(within(rowGroup()).getByRole('button', { name: /Ковальчук Олена/ }));
        expect(add).toBeDisabled();
        expect(screen.getByText('Вкажіть кількість браку.')).toBeInTheDocument();
    });

    it('says where to go when the phase has no output yet', async () => {
        const user = userEvent.setup();
        const onOpenOutput = vi.fn();
        renderTab(onOpenOutput);

        await screen.findByRole('group', { name: 'Рядок виробітку' });
        await user.click(screen.getByRole('button', { name: 'Вечір' }));

        expect(screen.getByText('У цій частині дня виробітку ще немає')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Відкрити «Виробіток»' }));
        expect(onOpenOutput).toHaveBeenCalledTimes(1);
    });
});

describe('today’s scrap', () => {
    it('lists every phase’s defects by person, with the day’s total', async () => {
        renderTab();

        expect(await screen.findByText(/непровар · Зварювання/)).toBeInTheDocument();
        expect(screen.getByText(/· День$/)).toBeInTheDocument();
        expect(screen.getAllByText('2 шт').length).toBeGreaterThanOrEqual(2);
    });

    it('says so when nothing was scrapped today', async () => {
        api.getCurrentShift.mockResolvedValue(shiftWith([OUTPUT]));
        renderTab();

        expect(await screen.findByText('Сьогодні брак не записано.')).toBeInTheDocument();
    });

    it('deletes without a question and puts the defect back as it was', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(
            await screen.findByRole('button', { name: 'Видалити брак: Олійник Дмитро, 2 шт' }),
        );
        await waitFor(() => expect(api.deleteWorkLog).toHaveBeenCalledWith(DEFECT.id));
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        await waitFor(() =>
            expect(api.addWorkLog).toHaveBeenCalledWith({
                shiftId: 42,
                workerId: WELDER.id,
                orderId: null,
                batteryName: DEFECT.battery_name,
                taskType: DEFECT.task_type,
                amount: 2,
                timePeriod: 'AFTERNOON',
                isDefect: true,
                defectReason: 'непровар',
                defectStage: 'Зварювання',
            }),
        );
    });
});
