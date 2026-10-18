import type { StaffMember } from '@/api/admin.api';

/**
 * The «Прохід» line both person cards draw («ХК-3», design §4): where this
 * person stands in the Hik-Connect portal that opens the plant's door.
 *
 * Five sentences, one per state the server folds the mirror row to
 * (`services/hik_card.doors`). No line at all for an outside partner and for a
 * person the mirror has no row for (`door` null) — and for a state this
 * version of the site does not know, rather than a guess. The «Прохідна» day
 * line (first in, last out) is a different line with a different owner; this
 * one is drawn first.
 */
export type Door = NonNullable<StaffMember['door']>;

const KYIV_DAY = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
});

/** «17.10.2026» in Kyiv time, whatever the device's own zone. */
const kyivDay = (iso: string): string | null => {
    const moment = new Date(iso);
    return Number.isNaN(moment.getTime()) ? null : KYIV_DAY.format(moment);
};

const faceWords = (face: boolean | null): string =>
    face === true ? ' · обличчя є' : face === false ? ' · обличчя немає' : '';

export function doorLine(door: Door | null | undefined): string | null {
    if (!door) return null;
    const day = door.since ? kyivDay(door.since) : null;
    switch (door.status) {
        case 'active':
            return `Прохід: активний${day ? ` з ${day}` : ''}${faceWords(door.face)}`;
        case 'revoked':
            return `Прохід: доступ знято${day ? ` ${day}` : ''}`;
        case 'pending':
            return 'Прохід: очікує синхронізації';
        case 'failed':
            return door.error ? `Прохід: помилка — ${door.error}` : 'Прохід: помилка';
        case 'off':
            return 'Прохід: не налаштовано';
        default:
            return null;
    }
}
