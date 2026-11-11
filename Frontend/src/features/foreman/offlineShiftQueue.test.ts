/**
 * The one module that writes `pending_shifts` («СК-43»).
 *
 * The shape on disk is what the plant's tablets already hold — an array of
 * reports — so the tests seed it directly, the way a report queued before
 * this module existed would sit there.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as idb from 'idb-keyval';

import type { SyncShiftPayload } from '@/types';

import { enqueue, onQueueChange, readQueue, removeSent } from './offlineShiftQueue';

vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());

const idbStore = (idb as unknown as { _store: Map<string, unknown> })._store;

const report = (date: string, foremanCode = 'F-1'): SyncShiftPayload => ({
    shift_date: date,
    foreman_code: foremanCode,
    attendances: [],
    work_logs: [],
});

beforeEach(() => {
    idbStore.clear();
    vi.mocked(idb.set).mockClear();
    vi.mocked(idb.update).mockClear();
});

describe('the queue', () => {
    it('enqueue appends to what is already waiting', async () => {
        idbStore.set('pending_shifts', [report('2026-08-09', 'F-0')]);

        await enqueue(report('2026-08-10'));

        expect(idbStore.get('pending_shifts')).toEqual([
            report('2026-08-09', 'F-0'),
            report('2026-08-10'),
        ]);
    });

    it('a report queued while another is being sent survives', async () => {
        // The replay's own steps, interleaved with a close: read, send (the
        // await), a close queues a report meanwhile, then the sent one goes.
        idbStore.set('pending_shifts', [report('2026-08-09')]);
        const [sending] = await readQueue();

        await enqueue(report('2026-08-10'));
        await removeSent(sending!);

        expect(idbStore.get('pending_shifts')).toEqual([report('2026-08-10')]);
    });

    it('removeSent takes one of two equal entries, not both', async () => {
        idbStore.set('pending_shifts', [report('2026-08-10'), report('2026-08-10')]);

        await removeSent(report('2026-08-10'));

        expect(idbStore.get('pending_shifts')).toEqual([report('2026-08-10')]);
    });

    it('removeSent leaves the list alone when the report is not in it', async () => {
        idbStore.set('pending_shifts', [report('2026-08-09')]);

        await removeSent(report('2026-08-10'));

        expect(idbStore.get('pending_shifts')).toEqual([report('2026-08-09')]);
    });

    it('a stored value that is not an array reads empty and a read does not overwrite it', async () => {
        idbStore.set('pending_shifts', { broken: true });

        expect(await readQueue()).toEqual([]);
        expect(idbStore.get('pending_shifts')).toEqual({ broken: true });
        expect(idb.set).not.toHaveBeenCalled();
        expect(idb.update).not.toHaveBeenCalled();

        await removeSent(report('2026-08-10'));
        expect(idbStore.get('pending_shifts')).toEqual({ broken: true });
    });

    it('an empty device reads empty', async () => {
        expect(await readQueue()).toEqual([]);
    });

    it('every write tells the listeners, and an unsubscribed one hears nothing', async () => {
        const heard = vi.fn();
        const stop = onQueueChange(heard);

        await enqueue(report('2026-08-10'));
        await removeSent(report('2026-08-10'));
        expect(heard).toHaveBeenCalledTimes(2);

        stop();
        await enqueue(report('2026-08-11'));
        expect(heard).toHaveBeenCalledTimes(2);
    });
});
