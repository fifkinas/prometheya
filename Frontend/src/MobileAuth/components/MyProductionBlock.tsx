import { useQuery } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import { Card, Collapsible, StatCard } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatKyivMoment } from '@/features/workplace/kyivTime';

/**
 * The five counts, in the order a pack passes through the shop.
 *
 * «Надруковано» is first and is the odd one: the other four are scans of work
 * done, this one is labels minted. It said «Зібрано» until 19.09.2026 — a
 * printed sticker is not a built pack, and the scan that would make it one is
 * «П-1» and does not exist yet.
 */
const COUNTS: {
    key: 'printed' | 'welded' | 'soldered' | 'tested_ok' | 'tested_defect';
    label: string;
}[] = [
    { key: 'printed', label: 'Надруковано' },
    { key: 'welded', label: 'Зварено' },
    { key: 'soldered', label: 'Спаяно' },
    { key: 'tested_ok', label: 'Перевірено' },
    { key: 'tested_defect', label: 'Брак' },
];

const STAGE_LABELS: Record<string, string> = {
    welded: 'Зварювання',
    soldered: 'Паяння',
    tested_ok: 'Готово',
    tested_defect: 'Брак',
    reprint: 'Передрук',
};

interface MyProductionBlockProps {
    /** The day «Дані за день» is showing — this block follows it, like the counters above. */
    day: string;
}

/**
 * «Виробництво за сканами»: the person's own scanned day, on their own phone.
 *
 * Until «М-5» every one of these figures — the scans, the norm percentage, the
 * per-article split — was readable only by a holder of `view_all_logs`, so the
 * person who made the packs was the one person who could not see how many.
 *
 * It is deliberately a second block rather than new numbers inside
 * «Друк етикеток»: the counters above come from the foreman's book and these
 * come from the scanner, the two are allowed to differ, and the whole point of
 * the reconciliation view is that nobody adds them up by accident. Each block
 * says which book it is reading.
 */
export function MyProductionBlock({ day }: MyProductionBlockProps) {
    const production = useQuery({
        queryKey: authKeys.myProduction(day),
        queryFn: () => authApi.getMyProduction(day),
        staleTime: 30_000,
    });

    if (production.isPending) return null;

    if (production.isError) {
        return (
            <Card padding="md" className="flex flex-col gap-2">
                <p className="overline">Виробництво за сканами</p>
                <p role="alert" className="text-sm font-semibold text-danger">
                    {stationErrorText(production.error)}
                </p>
            </Card>
        );
    }

    const data = production.data;
    const shown = COUNTS.filter(({ key }) => data.counts[key] > 0);
    const { norm } = data;

    return (
        <section className="flex flex-col gap-4" aria-label="Виробництво за сканами">
            <div className="flex flex-col gap-1">
                <h2 className="overline text-ink-muted">Виробництво за сканами</h2>
                {/* The counters above this block are the foreman's book. Two
                    books run in parallel until they agree, and a phone that
                    labelled neither would be the surest way to make a person
                    read one number twice. */}
                <p className="text-xs text-ink-muted">
                    Вище — за табелем бригадира, тут — за сканами.
                </p>
            </div>

            {shown.length === 0 ? (
                <Card padding="md">
                    <p className="text-sm text-ink-muted">Сканувань за цей день ще немає.</p>
                </Card>
            ) : (
                <>
                    {/* Only the non-zero ones: a welder shown
                        «Зібрано 0 · Брак 0» reads four zeros about work that
                        is not his. */}
                    <div className="grid grid-cols-2 gap-4">
                        {shown.map(({ key, label }) => (
                            <StatCard
                                key={key}
                                label={label}
                                value={data.counts[key]}
                                tone={key === 'tested_defect' ? 'danger' : 'default'}
                            />
                        ))}
                    </div>

                    <Card padding="md" className="flex flex-col gap-2">
                        <span className="overline">Норма</span>
                        {/* Never 0 % for a missing norm — a card whose norm the
                            office has not filled in says so, because 0 % reads
                            as «you did nothing». */}
                        <p className="text-lg font-semibold tnum text-ink">
                            {norm.percent === null
                                ? 'Норму не задано'
                                : `${Math.round(norm.percent)}%`}
                        </p>
                        {norm.without_norm > 0 && (
                            <p className="text-sm text-ink-muted">
                                {`Без норми: ${norm.without_norm} шт.`}
                            </p>
                        )}
                    </Card>

                    {data.printed_by_battery.length > 0 && (
                        <Card padding="md" className="flex flex-col gap-2">
                            <span className="overline">Надруковано за моделями</span>
                            <ul className="flex flex-col divide-y divide-line">
                                {data.printed_by_battery.map((row) => (
                                    <li
                                        key={row.battery_id}
                                        className="flex items-center justify-between gap-4 py-2"
                                    >
                                        <span className="min-w-0 break-words text-sm text-ink">
                                            {row.battery_name}
                                        </span>
                                        <span className="shrink-0 text-sm font-semibold tnum text-ink">
                                            {`${row.count} шт.`}
                                        </span>
                                    </li>
                                ))}
                            </ul>
                        </Card>
                    )}

                    {data.events.length > 0 && (
                        <Collapsible
                            title="Сканування за день"
                            storageKey="cabinet_scans"
                            badge={data.events.length}
                        >
                            <ul className="flex flex-col divide-y divide-line">
                                {data.events.map((event) => (
                                    <li
                                        key={`${event.serial}-${event.stage}-${event.scanned_at}`}
                                        className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-3"
                                    >
                                        <span className="text-base font-semibold tnum text-ink">
                                            {event.serial}
                                        </span>
                                        <span className="text-sm text-ink-muted">
                                            {`${STAGE_LABELS[event.stage] ?? event.stage} · ${formatKyivMoment(event.scanned_at)}`}
                                        </span>
                                        <span className="basis-full text-sm text-ink-muted">
                                            {event.defect_reason
                                                ? `${event.battery_name} · ${event.defect_reason}`
                                                : event.battery_name}
                                        </span>
                                    </li>
                                ))}
                            </ul>
                        </Collapsible>
                    )}
                </>
            )}
        </section>
    );
}
