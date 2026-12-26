import { onlineManager, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, NetworkError } from '@/api/client';
import { productionApi } from '@/api/production.api';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';
import TestingStation from './TestingStation';
import { QUEUED_TEXT } from './outboxWords';
import { outboxState, resetOutboxForTests } from './scanOutbox';

// «СК-20»: jsdom has no IndexedDB; the outbox keeps its rows in a map here.
vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());

/** «СК-20»: every scan carries its beep's record. */
const CLOCK = {
    client_id: expect.any(String) as unknown,
    scanned_at: expect.any(String) as unknown,
    sent_at: expect.any(String) as unknown,
};

afterEach(() => {
    onlineManager.setOnline(true);
    return resetOutboxForTests();
});

// `production_service.NOT_SOLDERED`, verbatim.
const NOT_SOLDERED = 'Цей виріб ще не пройшов паяння — відправте його на ділянку паяння.';

function scanBurst(serial: string) {
    for (const key of serial) fireEvent.keyDown(document.body, { key });
    fireEvent.keyDown(document.body, { key: 'Enter' });
}

// «Р-27n» D6: «Брак» shows only while someone is seated, so the bench seats a made-up person.
function renderBench() {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <TestingStation
                code="vtk_1"
                view={makeStationView(
                    {
                        code: 'vtk_1',
                        station_kind: 'testing',
                        label_uk: 'ВТК 1',
                    },
                    {
                        binding: {
                            seat_id: 1007,
                            worker_id: 7,
                            full_name: 'Коваленко Олег',
                            post_label: 'Контролер',
                            photo_version: null,
                            bound_at: '2026-09-19T07:02:00+03:00',
                        },
                    },
                )}
            />
        </QueryClientProvider>,
    );
}

describe('TestingStation («СК-15»: the scan is «Готово»)', () => {
    beforeEach(() => {
        vi.spyOn(productionApi, 'getDefectReasons').mockResolvedValue({
            reasons: [
                { id: 1, code: 'Холодна пайка' },
                { id: 2, code: 'Пошкоджений корпус' },
            ],
            stages: ['Зварювання', 'Паяння', 'ВТК'],
        });
    });
    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('records «Готово» on the scan itself, with no tap', async () => {
        const testResult = vi
            .spyOn(productionApi, 'testResult')
            .mockResolvedValue(makeScanResult('0000000017', 'tested_ok'));
        renderBench();

        scanBurst('0000000017');

        await waitFor(() => {
            expect(testResult).toHaveBeenCalledWith({
                serial: '0000000017',
                workplace_code: 'vtk_1',
                verdict: 'ok',
                ...CLOCK,
            });
        });
        expect(await screen.findByText('Зараховано: Коваленко Олег.')).toBeInTheDocument();
        // No verdict button is left to press after a scan.
        expect(screen.queryByRole('button', { name: 'Готово' })).not.toBeInTheDocument();
    });

    it('records a defect when «Брак» is pressed first and the pack scanned after', async () => {
        const testResult = vi
            .spyOn(productionApi, 'testResult')
            .mockResolvedValue(makeScanResult('0000000017', 'tested_defect'));
        const user = userEvent.setup();
        renderBench();

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(await within(dialog).findByRole('button', { name: 'Холодна пайка' }));
        // «ВТК» is the stage until the tester says otherwise.
        expect(within(dialog).getByRole('button', { name: 'ВТК' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        await user.click(within(dialog).getByRole('button', { name: 'Паяння' }));
        // A tap on a reason or a stage writes nothing; only the scan does.
        expect(testResult).not.toHaveBeenCalled();

        scanBurst('0000000017');

        await waitFor(() => {
            expect(testResult).toHaveBeenCalledWith({
                serial: '0000000017',
                workplace_code: 'vtk_1',
                verdict: 'defect',
                defect_reason: 'Холодна пайка',
                defect_stage: 'Паяння',
                ...CLOCK,
            });
        });
        await waitFor(() => {
            expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        });
        expect(testResult).toHaveBeenCalledTimes(1);

        // «Брак» is spent: the next scan is «Готово» again.
        testResult.mockResolvedValue(makeScanResult('0000000018', 'tested_ok'));
        scanBurst('0000000018');
        await waitFor(() => {
            expect(testResult).toHaveBeenLastCalledWith({
                serial: '0000000018',
                workplace_code: 'vtk_1',
                verdict: 'ok',
                ...CLOCK,
            });
        });
    });

    it('shows the server refusal of an unsoldered pack and records nothing more', async () => {
        const testResult = vi
            .spyOn(productionApi, 'testResult')
            .mockRejectedValue(new ApiError(409, { detail: NOT_SOLDERED }));
        renderBench();

        scanBurst('0000000052');

        expect(await screen.findAllByText(NOT_SOLDERED)).not.toHaveLength(0);
        // One request, the refused one: no retry and no defect behind it.
        expect(testResult).toHaveBeenCalledTimes(1);
        expect(testResult).toHaveBeenCalledWith({
            serial: '0000000052',
            workplace_code: 'vtk_1',
            verdict: 'ok',
            ...CLOCK,
        });
        expect(screen.queryByText('Зараховано: Коваленко Олег.')).not.toBeInTheDocument();
    });

    it('keeps a verdict made while the device itself is offline («АУ-1»)', async () => {
        vi.spyOn(productionApi, 'testResult').mockRejectedValue(
            new NetworkError("Помилка з'єднання з сервером. Перевірте підключення."),
        );
        renderBench();
        onlineManager.setOnline(false);

        scanBurst('0000000041');

        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();
        expect(outboxState().rows).toEqual([
            expect.objectContaining({
                serial: '0000000041',
                workplace_code: 'vtk_1',
                kind: 'test-result',
                verdict: 'ok',
                client_id: expect.any(String) as unknown,
                scanned_at: expect.any(String) as unknown,
            }),
        ]);
    });
});
