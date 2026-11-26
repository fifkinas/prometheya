import type { TableDevice, TablePrinterState, TableWithDevices } from '@/api/production.api';
import type { BadgeTone } from '@/components/ui';
import { kyivDayClock } from '@/features/control-panel/sections/production/kyivClock';

/**
 * The words of a table's card and of the table picker («Я-20», «Я-21», plan
 * P-161 D3 and D6): what stands on a table, each device's state, the printer's.
 *
 * One file, so «Поставити на стіл…» on «Пристрої» and the card opened from the
 * scheme say the same thing about the same tablet.
 */

/**
 * The text a search compares: lower case, no spaces, hyphens or underscores.
 * «пайка13» finds «Пайка 1_3», «s13» finds `s1_3`, «A1-3» finds `a1_3`.
 */
export const foldForMatch = (text: string): string => text.toLowerCase().replace(/[\s_-]+/g, '');

/** Does the typed text name this table, by its code or its name? */
export function tableMatches(table: { code: string; label_uk: string }, text: string): boolean {
    const needle = foldForMatch(text);
    if (needle === '') return true;
    return (
        foldForMatch(table.code).includes(needle) || foldForMatch(table.label_uk).includes(needle)
    );
}

/** A device by what it is: «Планшет 2», «ПК station-1». */
export function deviceName(device: Pick<TableDevice, 'kind' | 'name'>): string {
    if (device.kind === 'pc') return `ПК ${device.name}`;
    return /^планшет/i.test(device.name) ? device.name : `Планшет ${device.name}`;
}

/** What stands on a table, in one line: «вільно», or the devices by name. */
export function standsLine(table: Pick<TableWithDevices, 'devices'>): string {
    return table.devices.length === 0 ? 'вільно' : table.devices.map(deviceName).join(', ');
}

/** A device's state as its row says it, with the badge's tone. */
export function deviceState(device: TableDevice): { text: string; tone: BadgeTone } {
    switch (device.state) {
        case 'online':
            return { text: "на зв'язку", tone: 'success' };
        case 'revoked':
            return { text: 'відкликано', tone: 'danger' };
        case 'pending':
            return { text: 'чекає підключення', tone: 'warning' };
        default:
            return { text: `мовчить з ${kyivDayClock(device.seen_at)}`, tone: 'warning' };
    }
}

/** A tablet's charge, the way «Пристрої» says it. */
export function deviceCharge(device: TableDevice): string | null {
    if (device.kind !== 'tablet') return null;
    const level = device.battery === null ? 'заряд невідомий' : `заряд ${device.battery} %`;
    if (device.plugged === true) return `${level}, заряджається`;
    return level;
}

/**
 * The table printer's state, honestly: a printer on a revoked PC is out of
 * reach whatever the card says about the printer itself (the `a1_0` case).
 */
export function printerState(printer: TablePrinterState): {
    text: string;
    tone: BadgeTone;
    broken: boolean;
} {
    if (!printer.is_active) return { text: 'принтер вимкнено', tone: 'warning', broken: true };
    switch (printer.state) {
        case 'online':
            return { text: "на зв'язку", tone: 'success', broken: false };
        case 'revoked':
            return { text: 'ПК відкликано, принтер недоступний', tone: 'danger', broken: true };
        case 'no_pc':
            return {
                text: 'ПК принтера прибрано, принтер недоступний',
                tone: 'danger',
                broken: true,
            };
        case 'pending':
            return { text: 'ПК принтера ще не підключено', tone: 'warning', broken: true };
        case 'server':
            return { text: 'друкує через сервер', tone: 'neutral', broken: false };
        default:
            return {
                text: `ПК принтера мовчить з ${kyivDayClock(printer.seen_at)}`,
                tone: 'warning',
                broken: true,
            };
    }
}

/** The heading a table is grouped under: its zone, then the two leftovers. */
export function groupOf(table: Pick<TableWithDevices, 'zone' | 'on_scheme'>): string {
    if (table.zone) return table.zone.label || 'Зона без назви';
    return table.on_scheme ? 'Поза зонами' : 'Прибрані';
}

/** Why somebody without the right cannot make a table from the picker. */
export const CREATE_NEEDS_RIGHT = 'Створити стіл може лише той, хто керує виробництвом.';
