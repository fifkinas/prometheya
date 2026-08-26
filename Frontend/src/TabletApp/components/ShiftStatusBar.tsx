import { CheckCircle2, CloudUpload, PencilLine, RotateCcw } from 'lucide-react';
import type { ReactNode } from 'react';

import { Button } from '@/components/ui';

/**
 * Where the shift is, and what happens next — said in words.
 *
 * The state used to live in a coloured dot beside eleven characters of grey
 * text in the sticky bar, and that span was `hidden sm:flex`: on a phone the
 * only indication of whether the day had been handed in at all was that one
 * button read «Перезаписати зміну» instead of «Зберегти зміну». A person who
 * does this once a day re-reads the button every time to work out where they
 * are, which is the definition of an interface that is not obvious.
 *
 * So the state is stated: a strip at the top of the panel, at every width,
 * naming the state and then the one sentence that matters — what happens to
 * this shift next, and what to press if that is not what should happen.
 *
 * **«Відкликати» lives here, and deliberately not in the sticky bar.** It used
 * to sit in that bar, immediately left of «Зберегти зміну» — and it only
 * appeared once the shift was submitted, which is to say it materialised under
 * the foreman's thumb at the exact instant the submit succeeded, in the strip
 * he had just tapped twice (the confirmation modal is `placement="bottom"`, so
 * its «Так, відправити» sits in that same band). On 26.08.2026 shift #491 was
 * submitted at 07:16:07 and recalled by its own foreman at 07:16:10 — three
 * seconds — and the panel he was left looking at said «Зберегти зміну» again,
 * which he reported as «нажимаю здати, а нічого не відбувається». Six of his
 * previous shifts never reached the report at all.
 *
 * A destructive action must not appear where a finger already is. Up here it
 * is next to the sentence that explains why one would want it, and a stray tap
 * in the action bar can no longer undo the day's work.
 */

export type ShiftStatus = 'draft' | 'closed' | 'exported';

interface Look {
    /* Lower case: it is read as «Зміна: чернетка», one phrase, not a heading. */
    title: string;
    next: string;
    icon: ReactNode;
    /* Semantic tokens only (invariant 17) — no colour-named classes here. */
    frame: string;
    accent: string;
}

const LOOKS: Record<ShiftStatus, Look> = {
    draft: {
        title: 'чернетка',
        next: 'Зміну ще не здано. Заповніть явку та виробіток і натисніть «Зберегти зміну».',
        icon: <PencilLine size={18} aria-hidden="true" />,
        frame: 'border-accent/30 bg-accent/10',
        accent: 'text-accent-text',
    },
    closed: {
        title: 'здана',
        next: 'Звіт піде у зведення о 17:40. Щось виправити — спершу «Відкликати звіти».',
        icon: <CheckCircle2 size={18} aria-hidden="true" />,
        frame: 'border-success/30 bg-success/10',
        accent: 'text-success',
    },
    exported: {
        title: 'вивантажена',
        next: 'Табель уже на Google Drive. Правки — тільки через «Відкликати звіт», і тоді знадобиться нова корекція.',
        icon: <CloudUpload size={18} aria-hidden="true" />,
        frame: 'border-info/30 bg-info/10',
        accent: 'text-info',
    },
};

interface ShiftStatusBarProps {
    status: string;
    /** ISO timestamp of the handover, so the strip can say «здана о 07:16». */
    submittedAt?: string | null;
    /** Omitted where there is nothing to recall — the read-only report view. */
    onRecall?: () => void;
    recallPending?: boolean;
}

/** «07:16», in the tablet's own timezone. Anything unparseable simply vanishes. */
function atTime(iso: string | null | undefined): string {
    if (!iso) return '';
    const d = new Date(iso);
    return Number.isNaN(d.getTime())
        ? ''
        : ` о ${d.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })}`;
}

export function ShiftStatusBar({
    status,
    submittedAt,
    onRecall,
    recallPending,
}: ShiftStatusBarProps) {
    // Anything unrecognised reads as a draft: the panel opens on `draft` when
    // there is no shift row yet, and inventing a fourth state on the screen
    // for a value the server should never send would be the less honest error.
    const key: ShiftStatus = (status as ShiftStatus) in LOOKS ? (status as ShiftStatus) : 'draft';
    const look = LOOKS[key];
    const submitted = key === 'closed' || key === 'exported';

    return (
        <div
            className={`flex flex-wrap items-start gap-3 rounded-lg border px-4 py-3 ${look.frame}`}
            role="status"
        >
            <span className={`mt-0.5 shrink-0 ${look.accent}`}>{look.icon}</span>
            <div className="min-w-0 flex-1">
                <p className={`text-sm font-semibold ${look.accent}`}>
                    {/* The time is the proof. «здана» alone was a word the
                        foreman had already stopped believing. */}
                    Зміна: {look.title}
                    {submitted && atTime(submittedAt)}
                </p>
                <p className="mt-0.5 text-sm text-ink-muted">{look.next}</p>
            </div>
            {submitted && onRecall && (
                <Button
                    variant="ghost"
                    size="sm"
                    className="shrink-0"
                    onClick={onRecall}
                    isLoading={recallPending ?? false}
                >
                    <RotateCcw size={16} aria-hidden="true" />
                    {key === 'exported' ? 'Відкликати звіт' : 'Відкликати звіти'}
                </Button>
            )}
        </div>
    );
}
