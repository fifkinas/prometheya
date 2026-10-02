import { useId } from 'react';

import type { ArticleTimes, OrderEta, OrderItem } from '@/api/orders.api';
import type { WorkStage } from '@/api/productivity.api';

import {
    PASSED_WORDS,
    SPOILED_WORDS,
    WORK_STAGES,
    WORK_STAGE_WORDS,
    aheadWords,
    etaSentence,
    hoursOf,
    percentWords,
} from './etaWords';
import { pieces } from './words';

/**
 * The bar and the date of an order («У-3», «У-3a»); the words they say live in
 * `etaWords.ts`, where the list and the tests read them too.
 */

export interface OrderProgressProps {
    /** The server's stage-weighted percent; absent from an older server — then ready ÷ total. */
    percent?: number | undefined;
    ready: number;
    total: number;
    passed?: Record<WorkStage, number> | undefined;
    spoiled?: Record<string, number> | undefined;
    /** One line under the bar that says what the percent is a percent of. */
    explain?: boolean;
}

/**
 * The bar of an order. Weighted by stage — each work stage is a quarter — so a
 * 1 500-pack order with 400 welded does not read 0 % for two days; the ready
 * count beside it keeps the other truth on screen.
 *
 * `role="progressbar"`, not `Meter`: an order is on its way to finishing,
 * which is exactly what that role tells a screen reader. Spans throughout: the
 * list draws it inside the row's button, where a block element is not allowed.
 */
export function OrderProgress({
    percent,
    ready,
    total,
    passed,
    spoiled,
    explain,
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
        ? WORK_STAGES.map((stage) => `${PASSED_WORDS[stage]} ${pieces(passed[stage])}`)
        : [];
    const line = [...stageParts, ...spoiledParts].join(' · ');

    return (
        <span className="flex flex-col gap-1.5">
            <span className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
                <span id={labelId} className="font-medium text-ink">
                    Виконано {percentWords(value)}
                </span>
                <span className="font-semibold text-ink tnum">{readyWords}</span>
            </span>
            <span
                role="progressbar"
                aria-labelledby={labelId}
                aria-valuenow={value}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuetext={`${percentWords(value)}, ${readyWords}`}
                className="block h-2 w-full overflow-hidden rounded-full bg-surface-hover"
            >
                <span
                    className={`block h-full rounded-full ${value >= 100 ? 'bg-success' : 'bg-accent'} transition-[width] duration-300 ease-swift motion-reduce:transition-none`}
                    style={{ width: `${value}%` }}
                />
            </span>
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
    const borrowed = articles.some((a) =>
        WORK_STAGES.some((stage) => a.stages[stage] !== null && !a.stages[stage]?.measured),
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
                            {WORK_STAGES.map((stage) => (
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
                                {WORK_STAGES.map((stage) => {
                                    const t = article.stages[stage];
                                    return (
                                        <td key={stage} className="px-2 py-2 text-right text-ink">
                                            {t === null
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
        eta.state === 'done'
            ? null
            : eta.ahead.length > 0
              ? `Перед ним у черзі: ${aheadWords(eta.ahead)}.`
              : 'Перед ним у черзі замовлень немає.';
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
