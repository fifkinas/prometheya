import * as idb from 'idb-keyval';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, NetworkError } from '@/api/client';
import { productionApi, type ScanBody, type ScanResult } from '@/api/production.api';

import {
    deliver,
    flushOutbox,
    loadOutbox,
    noteBeatAnswered,
    onOutboxAnswer,
    OUTBOX_CAP,
    OUTBOX_FULL,
    OUTBOX_KEY,
    outboxState,
    resetOutboxForTests,
    setOutboxBeat,
    startOutboxFlusher,
    FLUSH_EVERY_MS,
    type OutboxAnswer,
    type OutboxRow,
    type ScanWork,
} from './scanOutbox';
import { makeScanResult } from './stationFixtures';

vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());

const kept = (idb as unknown as { _store: Map<string, unknown> })._store;

const WORK = (serial: string): ScanWork => ({
    kind: 'scan',
    serial,
    workplace_code: 'weld_1',
    source: 'station',
});

const DOWN = new NetworkError("Помилка з'єднання з сервером. Перевірте підключення.");

function row(serial: string, patch: Partial<OutboxRow> = {}): OutboxRow {
    return {
        client_id: `id-${serial}`,
        serial,
        workplace_code: 'weld_1',
        kind: 'scan',
        source: 'station',
        scanned_at: '2026-10-31T11:02:00.000Z',
        enqueued_at: '2026-10-31T11:02:01.000Z',
        attempts: 1,
        next_try_at: 0,
        last_error: null,
        ...patch,
    };
}

async function holding(...rows: OutboxRow[]) {
    kept.set(OUTBOX_KEY, rows);
    await loadOutbox();
}

const serials = () => outboxState().rows.map((r) => r.serial);

let beat: ReturnType<typeof vi.fn<() => Promise<boolean>>>;

beforeEach(() => {
    kept.clear();
    beat = vi.fn(() => Promise.resolve(true));
    setOutboxBeat(beat);
});

afterEach(async () => {
    vi.useRealTimers();
    await resetOutboxForTests();
});

describe('deliver — what is kept («СК-20» D4)', () => {
    it('sends the beep with its record and returns the answer', async () => {
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000017'));

        const delivery = await deliver(WORK('0000000017'));

        expect(delivery.status).toBe('sent');
        const body = scan.mock.calls[0]![0];
        expect(body.client_id).toMatch(/^[0-9a-f-]{36}$/);
        expect(Date.parse(body.scanned_at ?? '')).not.toBeNaN();
        expect(Date.parse(body.sent_at ?? '')).not.toBeNaN();
        // No device id was registered with the beat: none is sent.
        expect(body.device_id).toBeUndefined();
        expect(outboxState().rows).toHaveLength(0);
    });

    it('names the beating device on every scan, live and replayed («СК-20c»)', async () => {
        setOutboxBeat(beat, 'page-0a1b2c3d');
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000018'));

        await deliver(WORK('0000000018'));
        await holding(row('0000000019'));
        await flushOutbox();

        expect(scan.mock.calls.map((call) => call[0].device_id)).toEqual([
            'page-0a1b2c3d',
            'page-0a1b2c3d',
        ]);
        // The beat gone, the id goes with it.
        setOutboxBeat(null, 'page-0a1b2c3d');
        await holding(row('0000000020'));
        await flushOutbox();
        expect(scan.mock.calls.at(-1)?.[0].device_id).toBeUndefined();
    });

    it('keeps a scan that got no answer, and says since when the server is down', async () => {
        vi.spyOn(productionApi, 'scan').mockRejectedValue(DOWN);

        const delivery = await deliver(WORK('0000000017'));

        expect(delivery.status).toBe('queued');
        expect(serials()).toEqual(['0000000017']);
        expect(kept.get(OUTBOX_KEY)).toHaveLength(1);
        expect(outboxState().downSince).not.toBeNull();
    });

    it.each([502, 503, 504, 500])(
        'keeps a scan answered %i — the server falling',
        async (status) => {
            vi.spyOn(productionApi, 'scan').mockRejectedValue(new ApiError(status, {}));

            expect((await deliver(WORK('0000000017'))).status).toBe('queued');
            expect(serials()).toEqual(['0000000017']);
        },
    );

    it.each([409, 400, 422, 429])('never keeps a %i — the server answered', async (status) => {
        const refusal = new ApiError(status, { detail: 'Виріб уже зварений о 10:02.' });
        vi.spyOn(productionApi, 'scan').mockRejectedValue(refusal);

        await expect(deliver(WORK('0000000017'))).rejects.toBe(refusal);
        expect(outboxState().rows).toHaveLength(0);
        expect(outboxState().downSince).toBeNull();
    });

    it('keeps the next beep at once while the server is down, without a request', async () => {
        const scan = vi.spyOn(productionApi, 'scan').mockRejectedValue(DOWN);
        await deliver(WORK('0000000017'));

        expect((await deliver(WORK('0000000025'))).status).toBe('queued');
        expect(scan).toHaveBeenCalledTimes(1);
        expect(serials()).toEqual(['0000000017', '0000000025']);
    });

    it('refuses the beep aloud at the cap, and drops nothing', async () => {
        await holding(
            ...Array.from({ length: OUTBOX_CAP }, (_, i) => row(String(i).padStart(10, '0'))),
        );
        vi.spyOn(productionApi, 'scan').mockRejectedValue(DOWN);

        await expect(deliver(WORK('9999999999'))).rejects.toThrow(OUTBOX_FULL);
        expect(outboxState().rows).toHaveLength(OUTBOX_CAP);
        expect(serials()).not.toContain('9999999999');
    });
});

