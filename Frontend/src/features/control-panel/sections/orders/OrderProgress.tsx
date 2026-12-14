import { useEffect, useId, useRef, useState, type RefObject } from 'react';

import type { ArticleTimes, OrderBar, OrderEta, OrderItem } from '@/api/orders.api';
import { StageKey } from '@/features/production/StageKey';
import { ETA_STAGE, STAGE_LOOK, isBarStage } from '@/features/production/stageColors';

import {
    PASSED_WORDS,
    SPOILED_WORDS,
    WORK_STAGES,
    WORK_STAGE_WORDS,
    etaSentence,
    hoursOf,
    percentWords,
    timedStages,
} from './etaWords';
import {
    SEGMENT_GAP_PX,
    barSegments,
    notStarted,
    segmentWidths,
    segmentsText,
    stageRows,
    type Segment,
} from './stageBar';
import { OrderNos } from './OrderNo';
import { pieces } from './words';

/**
 * The bar and the date of an order («У-3», «У-3a», «ЗВ-2a»); the words they
 * say live in `etaWords.ts` and `stageBar.ts`, where the list and the tests
 * read them too.
 */

export interface OrderProgressProps {
    /** The server's percent; absent from an older server — then ready ÷ total. */
    percent?: number | undefined;
    ready: number;
    total: number;
    passed?: Record<string, number> | undefined;
    spoiled?: Record<string, number> | undefined;
    /** One line under the bar that says what the percent is a percent of. */
    explain?: boolean;
    /** «ЗВ-2a»: the bar by stage; absent from an older server — then one bar. */
    bar?: OrderBar | undefined;
    stagePercent?: Record<string, number> | undefined;
    /** The ticked stages in the line's order (the order view's `route_stages`). */
    routeStages?: readonly string[] | undefined;
    /** The stages nobody scans, in words — «не скануємо: …» under the rows. */
    unscanned?: string | undefined;
    /**
     * `page` — the percent large, the bar, a row per ticked stage (the order
     * page); `compact` — the percent and the bar (the list row); `thin` — the
     * bar and the percent on one line (an article line of «Вироби»); `cell` -
     * the percent over the bar and nothing beside them (the board's column).
     */
    variant?: 'page' | 'compact' | 'thin' | 'cell';
    /** A cancelled order draws no bar. */
    cancelled?: boolean;
}

/** The track's width in CSS pixels; 0 where nothing measures (jsdom, a first paint). */
function useTrackWidth(): [RefObject<HTMLSpanElement | null>, number] {
    const ref = useRef<HTMLSpanElement | null>(null);
    const [width, setWidth] = useState(0);
    useEffect(() => {
        const node = ref.current;
        if (!node) return;
        setWidth(node.getBoundingClientRect().width);
        // Guarded: jsdom has no ResizeObserver; the bar then shares by flex alone.
        if (typeof ResizeObserver === 'undefined') return;
        const observer = new ResizeObserver(([entry]) => {
            if (entry) setWidth(entry.contentRect.width);
        });
        observer.observe(node);
        return () => observer.disconnect();
    }, []);
    return [ref, width];
}

interface TrackProps {
    segments: readonly Segment[];
    labelId?: string;
    label?: string;
    value: number;
    valueText: string;
    className?: string;
}

/** The sent packs are neutral («ЗВ-1»); «не розпочато» is the track showing through. */
function segmentFill(segment: Segment): string {
    if (segment.tone === 'shipped') return 'bg-ink-subtle';
    return segment.stage ? STAGE_LOOK[segment.stage].bg : '';
}

/**
 * The segmented bar: 8 px, fully rounded ends, a 2 px gap in the surface
 * colour between segments, no text inside a segment; a stage with no packs
 * draws nothing, and «не розпочато» is the track itself showing through.
 * Measured, the widths keep the 3 px floor; unmeasured, flex shares them.
 */
