import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { productionApi, type StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';

import { breakText, decimalUk, segmentFill } from '../stationDayText';
import { stationErrorText } from '../stationErrors';
import { DeskButton } from './DeskButton';
import { rowsThatFit, useBoxHeight, vminPx } from './deskLayout';
import { dayFigure, dayRowWords, feedRange, hm, normLines } from './deskText';

interface DeskDayProps {
    code: string;
    view: StationView;
    onClose: () => void;
}

/** Rows asked for before the list is measured, and wherever nothing measures. */
const FIRST_LIMIT = 6;

/** The article's line height in a row: two lines of it fit the row. */
const DETAIL_LEADING = 1.15;

/** One press of «Раніше»: the server page it reads, where in it, and how many came before. */
interface Step {
    before: string | null;
    within: number;
    offset: number;
}
const FIRST_STEP: Step = { before: null, within: 0, offset: 0 };

/**
 * «Р-27w-1» (P-217 W8, picture 13): «Мій день», the person's whole day at
 * every table, newest first. Prints with their numbers, what was assembled,
 * defects with the reason, breaks, sitting down and leaving. No money and no
 * refusals: the station shows a person their work, not their pay.
 *
 * As many rows as the box holds; «Раніше» shows the next rows of the page in
 * hand, and past its end asks the server for the rows before its oldest one;
 * «Пізніше» goes back step by step. The server never splits rows of one
 * moment across pages, so a page can be longer than asked: its rest is shown
 * from the page, never asked again. Nothing scrolls.
 */
export default function DeskDay({ code, view, onClose }: DeskDayProps) {
    const [boxRef, height] = useBoxHeight();
    const personId = view.binding?.worker_id ?? null;
    // Every press of «Раніше» so far; the last one is on screen.
    const [steps, setSteps] = useState<Step[]>([]);
    // A table is shared: another person sitting down starts the list over
    // (state adjusted while rendering, no effect).
    const [pagesOf, setPagesOf] = useState(personId);
    if (pagesOf !== personId) {
        setPagesOf(personId);
        setSteps([]);
    }
    // A row holds two lines of the article where one does not (another
    // table's article and its name, on a squarer screen): never less.
    const row = Math.max(
        vminPx(7.33, 44, 72),
        Math.ceil(2 * DETAIL_LEADING * vminPx(3, 18, 28)) + 2,
    );
    const fit = Math.max(1, rowsThatFit(height, row, 0) ?? FIRST_LIMIT);
    const limit = Math.min(20, fit);
    const { before, within, offset } = steps.at(-1) ?? FIRST_STEP;

    const feed = useQuery({
        queryKey: productionKeys.stationDay(code, personId, before, limit),
        queryFn: () => productionApi.getStationDay(code, before, limit),
        // The last page stays up while the next loads, but only the same
        // person's: one person's day is never shown to the next.
        placeholderData: (previous) => (previous?.person_id === personId ? previous : undefined),
        staleTime: 30_000,
        enabled: personId !== null,
    });
    // An answer about anybody but the person seated now is not drawn.
    const ours = feed.data?.person_id === personId;
    const page = ours ? (feed.data?.rows ?? []) : [];
    const rows = page.slice(within, within + fit);
    const restOfPage = within + fit < page.length;
    const figure = dayFigure(view.day);
    const norm = normLines(view.day);
    const since = view.binding ? hm(view.binding.bound_at) : null;

    const earlier = () => {
        const oldest = page.at(-1);
        if (!oldest) return;
        const next: Step = restOfPage
            ? { before, within: within + fit, offset: offset + rows.length }
            : { before: oldest.at, within: 0, offset: offset + rows.length };
        setSteps((prev) => [...prev, next]);
    };
    const later = () => setSteps((prev) => prev.slice(0, -1));

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-[1.66vmin]">
            <div className="flex h-dk-target shrink-0 items-center justify-between">
                <h2 className="text-dk-title font-bold text-ink">Мій день</h2>
                <DeskButton size="small" onClick={onClose}>
                    Закрити
                </DeskButton>
            </div>

            <div className="flex shrink-0 flex-wrap items-end gap-x-[6vmin] gap-y-[1vmin]">
                {norm && (
                    <div className="flex flex-col">
                        <span className="text-dk-figure font-bold tnum text-ink">{`${decimalUk(norm.percent)} %`}</span>
                        <span
                            aria-hidden="true"
                            className="flex w-[clamp(120px,24vmin,240px)] gap-[3px]"
                        >
                            {Array.from({ length: 10 }, (_, index) => (
                                <span
                                    key={index}
                                    className="relative h-2 flex-1 overflow-hidden rounded-[2px] bg-line"
                                >
                                    <span
                                        className="absolute inset-y-0 left-0 bg-success"
                                        style={{
                                            width: `${segmentFill(norm.percent, index) * 100}%`,
                                        }}
                                    />
                                </span>
                            ))}
                        </span>
                        <span className="text-dk-body text-ink-muted">норми за день</span>
                    </div>
                )}
                {figure && 'value' in figure && (
                    <div className="flex flex-col">
                        <span className="text-dk-figure font-bold tnum text-ink">
                            {figure.value}
                        </span>
                        <span className="text-dk-body text-ink-muted">{figure.words}</span>
                    </div>
                )}
                {norm?.left && (
                    <div className="flex flex-col">
                        <span className="text-dk-figure font-bold tnum text-ink">
                            {norm.left.replace('До норми ', '')}
                        </span>
                        <span className="text-dk-body text-ink-muted">до норми</span>
                    </div>
                )}
            </div>
            <p className="shrink-0 text-dk-body text-ink-muted">
                {[since ? `За столом з ${since}` : null, breakText(view.next_break)]
                    .filter(Boolean)
                    .join(' · ')}
            </p>

            <div className="flex h-dk-target shrink-0 items-center justify-between border-b border-line">
                <h3 className="text-dk-head font-semibold text-ink">Сьогодні</h3>
                {rows.length > 0 && (
                    <span className="text-dk-body tnum text-ink-muted">
                        {feedRange(offset, rows.length)}
                    </span>
                )}
            </div>
            <div ref={boxRef} className="min-h-0 flex-1 overflow-hidden">
                {feed.isError ? (
                    <div className="flex flex-col items-start gap-[1.33vmin]">
                        <p role="alert" className="text-dk-body text-danger">
                            {`День не завантажився: ${stationErrorText(feed.error)}`}
                        </p>
                        <DeskButton size="small" onClick={() => void feed.refetch()}>
                            Спробувати ще раз
                        </DeskButton>
                    </div>
                ) : !ours ? (
                    <p className="text-dk-body text-ink-muted">Завантажуємо день…</p>
                ) : rows.length === 0 ? (
                    <p className="text-dk-label text-ink-muted">
                        {figure && 'zero' in figure
                            ? figure.zero
                            : 'Сьогодні ще нічого не зроблено'}
                    </p>
                ) : (
                    // One grid for every row (each row a subgrid), so the time,
                    // the action and the amount take their own width in every
                    // row alike and what is left goes to the article.
                    <ol
                        aria-label="Мій день"
                        className="grid grid-cols-[auto_auto_minmax(0,1fr)_auto] gap-x-[2.66vmin]"
                    >
                        {rows.map((entry, index) => {
                            const words = dayRowWords(entry);
                            return (
                                <li
                                    key={`${entry.at}:${entry.kind}:${index}`}
                                    style={{ height: `${row}px` }}
                                    className="col-span-4 grid grid-cols-subgrid items-center border-b border-line text-dk-body"
                                >
                                    <span className="tnum text-ink-muted">{words.time}</span>
                                    <span className="truncate font-semibold text-ink">
                                        {words.what}
                                    </span>
                                    <span className="line-clamp-2 leading-[1.15] text-ink-muted">
                                        {words.detail}
                                    </span>
                                    <span className="truncate text-right tnum text-ink">
                                        {words.amount}
                                    </span>
                                </li>
                            );
                        })}
                    </ol>
                )}
            </div>
            <div className="flex min-h-dk-target shrink-0 items-center justify-end gap-[1.66vmin]">
                {steps.length > 0 && (
                    <DeskButton size="small" onClick={later}>
                        Пізніше
                    </DeskButton>
                )}
                {ours && (restOfPage || feed.data?.has_more) && (
                    <DeskButton size="small" onClick={earlier}>
                        Раніше
                    </DeskButton>
                )}
            </div>
        </div>
    );
}
