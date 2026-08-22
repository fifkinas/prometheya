/**
 * The screen the whole plant's output is typed into.
 *
 * `handleAdd` used to empty the field the instant the request left, with no
 * handler on either side of it: a 422, a 500 or a dead network took the number
 * away with it, said nothing, and the foreman moved on believing the work was
 * recorded. These tests pin both halves of the fix — the field is emptied on
 * success ONLY, and a refusal is said out loud with the number still standing
 * in the box, so nobody has to remember what they typed.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useAuthStore } from '@/store/useAuthStore';
import WorkLogsTab from './WorkLogsTab';

/**
 * Only the network is replaced. The real queries, the real mutations, the real
 * confirmation dialog and the real toast all take part, because what is under
 * test IS the wiring between them — a hand-written mutation stub would answer
 * with whatever these tests told it to and prove nothing about the component.
 */
const api = vi.hoisted(() => ({
    getWorkers: vi.fn(),
    getCurrentShift: vi.fn(),
    getActiveBatteries: vi.fn(),
    getDefectOptions: vi.fn(),
    addWorkLog: vi.fn(),
    deleteWorkLog: vi.fn(),
}));

vi.mock('@/api/foreman.api', () => ({ foremanApi: api }));

const SOLDERER = {
    id: 11,
    unique_code: 'W-11',
    full_name: 'Тесленко Іван',
    system_role: 'worker',
    // The post fills «Паяння» in on the tap, and that is how the process gets
    // chosen here: the three process buttons share their names with the three
    // filter tags above them, so picking one by name would be ambiguous.
    specialization: 'solderer',
    spec_order: 1,
};

const BATTERY = { id: '3', name: 'PRO-6S3P-EVE50E', norm: 40 };

const EXISTING_LOG = {
    id: 900,
    worker_id: SOLDERER.id,
    order_id: null,
    battery_name: BATTERY.name,
    task_type: 'Паяння',
    amount: 40,
    time_period: 'MORNING',
    is_defect: false,
    defect_reason: null,
    defect_stage: null,
};

const SHIFT = {
    status: 'success',
    shift_id: 42,
    shift_status: 'draft',
    attendances: [],
    others_comments: [],
    work_logs: [EXISTING_LOG],
};

const AMOUNT_FIELD = 'Кількість виробітку, шт.';

function renderTab() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<WorkLogsTab />, { wrapper });
}

/** Fill the form the way a foreman does: the person, the battery, the number. */
async function fillIn(user: ReturnType<typeof userEvent.setup>, howMany: string) {
    // Anchored: the card's name carries today's figures after the surname,
    // and the history row below names the same person again.
    await user.click(await screen.findByRole('button', { name: /^Тесленко Іван/ }));
    await user.click(screen.getByRole('button', { name: BATTERY.name }));
    await user.type(screen.getByLabelText(AMOUNT_FIELD), howMany);
}

beforeEach(() => {
    vi.clearAllMocks();
    useAuthStore.setState({ workerCode: 'F-1', workerName: 'Бригадир', role: 'foreman' });
    api.getWorkers.mockResolvedValue([SOLDERER]);
    api.getCurrentShift.mockResolvedValue(SHIFT);
    api.getActiveBatteries.mockResolvedValue([BATTERY]);
    api.getDefectOptions.mockResolvedValue({ reasons: [], stages: [] });
    api.addWorkLog.mockResolvedValue({ status: 'success' });
    api.deleteWorkLog.mockResolvedValue({ status: 'success' });
});

