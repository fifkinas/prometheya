import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import type { StationView } from '@/api/production.api';

import StationHeader from './StationHeader';
import { makeQueryClient, makeStationView } from './stationFixtures';

// The socket is useStationChannel's own test's business; here it never opens.
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: () => false }));
vi.mock('@/api/authService', () => ({
    authApi: { stationLogin: vi.fn(), getMyTable: vi.fn() },
}));

function renderHeader(view: StationView) {
    const client = makeQueryClient();
    const utils = render(
        <QueryClientProvider client={client}>
            <StationHeader code="weld_1" view={view} isError={false} updatedAt={undefined} />
        </QueryClientProvider>,
    );
    const rerenderWith = (next: StationView) =>
        utils.rerender(
            <QueryClientProvider client={client}>
                <StationHeader code="weld_1" view={next} isError={false} updatedAt={undefined} />
            </QueryClientProvider>,
        );
    return { ...utils, rerenderWith };
}

function seatedView(worker_id: number, full_name: string): StationView {
    return makeStationView(
        {},
        {
            binding: {
                worker_id,
                full_name,
                unique_code: String(worker_id).padStart(3, '0'),
                post_label: 'Зварник',
                photo_version: null,
                bound_at: '2026-10-02T05:12:00Z',
            },
        },
    );
}

/** «З-5b»: the way in for a person whose phone is in a locker. */
describe('StationHeader «Увійти паролем»', () => {
    it('opens the PIN login for a free table', async () => {
        const user = userEvent.setup();
        renderHeader(makeStationView());

        expect(screen.queryByLabelText('Пароль для столу')).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Увійти паролем' }));

        expect(await screen.findByLabelText('Табельний номер')).toBeInTheDocument();
        expect(screen.getByLabelText('Пароль для столу')).toBeInTheDocument();
        expect(screen.getByText('Стіл «Зварювання 1»')).toBeInTheDocument();
    });

    it('is offered while somebody holds the table too', () => {
        renderHeader(
            makeStationView(
                {},
                {
                    binding: {
                        worker_id: 51,
                        full_name: 'Коваленко Олег',
                        unique_code: '051',
                        post_label: 'Зварник',
                        photo_version: null,
                        bound_at: '2026-09-11T05:12:00Z',
                    },
                },
            ),
        );

        expect(screen.getByText('Коваленко Олег')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Увійти паролем' })).toBeInTheDocument();
    });
});

/** «Т-2a»: the seated person's cabinet on the table's own screen. */
describe('StationHeader «Мій кабінет»', () => {
    it('is not offered at a free table', () => {
        renderHeader(makeStationView());

        expect(screen.queryByRole('button', { name: 'Мій кабінет' })).not.toBeInTheDocument();
    });

    it('opens the panel for the seated person and closes it on a seat change', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTable).mockImplementation(() =>
            Promise.reject(new ApiError(401, null)),
        );
        const { rerenderWith } = renderHeader(seatedView(51, 'Коваленко Олег'));

        await user.click(screen.getByRole('button', { name: 'Мій кабінет' }));
        const panel = screen.getByRole('complementary', { name: 'Мій кабінет' });
        expect(panel).toHaveTextContent('Коваленко Олег');
        expect(await screen.findByRole('button', { name: 'Ввести PIN' })).toBeInTheDocument();

        // Somebody else sat down: the previous person's cabinet must not stay open.
        rerenderWith(seatedView(52, 'Шевченко Ірина'));
        expect(
            screen.queryByRole('complementary', { name: 'Мій кабінет' }),
        ).not.toBeInTheDocument();
    });

    it('asks for the table PIN from the read half', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTable).mockImplementation(() =>
            Promise.reject(new ApiError(401, null)),
        );
        renderHeader(seatedView(51, 'Коваленко Олег'));

        await user.click(screen.getByRole('button', { name: 'Мій кабінет' }));
        await user.click(await screen.findByRole('button', { name: 'Ввести PIN' }));

        expect(await screen.findByLabelText('Пароль для столу')).toBeInTheDocument();
    });
});

describe('StationHeader «до норми» («У-5»)', () => {
    it('draws the seated person’s norm in one line, and nothing at a free table', () => {
        const seated = seatedView(5, 'Коваль Марія');
        const { rerenderWith } = renderHeader({
            ...seated,
            norm_clock: {
                task: 'welding' as const,
                battery_id: 7,
                battery_name: '8S4P',
                norm: 90,
                packs_left: 28,
                seconds_left: 3900,
                tempo_seconds: 138,
                packs_to_premium: null,
                finish_at: '2026-10-02T13:40:00+00:00',
                segments: [
                    {
                        task: 'welding',
                        battery_id: 3,
                        battery_name: '3S4P',
                        start: '2026-10-02T05:05:00+00:00',
                        end: '2026-10-02T11:30:00+00:00',
                        packs: 60,
                        fraction: 0.4,
                    },
                    {
                        task: 'welding',
                        battery_id: 7,
                        battery_name: '8S4P',
                        start: '2026-10-02T11:32:00+00:00',
                        end: '2026-10-02T12:35:00+00:00',
                        packs: 27,
                        fraction: 0.3,
                    },
                ],
            },
        });

        expect(screen.getByText('До норми ≈ 1 год 5 хв — о 16:40')).toBeInTheDocument();

        rerenderWith(makeStationView());
        expect(screen.queryByText(/До норми/)).toBeNull();
    });
});
