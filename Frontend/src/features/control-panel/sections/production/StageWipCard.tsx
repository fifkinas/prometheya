import { useState } from 'react';
import { Layers } from 'lucide-react';

import { RACK_STAGES, type ProductionDashboard, type RackStage } from '@/api/production.api';
import { Badge, Card, CardHeader } from '@/components/ui';
import { UNIT_STAGE_LABELS } from '@/features/production/stageLabels';

import { ageText } from './rackAge';
import RackSheet, { type RackChoice } from './RackSheet';
import { RACK_WAITS_FOR } from './rackWords';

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

function isRack(stage: WipStage): stage is RackStage {
    return (RACK_STAGES as readonly string[]).includes(stage);
}

/** «—» for nothing, so the few cells that do hold packs are the ones the eye finds. */
function Cell({
    row,
    stage,
    onOpen,
}: {
    row: WipRow;
    stage: WipStage;
    onOpen: (rack: RackChoice) => void;
}) {
    const value = row[stage];
    if (value === 0) return <span className="text-ink-subtle">-</span>;
    if (stage === 'defect') {
        return (
            <Badge tone="danger" size="sm">
                {value}
            </Badge>
        );
    }
    if (!isRack(stage)) return <>{value}</>;

    // A rack cell is a door to its packs («П-2»): the count, how long the
    // oldest has stood, and — past the owner's week — how many.
    const age = row.ages?.[stage];
    const oldest = ageText(age?.oldest_at);
    return (
        <button
            type="button"
            onClick={() =>
                onOpen({ stage, batteryId: row.battery_id, batteryName: row.battery_name })
            }
            aria-label={`Показати вироби: ${row.battery_name}, ${RACK_WAITS_FOR[stage]}`}
            className="inline-flex flex-col items-end rounded px-1 text-right hover:bg-surface-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
        >
            <span className="font-semibold text-accent-text">{value}</span>
            {oldest && <span className="text-xs text-ink-muted">найстаріший: {oldest}</span>}
            {age && age.over_week > 0 && (
                <span className="text-xs font-semibold text-danger">
                    понад тиждень: {age.over_week}
                </span>
            )}
        </button>
    );
}

/**
 * Where the packs stand right now, article by article («З-8»).
 *
 * NOT scoped to the day on screen: `wip` is every unit by its current stage,
 * because a pack assembled yesterday and welded today is on the soldering
 * table's queue either way. The subtitle says so, or a director picking last
 * Tuesday would take this for Tuesday's figures. Packs presumed gone on a
 * truck are left out by the server (P-221), and the subtitle says that too.
 */
export default function StageWipCard({ rows }: StageWipCardProps) {
    const [rack, setRack] = useState<RackChoice | null>(null);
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
                subtitle="Де вироби стоять зараз, незалежно від обраного дня. Без відвантажених. Число на стелажі відкриває список виробів, найстаріші зверху."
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
                                        {isRack(stage) && (
                                            <span className="block text-[11px] font-normal normal-case tracking-normal">
                                                {RACK_WAITS_FOR[stage]}
                                            </span>
                                        )}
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
                                            <Cell row={row} stage={stage} onOpen={setRack} />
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
            <RackSheet rack={rack} onClose={() => setRack(null)} />
        </Card>
    );
}
