import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import { staffApi } from '@/api/staff.api';
import type { WorkerInfo } from '@/types';
import PrintPanel from './PrintPanel';

/**
 * «К-N8» (owner, 11.09.2026, question 13 (a)): the senior's print picker is a
 * list of faces, names and numbers, searchable by either of the last two, and
 * it chooses whom to print for without offering to change anybody's post.
 */

// What the roster query answers: `workers` undefined is "no answer yet".
const roster = vi.hoisted(() => ({
    workers: [] as WorkerInfo[] | undefined,
    error: null as Error | null,
    refetch: vi.fn(),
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
    useWorkersQuery: () => ({
        data: roster.workers,
        error: roster.error,
        refetch: roster.refetch,
    }),
}));

const welder = (overrides: Partial<WorkerInfo> & Pick<WorkerInfo, 'id'>): WorkerInfo => ({
    unique_code: '',
    full_name: '',
    system_role: 'post_12',
    specialization: 'welder',
    is_hidden: false,
    spec_order: 3,
    photo_version: null,
    ...overrides,
});

// A senior welder's roster, in the order the server happens to send it — not
// the order the list must draw.
const ROSTER: WorkerInfo[] = [
    welder({ id: 5, unique_code: '014', full_name: 'Петренко Іван', photo_version: 3 }),
    welder({ id: 7, unique_code: '031', full_name: 'Шевчук Андрій' }),
    welder({ id: 6, unique_code: '027', full_name: 'Іваненко Олена' }),
    welder({ id: 8, unique_code: '040', full_name: 'Коваль Марія', is_hidden: true }),
    // Management, which a senior may print for: a lower post rank than the
    // welders and a name that sorts after all of them, so only
    // `compareWorkers` puts this row first.
    welder({
        id: 9,
        unique_code: '052',
        full_name: 'Ярошенко Богдан',
        specialization: 'shift_supervisor',
        system_role: 'shift_lead',
        spec_order: 1,
    }),
];

const SENIOR = ['print_labels', 'print_for_others'];

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<PrintPanel foremanCode="090" permissions={SENIOR} />, { wrapper });
}

const searchBox = () =>
    screen.getByLabelText('Пошук працівника за прізвищем або табельним номером');
const cards = () => within(screen.getByRole('list', { name: 'Працівник' })).getAllByRole('button');
const card = (name: RegExp) => screen.getByRole('button', { name });

// jsdom has no object URLs, and picking somebody draws their sticker.
beforeAll(() => {
    URL.createObjectURL = vi.fn(() => 'blob:label');
    URL.revokeObjectURL = vi.fn();
});

beforeEach(() => {
    vi.clearAllMocks();
    roster.workers = ROSTER;
    roster.error = null;
    vi.mocked(staffApi.getPrintableBatteries).mockResolvedValue([]);
    vi.mocked(staffApi.previewLabel).mockResolvedValue(new Blob(['png'], { type: 'image/png' }));
    vi.mocked(staffApi.printWorkerLabels).mockResolvedValue({
        status: 'success',
        message: 'Відправлено на принтер',
    });
});

describe('the worker list in the print panel', () => {
    it('draws a face, the full name and the number for everybody on the roster', () => {
        renderPanel();

        // compareWorkers: the post's rank first, so the shift supervisor
        // leads although «Я» is the last letter; then the surname with the
        // 'uk' locale, «І» before «П» before «Ш». Not the order the roster
        // arrived in, and not the name-only sort the dropdown used. The
        // hidden person is not a row.
        expect(cards().map((c) => within(c).getByText(/№/).textContent)).toEqual([
            '№ 052',
            '№ 027',
            '№ 014',
            '№ 031',
        ]);
        expect(screen.queryByRole('button', { name: /Коваль/ })).not.toBeInTheDocument();

        // The photograph where there is one, initials where there is not.
        expect(card(/Петренко Іван/).querySelector('img')).toHaveAttribute(
            'src',
            '/api/v1/workers/5/photo?size=thumb&v=3',
        );
        expect(card(/Іваненко Олена/).querySelector('img')).toBeNull();
        expect(within(card(/Іваненко Олена/)).getByText('ІО')).toBeInTheDocument();
    });

    it('narrows by the name, whatever the case', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.type(searchBox(), 'петр');

        expect(cards()).toHaveLength(1);
        expect(cards()[0]).toHaveAccessibleName(/Петренко Іван/);
    });

    it('narrows by the number, typed bare or as it is printed', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.type(searchBox(), '027');
        expect(cards()).toHaveLength(1);
        expect(cards()[0]).toHaveAccessibleName(/Іваненко Олена/);

        await user.clear(searchBox());
        await user.type(searchBox(), '№ 031');
        expect(cards()).toHaveLength(1);
        expect(cards()[0]).toHaveAccessibleName(/Шевчук Андрій/);
    });

    it('says what to try when nothing matches', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.type(searchBox(), '999');

        expect(screen.queryByRole('list', { name: 'Працівник' })).not.toBeInTheDocument();
        expect(
            screen.getByText('Нікого не знайдено. Спробуйте частину прізвища або табельний номер.'),
        ).toBeInTheDocument();
    });

    it('says who adds people when the roster is empty', () => {
        roster.workers = [];
        renderPanel();

        expect(
            screen.getByText(
                'У списку ще нікого немає. Працівників додає бригадир або відділ кадрів.',
            ),
        ).toBeInTheDocument();
    });

    it('says the load failed, in the server’s words, and asks again on a tap', async () => {
        const user = userEvent.setup();
        roster.workers = undefined;
        roster.error = new Error('Недостатньо прав');
        renderPanel();

        expect(
            screen.getByText('Список працівників не завантажився: Недостатньо прав'),
        ).toBeInTheDocument();
        // Not «nobody has been added»: the people are there, the request failed.
        expect(screen.queryByText(/У списку ще нікого немає/)).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Спробувати ще раз' }));

        expect(roster.refetch).toHaveBeenCalledTimes(1);
        // The retry sits inside the print form and must not submit it.
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(staffApi.printWorkerLabels).not.toHaveBeenCalled();
    });

    it('does not call the roster empty before it has arrived', () => {
        roster.workers = undefined;
        renderPanel();

        expect(screen.queryByText(/У списку ще нікого немає/)).not.toBeInTheDocument();
        expect(screen.queryByRole('list', { name: 'Працівник' })).not.toBeInTheDocument();
    });
});