describe('output that the server refused is not reported as recorded', () => {
    it('says why, and leaves the number where it was typed', async () => {
        api.addWorkLog.mockRejectedValue(new Error('Зміну вже здано'));
        const user = userEvent.setup();
        renderTab();

        await fillIn(user, '25');
        await user.click(screen.getByRole('button', { name: 'Додати' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Зміну вже здано');
        expect(screen.getByLabelText(AMOUNT_FIELD)).toHaveValue('25');
    });

    it('falls back to plain words when the failure carries none', async () => {
        // A dead network throws a TypeError with a message written for a
        // developer. The foreman is told what did not happen instead.
        api.addWorkLog.mockRejectedValue(new Error(''));
        const user = userEvent.setup();
        renderTab();

        await fillIn(user, '7');
        await user.click(screen.getByRole('button', { name: 'Додати' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Не вдалося записати виробіток');
        expect(screen.getByLabelText(AMOUNT_FIELD)).toHaveValue('7');
    });
});

describe('output that the server took is confirmed and cleared', () => {
    it('names the figure it accepted and empties the field', async () => {
        const user = userEvent.setup();
        renderTab();

        await fillIn(user, '25');
        await user.click(screen.getByRole('button', { name: 'Додати' }));

        expect(await screen.findByRole('status')).toHaveTextContent('Записано: 25 шт');
        await waitFor(() => expect(screen.getByLabelText(AMOUNT_FIELD)).toHaveValue(''));
    });

    it('sends the battery by name and no order at all', async () => {
        const user = userEvent.setup();
        renderTab();

        await fillIn(user, '25');
        await user.click(screen.getByRole('button', { name: 'Додати' }));

        await waitFor(() => expect(api.addWorkLog).toHaveBeenCalledTimes(1));
        expect(api.addWorkLog).toHaveBeenCalledWith({
            shiftId: SHIFT.shift_id,
            workerId: SOLDERER.id,
            // Zero here would be a reference to an order that does not exist.
            orderId: null,
            batteryName: BATTERY.name,
            taskType: 'Паяння',
            amount: 25,
            timePeriod: 'MORNING',
        });
    });
});

describe('a deletion the server refused leaves the entry on screen', () => {
    /** Open today's row and ask for the one entry inside it to be deleted. */
    async function askToDelete(user: ReturnType<typeof userEvent.setup>) {
        await user.click(
            await screen.findByRole('button', { name: /Історія записів: Тесленко Іван/ }),
        );
        const history = screen.getByRole('dialog', { name: SOLDERER.full_name });
        await user.click(within(history).getByRole('button', { name: 'Видалити' }));

        // The question and the entry list are both open, and both carry a
        // «Видалити» button — hence the search inside the dialog that asked.
        const question = await screen.findByRole('dialog', {
            name: 'Видалити цей запис виробітку?',
        });
        await user.click(within(question).getByRole('button', { name: 'Видалити' }));
    }

    it('keeps the list open and says what went wrong', async () => {
        api.deleteWorkLog.mockRejectedValue(new Error('Зміну вже закрито'));
        const user = userEvent.setup();
        renderTab();

        await askToDelete(user);

        expect(await screen.findByRole('alert')).toHaveTextContent('Зміну вже закрито');
        expect(screen.getByRole('dialog', { name: SOLDERER.full_name })).toBeInTheDocument();
    });

    it('closes the list only once the entry is really gone', async () => {
        const user = userEvent.setup();
        renderTab();

        await askToDelete(user);

        expect(await screen.findByRole('status')).toHaveTextContent('Запис видалено');
        await waitFor(() =>
            expect(
                screen.queryByRole('dialog', { name: SOLDERER.full_name }),
            ).not.toBeInTheDocument(),
        );
    });

    it('asks first, and takes «no» for an answer', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(
            await screen.findByRole('button', { name: /Історія записів: Тесленко Іван/ }),
        );
        const history = screen.getByRole('dialog', { name: SOLDERER.full_name });
        await user.click(within(history).getByRole('button', { name: 'Видалити' }));
        const question = await screen.findByRole('dialog', {
            name: 'Видалити цей запис виробітку?',
        });
        await user.click(within(question).getByRole('button', { name: 'Скасувати' }));

        expect(api.deleteWorkLog).not.toHaveBeenCalled();
        expect(screen.getByRole('dialog', { name: SOLDERER.full_name })).toBeInTheDocument();
    });
});