function StageTrack({ segments, labelId, label, value, valueText, className = '' }: TrackProps) {
    const [ref, width] = useTrackWidth();
    const shown = segments.filter((s) => s.packs > 0);
    const widths = segmentWidths(
        shown.map((s) => s.packs),
        width,
    );
    return (
        <span
            ref={ref}
            role="progressbar"
            aria-labelledby={labelId}
            aria-label={labelId ? undefined : label}
            aria-valuenow={value}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuetext={valueText}
            className={`flex h-2 w-full overflow-hidden rounded-full bg-surface-hover ${className}`}
        >
            {shown.map((segment, i) => {
                const gap = i > 0 ? SEGMENT_GAP_PX : 0;
                const style =
                    width > 0
                        ? { width: `${(widths[i] ?? 0) + gap}px`, flex: 'none' }
                        : { flex: `${segment.packs} 1 0px` };
                return (
                    <span
                        key={segment.key}
                        data-segment={segment.key}
                        className={`block h-full ${segmentFill(segment)} ${i > 0 ? 'border-l-2 border-surface' : ''}`}
                        style={style}
                    />
                );
            })}
        </span>
    );
}

/** «брак 6 · списано 1» with the danger key — only the ones that are not zero. */
function spoiledWords(spoiled: Record<string, number> | undefined): string {
    return Object.entries(spoiled ?? {})
        .filter(([, n]) => n > 0)
        .map(([stage, n]) => `${SPOILED_WORDS[stage] ?? stage} ${pieces(n)}`)
        .join(' · ');
}

function Spoiled({ words }: { words: string }) {
    if (!words) return null;
    return (
        <span className="flex items-center gap-2 text-sm text-ink-muted tnum">
            <StageKey tone="danger" />
            {words}
        </span>
    );
}

/**
 * The bar of an order. «ЗВ-2a»: one segment per stage in the stage's colour,
 * most finished first; the percent is the mean of the ticked stages' capped
 * shares, sent by the server. The ready count beside it keeps the other truth
 * on screen. An older server without `bar` gets the single bar of «У-3».
 *
 * `role="progressbar"`, not `Meter`: an order is on its way to finishing,
 * which is exactly what that role tells a screen reader. Spans throughout
 * except the page's rows: the list draws it inside the row's button, where a
 * block element is not allowed.
 */
export function OrderProgress(props: OrderProgressProps) {
    if (props.cancelled) return null;
    if (props.bar) return <StagedProgress {...props} bar={props.bar} />;
    return <SingleProgress {...props} />;
}

