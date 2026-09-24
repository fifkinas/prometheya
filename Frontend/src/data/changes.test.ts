import { describe, expect, it } from 'vitest';

import { CHANGES, unseenChanges, type ChangeEntry } from './changes';

const at = (entry: ChangeEntry) => Date.parse(entry.published_at);

describe('CHANGES — the «Нововведення» entries («Р-24»)', () => {
    it('carries a date with its offset on every entry, never one ahead of the clock', () => {
        for (const entry of CHANGES) {
            expect(entry.published_at).toMatch(
                /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$/,
            );
            expect(Number.isNaN(at(entry))).toBe(false);
            // A future date would stay hidden until then from whoever read the
            // list before it — see the module docstring.
            expect(at(entry)).toBeLessThanOrEqual(Date.now());
        }
    });

    it('is appended in time order, so a new entry is always newer than a read', () => {
        for (let i = 1; i < CHANGES.length; i += 1) {
            expect(at(CHANGES[i]!)).toBeGreaterThanOrEqual(at(CHANGES[i - 1]!));
        }
    });

    it('says each change once, in a sentence', () => {
        const texts = CHANGES.map((entry) => entry.text);
        expect(new Set(texts).size).toBe(texts.length);
        for (const text of texts) {
            expect(text.trim()).toBe(text);
            expect(text.length).toBeGreaterThan(10);
        }
    });
});

describe('unseenChanges', () => {
    const entries: ChangeEntry[] = [
        { published_at: '2026-09-20T10:00:00+03:00', text: 'a' },
        { published_at: '2026-09-22T10:00:00+03:00', text: 'b' },
        { published_at: '2026-09-22T10:00:00+03:00', text: 'c' },
    ];

    it('shows everything, newest first, to somebody who never read the list', () => {
        expect(unseenChanges(null, entries).map((entry) => entry.text)).toEqual(['b', 'c', 'a']);
    });

    it('hides the entry the stamp names and everything older', () => {
        expect(unseenChanges('2026-09-20T07:00:00Z', entries).map((e) => e.text)).toEqual([
            'b',
            'c',
        ]);
        expect(unseenChanges('2026-09-22T07:00:00Z', entries)).toEqual([]);
    });

    it('reads the UTC stamp the server writes against entries written in Kyiv time', () => {
        expect(unseenChanges('2026-09-22T06:59:59+00:00', entries).map((e) => e.text)).toEqual([
            'b',
            'c',
        ]);
    });
});
