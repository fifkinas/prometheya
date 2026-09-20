import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type StationBattery,
    type StationView,
    type UnitState,
} from '@/api/production.api';
import AssemblyStation from './AssemblyStation';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';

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

/** A scanner's burst at whatever holds the focus, the way a wedge scanner types. */
function scanBurst(serial: string, target: Element = document.body) {
    for (const key of serial) fireEvent.keyDown(target, { key });
    fireEvent.keyDown(target, { key: 'Enter' });
}

/** A run nobody has scanned yet: numbers on paper, every one of them. */
const unscanned = (serials: string[]): UnitState[] =>
    serials.map((serial) => ({ serial, current_stage: 'printed', assembled_at: null }));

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
    beforeEach(() => {
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue(BATTERIES);
        // The rows of a run ask the server what became of each serial. Left
        // unanswered the query reaches axios in jsdom the moment a batch
        // exists, and a case would pass on a failed request instead of on
        // an answer.
        vi.spyOn(productionApi, 'getUnitStates').mockImplementation((serials) =>
            Promise.resolve(unscanned(serials)),
        );
    });

    it('prints the chosen number of labels for the picked article', async () => {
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

    it('records a scanned holder and names who it was credited to', async () => {
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000017', 'assembled'));
        renderStation();

        scanBurst('0000000017');

        expect(await screen.findByText('Зараховано: Коваленко Олег.')).toBeInTheDocument();
        expect(scan).toHaveBeenCalledWith({
            serial: '0000000017',
            workplace_code: 'asm_1',
            source: 'station',
        });
        expect(screen.getByText('Зібрано')).toBeInTheDocument();
    });

    it('leaves a table sticker alone instead of posting it as a serial', async () => {
        // The same burst is what homes this PC onto a table («О-4»); sent on
        // as a scan it would come back as the server's malformed-serial
        // refusal over a bench that is working.
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000025', 'assembled'));
        renderStation();

        scanBurst('https://svarog.net.ua/w/asm_1');
        scanBurst('0000000025');

        expect(await screen.findByText('Зараховано: Коваленко Олег.')).toBeInTheDocument();
        expect(scan).toHaveBeenCalledTimes(1);
        expect(scan).toHaveBeenCalledWith({
            serial: '0000000025',
            workplace_code: 'asm_1',
            source: 'station',
        });
    });

    it('shows a refusal in the server’s own words', async () => {
        const sentence = 'Цей пакет зібрали 19.09 о 12:12, Коваленко Олег.';
        vi.spyOn(productionApi, 'scan').mockRejectedValue(new ApiError(409, { detail: sentence }));
        renderStation();

        scanBurst('0000000033');

        expect(await screen.findByText(sentence)).toBeInTheDocument();
        expect(screen.getByText('0000000033')).toBeInTheDocument();
    });

    it('offers no manual serial field, unlike welding and soldering', async () => {
        // Two hundred fresh numbers sit on this screen and a label that will
        // not read seconds after printing is repaired by «Передрукувати».
        renderStation();

        await screen.findByRole('button', { name: '16S2P Scooter' });

        expect(screen.queryByLabelText('Ввести серійний номер вручну')).not.toBeInTheDocument();
    });

    it('says what became of every label of the run it just printed', async () => {
        vi.spyOn(productionApi, 'createUnits').mockResolvedValue({
            units: [{ serial: '0000000017' }, { serial: '0000000025' }, { serial: '0000000033' }],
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
        vi.spyOn(productionApi, 'getUnitStates').mockResolvedValue([
            { serial: '0000000017', current_stage: 'printed', assembled_at: null },
            {
                serial: '0000000025',
                current_stage: 'assembled',
                assembled_at: '2026-09-20T09:12:00+00:00',
            },
            { serial: '0000000033', current_stage: 'discarded', assembled_at: null },
        ]);
        const user = userEvent.setup();
        renderStation();

        await screen.findByRole('button', { name: '16S2P Scooter' });
        fireEvent.change(screen.getByLabelText('Кількість етикеток'), { target: { value: '3' } });
        await user.click(screen.getByRole('button', { name: 'Друк 3 етикеток' }));

        expect(await screen.findByText('Не відскановано')).toBeInTheDocument();
        expect(screen.getByText('Зібрано о 12:12')).toBeInTheDocument();
        expect(screen.getByText('Викинуто')).toBeInTheDocument();
        // A label in the bin has no pack to reprint for: its number is
        // closed, and the holder it was meant for takes a fresh one.
        expect(
            screen.getByRole('button', { name: 'Передрукувати 0000000017' }),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Передрукувати 0000000033' }),
        ).not.toBeInTheDocument();
    });
});
