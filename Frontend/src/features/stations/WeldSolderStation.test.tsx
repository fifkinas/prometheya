import { onlineManager, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { productionApi, type ScanResult } from '@/api/production.api';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';
import WeldSolderStation from './WeldSolderStation';
import { QUEUED_TEXT } from './outboxWords';
import {
    flushOutbox,
    OUTBOX_CAP,
    OUTBOX_FULL,
    outboxState,
    resetOutboxForTests,
} from './scanOutbox';
import { ApiError, NetworkError } from '@/api/client';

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
            ...CLOCK,
        });
        expect(screen.getByText('№ 17')).toBeInTheDocument();
        expect(screen.getByText('13S4P Ebike')).toBeInTheDocument();
    });

    it('shows a refusal in the server’s own words', async () => {
        const sentence = 'Виріб у браку. Бригадир відкриває його на повторний прохід.';
        vi.spyOn(productionApi, 'scan').mockRejectedValue(new ApiError(409, { detail: sentence }));
        renderStation();

        scanBurst('0000000025');

        expect(await screen.findByText(sentence)).toBeInTheDocument();
        expect(screen.getByText('№ 25')).toBeInTheDocument();
    });

    it('keeps the scan on the device, amber, when the proxy answers 502 («СК-20»)', async () => {
        vi.spyOn(productionApi, 'scan').mockRejectedValue(new ApiError(502, {}));
        renderStation();

        scanBurst('0000000041');

        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();
        expect(screen.queryByText(/API Error/)).not.toBeInTheDocument();
        expect(screen.queryByText('Зараховано: Коваленко Олег.')).not.toBeInTheDocument();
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
        expect(await screen.findByText('№ 25')).toBeInTheDocument();

        await act(async () => {
            answerFirst?.(makeScanResult('0000000017'));
            await Promise.resolve();
        });

        expect(screen.getByText('№ 25')).toBeInTheDocument();
        expect(screen.queryByText('№ 17')).not.toBeInTheDocument();
    });

    it('says in amber that a scan with nobody at the table is paid to no one («КЯ-13»)', async () => {
        vi.spyOn(productionApi, 'scan').mockResolvedValue({
            ...makeScanResult('0000000033'),
            credited: null,
            message: 'Записано. За столом нікого немає.',
        });
        renderStation();

        scanBurst('0000000033');

        const line = await screen.findByText(
            'Записано, але нікому не зараховано - за столом нікого. Увійдіть бейджем або QR',
        );
        expect(line).toHaveClass('text-warning');
        expect(screen.queryByText(/Зараховано:/)).not.toBeInTheDocument();
    });
});

