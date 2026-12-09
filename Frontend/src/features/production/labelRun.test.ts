import { describe, expect, it } from 'vitest';

import {
    canReprintFrom,
    fateWord,
    rangeAfter,
    rangeLabels,
    rangeLine,
    tapRange,
} from './labelRun';
import { makeLabelRun, runSerial } from './labelRunFixtures';

/** «ДР-4»: the picker's words and ranges, read from the server's marks. */

function doneRun(pickable: boolean[]) {
    const run = makeLabelRun(
        pickable.map(() => 'printed'),
        { state: 'done' },
    );
    run.labels.forEach((label, i) => {
        label.pickable = pickable[i];
        label.scanned = !pickable[i];
    });
    return run;
}

describe('«Вийшли не всі» in words', () => {
    it('a tap picks one label, a second tap everything between, a third starts again', () => {
        const one = tapRange(null, runSerial(4));
        expect(one).toEqual({ first: runSerial(4), last: runSerial(4) });
        const two = tapRange(one, runSerial(2));
        expect(two).toEqual({ first: runSerial(4), last: runSerial(2) });
        expect(tapRange(two, runSerial(3))).toEqual({ first: runSerial(3), last: runSerial(3) });
    });

    it('a range counts only the labels that can be picked, whichever way round', () => {
        const run = doneRun([true, true, false, true, true]);
        const range = { first: runSerial(5), last: runSerial(2) };

        expect(rangeLabels(run, range).map((l) => l.serial)).toEqual([
            runSerial(2),
            runSerial(4),
            runSerial(5),
        ]);
        expect(rangeLine(run, range)).toBe('З № 6232 по № 6235 — 3 наклейки');
        expect(rangeLine(run, { first: runSerial(2), last: runSerial(2) })).toBe(
            '№ 6232 — 1 наклейка',
        );
        expect(rangeLine(run, null)).toBeNull();
    });

    it('the scan of the last whole label starts the range after it, to the last pickable', () => {
        const run = doneRun([false, false, true, true, true]);

        expect(rangeAfter(run, runSerial(3))).toEqual({
            range: { first: runSerial(4), last: runSerial(5) },
            problem: null,
        });
        expect(rangeAfter(run, runSerial(5)).problem).toBe(
            'Після № 6235 немає наклейок, які можна надрукувати ще раз.',
        );
        expect(rangeAfter(run, '0000009999').problem).toMatch(/немає в цьому запуску/);
    });

    it('a scanned label says when it was scanned; a run still printing offers nothing', () => {
        const run = doneRun([false, true]);
        run.labels[0]!.scanned_at = '2026-11-27T10:51:00+02:00';

        expect(fateWord(run.labels[0]!, 'ack').text).toBe('відскановано о 10:51 — наклейка є');
        expect(fateWord(run.labels[1]!, 'ack').text).toBe('надруковано');
        expect(canReprintFrom(run)).toBe(true);
        expect(canReprintFrom({ ...run, state: 'printing' })).toBe(false);
        expect(canReprintFrom(doneRun([false, false]))).toBe(false);
    });
});
