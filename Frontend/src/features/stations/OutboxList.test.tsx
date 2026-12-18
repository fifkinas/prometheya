import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import * as idb from 'idb-keyval';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { productionApi } from '@/api/production.api';

import OutboxList from './OutboxList';
import {
    flushOutbox,
    loadOutbox,
    OUTBOX_KEY,
    resetOutboxForTests,
    setOutboxBeat,
    type OutboxRow,
} from './scanOutbox';
import { makeScanResult } from './stationFixtures';

vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());

const store = (idb as unknown as { _store: Map<string, unknown> })._store;

function row(i: number): OutboxRow {
    return {
        client_id: `id-${i}`,
        serial: String(i).padStart(10, '0'),
        workplace_code: 'weld_1',
        kind: 'scan',
        source: 'station',
        scanned_at: '2026-12-18T10:00:00.000Z',
        enqueued_at: '2026-12-18T10:00:01.000Z',
        attempts: 1,
        next_try_at: 0,
        last_error: null,
    };
}

beforeEach(() => {
    store.clear();
    setOutboxBeat(() => Promise.resolve(true));
});

afterEach(async () => {
    vi.restoreAllMocks();
    await resetOutboxForTests();
});

describe('OutboxList after a replay with mixed answers («СК-56», P-236a D5)', () => {
    it('sums the drain, lists every refused row, and forgets them on «Прочитано»', async () => {
        store.set(
            OUTBOX_KEY,
            Array.from({ length: 9 }, (_, i) => row(i)),
        );
        await act(async () => {
            await loadOutbox();
        });
        const scan = vi.spyOn(productionApi, 'scan');
        for (let i = 0; i < 9; i += 1) {
            if (i % 3 === 0) {
                scan.mockRejectedValueOnce(new ApiError(409, { detail: 'Виріб уже зварений.' }));
            } else {
                scan.mockResolvedValueOnce(makeScanResult(row(i).serial));
            }
        }
        render(<OutboxList />);

        await act(async () => {
            await flushOutbox();
        });

        expect(screen.getByTestId('outbox-replay')).toHaveTextContent(
            'Відправлено з черги: прийнято 6, відхилено 3',
        );
        expect(screen.getAllByText(/не прийнято/)).toHaveLength(3);

        await userEvent.click(screen.getByRole('button', { name: 'Прочитано' }));

        expect(screen.queryByTestId('outbox-replay')).not.toBeInTheDocument();
        expect(screen.queryByText(/не прийнято/)).not.toBeInTheDocument();
    });
});