describe('WeldSolderStation — a scan kept on the device («СК-20»)', () => {
    const DOWN = new NetworkError("Помилка з'єднання з сервером. Перевірте підключення.");

    it('keeps a scan the server did not answer: amber with its serial, never green', async () => {
        vi.spyOn(productionApi, 'scan').mockRejectedValue(DOWN);
        renderStation();

        scanBurst('0000000041');

        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();
        expect(screen.getAllByText('№ 41').length).toBeGreaterThan(0);
        expect(screen.queryByText('Зараховано: Коваленко Олег.')).not.toBeInTheDocument();
        expect(outboxState().rows.map((row) => row.serial)).toEqual(['0000000041']);
        // The list under the tile names it, with its state.
        expect(screen.getByText(/№ 41 · \d\d:\d\d - очікує/)).toBeInTheDocument();
    });

    it('never keeps a refusal: the server answered, and the line stays red', async () => {
        const sentence = 'Цей виріб ще не зібрано - спершу відскануйте його на збиранні.';
        vi.spyOn(productionApi, 'scan').mockRejectedValue(new ApiError(409, { detail: sentence }));
        renderStation();

        scanBurst('0000000041');

        expect(await screen.findByText(sentence)).toBeInTheDocument();
        expect(screen.queryByText(QUEUED_TEXT)).not.toBeInTheDocument();
        expect(outboxState().rows).toHaveLength(0);
    });

    it('turns the amber line green with both times once the flush is answered', async () => {
        const scan = vi.spyOn(productionApi, 'scan').mockRejectedValueOnce(DOWN);
        renderStation();
        scanBurst('0000000041');
        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();

        scan.mockResolvedValue({
            ...makeScanResult('0000000041'),
            replayed: true,
            time_corrected: false,
            queued_seconds: 120,
            drift_seconds: 0,
        });
        await act(async () => {
            await flushOutbox();
        });

        expect(await screen.findByText('Зараховано: Коваленко Олег.')).toBeInTheDocument();
        expect(
            screen.getByText(/^Записано о \d\d:\d\d \(надіслано \d\d:\d\d\)$/),
        ).toBeInTheDocument();
        expect(screen.queryByText(QUEUED_TEXT)).not.toBeInTheDocument();
        expect(outboxState().rows).toHaveLength(0);
    });

    it('says «час сервера» when the server did not take the device time', async () => {
        const scan = vi.spyOn(productionApi, 'scan').mockRejectedValueOnce(DOWN);
        renderStation();
        scanBurst('0000000041');
        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();

        scan.mockResolvedValue({ ...makeScanResult('0000000041'), time_corrected: true });
        await act(async () => {
            await flushOutbox();
        });

        expect(
            await screen.findByText(/^Записано о \d\d:\d\d \(час сервера\)$/),
        ).toBeInTheDocument();
    });

    it('turns the amber line red with the kept refusal', async () => {
        const sentence = 'Цей виріб ще не зібрано - спершу відскануйте його на збиранні.';
        const scan = vi.spyOn(productionApi, 'scan').mockRejectedValueOnce(DOWN);
        renderStation();
        scanBurst('0000000041');
        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();

        scan.mockRejectedValue(new ApiError(409, { detail: sentence, replayed: true }));
        await act(async () => {
            await flushOutbox();
        });

        expect((await screen.findAllByText(new RegExp(sentence))).length).toBeGreaterThan(0);
        expect(screen.queryByText(QUEUED_TEXT)).not.toBeInTheDocument();
        expect(outboxState().rows).toHaveLength(0);
    });

    it('says the chain-rule wait, with the count of tries the server keeps', async () => {
        const scan = vi.spyOn(productionApi, 'scan').mockRejectedValueOnce(DOWN);
        renderStation();
        scanBurst('0000000041');
        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();

        scan.mockRejectedValue(
            new ApiError(409, {
                detail: 'Попередній етап цього виробу ще не надійшов на сервер.',
                code: 'chain_wait',
                retry_after: 60,
                attempts: 2,
            }),
        );
        await act(async () => {
            await flushOutbox();
        });

        expect(
            await screen.findByText(
                'Чекає на попередній етап - спробує ще раз через 60 с (спроба 2)',
            ),
        ).toBeInTheDocument();
        expect(outboxState().rows).toHaveLength(1);
    });

    it('says to stop and call the foreman when the outbox is full', async () => {
        vi.spyOn(productionApi, 'scan').mockRejectedValue(DOWN);
        renderStation();
        // Down already, so every beep goes straight into the outbox.
        scanBurst('0000000041');
        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();
        const rows = Array.from({ length: OUTBOX_CAP - 1 }, (_, i) => ({
            ...outboxState().rows[0]!,
            client_id: `fill-${i}`,
        }));
        const idb = (await import('idb-keyval')) as unknown as { _store: Map<string, unknown> };
        idb._store.set('scan_outbox', [...outboxState().rows, ...rows]);
        const { loadOutbox } = await import('./scanOutbox');
        await act(async () => {
            await loadOutbox();
        });

        scanBurst('0000000058');

        // The count is grouped with a no-break space, which the matcher reads as a space.
        expect(await screen.findByText(OUTBOX_FULL.replace(/\s/g, ' '))).toBeInTheDocument();
        expect(outboxState().rows).toHaveLength(OUTBOX_CAP);
    });

    // «АУ-1»: the query library pauses a write while the browser says «offline»,
    // so the scan never reached the outbox and died with the page.
    it('keeps a scan made while the device itself is offline, with the minute of the beep («АУ-1»)', async () => {
        const scan = vi.spyOn(productionApi, 'scan').mockRejectedValue(DOWN);
        renderStation();
        onlineManager.setOnline(false);
        const before = Date.now();

        scanBurst('0000000041');

        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();
        const after = Date.now();
        expect(outboxState().rows).toHaveLength(1);
        const row = outboxState().rows[0]!;
        expect(row).toMatchObject({ serial: '0000000041', workplace_code: 'weld_1', kind: 'scan' });
        expect(Date.parse(row.scanned_at)).toBeGreaterThanOrEqual(before);
        expect(Date.parse(row.scanned_at)).toBeLessThanOrEqual(after);

        // The link is back: the same beep goes out once, under its own id and minute.
        scan.mockClear();
        scan.mockResolvedValue(makeScanResult('0000000041'));
        onlineManager.setOnline(true);
        await act(async () => {
            await flushOutbox();
        });
        expect(scan).toHaveBeenCalledTimes(1);
        expect(scan).toHaveBeenCalledWith(
            expect.objectContaining({ client_id: row.client_id, scanned_at: row.scanned_at }),
        );
        expect(outboxState().rows).toHaveLength(0);
    });
});
