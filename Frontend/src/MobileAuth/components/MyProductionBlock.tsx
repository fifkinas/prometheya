import { serialForPeople } from '@/lib/serial';
import { MyDayTimeline } from './MyDayTimeline';
import { NormClockLines } from './NormClockLines';
import { useQuery } from '@tanstack/react-query';

import type { MyProduction } from '@/api/authService';
import { useCabinetReads } from '@/MobileAuth/cabinetReads';
import { Card, Collapsible, StatCard } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { tempoText } from '@/features/production/tempo';
import { formatKyivMoment } from '@/features/workplace/kyivTime';
import {
    CREDIT_TASK_WORDS,
    creditLineText,
    kyivDate,
    type CreditLine,
} from '@/features/production/credit';
import { formatStartDate } from '@/lib/date';

/**
 * The five tiles, in the order a pack passes through the shop.
 *
 * Four are scans of work done. «Зібрано» is the assembly bench reading a
 * filled holder («П-1», 20.09.2026), and it is credited to whoever is bound to
 * that table — who need not be the person who printed the label. The labels
 * themselves are counted in «Етикетки виробів» above. «Перевірено» is a
 * tester's hands: both verdicts.
 *
 * The fifth, «Брак», is the defects found in this person's OWN work («П-5»,
 * owner 26.09.2026), listed under the tiles with who found each. Until then
 * the tile counted the tester's defect verdicts, so a welder's phone never
 * showed a failed weld of his.
 */
const TILES: {
    key: string;
    label: string;
    value: (data: MyProduction) => number;
    danger?: boolean;
}[] = [
    { key: 'assembled', label: 'Зібрано', value: (d) => d.counts.assembled },
    { key: 'welded', label: 'Зварено', value: (d) => d.counts.welded },
    { key: 'soldered', label: 'Спаяно', value: (d) => d.counts.soldered },
    {
        key: 'checked',
        label: 'Перевірено',
        value: (d) => d.counts.tested_ok + d.counts.tested_defect,
    },
    { key: 'defects', label: 'Брак', value: (d) => d.defects_made?.length ?? 0, danger: true },
];

const STAGE_LABELS: Record<string, string> = {
    assembled: 'Зібрано',
    welded: 'Зварювання',
    soldered: 'Паяння',
    tested_ok: 'Готово',
    tested_defect: 'Брак',
    reprint: 'Передрук',
};

/**
 * The lines that make the norm's count differ from the tiles («КЯ-3»).
 *
 * Outside the «no scans» branch on purpose: a welder whose pack was found
 * faulty on a day he did not scan has nothing on the tiles and a −1 on the
 * norm, and that −1 must be readable on his own phone.
 */
function CreditCard({ lines }: { lines: CreditLine[] }) {
    if (lines.length === 0) return null;
    return (
        <Card padding="md" className="flex flex-col gap-2">
            <span className="overline">Зарахування за день</span>
            <ul className="flex flex-col divide-y divide-line">
                {lines.map((line) => (
                    <li
                        key={`${line.kind}-${line.serial}-${line.pass_no}-${line.at}`}
                        className="flex flex-col gap-0.5 py-2"
                    >
                        <span
                            className={`text-base font-semibold tnum ${line.delta < 0 ? 'text-danger' : 'text-ink'}`}
                        >
                            {creditLineText(line)}
                        </span>
                        <span className="text-sm text-ink-muted">
                            {[
                                `${CREDIT_TASK_WORDS[line.task] ?? line.task}, виріб ${serialForPeople(line.serial)}`,
                                line.battery_name,
                                line.kind === 'debit' &&
                                    line.made_at &&
                                    `зроблено ${kyivDate(line.made_at)}`,
                                line.kind === 'redo' && `прохід ${line.pass_no}`,
                            ]
                                .filter(Boolean)
                                .join(' · ')}
                        </span>
                    </li>
                ))}
            </ul>
        </Card>
    );
}

interface MyProductionBlockProps {
    /** The day «Дані за день» is showing — this block follows it, like the counters above. */
    day: string;
}

/**
 * «Виробництво за сканами»: the person's own scanned day, on their own phone.
 *
 * Until «М-5» every one of these figures — the scans, the norm percentage —
 * was readable only by a holder of `view_all_logs`, so the person who made the
 * packs was the one person who could not see how many.
 *
 * The labels this person printed left for «Етикетки виробів» above («П-8»,
 * 20.09.2026). Paper and packs are two different counts, and a block that
 * showed both would be read as one.
 *
 * It is deliberately a second block rather than new numbers inside
 * «Друк етикеток»: the counters above come from the foreman's book and these
 * come from the scanner, the two are allowed to differ, and the whole point of
 * the reconciliation view is that nobody adds them up by accident. Each block
 * says which book it is reading.
 */
