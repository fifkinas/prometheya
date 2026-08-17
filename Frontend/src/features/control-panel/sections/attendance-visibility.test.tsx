import { useState } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import HRTab from './HRTab';
import RosterPanel from './widgets/RosterPanel';
import StatsRow from './widgets/StatsRow';
import {
    matchesStatusFilter,
    resolveAttendanceStatus,
    type RosterStatusFilter,
} from './director.utils';
import type { DashboardData } from './useDirectorData';
import type { LiveAttendanceMark, LiveAttendanceRow } from '@/api/director.api';
import type { StaffMember } from '@/api/admin.api';
import { expectNoA11yViolations } from '@/test/a11y';

/**
 * The director must be able to see everyone, not only who is missing.
 *
 * The roster's chip row was four absence reasons plus a reset button called
 * «Всі відсутні», and the HR calendar skipped anyone present by construction —
 * between them the panel could genuinely only answer one question. These tests
 * pin the three states apart: present, absent, and nobody-decided-yet.
 */

const worker = (id: number, name: string): StaffMember => ({
    id,
    unique_code: String(100 + id),
    full_name: name,
    specialization: 'solderer',
    system_role: 'worker',
    is_hidden: false,
    hourly_rate: 0,
    rate_solder: 0,
    rate_weld: 0,
    rate_assemble: 0,
    today_total: 0,
    spec_order: id,
});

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

const row = (workerId: number, name: string, marks: LiveAttendanceMark[]): LiveAttendanceRow => ({
    worker_id: workerId,
    worker_name: name,
    specialization: 'solderer',
    marks,
    has_conflict: false,
});

const PRESENT = worker(1, 'Присутній Петро');
const SICK = worker(2, 'Хворий Іван');
const TRUANT = worker(3, 'Прогуляв Микола');
const UNMARKED = worker(4, 'Ніхто Не Вирішив');

const WORKERS = [PRESENT, SICK, TRUANT, UNMARKED];
const ATTENDANCE = [
    row(PRESENT.id, PRESENT.full_name, [mark()]),
    row(SICK.id, SICK.full_name, [
        mark({ att_id: 2, is_present: false, hours: 0, minutes: 0, absence_reason: 'sick' }),
    ]),
    row(TRUANT.id, TRUANT.full_name, [
        mark({ att_id: 3, is_present: false, hours: 0, minutes: 0, absence_reason: null }),
    ]),
    // UNMARKED is deliberately absent from the board: nobody has touched him.
];

describe('resolveAttendanceStatus', () => {
    it('tells "nobody decided" apart from "absent"', () => {
        // Collapsing the two is the mistake that made every unmarked person
        // read as a truant, and the roster look like a list of absentees.
        expect(resolveAttendanceStatus(undefined).kind).toBe('unmarked');
        expect(resolveAttendanceStatus(row(9, 'Порожній', [])).kind).toBe('unmarked');
        expect(resolveAttendanceStatus(ATTENDANCE[1]).kind).toBe('absent');
    });

    it('an absence with no reason is «Прогул», the backend default', () => {
        const status = resolveAttendanceStatus(ATTENDANCE[2]);
        expect(status.reason?.id).toBe('truancy');
    });

    it('shows the hours that have actually elapsed, not the optimistic entry', () => {
        const status = resolveAttendanceStatus(
            row(5, 'Ранній', [mark({ hours: 9, minutes: 0, live_hours: 3, live_minutes: 30 })]),
        );
        expect(status.hours).toBe(3);
        expect(status.minutes).toBe(30);
        // Still a full-day mark, so the chip stays green.
        expect(status.isStandard).toBe(true);
    });

    it('flags a mark from an unsubmitted shift', () => {
        expect(resolveAttendanceStatus(row(6, 'Чернетка', [mark()])).isPreliminary).toBe(false);
        expect(
            resolveAttendanceStatus(row(6, 'Чернетка', [mark({ is_preliminary: true })]))
                .isPreliminary,
        ).toBe(true);
    });
});

