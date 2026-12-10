import type { LabelRunLabel, LabelRunView } from '@/api/production.api';
import { plural } from '@/lib/plural';
import { serialForPeople } from '@/lib/serial';

/**
 * What the run card says about a unit run («ДР-2», P-166 D3/D6), shared by
 * the station's card, its phone twin and the panel's «Запуски друку».
 *
 * Every number here is read from the run's own labels as the server keeps
 * them (`label_run_items`, «ДР-1»); nothing is counted on the screen that the
 * server did not write. The one exception is the person's answer to
 * «Наклейка № … вийшла цілою?», held on the card until it travels with
 * «Продовжити друк» or «Не друкувати решту» — the server has no route that
 * takes it alone, and the counter says what that answer will make of the run.
 */

export const RUN_PRINTING = 'printing';
export const RUN_STOPPED = 'stopped';
export const RUN_DONE = 'done';
export const RUN_CLOSED = 'closed';

/** A run somebody still has to see through: printing, or stopped and undecided. */
export function isOpenRun(run: LabelRunView | null | undefined): run is LabelRunView {
    return run != null && (run.state === RUN_PRINTING || run.state === RUN_STOPPED);
}

export type LabelTone = 'accent' | 'success' | 'warning' | 'muted';

/** The tone of a label's word, as semantic text tokens. */
export const LABEL_TONE: Record<LabelTone, string> = {
    accent: 'text-st-accent',
    success: 'text-success',
    warning: 'text-warning',
    muted: 'text-ink-muted',
};

/**
 * A label's state in one word. `sent` is «друкується» on a printer that
 * answers and «надіслано» on the server's own printers, which never do:
 * there the label stays `sent` for good and «друкується» would never end.
 */
export function labelWord(
    label: Pick<LabelRunLabel, 'state'>,
    confirmMode: string | null,
): { text: string; tone: LabelTone } {
    switch (label.state) {
        case 'printed':
            return { text: 'надруковано', tone: 'success' };
        case 'sent':
            return confirmMode === null
                ? { text: 'надіслано', tone: 'muted' }
                : { text: 'друкується', tone: 'accent' };
        case 'unconfirmed':
            return { text: 'невідомо', tone: 'warning' };
        case 'failed':
            return { text: 'не надруковано', tone: 'warning' };
        case 'dropped':
            return { text: 'не друковано', tone: 'muted' };
        default:
            return { text: 'не надіслано', tone: 'muted' };
    }
}

/** What `printed` rests on, said to the panel in a few words. */
export function confirmModeWord(mode: string | null): string {
    if (mode === 'printer') return 'повідомляє про кожну наклейку';
    if (mode === 'ack') return 'приймає наклейки, про папір не повідомляє';
    return 'нічого не повідомляє';
}

/** The labels that reached the printer, the newest first — «Останні наклейки». */
export function lastLabels(run: LabelRunView, n = 5): LabelRunLabel[] {
    return run.labels
        .filter((label) => label.state !== 'queued' && label.state !== 'dropped')
        .sort((a, b) => b.position - a.position)
        .slice(0, n);
}

/** The labels that may have paper (`unconfirmed`), in the run's order. */
export function uncertainLabels(run: LabelRunView): LabelRunLabel[] {
    return run.labels
        .filter((label) => label.state === 'unconfirmed')
        .sort((a, b) => a.position - b.position);
}

/** On the server's own printers `sent` is all anybody will ever know of a label. */
function sentOnSilentPrinter(run: LabelRunView): number {
    return run.confirm_mode === null ? run.labels.filter((l) => l.state === 'sent').length : 0;
}

/**
 * How many labels the counter calls done, with the person's answer applied:
 * «Так, ціла» counts the label that may have paper.
 */
export function doneCount(run: LabelRunView, answer: boolean | null = null): number {
    const answered = answer === true ? uncertainLabels(run).length : 0;
    return run.printed + sentOnSilentPrinter(run) + answered;
}

/**
 * What «Продовжити друк: ще N» and «Не друкувати решту (N)» name: the owed
 * labels, plus the one that may have paper unless the person said it is whole.
 */
export function remainingCount(run: LabelRunView, answer: boolean | null): number {
    return run.owed + (answer === true ? 0 : uncertainLabels(run).length);
}

/** The number the stopped card's title names: the label it stopped on. */
export function stoppedAt(run: LabelRunView): string | null {
    const owed = run.labels
        .filter((l) => l.state === 'queued' || l.state === 'failed')
        .sort((a, b) => a.position - b.position);
    return run.uncertain ?? owed[0]?.serial ?? run.in_hand;
}

/**
 * B2 (D6): a printer that cannot be asked gets the wider question
 * («Яка наклейка вийшла останньою цілою?») instead of one label's yes or no.
 *
 * The server's answer is one word for every uncertain label at once
 * (`uncertain_printed`), so the list offers exactly the two picks it can
 * carry: the last uncertain label (all of them came out) and the label just
 * before the first uncertain one (none did). An older label would need its
 * acked label printed again — «Вийшли не всі», «ДР-4» — and is not offered.
 * With no label before the uncertain one, the card asks the plain question.
 */
export function needsPick(run: LabelRunView): boolean {
    return run.confirm_mode === null && pickRows(run).some((row) => row.answer === false);
}

export interface PickRow {
    label: LabelRunLabel;
    /** What picking this label answers; null = shown, not pickable. */
    answer: boolean | null;
}

export function pickRows(run: LabelRunView): PickRow[] {
    const uncertain = uncertainLabels(run);
    const first = uncertain[0];
    const last = uncertain[uncertain.length - 1];
    if (!first || !last) return [];
    const before = run.labels.find((l) => l.position === first.position - 1);
    const rows: PickRow[] = [...uncertain]
        .reverse()
        .map((label) => ({ label, answer: label === last ? true : null }));
    if (before && before.state !== 'queued') rows.push({ label: before, answer: false });
    return rows;
}

