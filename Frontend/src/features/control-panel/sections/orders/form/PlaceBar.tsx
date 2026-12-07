import { useId, useLayoutEffect, useRef, useState, type RefObject } from 'react';

import { Button } from '@/components/ui';

import { formatStartDate } from '@/lib/date';

import { OrderNo, OrderNos } from '../OrderNo';
import { PLANT_FIRST_LINE } from './entry';
import { pressLabel, type TermWarning } from './press';

/**
 * The press («У-9a», P-167 D5, D5a, D11, D12): its label says what it places,
 * and it never becomes something else. A short shelf turns it into the danger
 * button «Розмістити попри нестачу» — the only press that sends
 * `acknowledge_short`. With no line it is inactive and says why. No confirm
 * dialog: placing is undone by «Скасувати» on the order, and the label already
 * is the summary.
 *
 * On a wide screen it is the last card of the right column, sticky to the
 * bottom of the viewport: while the column runs past the first screen the
 * lower part of «Завод відповідає» scrolls under it, and once the column's end
 * is in view it rests where the picture draws it. Opaque, its own border, no
 * shadow; nothing is fixed to the bottom at this width (the dock is `md:hidden`),
 * so the offset is the layout gap plus the safe area, measured to the press
 * itself and held clear of the answer's first line (`useStuckOffset`). Below
 * that it is
 * a bar stuck to the bottom of the page, above the panel's dock and the
 * safe-area inset, with the short label on a phone.
 */

/** The layout gap the stuck press keeps from the bottom edge. */
const GAP_PX = 16;

/**
 * The stuck card's distance from the bottom of the screen, in px — negative
 * when its lower part runs past the fold. Two rules, the second winning:
 *
 * - the press itself (not the card) stands 16 px above the edge, so what is
 *   under it — the Telegram sentence, «До списку» — may run past the fold
 *   while the column scrolls (on 1440 x 900 the whole card would otherwise
 *   cover «Завод відповідає»);
 * - the card never rises over the words of the answer's first line
 *   («Завод відповідає») as the first screen draws them. A long first line (three cards without components)
 *   may push the press below the fold; covering the answer is the worse fault.
 *
 * At the column's end the card rests whole. Without `ResizeObserver` (jsdom)
 * the offset is the plain gap.
 */
function useStuckOffset(ref: RefObject<HTMLElement | null>): number {
    const [offset, setOffset] = useState(GAP_PX);
    useLayoutEffect(() => {
        const card = ref.current;
        if (!card || typeof ResizeObserver === 'undefined') return undefined;
        const measure = () => {
            const press = card.querySelector('button');
            if (!press) return;
            const below = card.offsetHeight - (press.offsetTop + press.offsetHeight);
            const reach = GAP_PX - Math.max(0, below);
            const first = document.getElementById(PLANT_FIRST_LINE);
            if (!first) {
                setOffset(reach);
                return;
            }
            // The words, not the tone box around them: the box's bottom padding
            // may pass under the card. Sticky moves nothing in the layout, so
            // this is where the words stand with the page at its top.
            const words = document.createRange();
            words.selectNodeContents(first);
            const lineBottom = words.getBoundingClientRect().bottom + window.scrollY;
            const clear = window.innerHeight - card.offsetHeight - lineBottom;
            setOffset(Math.floor(Math.min(reach, clear)));
        };
        const observer = new ResizeObserver(measure);
        observer.observe(card);
        if (card.parentElement) observer.observe(card.parentElement);
        window.addEventListener('resize', measure);
        measure();
        return () => {
            observer.disconnect();
            window.removeEventListener('resize', measure);
        };
    }, [ref]);
    return offset;
}

const TELEGRAM_NEW =
    'Після розміщення завод отримає замовлення в Telegram і побачить його в цьому розділі.';
const TELEGRAM_EDIT =
    'Після збереження кожен, хто отримує замовлення, побачить у Telegram, що саме змінилося.';
const NOTHING_TO_PLACE = 'Додайте виріб — тоді замовлення можна розмістити.';

export default function PlaceBar({
    editing,
    continuing = false,
    short,
    total,
    due,
    lines,
    phone,
    wide,
    pending,
    warning,
    refusal,
    backLabel,
    changeNote,
    onChangeNote,
    onPress,
    onBack,
}: {
    editing: boolean;
    /** «ЗВ-7»: a shipped order is being continued — the press says it returns it to work. */
    continuing?: boolean;
    short: boolean;
    total: number;
    due: string | null;
    lines: number;
    phone: boolean;
    wide: boolean;
    pending: boolean;
    /** The term warning of «Завод відповідає», repeated above the press (`termWarning`). */
    warning: TermWarning | null;
    /** A refusal that names no field: it stands above the press. */
    refusal: string | null;
    /** The second button: «До списку — чернетка збережеться» only while the draft is really kept. */
    backLabel: string;
    changeNote: string;
    onChangeNote: (text: string) => void;
    onPress: () => void;
    onBack: () => void;
}) {
    const changeId = useId();
    const card = useRef<HTMLElement>(null);
    const offset = useStuckOffset(card);
    const empty = !editing && lines === 0;
    const label = pressLabel({ editing, continuing, short, total, due, lines, phone });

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
    const warned = warning ? (
        <p
            role="status"
            className="m-0 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-sm font-semibold text-ink"
        >
            {warning.kind === 'cannot' ? (
                `До ${formatStartDate(warning.due)} завод не встигне.`
            ) : warning.ids.length === 1 ? (
                <>
                    Через цей термін запізниться замовлення <OrderNo id={warning.ids[0] ?? 0} />.
                </>
            ) : (
                <>
                    Через цей термін запізняться замовлення: <OrderNos ids={warning.ids} />.
                </>
            )}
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
                ref={card}
                aria-label={editing ? 'Зберегти' : 'Розмістити'}
                style={{ bottom: `calc(env(safe-area-inset-bottom) + ${String(offset)}px)` }}
                className="sticky z-10 flex flex-col gap-3 rounded-lg border border-line bg-surface p-5"
            >
                {explanation}
                {refused}
                {warned}
                {button}
                {why}
                {telegram}
                <Button type="button" variant="ghost" onClick={onBack} disabled={pending}>
                    {backLabel}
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
                {warned}
                {why}
                {button}
            </div>
        </>
    );
}
