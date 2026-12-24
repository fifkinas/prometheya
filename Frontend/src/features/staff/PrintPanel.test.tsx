import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { NetworkError, NOT_SENT_OFFLINE } from '@/api/client';
import { ToastProvider } from '@/components/ui';
import { staffApi } from '@/api/staff.api';
import type { WorkerInfo } from '@/types';
import type { PrintFor } from './printTargets';
import PrintPanel from './PrintPanel';

/**
 * What the panel does with a pick. The picker itself moved out in «Л-1» and is
 * covered by `PrintTargetList.test.tsx`; what is left here is the screen around
 * it — the sticker series it prefills, the run it sends, and the two states in
 * which it offers no names at all.
 */

// What the roster query answers, and what it was asked for: `workers`
// undefined is "no answer yet", and `askedFor` is how a request that must not
// happen is proved not to have happened.
const roster = vi.hoisted(() => ({
    workers: [] as WorkerInfo[] | undefined,
    error: null as Error | null,
    refetch: vi.fn(),
    askedFor: [] as (string | null)[],
}));

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getPrintableBatteries: vi.fn(),
        printWorkerLabels: vi.fn(),
        printTraineeLabels: vi.fn(),
        printBatteryLabels: vi.fn(),
        previewLabel: vi.fn(),
    },
}));

vi.mock('@/features/foreman/api/foremanQueries', () => ({
    useWorkersQuery: (code: string | null) => {
        roster.askedFor.push(code);
        return { data: roster.workers, error: roster.error, refetch: roster.refetch };
    },
}));

const welder = (overrides: Partial<WorkerInfo> & Pick<WorkerInfo, 'id'>): WorkerInfo => ({
    unique_code: '',
    full_name: '',
    system_role: 'post_12',
    specialization: 'welder',
    is_hidden: false,
    spec_order: 3,
    photo_version: null,
    print_role: 'welder',
    ...overrides,
});

const ROSTER: WorkerInfo[] = [
    welder({ id: 5, unique_code: '014', full_name: 'Петренко Іван', photo_version: 3 }),
    welder({ id: 7, unique_code: '031', full_name: 'Шевчук Андрій' }),
    welder({
        id: 6,
        unique_code: '027',
        full_name: 'Іваненко Олена',
        specialization: 'connector_solderer',
        print_role: 'solderer',
    }),
    // Management: a post that does neither trade, so it suggests no sticker.
    welder({
        id: 9,
        unique_code: '052',
        full_name: 'Ярошенко Богдан',
        specialization: 'shift_supervisor',
        system_role: 'shift_lead',
        spec_order: 1,
        print_role: null,
    }),
];

const SENIOR = ['print_labels', 'print_for_others'];

function renderPanel(
    permissions: string[] = SENIOR,
    printFor: PrintFor = 'trade',
    self: { name?: string; printRole?: 'solderer' | 'welder' | null } = {},
) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <PrintPanel
            foremanCode="090"
            permissions={permissions}
            printFor={printFor}
            selfName={self.name ?? ''}
            selfPrintRole={self.printRole ?? null}
        />,
        { wrapper },
    );
}

const searchBox = () =>
    screen.getByLabelText('Пошук працівника за прізвищем або табельним номером');
// The selecting button of a row, named by the person AND their number. Since
// «Р-11» a row with a photograph holds a second button — «Фото: {ПІБ}» — so a
// bare name would match two.
const card = (name: RegExp) =>
    screen.getByRole('button', { name: new RegExp(`${name.source}.*№`) });
const roleBox = () => screen.getByRole('combobox', { name: 'Роль' });

// jsdom has no object URLs, and picking somebody draws their sticker.
beforeAll(() => {
    URL.createObjectURL = vi.fn(() => 'blob:label');
    URL.revokeObjectURL = vi.fn();
});

beforeEach(() => {
    vi.clearAllMocks();
    roster.workers = ROSTER;
    roster.error = null;
    roster.askedFor = [];
    vi.mocked(staffApi.getPrintableBatteries).mockResolvedValue([]);
    vi.mocked(staffApi.previewLabel).mockResolvedValue({
        blob: new Blob(['png'], { type: 'image/png' }),
        exact: false,
    });
    vi.mocked(staffApi.printWorkerLabels).mockResolvedValue({
        status: 'success',
        message: 'Відправлено на принтер',
    });
});

