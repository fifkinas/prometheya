import { CheckCircle2, CloudUpload, PencilLine, RotateCcw, UserCheck, Users } from 'lucide-react';
import type { ReactNode } from 'react';

import { Button } from '@/components/ui';
import { peopleCount, shiftDayWords } from '@/TabletApp/components/tabs/attendanceDay';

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
 *
 * **The fourth look — closed, and nobody handed it in («ДФ-1», 02.10.2026).**
 * Only «Моя явка сьогодні» on the control panel produces that: it closes the
 * empty shift it creates so the 17:40 export takes the mark. Opening the panel
 * used to put such a shift back to draft and hide the mark; now a look changes
 * nothing, and without this look the strip would read «здана» with no time and
 * send the holder to recall a report nobody wrote. It says what the shift
 * holds and offers the one way a crew gets into it.
 *
 * **The card («Р-27» pass 2, S4).** A surface card rather than a tinted
 * strip: «Зміна» as its heading, the state as a chip beside it, and the day
 * and the crew size on the line after — «пт 06.11 · 11 людей». The tint now
 * lives on the chip alone, which is what carries the state.
 */

export type ShiftStatus = 'draft' | 'closed' | 'exported';
type LookKey = ShiftStatus | 'selfMarked';

interface Look {
    /* Lower case: it is read as «Зміна: чернетка», one phrase, not a heading. */
    title: string;
    next: string;
    icon: ReactNode;
    /* Semantic tokens only (invariant 17) — no colour-named classes here. */
    chip: string;
    accent: string;
}

const LOOKS: Record<LookKey, Look> = {
    draft: {
        title: 'чернетка',
        next: 'Зміну ще не здано. Заповніть явку та виробіток і натисніть «Зберегти зміну».',
        icon: <PencilLine size={18} aria-hidden="true" />,
        chip: 'bg-warning/15 text-warning',
        accent: 'text-warning',
    },
    closed: {
        title: 'здана',
        next: 'Звіт піде у зведення о 17:40. Щось виправити - спершу «Відкликати звіти».',
        icon: <CheckCircle2 size={18} aria-hidden="true" />,
        chip: 'bg-success/15 text-success',
        accent: 'text-success',
    },
    selfMarked: {
        title: 'відмічено лише вас',
        next: 'Ви відмітили свою явку з панелі керування; бригаду в цій зміні не відмічено. Звіт із вашою відміткою піде у зведення о 17:40.',
        icon: <UserCheck size={18} aria-hidden="true" />,
        chip: 'bg-success/15 text-success',
        accent: 'text-success',
    },
    exported: {
        title: 'вивантажена',
        next: 'Табель уже на Google Drive. Правки - тільки через «Відкликати звіт», і тоді знадобиться нова корекція.',
        icon: <CloudUpload size={18} aria-hidden="true" />,
        chip: 'bg-info/15 text-info',
        accent: 'text-info',
    },
};

interface ShiftStatusBarProps {
    status: string;
    /**
     * ISO timestamp of the handover, so the strip can say «здана о 07:16».
     * `null` is the server saying nobody handed it in — on a closed shift,
     * the self-mark's look; omitted means «not known here» (the report view).
     */
    submittedAt?: string | null;
    /** Omitted where there is nothing to recall — the read-only report view. */
    onRecall?: () => void;
    recallPending?: boolean;
    /** The shift's date, ISO; with `people`, the line under the heading. */
    day?: string | undefined;
    /** How many people the crew holds today. */
    people?: number | undefined;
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
    day,
    people,
}: ShiftStatusBarProps) {
    // Anything unrecognised reads as a draft: the panel opens on `draft` when
    // there is no shift row yet, and inventing a fourth state on the screen
    // for a value the server should never send would be the less honest error.
    const known: ShiftStatus = ['draft', 'closed', 'exported'].includes(status)
        ? (status as ShiftStatus)
        : 'draft';
    const key: LookKey = known === 'closed' && submittedAt === null ? 'selfMarked' : known;
    const look = LOOKS[key];
    const submitted = key === 'closed' || key === 'exported';

    const crumb = [day && shiftDayWords(day), people != null && peopleCount(people)]
        .filter(Boolean)
        .join(' · ');

    return (
        <div
            data-shift-card
            className="flex flex-wrap items-start gap-3 rounded-lg border border-line bg-surface px-4 py-3"
            role="status"
        >
            {/* A basis, not flex-1: with a zero basis the button never wrapped
                and squeezed the text to a word a line on a phone. */}
            <div className="min-w-0 grow basis-64">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <h2 className="m-0 text-lg leading-tight font-bold text-ink">
                        Зміна<span className="sr-only">: </span>
                    </h2>
                    {/* The time is the proof. «здана» alone was a word the
                        foreman had already stopped believing. */}
                    <span
                        className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-sm font-semibold ${look.chip}`}
                    >
                        <span className={`shrink-0 ${look.accent}`}>{look.icon}</span>
                        <span className="inline-block first-letter:uppercase">
                            {look.title}
                            {submitted && atTime(submittedAt)}
                        </span>
                    </span>
                    {crumb && <span className="text-sm text-ink-muted tabular-nums">{crumb}</span>}
                </div>
                <p className="mt-1 text-sm text-ink-muted">{look.next}</p>
            </div>
            {submitted && onRecall && (
                <Button
                    variant="ghost"
                    size="md"
                    className="shrink-0"
                    onClick={onRecall}
                    isLoading={recallPending ?? false}
                >
                    <RotateCcw size={16} aria-hidden="true" />
                    {key === 'exported' ? 'Відкликати звіт' : 'Відкликати звіти'}
                </Button>
            )}
            {key === 'selfMarked' && onRecall && (
                <Button
                    variant="ghost"
                    size="md"
                    className="shrink-0"
                    onClick={onRecall}
                    isLoading={recallPending ?? false}
                >
                    <Users size={16} aria-hidden="true" />
                    Відкрити зміну для бригади
                </Button>
            )}
        </div>
    );
}
