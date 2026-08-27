import { describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import ConflictBand from './ConflictBand';
import { collectConflicts, conflictKind } from '@/features/control-panel/sections/director.utils';
import type { LiveAttendanceMark, LiveAttendanceRow } from '@/api/director.api';
import { expectNoA11yViolations } from '@/test/a11y';

const mark = (over: Partial<LiveAttendanceMark> = {}): LiveAttendanceMark => ({
    att_id: 1,
    foreman: 'Бражник Станіслав',
    is_present: true,
    hours: 9,
    minutes: 0,
    live_hours: 9,
    live_minutes: 0,
    ...over,
});

const row = (
    workerId: number,
    name: string,
    marks: LiveAttendanceMark[],
    hasConflict = true,
): LiveAttendanceRow => ({
    worker_id: workerId,
    worker_name: name,
    specialization: 'solderer',
    marks,
    has_conflict: hasConflict,
});

const PRESENCE = row(1, 'Спірний Присутній', [
    mark(),
    mark({ att_id: 2, foreman: 'Шпак Жанна', is_present: false, hours: 0, minutes: 0 }),
]);
const HOURS = row(2, 'Спірні Години', [
    mark(),
    mark({ att_id: 3, foreman: 'Шпак Жанна', hours: 6 }),
]);
const REASON = row(3, 'Спірна Причина', [
    mark({ is_present: false, hours: 0, minutes: 0, absence_reason: 'sick' }),
    mark({
        att_id: 4,
        foreman: 'Шпак Жанна',
        is_present: false,
        hours: 0,
        minutes: 0,
        absence_reason: 'vacation',
    }),
]);

describe('conflictKind', () => {
    it('«був чи не був» is a different argument from «скільки годин»', () => {
        expect(conflictKind(PRESENCE)).toBe('presence');
        expect(conflictKind(HOURS)).toBe('hours');
        expect(conflictKind(REASON)).toBe('reason');
    });

    it('a foreman’s own submit row is not a second opinion', () => {
        // core.timesheet.manual_records pools the same way: an auto row next
        // to a manual one is the submit button, not somebody disagreeing.
        const withAuto = row(4, 'Сам Собі', [mark(), mark({ att_id: 5, hours: 4, is_auto: true })]);
        expect(conflictKind(withAuto)).toBeNull();
    });

    it('compares auto rows when they are all there is', () => {
        // The tail of `manual_records`: `manual or records`. Filtering
        // unconditionally would leave the band with nothing to compare on a
        // day the server already called a conflict.
        const bothAuto = row(6, 'Тільки Авто', [
            mark({ is_auto: true }),
            mark({ att_id: 8, hours: 4, is_auto: true }),
        ]);
        expect(conflictKind(bothAuto)).toBe('hours');
    });

    it('says only what it knows when the marks show no disagreement', () => {
        // The server is the authority on WHETHER there is one, so the person
        // is listed either way — and named no more precisely than is known.
        const opaque = row(7, 'Незрозуміло', [mark()]);
        expect(collectConflicts([opaque]).map((c) => c.kind)).toEqual(['unknown']);
    });
});

describe('collectConflicts', () => {
    it('takes only what the server calls a conflict', () => {
        // has_conflict is the authority: it also knows the director has locked
        // the day, which the marks underneath do not show.
        const settled = row(5, 'Владнано', PRESENCE.marks, false);
        expect(collectConflicts([PRESENCE, settled]).map((c) => c.record.worker_id)).toEqual([1]);
    });

    it('sharpest first, then by name', () => {
        expect(collectConflicts([REASON, HOURS, PRESENCE]).map((c) => c.kind)).toEqual([
            'presence',
            'hours',
            'reason',
        ]);
    });
});

describe('ConflictBand', () => {
    it('draws nothing at all on a day nobody disagreed about', () => {
        const { container } = render(
            <ConflictBand
                liveAttendance={[row(9, 'Все Гаразд', [mark()], false)]}
                onSelect={vi.fn()}
            />,
        );
        expect(container).toBeEmptyDOMElement();
    });

    it('counts the conflicts and names both answers', () => {
        render(<ConflictBand liveAttendance={[PRESENCE, HOURS]} onSelect={vi.fn()} />);

        const band = screen.getByRole('region', { name: 'Конфлікти явки' });
        expect(within(band).getByText('Конфлікти (2)')).toBeInTheDocument();
        expect(within(band).getByText(/Бражник С\.: 9г · Шпак Ж\.: Прогул/)).toBeInTheDocument();
        expect(within(band).getByText(/Бражник С\.: 9г · Шпак Ж\.: 6г/)).toBeInTheDocument();
    });

    it('opens the person it names', async () => {
        const user = userEvent.setup();
        const onSelect = vi.fn();
        render(<ConflictBand liveAttendance={[HOURS]} onSelect={onSelect} />);

        await user.click(screen.getByRole('button', { name: /Спірні Години/ }));

        expect(onSelect).toHaveBeenCalledWith(HOURS.worker_id);
    });

    it('has no accessibility violations', async () => {
        const { container } = render(
            <ConflictBand liveAttendance={[PRESENCE, HOURS, REASON]} onSelect={vi.fn()} />,
        );
        await expectNoA11yViolations(container);
    });
});
