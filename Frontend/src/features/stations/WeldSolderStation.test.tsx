import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { productionApi, type ScanResult } from '@/api/production.api';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';
import WeldSolderStation from './WeldSolderStation';

/** A scanner's burst at whatever holds the focus, the way a wedge scanner types. */
function scanBurst(serial: string, target: Element = document.body) {
    for (const key of serial) fireEvent.keyDown(target, { key });
    fireEvent.keyDown(target, { key: 'Enter' });
}

function renderStation() {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <WeldSolderStation code="weld_1" view={makeStationView()} kind="welding" />
        </QueryClientProvider>,
    );
}

const MANUAL = 'Ввести серійний номер вручну';

describe('WeldSolderStation', () => {
    it('posts a scanned serial and shows who it was credited to', async () => {
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000017'));
        renderStation();

        scanBurst('0000000017');

        expect(await screen.findByText('Зараховано: Коваленко Олег.')).toBeInTheDocument();
        expect(scan).toHaveBeenCalledWith({
            serial: '0000000017',
            workplace_code: 'weld_1',
            source: 'station',
        });
        expect(screen.getByText('0000000017')).toBeInTheDocument();
        expect(screen.getByText('13S4P Ebike')).toBeInTheDocument();
    });

    it('shows a refusal in the server’s own words', async () => {
        const sentence = 'Виріб у браку. Бригадир відкриває його на повторний прохід.';
        vi.spyOn(productionApi, 'scan').mockRejectedValue(new ApiError(409, { detail: sentence }));
        renderStation();

        scanBurst('0000000025');

        expect(await screen.findByText(sentence)).toBeInTheDocument();
        expect(screen.getByText('0000000025')).toBeInTheDocument();
    });

    it('shows Ukrainian, not «API Error», when a proxy answers without a sentence', async () => {
        vi.spyOn(productionApi, 'scan').mockRejectedValue(new ApiError(502, {}));
        renderStation();

        scanBurst('0000000041');

        expect(
            await screen.findByText('Сервер тимчасово не відповідає. Спробуйте ще раз.'),
        ).toBeInTheDocument();
        expect(screen.queryByText(/API Error/)).not.toBeInTheDocument();
    });

    it('submits a serial typed into the manual field as a manual scan', async () => {
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000033'));
        const user = userEvent.setup();
        renderStation();

        const field = screen.getByLabelText(MANUAL);
        await user.type(field, '0000000033');
        await user.click(screen.getByRole('button', { name: 'Записати «Зварено»' }));

        expect(scan).toHaveBeenCalledTimes(1);
        expect(scan).toHaveBeenCalledWith({
            serial: '0000000033',
            workplace_code: 'weld_1',
            source: 'manual',
        });
        // Cleared only after the server took it.
        await waitFor(() => expect(field).toHaveValue(''));
    });

    it('gives the keys back to the scanner after a manual Enter', async () => {
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockImplementation(({ serial }) => Promise.resolve(makeScanResult(serial)));
        const user = userEvent.setup();
        renderStation();

        const field = screen.getByLabelText(MANUAL);
        fireEvent.change(field, { target: { value: '0000000033' } });
        await user.type(field, '{Enter}');

        await waitFor(() =>
            expect(scan).toHaveBeenLastCalledWith({
                serial: '0000000033',
                workplace_code: 'weld_1',
                source: 'manual',
            }),
        );
        expect(field).not.toHaveFocus();

        // The scanner types at whatever holds the focus now.
        scanBurst('0000000017', document.activeElement ?? document.body);

        await waitFor(() =>
            expect(scan).toHaveBeenLastCalledWith({
                serial: '0000000017',
                workplace_code: 'weld_1',
                source: 'station',
            }),
        );
        expect(scan).toHaveBeenCalledTimes(2);
    });

    it('reads a burst that lands in the focused field as a scan and puts the field back', async () => {
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockImplementation(({ serial }) => Promise.resolve(makeScanResult(serial)));
        renderStation();

        const field = screen.getByLabelText<HTMLInputElement>(MANUAL);
        field.focus();
        // Digits a person left behind after a refusal.
        fireEvent.change(field, { target: { value: '12' } });
        // The scanner types into the field: each key lands in it, as it would
        // in a browser, and the Enter comes inside the same burst.
        for (const key of '0000000025') {
            fireEvent.keyDown(field, { key });
            fireEvent.change(field, { target: { value: `${field.value}${key}` } });
        }
        fireEvent.keyDown(field, { key: 'Enter' });

        await waitFor(() =>
            expect(scan).toHaveBeenCalledWith({
                serial: '0000000025',
                workplace_code: 'weld_1',
                source: 'station',
            }),
        );
        expect(scan).toHaveBeenCalledTimes(1);
        expect(field).toHaveValue('12');
        expect(field).not.toHaveFocus();
    });

    it('keeps the last scan on screen when an earlier answer comes back late', async () => {
        let answerFirst: ((result: ScanResult) => void) | undefined;
        vi.spyOn(productionApi, 'scan').mockImplementation(({ serial }) =>
            serial === '0000000017'
                ? new Promise<ScanResult>((resolve) => {
                      answerFirst = resolve;
                  })
                : Promise.resolve(makeScanResult(serial)),
        );
        renderStation();

        scanBurst('0000000017');
        scanBurst('0000000025');
        expect(await screen.findByText('0000000025')).toBeInTheDocument();

        await act(async () => {
            answerFirst?.(makeScanResult('0000000017'));
            await Promise.resolve();
        });

        expect(screen.getByText('0000000025')).toBeInTheDocument();
        expect(screen.queryByText('0000000017')).not.toBeInTheDocument();
    });
});
