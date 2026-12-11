import { useLayoutEffect, useRef } from 'react';

import { Avatar, Badge, ChipSwap, type BadgeTone } from '@/components/ui';
import { useEnteringRows } from '@/hooks/useEnteringRows';

import type { ForemanRow, Tone } from './overviewMath';
import { CardNote, OverviewCard } from './parts';

const TONES: Record<Tone, BadgeTone> = { ok: 'success', warn: 'warning', muted: 'neutral' };

/**
 * The hour the statements leave for the accountant. The scheduler's time is
 * not exposed by any read, so this is the literal the panel has always shown
 * («Вивантаження й табель», the export job in `start_scheduler()`).
 */
export const EXPORT_HOUR = '17:40';

/**
 * «Зміни бригадирів»: each foreman's statement for today, from
 * `/shifts/live`. The read carries no trade and no «x з y» of marks, so the
 * row says the status, when it was handed in or last saved, and — for a
 * handed-in statement only - how many people it marks. A name wraps rather
 * than being cut; between 1024 and 1280 px the second line gives way, and so
 * it does wherever the rows would not fit (`useTightList`). Every foreman is
 * always on the card: it is never shorter than all its rows on one line each
 * (11.12.2026, the owner's screenshot: four orders beside a short people card
 * left one row of three visible), and the page scrolls instead.
 */
export default function ForemenCard({ rows }: { rows: readonly ForemanRow[] }) {
    const listRef = useTightList(
        rows.map((row) => `${String(row.id)}:${row.detail ?? ''}`).join('|'),
    );
    // «Р-27i» i-3: a foreman who opens his statement while the screen is open
    // enters with the flash; a status that changes cross-fades its chip.
    const entering = useEnteringRows(rows.map((row) => row.id));
    return (
        <OverviewCard
            id="foremen"
            title="Зміни бригадирів"
            // Size-contained on a desktop: its second lines give way inside
            // (tight mode, below), so they never make the row taller. The
            // floor is set by `useTightList`: every row on one line.
            className="lg:[contain:size]"
            aside={
                <span className="text-[13px] text-ink-subtle tabular-nums">
                    вивантаження о {EXPORT_HOUR}
                </span>
            }
        >
            {rows.length === 0 ? (
                <CardNote>Сьогодні жоден бригадир ще не відкривав відомість.</CardNote>
            ) : (
                <ul
                    ref={listRef}
                    className="group m-0 min-h-0 flex-1 list-none overflow-y-auto p-0"
                >
                    {rows.map((row) => (
                        <li
                            key={row.id}
                            className={`${entering.has(row.id) ? 'row-enter ' : ''}flex min-w-0 items-center gap-3 border-t border-line px-4 py-2 first:border-t-0 [@media(max-height:820px)]:py-1`}
                        >
                            <Avatar
                                name={row.name}
                                size="sm"
                                className="group-data-[tight]:h-6 group-data-[tight]:w-6"
                            />
                            <div className="flex min-w-0 flex-1 flex-col">
                                <b className="text-[14px] font-semibold leading-snug text-ink [overflow-wrap:anywhere]">
                                    {row.name}
                                </b>
                                {row.detail && (
                                    <span className="truncate text-[12.5px] text-ink-muted tabular-nums group-data-[tight]:hidden lg:max-xl:hidden">
                                        {row.detail}
                                    </span>
                                )}
                            </div>
                            <span className="shrink-0">
                                <ChipSwap swapKey={`${row.tone}:${row.chip}`}>
                                    <Badge tone={TONES[row.tone]}>{row.chip}</Badge>
                                </ChipSwap>
                            </span>
                        </li>
                    ))}
                </ul>
            )}
        </OverviewCard>
    );
}

/**
 * Gives the card its floor, then marks the list `data-tight` while its rows
 * do not fit the card, so the second lines give way. The floor is the heading
 * plus every row measured tight, written as the card's `min-height`; the card
 * is size-contained, so only that number can make the row taller.
 * Inside «Панель» («Р-27», pass 3) a heading and two tab
 * rows stand above «Огляд», and at 1440×900 three two-line rows need about
 * 20 px more than the card is given. Tight, the face also drops from 32 to
 * 24 px — the padding stays, because at 1280×800 it is already the low-screen
 * one — or the three one-line rows still miss: by 2 px at 1440×900 and by
 * 17 px at 1280×800. Measured with the lines shown, again whenever the list's
 * own box changes size.
 */
function useTightList(rowsKey: string) {
    const ref = useRef<HTMLUListElement>(null);
    useLayoutEffect(() => {
        const list = ref.current;
        if (!list) return undefined;
        const check = () => {
            const card = list.parentElement;
            if (card) {
                list.setAttribute('data-tight', '');
                let rows = 0;
                for (const row of Array.from(list.children)) {
                    rows += (row as HTMLElement).offsetHeight;
                }
                const heading = list.previousElementSibling as HTMLElement | null;
                const style = getComputedStyle(card);
                const borders =
                    (parseFloat(style.borderTopWidth) || 0) +
                    (parseFloat(style.borderBottomWidth) || 0);
                card.style.minHeight = `${String((heading?.offsetHeight ?? 0) + rows + borders)}px`;
            }
            list.removeAttribute('data-tight');
            if (list.scrollHeight > list.clientHeight + 1) list.setAttribute('data-tight', '');
        };
        check();
        if (typeof ResizeObserver === 'undefined') return undefined;
        const observer = new ResizeObserver(check);
        observer.observe(list);
        return () => observer.disconnect();
    }, [rowsKey]);
    return ref;
}
