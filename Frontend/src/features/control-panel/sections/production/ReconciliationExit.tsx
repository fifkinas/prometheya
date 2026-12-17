import { useQuery } from '@tanstack/react-query';

import { productionApi, type ExitDay, type ReconcileExit } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Badge, Button, Skeleton } from '@/components/ui';
import { STATION_KIND_LABELS } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatStartDate } from '@/lib/date';
import { plural } from '@/lib/plural';

/**
 * A percent from the two whole numbers it is made of, to one decimal.
 *
 * Rounded toward the side that fails, never toward the threshold: a bind rate
 * of 94,96 % must not read «95 %» beside a day marked failed, and a 2,04 %
 * difference must not read «2 %». The server judges in integers; the screen
 * only has to avoid contradicting it.
 */
function percent(num: number, den: number, toward: 'down' | 'up'): string {
    const tenths = (num * 1000) / den;
    const value = (toward === 'down' ? Math.floor(tenths) : Math.ceil(tenths)) / 10;
    return `${String(value).replace('.', ',')}%`;
}

function bindLine(day: ExitDay, needed: number): string {
    if (day.scans === 0) return 'сканувань не було';
    const share = percent(day.bound, day.scans, 'down');
    return day.bind_ok
        ? `закріплено ${share}`
        : `закріплено ${share} - потрібно щонайменше ${needed}%`;
}

function worstLine(day: ExitDay, limit: number): string {
    const worst = day.worst;
    if (worst === null) return 'розбіжностей з бригадиром немає';
    const who = `${worst.full_name}, ${worst.battery_name} (${STATION_KIND_LABELS[worst.task]})`;
    const against =
        worst.foreman === 0
            ? `${worst.scanned} ${plural(worst.scanned, 'скан', 'скани', 'сканів')}, у табелі бригадира рядка немає`
            : `${worst.scanned} проти ${worst.foreman} у бригадира, ${percent(Math.abs(worst.delta), worst.foreman, 'up')}`;
    const more =
        day.rows_over > 1
            ? `; ще ${day.rows_over - 1} ${plural(day.rows_over - 1, 'рядок', 'рядки', 'рядків')} понад ${limit}%`
            : '';
    return `найбільша розбіжність: ${who} - ${against}${more}`;
}

function verdict(data: ReconcileExit) {
    if (data.passed) {
        return (
            <Badge tone="success">
                Умову виконано: {data.needed} з {data.needed} днів поспіль
            </Badge>
        );
    }
    return (
        <Badge tone="warning">
            Поспіль виконано: {data.streak} з {data.needed}
        </Badge>
    );
}

/**
 * «Вихід із подвійного обліку» («З-10», 05.10.2026): may the scan book replace
 * the foreman's?
 *
 * The plan's exit, read by the server over the last five working days before
 * today — a working day is one either book holds something for, so a Sunday
 * nobody worked is skipped, not failed. Each day says which half failed and
 * names the row furthest off, because the plan asks for every larger
 * difference to be explained by a person, and this is the row to ask about.
 * Independent of the date picker: the question is always about the days
 * behind today.
 */
export default function ReconciliationExit() {
    const { data, isPending, isError, error, refetch } = useQuery({
        queryKey: productionKeys.reconcileExit(),
        queryFn: () => productionApi.getReconcileExit(),
        staleTime: 300_000,
    });

    let body;
    if (isPending) {
        body = <Skeleton lines={3} />;
    } else if (isError) {
        body = (
            <div role="alert" className="flex flex-col items-start gap-2 text-sm text-danger">
                {stationErrorText(error)}
                <Button size="sm" variant="secondary" onClick={() => void refetch()}>
                    Перерахувати вихід ще раз
                </Button>
            </div>
        );
    } else if (data.days.length === 0) {
        body = (
            <p className="m-0 text-sm text-ink-muted">
                За останні {data.lookback_days} {plural(data.lookback_days, 'день', 'дні', 'днів')}{' '}
                немає ні сканувань, ні записів бригадира - рахунок почнеться з першого дня
                подвійного обліку.
            </p>
        );
    } else {
        body = (
            <>
                <div className="flex flex-wrap items-center gap-2">
                    {verdict(data)}
                    {data.days.length < data.needed && (
                        <span className="text-sm text-ink-muted">
                            Робочих днів із записами поки {data.days.length}, потрібно {data.needed}
                            .
                        </span>
                    )}
                </div>
                <ul className="m-0 flex list-none flex-col gap-2 p-0 text-sm">
                    {data.days.map((day) => (
                        <li
                            key={day.date}
                            data-testid="exit-day"
                            className="flex flex-wrap items-baseline gap-x-3 gap-y-1"
                        >
                            <span className="tnum font-semibold text-ink">
                                {formatStartDate(day.date)}
                            </span>
                            <Badge tone={day.passed ? 'success' : 'danger'} size="sm">
                                {day.passed ? 'виконано' : 'не виконано'}
                            </Badge>
                            <span className={day.bind_ok ? 'text-ink-muted' : 'text-danger'}>
                                {bindLine(day, data.bind_percent)}
                            </span>
                            <span className={day.delta_ok ? 'text-ink-muted' : 'text-danger'}>
                                {worstLine(day, data.delta_percent)}
                            </span>
                        </li>
                    ))}
                </ul>
            </>
        );
    }

    return (
        <section aria-labelledby="reconciliation-exit" className="flex flex-col gap-2">
            <h3 id="reconciliation-exit" className="m-0 text-sm font-semibold text-ink">
                Вихід із подвійного обліку
            </h3>
            {data && (
                // The rule's numbers come with the answer, so the sentence can
                // never name a threshold the server is not judging by.
                <p className="m-0 max-w-prose text-sm text-ink-muted">
                    Табель бригадира можна відпустити, коли {data.needed} робочих днів поспіль
                    закріплено за людьми щонайменше {data.bind_percent}% сканувань і жоден рядок
                    звірки не розходиться з бригадиром більше ніж на {data.delta_percent}%.
                    Сьогоднішній день рахується завтра: табель закривають наприкінці зміни.
                </p>
            )}
            {body}
        </section>
    );
}