/**
 * What a scanned label answers while the run is stopped, or null when the
 * scan is not an answer (and is then the scan it always was).
 */
export function answerForScan(run: LabelRunView, serial: string): boolean | null {
    if (run.state !== RUN_STOPPED || run.uncertain === null) return null;
    if (needsPick(run)) {
        const row = pickRows(run).find((r) => r.label.serial === serial);
        return row?.answer ?? null;
    }
    return uncertainLabels(run).some((l) => l.serial === serial) ? true : null;
}

/** «Замовлення № 41 · PRO-…», or the article alone on a run by article. */
export function runSubjectLine(run: LabelRunView): string | null {
    const name = run.battery_name ?? null;
    if (run.order_id !== null) return name ? `Замовлення № ${run.order_id} · ${name}` : null;
    return name;
}

/** The stopped card's title: «Друк зупинився на № …». */
export function stoppedTitle(run: LabelRunView): string {
    const at = stoppedAt(run);
    return at ? `Друк зупинився на ${serialForPeople(at)}` : 'Друк зупинився';
}

// ---------------------------------------------------------------------------
// «Вийшли не всі» («ДР-4», P-166 D7): one label or a range of a run, again
// ---------------------------------------------------------------------------

const CLOCK = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
});

/** «10:51» in the plant's time, or null for a moment that does not parse. */
function kyivClock(iso: string | null | undefined): string | null {
    if (!iso) return null;
    const at = new Date(iso);
    return Number.isNaN(at.getTime()) ? null : CLOCK.format(at);
}

/**
 * The labels the picker lists, in print order: every label that reached the
 * printer. A never-sent or dropped label has no paper to miss and is left out.
 */
export function pickerLabels(run: LabelRunView): LabelRunLabel[] {
    return run.labels
        .filter((label) => label.state !== 'queued' && label.state !== 'dropped')
        .sort((a, b) => a.position - b.position);
}

/** Whether «Вийшли не всі» has anything to offer: the server marks the pickable. */
export function canReprintFrom(run: LabelRunView | null | undefined): run is LabelRunView {
    return (
        run != null &&
        run.state !== RUN_PRINTING &&
        run.labels.some((label) => label.pickable === true)
    );
}

/** What became of a label, as the picker says it (R-D). */
export function fateWord(
    label: LabelRunLabel,
    confirmMode: string | null,
): { text: string; tone: LabelTone } {
    if (label.scanned) {
        const at = kyivClock(label.scanned_at);
        return {
            text: at ? `відскановано о ${at} — наклейка є` : 'відскановано — наклейка є',
            tone: 'muted',
        };
    }
    if (label.reprinted) return { text: 'передруковано', tone: 'success' };
    return labelWord(label, confirmMode);
}

/** Two labels of one run; the same label twice is that one label. */
export interface ReprintRange {
    first: string;
    last: string;
}

/** The pickable labels from `first` to `last`, whichever way round, in print order. */
export function rangeLabels(run: LabelRunView, range: ReprintRange | null): LabelRunLabel[] {
    if (range === null) return [];
    const at = (serial: string) => run.labels.find((l) => l.serial === serial)?.position;
    const a = at(range.first);
    const b = at(range.last);
    if (a === undefined || b === undefined) return [];
    const [low, high] = a <= b ? [a, b] : [b, a];
    return run.labels
        .filter((l) => l.pickable === true && l.position >= low && l.position <= high)
        .sort((x, y) => x.position - y.position);
}

/**
 * A tap on a label: with nothing chosen, or a range already chosen, that
 * label alone; with one label chosen, everything between the two.
 */
export function tapRange(range: ReprintRange | null, serial: string): ReprintRange {
    if (range !== null && range.first === range.last && range.first !== serial) {
        return { first: range.first, last: serial };
    }
    return { first: serial, last: serial };
}

/**
 * «Відсканувати останню цілу»: the range starts after the scanned label and
 * runs to the run's last pickable one. A number outside the run, or one with
 * nothing pickable after it, says so instead.
 */
export function rangeAfter(
    run: LabelRunView,
    serial: string,
): { range: ReprintRange; problem: null } | { range: null; problem: string } {
    const whole = run.labels.find((l) => l.serial === serial);
    if (!whole) {
        return {
            range: null,
            problem: `Наклейки ${serialForPeople(serial)} немає в цьому запуску — відскануйте наклейку з його списку.`,
        };
    }
    const after = run.labels
        .filter((l) => l.pickable === true && l.position > whole.position)
        .sort((a, b) => a.position - b.position);
    const first = after[0];
    const last = after[after.length - 1];
    if (!first || !last) {
        return {
            range: null,
            problem: `Після ${serialForPeople(serial)} немає наклейок, які можна надрукувати ще раз.`,
        };
    }
    return { range: { first: first.serial, last: last.serial }, problem: null };
}

/** «З № … по № … — 12 наклейок», or the one label. */
export function rangeLine(run: LabelRunView, range: ReprintRange | null): string | null {
    const chosen = rangeLabels(run, range);
    const first = chosen[0];
    const last = chosen[chosen.length - 1];
    if (!first || !last) return null;
    if (first === last) return `${serialForPeople(first.serial)} — 1 наклейка`;
    const word = plural(chosen.length, 'наклейка', 'наклейки', 'наклейок');
    return `З ${serialForPeople(first.serial)} по ${serialForPeople(last.serial)} — ${chosen.length} ${word}`;
}
