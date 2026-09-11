/**
 * The phone at a table's QR (batch «З», «З-5»): what it shows before any button,
 * and what each button sends.
 *
 * The first two cases are the reason the screen exists in this shape. A scan
 * from a pocket must bind nobody, and a person must never be offered to push a
 * colleague off a table without first being shown who that colleague is.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { productionApi } from '@/api/production.api';
import type { BindResult, BoundWorker, PhoneWorkplace, Workplace } from '@/api/production.api';
import { ToastProvider } from '@/components/ui';
import { useWorkerAuth } from '@/features/auth/hooks/useWorkerAuth.ts';
import { useStationChannel } from '@/hooks/useStationChannel';

import WorkplaceBindScreen from './WorkplaceBindScreen';

vi.mock('@/api/production.api', () => ({
    productionApi: { getWorkplaceForPhone: vi.fn(), bind: vi.fn(), release: vi.fn() },
}));

vi.mock('@/features/auth/hooks/useWorkerAuth.ts', () => ({
    useWorkerAuth: vi.fn(),
}));

// jsdom has no server to open /ws against; the channel is the station's
// business and has its own tests.
vi.mock('@/hooks/useStationChannel', () => ({
    useStationChannel: vi.fn(() => false),
}));

vi.mock('@/api/foreman.api', () => ({
    foremanApi: { checkSession: vi.fn() },
}));

vi.mock('@/api/authService', () => ({
    authApi: { identify: vi.fn() },
}));

const TABLE: Workplace = {
    id: 3,
    code: 'W-03',
    station_kind: 'welding',
    label_uk: 'Зварювання 3',
    is_active: true,
    display_order: 3,
};

/** Whoever is signed in on the phone — payroll code 042. */
const ME: BoundWorker = {
    worker_id: 42,
    full_name: 'Тест Людина',
    unique_code: '042',
    post_label: 'Зварник',
    photo_version: null,
    bound_at: '2026-09-11T05:12:00Z',
};

const COLLEAGUE: BoundWorker = {
    worker_id: 77,
    full_name: 'Петренко Олена',
    unique_code: '077',
    post_label: 'Зварниця',
    photo_version: null,
    bound_at: '2026-09-11T05:12:00Z',
};

/** Whoever sits down at the table after the phone last looked. */
const LATECOMER: BoundWorker = {
    worker_id: 88,
    full_name: 'Коваль Андрій',
    unique_code: '088',
    post_label: 'Зварник',
    photo_version: null,
    bound_at: '2026-09-11T05:40:00Z',
};

const BOUND: BindResult = {
    result: 'bound',
    binding: ME,
    workplace: TABLE,
    occupant: null,
    moved_from: null,
};

function answers(over: Partial<PhoneWorkplace> = {}): PhoneWorkplace {
    return { workplace: TABLE, occupant: null, own_binding: null, ...over };
}

