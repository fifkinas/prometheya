import type { LabelRunLabel, LabelRunView } from '@/api/production.api';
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
