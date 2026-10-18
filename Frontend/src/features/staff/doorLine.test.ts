import { describe, expect, it } from 'vitest';

import { doorLine, type Door } from './doorLine';

const door = (overrides: Partial<Door>): Door => ({
    status: 'active',
    since: null,
    face: null,
    error: null,
    ...overrides,
});

describe('doorLine («ХК-3»: the person card’s «Прохід» line)', () => {
    it('says since when the door is open and whether the portal has a face', () => {
        // 21:30 UTC on the 16th is already the 17th in Kyiv.
        expect(doorLine(door({ since: '2026-10-16T21:30:00+00:00', face: true }))).toBe(
            'Прохід: активний з 17.10.2026 · обличчя є',
        );
        expect(doorLine(door({ since: '2026-10-17T09:00:00+03:00', face: false }))).toBe(
            'Прохід: активний з 17.10.2026 · обличчя немає',
        );
        expect(doorLine(door({ since: '2026-10-17T09:00:00+03:00' }))).toBe(
            'Прохід: активний з 17.10.2026',
        );
    });

    it('says the day the door was taken', () => {
        expect(doorLine(door({ status: 'revoked', since: '2026-10-16T10:00:00+03:00' }))).toBe(
            'Прохід: доступ знято 16.10.2026',
        );
    });

    it('says a change is still owed', () => {
        expect(doorLine(door({ status: 'pending' }))).toBe('Прохід: очікує синхронізації');
    });

    it('carries the refusal’s sentence', () => {
        expect(doorLine(door({ status: 'failed', error: 'портал відхилив: ліміт плану' }))).toBe(
            'Прохід: помилка — портал відхилив: ліміт плану',
        );
    });

    it('says a leaver the portal no longer holds has no door, and owes nothing', () => {
        expect(doorLine(door({ status: 'gone' }))).toBe(
            'Прохід: у порталі запису немає — доступу немає',
        );
    });

    it('says the sync is switched off, not that the door is unset', () => {
        expect(doorLine(door({ status: 'off' }))).toBe('Прохід: синхронізацію вимкнено');
    });

    it('says a leaver’s door is still open while nobody can word the way to take it', () => {
        expect(doorLine(door({ status: 'revoke_waiting' }))).toBe(
            'Прохід: доступ ще не знято — спосіб визначить проба',
        );
    });

    it('draws nothing for a partner, a person with no record, or a state it does not know', () => {
        expect(doorLine(null)).toBeNull();
        expect(doorLine(undefined)).toBeNull();
        expect(doorLine(door({ status: 'quarantined' }))).toBeNull();
    });
});