describe('matchesStatusFilter', () => {
    const kindOf = (filter: RosterStatusFilter) =>
        WORKERS.filter((w) =>
            matchesStatusFilter(
                resolveAttendanceStatus(ATTENDANCE.find((r) => r.worker_id === w.id)),
                filter,
            ),
        ).map((w) => w.full_name);

    it('«Всі» is the whole roster, unmarked people included', () => {
        expect(kindOf('all')).toEqual(WORKERS.map((w) => w.full_name));
    });

    it('each state selects a different set', () => {
        expect(kindOf('present')).toEqual([PRESENT.full_name]);
        expect(kindOf('absent')).toEqual([SICK.full_name, TRUANT.full_name]);
        expect(kindOf('unmarked')).toEqual([UNMARKED.full_name]);
    });

    it('a reason narrows the absentees rather than the whole roster', () => {
        expect(kindOf('sick')).toEqual([SICK.full_name]);
        expect(kindOf('truancy')).toEqual([TRUANT.full_name]);
        expect(kindOf('vacation')).toEqual([]);
    });
});

/** RosterPanel owns no filter state — MainTab does. This stands in for it. */
function RosterHarness() {
    const [statusFilter, setStatusFilter] = useState<RosterStatusFilter>('all');
    return (
        <RosterPanel
            workers={WORKERS}
            liveAttendance={ATTENDANCE}
            onSelectWorker={() => undefined}
            statusFilter={statusFilter}
            setStatusFilter={setStatusFilter}
        />
    );
}

