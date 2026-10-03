import { describe, expect, it } from 'vitest';

import { classifyScan, isStationGesture } from './scans';

const BADGE = '4821930475610293847561029';

/** «Т-2a»: one decision for every station kind about what a burst is. */
describe('classifyScan', () => {
    it('reads ten digits as a unit serial, trimmed', () => {
        expect(classifyScan(' 0000000018\n')).toEqual({ kind: 'serial', serial: '0000000018' });
    });

    it('reads twenty-five digits as a badge, trimmed («Т-1»)', () => {
        expect(classifyScan(` ${BADGE}\n`)).toEqual({ kind: 'badge', code: BADGE });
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
        // One digit short or long of a badge is neither a badge nor a serial.
        expect(classifyScan(BADGE.slice(1)).kind).toBe('other');
        expect(classifyScan(`${BADGE}7`).kind).toBe('other');
    });
});

describe('isStationGesture', () => {
    it('is true for the bursts the header answers: a table sticker and a badge', () => {
        expect(isStationGesture('https://svarog.net.ua/w/1_1')).toBe(true);
        expect(isStationGesture(BADGE)).toBe(true);
    });

    it('is false for a unit serial and for anything the server should refuse', () => {
        expect(isStationGesture('0000000018')).toBe(false);
        expect(isStationGesture('garbage')).toBe(false);
    });
});
