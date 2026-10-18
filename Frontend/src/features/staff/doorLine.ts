import type { StaffMember } from '@/api/admin.api';

/**
 * The «Прохід» line both person cards draw («ХК-3», design §4): where this
 * person stands in the Hik-Connect portal that opens the plant's door.
 *
 * Seven sentences, one per state the server folds the mirror row to
 * (`services/hik_card.doors`). No line at all for an outside partner and for a
 * person the mirror has no row for (`door` null) — and for a state this
 * version of the site does not know, rather than a guess. The «Прохідна» day
 * line (first in, last out) is a different line with a different owner; this
 * one is drawn first.
 */
export type Door = NonNullable<StaffMember['door']>;
// The archive list carries the same shape (`DoorSchema`).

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
        case 'revoke_waiting':
            // A leaver whose door is still open: nobody can yet say which way
            // takes it («ХК-1b»), and the card says so instead of a guess.
            return 'Прохід: доступ ще не знято — спосіб визначить проба';
        case 'failed':
            return door.error ? `Прохід: помилка — ${door.error}` : 'Прохід: помилка';
        case 'gone':
            // A leaver the portal no longer holds: nothing to take, nothing owed.
            return 'Прохід: у порталі запису немає — доступу немає';
        case 'off':
            // The portal still opens the door; only the site stopped writing.
            return 'Прохід: синхронізацію вимкнено';
        default:
            return null;
    }
}