function StagedProgress({
    percent,
    ready,
    total,
    spoiled,
    explain,
    bar,
    stagePercent,
    routeStages,
    unscanned,
    variant = 'compact',
}: OrderProgressProps & { bar: OrderBar }) {
    const labelId = useId();
    const empty = notStarted(bar);
    const value = Math.min(100, Math.max(0, percent ?? 0));
    const last = variant === 'cell' ? routeStages?.filter(isBarStage).at(-1) : undefined;
    const segments = barSegments(bar, last);
    const heading = empty ? 'Ще не розпочато' : `Виконано ${percentWords(value)}`;
    const valueText = empty ? 'ще не розпочато' : `${heading}: ${segmentsText(segments)}`;
    const spoiledLine = spoiledWords(spoiled);

    if (variant === 'thin') {
        return (
            <span className="flex min-w-[140px] items-center gap-2">
                <StageTrack
                    segments={segments}
                    label="Хід виробу"
                    value={empty ? 0 : value}
                    valueText={valueText}
                    className="max-w-[160px]"
                />
                <span className="shrink-0 text-sm font-semibold text-ink tnum">
                    {empty ? 'не розпочато' : percentWords(value)}
                </span>
            </span>
        );
    }

    const readyWords = (
        <span className="text-ink-muted tnum">
            готово <b className="font-semibold text-ink">{pieces(ready)}</b> з {pieces(total)}
        </span>
    );
    const track = (
        <StageTrack
            segments={segments}
            labelId={labelId}
            value={empty ? 0 : value}
            valueText={valueText}
        />
    );

    if (variant === 'cell') {
        return (
            <span className="flex flex-col gap-1.5">
                <span
                    id={labelId}
                    className={`text-sm tnum ${empty ? 'text-ink-muted' : 'font-semibold text-ink'}`}
                >
                    {empty ? 'не розпочато' : percentWords(value)}
                </span>
                {track}
            </span>
        );
    }

    if (variant === 'compact') {
        return (
            <span className="flex flex-col gap-1.5">
                <span className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
                    <span id={labelId} className="font-medium text-ink">
                        {heading}
                    </span>
                    {!empty && readyWords}
                </span>
                {track}
                <Spoiled words={spoiledLine} />
            </span>
        );
    }

    const rows = empty ? [] : stageRows(bar, stagePercent ?? {}, routeStages);
    const shipped = segments.find((s) => s.key === 'shipped')?.packs ?? 0;
    const packedAside = rows.some((row) => row.stage === 'packed') ? 0 : (bar.packed ?? 0);
    return (
        <div className="flex flex-col gap-3">
            <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
                <span id={labelId} className="text-2xl font-bold tracking-tight text-ink tnum">
                    {heading}
                </span>
                {!empty && readyWords}
            </div>
            {track}
            {rows.length > 0 && (
                <ul className="m-0 grid max-w-[640px] list-none grid-cols-[14px_minmax(0,max-content)_max-content_max-content_minmax(0,1fr)] items-center gap-x-4 p-0 text-sm tnum">
                    {rows.map((row) => (
                        <li
                            key={row.stage}
                            className="col-span-5 grid grid-cols-subgrid items-center border-b border-line py-2"
                        >
                            <StageKey stage={row.keyStage} />
                            <span className="font-semibold text-ink">
                                {STAGE_LOOK[row.stage].word}
                            </span>
                            <span className="text-right font-semibold text-ink">
                                {pieces(row.passed)}
                            </span>
                            <span className="text-right text-ink-muted">
                                {percentWords(row.percent)}
                            </span>
                            <span className="text-ink-muted">{row.tail ?? ''}</span>
                        </li>
                    ))}
                    {/* «ЗВ-3»: packing unticked is only a number — no share, no stage row. */}
                    {packedAside > 0 && (
                        <li className="col-span-5 grid grid-cols-subgrid items-center border-b border-line py-2">
                            <StageKey stage="packed" />
                            <span className="font-semibold text-ink">{STAGE_LOOK.packed.word}</span>
                            <span className="text-right font-semibold text-ink">
                                {pieces(packedAside)}
                            </span>
                            <span />
                            <span className="text-ink-muted">з готових {pieces(bar.done)}</span>
                        </li>
                    )}
                    {shipped > 0 && (
                        <li className="col-span-5 grid grid-cols-subgrid items-center border-b border-line py-2">
                            <StageKey tone="shipped" />
                            <span className="font-semibold text-ink">Відправлено</span>
                            <span className="text-right font-semibold text-ink">
                                {pieces(shipped)}
                            </span>
                            <span />
                            <span className="text-ink-muted">
                                на полиці {pieces(bar.done - shipped)}
                            </span>
                        </li>
                    )}
                    {bar.idle > 0 && (
                        <li className="col-span-5 grid grid-cols-subgrid items-center py-2 text-ink-muted">
                            <StageKey tone="idle" />
                            <span>Не розпочато</span>
                            <span className="text-right">{pieces(bar.idle)}</span>
                        </li>
                    )}
                </ul>
            )}
            <Spoiled words={spoiledLine} />
            {unscanned && <span className="text-sm text-ink-muted">не скануємо: {unscanned}</span>}
            {explain && (
                <span className="text-sm text-ink-muted">
                    Кожен етап — чверть пакета: зібраний — 25 %, зварений — 50 %, спаяний — 75 %,
                    після ВТК — 100 %. Брак і списане у відсоток не входять.
                </span>
            )}
        </div>
    );
}

