import { Layers } from 'lucide-react';

import type { ProductionDashboard } from '@/api/production.api';
import { Badge, Card, CardHeader } from '@/components/ui';
import { UNIT_STAGE_LABELS } from '@/features/production/stageLabels';

type WipRow = ProductionDashboard['wip'][number];

/**
 * The stages a pack stands at, in the order it passes them.
 *
 * `scrapped` is missing because the server leaves written-off packs out of
 * `wip` — they are not work in progress. `printed` and `discarded` are
 * missing because they are paper: a label off the roll, and one in the bin.
 *
 * «Зібрано» left this card on 19.09.2026, when the owner read «ЗІБРАНО 13»
 * over thirteen printed stickers, and came back on 20.09.2026 with «П-1»: a
 * unit stands at `assembled` because the assembly bench scanned a filled
 * holder, so the first column is a rack of packs waiting for the welders
 * again. The labels themselves are counted on «Столи», in
 * `PrintedLabelsCard`, off the board the floor reads.
 */
const STAGES = ['assembled', 'welded', 'soldered', 'ready', 'defect'] as const;
type WipStage = (typeof STAGES)[number];

interface StageWipCardProps {
    rows: WipRow[];
}

/** «—» for nothing, so the few cells that do hold packs are the ones the eye finds. */
function Cell({ value, stage }: { value: number; stage: WipStage }) {
    if (value === 0) return <span className="text-ink-subtle">—</span>;
    if (stage === 'defect') {
        return (
            <Badge tone="danger" size="sm">
                {value}
            </Badge>
        );
    }
    return <>{value}</>;
}

/**
 * Where the packs stand right now, article by article («З-8»).
 *
 * NOT scoped to the day on screen: `wip` is every unit by its current stage,
 * because a pack assembled yesterday and welded today is on the soldering
 * table's queue either way. The subtitle says so, or a director picking last
 * Tuesday would take this for Tuesday's figures.
 */
export default function StageWipCard({ rows }: StageWipCardProps) {
    const totals = STAGES.reduce(
        (acc, stage) => ({ ...acc, [stage]: rows.reduce((sum, row) => sum + row[stage], 0) }),
        {} as Record<WipStage, number>,
    );

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Layers size={16} aria-hidden="true" />
                        Зараз на ділянках
                    </span>
                }
                subtitle="Де вироби стоять зараз, незалежно від обраного дня."
            />

            {rows.length === 0 ? (
                <p className="text-sm text-ink-muted">На ділянках зараз нічого немає.</p>
            ) : (
                // Bounded, with its own scroll: a plant with thirty articles in
                // flight must not push the defect shelf below the fold.
                <div className="max-h-[360px] overflow-auto rounded-md border border-line">
                    <table className="w-full min-w-[600px] border-collapse text-sm">
                        <thead className="sticky top-0 z-10 bg-surface-raised">
                            <tr className="text-left text-xs uppercase tracking-wide text-ink-muted">
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Виріб
                                </th>
                                {STAGES.map((stage) => (
                                    <th
                                        key={stage}
                                        scope="col"
                                        className="px-3 py-2 text-right font-semibold"
                                    >
                                        {UNIT_STAGE_LABELS[stage]}
                                    </th>
                                ))}
                            </tr>
                        </thead>
                        <tbody>
                            {rows.map((row) => (
                                // The name joins the id: the foreman fallback can
                                // send a negative id for an article with no card.
                                <tr
                                    key={`${row.battery_id}:${row.battery_name}`}
                                    className="border-t border-line"
                                >
                                    <th
                                        scope="row"
                                        className="max-w-[240px] truncate px-3 py-2 text-left font-semibold text-ink"
                                    >
                                        {row.battery_name}
                                    </th>
                                    {STAGES.map((stage) => (
                                        <td key={stage} className="tnum px-3 py-2 text-right">
                                            <Cell value={row[stage]} stage={stage} />
                                        </td>
                                    ))}
                                </tr>
                            ))}
                        </tbody>
                        <tfoot className="sticky bottom-0 bg-surface-raised">
                            <tr className="border-t border-line-strong">
                                <th
                                    scope="row"
                                    className="px-3 py-2 text-left font-semibold text-ink"
                                >
                                    Разом
                                </th>
                                {STAGES.map((stage) => (
                                    <td
                                        key={stage}
                                        className="tnum px-3 py-2 text-right font-semibold text-ink"
                                    >
                                        {totals[stage]}
                                    </td>
                                ))}
                            </tr>
                        </tfoot>
                    </table>
                </div>
            )}
        </Card>
    );
}
