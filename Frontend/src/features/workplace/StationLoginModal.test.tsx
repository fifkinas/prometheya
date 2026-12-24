/**
 * «Увійти паролем» at a station (batch «З», «З-5b»).
 *
 * The refusal is the server's sentence and nothing else: a wrong number, a
 * missing PIN and a wrong PIN are one sentence on purpose, and a screen that
 * reworded it would hand back the hint the server withheld. An occupied table
 * is the phone's question, asked the same way — the person first, the button
 * after.
 */

import { QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import type { BindResult, BoundWorker, StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { makeQueryClient, makeStationView } from '@/features/stations/stationFixtures';

import { STATION_LOGIN_IDLE_MS, StationLoginModal } from './StationLoginModal';

vi.mock('@/api/authService', () => ({ authApi: { stationLogin: vi.fn() } }));

const REFUSED =
    'Номер або пароль невірні. Пароль для столу задається у «Мій профіль» або у відділі кадрів.';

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
    photo_version: 3,
    bound_at: '2026-09-11T05:12:00Z',
};

const LATECOMER: BoundWorker = {
    ...COLLEAGUE,
    seat_id: 1088,
    worker_id: 88,
    full_name: 'Коваль Андрій',
};

const view = makeStationView();

function answer(result: 'bound' | 'occupied', person: BoundWorker): BindResult {
    return {
        result,
        binding: result === 'bound' ? person : null,
        workplace: view.workplace,
        occupant: result === 'occupied' ? person : null,
        moved_from: null,
    };
}

function renderModal() {
    const queryClient = makeQueryClient();
    queryClient.setQueryData<StationView>(productionKeys.station('weld_1'), view);
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const onClose = vi.fn();
    render(
        <QueryClientProvider client={queryClient}>
            <StationLoginModal isOpen onClose={onClose} code="weld_1" tableLabel="Зварювання 1" />
        </QueryClientProvider>,
    );
    return { queryClient, invalidate, onClose };
}

async function typeCredentials(user: ReturnType<typeof userEvent.setup>) {
    await user.type(screen.getByLabelText('Табельний номер'), '042');
    await user.type(screen.getByLabelText('Пароль для столу'), '4821');
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('StationLoginModal', () => {
    it('says where the table password is set, before anybody types («СК-55», E10)', () => {
        renderModal();
        expect(
            screen.getByText(
                'Пароль для столу задають у «Мій профіль» на телефоні або у відділі кадрів.',
            ),
        ).toBeInTheDocument();
    });

    it('shows the server refusal word for word and empties the PIN', async () => {
        vi.mocked(authApi.stationLogin).mockRejectedValue(new ApiError(401, { detail: REFUSED }));
        const user = userEvent.setup();
        const { onClose } = renderModal();

        await typeCredentials(user);
        await user.click(screen.getByRole('button', { name: 'Увійти і зайняти стіл' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(REFUSED);
        expect(screen.getByRole('alert').textContent).toBe(REFUSED);
        // A PIN left in a field on a shared screen is a PIN for the next person.
        expect(screen.getByLabelText('Пароль для столу')).toHaveValue('');
        expect(screen.getByLabelText('Табельний номер')).toHaveValue('042');
        expect(onClose).not.toHaveBeenCalled();
    });

    it('takes a free table, puts the person in the header and closes', async () => {
        vi.mocked(authApi.stationLogin).mockResolvedValue(answer('bound', ME));
        const user = userEvent.setup();
        const { queryClient, invalidate, onClose } = renderModal();

        await typeCredentials(user);
        await user.click(screen.getByRole('button', { name: 'Увійти і зайняти стіл' }));

        await waitFor(() => expect(onClose).toHaveBeenCalled());
        expect(authApi.stationLogin).toHaveBeenCalledWith({
            payroll_number: '042',
            pin: '4821',
            workplace_code: 'weld_1',
        });
        expect(
            queryClient.getQueryData<StationView>(productionKeys.station('weld_1'))?.binding,
        ).toEqual(ME);
        expect(invalidate).toHaveBeenCalledWith({ queryKey: productionKeys.station('weld_1') });
    });

    it('names the person at an occupied table before offering to take it', async () => {
        vi.mocked(authApi.stationLogin)
            .mockResolvedValueOnce(answer('occupied', COLLEAGUE))
            .mockResolvedValueOnce(answer('bound', ME));
        const user = userEvent.setup();
        const { onClose } = renderModal();

        await typeCredentials(user);
        await user.click(screen.getByRole('button', { name: 'Увійти і зайняти стіл' }));

        expect(await screen.findByText('Петренко Олена')).toBeInTheDocument();
        expect(screen.getByText('Стіл «Зварювання 1» зайнятий')).toBeInTheDocument();
        expect(
            screen.getByText(
                'Якщо пересядете сюди, сканування на цьому столі зараховуватимуться вам.',
            ),
        ).toBeInTheDocument();
        // Initials only: the photo route does not take the kiosk cookie.
        expect(document.querySelector('img')).toBeNull();

        await user.click(screen.getByRole('button', { name: 'Пересісти сюди' }));

        await waitFor(() => expect(onClose).toHaveBeenCalled());
        // The same credentials, with the sitting that was shown.
        expect(authApi.stationLogin).toHaveBeenLastCalledWith({
            payroll_number: '042',
            pin: '4821',
            workplace_code: 'weld_1',
            displace: true,
            expected_seat_id: 1077,
        });
    });

    it('asks about a masked person too, and tells the next masked one apart («Ж-15c»)', async () => {
        const masked = (seatId: number): BoundWorker => ({
            ...COLLEAGUE,
            seat_id: seatId,
            worker_id: null,
            full_name: 'приховано',
            photo_version: null,
        });
        vi.mocked(authApi.stationLogin)
            .mockResolvedValueOnce(answer('occupied', masked(2001)))
            .mockResolvedValueOnce(answer('occupied', masked(2002)));
        const user = userEvent.setup();
        renderModal();

        await typeCredentials(user);
        await user.click(screen.getByRole('button', { name: 'Увійти і зайняти стіл' }));
        expect(await screen.findByText('Стіл «Зварювання 1» зайнятий')).toBeInTheDocument();
        expect(screen.queryByRole('alert')).toBeNull();
        await user.click(screen.getByRole('button', { name: 'Пересісти сюди' }));

        expect(authApi.stationLogin).toHaveBeenLastCalledWith({
            payroll_number: '042',
            pin: '4821',
            workplace_code: 'weld_1',
            displace: true,
            expected_seat_id: 2001,
        });
        expect(await screen.findByRole('alert')).toHaveTextContent('За столом тепер інша людина.');
    });

    it('says so when somebody else sat down before «Пересісти сюди» landed', async () => {
        vi.mocked(authApi.stationLogin)
            .mockResolvedValueOnce(answer('occupied', COLLEAGUE))
            .mockResolvedValueOnce(answer('occupied', LATECOMER));
        const user = userEvent.setup();
        const { onClose } = renderModal();

        await typeCredentials(user);
        await user.click(screen.getByRole('button', { name: 'Увійти і зайняти стіл' }));
        await user.click(await screen.findByRole('button', { name: 'Пересісти сюди' }));

        expect(await screen.findByText('Коваль Андрій')).toBeInTheDocument();
        expect(screen.getByRole('alert')).toHaveTextContent(
            "За столом тепер інша людина. Перевірте ім'я, перш ніж пересідати.",
        );
        expect(onClose).not.toHaveBeenCalled();
    });

    it('forgets the credentials and closes when left on the occupied step', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        try {
            vi.mocked(authApi.stationLogin).mockResolvedValueOnce(answer('occupied', COLLEAGUE));
            const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
            const { onClose } = renderModal();

            await typeCredentials(user);
            await user.click(screen.getByRole('button', { name: 'Увійти і зайняти стіл' }));
            expect(await screen.findByText('Петренко Олена')).toBeInTheDocument();

            act(() => {
                vi.advanceTimersByTime(STATION_LOGIN_IDLE_MS);
            });

            // Nobody can press «Пересісти сюди» for the person who walked away.
            expect(onClose).toHaveBeenCalled();
            expect(
                screen.queryByRole('button', { name: 'Пересісти сюди' }),
            ).not.toBeInTheDocument();
            expect(screen.getByLabelText('Пароль для столу')).toHaveValue('');
            expect(screen.getByLabelText('Табельний номер')).toHaveValue('');
            expect(authApi.stationLogin).toHaveBeenCalledTimes(1);
        } finally {
            vi.useRealTimers();
        }
    });

    it('takes digits only in the PIN field, on a number keyboard', async () => {
        const user = userEvent.setup();
        renderModal();

        const pin = screen.getByLabelText('Пароль для столу');
        await user.type(pin, '12a3-4567');

        expect(pin).toHaveValue('123456');
        expect(pin).toHaveAttribute('inputmode', 'numeric');
        expect(pin).toHaveAttribute('type', 'password');
        expect(screen.getByLabelText('Табельний номер')).toHaveAttribute('inputmode', 'numeric');
    });
});