/** The single bar of «У-3», for an answer from a server older than «ЗВ-2a». */
function SingleProgress({
    percent,
    ready,
    total,
    passed,
    spoiled,
    explain,
    variant = 'compact',
}: OrderProgressProps) {
    const labelId = useId();
    const value = Math.min(
        100,
        Math.max(0, percent ?? (total > 0 ? Math.round((1000 * ready) / total) / 10 : 0)),
    );
    const readyWords = `готово ${pieces(ready)} з ${pieces(total)}`;
    const spoiledParts = Object.entries(spoiled ?? {})
        .filter(([, n]) => n > 0)
        .map(([stage, n]) => `${SPOILED_WORDS[stage] ?? stage} ${pieces(n)}`);
    const stageParts = passed
        ? WORK_STAGES.map((stage) => `${PASSED_WORDS[stage]} ${pieces(passed[stage] ?? 0)}`)
        : [];
    const line = [...stageParts, ...spoiledParts].join(' · ');
    const track = (
        <span
            role="progressbar"
            aria-labelledby={variant === 'thin' ? undefined : labelId}
            aria-label={variant === 'thin' ? 'Хід виробу' : undefined}
            aria-valuenow={value}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuetext={`${percentWords(value)}, ${readyWords}`}
            className="block h-2 w-full overflow-hidden rounded-full bg-surface-hover"
        >
            <span
                className={`meter-fill block h-full w-full ${value >= 100 ? 'bg-success' : 'bg-accent'}`}
                style={{ transform: `scaleX(${String(Math.min(100, Math.max(0, value)) / 100)})` }}
            />
        </span>
    );

    if (variant === 'thin') {
        return (
            <span className="flex min-w-[140px] items-center gap-2">
                <span className="block w-full max-w-[160px]">{track}</span>
                <span className="shrink-0 text-sm font-semibold text-ink tnum">
                    {percentWords(value)}
                </span>
            </span>
        );
    }

    return (
        <span className="flex flex-col gap-1.5">
            <span className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
                <span id={labelId} className="font-medium text-ink">
                    Виконано {percentWords(value)}
                </span>
                <span className="font-semibold text-ink tnum">{readyWords}</span>
            </span>
            {track}
            {line && <span className="text-sm text-ink-muted tnum">{line}</span>}
            {explain && (
                <span className="text-sm text-ink-muted">
                    Кожен етап — чверть пакета: зібраний — 25 %, зварений — 50 %, спаяний — 75 %,
                    після ВТК — 100 %. Брак і списане у відсоток не входять.
                </span>
            )}
        </span>
    );
}

