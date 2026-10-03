import { tableCodeFromScan } from './stationHoming';

/**
 * What a scanner burst at a station is, decided in one place for every station
 * kind («Т-2a», 02.10.2026; the badge joined with «Т-1», 03.10.2026).
 *
 * Four answers:
 * - `serial` — ten digits, a unit label (`SERIAL_RE`, `core/serials.py`); the
 *   station records it;
 * - `badge` — twenty-five digits, a person's badge (`core/badges.py`); the
 *   station's header seats that person (`useBadgeSeat`) and the work screen
 *   records nothing. Digits, not a prefixed token, because a wedge scanner
 *   types through the keyboard layout and a Ukrainian layout turns letters
 *   into Cyrillic — digits arrive whole on every layout;
 * - `table` — a table's own sticker; that is the homing gesture of «О-4» (the
 *   PC is moved by scanning the sticker of the table it now stands at), so the
 *   station leaves it to `useStationHoming` and records nothing;
 * - `other` — anything else. It still goes to the server, whose refusal names
 *   the repair («Номер виробу — рівно 10 цифр…»): a second wording here would
 *   be one more sentence to keep in step with the scan route.
 */
export type ScanKind =
    | { kind: 'serial'; serial: string }
    | { kind: 'badge'; code: string }
    | { kind: 'table'; code: string }
    | { kind: 'other'; text: string };

const SERIAL = /^[0-9]{10}$/;
/** `BADGE_DIGITS` in `core/badges.py`. */
const BADGE = /^[0-9]{25}$/;

export function classifyScan(raw: string): ScanKind {
    const text = raw.trim();
    if (SERIAL.test(text)) return { kind: 'serial', serial: text };
    if (BADGE.test(text)) return { kind: 'badge', code: text };
    const code = tableCodeFromScan(text);
    if (code !== null) return { kind: 'table', code };
    return { kind: 'other', text };
}

/**
 * A burst the station's header answers, never the work screen: a table's
 * sticker (homing) or a badge (the seat). The three work screens drop these so
 * neither reaches the scan route as a malformed serial.
 */
export function isStationGesture(raw: string): boolean {
    const { kind } = classifyScan(raw);
    return kind === 'table' || kind === 'badge';
}
