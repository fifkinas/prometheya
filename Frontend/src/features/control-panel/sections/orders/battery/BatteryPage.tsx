import { lazy, Suspense, useId, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';

import { catalogMediaUrl } from '@/api/catalog.api';
import type { BatteryInsight, WhyCode } from '@/api/orderInsight.api';
import { Button, Card, LoadFailed, Skeleton } from '@/components/ui';
import { batteryInsightQuery } from '@/features/panel/queries/orderInsight';
import { STAGE_LOOK } from '@/features/production/stageColors';
import { StageKey } from '@/features/production/StageKey';
import { stationErrorText } from '@/features/stations/stationErrors';

import { kyivISODate } from '../../production/kyivClock';
import { percentWords } from '../etaWords';
import { TREND_TINT } from '../insight/trendTint';
import { blockWhy, normWhy, NOT_FORMED, tempoWhy, type InsightBlock } from '../insight/whyWords';
import { pieces } from '../words';
import { BatteryOrders } from './BatteryOrders';
import { againstNorm, dayWord, lookOf, madeWords, stockFor, unscannedWords } from './batteryWords';

const ModelViewer = lazy(() => import('@/features/catalog-media/ModelViewer'));

const HEAD = 'border-b border-line text-left text-ink-muted';
const NUMBER = 'px-2 py-2 text-right whitespace-nowrap';

/** One block of the page: its numbers, or «Ще не сформовано» and the cause. */
function Block<T>({
    title,
    beside,
    kind,
    block,
    children,
}: {
    title: string;
    beside?: string | undefined;
    kind: InsightBlock;
    block: { data: T | null; why: WhyCode | null };
    children: (data: T) => ReactNode;
}) {
    const heading = useId();
    return (
        <section
            aria-labelledby={heading}
            className="flex min-w-0 flex-col gap-2 border-t border-line pt-4"
        >
            <h3 id={heading} className="m-0 text-base font-semibold text-ink">
                {title}
                {beside && (
                    <span className="ml-2 text-sm font-normal text-ink-muted">{beside}</span>
                )}
            </h3>
            {block.data === null ? (
                <p className="m-0 max-w-prose text-sm text-ink-muted">
                    <strong className="font-semibold text-ink">{NOT_FORMED}</strong>{' '}
                    {blockWhy(kind, block.why)}
                </p>
            ) : (
                children(block.data)
            )}
        </section>
    );
}

function StageName({ stage }: { stage: string }) {
    const look = lookOf(stage);
    return (
        <span className="inline-flex items-center gap-2">
            {look && <StageKey stage={look} />}
            {look ? STAGE_LOOK[look].word : stage}
        </span>
    );
}

/** Seven columns, the last one today; a day without work is said in words. */
function Week({
    made,
    at,
    color,
}: {
    made: NonNullable<BatteryInsight['made']['data']>;
    at: string;
    color: string;
}) {
    const words = madeWords(made, at);
    const most = Math.max(1, ...made.days.map((day) => day.count));
    return (
        <>
            <p className="m-0 text-sm text-ink-muted">
                <strong className="text-xl font-bold text-ink tabular-nums">
                    {pieces(made.today)}
                </strong>{' '}
                <span className="text-ink">{words.today}</span> {words.rest}
            </p>
            <ul className="m-0 grid list-none grid-cols-7 gap-2 p-0 text-center text-xs tabular-nums sm:gap-4">
                {made.days.map((day, i) => {
                    const last = i === made.days.length - 1;
                    const some = day.count > 0;
                    const height = some ? Math.max(4, (day.count / most) * 80) : 2;
                    return (
                        <li key={day.date} className="flex min-w-0 flex-col gap-1.5">
                            <span className="flex h-28 flex-col justify-end gap-1">
                                <span
                                    className={some ? 'font-semibold text-ink' : 'text-ink-muted'}
                                >
                                    {some ? pieces(day.count) : 'не робили'}
                                </span>
                                <span
                                    aria-hidden="true"
                                    className={`block w-full shrink-0 rounded-t-xs ${some ? color : 'bg-line-strong'}`}
                                    style={{ height: `${height}px` }}
                                />
                            </span>
                            <span className={last ? 'font-semibold text-ink' : 'text-ink-muted'}>
                                {last ? 'сьогодні' : dayWord(day.date)}
                            </span>
                        </li>
                    );
                })}
            </ul>
        </>
    );
}

function Tempo({ data }: { data: NonNullable<BatteryInsight['tempo']['data']> }) {
    const silent = unscannedWords(data.stages);
    return (
        <>
            <table className="w-full border-collapse text-sm tabular-nums">
                <thead>
                    <tr className={HEAD}>
                        <th scope="col" className="py-2 pr-2 font-semibold">
                            Етап
                        </th>
                        <th scope="col" className={`${NUMBER} font-semibold`}>
                            Зараз
                        </th>
                        <th scope="col" className={`${NUMBER} font-semibold`}>
                            Норма
                        </th>
                        <th scope="col" className="py-2 pl-2 text-right font-semibold">
                            До норми
                        </th>
                    </tr>
                </thead>
                <tbody>
                    {data.stages
                        .filter((one) => one.why !== 'no_scans')
                        .map((one) => {
                            const change = againstNorm(one);
                            return (
                                <tr key={one.stage} className="border-b border-line align-top">
                                    <th scope="row" className="py-2 pr-2 text-left font-normal">
                                        <StageName stage={one.stage} />
                                    </th>
                                    <td className={NUMBER}>
                                        {one.per_hour === null ? (
                                            <span className="text-ink-muted">
                                                {tempoWhy(one.why)}
                                            </span>
                                        ) : (
                                            <span className="font-semibold text-ink">
                                                {pieces(one.per_hour)}
                                            </span>
                                        )}
                                        {one.seconds !== null && (
                                            <span className="block text-xs text-ink-muted">
                                                {pieces(one.seconds)} с на штуку
                                            </span>
                                        )}
                                    </td>
                                    <td className={NUMBER}>
                                        {one.norm === null ? (
                                            <span className="text-ink-muted">
                                                {normWhy(one.norm_why)}
                                            </span>
                                        ) : (
                                            pieces(one.norm)
                                        )}
                                    </td>
                                    <td className="py-2 pl-2 text-right whitespace-nowrap">
                                        {change && (
                                            <span
                                                title={change.spoken}
                                                className={`font-semibold ${TREND_TINT[change.direction].text}`}
                                            >
                                                <span className="sr-only">{change.spoken}</span>
                                                <span aria-hidden="true">{change.text}</span>
                                            </span>
                                        )}
                                    </td>
                                </tr>
                            );
                        })}
                </tbody>
            </table>
            {silent && <p className="m-0 max-w-prose text-sm text-ink-muted">{silent}</p>}
        </>
    );
}

function People({ data }: { data: NonNullable<BatteryInsight['people']['data']> }) {
    return (
        <table className="w-full border-collapse text-sm tabular-nums">
            <thead>
                <tr className={HEAD}>
                    <th scope="col" className="py-2 pr-2 font-semibold">
                        Працівник
                    </th>
                    <th scope="col" className="px-2 py-2 font-semibold">
                        Етап
                    </th>
                    <th scope="col" className="py-2 pl-2 text-right font-semibold">
                        Сьогодні
                    </th>
                </tr>
            </thead>
            <tbody>
                {data.map((person) => (
                    <tr
                        key={person.worker_id ?? 'nobody'}
                        className="border-b border-line align-top"
                    >
                        <th scope="row" className="py-2 pr-2 text-left font-normal text-ink">
                            {person.full_name ?? 'Працівника не вказано'}
                            {person.post_label && (
                                <span className="block text-xs text-ink-muted">
                                    {person.post_label}
                                </span>
                            )}
                        </th>
                        <td className="px-2 py-2">
                            {person.stages.map((one) => (
                                <span key={one.stage} className="block">
                                    <StageName stage={one.stage} />
                                </span>
                            ))}
                        </td>
                        <td className="py-2 pl-2 text-right font-semibold text-ink">
                            {person.stages.map((one) => (
                                <span key={one.stage} className="block">
                                    {pieces(one.packs)}
                                </span>
                            ))}
                        </td>
                    </tr>
                ))}
            </tbody>
        </table>
    );
}

function Stock({ answer }: { answer: NonNullable<BatteryInsight['stock']['data']> }) {
    const least = stockFor(answer);
    return (
        <>
            {least && (
                <p className="m-0 text-sm text-ink-muted">
                    <span className="text-ink">
                        Вільного складу вистачить на{' '}
                        <strong className="font-semibold">{pieces(least.packs)}</strong> шт.
                    </span>{' '}
                    Найменше: {least.stops}.
                </p>
            )}
            <table className="w-full border-collapse text-sm tabular-nums">
                <thead>
                    <tr className={HEAD}>
                        <th scope="col" className="py-2 pr-2 font-semibold">
                            Комплектуюча
                        </th>
                        <th scope="col" className={`${NUMBER} font-semibold`}>
                            На один
                        </th>
                        <th scope="col" className="py-2 pl-2 text-right font-semibold">
                            На складі
                        </th>
                    </tr>
                </thead>
                <tbody>
                    {answer.lines.map((line) => (
                        <tr key={line.material_id} className="border-b border-line">
                            <th scope="row" className="py-2 pr-2 text-left font-normal text-ink">
                                {line.name}
                            </th>
                            <td className={NUMBER}>
                                {pieces(line.needed)} {line.unit}
                            </td>
                            <td
                                className={`py-2 pl-2 text-right whitespace-nowrap ${line.short > 0 ? 'font-semibold text-danger' : 'text-ink'}`}
                            >
                                {pieces(line.in_stock)} {line.unit}
                            </td>
                        </tr>
                    ))}
                </tbody>
            </table>
        </>
    );
}

/** The photo or the model's own picture, the model on a press (it is heavy), or the words. */
function Picture({ card }: { card: BatteryInsight['card'] }) {
    const [turning, setTurning] = useState(false);
    const model = catalogMediaUrl('battery', card.id, 'model3d', card.media.model3d);
    const still =
        catalogMediaUrl('battery', card.id, 'photo', card.media.photo, 'thumb') ??
        catalogMediaUrl('battery', card.id, 'model3d', card.media.model3d_thumb, 'thumb');
    if (model && turning) {
        return (
            <div className="w-full @3xl:w-96">
                <Suspense
                    fallback={
                        <p className="m-0 flex h-64 items-center justify-center text-sm text-ink-muted">
                            Завантажуємо модель…
                        </p>
                    }
                >
                    <ModelViewer url={model} compact heightClass="h-64" />
                </Suspense>
            </div>
        );
    }
    return (
        <div className="flex shrink-0 flex-col gap-2">
            {still ? (
                <img
                    src={still}
                    alt={`Батарея ${card.article}`}
                    width={132}
                    height={88}
                    className="h-[88px] w-[132px] rounded-md border border-line object-contain"
                />
            ) : (
                <span className="flex h-[88px] w-[132px] items-center justify-center rounded-md border border-dashed border-line-strong px-5 text-center text-xs text-ink-muted">
                    Фото ще не додано
                </span>
            )}
            {model && (
                <Button variant="secondary" size="sm" onClick={() => setTurning(true)}>
                    Показати 3D-модель
                </Button>
            )}
        </div>
    );
}

function Scrap({ scrap }: { scrap: NonNullable<BatteryInsight['scrap']['data']> }) {
    return (
        <>
            <p className="m-0 text-sm text-ink">
                <strong className="font-semibold">{pieces(scrap.defects)}</strong> з{' '}
                {pieces(scrap.total)}
                {scrap.share !== null && `, ${percentWords(scrap.share)}`}
            </p>
            <ul className="m-0 flex list-none flex-col gap-1 p-0 text-sm text-ink-muted">
                {scrap.reasons.map((one) => (
                    <li key={one.reason ?? 'none'}>
                        {one.reason ?? 'причину не вказано'}: {pieces(one.count)}
                    </li>
                ))}
            </ul>
        </>
    );
}

function Blocks({
    page,
    onOpenOrder,
    onCatalog,
}: {
    page: BatteryInsight;
    onOpenOrder: (id: number) => void;
    onCatalog?: (() => void) | undefined;
}) {
    const { card, at } = page;
    // The week counts packs past the last ticked stage: the columns wear its colour.
    const last = page.orders.data?.orders[0]?.stages.at(-1)?.stage;
    const look = (last ? lookOf(last) : null) ?? 'ready';
    return (
        <>
            <div className="flex flex-wrap items-center gap-x-5 gap-y-4">
                <Picture card={card} />
                <div className="flex min-w-0 flex-1 basis-64 flex-col gap-1">
                    <h2 className="m-0 font-mono text-lg font-semibold break-words text-ink sm:text-xl">
                        {card.article}
                    </h2>
                    <p className="m-0 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-muted">
                        {card.cell_code && (
                            <span className="flex items-center gap-2 text-ink">
                                <span
                                    aria-hidden="true"
                                    className="inline-block h-4 w-2 rounded-xs border border-line-strong"
                                    style={card.color ? { background: card.color.bg } : undefined}
                                />
                                Комірки {card.cell_code}
                            </span>
                        )}
                        {card.display_name && <span>{card.display_name}</span>}
                        {card.is_active === false && (
                            <span className="text-warning">Картку вимкнено в «Каталозі»</span>
                        )}
                    </p>
                </div>
                {onCatalog && (
                    <Button variant="secondary" onClick={onCatalog}>
                        До карток у «Каталозі»
                    </Button>
                )}
            </div>
            <Block title="У замовленнях" kind="orders" block={page.orders}>
                {(data) => (
                    <BatteryOrders data={data} today={kyivISODate(at)} onOpen={onOpenOrder} />
                )}
            </Block>
            <div className="grid gap-x-12 gap-y-5 @4xl:grid-cols-2">
                <Block title="Зроблено" beside="за 7 днів" kind="made" block={page.made}>
                    {(made) => <Week made={made} at={at} color={STAGE_LOOK[look].bg} />}
                </Block>
                <Block title="Темп" beside="за годину роботи" kind="tempo" block={page.tempo}>
                    {(data) => <Tempo data={data} />}
                </Block>
                <Block title="Хто робить сьогодні" kind="people" block={page.people}>
                    {(data) => <People data={data} />}
                </Block>
                <div className="flex min-w-0 flex-col gap-5">
                    <Block title="Склад" kind="stock" block={page.stock}>
                        {(answer) => <Stock answer={answer} />}
                    </Block>
                    <Block title="Брак" beside="за 30 днів" kind="scrap" block={page.scrap}>
                        {(scrap) => <Scrap scrap={scrap} />}
                    </Block>
                </div>
            </div>
        </>
    );
}

/**
 * One battery, everything the plant knows of it on one page («ЗВ-14»): the
 * orders that ask for it, the week, the pace, the people, the stock and the
 * scrap. A block with nothing behind it says which part is missing: it never
 * stands empty and never shows a number nobody counted.
 */
export function BatteryPage({
    batteryId,
    backLabel,
    onBack,
    onOpenOrder,
    onCatalog,
}: {
    batteryId: number;
    backLabel: string;
    onBack: () => void;
    onOpenOrder: (id: number) => void;
    /** Absent for a viewer the catalogue does not open for. */
    onCatalog?: (() => void) | undefined;
}) {
    const read = useQuery({ ...batteryInsightQuery(batteryId), refetchInterval: 60_000 });
    return (
        <div className="flex flex-col items-start gap-3">
            <Button variant="ghost" size="sm" onClick={onBack}>
                <ArrowLeft size={18} aria-hidden="true" />
                {backLabel}
            </Button>
            <Card padding="md" className="w-full min-w-0">
                <div className="@container flex flex-col gap-5">
                    {read.isError && (
                        <LoadFailed
                            text={`${
                                read.data
                                    ? 'Сторінка не оновилась, показано останні числа'
                                    : 'Сторінка батареї не завантажилась'
                            }: ${stationErrorText(read.error)}`}
                            onRetry={() => void read.refetch()}
                            busy={read.isFetching}
                        />
                    )}
                    {read.data ? (
                        <Blocks page={read.data} onOpenOrder={onOpenOrder} onCatalog={onCatalog} />
                    ) : (
                        !read.isError && <Skeleton lines={5} className="h-[320px]" />
                    )}
                </div>
            </Card>
        </div>
    );
}
