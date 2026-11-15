import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import DayPicker from './DayPicker';
import DayTimeline from './DayTimeline';
import { buildDay, neighbourDays, type DayInput, type TimelineEvent } from './dayStrip';

/**
 * «КЯ-15»: a person's day as a strip. The server sends every figure; these
 * pin where each lands — a lane per table, a pile as ONE bracket, a deducted
 * break as a band and never a break, the norm line from the article's norm,
 * the empty day as a sentence, the arrows over days with scans only, and no
 * fade under reduced motion.
 */

const DAY = '2026-09-07';

/** 08:MM Kyiv summer time on DAY, as the server writes it (UTC). */
function at(minute: number): string {
    const ms = Date.UTC(2026, 8, 7, 5, 0, 0) + minute * 60_000;
    return new Date(ms).toISOString().replace('Z', '+00:00');
}

let nextId = 1;
function scan(minute: number, extra: Partial<TimelineEvent> = {}): TimelineEvent {
    const id = nextId++;
    return {
        id,
        serial: String(1_000_000_000 + id),
        battery_name: 'PRO-48V',
        battery_id: 1,
        stage: 'welded',
        family: 'welded',
        counted: true,
        workplace_code: 'w1_0',
        workplace_label: 'Зварка 1_0',
        scanned_at: at(minute),
        interval_seconds: null,
        is_break: false,
        batch_size: null,
        batch_head: null,
        ...extra,
    };
}

function day(events: TimelineEvent[], extra: Partial<DayInput> = {}): DayInput {
    return { events, family_norms: {}, breaks_schedule: [], ...extra };
}

function reduceMotion(reduce: boolean) {
    vi.spyOn(window, 'matchMedia').mockImplementation(
        (query: string) =>
            ({
                matches: reduce && query === '(prefers-reduced-motion: reduce)',
                media: query,
                onchange: null,
                addEventListener: () => {},
                removeEventListener: () => {},
                addListener: () => {},
                removeListener: () => {},
                dispatchEvent: () => false,
            }) as MediaQueryList,
    );
}

afterEach(() => {
    vi.restoreAllMocks();
});