function renderScreen(auth: Partial<ReturnType<typeof useWorkerAuth>> = {}) {
    vi.mocked(useWorkerAuth).mockReturnValue({
        status: 'success',
        message: '',
        workerNumber: '042',
        workerName: 'Тест Людина',
        role: 'worker',
        hasQrSession: false,
        isSubmitting: false,
        canRetry: false,
        retryCheck: vi.fn(),
        login: vi.fn(),
        ...auth,
    } as unknown as ReturnType<typeof useWorkerAuth>);

    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <MemoryRouter initialEntries={['/w/W-03']}>
                    <Routes>
                        <Route path="/w/:code" element={<WorkplaceBindScreen />} />
                    </Routes>
                </MemoryRouter>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('WorkplaceBindScreen', () => {
    it('binds nobody on arrival — the free table waits for the button', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(answers());
        vi.mocked(productionApi.bind).mockResolvedValue({
            result: 'bound',
            binding: ME,
            workplace: TABLE,
            occupant: null,
            moved_from: null,
        });

        renderScreen();

        const take = await screen.findByRole('button', { name: 'Зайняти стіл' });
        expect(screen.getByText('Стіл вільний.')).toBeInTheDocument();
        expect(productionApi.getWorkplaceForPhone).toHaveBeenCalledWith('W-03');
        expect(productionApi.bind).not.toHaveBeenCalled();

        fireEvent.click(take);

        // A free table is taken without `displace` at all.
        await waitFor(() => expect(productionApi.bind).toHaveBeenCalledWith('W-03', undefined));
    });

    it('names the occupant before it offers to displace them', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(
            answers({ occupant: COLLEAGUE }),
        );
        vi.mocked(productionApi.bind).mockResolvedValue({
            result: 'bound',
            binding: ME,
            workplace: TABLE,
            occupant: null,
            moved_from: null,
        });

        renderScreen();

        // On the card, with no displacing button anywhere yet.
        expect(await screen.findByText('Петренко Олена')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Пересісти сюди' })).not.toBeInTheDocument();

        // The first tap only opens the dialog: nothing is sent.
        fireEvent.click(screen.getByRole('button', { name: 'Зайняти стіл' }));
        expect(productionApi.bind).not.toHaveBeenCalled();

        const dialog = await screen.findByRole('dialog');
        const name = within(dialog).getByText('Петренко Олена');
        const displace = within(dialog).getByRole('button', { name: 'Пересісти сюди' });
        expect(within(dialog).getByText(/за столом з/)).toBeInTheDocument();
        // The name precedes the offer in reading order.
        expect(
            name.compareDocumentPosition(displace) & Node.DOCUMENT_POSITION_FOLLOWING,
        ).toBeTruthy();

        fireEvent.click(displace);
        // The person shown travels with the request, so the server can refuse
        // to release anybody else.
        await waitFor(() =>
            expect(productionApi.bind).toHaveBeenCalledWith('W-03', true, COLLEAGUE.worker_id),
        );
    });

    it('turns a table taken between the read and the tap into the dialog, not a displacement', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(answers());
        vi.mocked(productionApi.bind).mockResolvedValue({
            result: 'occupied',
            binding: null,
            workplace: TABLE,
            occupant: COLLEAGUE,
            moved_from: null,
        } satisfies BindResult);

        renderScreen();

        fireEvent.click(await screen.findByRole('button', { name: 'Зайняти стіл' }));

        const dialog = await screen.findByRole('dialog');
        expect(within(dialog).getByText('Петренко Олена')).toBeInTheDocument();
        expect(productionApi.bind).toHaveBeenCalledTimes(1);
        expect(productionApi.bind).toHaveBeenCalledWith('W-03', undefined);
    });

    it('says which table a moved binding came from, and keeps saying it', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone)
            .mockResolvedValueOnce(
                answers({ own_binding: { code: 'W-01', label_uk: 'Зварювання 1' } }),
            )
            .mockResolvedValue(answers({ occupant: ME }));
        vi.mocked(productionApi.bind).mockResolvedValue({
            result: 'bound',
            binding: ME,
            workplace: TABLE,
            occupant: null,
            moved_from: { code: 'W-01', label_uk: 'Зварювання 1' },
        });

        renderScreen();

        // Before the tap the screen already says where the person is now.
        expect(await screen.findByText(/Зараз ви за столом Зварювання 1/)).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Зайняти стіл' }));

        expect(await screen.findByText('Вас переміщено зі столу Зварювання 1')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Звільнити стіл' })).toBeInTheDocument();

        // The refetch after the bind lands, and the notice is still there.
        await waitFor(() => expect(productionApi.getWorkplaceForPhone).toHaveBeenCalledTimes(2));
        expect(screen.getByText('Вас переміщено зі столу Зварювання 1')).toBeInTheDocument();
    });

    it('names the factory Wi-Fi when the phone is off the plant network', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockRejectedValue(
            new ApiError(403, {
                detail: 'Заводська мережа не бачить цей телефон. Підключіться до заводського Wi-Fi і відскануйте код ще раз.',
            }),
        );

        renderScreen();

        expect(await screen.findByRole('alert')).toHaveTextContent('заводського Wi-Fi');
        expect(screen.queryByRole('button', { name: 'Зайняти стіл' })).not.toBeInTheDocument();
    });

    it('shows the code of a table the server does not know', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockRejectedValue(
            new ApiError(404, { detail: 'Стіл «W-03» не знайдено. Перевірте QR на столі.' }),
        );

        renderScreen();

        expect(await screen.findByText('Стіл не знайдено')).toBeInTheDocument();
        expect(screen.getByText(/W-03/)).toBeInTheDocument();
    });

    it('still shows the code when the 404 came without the server sentence', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockRejectedValue(new ApiError(404, null));

        renderScreen();

        expect(await screen.findByText('Стіл не знайдено')).toBeInTheDocument();
        expect(screen.getByText('Стіл «W-03» не знайдено. Перевірте QR на столі.')).toBeVisible();
    });

    it('releases one’s own table through /release', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone)
            .mockResolvedValueOnce(answers({ occupant: ME }))
            .mockResolvedValue(answers());
        vi.mocked(productionApi.release).mockResolvedValue({ released: true, workplace: TABLE });

        renderScreen();

        fireEvent.click(await screen.findByRole('button', { name: 'Звільнити стіл' }));

        await waitFor(() => expect(productionApi.release).toHaveBeenCalledTimes(1));
        expect(await screen.findByRole('button', { name: 'Зайняти стіл' })).toBeInTheDocument();
        expect(productionApi.bind).not.toHaveBeenCalled();
    });

    it('says a switched-off table is off and offers no button', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(
            answers({ workplace: { ...TABLE, is_active: false } }),
        );

        renderScreen();

        expect(
            await screen.findByText(
                'Стіл «Зварювання 3» вимкнено. Попросіть керівника зміни увімкнути його.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Зайняти стіл' })).not.toBeInTheDocument();
    });

    it('asks a signed-out phone to sign in, naming the table, and reads nothing yet', () => {
        renderScreen({ status: 'needs_interaction', workerNumber: '', workerName: '' });

        expect(screen.getByText('Увійдіть, щоб зайняти стіл W-03')).toBeInTheDocument();
        expect(screen.getByLabelText('Номер телефону')).toBeInTheDocument();
        expect(productionApi.getWorkplaceForPhone).not.toHaveBeenCalled();
    });

    it('reads the table again before the dialog and names whoever sits there now', async () => {
        // The card was drawn from an older read; a colleague has since taken
        // the table. `displace` would release the latecomer, so the dialog
        // must name the latecomer.
        vi.mocked(productionApi.getWorkplaceForPhone)
            .mockResolvedValueOnce(answers({ occupant: COLLEAGUE }))
            .mockResolvedValue(answers({ occupant: LATECOMER }));
        vi.mocked(productionApi.bind).mockResolvedValue(BOUND);

        renderScreen();

        expect(await screen.findByText('Петренко Олена')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Зайняти стіл' }));

        const dialog = await screen.findByRole('dialog');
        expect(within(dialog).getByText('Коваль Андрій')).toBeInTheDocument();
        expect(within(dialog).queryByText('Петренко Олена')).not.toBeInTheDocument();
        expect(productionApi.getWorkplaceForPhone).toHaveBeenCalledTimes(2);
        expect(productionApi.bind).not.toHaveBeenCalled();

        fireEvent.click(within(dialog).getByRole('button', { name: 'Пересісти сюди' }));
        await waitFor(() =>
            expect(productionApi.bind).toHaveBeenCalledWith('W-03', true, LATECOMER.worker_id),
        );
    });

    it('sends nothing when the person changed between the dialog and the tap', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone)
            .mockResolvedValueOnce(answers({ occupant: COLLEAGUE }))
            .mockResolvedValueOnce(answers({ occupant: COLLEAGUE }))
            .mockResolvedValue(answers({ occupant: LATECOMER }));
        vi.mocked(productionApi.bind).mockResolvedValue(BOUND);

        renderScreen();

        fireEvent.click(await screen.findByRole('button', { name: 'Зайняти стіл' }));
        const dialog = await screen.findByRole('dialog');
        expect(within(dialog).getByText('Петренко Олена')).toBeInTheDocument();

        // The re-read before `displace` finds somebody else: no request, the
        // new name, and a sentence saying the person changed.
        fireEvent.click(within(dialog).getByRole('button', { name: 'Пересісти сюди' }));
        expect(await within(dialog).findByText('Коваль Андрій')).toBeInTheDocument();
        expect(within(dialog).getByRole('alert')).toHaveTextContent(
            "За столом тепер інша людина. Перевірте ім'я, перш ніж пересідати.",
        );
        expect(productionApi.bind).not.toHaveBeenCalled();

        // Now the name on screen is the name at the table: the tap goes out.
        fireEvent.click(within(dialog).getByRole('button', { name: 'Пересісти сюди' }));
        await waitFor(() =>
            expect(productionApi.bind).toHaveBeenCalledWith('W-03', true, LATECOMER.worker_id),
        );
    });

    it('closes the dialog on «Скасувати» and sends nothing', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(
            answers({ occupant: COLLEAGUE }),
        );

        renderScreen();

        fireEvent.click(await screen.findByRole('button', { name: 'Зайняти стіл' }));
        const dialog = await screen.findByRole('dialog');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Скасувати' }));

        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(productionApi.bind).not.toHaveBeenCalled();
        expect(productionApi.release).not.toHaveBeenCalled();
    });

    it('shows a refused displacement inside the dialog, in the server words', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(
            answers({ occupant: COLLEAGUE }),
        );
        vi.mocked(productionApi.bind).mockRejectedValue(
            new ApiError(429, { detail: 'Забагато спроб. Зачекайте кілька хвилин.' }),
        );

        renderScreen();

        fireEvent.click(await screen.findByRole('button', { name: 'Зайняти стіл' }));
        const dialog = await screen.findByRole('dialog');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Пересісти сюди' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'Забагато спроб. Зачекайте кілька хвилин.',
        );
        // The person is still named above the refusal.
        expect(within(dialog).getByText('Петренко Олена')).toBeInTheDocument();
    });

    it('names the factory Wi-Fi even when the 403 came without the server sentence', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockRejectedValue(new ApiError(403, null));

        renderScreen();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Заводська мережа не бачить цей телефон. Підключіться до заводського Wi-Fi і відскануйте код ще раз.',
        );
    });

    it('opens no /ws off the plant network, and opens it once the table is read', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockRejectedValueOnce(
            new ApiError(403, null),
        );

        const { unmount } = renderScreen();
        await screen.findByRole('alert');
        // Every render so far asked for the channel closed: before the read
        // there is no table, after it there is the 403.
        for (const call of vi.mocked(useStationChannel).mock.calls) {
            expect(call[2]).toBe(false);
        }
        unmount();

        vi.mocked(useStationChannel).mockClear();
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(answers());
        renderScreen();
        await screen.findByRole('button', { name: 'Зайняти стіл' });
        expect(vi.mocked(useStationChannel).mock.calls.at(-1)?.[2]).toBe(true);
    });
});
