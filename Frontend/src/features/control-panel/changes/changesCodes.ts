import type { BadgeTone } from '@/components/ui';
import type { ChangeEntry } from '@/api/changes.api';

/**
 * The pure half of «Нововведення» («Ю»): dates in Kyiv, the groups by day,
 * what counts as new for a section, and whether this tab is older than the
 * server. Kept apart from the components so each rule is tested on its own.
 */

/** A section's «нове» lasts at most this long, read or not. */
export const FRESH_DAYS = 7;
const DAY_MS = 24 * 60 * 60 * 1000;

/** The version a local build carries, and the server's own word for it. */
export const DEV_VERSION = 'dev';

/** The version this bundle was built as. */
export const bundleVersion = (): string => import.meta.env.VITE_APP_VERSION || DEV_VERSION;

// The chip of each kind: four muted tones, never the accent — the accent is
// what a person presses, and a chip is not pressed.
export const KIND_TONE: Record<string, BadgeTone> = {
    new: 'success',
    fixed: 'info',
    changed: 'warning',
    removed: 'neutral',
};

const WEEKDAYS = ['Неділя', 'Понеділок', 'Вівторок', 'Середа', 'Четвер', "П'ятниця", 'Субота'];
const WEEKDAYS_SHORT = ['Нд', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];
const MONTHS = [
    'січня',
    'лютого',
    'березня',
    'квітня',
    'травня',
    'червня',
    'липня',
    'серпня',
    'вересня',
    'жовтня',
    'листопада',
    'грудня',
];

interface KyivParts {
    /** YYYY-MM-DD. */
    day: string;
    year: number;
    month: number;
    date: number;
    /** HH:MM. */
    time: string;
    /** 0 = Sunday, as `Date.getDay`. */
    weekday: number;
}

const KYIV = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Europe/Kyiv',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
});

/** A moment as the plant's clock reads it, whatever the device's zone is. */
export function kyivParts(iso: string): KyivParts {
    const parts = Object.fromEntries(
        KYIV.formatToParts(new Date(iso)).map((part) => [part.type, part.value]),
    );
    const year = Number(parts.year);
    const month = Number(parts.month);
    const date = Number(parts.day);
    return {
        day: `${parts.year}-${parts.month}-${parts.day}`,
        year,
        month,
        date,
        time: `${parts.hour}:${parts.minute}`,
        // The weekday of a calendar date has no zone: noon UTC of that date.
        weekday: new Date(Date.UTC(year, month - 1, date, 12)).getUTCDay(),
    };
}

/** «Четвер, 16 жовтня 2026» — the line over a day's entries. */
export function dayHeading(iso: string): string {
    const p = kyivParts(iso);
    return `${WEEKDAYS[p.weekday]}, ${p.date} ${MONTHS[p.month - 1]} ${p.year}`;
}

/** «Чт 16.10.2026 17:58» — a moment in one short line. */
export function shortStamp(iso: string): string {
    const p = kyivParts(iso);
    const dd = String(p.date).padStart(2, '0');
    const mm = String(p.month).padStart(2, '0');
    return `${WEEKDAYS_SHORT[p.weekday]} ${dd}.${mm}.${p.year} ${p.time}`;
}

/** «Версія 1.02.07 · збірка Чт 16.10.2026 17:58»; a local build has no time. */
export function versionLine(version: string, builtAt: string | null): string {
    const head = `Версія ${version}`;
    return builtAt ? `${head} · збірка ${shortStamp(builtAt)}` : head;
}

/** The entries of one Kyiv day, in the order given (newest first). */
export interface DayGroup {
    day: string;
    heading: string;
    entries: ChangeEntry[];
}

export function groupByDay(entries: readonly ChangeEntry[]): DayGroup[] {
    const groups: DayGroup[] = [];
    for (const entry of entries) {
        const day = kyivParts(entry.at).day;
        const last = groups[groups.length - 1];
        if (last?.day === day) last.entries.push(entry);
        else groups.push({ day, heading: dayHeading(entry.at), entries: [entry] });
    }
    return groups;
}

/** The tab's filter applied: Kyiv days, both ends counted; empty is «усі». */
export function filterEntries(
    entries: readonly ChangeEntry[],
    filter: { from: string; to: string; kind: string; section: string },
): ChangeEntry[] {
    return entries.filter((entry) => {
        const day = kyivParts(entry.at).day;
        return (
            (!filter.from || day >= filter.from) &&
            (!filter.to || day <= filter.to) &&
            (!filter.kind || entry.kind === filter.kind) &&
            (!filter.section || entry.section === filter.section)
        );
    });
}

/**
 * The entries about each panel section that are still new to this person:
 * newer than their «Прочитано» and than seven days ago, newest first.
 *
 * An entry about a place outside the panel (the station, the cabinet…) is new
 * nowhere — there is no tab to mark — and the «Нововведення» tab itself never
 * marks itself: the whole list is already there.
 */
export function freshBySection(
    entries: readonly ChangeEntry[],
    seenAt: string | null,
    panelSections: ReadonlySet<string>,
    now: number = Date.now(),
): Map<string, ChangeEntry[]> {
    const cutoff = Math.max(seenAt ? Date.parse(seenAt) : -Infinity, now - FRESH_DAYS * DAY_MS);
    const out = new Map<string, ChangeEntry[]>();
    for (const entry of entries) {
        if (entry.section === 'changes' || !panelSections.has(entry.section)) continue;
        if (Date.parse(entry.at) <= cutoff) continue;
        const list = out.get(entry.section);
        if (list) list.push(entry);
        else out.set(entry.section, [entry]);
    }
    return out;
}

const RELEASE = /^(\d+)\.(\d+)\.(\d+)$/;

/** `1.MM.NN` as three numbers, or null for `dev` or anything else. */
export function parseVersion(version: string | undefined): [number, number, number] | null {
    const match = RELEASE.exec(version ?? '');
    return match ? [Number(match[1]), Number(match[2]), Number(match[3])] : null;
}

/**
 * Is this tab running an older bundle than the server? Only when both are
 * release numbers and the server's is the greater: a local build (`dev`) on
 * either side compares with nothing, and after a rollback the server is
 * behind the tab — «Сайт оновлено до версії <older>» would be false.
 */
export function isStale(bundle: string, server: string | undefined): server is string {
    const ours = parseVersion(bundle);
    const theirs = parseVersion(server);
    if (!ours || !theirs) return false;
    const [a1, a2, a3] = ours;
    const [b1, b2, b3] = theirs;
    if (b1 !== a1) return b1 > a1;
    if (b2 !== a2) return b2 > a2;
    return b3 > a3;
}
