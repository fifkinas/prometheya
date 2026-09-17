import type { TablePrinter } from '@/api/production.api';

/**
 * Which machine this table's labels come off, in one sentence («М-5»).
 *
 * The server's `detail` is preferred whenever it sent one: an agent that has
 * never enrolled, a station PC off the network and a PC that cannot see the
 * printer are three different errands, and only the server knows which — and
 * since when. Only the two working cases are worded here, because neither is a
 * fault anybody has to repair.
 *
 * Both screens that name a printer read this: the phone's «Стіл» tab and the
 * wall's station header. Two screens answering the same question answer it
 * with the same code, or the day the wording changes only one of them does.
 */
export function printerLine(printer: TablePrinter): string {
    if (printer.detail) return printer.detail;
    return printer.own
        ? `Принтер «${printer.label_uk}» — на зв'язку`
        : `Стіл без власного принтера — етикетки друкує «${printer.label_uk}»`;
}
