/**
 * The screen the whole plant's output is typed into.
 *
 * `handleAdd` used to empty the field the instant the request left, with no
 * handler on either side of it: a 422, a 500 or a dead network took the number
 * away with it, said nothing, and the foreman moved on believing the work was
 * recorded. These tests pin both halves of the fix — the field is emptied on
 * success ONLY, and a refusal is said out loud with the number still standing
 * in the box, so nobody has to remember what they typed.
 *
 * The deletion block at the bottom covers the other half of the same idea: the
 * entry goes without a question, and the way back is offered afterwards,
 * because a confirm that gets answered by reflex costs a tap every time and
 * protects nobody (C-12).
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import { useAuthStore } from '@/store/useAuthStore';
import WorkLogsTab from './WorkLogsTab';

/**
 * Only the network is replaced. The real queries, the real mutations and the
 * real toast all take part, because what is under test IS the wiring between
 * them — a hand-written mutation stub would answer with whatever these tests
 * told it to and prove nothing about the component.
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
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<WorkLogsTab />, { wrapper });
}

/** Fill the form the way a foreman does: the person, the battery, the number. */
async function fillIn(user: ReturnType<typeof userEvent.setup>, howMany: string) {
    // Anchored on the payroll number the card now leads with: the card also
    // carries today's figures after the surname, and the history row below
    // names the same person again.
    await user.click(await screen.findByRole('button', { name: /^№ W-11/ }));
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

describe('deleting an entry acts first and offers the way back', () => {
    /** Open today's row and ask for the one entry inside it to be deleted. */
    async function askToDelete(user: ReturnType<typeof userEvent.setup>) {
        await user.click(
            await screen.findByRole('button', { name: /Історія записів: Тесленко Іван/ }),
        );
        const history = screen.getByRole('dialog', { name: SOLDERER.full_name });
        await user.click(within(history).getByRole('button', { name: 'Видалити' }));
    }

    it('does not ask a question first', async () => {
        // C-12. The confirm cost a tap on every deletion and protected on
        // none: a foreman clearing up a shift taps «Так» dozens of times and
        // has stopped reading by the fourth. A reflex is not a safeguard.
        const user = userEvent.setup();
        renderTab();

        await askToDelete(user);

        await waitFor(() => expect(api.deleteWorkLog).toHaveBeenCalledWith(EXISTING_LOG.id));
        expect(
            screen.queryByRole('dialog', { name: 'Видалити цей запис виробітку?' }),
        ).not.toBeInTheDocument();
    });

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

        expect(await screen.findByText('Запис видалено')).toBeInTheDocument();
        await waitFor(() =>
            expect(
                screen.queryByRole('dialog', { name: SOLDERER.full_name }),
            ).not.toBeInTheDocument(),
        );
    });

    it('puts the entry back exactly as it was when the way back is taken', async () => {
        // Re-added rather than resurrected: the server has no un-delete, so
        // the row returns with a new id. Nothing downstream cares, because the
        // history groups by worker, battery and task and so does the merge in
        // core/output.py. What must survive is every value on the row.
        const user = userEvent.setup();
        renderTab();

        await askToDelete(user);
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        await waitFor(() => expect(api.addWorkLog).toHaveBeenCalledTimes(1));
        expect(api.addWorkLog).toHaveBeenCalledWith({
            shiftId: SHIFT.shift_id,
            workerId: EXISTING_LOG.worker_id,
            orderId: null,
            batteryName: EXISTING_LOG.battery_name,
            taskType: EXISTING_LOG.task_type,
            amount: EXISTING_LOG.amount,
            timePeriod: EXISTING_LOG.time_period,
            isDefect: false,
            defectReason: null,
            defectStage: null,
        });
    });

    it('says so when the way back does not work', async () => {
        // The one failure the foreman has to hear about: he has pressed
        // «Скасувати» and believes the row is back.
        api.addWorkLog.mockRejectedValue(new Error('Зміну вже здано'));
        const user = userEvent.setup();
        renderTab();

        await askToDelete(user);
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Зміну вже здано');
    });
});

/**
 * «Л-3»: the row is said back before it is written.
 *
 * The worker's card is four controls above «Додати» and off the top of a
 * phone by the time the quantity is typed, and half the shop shares a
 * surname. What used to answer a half-filled card was «Заповніть усі поля»,
 * after the tap, naming no field.
 */
describe('WorkLogsTab says back what it is about to write', () => {
    it('names what is still missing, one reason at a time', async () => {
        const user = userEvent.setup();
        renderTab();

        expect(
            await screen.findByText('Оберіть працівника, щоб записати виробіток.'),
        ).toBeInTheDocument();

        await user.click(await screen.findByRole('button', { name: /^№ W-11/ }));
        // The post fills the process in on the tap, so the battery is next.
        expect(screen.getByText('Оберіть батарею, щоб записати виробіток.')).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: BATTERY.name }));
        expect(screen.getByText('Вкажіть кількість, щоб записати виробіток.')).toBeInTheDocument();
    });

    it('names the person, the battery and the process once all three are picked', async () => {
        const user = userEvent.setup();
        renderTab();
        await fillIn(user, '12');

        const line = screen.getByText(/^Записуємо:/);
        expect(line).toHaveTextContent('Тесленко Іван');
        expect(line).toHaveTextContent(BATTERY.name);
        expect(line).toHaveTextContent('Паяння');
        // Read out when it changes, because the person it names is the thing
        // that can be wrong.
        expect(line).toHaveAttribute('aria-live', 'polite');
        // The quantity is beside it and NOT inside the live region: every
        // digit would otherwise be announced.
        expect(line).not.toHaveTextContent('12 шт');
        expect(screen.getByText('12 шт')).toBeInTheDocument();
    });

    it('keeps «Додати» off until the sentence stops asking for something', async () => {
        const user = userEvent.setup();
        renderTab();

        expect(await screen.findByRole('button', { name: 'Додати' })).toBeDisabled();
        await fillIn(user, '12');
        expect(screen.getByRole('button', { name: 'Додати' })).toBeEnabled();
    });
});
