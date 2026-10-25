import { useMutation, useQueryClient } from '@tanstack/react-query';
import { RotateCcw, ShieldAlert, Trash2 } from 'lucide-react';

import { productionApi, type DefectShelfUnit } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, useConfirm, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { kyivDayClock } from './kyivClock';

interface DefectShelfCardProps {
    units: DefectShelfUnit[];
    /** manage_production — whether the two ways off the shelf are drawn. */
    canManage: boolean;
}

type Exit = 'rework' | 'scrap';

/**
 * The packs the testing table or a desk marked defective, waiting for somebody to decide («З-8»).
 *
 * Two ways off the shelf, and only one of them asks first. «На переробку»
 * opens another pass and the pack comes back to the welding table — nothing
 * is lost, and a confirmation on it would teach the foreman to click through
 * the one that matters. «Списати» is final: a scrapped serial never scans
 * again. So that one asks, in red, for the serial typed back from the line
 * above, the kit's gesture for what no screen can undo.
 *
 * Success is the row leaving the shelf, not the toast: the mutation refreshes
 * the whole production branch, because a rework also moves the stage table and
 * the station that will see the pack next.
 *
 * NOT scoped to the day on screen, like the stage table: the server returns
 * every pack in `defect` now. So the subtitle says so and each row carries its
 * date as well as its time — beside «Готово за день», a bare «о 08:30» under
 * last Tuesday read as a failure on last Tuesday (review, 11.09.2026).
 */
export default function DefectShelfCard({ units, canManage }: DefectShelfCardProps) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const toast = useToast();

    const exit = useMutation({
        mutationFn: ({ serial, to }: { serial: string; to: Exit }) =>
            to === 'rework' ? productionApi.rework(serial) : productionApi.scrap(serial),
        onSuccess: (unit, { to }) => {
            toast.success(
                to === 'rework'
                    ? `Виріб ${unit.serial} відкрито на повторний прохід.`
                    : `Виріб ${unit.serial} списано.`,
            );
        },
        // The server's own sentence: «only a defect may be reworked» and the
        // like name the cause, and a pack somebody else already moved is the
        // likeliest reason to land here.
        onError: (error) => toast.error(stationErrorText(error)),
        onSettled: () => queryClient.invalidateQueries({ queryKey: productionKeys.all }),
    });

    const scrap = async (unit: DefectShelfUnit) => {
        const agreed = await confirm({
            title: `Списати виріб ${unit.serial}?`,
            message: `«${unit.battery_name}» зникне з полиці браку назавжди: списаний номер більше не сканується і на переробку не повертається.`,
            confirmLabel: 'Списати',
            danger: true,
            requireText: unit.serial,
        });
        if (agreed) exit.mutate({ serial: unit.serial, to: 'scrap' });
    };

    const busySerial = exit.isPending ? exit.variables?.serial : undefined;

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
                                        {unit.serial}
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

                            {canManage && (
                                <div className="flex shrink-0 gap-2">
                                    <Button
                                        size="sm"
                                        variant="secondary"
                                        disabled={busySerial !== undefined}
                                        isLoading={
                                            busySerial === unit.serial &&
                                            exit.variables?.to === 'rework'
                                        }
                                        onClick={() =>
                                            exit.mutate({ serial: unit.serial, to: 'rework' })
                                        }
                                    >
                                        <RotateCcw size={14} aria-hidden="true" />
                                        На переробку
                                    </Button>
                                    <Button
                                        size="sm"
                                        variant="danger"
                                        disabled={busySerial !== undefined}
                                        isLoading={
                                            busySerial === unit.serial &&
                                            exit.variables?.to === 'scrap'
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
