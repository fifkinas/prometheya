/**
 * The occupied-table step at a station («З-5b», «Т-1»), and the day plan's
 * rule over it («И-6d», the «И-6» review of 18.10.2026).
 *
 * The modal itself names the occupant before «Пересісти сюди» exists. Whether
 * it opens at all is the server's: a table the plan reserves answers the
 * refusal (`table_reserved_occupied`) and no «Пересісти сюди» is ever drawn,
 * while the person the plan names, at a table an unnamed one holds, gets the
 * ordinary `occupied` answer and the modal with its warning.
 */

import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import type { BindResult, BoundWorker, StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { makeQueryClient, makeStationView } from '@/features/stations/stationFixtures';

import { StationLoginModal } from './StationLoginModal';
import { StationOccupiedModal } from './StationOccupiedModal';

vi.mock('@/api/authService', () => ({ authApi: { stationLogin: vi.fn() } }));

const OCCUPANT: BoundWorker = {
    worker_id: 77,
    full_name: 'Петренко Олена',
    unique_code: '077',
    post_label: 'Зварниця',
    photo_version: 3,
    bound_at: '2026-10-18T05:12:00Z',
};

const RESERVED_OCCUPIED =
    'За столом «Зварювання 1» зараз працює Петренко Олена (з 08:12). ' +
    'Пересадити може керівник зміни — з панелі або з плану на день';

const view = makeStationView();

function occupied(): BindResult {
    return {
        result: 'occupied',
        binding: null,
        workplace: view.workplace,
        occupant: OCCUPANT,
        moved_from: null,
    };
}

function renderLogin() {
    const queryClient = makeQueryClient();
    queryClient.setQueryData<StationView>(productionKeys.station('weld_1'), view);
    render(
        <QueryClientProvider client={queryClient}>
            <StationLoginModal isOpen onClose={vi.fn()} code="weld_1" tableLabel="Зварювання 1" />
        </QueryClientProvider>,
    );
}

async function signIn(user: ReturnType<typeof userEvent.setup>) {
    await user.type(screen.getByLabelText('Табельний номер'), '042');
    await user.type(screen.getByLabelText('Пароль для столу'), '4821');
    await user.click(screen.getByRole('button', { name: 'Увійти і зайняти стіл' }));
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('StationOccupiedModal', () => {
    it('names the occupant, with since when, beside «Пересісти сюди»', async () => {
        const onDisplace = vi.fn();
        const user = userEvent.setup();
        render(
            <StationOccupiedModal
                isOpen
                tableLabel="Зварювання 1"
                occupant={OCCUPANT}
                occupantChanged={false}
                pending={false}
                onCancel={vi.fn()}
                onDisplace={onDisplace}
            />,
        );

        expect(screen.getByText('Стіл «Зварювання 1» зайнятий')).toBeInTheDocument();
        expect(screen.getByText('Петренко Олена')).toBeInTheDocument();
        expect(screen.getByText('Зварниця')).toBeInTheDocument();
        expect(screen.queryByRole('alert')).toBeNull();
        await user.click(screen.getByRole('button', { name: 'Пересісти сюди' }));
        expect(onDisplace).toHaveBeenCalledTimes(1);
    });

    it('says so above the name when somebody else sat down meanwhile', () => {
        render(
            <StationOccupiedModal
                isOpen
                tableLabel="Зварювання 1"
                occupant={OCCUPANT}
                occupantChanged
                pending={false}
                onCancel={vi.fn()}
                onDisplace={vi.fn()}
            />,
        );

        expect(screen.getByRole('alert')).toBeInTheDocument();
    });

    it('never opens on a reserved table: the refusal names who can move the occupant', async () => {
        vi.mocked(authApi.stationLogin).mockRejectedValue(
            new ApiError(409, { detail: RESERVED_OCCUPIED, code: 'table_reserved_occupied' }),
        );
        const user = userEvent.setup();
        renderLogin();

        await signIn(user);

        expect(await screen.findByRole('alert')).toHaveTextContent(RESERVED_OCCUPIED);
        expect(screen.queryByRole('button', { name: 'Пересісти сюди' })).toBeNull();
        expect(screen.queryByText('Стіл «Зварювання 1» зайнятий')).toBeNull();
    });

    it('opens for the named person at a table an unnamed one holds', async () => {
        vi.mocked(authApi.stationLogin).mockResolvedValue(occupied());
        const user = userEvent.setup();
        renderLogin();

        await signIn(user);

        expect(await screen.findByText('Петренко Олена')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Пересісти сюди' })).toBeInTheDocument();
    });
});
