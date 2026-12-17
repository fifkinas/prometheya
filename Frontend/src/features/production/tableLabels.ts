import type { TableLabelRow, TableLabelRun, TableLabels } from '@/api/production.api';
import { eventStageLabel } from './stageLabels';

/**
 * The words of a table's «Передрукувати» pane («ДР-6», P-169), in one place
 * for the wall and the phone, as `unitRowState.ts` is for the rows.
 *
 * Every time is Kyiv time whatever the device's zone: a tablet set to UTC
 * would otherwise date a run two hours off from the paper on the bench.
 */

const KYIV_DAY = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
});

const KYIV_HM = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
});

function parsed(iso: string): Date | null {
    const date = new Date(iso);
    return Number.isNaN(date.getTime()) ? null : date;
}

/** «28.11». */
export function kyivDay(iso: string): string {
    const date = parsed(iso);
    return date === null ? '' : KYIV_DAY.format(date);
}

/** «28.11 о 09:41». */
export function kyivDayTime(iso: string): string {
    const date = parsed(iso);
    return date === null ? '' : `${KYIV_DAY.format(date)} о ${KYIV_HM.format(date)}`;
}

/**
 * The run's head (F2): when, what, for which order, and how much of its paper
 * is still paper:
 * «28.11 о 09:41 · PRO-48V · Замовлення № 12 · не відскановано 3 із 20».
 * The count is the run's whole paper, not the rows the cap kept, so a head
 * never says fewer than the run holds.
 */
export function runHead(run: TableLabelRun): string {
    const order = run.order_id === null ? 'без замовлення' : `Замовлення № ${run.order_id}`;
    return [
        kyivDayTime(run.printed_at),
        run.product ?? 'Виріб не вказано',
        order,
        `не відскановано ${run.open} із ${run.paper}`,
    ].join(' · ');
}

/**
 * «ДР-4»: the mark on a label nobody has said came out — the panel's
 * «Продовжити» never answers for paper it cannot see and leaves it here; the
 * row's «Передрукувати» is the one press that settles it.
 */
export const UNCERTAIN_LABEL_WORD = 'Невідомо, чи вийшла';

/** Whether a row of the run is a label nobody has said came out. */
export function isUncertainLabel(run: TableLabelRun, serial: string): boolean {
    return run.uncertain?.includes(serial) ?? false;
}

/** «Показано 200 з 340 — найновіші», or null while every open label is shown. */
export function capLine(open: NonNullable<TableLabels['open']>): string | null {
    return open.total > open.shown ? `Показано ${open.shown} з ${open.total} - найновіші` : null;
}

/**
 * Where a found label was printed (F4): «надруковано на «Збирання 1» 28.11».
 * A label minted before «ДР-1» has no run of labels and so no table.
 */
export function printedWhere(row: TableLabelRow): string {
    const day = kyivDay(row.printed_at);
    return row.printed_table === null
        ? `надруковано ${day}`
        : `надруковано на «${row.printed_table}» ${day}`;
}

export interface LabelStep {
    key: string;
    text: string;
}

/**
 * An opened row (F3): the print, then every scan and reprint in time order,
 * each with its time and its table.
 */
export function labelSteps(row: TableLabelRow): LabelStep[] {
    const at = (stage: string, iso: string, table: string | null) =>
        [stage, kyivDayTime(iso), table].filter(Boolean).join(' · ');
    return [
        { key: 'printed', text: at('Надруковано', row.printed_at, row.printed_table) },
        ...row.steps.map((step, index) => ({
            key: `${index}-${step.stage}-${step.at}`,
            text: at(eventStageLabel(step.stage), step.at, step.table),
        })),
    ];
}

/**
 * F7: whether the server's answer carries the pane at all. A server from
 * before «ДР-6» answers 404 or a payload without `open`, and the pane then
 * keeps the page's last-run list rather than drawing an empty one.
 */
export function hasServerPane(data: TableLabels | undefined): data is TableLabels & {
    open: NonNullable<TableLabels['open']>;
} {
    return data?.open !== undefined && Array.isArray(data.open.runs);
}

/** Whether the table has any label of its own to show: the toggle's condition (F1). */
export function tableHasLabels(data: TableLabels | undefined): boolean {
    return hasServerPane(data) && (data.open.total > 0 || (data.scanned ?? 0) > 0);
}
