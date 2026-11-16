import { ShieldAlert } from 'lucide-react';
import type { UseQueryResult } from '@tanstack/react-query';

import type { QualityToday } from '@/api/overview.api';
import { RollingFigure, Skeleton } from '@/components/ui';

import { StageCell } from './OutputCards';
import { count, percent, readFailure } from './overviewWords';

/**
 * «Брак сьогодні»: the day's scrap as the foremen's books record it — the
 * totals of `GET /director/quality-today`. «m» is every pack the
 * books recorded today, good and defective, so the line says «записаних»:
 * the books count what was written down, not what passed a check.
 */
export default function DefectCard({
    scrap,
}: {
    scrap: Pick<
        UseQueryResult<QualityToday>,
        'data' | 'isPending' | 'isError' | 'dataUpdatedAt' | 'refetch'
    >;
}) {
    const { stale, failed } = readFailure(scrap, 'брак');
    const cell = 'col-span-2 md:col-span-1';
    if (scrap.isPending) {
        return (
            <StageCell
                icon={ShieldAlert}
                word="Брак сьогодні"
                figure={<Skeleton className="h-8 w-20" />}
                className={cell}
            />
        );
    }
    if (failed || !scrap.data) {
        return (
            <StageCell
                icon={ShieldAlert}
                word="Брак сьогодні"
                figure={<span className="text-[15px] font-semibold text-danger">не прочитано</span>}
                sub={
                    <button
                        type="button"
                        onClick={() => void scrap.refetch()}
                        className="font-semibold text-accent-text hover:underline"
                    >
                        Завантажити ще раз
                    </button>
                }
                className={cell}
            />
        );
    }
    const { good, defect, defect_rate: rate } = scrap.data;
    const recorded = good + defect;
    if (recorded === 0) {
        return (
            <StageCell
                icon={ShieldAlert}
                word="Брак сьогодні"
                figure={<span className="text-[17px] font-bold">ще не записано</span>}
                sub={<span>бригадири ще не здали жодного виробу</span>}
                className={cell}
            />
        );
    }
    return (
        <StageCell
            icon={ShieldAlert}
            word="Брак сьогодні"
            figure={
                <span className={defect > 0 ? 'text-warning' : undefined}>
                    <RollingFigure value={rate} format={percent} />
                </span>
            }
            sub={
                <>
                    <span>
                        <b>{count(defect)}</b> з {count(recorded)} записаних
                    </span>
                    {stale && <span className="font-semibold text-warning">{stale}</span>}
                </>
            }
            className={cell}
        />
    );
}
