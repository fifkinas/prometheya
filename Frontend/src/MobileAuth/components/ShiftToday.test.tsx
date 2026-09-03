import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ShiftToday } from './ShiftToday';
import type { WorkSummary } from '@/api/stats.api';
import { todayLocalISO } from '@/lib/date';

/**
 * The worker cabinet's answer to «мені явку поставили?».
 *
 * Every assertion here is about a number or a word a person at a machine reads
 * off their own phone and then repeats to a foreman, so the tests are written
 * against the rendered text rather than against props.
 */

const summary = (over: Partial<WorkSummary> = {}): WorkSummary => ({
    today: { state: 'present', hours: 8, minutes: 30, absence_reason: null, pieces: 37 },
    month: { days: 12, hours: 98, minutes: 30, pieces: 412 },
    ...over,
});

describe('ShiftToday', () => {
    it('says how much of today was credited', () => {
        render(<ShiftToday work={summary()} />);

        expect(screen.getByText('8 год 30 хв')).toBeInTheDocument();
        expect(screen.getByText('Відмічено')).toBeInTheDocument();
    });

    it('never writes zero minutes', () => {
        // «9 год 0 хв» is not how anybody says it, and a screen that does reads
        // as a machine reciting a field rather than answering a question.
        render(
            <ShiftToday
                work={summary({
                    today: {
                        state: 'present',
                        hours: 9,
                        minutes: 0,
                        absence_reason: null,
                        pieces: 0,
                    },
                })}
            />,
        );

        expect(screen.getByText('9 год')).toBeInTheDocument();
        expect(screen.queryByText('9 год 0 хв')).not.toBeInTheDocument();
    });

    it('names the reason when the day was marked as an absence', () => {
        render(
            <ShiftToday
                work={summary({
                    today: {
                        state: 'absent',
                        hours: 0,
                        minutes: 0,
                        absence_reason: 'sick',
                        pieces: 0,
                    },
                })}
            />,
        );

        expect(screen.getByText('Лікарняний')).toBeInTheDocument();
        expect(screen.getByText('Годин за сьогодні не зараховано')).toBeInTheDocument();
    });

    it('falls back to «Прогул» for an absence nobody gave a reason for', () => {
        // The backend's own default, and the same one the roster applies. A
        // blank here would read as «the system does not know», which is a
        // different and more alarming statement than the data supports.
        render(
            <ShiftToday
                work={summary({
                    today: {
                        state: 'absent',
                        hours: 0,
                        minutes: 0,
                        absence_reason: null,
                        pieces: 0,
                    },
                })}
            />,
        );

        expect(screen.getByText('Прогул')).toBeInTheDocument();
    });

    it('says nobody has marked the day yet without making it sound like a problem', () => {
        // Before the foreman fills the shift in this is what every morning
        // looks like. The card has to say who is expected to act, and when it
        // becomes worth walking over.
        render(
            <ShiftToday
                work={summary({
                    today: {
                        state: 'unmarked',
                        hours: 0,
                        minutes: 0,
                        absence_reason: null,
                        pieces: 4,
                    },
                })}
            />,
        );

        expect(screen.getByText('Ще не відмічено')).toBeInTheDocument();
        expect(screen.getByText(/Бригадир заповнює зміну протягом дня/)).toBeInTheDocument();
        // The output is still shown: pieces are recorded before attendance is.
        expect(screen.getByText('4')).toBeInTheDocument();
    });

    it('counts the month in hours, days and pieces — and never in money', () => {
        render(<ShiftToday work={summary()} />);

        expect(screen.getByText('98 год 30 хв')).toBeInTheDocument();
        expect(screen.getByText('за 12 днів')).toBeInTheDocument();
        expect(screen.getByText('412')).toBeInTheDocument();
        // Money is no longer absent from the cabinet — the owner reversed the
        // 25.08.2026 decision on 03.09.2026 and it lives one tab away, on
        // «Оплата». It stays absent from THIS card, whose question is
        // «мені явку поставили?»: a sum under the hours would answer a
        // different one badly, and WorkerPayTab.test.tsx is where the sums are
        // asserted.
        expect(screen.queryByText(/грн/)).not.toBeInTheDocument();
        expect(screen.queryByText(/₴/)).not.toBeInTheDocument();
    });

    it('names the chosen day instead of saying «сьогодні» about it', () => {
        // The picker («Дані за день») can point at any past day, and leaving
        // «Сьогоднішня зміна» over Tuesday's hours is a screen that lies at a
        // glance to somebody about to repeat the figure to a foreman.
        render(<ShiftToday work={summary()} date="2026-08-12" />);

        expect(screen.getByText('Зміна 12.08.2026')).toBeInTheDocument();
        expect(screen.getByText('Зроблено 12.08.2026')).toBeInTheDocument();
        expect(screen.queryByText('Сьогоднішня зміна')).not.toBeInTheDocument();
    });

    it('keeps the familiar wording when the day on screen is today', () => {
        render(<ShiftToday work={summary()} date={todayLocalISO()} />);

        expect(screen.getByText('Сьогоднішня зміна')).toBeInTheDocument();
        expect(screen.getByText('Зроблено сьогодні')).toBeInTheDocument();
    });

    it('tells a past day nobody marked from a today nobody has marked yet', () => {
        // «Бригадир заповнює зміну протягом дня» is true of this morning and
        // false of last Tuesday — on a day already gone, nobody is going to
        // fill it in on the way past.
        const unmarked = summary({
            today: { state: 'unmarked', hours: 0, minutes: 0, absence_reason: null, pieces: 0 },
        });

        const { unmount } = render(<ShiftToday work={unmarked} date="2026-08-12" />);
        expect(screen.getByText(/Покажіть цей екран бригадиру/)).toBeInTheDocument();
        unmount();

        render(<ShiftToday work={unmarked} date={todayLocalISO()} />);
        expect(screen.getByText(/Бригадир заповнює зміну протягом дня/)).toBeInTheDocument();
    });

    it('gets the Ukrainian plural right for a day count in the teens', () => {
        render(
            <ShiftToday
                work={summary({ month: { days: 11, hours: 88, minutes: 0, pieces: 3 } })}
            />,
        );

        expect(screen.getByText('за 11 днів')).toBeInTheDocument();
    });
});