/** The standard minutes per pack of each article — the week's medians. */
function ArticleTimesTable({ articles, items }: { articles: ArticleTimes[]; items: OrderItem[] }) {
    const name = new Map(items.map((item) => [item.battery_id, item.article]));
    const timed = timedStages(articles);
    const borrowed = articles.some((a) =>
        timed.some((stage) => a.stages[stage] != null && !a.stages[stage]?.measured),
    );
    return (
        <div className="flex flex-col gap-1">
            <div className="overflow-x-auto">
                <table className="w-full border-collapse text-sm tabular-nums">
                    <caption className="pb-1 text-left text-sm font-semibold text-ink">
                        Хвилин на один пакет — медіани тижня
                    </caption>
                    <thead>
                        <tr className="border-b border-line text-left text-ink-muted">
                            <th scope="col" className="py-2 pr-4 font-semibold">
                                Виріб
                            </th>
                            {timed.map((stage) => (
                                <th
                                    key={stage}
                                    scope="col"
                                    className="px-2 py-2 text-right font-semibold"
                                >
                                    {WORK_STAGE_WORDS[stage]}
                                </th>
                            ))}
                        </tr>
                    </thead>
                    <tbody>
                        {articles.map((article) => (
                            <tr key={article.battery_id} className="border-b border-line">
                                <th scope="row" className="py-2 pr-4 text-left font-semibold">
                                    {name.get(article.battery_id) ?? `#${article.battery_id}`}
                                </th>
                                {timed.map((stage) => {
                                    const t = article.stages[stage];
                                    return (
                                        <td key={stage} className="px-2 py-2 text-right text-ink">
                                            {t == null
                                                ? '—'
                                                : `${t.minutes.toLocaleString('uk-UA')} хв${t.measured ? '' : '*'}`}
                                        </td>
                                    );
                                })}
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
            <span className="text-sm text-ink-muted">
                «—» — цей етап ще ніхто не сканував.
                {borrowed && ' * — для цього виробу менше 20 вимірів, взято середнє по дільниці.'}
            </span>
        </div>
    );
}

/**
 * The date with its basis, on the order page: the sentence, and under
 * «На чому базується» the stages the order still needs — what is left, what stands
 * before it, what the stage turns out a day — then the minutes per article.
 */
export function EtaBlock({ eta, items }: { eta: OrderEta; items: OrderItem[] }) {
    const queue =
        eta.state === 'done' ? null : eta.ahead.length > 0 ? (
            <>
                Перед ним у черзі: <OrderNos ids={eta.ahead} />.
            </>
        ) : (
            'Перед ним у черзі замовлень немає.'
        );
    return (
        <div className="flex flex-col gap-2">
            <p
                className={`m-0 text-base font-semibold ${eta.state === 'unknown' ? 'text-warning' : 'text-ink'}`}
            >
                {etaSentence(eta)}
            </p>
            <details className="text-sm text-ink">
                <summary className="cursor-pointer font-medium text-accent-text">
                    На чому базується
                </summary>
                <div className="mt-3 flex flex-col gap-4">
                    <p className="m-0 text-ink-muted">
                        Темп кожного етапу — медіана проміжків між скануваннями за останні 7 робочих
                        днів, перерви не враховано. Замовлення в роботі стоять у черзі за терміном,
                        без терміну — останніми; їхня робота рахується першою.
                    </p>
                    {queue && <p className="m-0">{queue}</p>}
                    {eta.state === 'estimate' && (
                        <div className="overflow-x-auto">
                            <table className="w-full border-collapse text-sm tabular-nums">
                                <thead>
                                    <tr className="border-b border-line text-left text-ink-muted">
                                        <th scope="col" className="py-2 pr-4 font-semibold">
                                            Етап
                                        </th>
                                        <th
                                            scope="col"
                                            className="px-2 py-2 text-right font-semibold"
                                        >
                                            Залишилось
                                        </th>
                                        <th
                                            scope="col"
                                            className="px-2 py-2 text-right font-semibold"
                                        >
                                            Робота замовлення
                                        </th>
                                        <th
                                            scope="col"
                                            className="px-2 py-2 text-right font-semibold"
                                        >
                                            Черга перед ним
                                        </th>
                                        <th
                                            scope="col"
                                            className="px-2 py-2 text-right font-semibold"
                                        >
                                            Дільниця за день
                                        </th>
                                        <th
                                            scope="col"
                                            className="px-2 py-2 text-right font-semibold"
                                        >
                                            Днів
                                        </th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {eta.stages.map((row) => {
                                        const slowest = row.stage === eta.bottleneck;
                                        return (
                                            <tr
                                                key={row.stage}
                                                className={`border-b border-line ${slowest ? 'font-semibold' : ''}`}
                                            >
                                                <th
                                                    scope="row"
                                                    className="py-2 pr-4 text-left font-[inherit]"
                                                >
                                                    <StageKey
                                                        stage={ETA_STAGE[row.stage]}
                                                        className="mr-2"
                                                    />
                                                    {WORK_STAGE_WORDS[row.stage]}
                                                    {slowest && (
                                                        <span className="ml-2 text-warning">
                                                            вузьке місце
                                                        </span>
                                                    )}
                                                </th>
                                                <td className="px-2 py-2 text-right">
                                                    {pieces(row.packs_left)} шт
                                                </td>
                                                <td className="px-2 py-2 text-right">
                                                    {hoursOf(row.work_seconds)}
                                                </td>
                                                <td className="px-2 py-2 text-right">
                                                    {hoursOf(row.ahead_seconds)}
                                                </td>
                                                <td className="px-2 py-2 text-right">
                                                    {row.packs_a_day === null
                                                        ? hoursOf(row.output_seconds_a_day)
                                                        : `≈ ${pieces(row.packs_a_day)} шт · ${hoursOf(row.output_seconds_a_day)}`}
                                                </td>
                                                <td className="px-2 py-2 text-right">
                                                    {row.days.toLocaleString('uk-UA', {
                                                        maximumFractionDigits: 1,
                                                    })}
                                                </td>
                                            </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                        </div>
                    )}
                    {eta.articles.length > 0 && (
                        <ArticleTimesTable articles={eta.articles} items={items} />
                    )}
                </div>
            </details>
        </div>
    );
}
