import { useToast } from '@/components/ui';
import {
    useAddWorkLogMutation,
    useDeleteWorkLogMutation,
} from '@/features/foreman/api/foremanMutations';
import type { WorkLogItem } from '@/types';

/**
 * Delete an output or defect entry, then offer the way back — no confirm first.
 *
 * A foreman clearing up a shift taps «Так» dozens of times and stops
 * reading the question by the fourth one, so the dialog cost a tap on
 * every deletion and protected on none of them. It had become a reflex,
 * which is the opposite of a safeguard (C-12).
 *
 * Undo re-adds the row rather than resurrecting it: the server has no
 * un-delete and the entry gets a new id. Nothing downstream cares — the
 * history groups by worker, battery and task, and the merge in
 * core/output.py works on those, not on ids.
 *
 * The values come off the entry that was deleted, not off a form. A form
 * holds whatever the foreman has typed since, and the phase in particular
 * is a switch he may well have moved.
 *
 * Shared by «Виробіток» and «Брак» («Р-27d» 3d-2), so a defect deleted on
 * either tab comes back the same way.
 */
export function useWorkLogRemoval(currentShiftId: number | null) {
    const toast = useToast();
    const addWorkLogMut = useAddWorkLogMutation();
    const deleteWorkLogMut = useDeleteWorkLogMutation();

    /**
     * `entry` is the row being deleted, when the caller holds it; `onDone`
     * runs on success only — on a refusal the row is still there, and
     * closing the list it lives in would say otherwise.
     */
    const remove = (logId: number, entry: WorkLogItem | undefined, onDone?: () => void) => {
        deleteWorkLogMut.mutate(logId, {
            onSuccess: () => {
                onDone?.();
                if (!currentShiftId || !entry) {
                    // Nothing to rebuild it from. Better to say plainly that it
                    // is gone than to show a button that would do nothing.
                    toast.success('Запис видалено');
                    return;
                }
                toast.undo('Запис видалено', () => {
                    addWorkLogMut.mutate(
                        {
                            shiftId: currentShiftId,
                            workerId: entry.worker_id,
                            orderId: entry.order_id ?? null,
                            batteryName: entry.battery_name,
                            taskType: entry.task_type,
                            amount: entry.amount,
                            timePeriod: entry.time_period,
                            isDefect: entry.is_defect ?? false,
                            defectReason: entry.defect_reason ?? null,
                            defectStage: entry.defect_stage ?? null,
                        },
                        {
                            onSuccess: () => toast.success('Запис повернуто'),
                            // A failed undo is the one case where the foreman
                            // has to be told: he thinks the row is back.
                            onError: (error: Error) =>
                                toast.error(error.message || 'Не вдалося повернути запис', 6000),
                        },
                    );
                });
            },
            onError: (error: Error) =>
                toast.error(error.message || 'Не вдалося видалити запис', 6000),
        });
    };

    return {
        remove,
        isPending: deleteWorkLogMut.isPending || addWorkLogMut.isPending,
    };
}
