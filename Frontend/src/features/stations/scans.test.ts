import { describe, expect, it } from 'vitest';

import { classifyScan } from './scans';

/** «Т-2a»: one decision for every station kind about what a burst is. */
describe('classifyScan', () => {
    it('reads ten digits as a unit serial, trimmed', () => {
        expect(classifyScan(' 0000000018\n')).toEqual({ kind: 'serial', serial: '0000000018' });
    });

    it('reads a table sticker on any host as the table, lower-cased', () => {
        expect(classifyScan('https://svarog.net.ua/w/WELD_1')).toEqual({
            kind: 'table',
            code: 'weld_1',
        });
        expect(classifyScan('http://192.168.0.109/w/1_1/')).toEqual({ kind: 'table', code: '1_1' });
    });

    it('leaves everything else to the server, which names the repair', () => {
        expect(classifyScan('https://svarog.net.ua/?session=abc')).toEqual({
            kind: 'other',
            text: 'https://svarog.net.ua/?session=abc',
        });
        expect(classifyScan('123456789').kind).toBe('other');
        expect(classifyScan('12345678901').kind).toBe('other');
    });
});
