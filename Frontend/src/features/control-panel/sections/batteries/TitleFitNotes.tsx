import type { TitleSettingDraft } from '@/api/director.api';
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
 */
export default function TitleFitNotes({
    name,
    setting = AUTO_TITLE_SETTING,
}: {
    name: string;
    setting?: TitleSettingDraft;
}) {
    const { data, isError } = useTitleFit(name, setting);

    if (name === '') return null;
    if (isError) {
        return (
            <span className="text-sm text-ink-muted">
                Не вдалося дізнатися, як назва ляже на наклейки, — сервер не відповів
            </span>
        );
    }
    if (!data || data.labels.length === 0) return null;

    return (
        <ul className="flex flex-col gap-0.5" aria-label="Як назва ляже на наклейки">
            {data.labels.map((label) => (
                <li
                    key={label.kind}
                    className={
                        label.lines === null
                            ? 'text-sm font-semibold text-danger'
                            : 'text-sm text-ink-muted'
                    }
                >
                    {label.note}
                </li>
            ))}
        </ul>
    );
}
