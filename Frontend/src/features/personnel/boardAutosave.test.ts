import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PersonnelBoard, PersonnelItem } from '@/api/personnel.api';
import {
    AUTOSAVE_DEBOUNCE_MS,
    AUTOSAVE_MIN_GAP_MS,
    createAutosave,
    type SaveStatus,
} from './boardAutosave';

const card = (id: string, x = 0): PersonnelItem => ({
    id,
    kind: 'person',
    x,
    y: 0,
    w: 160,
    h: 80,
    z: 1,
    payload: { worker_id: 1 },
});

const answer = (version: number, items: PersonnelItem[]): PersonnelBoard => ({
    key: 'personnel',
    version,
    items,
    updated_by_name: 'Директор',
    updated_at: '2026-10-09T05:00:00+00:00',
});

class Stale extends Error {}

function harness() {
    const statuses: SaveStatus['kind'][] = [];
    const saved: PersonnelBoard[] = [];
    const save = vi.fn((version: number, items: PersonnelItem[]) =>
        Promise.resolve(answer(version + 1, items)),
    );
    const autosave = createAutosave({
        save,
        onSaved: (board) => saved.push(board),
        onStatus: (status) => statuses.push(status.kind),
        isStale: (error) => error instanceof Stale,
    });
    return { autosave, save, statuses, saved };
}

beforeEach(() => {
    vi.useFakeTimers();
});

afterEach(() => {
    vi.useRealTimers();
});

describe('the board autosave', () => {
    it('sends a burst of changes once, a moment after the last', async () => {
        const { autosave, save } = harness();
        autosave.change([card('a')], 0);
        await vi.advanceTimersByTimeAsync(500);
        autosave.change([card('a', 20)], 0);
        await vi.advanceTimersByTimeAsync(500);
        autosave.change([card('a', 40)], 0);

        await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS - 1);
        expect(save).not.toHaveBeenCalled();
        await vi.advanceTimersByTimeAsync(1);

        expect(save).toHaveBeenCalledTimes(1);
        expect(save).toHaveBeenCalledWith(0, [card('a', 40)]);
    });

    it('draws the next save over the version the last one answered with', async () => {
        const { autosave, save } = harness();
        autosave.change([card('a')], 4);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_MIN_GAP_MS);
        // The page still says 4; the server said 5, and 5 is what goes.
        autosave.change([card('a', 20)], 4);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_MIN_GAP_MS);

        expect(save.mock.calls.map(([version]) => version)).toEqual([4, 5]);
    });

    it('never sends two saves closer than the gap', async () => {
        const { autosave, save } = harness();
        autosave.change([card('a')], 0);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);
        expect(save).toHaveBeenCalledTimes(1);

        autosave.change([card('a', 20)], 1);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);
        // 1,5 s after the first save: the gap is 3 s.
        expect(save).toHaveBeenCalledTimes(1);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_MIN_GAP_MS - AUTOSAVE_DEBOUNCE_MS);
        expect(save).toHaveBeenCalledTimes(2);
    });

    it('queues exactly one more save for changes made while one is on the wire', async () => {
        const { autosave, save } = harness();
        let release: (board: PersonnelBoard) => void = () => undefined;
        save.mockImplementationOnce(
            () =>
                new Promise<PersonnelBoard>((resolve) => {
                    release = resolve;
                }),
        );
        autosave.change([card('a')], 0);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);
        expect(save).toHaveBeenCalledTimes(1);

        autosave.change([card('a', 20)], 0);
        autosave.change([card('a', 40)], 0);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_MIN_GAP_MS * 2);
        // Still on the wire: nothing else went.
        expect(save).toHaveBeenCalledTimes(1);

        release(answer(1, [card('a')]));
        await vi.advanceTimersByTimeAsync(AUTOSAVE_MIN_GAP_MS);

        expect(save).toHaveBeenCalledTimes(2);
        expect(save).toHaveBeenLastCalledWith(1, [card('a', 40)]);
    });

    it('says «clean» once the server holds everything', async () => {
        const { autosave, statuses } = harness();
        autosave.change([card('a')], 0);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);

        expect(statuses.at(-1)).toBe('clean');
    });

    it('stops at a newer board and starts again when it is loaded', async () => {
        const { autosave, save, statuses } = harness();
        save.mockRejectedValueOnce(new Stale('newer'));
        autosave.change([card('a')], 0);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);
        expect(statuses.at(-1)).toBe('stale');

        autosave.change([card('a', 20)], 0);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_MIN_GAP_MS * 2);
        expect(save).toHaveBeenCalledTimes(1);

        autosave.load(answer(7, []));
        autosave.change([card('b')], 7);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_MIN_GAP_MS);
        expect(save).toHaveBeenCalledTimes(2);
        expect(save).toHaveBeenLastCalledWith(7, [card('b')]);
    });

    it('waits for the person after any other refusal, and retries on the next change', async () => {
        const { autosave, save, statuses } = harness();
        save.mockRejectedValueOnce(new Error('offline'));
        autosave.change([card('a')], 0);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);
        expect(statuses.at(-1)).toBe('failed');

        await vi.advanceTimersByTimeAsync(AUTOSAVE_MIN_GAP_MS * 3);
        expect(save).toHaveBeenCalledTimes(1);

        autosave.change([card('a', 20)], 0);
        await vi.advanceTimersByTimeAsync(AUTOSAVE_MIN_GAP_MS);
        expect(save).toHaveBeenCalledTimes(2);
        expect(save).toHaveBeenLastCalledWith(0, [card('a', 20)]);
    });

    it('sends at once on flush, and not at all with nothing waiting', async () => {
        const { autosave, save } = harness();
        autosave.flush();
        await vi.advanceTimersByTimeAsync(0);
        expect(save).not.toHaveBeenCalled();

        autosave.change([card('a')], 0);
        autosave.flush();
        await vi.advanceTimersByTimeAsync(0);
        expect(save).toHaveBeenCalledTimes(1);
    });
});
