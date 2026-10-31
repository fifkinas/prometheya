import { RotateCcw, ShieldAlert, Trash2 } from 'lucide-react';

import { type DefectShelfUnit } from '@/api/production.api';
import { Button, Card, CardHeader } from '@/components/ui';
import { serialForPeople } from '@/lib/serial';
import { kyivDayClock } from './kyivClock';
import { useDefectExit } from './useDefectExit';

interface DefectShelfCardProps {
    units: DefectShelfUnit[];
    /**
     * correct_production — whether the two ways off the shelf are drawn.
     * MANAGE_PRODUCTION until «КЯ-4» (25.10.2026); «Старший» holds this one.
     */
    canCorrect: boolean;
}

/**
 * The packs the testing table or a desk marked defective, waiting for somebody to decide («З-8»).
 *
 * Two ways off the shelf, and only one of them asks first — `useDefectExit`
 * says why; «Знайти виріб» draws the same two through the same hook.
 * Success is the row leaving the shelf, not the toast.
 *
 * NOT scoped to the day on screen, like the stage table: the server returns
 * every pack in `defect` now. So the subtitle says so and each row carries its
 * date as well as its time — beside «Готово за день», a bare «о 08:30» under
 * last Tuesday read as a failure on last Tuesday (review, 11.09.2026).
 */
export default function DefectShelfCard({ units, canCorrect }: DefectShelfCardProps) {
    const { rework, scrap, busy } = useDefectExit();
    const busySerial = busy?.serial;

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <ShieldAlert size={16} aria-hidden="true" />
                        Полиця браку
                    </span>
                }
                subtitle="Що лежить на полиці зараз, незалежно від обраного дня."
                action={
                    units.length > 0 ? (
                        <span className="tnum text-sm font-semibold text-danger">
                            {units.length} шт.
                        </span>
                    ) : undefined
                }
            />

            {units.length === 0 ? (
                <p className="text-sm text-ink-muted">Полиця браку порожня.</p>
            ) : (
                <ul className="max-h-[420px] overflow-y-auto">
                    {units.map((unit) => (
                        <li
                            key={unit.id}
                            className="flex flex-col gap-2 border-t border-line py-3 first:border-t-0 sm:flex-row sm:items-center sm:justify-between"
                        >
                            <div className="min-w-0">
                                <p className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
                                    <span className="font-mono text-sm font-semibold text-ink">
                                        {serialForPeople(unit.serial)}
                                    </span>
                                    <span className="min-w-0 truncate text-sm text-ink">
                                        {unit.battery_name}
                                    </span>
                                </p>
                                <p className="mt-0.5 text-xs text-ink-muted">
                                    {[
                                        unit.defect_reason,
                                        unit.defect_stage && `етап: ${unit.defect_stage}`,
                                        unit.made_by_name && `зробив: ${unit.made_by_name}`,
                                        // «КЯ-1»: put aside at a work table, not
                                        // caught at «ВТК» — the table says where.
                                        unit.found_at_table
                                            ? `знайшов(ла) на столі «${unit.found_at_table}»: ${unit.found_by_name ?? 'стіл не закріплений'}`
                                            : unit.found_by_name && `виявив: ${unit.found_by_name}`,
                                        kyivDayClock(unit.defect_at),
                                    ]
                                        .filter(Boolean)
                                        .join(', ')}
                                </p>
                            </div>

                            {canCorrect && (
                                <div className="flex shrink-0 gap-2">
                                    <Button
                                        size="sm"
                                        variant="secondary"
                                        disabled={busySerial !== undefined}
                                        isLoading={
                                            busySerial === unit.serial && busy?.to === 'rework'
                                        }
                                        onClick={() => rework(unit.serial)}
                                    >
                                        <RotateCcw size={14} aria-hidden="true" />
                                        На переробку
                                    </Button>
                                    <Button
                                        size="sm"
                                        variant="danger"
                                        disabled={busySerial !== undefined}
                                        isLoading={
                                            busySerial === unit.serial && busy?.to === 'scrap'
                                        }
                                        onClick={() => void scrap(unit)}
                                    >
                                        <Trash2 size={14} aria-hidden="true" />
                                        Списати
                                    </Button>
                                </div>
                            )}
                        </li>
                    ))}
                </ul>
            )}
        </Card>
    );
}
