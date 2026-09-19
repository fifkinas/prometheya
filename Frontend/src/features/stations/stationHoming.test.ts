import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
    REHOME_WINDOW_MS,
    STATION_CODE_KEY,
    readHomedCode,
    tableCodeFromScan,
    writeHomedCode,
} from './stationHoming';

/**
 * Which table a station PC stands at («О-4»).
 *
 * Everything here is pure or one localStorage key, which is why it is pinned
 * on its own: the screens that use it are hard to drive with a scanner burst,
 * and the rule that decides «sticker or serial» must not be discovered there.
 */

vi.mock('@/lib/log', () => ({
    log: { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() },
}));

beforeEach(() => {
    window.localStorage.clear();
});

describe('tableCodeFromScan', () => {
    it('reads the table code out of a sticker', () => {
        expect(tableCodeFromScan('https://svarog.net.ua/w/weld_1')).toBe('weld_1');
    });

    it('accepts the trailing slash a scanner or a browser may add', () => {
        expect(tableCodeFromScan('https://svarog.net.ua/w/sold_1/')).toBe('sold_1');
    });

    it('accepts a sticker printed before the plant had a name', () => {
        // The address and the name are the same plant; a sticker made in
        // August must not send a PC nowhere in September.
        expect(tableCodeFromScan('http://192.168.0.109/w/a1_1')).toBe('a1_1');
    });

    it('lower-cases the code, because the server reads it lower-cased', () => {
        expect(tableCodeFromScan('https://svarog.net.ua/w/WELD_1')).toBe('weld_1');
    });

    it('ignores the whitespace a wedge scanner leaves around a burst', () => {
        expect(tableCodeFromScan('  https://svarog.net.ua/w/weld_1  ')).toBe('weld_1');
    });

    it('is not fooled by a unit serial', () => {
        // This is the one that matters: a pack's label typed into the same
        // buffer must go on being a scan, not a request to move the PC.
        expect(tableCodeFromScan('0000000017')).toBeNull();
    });

    it('refuses a code longer than a table code can be', () => {
        expect(tableCodeFromScan('https://svarog.net.ua/w/abcdefghijklmnopq')).toBeNull();
    });

    it('refuses anything that is not exactly a table address', () => {
        expect(tableCodeFromScan('https://svarog.net.ua/w/weld_1/extra')).toBeNull();
        expect(tableCodeFromScan('https://svarog.net.ua/station/weld_1')).toBeNull();
        expect(tableCodeFromScan('svarog.net.ua/w/weld_1')).toBeNull();
        expect(tableCodeFromScan('https://svarog.net.ua/w/')).toBeNull();
        expect(tableCodeFromScan('')).toBeNull();
    });
});

describe('the code this PC was left on', () => {
    it('comes back after it is written', () => {
        writeHomedCode('weld_1');
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBe('weld_1');
        expect(readHomedCode()).toBe('weld_1');
    });

    it('is null on a PC that has never been told', () => {
        expect(readHomedCode()).toBeNull();
    });

    it('is null when the stored value is not a table code', () => {
        // A half-written profile would otherwise send the station to a URL
        // that no route matches, and the screen would be blank.
        window.localStorage.setItem(STATION_CODE_KEY, 'Зварювання 1');
        expect(readHomedCode()).toBeNull();
    });

    it('survives storage that refuses to answer', () => {
        vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
            throw new Error('SecurityError');
        });
        expect(readHomedCode()).toBeNull();
    });

    it('survives storage that refuses to write', () => {
        vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
            throw new Error('QuotaExceededError');
        });
        expect(() => writeHomedCode('weld_1')).not.toThrow();
    });
});

describe('the window a move gets', () => {
    it('is longer than the scanner’s own repeat filter', () => {
        // The confirming scan has to be a second, deliberate one; if this
        // window were shorter than 1.5 s the hook would drop it and the move
        // could never be confirmed.
        expect(REHOME_WINDOW_MS).toBeGreaterThan(1500);
    });
});
