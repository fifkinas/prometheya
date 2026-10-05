import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
    BURSTS_QUEUED,
    WEDGE_IDLE_MS,
    putBackBursts,
    startWedgeMeter,
    takeBursts,
} from './wedgeMeter';

const T0 = Date.parse('2026-10-05T09:00:00Z');
let stop: () => void;

function press(key: string, target: EventTarget = document.body): void {
    target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
}

/** A scanner burst: each key `gap` ms after the previous, Enter `gap` ms after the last. */
function scan(text: string, gap = 5): void {
    for (const ch of text) {
        press(ch);
        vi.advanceTimersByTime(gap);
    }
    press('Enter');
}

beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(T0);
    stop = startWedgeMeter();
});

afterEach(() => {
    stop();
    vi.useRealTimers();
    document.body.replaceChildren();
});

describe('wedgeMeter', () => {
    it('keeps the length, the slowest pause, the moment and the shape — never the text', () => {
        scan('0000000017');
        expect(takeBursts()).toEqual([{ len: 10, max_gap_ms: 5, at: T0 + 50, shape: 'serial' }]);
        expect(takeBursts()).toEqual([]);
    });

    it('hears a burst too slow for the scan hook, which drops it without a word', () => {
        scan('0000000017', 150);
        expect(takeBursts()).toEqual([
            expect.objectContaining({ len: 10, max_gap_ms: 150, shape: 'serial' }),
        ]);
    });

    it('counts the pause before Enter, as the hook does', () => {
        for (const ch of '0000000017') {
            press(ch);
            vi.advanceTimersByTime(5);
        }
        vi.advanceTimersByTime(295);
        press('Enter');
        expect(takeBursts()[0]?.max_gap_ms).toBe(300);
    });

    it('names a badge, a table sticker and anything else by shape', () => {
        scan('1234567890123456789012345');
        scan('https://svarog.net.ua/w/1_1');
        scan('12345');
        expect(takeBursts().map((b) => b.shape)).toEqual(['badge', 'table', 'other']);
    });

    it('starts over after a second of silence', () => {
        press('9');
        vi.advanceTimersByTime(WEDGE_IDLE_MS + 1);
        scan('0000000017');
        expect(takeBursts()).toEqual([expect.objectContaining({ len: 10, max_gap_ms: 5 })]);
    });

    it('leaves alone what the person types into a field', () => {
        const field = document.createElement('input');
        document.body.append(field);
        for (const ch of '123456') press(ch, field);
        press('Enter', field);
        expect(takeBursts()).toEqual([]);
    });

    it('records nothing for an Enter on its own', () => {
        press('Enter');
        expect(takeBursts()).toEqual([]);
    });

    it('keeps the newest bursts when a jammed trigger overflows the queue', () => {
        for (let i = 0; i < BURSTS_QUEUED + 5; i += 1) scan('0000000017');
        const taken = takeBursts();
        expect(taken).toHaveLength(BURSTS_QUEUED);
        expect(taken[0]?.at).toBe(T0 + 5 * 50 + 50);
    });

    it('puts a failed beat’s bursts back ahead of the new ones', () => {
        scan('0000000017');
        const first = takeBursts();
        scan('12345');
        putBackBursts(first);
        expect(takeBursts().map((b) => b.shape)).toEqual(['serial', 'other']);
    });

    it('listens once for two users and stops with the last', () => {
        const stopSecond = startWedgeMeter();
        scan('0000000017');
        expect(takeBursts()).toHaveLength(1);
        stopSecond();
        scan('0000000017');
        expect(takeBursts()).toHaveLength(1);
        stop();
        scan('0000000017');
        expect(takeBursts()).toEqual([]);
        stop = startWedgeMeter();
    });
});