describe('the flush («СК-20» D6)', () => {
    it('beats first and sends in the order the beeps were kept, one at a time', async () => {
        await holding(row('0000000017'), row('0000000025'), row('0000000033'));
        const order: string[] = [];
        beat.mockImplementation(() => {
            order.push('beat');
            return Promise.resolve(true);
        });
        vi.spyOn(productionApi, 'scan').mockImplementation((body: ScanBody) => {
            order.push(body.serial);
            return Promise.resolve(makeScanResult(body.serial));
        });

        await flushOutbox();

        expect(order).toEqual(['beat', '0000000017', '0000000025', '0000000033']);
        expect(outboxState().rows).toHaveLength(0);
        expect(kept.get(OUTBOX_KEY)).toEqual([]);
    });

    it('resends each row with its own id and bench time, and a fresh send time', async () => {
        await holding(row('0000000017'));
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000017'));

        await flushOutbox();

        expect(scan).toHaveBeenCalledWith(
            expect.objectContaining({
                client_id: 'id-0000000017',
                scanned_at: '2026-10-31T11:02:00.000Z',
                sent_at: expect.any(String) as unknown,
            }),
        );
    });

    it('sends nothing while the beat is not answered: the server is still down', async () => {
        await holding(row('0000000017'));
        beat.mockResolvedValue(false);
        const scan = vi.spyOn(productionApi, 'scan');

        await flushOutbox();

        expect(scan).not.toHaveBeenCalled();
        expect(serials()).toEqual(['0000000017']);
        expect(outboxState().downSince).not.toBeNull();
    });

    it('needs no extra beat when the last one was answered under a minute ago', async () => {
        await holding(row('0000000017'));
        noteBeatAnswered();
        vi.spyOn(productionApi, 'scan').mockResolvedValue(makeScanResult('0000000017'));

        await flushOutbox();

        expect(beat).not.toHaveBeenCalled();
        expect(outboxState().rows).toHaveLength(0);
    });

    it('beats again after a failure, however fresh the last beat was', async () => {
        noteBeatAnswered();
        vi.spyOn(productionApi, 'scan')
            .mockRejectedValueOnce(DOWN)
            .mockResolvedValue(makeScanResult('0000000017'));
        await deliver(WORK('0000000017'));

        await flushOutbox();

        expect(beat).toHaveBeenCalledOnce();
        expect(outboxState().rows).toHaveLength(0);
        expect(outboxState().downSince).toBeNull();
    });

    it('stops at the first unanswered row and keeps the rest in their order', async () => {
        await holding(row('0000000017'), row('0000000025'), row('0000000033'));
        vi.spyOn(productionApi, 'scan')
            .mockResolvedValueOnce(makeScanResult('0000000017'))
            .mockRejectedValueOnce(new ApiError(502, {}));

        await flushOutbox();

        expect(serials()).toEqual(['0000000025', '0000000033']);
        expect(outboxState().rows[0]!.attempts).toBe(2);
    });

    it('skips a row whose next try is still ahead without moving it', async () => {
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(new Date('2026-10-31T11:05:00Z'));
        await holding(row('0000000017', { next_try_at: Date.now() + 30_000 }), row('0000000025'));
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000025'));

        await flushOutbox();

        expect(scan).toHaveBeenCalledOnce();
        expect(scan.mock.calls[0]![0].serial).toBe('0000000025');
        expect(serials()).toEqual(['0000000017']);
    });

    it('turns a replayed answer into the scan taken, with the time it was sent', async () => {
        await holding(row('0000000017'));
        const replayed: ScanResult = {
            ...makeScanResult('0000000017'),
            replayed: true,
            time_corrected: false,
            queued_seconds: 120,
            drift_seconds: 0,
        };
        vi.spyOn(productionApi, 'scan').mockResolvedValue(replayed);
        const answers: OutboxAnswer[] = [];
        onOutboxAnswer((answer) => answers.push(answer));

        await flushOutbox();

        expect(answers).toHaveLength(1);
        expect(answers[0]).toMatchObject({ kind: 'sent', result: replayed });
    });

    it('answers the printer test label as a diagnostic, live and replayed, and keeps nothing («Р-27p»)', async () => {
        const word = 'Сканер працює. Це тестова етикетка принтера — виробу за нею немає.';
        vi.spyOn(productionApi, 'scan').mockResolvedValue({ diagnostic: true, detail: word });

        expect(await deliver(WORK('0000000000'))).toEqual({ status: 'diagnostic', detail: word });
        expect(outboxState().rows).toHaveLength(0);

        await holding(row('0000000000'));
        const answers: OutboxAnswer[] = [];
        onOutboxAnswer((answer) => answers.push(answer));
        await flushOutbox();

        expect(answers).toHaveLength(1);
        expect(answers[0]).toMatchObject({ kind: 'diagnostic', detail: word });
        expect(outboxState().rows).toHaveLength(0);
        expect(outboxState().refused).toHaveLength(0);
    });

    it('drops a refused row, says the refusal, and goes on to the next', async () => {
        await holding(row('0000000017'), row('0000000025'));
        const sentence = 'Цей виріб ще не зварений — відправте його на зварювання.';
        vi.spyOn(productionApi, 'scan')
            .mockRejectedValueOnce(new ApiError(409, { detail: sentence, replayed: true }))
            .mockResolvedValue(makeScanResult('0000000025'));
        const answers: OutboxAnswer[] = [];
        onOutboxAnswer((answer) => answers.push(answer));

        await flushOutbox();

        expect(answers.map((a) => a.kind)).toEqual(['refused', 'sent']);
        expect(answers[0]).toMatchObject({ kind: 'refused', message: sentence });
        expect(outboxState().rows).toHaveLength(0);
        expect(outboxState().refused[0]).toMatchObject({ serial: '0000000017', message: sentence });
    });

    it('keeps a chain-wait row for the time the server names, with its count', async () => {
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(new Date('2026-10-31T11:05:00Z'));
        await holding(row('0000000017'));
        vi.spyOn(productionApi, 'scan').mockRejectedValue(
            new ApiError(409, {
                detail: 'Попередній етап цього виробу ще не надійшов на сервер.',
                code: 'chain_wait',
                retry_after: 60,
                attempts: 3,
            }),
        );
        const answers: OutboxAnswer[] = [];
        onOutboxAnswer((answer) => answers.push(answer));

        await flushOutbox();

        const [waiting] = outboxState().rows;
        expect(waiting).toMatchObject({ serial: '0000000017', chain_attempts: 3 });
        expect(waiting!.next_try_at).toBe(Date.now() + 60_000);
        expect(answers.map((a) => a.kind)).toEqual(['waiting']);
    });

    it('keeps a row the rate limit turned away: the server never looked at it', async () => {
        await holding(row('0000000017'), row('0000000025'));
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockRejectedValue(new ApiError(429, { detail: 'Забагато запитів.' }));

        await flushOutbox();

        expect(scan).toHaveBeenCalledOnce();
        expect(serials()).toEqual(['0000000017', '0000000025']);
    });

    it('survives a reload: a new page reads the rows the last one kept', async () => {
        vi.spyOn(productionApi, 'scan').mockRejectedValue(DOWN);
        await deliver(WORK('0000000017'));
        await resetOutboxForTests({ keepStorage: true });
        expect(outboxState().rows).toHaveLength(0);

        await loadOutbox();

        expect(serials()).toEqual(['0000000017']);
    });

    it('flushes every 10 s while rows wait, from one flusher however many start it', async () => {
        vi.useFakeTimers();
        await holding(row('0000000017'));
        const scan = vi.spyOn(productionApi, 'scan').mockRejectedValue(DOWN);

        const stopA = startOutboxFlusher();
        const stopB = startOutboxFlusher();
        await vi.advanceTimersByTimeAsync(0);
        expect(scan).toHaveBeenCalledTimes(1);

        await vi.advanceTimersByTimeAsync(FLUSH_EVERY_MS);
        expect(scan).toHaveBeenCalledTimes(2);

        stopA();
        await vi.advanceTimersByTimeAsync(FLUSH_EVERY_MS);
        expect(scan).toHaveBeenCalledTimes(3);

        stopB();
        await vi.advanceTimersByTimeAsync(FLUSH_EVERY_MS * 3);
        expect(scan).toHaveBeenCalledTimes(3);
    });
});
