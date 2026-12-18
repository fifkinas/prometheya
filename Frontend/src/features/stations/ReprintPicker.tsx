import { useState } from 'react';

import type { LabelRunView } from '@/api/production.api';
import {
    fateWord,
    LABEL_TONE,
    pickerLabels,
    rangeLabels,
    rangeLine,
} from '@/features/production/labelRun';
import { serialForPeople } from '@/lib/serial';
import { Action } from './runCardParts';
import { TYPE, type Variant } from './runCardType';
import type { ReprintPick } from './useReprintPick';

/** Rows drawn before «Ще N нижче»: what the wall's card holds beside its buttons (R-D). */
const PAGE = { station: 6, phone: 8 } as const;

interface ReprintPickerProps {
    run: LabelRunView;
    pick: ReprintPick;
    variant: Variant;
    /**
     * «Відсканувати останню цілу» needs a scanner: the wall has one, the
     * phone's camera is not wired to the card, so the phone picks by touch.
     */
    canScan: boolean;
}

/**
 * «Вийшли не всі» («ДР-4», P-166 D7, picture R-D): the run's labels with what
 * became of each, a tap for one label and a second tap for every label
 * between, or the scan of the last whole one; then the print of the chosen
 * («Надрукувати вибрані ще раз»). A scanned label is a pack already and is
 * not offered; a label the run itself still owes is «Продовжити друк»'s.
 */
export default function ReprintPicker({ run, pick, variant, canScan }: ReprintPickerProps) {
    const t = TYPE[variant];
    const station = variant === 'station';
    const rows = pickerLabels(run);
    const chosen = new Set(rangeLabels(run, pick.range).map((l) => l.serial));
    // The list opens two rows above the first label that can be picked, so
    // the scanned ones just before it say where the paper ends.
    const firstPickable = rows.findIndex((l) => l.pickable === true);
    const [from] = useState(() => Math.max(firstPickable - 2, 0));
    const [shown, setShown] = useState<number>(PAGE[variant]);
    const visible = rows.slice(from, from + shown);
    const below = Math.max(rows.length - from - shown, 0);
    const line = rangeLine(run, pick.range);

    return (
        <>
            <p className={`${t.body} text-ink-muted`}>
                {pick.scanArmed
                    ? 'Відскануйте останню цілу наклейку - вибрано буде всі після неї.'
                    : 'Торкніться наклейки - вибрано одну; торкніться другої - вибрано всі між ними.'}
            </p>
            <p className={`${t.header} font-semibold tnum text-ink`}>
                {line ?? 'Виберіть наклейки, які не вийшли.'}
            </p>
            {pick.note && (
                <p role="status" className={`${t.body} text-warning`}>
                    {pick.note}
                </p>
            )}
            <div className={`flex min-h-0 flex-col ${station ? 'overflow-y-auto' : ''}`}>
                <ul className="flex flex-col divide-y divide-line">
                    {visible.map((label) => {
                        const word = fateWord(label, run.confirm_mode);
                        const picked = chosen.has(label.serial);
                        const rowClass = `flex w-full items-center justify-between gap-4 ${station ? 'min-h-st-action px-[1vmin]' : 'min-h-12 px-2'}`;
                        const serial = (
                            <span
                                className={`${station ? 'text-st-header' : 'text-base'} font-semibold tnum ${label.pickable ? 'text-ink' : 'text-ink-muted'}`}
                            >
                                {serialForPeople(label.serial)}
                            </span>
                        );
                        return (
                            <li key={label.serial}>
                                {label.pickable ? (
                                    <button
                                        type="button"
                                        aria-pressed={picked}
                                        className={`${rowClass} border-l-4 text-left ${picked ? 'border-st-accent bg-st-accent/15' : 'border-transparent hover:bg-surface-hover'}`}
                                        onClick={() => pick.tap(label.serial)}
                                    >
                                        {serial}
                                        <span className={`${t.body} ${LABEL_TONE[word.tone]}`}>
                                            {word.text}
                                        </span>
                                    </button>
                                ) : (
                                    <div className={`${rowClass} border-l-4 border-transparent`}>
                                        {serial}
                                        <span className={`${t.body} ${LABEL_TONE[word.tone]}`}>
                                            {word.text}
                                        </span>
                                    </div>
                                )}
                            </li>
                        );
                    })}
                </ul>
                {below > 0 && (
                    <button
                        type="button"
                        className={`self-start ${station ? 'px-[1vmin] py-[0.6vmin]' : 'px-2 py-2'} ${t.body} text-ink-muted underline-offset-4 hover:underline`}
                        onClick={() => setShown((n) => n + PAGE[variant])}
                    >
                        {`Ще ${below} нижче`}
                    </button>
                )}
            </div>
            {pick.error && (
                <p role="alert" className={`${t.body} font-semibold text-danger`}>
                    {pick.error}
                </p>
            )}
            <div
                className={`flex ${station ? 'mt-auto gap-[1.5vmin] [&>*]:flex-1' : 'flex-col gap-3'}`}
            >
                {canScan && (
                    <Action
                        variant={variant}
                        tone="outline"
                        pressed={pick.scanArmed}
                        disabled={pick.pending}
                        onClick={pick.armScan}
                    >
                        Відсканувати останню цілу
                    </Action>
                )}
                <Action
                    variant={variant}
                    tone="primary"
                    disabled={pick.count === 0}
                    isLoading={pick.pending}
                    onClick={pick.print}
                >
                    Надрукувати вибрані ще раз
                </Action>
            </div>
        </>
    );
}