describe('printing for the person on the card', () => {
    it('sends the run to the printer for whoever is picked', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(card(/Шевчук Андрій/));
        await user.click(screen.getByRole('button', { name: 'Друкувати етикетки' }));

        await waitFor(() => expect(staffApi.printWorkerLabels).toHaveBeenCalledTimes(1));
        expect(staffApi.printWorkerLabels).toHaveBeenCalledWith('031', 'welder', 1, 1);
    });

    it('a print pressed offline is refused now, and nothing prints on reconnect', async () => {
        vi.mocked(staffApi.printWorkerLabels).mockRejectedValue(new NetworkError(NOT_SENT_OFFLINE));
        const user = userEvent.setup();
        renderPanel();
        await user.click(card(/Шевчук Андрій/));
        onlineManager.setOnline(false);
        try {
            await user.click(screen.getByRole('button', { name: 'Друкувати етикетки' }));

            expect(await screen.findByText(NOT_SENT_OFFLINE)).toBeInTheDocument();
            await act(async () => {
                onlineManager.setOnline(true);
                await Promise.resolve();
            });
            expect(staffApi.printWorkerLabels).toHaveBeenCalledTimes(1);
        } finally {
            onlineManager.setOnline(true);
        }
    });

    it('draws the chosen person’s sticker before anything is printed', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(card(/Іваненко Олена/));

        await waitFor(() => expect(staffApi.previewLabel).toHaveBeenCalled());
        expect(vi.mocked(staffApi.previewLabel).mock.calls.at(-1)?.[0]).toMatchObject({
            workerCode: '027',
        });
        expect(staffApi.printWorkerLabels).not.toHaveBeenCalled();
    });

    it('asks for a person instead of printing when nobody is picked', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(screen.getByRole('button', { name: 'Друкувати етикетки' }));

        expect(screen.getByRole('alert')).toHaveTextContent('Оберіть працівника');
        expect(staffApi.printWorkerLabels).not.toHaveBeenCalled();

        // Picking somebody takes the complaint away.
        await user.click(card(/Петренко Іван/));
        expect(screen.queryByText('Оберіть працівника')).not.toBeInTheDocument();
    });

    it('treats Enter in the search as picking the only match, never as printing', async () => {
        const user = userEvent.setup();
        renderPanel();

        // Somebody is already picked; a search for somebody else followed by
        // Enter must not send the first person's labels to the printer.
        await user.click(card(/Шевчук Андрій/));
        await user.type(searchBox(), '014{Enter}');

        expect(card(/Петренко Іван/)).toHaveAttribute('aria-pressed', 'true');
        expect(staffApi.printWorkerLabels).not.toHaveBeenCalled();
    });
});

/**
 * «Л-1»: the post prefills the sticker series, and never decides it.
 *
 * A person's task differs from their post often enough — a solderer sent to
 * the welding bench for a morning — and a senior cannot change a post himself,
 * so a refusal here would name a cause its reader has no way to repair.
 */
describe('the sticker series the post suggests', () => {
    it('prefills from the picked card and says so', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(card(/Петренко Іван/));

        expect(roleBox()).toHaveValue('welder');
        expect(screen.getByText(/Роль підставлено з посади - «Зварник»\./)).toBeInTheDocument();
    });

    it('re-reads on every pick rather than carrying the last man’s answer', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(card(/Петренко Іван/));
        expect(roleBox()).toHaveValue('welder');

        // A connector solderer is a solderer: the post was split off for the
        // pay tier, not because the sticker changed.
        await user.click(card(/Іваненко Олена/));
        expect(roleBox()).toHaveValue('solderer');
    });

    it('lets the value be changed, because the man may be at another bench', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(card(/Петренко Іван/));
        await user.selectOptions(roleBox(), 'solderer');
        await user.click(screen.getByRole('button', { name: 'Друкувати етикетки' }));

        await waitFor(() => expect(staffApi.printWorkerLabels).toHaveBeenCalledTimes(1));
        expect(staffApi.printWorkerLabels).toHaveBeenCalledWith('014', 'solderer', 1, 1);
    });

    it('says the post is silent rather than starting on a guess', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(card(/Ярошенко Богдан/));

        expect(
            screen.getByText(/Посада не каже, яка це етикетка\. Оберіть роль самі\./),
        ).toBeInTheDocument();
    });

    it('says whose job the post is, on the dropdown that reads like it', () => {
        renderPanel();

        // «Роль» offers «Паяльщик» and «Зварник» — the post labels letter for
        // letter — so the sentence sits on it, and is read out with it.
        const hint = screen.getByText(/Посаду змінює бригадир або відділ кадрів\./);
        expect(roleBox()).toHaveAttribute('aria-describedby', hint.id);
    });
});

/**
 * The tab stays in the strip and offers nothing («Л-1»).
 *
 * `/foreman/workers` is gated on `submit_reports`, which such a bundle may
 * well hold — so the roster would arrive, the panel would offer the plant's
 * names and payroll numbers, and the print route would refuse every one of
 * them. The refusal is said here instead, before the request.
 */
