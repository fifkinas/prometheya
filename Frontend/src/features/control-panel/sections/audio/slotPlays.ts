import type { AnnouncementPlay, AnnouncementSlot } from '@/api/audio.api';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import { daysBeforeISO, formatStartDate, todayKyivISO } from '@/lib/date';

/**
 * What «Звук» says about each announcement's plays («ОГ-1», «ОГ-2», 24.12.2026).
 *
 * The owner asked that the site show an announcement played. These are the
 * words, decided from the slot's row alone. The server sends every moment in
 * Kyiv time with its offset, so the day and the clock are read off the text
 * and never through the browser's own timezone.
 */

/** «2026-12-24T15:05», the plant's clock now, in the shape the moments below compare in. */
export function kyivNow(): string {
    return `${todayKyivISO()}T${kyivClock(new Date().toISOString())}`;
}

export const PAST_MOMENT = 'Цей час уже минув - оберіть пізніший час або іншу дату.';

/** Whether a one-day announcement at this moment could still sound. */
export function isAhead(day: string, time: string, now: string): boolean {
    return `${day}T${time}` > now;
}

/** The day «Один раз» opens on: today while the time is still ahead, else tomorrow. */
export function defaultDay(time: string, now: string): string {
    const today = now.slice(0, 10);
    return isAhead(today, time, now) ? today : daysBeforeISO(today, -1);
}

export interface PlayLine {
    /** `danger` is read out by the words too, never by the colour alone. */
    tone: 'quiet' | 'danger';
    text: string;
}

type LastPlay = NonNullable<AnnouncementSlot['last_play']>;

const dayOf = (at: string) => at.slice(0, 10);
const clockOf = (at: string) => at.slice(11, 16);
/** The server's sentences end with a full stop, and so do these: one is enough. */
const withoutStop = (text: string) => text.replace(/\.\s*$/, '');

/** «40 с», with a space that does not break: a narrow row cut the unit off its number. */
export const secondsText = (seconds: number) => `${seconds}\u00a0с`;

/** «40 с · Sync Speaker», and the device it used to be when that changed. */
function howLongWhere(play: LastPlay): string {
    const device = play.sink ? ` · ${play.sink}` : '';
    const changed =
        play.sink && play.previous_sink && play.previous_sink !== play.sink
            ? ` · інший пристрій, ніж раніше (було: ${play.previous_sink})`
            : '';
    return `${secondsText(play.seconds)}${device}${changed}`;
}

/** The line under a slot's text: when it last played, or what went wrong. */
export function playLine(slot: AnnouncementSlot, now: string): PlayLine {
    const last = slot.last_play;
    const today = now.slice(0, 10);

    if (slot.play_on !== null) {
        const day = formatStartDate(slot.play_on);
        // A trial by hand before its moment is not the announcement itself.
        const itself = last !== null && last.at.slice(0, 16) >= `${slot.play_on}T${slot.time}`;
        if (last?.ok && itself) {
            const off = slot.enabled ? '' : ' · вимкнено після відтворення';
            return {
                tone: 'quiet',
                text: `Відтворено ${formatStartDate(dayOf(last.at))} о ${clockOf(last.at)}${off}`,
            };
        }
        // Only while it is still on: an ok play switches the slot off, so one
        // that is off sounded, or somebody called it off.
        if (slot.enabled && slot.play_on < today) {
            return {
                tone: 'danger',
                text: `${day} о ${slot.time} не відтворено - дата минула`,
            };
        }
    }

    // A play since the missed minute, by hand, is the newer news of the two.
    const sinceItsMinute = last !== null && last.at.slice(0, 16) >= `${today}T${slot.time}`;
    if (slot.missed_today && !sinceItsMinute) {
        // A slot for one day is also missed when its recording came too late.
        const why =
            slot.play_on === null
                ? 'сервер у цю хвилину не працював'
                : 'сервер не працював або запису ще не було';
        return {
            tone: 'danger',
            text: `Сьогодні о ${slot.time} не відтворено: ${why}.`,
        };
    }
    if (last === null) return { tone: 'quiet', text: 'Ще не відтворювалось.' };

    const isToday = dayOf(last.at) === today;
    if (!last.ok) {
        const when = isToday ? 'сьогодні' : formatStartDate(dayOf(last.at));
        const why = withoutStop(last.error ?? 'причину не записано');
        return {
            tone: 'danger',
            text: `Помилка ${when} о ${clockOf(last.at)}: ${why}. Натисніть «У цех», щоб відтворити зараз.`,
        };
    }
    return {
        tone: 'quiet',
        text: isToday
            ? `Сьогодні о ${clockOf(last.at)} відтворено · ${howLongWhere(last)}`
            : `Востаннє ${formatStartDate(dayOf(last.at))} о ${clockOf(last.at)} · ${howLongWhere(last)}`,
    };
}

/** How much of the words a row of the journal carries. */
const TEXT_CHARS = 60;

/** One row of «Журнал відтворень», in words. */
export function journalRow(play: AnnouncementPlay) {
    const chars = Array.from(play.text);
    return {
        day: formatStartDate(dayOf(play.at)),
        clock: clockOf(play.at),
        text:
            chars.length > TEXT_CHARS
                ? `${chars.slice(0, TEXT_CHARS).join('').trimEnd()}…`
                : play.text,
        source: play.source === 'schedule' ? 'за розкладом' : 'вручну',
        outcome: play.ok
            ? 'відтворено'
            : `помилка: ${withoutStop(play.error ?? 'причину не записано')}`,
        device: play.sink ?? '-',
    };
}
