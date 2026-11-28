import { useState } from 'react';

import type { TitleSettingDraft } from '@/api/director.api';
import { Button } from '@/components/ui';
import { titleWords, useTitleFit } from '@/features/control-panel/sections/batteries/useTitleFit';

/**
 * «Артикул на наклейці» («Ж-1f», owner 30.10.2026): the card's own layout for
 * its article on every sticker.
 *
 * Three choices, as the owner put them — leave it to the printer, say after
 * which word the second line starts, or print it in a narrower face. The
 * words are chips because the break is a word, not a character count: a
 * click on «PRO-6S3P-21700-EVE50E-01» puts «(стрлк)» on line 2, and the
 * preview above redraws with it before anything is saved. The narrower face
 * («Ж-1g», 17.11.2026) means «one line, in the widest narrower face that holds
 * it on each sticker»: the server tries C, then B, laid out by an upper bound
 * on each face's width, so the paper is never wider than the preview. It is
 * offered whenever the server lists a face (`measured_fonts`, C and B), and
 * the card stores the widest one.
 *
 * Whether a break fits a sticker is the server's answer (the notes under the
 * article and the save's refusal), never a count made here.
 */
type Mode = 'auto' | 'break' | 'font';

const AMBER =
    'Артикул друкується у два рядки — оберіть, після якого слова переносити, або дрібніший шрифт';

export default function TitleSettingField({
    name,
    value,
    onChange,
    canManage,
    batteryId = null,
}: {
    name: string;
    value: TitleSettingDraft;
    onChange: (next: TitleSettingDraft) => void;
    canManage: boolean;
    /** «НЛ-3b»: the saved card, so this reads the same answer as its notes. */
    batteryId?: number | null;
}) {
    // «Перенести…» picked but no word yet: the draft is still automatic, and
    // the chips are what the radio opened.
    const [picking, setPicking] = useState(false);
    const { data } = useTitleFit(name, value, batteryId);

    const words = titleWords(name);
    const mode: Mode =
        value.font !== null ? 'font' : value.break !== null || picking ? 'break' : 'auto';
    const breakStale = value.break !== null && value.break >= words.length;
    const measured = data?.measured_fonts ?? [];
    const narrower = measured[0] as TitleSettingDraft['font'] | undefined;
    const applied = data?.setting;
    const appliedAuto = !applied || (applied.break === null && applied.font === null);

    if (words.length === 0) return null;

    const choose = (next: Mode) => {
        setPicking(next === 'break');
        if (next === 'auto') onChange({ break: null, font: null });
        if (next === 'break') onChange({ break: value.break, font: null });
        if (next === 'font' && narrower) onChange({ break: null, font: narrower });
    };

    const single = words.length < 2;

    return (
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
            <legend className="mb-1 text-sm font-semibold text-ink">Артикул на наклейці</legend>
            <label className="flex min-h-11 items-center gap-2 text-sm text-ink md:min-h-8">
                <input
                    type="radio"
                    name="title-setting"
                    checked={mode === 'auto'}
                    disabled={!canManage}
                    onChange={() => choose('auto')}
                />
                Автоматично
            </label>
            <label className="flex min-h-11 items-center gap-2 text-sm text-ink md:min-h-8">
                <input
                    type="radio"
                    name="title-setting"
                    checked={mode === 'break'}
                    disabled={!canManage || single}
                    onChange={() => choose('break')}
                />
                Перенести на другий рядок після слова…
            </label>
            {single && (
                <span className="pl-6 text-xs text-ink-subtle">
                    В артикулі одне слово — переносити нічого
                </span>
            )}
            {mode === 'break' && !single && (
                <div
                    className="flex flex-wrap gap-1.5 pl-6"
                    role="group"
                    aria-label="Після якого слова перенести"
                >
                    {words.slice(0, -1).map((word, index) => {
                        const chosen = value.break === index + 1;
                        return (
                            <Button
                                key={`${index}-${word}`}
                                type="button"
                                size="sm"
                                variant={chosen ? 'primary' : 'outline'}
                                aria-pressed={chosen}
                                disabled={!canManage}
                                onClick={() => onChange({ break: index + 1, font: null })}
                            >
                                {word}
                            </Button>
                        );
                    })}
                </div>
            )}
            {breakStale && (
                <span className="pl-6 text-xs text-ink-subtle">
                    Слова, після якого переносили, в артикулі вже немає — друкується автоматично
                </span>
            )}
            <label className="flex min-h-11 items-center gap-2 text-sm text-ink md:min-h-8">
                <input
                    type="radio"
                    name="title-setting"
                    checked={mode === 'font'}
                    disabled={!canManage || (!narrower && mode !== 'font')}
                    onChange={() => choose('font')}
                />
                Дрібніший шрифт, в один рядок
            </label>
            {mode === 'font' && (
                <span className="pl-6 text-xs text-ink-subtle">
                    На екрані дрібніший шрифт показано з запасом ширини: на папері рядок вийде не
                    довшим.
                </span>
            )}
            {data?.auto_split && appliedAuto && (
                <span className="text-sm text-warning">{AMBER}</span>
            )}
        </fieldset>
    );
}