describe('when this session prints for nobody but itself', () => {
    it('names the missing right and asks for nothing', () => {
        renderPanel(['print_labels'], 'nobody');

        expect(
            screen.getByText(/у вас немає права «Друкує етикетки за інших»/),
        ).toBeInTheDocument();
        expect(screen.queryByRole('group', { name: 'Працівник' })).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Друкувати етикетки' }),
        ).not.toBeInTheDocument();
    });

    it('names the missing trade when the right is held', () => {
        renderPanel(SENIOR, 'nobody');

        expect(
            screen.getByText(/Ділянку задає група на картці посади \(Огляд → Посади\)/),
        ).toBeInTheDocument();
    });

    it('no longer sends the holder to the phone for his own labels («Ч-4»)', () => {
        renderPanel(SENIOR, 'nobody', { name: 'Старший Степан' });

        expect(screen.queryByText(/Етикетку собі друкують у кабінеті/)).not.toBeInTheDocument();
    });

    it('never asks the roster route for names it could not use', () => {
        renderPanel(SENIOR, 'nobody');

        expect(roster.askedFor.length).toBeGreaterThan(0);
        expect(roster.askedFor.every((code) => code === null)).toBe(true);
    });

    it('keeps the tab in the strip, because the screen is named after it', () => {
        renderPanel(SENIOR, 'nobody');

        expect(screen.getByRole('tab', { name: 'Працівники' })).toBeInTheDocument();
        expect(screen.getByText('Етикетки працівника')).toBeInTheDocument();
    });
});

/**
 * «Ч-4» (owner, 15.10.2026): the holder's own row never depends on the
 * switch «Може відмічати себе». The roster is the attendance list and drops him unless that
 * switch is on, so the row is built from the session and comes first.
 */
describe('the holder’s own row', () => {
    const SELF = { name: 'Старший Степан', printRole: 'solderer' as const };
    const selfRow = () => screen.getByRole('button', { name: /Я - Старший Степан.*№ 090/ });

    it('comes first, above the roster', () => {
        renderPanel(SENIOR, 'trade', SELF);

        const rows = screen
            .getAllByRole('button')
            .filter((b) => b.hasAttribute('aria-pressed'))
            .map((b) => b.textContent ?? '');
        expect(rows[0]).toMatch(/^Я - Старший Степан/);
        expect(rows.slice(1).some((t) => t.includes('Петренко Іван'))).toBe(true);
    });

    it('is the only row when this session prints for nobody else, and asks for no roster', () => {
        renderPanel(SENIOR, 'nobody', SELF);

        expect(selfRow()).toHaveAttribute('aria-pressed', 'true');
        expect(screen.queryByText('Петренко Іван')).not.toBeInTheDocument();
        expect(
            screen.queryByLabelText('Пошук працівника за прізвищем або табельним номером'),
        ).not.toBeInTheDocument();
        expect(roster.askedFor.every((code) => code === null)).toBe(true);
        // Why nobody else is listed stays said, under the one row that is.
        expect(
            screen.getByText(/Ділянку задає група на картці посади \(Огляд → Посади\)/),
        ).toBeInTheDocument();
    });

    it('is there while the switch keeps him out of the roster', () => {
        // `marks_own_hours = false` / `can_mark_self = false`: the roster the
        // server sends carries everybody but him.
        roster.workers = ROSTER.filter((w) => w.unique_code !== '090');
        renderPanel(SENIOR, 'trade', SELF);

        expect(selfRow()).toBeInTheDocument();
    });

    it('is not offered twice when the switch put him in the roster too', () => {
        roster.workers = [
            ...ROSTER,
            welder({ id: 90, unique_code: '090', full_name: 'Старший Степан' }),
        ];
        renderPanel(SENIOR, 'trade', SELF);

        expect(screen.getAllByText(/Старший Степан/)).toHaveLength(1);
    });

    it('sends his own number and prefills «Роль» from his own post', async () => {
        const user = userEvent.setup();
        renderPanel(SENIOR, 'trade', { name: 'Старший Степан', printRole: 'welder' });

        await user.click(selfRow());
        expect(roleBox()).toHaveValue('welder');
        expect(screen.getByText(/Роль підставлено з посади - «Зварник»\./)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Друкувати етикетки' }));

        await waitFor(() => expect(staffApi.printWorkerLabels).toHaveBeenCalledTimes(1));
        expect(staffApi.printWorkerLabels).toHaveBeenCalledWith('090', 'welder', 1, 1);
    });

    it('prints for himself with no reach at all', async () => {
        const user = userEvent.setup();
        renderPanel(['print_labels'], 'nobody', SELF);

        await user.click(screen.getByRole('button', { name: 'Друкувати етикетки' }));

        await waitFor(() => expect(staffApi.printWorkerLabels).toHaveBeenCalledTimes(1));
        expect(staffApi.printWorkerLabels).toHaveBeenCalledWith('090', 'solderer', 1, 1);
    });
});