describe('RosterPanel filter chips', () => {
    beforeAll(() => {
        // The roster is window-virtualized; jsdom reports zero geometry, so the
        // virtualizer needs a viewport tall enough to place the rows it estimates.
        Object.defineProperty(window, 'innerHeight', { configurable: true, value: 900 });
    });

    it('«Всі» shows everyone, unmarked people included', () => {
        render(<RosterHarness />);
        for (const w of WORKERS) {
            expect(screen.getByText(w.full_name)).toBeInTheDocument();
        }
    });

    it('«Присутні» is reachable at all — it used not to exist', async () => {
        const user = userEvent.setup();
        render(<RosterHarness />);

        await user.click(screen.getByRole('button', { name: 'Присутні' }));

        expect(screen.getByText(PRESENT.full_name)).toBeInTheDocument();
        expect(screen.queryByText(SICK.full_name)).not.toBeInTheDocument();
        expect(screen.queryByText(UNMARKED.full_name)).not.toBeInTheDocument();
    });

    it('«Не відмічені» finds the people nobody has decided about', async () => {
        const user = userEvent.setup();
        render(<RosterHarness />);

        await user.click(screen.getByRole('button', { name: 'Не відмічені' }));

        expect(screen.getByText(UNMARKED.full_name)).toBeInTheDocument();
        expect(screen.queryByText(PRESENT.full_name)).not.toBeInTheDocument();
    });

    it('a reason chip narrows to that reason', async () => {
        const user = userEvent.setup();
        render(<RosterHarness />);

        await user.click(screen.getByRole('button', { name: 'Лікарняний' }));

        expect(screen.getByText(SICK.full_name)).toBeInTheDocument();
        expect(screen.queryByText(TRUANT.full_name)).not.toBeInTheDocument();
    });

    it('the active chip says so, not only in colour', async () => {
        const user = userEvent.setup();
        render(<RosterHarness />);

        expect(screen.getByRole('button', { name: 'Всі' })).toHaveAttribute('aria-pressed', 'true');
        await user.click(screen.getByRole('button', { name: 'Відсутні' }));
        expect(screen.getByRole('button', { name: 'Відсутні' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(screen.getByRole('button', { name: 'Всі' })).toHaveAttribute(
            'aria-pressed',
            'false',
        );
    });

    it('has no accessibility violations', async () => {
        const { container } = render(<RosterHarness />);
        await expectNoA11yViolations(container);
    });
});

/**
 * Browser zoom crosses the grid's breakpoints, and the roster re-chunks its
 * people into a different number of rows.
 *
 * That reflow is what exposed the virtualizer's cached row heights: they are
 * keyed by row index, the cache survives a change of `count`, and after 3 → 1
 * columns row 5 held different people at a different height. Every row below
 * it was then placed from that stale number, which on the shop floor read as
 * an empty roster with the cards far above or below where they belong.
 *
 * **jsdom reports zero geometry, so the height half of that cannot be
 * reproduced here** — the fix (the column count inside getItemKey) is proven by
 * the manual zoom pass in the plan. What these tests pin is the contract the
 * fix depends on: the reflow re-chunks the rows and loses nobody.
 */
describe('RosterPanel column reflow', () => {
    /** Drives getColumns(): 3 columns at ≥1024px, 2 at ≥768px, 1 below. */
    const setViewport = (widthPx: number) => {
        vi.stubGlobal('matchMedia', (query: string) => ({
            matches: widthPx >= Number(/\d+/.exec(query)?.[0] ?? 0),
            media: query,
            onchange: null,
            addEventListener: () => {},
            removeEventListener: () => {},
            addListener: () => {},
            removeListener: () => {},
            dispatchEvent: () => false,
        }));
    };

    const rowCount = (container: HTMLElement) => container.querySelectorAll('[data-index]').length;

    afterEach(() => vi.unstubAllGlobals());

    it('re-chunks the rows and keeps everyone when the columns change', () => {
        setViewport(1280);
        const { container } = render(<RosterHarness />);

        // Four people over three columns: two rows.
        expect(rowCount(container)).toBe(2);

        setViewport(500);
        act(() => {
            window.dispatchEvent(new Event('resize'));
        });

        // One column now, so four rows — and nobody fell out on the way.
        expect(rowCount(container)).toBe(4);
        for (const w of WORKERS) {
            expect(screen.getByText(w.full_name)).toBeInTheDocument();
        }
    });

    it('keeps the row indices contiguous from zero after the reflow', () => {
        setViewport(1280);
        const { container } = render(<RosterHarness />);
        const indexOf = () =>
            [...container.querySelectorAll('[data-index]')].map((el) =>
                el.getAttribute('data-index'),
            );
        expect(indexOf()).toEqual(['0', '1']);

        setViewport(800);
        act(() => {
            window.dispatchEvent(new Event('resize'));
        });

        // Two columns is still two rows here, but they hold different people.
        // measureElement identifies a row by data-index, so a gap or a repeat
        // would mis-attribute a height to the wrong row.
        expect(indexOf()).toEqual(['0', '1']);
        expect(screen.getByText(UNMARKED.full_name)).toBeInTheDocument();
    });
});

const HR_DATA = {
    liveShifts: [],
    analytics: null,
    liveAttendance: ATTENDANCE,
    workers: WORKERS,
    phasesData: [],
    materials: [],
    specs: [],
} satisfies DashboardData;

describe('HRTab modes', () => {
    it('opens on the absentees, which is what the tab is for', () => {
        render(<HRTab data={HR_DATA} showDrafts={false} />);

        expect(screen.getByText(SICK.full_name)).toBeInTheDocument();
        expect(screen.queryByText(PRESENT.full_name)).not.toBeInTheDocument();
    });

    it('«Присутні» switches the list and the title', async () => {
        const user = userEvent.setup();
        render(<HRTab data={HR_DATA} showDrafts={false} />);

        await user.click(screen.getByRole('button', { name: 'Присутні' }));

        expect(screen.getByText(PRESENT.full_name)).toBeInTheDocument();
        expect(screen.queryByText(SICK.full_name)).not.toBeInTheDocument();
        expect(screen.getByRole('heading', { name: /Присутні на зміні/ })).toBeInTheDocument();
    });

    it('«Всі» lists everyone who has a mark today', async () => {
        const user = userEvent.setup();
        render(<HRTab data={HR_DATA} showDrafts={false} />);

        await user.click(screen.getByRole('button', { name: 'Всі' }));

        expect(screen.getByText(PRESENT.full_name)).toBeInTheDocument();
        expect(screen.getByText(SICK.full_name)).toBeInTheDocument();
        // Nobody marked him, so there is nothing to show on a calendar of marks.
        expect(screen.queryByText(UNMARKED.full_name)).not.toBeInTheDocument();
    });

    it('the absence counters stay put when the mode changes', async () => {
        const user = userEvent.setup();
        render(<HRTab data={HR_DATA} showDrafts={false} />);

        const total = () => screen.getByText('Всього відсутніх').parentElement?.textContent;
        const before = total();
        await user.click(screen.getByRole('button', { name: 'Присутні' }));

        // Switching to «Присутні» does not make today's sick leave stop existing.
        expect(total()).toBe(before);
    });

    it('says so when the numbers include unsubmitted shifts', () => {
        const { rerender } = render(<HRTab data={HR_DATA} showDrafts={false} />);
        expect(screen.queryByText(/разом із чернетками/)).not.toBeInTheDocument();

        rerender(<HRTab data={HR_DATA} showDrafts={true} />);
        expect(screen.getByText(/разом із чернетками/)).toBeInTheDocument();
    });

    it('an empty board explains itself instead of claiming nobody is absent', () => {
        render(<HRTab data={{ ...HR_DATA, liveAttendance: [] }} showDrafts={false} />);
        expect(screen.getByText(/Зберегти зміну/)).toBeInTheDocument();
    });

    it('has no accessibility violations', async () => {
        const { container } = render(<HRTab data={HR_DATA} showDrafts={false} />);
        await expectNoA11yViolations(container);
    });
});

describe('two people sharing a name', () => {
    it('are two cards in the HR calendar, not one', () => {
        // ix_workers_full_name_lower is deliberately not unique. The list used
        // to be keyed by name, so React kept one card and dropped the other.
        const first = worker(11, 'Коваль Іван Тезка');
        const second = worker(12, 'Коваль Іван Тезка');
        const data = {
            ...HR_DATA,
            workers: [first, second],
            liveAttendance: [
                row(first.id, first.full_name, [
                    mark({ is_present: false, absence_reason: 'sick' }),
                ]),
                row(second.id, second.full_name, [
                    mark({ is_present: false, absence_reason: 'vacation' }),
                ]),
            ],
        } satisfies DashboardData;

        render(<HRTab data={data} showDrafts={false} />);
        expect(screen.getAllByText('Коваль Іван Тезка')).toHaveLength(2);
    });
});

describe('StatsRow counters', () => {
    it('«На зміні» and «Відсутні» open the people behind the number', async () => {
        // They were figures with nobody attached: the panel knew who they were
        // and offered no way to ask.
        const user = userEvent.setup();
        const onFocusRoster = vi.fn();
        render(<StatsRow data={HR_DATA} live={false} onFocusRoster={onFocusRoster} />);

        await user.click(screen.getByRole('button', { name: /Показати присутніх/ }));
        expect(onFocusRoster).toHaveBeenCalledWith('present');

        await user.click(screen.getByRole('button', { name: /Показати відсутніх/ }));
        expect(onFocusRoster).toHaveBeenCalledWith('absent');
    });

    it('leaves the figures nobody can act on as plain cards', () => {
        render(<StatsRow data={HR_DATA} live={false} onFocusRoster={() => undefined} />);
        // «Друк сьогодні» filters nothing, so it must not look pressable.
        expect(screen.getAllByRole('button')).toHaveLength(2);
    });

    it('has no accessibility violations', async () => {
        const { container } = render(
            <StatsRow data={HR_DATA} live onFocusRoster={() => undefined} />,
        );
        await expectNoA11yViolations(container);
    });
});