describe('the day strip («КЯ-15»)', () => {
    it('paints each tick in its stage’s colour, the one the order’s bar gives it («ЗВ-2a»)', () => {
        const events = [
            scan(0, { stage: 'assembled', family: 'assembled' }),
            scan(2),
            scan(4, { stage: 'soldered', family: 'soldered' }),
            scan(6, { stage: 'tested_ok', family: 'testing' }),
        ];
        render(<DayTimeline data={day(events)} day={DAY} />);

        const strokes = screen
            .getAllByTestId('tick')
            .map((tick) => tick.querySelector('line')?.style.stroke);
        expect(strokes).toEqual([
            'var(--color-stage-assembled)',
            'var(--color-stage-welded)',
            'var(--color-stage-soldered)',
            'var(--color-stage-ready)',
        ]);
    });

    it('draws one lane per table the person worked', () => {
        const events = [
            scan(0),
            scan(2, { interval_seconds: 120 }),
            scan(30, {
                stage: 'soldered',
                family: 'soldered',
                workplace_code: 's1_0',
                workplace_label: 'Пайка 1_0',
            }),
        ];

        const model = buildDay(day(events));
        render(<DayTimeline data={day(events)} day={DAY} />);

        expect(model?.lanes.map((lane) => lane.label)).toEqual(['Зварка 1_0', 'Пайка 1_0']);
        expect(screen.getAllByTestId('lane')).toHaveLength(2);
        expect(screen.getByText('Зварка 1_0')).toBeInTheDocument();
        expect(screen.getByText('Пайка 1_0')).toBeInTheDocument();
    });

    it('draws a «КЯ-11» pile as one bracket with its size, its time and the per-pack time', () => {
        // Seven packs soldered, then scanned 5 s apart; the 35 minutes before
        // the pile are shared among them, 300 s a pack.
        const head = scan(40, {
            stage: 'soldered',
            family: 'soldered',
            interval_seconds: 300,
            batch_size: 7,
        });
        const id = head.id ?? 0;
        head.batch_head = id;
        const rest = [1, 2, 3, 4, 5, 6].map((k) =>
            scan(40 + k / 12, {
                stage: 'soldered',
                family: 'soldered',
                interval_seconds: 300,
                batch_head: id,
            }),
        );
        const events = [scan(5, { stage: 'soldered', family: 'soldered' }), head, ...rest];

        render(<DayTimeline data={day(events)} day={DAY} />);

        expect(screen.getAllByTestId('pile')).toHaveLength(1);
        expect(screen.getByText('7 шт · 35 хв · 5,0 хв/шт')).toBeInTheDocument();
        expect(screen.getAllByTestId('tick')).toHaveLength(8);
    });

    it('draws a deducted scheduled break inside a gap as a band, not as a break', () => {
        // The tempo took the lunch off the gap, so the scan after it is no break.
        const events = [scan(220), scan(230, { interval_seconds: 600 }), scan(275)];
        const data = day(events, {
            breaks_schedule: [
                { name: 'Обід', start: '12:00', end: '12:30', deducted: true },
                { name: 'Чай', start: '12:40', end: '12:45', deducted: false },
            ],
        });

        const model = buildDay(data);
        render(<DayTimeline data={data} day={DAY} />);

        expect(model?.bands).toEqual([{ name: 'Обід', from: 720, to: 750 }]);
        expect(screen.getAllByTestId('schedule-band')).toHaveLength(1);
        expect(screen.queryByTestId('break-gap')).not.toBeInTheDocument();
    });

    it('draws a break the tempo marked as a hatched gap with its length', () => {
        const events = [
            scan(0),
            scan(2, { interval_seconds: 120 }),
            scan(40, { interval_seconds: 2280, is_break: true }),
        ];

        render(<DayTimeline data={day(events)} day={DAY} />);

        expect(screen.getAllByTestId('break-gap')).toHaveLength(1);
        expect(screen.getAllByText('перерва 38 хв').length).toBeGreaterThan(0);
    });

    it('draws the norm line from the article’s norm for the family', () => {
        const events = [scan(0), scan(2), scan(4)];

        render(<DayTimeline data={day(events, { family_norms: { welded: 40 } })} day={DAY} />);

        expect(screen.getByTestId('norm-welded')).toBeInTheDocument();
        expect(screen.getByText('норма 40')).toBeInTheDocument();
        expect(screen.getByText('Зварювання: 3')).toBeInTheDocument();
    });

    it('names the family on each norm line when two families have one', () => {
        const events = [
            scan(0),
            scan(30, {
                stage: 'soldered',
                family: 'soldered',
                workplace_code: 's1_0',
                workplace_label: 'Пайка 1_0',
            }),
        ];

        render(
            <DayTimeline
                data={day(events, { family_norms: { welded: 10, soldered: 10 } })}
                day={DAY}
            />,
        );

        expect(screen.getByText('Зварювання: норма 10')).toBeInTheDocument();
        expect(screen.getByText('Паяння: норма 10')).toBeInTheDocument();
    });

    it('draws no norm line for a family whose articles differ, and says each norm', () => {
        const events = [scan(0), scan(2, { battery_id: 2, battery_name: 'PRO-24V' })];
        const data = day(events, {
            family_norms: { welded: null },
            norm_articles: [
                { family: 'welded', battery_name: 'PRO-48V', count: 1, norm: 40 },
                { family: 'welded', battery_name: 'PRO-24V', count: 1, norm: 30 },
            ],
        });

        render(<DayTimeline data={data} day={DAY} />);

        expect(screen.queryByTestId('norm-welded')).not.toBeInTheDocument();
        expect(screen.getByText(/PRO-48V — 40, PRO-24V — 30/)).toBeInTheDocument();
        // Two articles: the «Ж-8» colour line under each tick.
        expect(screen.getAllByTestId('article-underline')).toHaveLength(2);
    });

    it('says a day without scans in a sentence with the attendance hours, and draws no axis', () => {
        const data = day([], {
            attendance: { is_present: true, hours: 9, minutes: 0, start: null },
        });

        render(<DayTimeline data={data} day={DAY} />);

        expect(screen.getByText('Сканів за 07.09.2026 немає · явка: 9 год')).toBeInTheDocument();
        expect(screen.queryByRole('img')).not.toBeInTheDocument();
    });

    it('says the scan a tap lands on: time, serial, stage, article', () => {
        const events = [scan(12)];

        render(<DayTimeline data={day(events)} day={DAY} />);
        fireEvent.click(screen.getByTestId('tick'));

        expect(
            screen.getByText(`08:12 · № ${events[0]?.serial} · Зварено · PRO-48V`),
        ).toBeInTheDocument();
    });

    it('fades in on a new day, and not at all under reduced motion', () => {
        reduceMotion(false);
        const { unmount } = render(<DayTimeline data={day([scan(0)])} day={DAY} />);
        expect(screen.getByTestId('day-strip')).toHaveClass('animate-day-fade');
        unmount();

        reduceMotion(true);
        render(<DayTimeline data={day([scan(0)])} day={DAY} />);
        expect(screen.getByTestId('day-strip')).not.toHaveClass('animate-day-fade');
    });
});

describe('the day picker («КЯ-15»)', () => {
    const days = [
        { day: '2026-09-01', count: 12 },
        { day: '2026-09-04', count: 3 },
        { day: '2026-09-09', count: 7 },
    ];

    it('skips to the nearest days with scans either way', () => {
        expect(neighbourDays(days, DAY)).toEqual({ previous: '2026-09-04', next: '2026-09-09' });
        expect(neighbourDays(days, '2026-09-01')).toEqual({
            previous: null,
            next: '2026-09-04',
        });
    });

    it('moves to the previous and the next day with scans, past the empty ones', () => {
        const onChange = vi.fn();
        render(<DayPicker day={DAY} onChange={onChange} days={days} />);

        fireEvent.click(screen.getByRole('button', { name: /Попередній день зі скануваннями/ }));
        fireEvent.click(screen.getByRole('button', { name: /Наступний день зі скануваннями/ }));

        expect(onChange.mock.calls).toEqual([['2026-09-04'], ['2026-09-09']]);
    });

    it('disables an arrow with nowhere to go and says why', () => {
        render(<DayPicker day="2026-09-09" onChange={vi.fn()} days={days} />);

        expect(
            screen.getByRole('button', { name: 'Пізніше днів зі скануваннями немає' }),
        ).toBeDisabled();
    });
});
