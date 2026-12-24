import { onlineManager, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, NetworkError } from '@/api/client';
import { productionApi, StationViewSchema } from '@/api/production.api';
import PackingStation from './PackingStation';
import { QUEUED_TEXT } from './outboxWords';
import { outboxState, resetOutboxForTests } from './scanOutbox';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';
import { tableDayText } from './stationDayText';

// «СК-20»: jsdom has no IndexedDB; the outbox keeps its rows in a map here.
vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());

afterEach(() => {
    onlineManager.setOnline(true);
    return resetOutboxForTests();
});

/** A scanner's burst at whatever holds the focus, the way a wedge scanner types. */
function scanBurst(serial: string) {
    for (const key of serial) fireEvent.keyDown(document.body, { key });
    fireEvent.keyDown(document.body, { key: 'Enter' });
}

const PACKING_VIEW = makeStationView(
    { code: 'pack_1', station_kind: 'packing', label_uk: 'Пакування 1' },
    {
        today: {
            printed: 0,
            assembled: 0,
            welded: 0,
            soldered: 0,
            tested_ok: 0,
            tested_defect: 0,
            packed: 7,
        },
    },
);

function renderStation(view = PACKING_VIEW) {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <PackingStation code="pack_1" view={view} />
        </QueryClientProvider>,
    );
}

describe('PackingStation («ЗВ-3»)', () => {
    it('counts the packs packed today and offers no «Брак», no label and no serial field', () => {
        renderStation();

        expect(screen.getByText('Упаковано на цьому столі сьогодні')).toBeInTheDocument();
        expect(screen.getByText('7')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Брак' })).not.toBeInTheDocument();
        expect(screen.queryByText('Надруковано етикеток сьогодні')).not.toBeInTheDocument();
        expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    });

    it('posts a scanned serial from the packing table', async () => {
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000017'));
        renderStation();

        scanBurst('0000000017');

        expect(await screen.findByText('№ 17')).toBeInTheDocument();
        expect(scan).toHaveBeenCalledWith(
            expect.objectContaining({ serial: '0000000017', workplace_code: 'pack_1' }),
        );
    });

    it('says the server refusal of a pack that has not passed «ВТК» in its own words', async () => {
        const sentence = 'Цей виріб ще не пройшов ВТК — спершу ВТК, потім пакування.';
        vi.spyOn(productionApi, 'scan').mockRejectedValue(new ApiError(409, { detail: sentence }));
        renderStation();

        scanBurst('0000000025');

        expect(await screen.findByText(sentence)).toBeInTheDocument();
    });

    // «АУ-1»: the query library pauses a write while the browser says «offline»,
    // so the scan never reached the outbox and died with the page.
    it('keeps a scan made while the device itself is offline («АУ-1»)', async () => {
        vi.spyOn(productionApi, 'scan').mockRejectedValue(
            new NetworkError("Помилка з'єднання з сервером. Перевірте підключення."),
        );
        renderStation();
        onlineManager.setOnline(false);

        scanBurst('0000000041');

        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();
        expect(outboxState().rows).toEqual([
            expect.objectContaining({
                serial: '0000000041',
                workplace_code: 'pack_1',
                kind: 'scan',
                client_id: expect.any(String) as unknown,
                scanned_at: expect.any(String) as unknown,
            }),
        ]);
    });

    it('reads a station answer from an older server without the packed count', () => {
        const old = StationViewSchema.parse(makeStationView());
        expect(old.today.packed).toBeUndefined();
        expect(tableDayText({ ...PACKING_VIEW, today: old.today })).toBe('0 упаковано');
        expect(tableDayText(PACKING_VIEW)).toBe('7 упаковано');
    });
});
