import type { RegisterTruck, ShipmentRegister, VoidedLine } from '@/api/shipments.api';
import { daysInRange, formatFullDate } from '@/lib/date';

import { kyivClock, kyivDayClock, kyivISODate } from '../../production/kyivClock';
import { periodRange } from '../lists/closedWords';
import { pieces } from '../words';
import { truckArticles, voidedWhy, type TruckArticle } from './truckEdit';

/** «Відвантаження» in words («ЗВ-10»): the periods, the summary, what was crossed out. */

/**
 * `recent` is how the register opens: no chip is lit and no day is asked, so
 * the server answers its own last days and says which. It is not a chip:
 * «Весь час» once lit by default here while only 90 days showed (17.12.2026).
 */
export type RegisterPeriod = 'recent' | 'today' | 'week' | 'month' | 'all' | 'custom';

/** The first day the server takes: «Весь час» asks from it, so it is every truck. */
export const ALL_TIME_FROM = '2000-01-01';

export const REGISTER_PERIODS: readonly { id: RegisterPeriod; label: string }[] = [
    { id: 'today', label: 'Сьогодні' },
    { id: 'week', label: 'Тиждень' },
    { id: 'month', label: 'Місяць' },
    { id: 'all', label: 'Весь час' },
    { id: 'custom', label: 'Свій період' },
];

export const WAYBILL_OPTIONS = [
    { id: 'any', label: 'Усі' },
    { id: 'with', label: 'З ТТН' },
    { id: 'without', label: 'Без ТТН' },
] as const;

/** What the register is searched by; kept by the tab while an order is open. */
export interface RegisterSearch {
    q: string;
    period: RegisterPeriod;
    from: string | null;
    to: string | null;
}

export function registerRange(
    { period, from, to }: Pick<RegisterSearch, 'period' | 'from' | 'to'>,
    today: string,
): { date_from?: string; date_to?: string } {
    if (period === 'recent') return {};
    if (period === 'all') return { date_from: ALL_TIME_FROM };
    if (period === 'today') return { date_from: today, date_to: today };
    return periodRange({ period, from, to }, today);
}

/**
 * Nothing was asked, so the server chose the days itself: the page says which,
 * and how to reach an older truck. Null where the period is the person's own.
 */
export function defaultPeriodWords(
    register: Pick<ShipmentRegister, 'period_default' | 'date_from'>,
    today: string,
): string | null {
    if (!register.period_default || register.date_from === null) return null;
    const days = daysInRange(register.date_from, today);
    return `Показано відправки за ${days} днів, від ${formatFullDate(register.date_from)}. Давніші знайде пошук або «Свій період».`;
}

/** What the row lists: what left, or on a cancelled truck what was to leave. */
export function truckLines(truck: RegisterTruck): TruckArticle[] {
    if (!truck.voided) return truckArticles(truck);
    // A count corrected before the cancelling would be counted twice.
    const cancelled = truck.voided_rows.filter((row) => !voidedWhy(row).corrected);
    return truckArticles({ rows: cancelled.length > 0 ? cancelled : truck.voided_rows });
}

export const linesTotal = (lines: readonly TruckArticle[]): number =>
    lines.reduce((sum, line) => sum + line.was, 0);

/** «о 13:54» on the day the truck left, «14.12 о 13:54» on a later one. */
function moment(at: string | null, sentAt: string | null): string {
    if (at === null) return '';
    const sameDay = sentAt !== null && kyivISODate(at) === kyivISODate(sentAt);
    return sameDay ? `о ${kyivClock(at)}` : kyivDayClock(at);
}

/** «скасовано о 13:54, Мельник Олег: невірні дані», or «було 1 920, виправлено …». */
export function voidedLine(row: VoidedLine, truck: Pick<RegisterTruck, 'sent_at' | 'voided'>) {
    const { corrected, reason } = voidedWhy(row);
    const done = corrected
        ? `було ${pieces(row.quantity)}, виправлено`
        : truck.voided
          ? 'скасовано'
          : `${pieces(row.quantity)} скасовано`;
    const by = [moment(row.voided_at, truck.sent_at), row.voided_by_name]
        .filter(Boolean)
        .join(', ');
    return `${done} ${by}${reason ? `: ${reason}` : ''}`;
}

/** The words of the truck's history, each once: a cancelled truck's rows share one. */
export function historyLines(truck: RegisterTruck): string[] {
    const many = new Set(truck.voided_rows.map((row) => row.battery_id)).size > 1;
    const lines = truck.voided_rows.map((row) => {
        const said = voidedLine(row, truck);
        const named = many && (!truck.voided || voidedWhy(row).corrected);
        return named ? `${row.article}: ${said}` : said;
    });
    return [...new Set(lines)];
}
