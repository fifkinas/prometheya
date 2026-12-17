import { AlertTriangle } from 'lucide-react';

import type { TitleFit, TitleSettingDraft } from '@/api/director.api';
import {
    AUTO_TITLE_SETTING,
    useTitleFit,
} from '@/features/control-panel/sections/batteries/useTitleFit';

/**
 * «Ж-1e»: how this name prints, one line per sticker, in the server's words.
 *
 * Nothing here counts characters. The server lays the name out with the label
 * builders themselves (`printer_service.title_fit_report`) on the roll each
 * kind goes to today, so «2 рядки» under the field is what the printer will
 * do — a roll change in «Принтери та формати» moves this note without a
 * deploy. A note, not a gate: the save is refused only by the name rule and
 * by a card setting («Ж-1f») a sticker cannot hold, and a sticker two lines
 * cannot hold is refused when it is printed, in a sentence naming the name.
 *
 * `setting` is the card's own layout for the article, unsaved, so the notes
 * say what the card would print with it.
 *
 * «НЛ-3b» (P-176 D3): each line is the sticker's caption and the server's
 * `fit` — «58×40 — в один рядок», «у два рядки», the engine's refusal, or on
 * «Шрифт принтера» the estimate's warning, which says «Приблизно» itself and
 * carries the triangle, so it never speaks by colour alone. A saved card is
 * asked with its id: its characteristic rows bound the big sticker's name.
 * An older server without `fit` gets the «Ж-1e» note as before.
 */
export default function TitleFitNotes({
    name,
    setting = AUTO_TITLE_SETTING,
    batteryId = null,
}: {
    name: string;
    setting?: TitleSettingDraft;
    batteryId?: number | null;
}) {
    const { data, isError } = useTitleFit(name, setting, batteryId);

    if (name === '') return null;
    if (isError) {
        return (
            <span className="text-sm text-ink-muted">
                Не вдалося дізнатися, як назва ляже на наклейки, - сервер не відповів
            </span>
        );
    }
    if (!data || data.labels.length === 0) return null;

    return (
        <ul className="flex flex-col gap-0.5" aria-label="Як назва ляже на наклейки">
            {data.labels.map((label) => (
                <FitLine key={label.kind} label={label} />
            ))}
        </ul>
    );
}

function FitLine({ label }: { label: TitleFit['labels'][number] }) {
    if (label.fit === undefined) {
        return (
            <li
                className={
                    label.lines === null
                        ? 'text-sm font-semibold text-danger'
                        : 'text-sm text-ink-muted'
                }
            >
                {label.note}
            </li>
        );
    }
    const text = `${label.caption} · ${label.fit}`;
    if (label.fit_state === 'warn') {
        return (
            <li className="flex items-start gap-1.5 text-sm text-ink">
                <AlertTriangle
                    aria-hidden="true"
                    className="mt-0.5 h-4 w-4 shrink-0 text-warning"
                />
                <span>{text}</span>
            </li>
        );
    }
    return (
        <li
            className={
                label.fit_state === 'refused'
                    ? 'text-sm font-semibold text-danger'
                    : 'text-sm text-ink-muted'
            }
        >
            {text}
        </li>
    );
}
