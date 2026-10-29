import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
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

    it('offers no manual serial field and no labels figure (owner, 29.10.2026)', () => {
        renderStation();

        expect(screen.queryByLabelText('Ввести серійний номер вручну')).not.toBeInTheDocument();
        expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
        expect(screen.queryByText('Надруковано етикеток сьогодні')).not.toBeInTheDocument();
        expect(screen.getByText('Зварено на цьому столі сьогодні')).toBeInTheDocument();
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
