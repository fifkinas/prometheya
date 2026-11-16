import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import type { UseQueryResult } from '@tanstack/react-query';

import type { ProductionToday } from '@/api/overview.api';
import { RollingFigure, Skeleton } from '@/components/ui';
import { STAGE_LOOK } from '@/features/production/stageColors';

import { STAGES, count, readFailure } from './overviewWords';

/** One cell of the strip: the word, the figure, the line under it. */
export function StageCell({
    icon: Icon,
    word,
    figure,
    sub,
    className = '',
    iconClassName = '',
}: {
    icon: LucideIcon;
    word: string;
    figure: ReactNode;
    sub?: ReactNode;
    className?: string;
    /** «ЗВ-2a»: a stage's icon takes the stage's colour; the word carries the meaning. */
    iconClassName?: string;
}) {
    return (
        <div
            className={`flex min-w-0 flex-col gap-1 px-4 py-3 md:py-3.5 xl:px-[18px] [@media(max-height:820px)]:md:py-2 ${className}`}
        >
            <span className="flex items-center gap-1.5 text-[13px] font-semibold text-ink-muted">
                <Icon size={16} aria-hidden="true" className={iconClassName} />
                {word}
            </span>
            <span className="text-[30px] font-extrabold leading-none tracking-tight text-ink tabular-nums md:text-[38px] [@media(max-height:820px)]:md:text-[28px]">
                {figure}
            </span>
            {sub && (
                <span className="flex flex-wrap gap-x-3 text-[13px] text-ink-muted tabular-nums [&_b]:font-bold [&_b]:text-ink">
                    {sub}
                </span>
            )}
        </div>
    );
}

/**
 * «Зібрано · Зварено · Спаяно · Готово»: today's scans by stage, from
 * `GET /director/production-today`. «за столами» is how many tables of that kind have a
 * sitter now — said only when the hall was read. No «брак» per stage: no
 * read gives the day's scrap by stage, so the line is left out rather than
 * guessed.
 */
export default function OutputCards({
    floor,
    seatedByKind,
}: {
    floor: Pick<
        UseQueryResult<ProductionToday>,
        'data' | 'isPending' | 'isError' | 'dataUpdatedAt' | 'refetch'
    >;
    /** Null when the hall is not read for this viewer, or not yet. */
    seatedByKind: Record<string, number> | null;
}) {
    const { stale, failed } = readFailure(floor, 'лічильники цеху');
    const wide = 'col-span-2 md:col-span-4 border-b border-line md:border-b-0 md:border-r';

    if (floor.isPending) {
        return (
            <>
                {STAGES.map((stage) => (
                    <StageCell
                        key={stage.key}
                        icon={stage.icon}
                        iconClassName={STAGE_LOOK[stage.key].text}
                        word={stage.word}
                        figure={<Skeleton className="h-8 w-16" />}
                        className="border-b border-line md:border-b-0 md:border-r"
                    />
                ))}
            </>
        );
    }
    if (failed || !floor.data) {
        return (
            <div className={`flex flex-col items-start gap-2 px-[18px] py-3.5 ${wide}`}>
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {failed ?? 'Сервер не відповів: лічильники цеху не прочитано.'}
                </p>
                <button
                    type="button"
                    onClick={() => void floor.refetch()}
                    className="rounded-md border border-line-strong px-3 py-1.5 text-[13px] font-semibold text-ink hover:bg-surface-hover"
                >
                    Завантажити ще раз
                </button>
            </div>
        );
    }
    const data = floor.data;
    if (STAGES.every((stage) => data[stage.key] === 0)) {
        return (
            <div className={`flex flex-col justify-center gap-1 px-[18px] py-3.5 ${wide}`}>
                <p className="m-0 text-[17px] font-bold text-ink">Цех ще не починав</p>
                <p className="m-0 text-[13px] text-ink-muted">
                    Сьогодні ще жодного скану на етапах збирання, зварки, пайки й ВТК.
                </p>
            </div>
        );
    }
    return (
        <>
            {STAGES.map((stage) => {
                const seated = stage.kind && seatedByKind ? (seatedByKind[stage.kind] ?? 0) : null;
                const sub =
                    stage.key === 'ready' ? (
                        <span>
                            на склад з ранку <b>+{count(data.ready)}</b>
                        </span>
                    ) : seated !== null ? (
                        <span>
                            за столами <b>{count(seated)}</b>
                        </span>
                    ) : undefined;
                return (
                    <StageCell
                        key={stage.key}
                        icon={stage.icon}
                        iconClassName={STAGE_LOOK[stage.key].text}
                        word={stage.word}
                        // «Р-27i» i-3: a stage's count rolls its changed digits
                        // when a scan lands while the screen is open.
                        figure={<RollingFigure value={data[stage.key]} format={count} />}
                        sub={sub}
                        className="border-b border-line md:border-b-0 md:border-r"
                    />
                );
            })}
            {stale && (
                <p
                    role="status"
                    className="col-span-2 m-0 border-b border-line px-[18px] py-1.5 text-[12.5px] font-semibold text-warning md:order-last md:col-span-5 md:border-b-0 md:border-t"
                >
                    {stale}
                </p>
            )}
        </>
    );
}
