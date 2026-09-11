import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import { productionApi } from '@/api/production.api';
import StationApp from './StationApp';
import { makeQueryClient, makeStationView } from './stationFixtures';

// The socket is useStationChannel's own test's business; here it never opens.
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: () => false }));

const LOCKED = 'Станцію заблоковано. Введіть пароль планшета.';
const ROTATED = 'Пароль планшета змінено. Попросіть бригадира ввести новий.';

function renderAt(path = '/station/weld_1') {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <MemoryRouter initialEntries={[path]}>
                <Routes>
                    <Route path="/station/:code" element={<StationApp />} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe('StationApp', () => {
    it('shows the unlock screen with the gate sentence on a 401', async () => {
        vi.spyOn(productionApi, 'getStation').mockRejectedValue(
            new ApiError(401, { detail: ROTATED }),
        );
        renderAt();

        expect(await screen.findByText(ROTATED)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Розблокувати' })).toBeInTheDocument();
    });

    it('moves to the station once the password is taken', async () => {
        const getStation = vi
            .spyOn(productionApi, 'getStation')
            .mockRejectedValueOnce(new ApiError(401, { detail: LOCKED }))
            .mockResolvedValue(makeStationView());
        const unlock = vi.spyOn(authApi, 'unlockKiosk').mockResolvedValue({ status: 'success' });
        const user = userEvent.setup();
        // Typed in capitals: the server reads it lower-cased, and so must the
        // query and the socket topic, which accepts lower case only.
        renderAt('/station/Weld_1');

        await user.type(await screen.findByLabelText('Пароль планшета'), 'correct-horse');
        await user.click(screen.getByRole('button', { name: 'Розблокувати' }));

        expect(unlock).toHaveBeenCalledWith('correct-horse');
        expect(await screen.findByRole('heading', { name: 'Зварювання 1' })).toBeInTheDocument();
        expect(
            screen.getByText('Стіл вільний — відскануйте QR стола телефоном'),
        ).toBeInTheDocument();
        expect(getStation).toHaveBeenCalledWith('weld_1');
    });
});