export function MyProductionBlock({ day }: MyProductionBlockProps) {
    // The floor's `/profile/production` or, from home, `/home/production` («СК-45»).
    const reads = useCabinetReads();
    const production = useQuery({ ...reads.production(day), staleTime: 30_000 });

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
    const shown = TILES.filter((tile) => tile.value(data) > 0);
    const defects = data.defects_made ?? [];
    const { norm } = data;

    return (
        <section className="flex flex-col gap-4" aria-label="Виробництво за сканами">
            <div className="flex flex-col gap-1">
                <h2 className="overline text-ink-muted">Виробництво за сканами</h2>
                {/* The counters above this block are the foreman's book. Two
                    books run in parallel until they agree, and a phone that
                    labelled neither would be the surest way to make a person
                    read one number twice. */}
                {/* Home draws no foreman's book above it («СК-45»), so the
                    line would point at nothing. */}
                {!reads.home && (
                    <p className="text-xs text-ink-muted">
                        Вище — за табелем бригадира, тут — за сканами.
                    </p>
                )}
            </div>

            {/* «КЯ-5»: the balance over the month's unpaid days, one line, said
                on an empty day too; silent with no day that had a norm. */}
            {data.norm_balance?.text && (
                <p className="text-sm font-semibold text-ink">
                    {`Норма за період: ${data.norm_balance.text}`}
                    {data.norm_balance.since && (
                        <span className="font-normal text-ink-muted">
                            {` (з ${formatStartDate(data.norm_balance.since)})`}
                        </span>
                    )}
                </p>
            )}

            {/* «ПР-3»: the second pay line, under the balance it grows from —
                the last receipt and the open period, in the server's words.
                Nothing while the premium is off. */}
            {data.premium && data.premium.lines.length > 0 && (
                <div className="flex flex-col gap-0.5" data-testid="premium-lines">
                    {data.premium.lines.map((line) => (
                        <p key={line} className="m-0 text-sm text-ink">
                            {line}
                        </p>
                    ))}
                </div>
            )}

            <CreditCard lines={data.credit ?? []} />

            {/* «КЯ-15»: the day as a strip, with its own ‹ date ›. Folded by
                default — the tiles below answer «скільки», the strip «як». */}
            <Collapsible title="Мій день" storageKey="cabinet_my_day">
                <MyDayTimeline day={day} />
            </Collapsible>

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
                        {shown.map((tile) => (
                            <StatCard
                                key={tile.key}
                                label={tile.label}
                                value={tile.value(data)}
                                tone={tile.danger ? 'danger' : 'default'}
                            />
                        ))}
                    </div>

                    {/* «П-6»: one line, never a figure under two intervals. */}
                    {data.tempo && (
                        <p className="text-sm text-ink-muted">
                            {`Між сканами: ${tempoText(data.tempo.median_seconds)} (медіана з ${data.tempo.n})`}
                        </p>
                    )}

                    {defects.length > 0 && (
                        <Card padding="md" className="flex flex-col gap-2">
                            <span className="overline">Ваш брак за день</span>
                            <ul className="flex flex-col divide-y divide-line">
                                {defects.map((defect) => (
                                    <li
                                        key={`${defect.serial}-${defect.found_at ?? ''}`}
                                        className="flex flex-col gap-0.5 py-2"
                                    >
                                        <span className="flex flex-wrap items-baseline gap-x-3">
                                            <span className="text-base font-semibold tnum text-ink">
                                                {serialForPeople(defect.serial)}
                                            </span>
                                            <span className="text-sm text-ink">
                                                {defect.battery_name}
                                            </span>
                                        </span>
                                        <span className="text-sm text-danger">
                                            {[
                                                defect.defect_reason ?? 'причину не вказано',
                                                defect.defect_stage &&
                                                    `етап: ${defect.defect_stage}`,
                                            ]
                                                .filter(Boolean)
                                                .join(', ')}
                                        </span>
                                        <span className="text-sm text-ink-muted">
                                            {[
                                                // From home the finder's name is not
                                                // sent («СК-45»): say nothing rather
                                                // than «невідомо» about a known person.
                                                reads.home && !defect.found_by_name
                                                    ? null
                                                    : `виявив ${defect.found_by_name ?? 'невідомо'}`,
                                                defect.found_at &&
                                                    formatKyivMoment(defect.found_at),
                                            ]
                                                .filter(Boolean)
                                                .join(' · ')}
                                        </span>
                                    </li>
                                ))}
                            </ul>
                        </Card>
                    )}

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
                        {/* «У-5»: what is left at the person's own tempo, the
                            hour it lands on, and the day in segments. */}
                        {norm.clock && <NormClockLines clock={norm.clock} />}
                    </Card>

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
                                            {serialForPeople(event.serial)}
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
