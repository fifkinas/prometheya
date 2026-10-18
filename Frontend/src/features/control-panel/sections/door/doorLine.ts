import type { DoorMark, Presence } from '@/api/door.api';
import { REASON_LABELS } from '@/features/control-panel/sections/director.utils';

/**
 * The words the door's day is said in — one module, because four screens say
 * it: the «Прохідна» tab, the person's card on the board, the dossier's
 * «Присутність», and the Excel (which the server writes the same way).
 *
 * The four forms («ХК-6», design §6):
 *   «07:52 → 17:48 · 9 г 56 хв · перерви 1 г 10 хв · чисто 8 г 46 хв»
 *   «прийшов 07:52, ще на заводі»
 *   «07:52, виходу немає»
 *   «подій немає»
 * The card and the dossier put «Прохідна: » in front.
 */

const CLOCK = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
});

/** «07:52» in the plant's time, whatever the browser's zone. */
export const clockOf = (iso: string | null | undefined): string =>
    iso ? CLOCK.format(new Date(iso)) : '—';

/** «9 г 56 хв», «45 хв», «8 г»; a dash when the day has no span. */
export function duration(minutes: number | null | undefined): string {
    if (minutes === null || minutes === undefined) return '—';
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    if (hours && rest) return `${hours} г ${rest} хв`;
    if (hours) return `${hours} г`;
    return `${rest} хв`;
}

export const NO_EVENTS = 'подій немає';

/** The day in one line, without the «Прохідна: » prefix. */
export function doorLine(presence: Presence | null | undefined): string {
    if (!presence) return NO_EVENTS;
    const came = clockOf(presence.first_in);
    if (presence.status === 'at_work') return `прийшов ${came}, ще на заводі`;
    if (presence.status === 'no_exit' || !presence.last_out) return `${came}, виходу немає`;
    return [
        `${came} → ${clockOf(presence.last_out)}`,
        duration(presence.span_minutes),
        `перерви ${duration(presence.break_minutes ?? 0)}`,
        `чисто ${duration(presence.net_minutes)}`,
    ].join(' · ');
}

/** The foreman's settled mark beside the door's figure: «відм. 9 г», «Лікарняний», «—». */
export function markWords(mark: DoorMark | null | undefined): string {
    if (!mark) return '—';
    if (!mark.is_present) {
        return (mark.absence_reason && REASON_LABELS[mark.absence_reason]) || 'відсутній';
    }
    return `відм. ${duration(mark.hours * 60 + mark.minutes)}`;
}
