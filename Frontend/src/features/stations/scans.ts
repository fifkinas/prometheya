import { tableCodeFromScan } from './stationHoming';

/**
 * What a scanner burst at a station is, decided in one place for every station
 * kind («Т-2a», 02.10.2026).
 *
 * Three answers today:
 * - `serial` — ten digits, a unit label (`SERIAL_RE`, `core/serials.py`); the
 *   station records it;
 * - `table` — a table's own sticker; that is the homing gesture of «О-4» (the
 *   PC is moved by scanning the sticker of the table it now stands at), so the
 *   station leaves it to `useStationHoming` and records nothing;
 * - `other` — anything else. It still goes to the server, whose refusal names
 *   the repair («Номер виробу — рівно 10 цифр…»): a second wording here would
 *   be one more sentence to keep in step with the scan route.
 *
 * The badge of «Т-1» (`PMB.` + a token) joins as a fourth answer here, and the
 * three stations need not change again.
 */
export type ScanKind =
    | { kind: 'serial'; serial: string }
    | { kind: 'table'; code: string }
    | { kind: 'other'; text: string };

const SERIAL = /^[0-9]{10}$/;

export function classifyScan(raw: string): ScanKind {
    const text = raw.trim();
    if (SERIAL.test(text)) return { kind: 'serial', serial: text };
    const code = tableCodeFromScan(text);
    if (code !== null) return { kind: 'table', code };
    return { kind: 'other', text };
}