describe('picking a card', () => {
    it('prints for the person on it', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(card(/Шевчук Андрій/));
        expect(card(/Шевчук Андрій/)).toHaveAttribute('aria-pressed', 'true');
        expect(card(/Петренко Іван/)).toHaveAttribute('aria-pressed', 'false');

        await user.click(screen.getByRole('button', { name: 'Друкувати етикетки' }));

        await waitFor(() => expect(staffApi.printWorkerLabels).toHaveBeenCalledTimes(1));
        expect(staffApi.printWorkerLabels).toHaveBeenCalledWith('031', 'solderer', 1, 1);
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

    it('is reachable from the keyboard', async () => {
        const user = userEvent.setup();
        renderPanel();

        searchBox().focus();
        await user.tab();
        expect(card(/Ярошенко Богдан/)).toHaveFocus();
        await user.keyboard('{Enter}');
        expect(card(/Ярошенко Богдан/)).toHaveAttribute('aria-pressed', 'true');
    });

    it('keeps naming the person picked when a search hides his card', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(card(/Шевчук Андрій/));
        await user.type(searchBox(), '027');

        // His card is filtered out, and the print button still prints for him,
        // so the panel says who that is.
        expect(screen.queryByRole('button', { name: /Шевчук Андрій/ })).not.toBeInTheDocument();
        expect(screen.getByText(/Обрано:/)).toHaveTextContent('Обрано: Шевчук Андрій, № 031');

        await user.click(screen.getByRole('button', { name: 'Друкувати етикетки' }));

        await waitFor(() => expect(staffApi.printWorkerLabels).toHaveBeenCalledTimes(1));
        expect(staffApi.printWorkerLabels).toHaveBeenCalledWith('031', 'solderer', 1, 1);
    });
});

describe('what the senior is not offered here', () => {
    // The four visible rows, in the order `compareWorkers` draws them.
    const ROWS: [string, string][] = [
        ['Ярошенко Богдан', '052'],
        ['Іваненко Олена', '027'],
        ['Петренко Іван', '014'],
        ['Шевчук Андрій', '031'],
    ];

    it('gives the picker one button per person and nothing else to press', async () => {
        const user = userEvent.setup();
        renderPanel();

        // Four people, four buttons in the whole picker, each named by the
        // person on it. A pencil on a row, a control beside the picked line or
        // a row turned into a link to the dossier would each break this.
        const picker = screen.getByRole('group', { name: 'Працівник' });
        expect(within(picker).getAllByRole('button')).toHaveLength(ROWS.length);
        const rows = cards();
        ROWS.forEach(([name, code], i) => {
            expect(rows[i]).toHaveAccessibleName(new RegExp(`${name}.*№ ${code}`));
        });

        await user.click(card(/Петренко Іван/));

        // The tap picks, and that is the whole of what it does: no dossier
        // opens and the picker grew no control.
        expect(card(/Петренко Іван/)).toHaveAttribute('aria-pressed', 'true');
        expect(within(picker).getAllByRole('button')).toHaveLength(ROWS.length);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        // The «ПІБ — № код» dropdown is gone and nothing took its place.
        expect(screen.queryByRole('combobox', { name: 'Працівник' })).not.toBeInTheDocument();
    });

    it('says whose job the post is, on the dropdown that reads like it', () => {
        renderPanel();

        // «Роль» offers «Паяльник» and «Зварник» — the post labels letter for
        // letter — so the sentence sits on it, and is read out with it.
        const hint = screen.getByText('Посаду змінює бригадир або відділ кадрів.');
        expect(screen.getByRole('combobox', { name: 'Роль' })).toHaveAttribute(
            'aria-describedby',
            hint.id,
        );
    });
});
