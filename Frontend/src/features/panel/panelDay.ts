import { createContext, useContext, useEffect, useState } from 'react';

import { daysBeforeISO, todayLocalISO } from '@/lib/date';

import { panelDateParts } from './panelDate';

/**
 * The day the panel shows («Р-27m», P-156).
 *
 * The panel has had one date all along (`attDate`: the dashboard read, «Люди»,
 * «Виробництво»), and since «Р-27m» the bar is where it changes and a person's
 * card follows it. The state is a choice or nothing: nothing means today, read
 * off the minute clock, so a panel left open overnight is on the new day. A
 * choice remembers the day it was made on and drops when the calendar turns —
 * «last Thursday» chosen yesterday is not what the panel should open on this
 * morning. Not in the address: a link must not open somebody on a past day.
 */
export interface ChosenDay {
    /** The day picked, YYYY-MM-DD, always before `on`. */
    day: string;
    /** Today as it was when the day was picked. */
    on: string;
}

/** The day to show: the choice while it is still the day it was made on, else today. */
export function resolveDay(chosen: ChosenDay | null, today: string): string {
    return chosen?.on === today ? chosen.day : today;
}

/** What to store for a pick: today (or a day after it) is no choice at all. */
export function storeDay(picked: string, today: string): ChosenDay | null {
    return picked && picked < today ? { day: picked, on: today } : null;
}

/** The calendar day `days` after `iso` (negative: before). */
export function shiftDay(iso: string, days: number): string {
    return daysBeforeISO(iso, -days);
}

const SHORT_WEEKDAYS = ['нд', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];

/** The day as a local midday `Date`: a calendar, far from either DST border. */
function middayOf(iso: string): Date | null {
    const [y, m, d] = iso.split('-').map(Number);
    return y && m && d ? new Date(y, m - 1, d, 12) : null;
}

/**
 * «понеділок, 16 листопада» — the day in words, the year added only when it
 * is not the year of `today` («понеділок, 16 листопада 2025»).
 */
export function dayWords(iso: string, today: string): string {
    const at = middayOf(iso);
    if (!at) return iso;
    const { date } = panelDateParts(at);
    return iso.slice(0, 4) === today.slice(0, 4) ? date : `${date} ${iso.slice(0, 4)}`;
}

/** «пн, 16.11» — the bar's form between 768 and 1023 px. */
export function dayWordsShort(iso: string): string {
    const at = middayOf(iso);
    if (!at) return iso;
    const [, m, d] = iso.split('-');
    return `${SHORT_WEEKDAYS[at.getDay()]}, ${d}.${m}`;
}

/** The wall clock, to the minute: wakes on the minute's turn, not on a poll. */
export function useMinuteClock(): Date {
    const [now, setNow] = useState(() => new Date());
    useEffect(() => {
        let timer: ReturnType<typeof setTimeout>;
        const arm = () => {
            const current = new Date();
            const wait = 60_000 - (current.getSeconds() * 1000 + current.getMilliseconds());
            timer = setTimeout(() => {
                setNow(new Date());
                arm();
            }, wait);
        };
        arm();
        return () => clearTimeout(timer);
    }, []);
    return now;
}

export interface PanelDay {
    /** The day shown, YYYY-MM-DD. */
    day: string;
    /** Today, YYYY-MM-DD, off the minute clock. */
    today: string;
    isToday: boolean;
    /** Pick a day; today (or a day after it) returns the panel to today. */
    setDay: (iso: string) => void;
}

export const PanelDayContext = createContext<PanelDay | null>(null);

/**
 * The panel's day for the bar and the person page. Outside the panel (a test,
 * a screen drawn alone) it is today, and picking does nothing.
 */
export function usePanelDay(): PanelDay {
    const inPanel = useContext(PanelDayContext);
    if (inPanel) return inPanel;
    const today = todayLocalISO();
    return { day: today, today, isToday: true, setDay: () => undefined };
}
