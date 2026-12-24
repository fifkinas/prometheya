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
    first_on_at: null,
    can_delete: false,
    allowed_posts: null,
};

/** Whoever is signed in on the phone — card id 42. */
const ME: BoundWorker = {
    seat_id: 1042,
    worker_id: 42,
    full_name: 'Тест Людина',
    post_label: 'Зварник',
    photo_version: null,
    bound_at: '2026-09-11T05:12:00Z',
};

const COLLEAGUE: BoundWorker = {
    seat_id: 1077,
    worker_id: 77,
    full_name: 'Петренко Олена',
    post_label: 'Зварниця',
    photo_version: null,
    bound_at: '2026-09-11T05:12:00Z',
};

/** Whoever sits down at the table after the phone last looked. */
const LATECOMER: BoundWorker = {
    seat_id: 1088,
    worker_id: 88,
    full_name: 'Коваль Андрій',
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
    return { workplace: TABLE, occupant: null, own_binding: null, plan: null, ...over };
}

function renderScreen(auth: Partial<ReturnType<typeof useWorkerAuth>> = {}) {
    vi.mocked(useWorkerAuth).mockReturnValue({
        status: 'success',
        message: '',
        workerNumber: '042',
        workerId: 42,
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
                        <Route path="/cabinet" element={<div>cabinet-stub</div>} />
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
        // The sitting shown travels with the request, so the server can refuse
        // to release anybody else.
        await waitFor(() =>
            expect(productionApi.bind).toHaveBeenCalledWith('W-03', true, COLLEAGUE.seat_id),
        );
    });

    /** Hidden people as a stranger's phone gets them once the id is gone («Ж-15c»). */
    const masked = (seatId: number): BoundWorker => ({
        ...COLLEAGUE,
        seat_id: seatId,
        worker_id: null,
        full_name: 'приховано',
        photo_version: 3,
    });

    it('draws a masked person’s table as taken, and never as one’s own', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(
            answers({ occupant: masked(2001) }),
        );
        vi.mocked(productionApi.bind).mockResolvedValue(BOUND);
        // A phone that does not know its own card: null is not «me».
        const { container } = renderScreen({ workerId: null });

        expect(await screen.findByText('приховано')).toBeInTheDocument();
        expect(container.querySelector('img')).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'Зайняти стіл' }));
        const dialog = await screen.findByRole('dialog');
        expect(within(dialog).getByText('приховано')).toBeInTheDocument();
        expect(productionApi.bind).not.toHaveBeenCalled();

        fireEvent.click(within(dialog).getByRole('button', { name: 'Пересісти сюди' }));
        await waitFor(() => expect(productionApi.bind).toHaveBeenCalledWith('W-03', true, 2001));
    });

    it('sends nothing when one masked person took the table from another', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone)
            .mockResolvedValueOnce(answers({ occupant: masked(2001) }))
            .mockResolvedValueOnce(answers({ occupant: masked(2001) }))
            .mockResolvedValue(answers({ occupant: masked(2002) }));
        renderScreen();

        fireEvent.click(await screen.findByRole('button', { name: 'Зайняти стіл' }));
        const dialog = await screen.findByRole('dialog');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Пересісти сюди' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'За столом тепер інша людина.',
        );
        expect(productionApi.bind).not.toHaveBeenCalled();
    });

    it('names whom today’s plan puts at the table, with the face', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(
            answers({
                plan: {
                    people: [
                        {
                            worker_id: 77,
                            full_name: 'Іваненко Іван',
                            photo_version: 2,
                        },
                    ],
                    posts: [],
                    note: null,
                    frame_label: null,
                    reserved: true,
                },
            }),
        );

        renderScreen();

        expect(
            await screen.findByText('Сьогодні за цим столом: Іваненко Іван'),
        ).toBeInTheDocument();
        // The phone is signed in: the face comes from the photo route.
        expect(document.querySelector('img')).not.toBeNull();
    });

    it('asks the server, not the dialog, at a reserved table somebody holds', async () => {
        const sentence =
            'За столом «W-03» зараз працює Петренко Олена (з 08:12). ' +
            'Пересадити може керівник зміни - з панелі або з плану на день';
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(
            answers({
                occupant: COLLEAGUE,
                plan: {
                    people: [],
                    posts: ['Зварник'],
                    note: null,
                    frame_label: null,
                    reserved: true,
                },
            }),
        );
        vi.mocked(productionApi.bind).mockRejectedValue(
            new ApiError(409, { detail: sentence, code: 'table_reserved_occupied' }),
        );

        renderScreen();

        fireEvent.click(await screen.findByRole('button', { name: 'Зайняти стіл' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
        expect(productionApi.bind).toHaveBeenCalledWith('W-03', undefined);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Пересісти сюди' })).not.toBeInTheDocument();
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

    it('says the floor proof when the phone scanned no table code today («СК-24»)', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockRejectedValue(
            new ApiError(403, {
                detail: 'Спочатку відскануйте код зі столу - так завод бачить, що ви тут',
            }),
        );

        renderScreen();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Спочатку відскануйте код зі столу - так завод бачить, що ви тут',
        );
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

    it('recognises one’s own seat by the card id, not by the payroll number («И-6h»)', async () => {
        // The occupant carries no payroll number any more; the number in the
        // store is somebody else's on purpose, so only the id can match.
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(answers({ occupant: ME }));

        renderScreen({ workerNumber: '999', workerId: ME.worker_id });

        expect(await screen.findByRole('button', { name: 'Звільнити стіл' })).toBeInTheDocument();
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('treats a colleague as somebody else even with the same payroll number in the store', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(
            answers({ occupant: COLLEAGUE }),
        );

        renderScreen({ workerNumber: '077', workerId: ME.worker_id });

        expect(await screen.findByText('Петренко Олена')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Звільнити стіл' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зайняти стіл' })).toBeInTheDocument();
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

    it('sends a signed-out phone to the code on the table screen, and reads nothing yet', () => {
        renderScreen({ status: 'needs_interaction', workerNumber: '', workerName: '' });

        expect(
            screen.getByText(
                'Щоб увійти і зайняти стіл W-03, відскануйте код з екрана цього столу',
            ),
        ).toBeInTheDocument();
        expect(screen.getByLabelText('Номер телефону')).toBeInTheDocument();
        expect(productionApi.getWorkplaceForPhone).not.toHaveBeenCalled();
    });

    it('says the browser matters, because a sticker opens in whichever one the camera picks', () => {
        // The owner signed in weeks ago in Chrome, scanned a table with the
        // camera app on 19.09.2026, landed in Samsung Internet and read the
        // gate as a lost login. The cookie is per browser and the screen has
        // to say so, or the next repair attempted is the wrong one.
        renderScreen({ status: 'needs_interaction', workerNumber: '', workerName: '' });

        expect(
            screen.getByText(
                'Код на екрані змінюється сам, тому наклейка на столі вхід не відкриває. Якщо ви вже входили з цього телефона - відкрийте посилання у тому самому браузері.',
            ),
        ).toBeInTheDocument();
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
            expect(productionApi.bind).toHaveBeenCalledWith('W-03', true, LATECOMER.seat_id),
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
            expect(productionApi.bind).toHaveBeenCalledWith('W-03', true, LATECOMER.seat_id),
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

    it('says the floor proof even when the 403 came without the server sentence', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockRejectedValue(new ApiError(403, null));

        renderScreen();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Спочатку відскануйте код зі столу - так завод бачить, що ви тут',
        );
    });

    it('opens no /ws while the floor proof refuses, and opens it once the table is read', async () => {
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

/**
 * The hand-off to the cabinet («М-5»).
 *
 * The bound card is reached by four paths that involve no tap at all — a plain
 * load, a focus refetch, the 30-second poll, and re-scanning one's own sticker,
 * which the server answers `bound` without changing anything. A redirect armed
 * on that card would throw a person off this screen every time they looked at
 * their own table. So it is armed on the tap and nowhere else, and these cases
 * pin both halves of that: the tap opens the cabinet, and nothing else does.
 *
 * Real timers, and the negative cases really wait: the card's 1.2 s is what
 * makes «Залишитися тут» pressable, and a faked clock would prove nothing
 * about a screen whose whole behaviour here is when it moves.
 */
describe('WorkplaceBindScreen handing the phone over to the cabinet', () => {
    /** Past the card's own wait, so «did not open the cabinet» is a fact. */
    const pastTheWait = () => new Promise((resolve) => setTimeout(resolve, 1_500));

    const takesTheTable = () => {
        // Free on arrival, this person's afterwards: the screen re-reads the
        // table the moment the bind returns, and a mock that kept answering
        // «вільний» would take the card away before the second is up.
        vi.mocked(productionApi.getWorkplaceForPhone)
            .mockResolvedValueOnce(answers())
            .mockResolvedValue(answers({ occupant: ME }));
        vi.mocked(productionApi.bind).mockResolvedValue({
            result: 'bound',
            binding: ME,
            workplace: TABLE,
            occupant: null,
            moved_from: null,
        });
    };

    it('leaves a person who was already bound on the table, with the cabinet one tap away', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(answers({ occupant: ME }));

        renderScreen();

        // The card of somebody who simply opened the page: an offer, not a
        // countdown.
        expect(await screen.findByRole('button', { name: 'Відкрити кабінет' })).toBeInTheDocument();
        expect(screen.queryByText('Відкриваємо ваш кабінет…')).not.toBeInTheDocument();
        await pastTheWait();
        expect(screen.queryByText('cabinet-stub')).toBeNull();

        fireEvent.click(screen.getByRole('button', { name: 'Відкрити кабінет' }));
        expect(await screen.findByText('cabinet-stub')).toBeInTheDocument();
    });

    it('opens the cabinet by itself once the table has been taken', async () => {
        takesTheTable();
        renderScreen();

        fireEvent.click(await screen.findByRole('button', { name: 'Зайняти стіл' }));

        expect(await screen.findByText('Відкриваємо ваш кабінет…')).toBeInTheDocument();
        // Not instantly: the table's name has to be readable and
        // «Залишитися тут» has to be pressable before the screen changes under
        // the thumb.
        expect(screen.queryByText('cabinet-stub')).toBeNull();

        expect(await screen.findByText('cabinet-stub', {}, { timeout: 3_000 })).toBeInTheDocument();
    });

    it('stays on the table when the person says so inside that second', async () => {
        takesTheTable();
        renderScreen();

        fireEvent.click(await screen.findByRole('button', { name: 'Зайняти стіл' }));
        fireEvent.click(await screen.findByRole('button', { name: 'Залишитися тут' }));

        await pastTheWait();
        expect(screen.queryByText('cabinet-stub')).toBeNull();
        expect(screen.getByRole('button', { name: 'Відкрити кабінет' })).toBeInTheDocument();
    });

    it("never opens the cabinet for a phone looking at somebody else's table", async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue(
            answers({ occupant: COLLEAGUE }),
        );

        renderScreen();

        expect(await screen.findByText('Петренко Олена')).toBeInTheDocument();
        await pastTheWait();
        expect(screen.queryByText('cabinet-stub')).toBeNull();
    });
});
