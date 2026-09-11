import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { StationView } from '@/api/production.api';

import StationHeader from './StationHeader';
import { makeQueryClient, makeStationView } from './stationFixtures';

// The socket is useStationChannel's own test's business; here it never opens.
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: () => false }));
vi.mock('@/api/authService', () => ({ authApi: { stationLogin: vi.fn() } }));

function renderHeader(view: StationView) {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <StationHeader code="weld_1" view={view} isError={false} updatedAt={undefined} />
        </QueryClientProvider>,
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
