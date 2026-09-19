import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { productionApi, type StationBattery, type StationView } from '@/api/production.api';
import AssemblyStation from './AssemblyStation';
import { makeQueryClient, makeStationView } from './stationFixtures';

const BATTERIES: StationBattery[] = [
    {
        id: '7',
        name: '13S4P Ebike',
        norm: 12,
        weight: null,
        manufacturer: null,
        cell_code: null,
        display_name: null,
        norm_weld: null,
    },
    {
        id: '9',
        name: '16S2P Scooter',
        norm: 10,
        weight: null,
        manufacturer: null,
        cell_code: null,
        display_name: null,
        norm_weld: null,
    },
];

function renderStation(over: Partial<StationView> = {}) {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <AssemblyStation
                code="asm_1"
                view={makeStationView(
                    { code: 'asm_1', station_kind: 'assembly', label_uk: 'Збірка 1' },
                    {
                        current_battery: {
                            id: 9,
                            name: '16S2P Scooter',
                            display_name: null,
                            norm: 10,
                            norm_weld: null,
                        },
                        ...over,
                    },
                )}
            />
        </QueryClientProvider>,
    );
}

describe('AssemblyStation', () => {
    it('prints the chosen number of labels for the picked article', async () => {
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue(BATTERIES);
        const createUnits = vi.spyOn(productionApi, 'createUnits').mockResolvedValue({
            units: [{ serial: '0000000017' }, { serial: '0000000025' }, { serial: '0000000033' }],
            battery: { id: 7, name: '13S4P Ebike', display_name: null, norm: 12, norm_weld: null },
            printer_label: 'Godex цех',
            run_id: 501,
            printed: null,
            unprinted: [],
            detail: null,
        });
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: '13S4P Ebike' }));
        fireEvent.change(screen.getByLabelText('Кількість етикеток'), { target: { value: '3' } });
        await user.click(screen.getByRole('button', { name: 'Друк 3 етикеток' }));

        expect(createUnits).toHaveBeenCalledWith({
            workplace_code: 'asm_1',
            battery_id: 7,
            quantity: 3,
        });
        expect(await screen.findByText('0000000033')).toBeInTheDocument();
    });

    it('reprints a label under the serial it already has', async () => {
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue(BATTERIES);
        const createUnits = vi.spyOn(productionApi, 'createUnits').mockResolvedValue({
            units: [{ serial: '0000000017' }],
            battery: {
                id: 9,
                name: '16S2P Scooter',
                display_name: null,
                norm: 10,
                norm_weld: null,
            },
            printer_label: 'Godex цех',
            run_id: 501,
            printed: null,
            unprinted: [],
            detail: null,
        });
        const reprint = vi.spyOn(productionApi, 'reprint').mockResolvedValue({
            serial: '0000000017',
            printer_label: 'Godex цех',
            run_id: 502,
            printed: null,
            unprinted: [],
            detail: null,
        });
        const user = userEvent.setup();
        renderStation();

        // The current battery is the article until another card is picked.
        await screen.findByRole('button', { name: '16S2P Scooter' });
        await user.click(screen.getByRole('button', { name: 'Друк 1 етикетки' }));
        expect(createUnits).toHaveBeenCalledWith({
            workplace_code: 'asm_1',
            battery_id: 9,
            quantity: 1,
        });

        await user.click(await screen.findByRole('button', { name: 'Передрукувати 0000000017' }));

        expect(reprint).toHaveBeenCalledWith('0000000017', 'asm_1');
        expect(await screen.findByText('Надіслано ще раз: Godex цех')).toBeInTheDocument();
        expect(screen.getByText('0000000017')).toBeInTheDocument();
        expect(createUnits).toHaveBeenCalledTimes(1);
    });

    it('names the person it drew, so a table that changed hands is answered', async () => {
        // The wall has no session of its own: it says whom it showed, and the
        // server refuses rather than crediting the newcomer («О-9»).
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue(BATTERIES);
        const createUnits = vi.spyOn(productionApi, 'createUnits').mockResolvedValue({
            units: [{ serial: '0000000017' }],
            battery: {
                id: 9,
                name: '16S2P Scooter',
                display_name: null,
                norm: 10,
                norm_weld: null,
            },
            printer_label: 'Godex цех',
            run_id: 501,
            printed: null,
            unprinted: [],
            detail: null,
        });
        const user = userEvent.setup();
        renderStation({
            binding: {
                worker_id: 51,
                full_name: 'Коваленко Олег',
                unique_code: '031',
                post_label: 'Збирач',
                photo_version: null,
                bound_at: '2026-09-19T06:12:00+00:00',
            },
        });

        await screen.findByRole('button', { name: '16S2P Scooter' });
        await user.click(screen.getByRole('button', { name: 'Друк 1 етикетки' }));

        expect(createUnits).toHaveBeenCalledWith({
            workplace_code: 'asm_1',
            battery_id: 9,
            quantity: 1,
            expected_worker_id: 51,
        });
    });
});
