import { useId } from 'react';

import { Button } from '@/components/ui';

import { pressLabel } from './press';

/**
 * The press («У-9a», P-167 D5, D5a, D11, D12): its label says what it places,
 * and it never becomes something else. A short shelf turns it into the danger
 * button «Розмістити попри нестачу» — the only press that sends
 * `acknowledge_short`. With no line it is inactive and says why. No confirm
 * dialog: placing is undone by «Скасувати» on the order, and the label already
 * is the summary.
 *
 * On a wide screen it is the last card of the right column; below that it is
 * a bar stuck to the bottom of the page, above the panel's dock and the
 * safe-area inset, with the short label on a phone.
 */

const TELEGRAM_NEW =
    'Після розміщення Telegram отримають усі, хто веде замовлення, бригадири й завод; столи збирання побачать замовлення у виборі.';
const TELEGRAM_EDIT =
    'Після збереження кожен, хто отримує замовлення, побачить у Telegram, що саме змінилося.';
const NOTHING_TO_PLACE = 'Додайте виріб — тоді замовлення можна розмістити.';

export default function PlaceBar({
    editing,
    short,
    total,
    due,
    lines,
    phone,
    wide,
    pending,
    refusal,
    changeNote,
    onChangeNote,
    onPress,
    onBack,
}: {
    editing: boolean;
    short: boolean;
    total: number;
    due: string | null;
    lines: number;
    phone: boolean;
    wide: boolean;
    pending: boolean;
    /** A refusal that names no field: it stands above the press. */
    refusal: string | null;
    changeNote: string;
    onChangeNote: (text: string) => void;
    onPress: () => void;
    onBack: () => void;
}) {
    const changeId = useId();
    const empty = !editing && lines === 0;
    const label = pressLabel({ editing, short, total, due, lines, phone });

    const button = (
        <Button
            type="button"
            size="lg"
            variant={short && !editing ? 'danger' : 'success'}
            isLoading={pending}
            disabled={empty}
            aria-describedby={empty ? `${changeId}-why` : undefined}
            onClick={onPress}
            className="tabular-nums"
        >
            {label}
        </Button>
    );
    const why = empty ? (
        <p id={`${changeId}-why`} className="m-0 text-sm text-ink-muted">
            {NOTHING_TO_PLACE}
        </p>
    ) : null;
    const refused = refusal ? (
        <p role="alert" className="m-0 text-sm font-semibold text-danger">
            {refusal}
        </p>
    ) : null;
    const explanation = editing ? (
        <div className="flex flex-col gap-2">
            <label htmlFor={changeId} className="text-sm font-semibold text-ink">
                Пояснення до зміни
            </label>
            <textarea
                id={changeId}
                value={changeNote}
                onChange={(e) => onChangeNote(e.target.value)}
                rows={2}
                className="w-full resize-y rounded-md border border-line bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent"
            />
            <p className="m-0 text-[13px] text-ink-muted sm:text-xs">
                Необов'язково. Піде в Telegram під переліком змін.
            </p>
        </div>
    ) : null;
    const telegram = (
        <p className="m-0 text-sm text-ink-muted">{editing ? TELEGRAM_EDIT : TELEGRAM_NEW}</p>
    );

    if (wide) {
        return (
            <section
                aria-label={editing ? 'Зберегти' : 'Розмістити'}
                className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-5"
            >
                {explanation}
                {refused}
                {button}
                {why}
                {telegram}
                <Button type="button" variant="ghost" onClick={onBack} disabled={pending}>
                    {editing ? 'Скасувати' : 'До списку'}
                </Button>
            </section>
        );
    }

    return (
        <>
            {explanation && (
                <div className="rounded-lg border border-line bg-surface p-5">{explanation}</div>
            )}
            {telegram}
            <div className="sticky bottom-[calc(var(--panel-dock-h,0px)+env(safe-area-inset-bottom))] z-20 -mx-4 flex flex-col gap-2 border-t border-line bg-surface px-4 py-3 sm:mx-0 sm:rounded-lg sm:border md:bottom-[env(safe-area-inset-bottom)]">
                {refused}
                {why}
                {button}
            </div>
        </>
    );
}
