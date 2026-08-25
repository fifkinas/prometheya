import { CheckCircle2, CloudUpload, PencilLine } from 'lucide-react';
import type { ReactNode } from 'react';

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
 * this shift next, and what to press if that is not what should happen. The
 * buttons themselves are untouched; only the reading of them changes.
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

export function ShiftStatusBar({ status }: { status: string }) {
    // Anything unrecognised reads as a draft: the panel opens on `draft` when
    // there is no shift row yet, and inventing a fourth state on the screen
    // for a value the server should never send would be the less honest error.
    const look = LOOKS[(status as ShiftStatus) in LOOKS ? (status as ShiftStatus) : 'draft'];

    return (
        <div
            className={`flex items-start gap-3 rounded-lg border px-4 py-3 ${look.frame}`}
            role="status"
        >
            <span className={`mt-0.5 shrink-0 ${look.accent}`}>{look.icon}</span>
            <div className="min-w-0">
                <p className={`text-sm font-semibold ${look.accent}`}>Зміна: {look.title}</p>
                <p className="mt-0.5 text-sm text-ink-muted">{look.next}</p>
            </div>
        </div>
    );
}
