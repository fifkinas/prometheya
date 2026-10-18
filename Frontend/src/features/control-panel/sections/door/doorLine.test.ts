import { describe, expect, it } from 'vitest';

import type { Presence } from '@/api/door.api';
import { doorLine, duration, markWords, NO_EVENTS } from './doorLine';

const day = (over: Partial<Presence>): Presence => ({
    day: '2026-10-16',
    // 07:52 and 17:48 in Kyiv (UTC+3 in October).
    first_in: '2026-10-16T04:52:00Z',
    last_out: '2026-10-16T14:48:00Z',
    events_count: 4,
    span_minutes: 596,
    break_minutes: 70,
    net_minutes: 526,
    status: 'closed',
    ...over,
});

describe('doorLine («ХК-6»: the four wordings)', () => {
    it('says a closed day with its span, breaks and net time', () => {
        expect(doorLine(day({}))).toBe(
            '07:52 → 17:48 · 9 г 56 хв · перерви 1 г 10 хв · чисто 8 г 46 хв',
        );
    });

    it('says a person still inside', () => {
        expect(
            doorLine(
                day({ status: 'at_work', last_out: null, span_minutes: null, net_minutes: null }),
            ),
        ).toBe('прийшов 07:52, ще на заводі');
    });

    it('says a past day with no exit', () => {
        expect(
            doorLine(
                day({ status: 'no_exit', last_out: null, span_minutes: null, net_minutes: null }),
            ),
        ).toBe('07:52, виходу немає');
    });

    it('says a day without events', () => {
        expect(doorLine(null)).toBe(NO_EVENTS);
        expect(NO_EVENTS).toBe('подій немає');
    });

    it('reads the clock in Kyiv whatever the zone of the string', () => {
        expect(doorLine(day({ first_in: '2026-10-16T07:52:00+03:00' }))).toMatch(/^07:52 → /);
    });
});

describe('duration and markWords', () => {
    it('drops the empty half of a duration', () => {
        expect(duration(480)).toBe('8 г');
        expect(duration(45)).toBe('45 хв');
        expect(duration(0)).toBe('0 хв');
        expect(duration(null)).toBe('—');
    });

    it('says the foreman’s mark beside the door', () => {
        expect(markWords({ is_present: true, hours: 9, minutes: 0, absence_reason: null })).toBe(
            'відм. 9 г',
        );
        expect(markWords({ is_present: false, hours: 0, minutes: 0, absence_reason: 'sick' })).toBe(
            'Лікарняний',
        );
        expect(markWords(null)).toBe('—');
    });
});
