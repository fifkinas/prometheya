import { useState, useMemo } from 'react';
import type { TaskType, TimePeriod, WorkerInfo } from '@/types';
import { TASK_TYPES, TIME_PERIODS } from '@/types';
import { tradeGroupOf } from '@/lib/roles';
import { useAuthStore } from '@/store/useAuthStore';
import {
    useWorkersQuery,
    useCurrentShiftQuery,
    useActiveBatteriesQuery,
    useDefectOptionsQuery,
} from '@/features/foreman/api/foremanQueries';
import {
    useAddWorkLogMutation,
    useDeleteWorkLogMutation,
} from '@/features/foreman/api/foremanMutations';
import WorkLogHistoryModal from '@/TabletApp/components/modals/WorkLogHistoryModal';
import WorkerPicker from '@/TabletApp/components/tabs/worklogs/WorkerPicker';
import BatteryPicker from '@/TabletApp/components/tabs/worklogs/BatteryPicker';
import HistoryList, { type AggregatedLog } from '@/TabletApp/components/tabs/worklogs/HistoryList';
import { Button, useToast } from '@/components/ui';

export default function WorkLogsTab() {
    const toast = useToast();
    const { workerCode: foremanCode } = useAuthStore();

    // STRICT READS FROM REACT QUERY
    const { data: workersList = [] } = useWorkersQuery(foremanCode || '');
    const { data: shiftData } = useCurrentShiftQuery(foremanCode || '');
    const { data: dbBatteries = [] } = useActiveBatteriesQuery();
    const { data: defectOptions } = useDefectOptionsQuery();

    const addWorkLogMut = useAddWorkLogMutation();
    const deleteWorkLogMut = useDeleteWorkLogMutation();

    const currentShiftId = shiftData?.status === 'success' ? shiftData.shift_id : null;
    // Memoised because the `|| []` branch produced a fresh array on every render,
    // which re-ran the aggregation below on every keystroke in the amount field.
    const workLogs = useMemo(
        () => (shiftData?.status === 'success' ? shiftData.work_logs || [] : []),
        [shiftData],
    );
    const safeWorkers = useMemo(
        () => (Array.isArray(workersList) ? workersList : []),
        [workersList],
    );

    // LOCAL UI STATE
    const [activePeriod, setActivePeriod] = useState<TimePeriod>('MORNING');
    const [workerId, setWorkerId] = useState<number | ''>('');
    const [batteryId, setBatteryId] = useState<string>('');
    const [taskType, setTaskType] = useState<TaskType | ''>('');
    const [amount, setAmount] = useState<string>('');
    const [selectedAggLog, setSelectedAggLog] = useState<AggregatedLog | null>(null);

    /**
     * Selecting a worker fills in their process immediately.
     *
     * This was an effect on [workerId, safeWorkers] -- so it also fired every
     * time React Query refreshed the worker list, silently overwriting the
     * process the foreman had just set by hand. It now happens exactly where it
     * should: at the moment of the tap.
     *
     * Which trade a post belongs to is asked of `tradeGroupOf`, never of a
     * substring. `spec.includes('solderer')` was the last surviving instance of
     * B-6: it matches nothing at all for «Стажер паяльщик» or for any post a
     * director created, so those people got no process filled in and the
     * foreman picked one by hand — with nothing stopping him picking wrong.
     * `processLabel` on the group is the same «Паяння»/«Зварювання»/«Збірка»
     * the buttons below are drawn from, so the two cannot drift apart.
     */
    const selectWorker = (worker: WorkerInfo) => {
        setWorkerId(worker.id);
        const process = tradeGroupOf(worker.specialization, worker.trade_group)?.processLabel;
        if (process) setTaskType(process);
    };

    const aggregatedLogs = useMemo(() => {
        if (!workLogs) return [];
        const phaseLogs = workLogs.filter((log) => (log.time_period || 'MORNING') === activePeriod);
        const result: Record<string, AggregatedLog> = {};

        // One pass instead of scanning the whole roster for each entry.
        const workerById = new Map(safeWorkers.map((w) => [w.id, w]));

        phaseLogs.forEach((log) => {
            const key = `${log.worker_id}_${log.battery_name}_${log.task_type}`;
            if (!result[key]) {
                const worker = workerById.get(log.worker_id);
                result[key] = {
                    key,
                    worker_id: log.worker_id,
                    worker_name: worker?.full_name ?? 'Невідомо',
                    battery_name: log.battery_name,
                    task_type: log.task_type,
                    total_good: 0,
                    total_defect: 0,
                    history: [],
                };
            }
            if (log.is_defect) result[key].total_defect += log.amount;
            else result[key].total_good += log.amount;
            result[key].history.push(log);
        });
        return Object.values(result).sort((a, b) => a.worker_name.localeCompare(b.worker_name));
    }, [workLogs, safeWorkers, activePeriod]);

    /**
     * Today's figures per worker, for the cards in the picker.
     *
     * Across every phase, unlike `aggregatedLogs` above: the question the card
     * answers is «чи я вже записав цю людину сьогодні», and a total that reset
     * when the foreman switched to «Вечір» would answer it wrongly at exactly
     * the moment it matters — when he is deciding whether to enter it again.
     */
    const workerDayTotals = useMemo(() => {
        const totals = new Map<number, { good: number; defect: number }>();
        workLogs.forEach((log) => {
            const row = totals.get(log.worker_id) ?? { good: 0, defect: 0 };
            if (log.is_defect) row.defect += log.amount;
            else row.good += log.amount;
            totals.set(log.worker_id, row);
        });
        return totals;
    }, [workLogs]);

    const handleAdd = () => {
        // alert() was acting as form validation here and blocked the whole tablet
        // until "OK" was pressed -- while it was up, prints and attendance marks were refused.
        if (!workerId || !batteryId || !taskType || !amount || !currentShiftId) {
            toast.warning('Заповніть усі поля');
            return;
        }
        // The battery must travel by NAME: the panel works without production
        // orders, and battery_name is the only identity a work log carries into
        // the reports. The list can refetch between the tap and the submit, so
        // a vanished battery is refused rather than silently sent as "Невідомо".
        const battery = dbBatteries.find((b) => b.id === batteryId);
        if (!battery) {
            toast.warning('Оберіть батарею ще раз');
            setBatteryId('');
            return;
        }
        const entered = Number(amount);
        addWorkLogMut.mutate(
            {
                shiftId: currentShiftId,
                workerId,
                // null, not 0: the panel works by battery name, orders are not
                // chosen here. Zero is a reference to an order that does not
                // exist, which only corrupts reports and breaks the foreign key.
                orderId: null,
                batteryName: battery.name,
                taskType: taskType,
                amount: entered,
                timePeriod: activePeriod,
            },
            {
                // The field is emptied HERE and nowhere else. It used to be
                // emptied the moment the request left, with no handler on
                // either side — so a 422, a 500 or a dead network took the
                // number with it in silence, and the foreman went on believing
                // the plant's output was recorded. This is the main data-entry
                // screen of the whole factory.
                onSuccess: () => {
                    setAmount('');
                    toast.success(`Записано: ${entered} шт`);
                },
                // The number STAYS in the field on a refusal: whoever has to
                // try again should not have to remember what they typed.
                onError: (error: Error) =>
                    toast.error(error.message || 'Не вдалося записати виробіток', 6000),
            },
        );
    };

    // The defect goes onto the same worker x battery x phase row the modal was
    // opened from. The modal closes on success: its `history` prop is a snapshot,
    // so leaving it open would show a list without the defect that was just saved.
    const handleAddDefect = (amountStr: string, reason: string, stage: string) => {
        const defectAmount = Number(amountStr);
        if (
            !selectedAggLog ||
            !currentShiftId ||
            !Number.isFinite(defectAmount) ||
            defectAmount <= 0
        )
            return;
        addWorkLogMut.mutate(
            {
                shiftId: currentShiftId,
                workerId: selectedAggLog.worker_id,
                orderId: null,
                batteryName: selectedAggLog.battery_name,
                taskType: selectedAggLog.task_type,
                amount: defectAmount,
                timePeriod: activePeriod,
                isDefect: true,
                // Both optional by owner decision — an empty string means the
                // foreman did not say, and travels as null.
                defectReason: reason || null,
                defectStage: stage || null,
            },
            {
                onSuccess: () => {
                    setSelectedAggLog(null);
                    toast.success('Брак зафіксовано');
                },
                onError: (error: Error) =>
                    toast.error(error.message || 'Не вдалося зберегти брак', 6000),
            },
        );
    };

    /**
     * Delete the entry, then offer the way back — no confirm first.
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
     * The values come off the entry that was deleted, not off the form. The
     * form holds whatever the foreman has typed since, and the phase in
     * particular is a tab he may well have switched.
     */
    const handleDelete = (logId: number) => {
        const deleted = selectedAggLog?.history.find((entry) => entry.id === logId);

        deleteWorkLogMut.mutate(logId, {
            // The modal closes on success only: on a refusal the row is still
            // there, and closing the list it lives in would say otherwise.
            onSuccess: () => {
                setSelectedAggLog(null);
                if (!currentShiftId || !deleted) {
                    // Nothing to rebuild it from. Better to say plainly that it
                    // is gone than to show a button that would do nothing.
                    toast.success('Запис видалено');
                    return;
                }
                toast.undo('Запис видалено', () => {
                    addWorkLogMut.mutate(
                        {
                            shiftId: currentShiftId,
                            workerId: deleted.worker_id,
                            orderId: deleted.order_id ?? null,
                            batteryName: deleted.battery_name,
                            taskType: deleted.task_type,
                            amount: deleted.amount,
                            timePeriod: deleted.time_period,
                            isDefect: deleted.is_defect ?? false,
                            defectReason: deleted.defect_reason ?? null,
                            defectStage: deleted.defect_stage ?? null,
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

    const setInputAmount = (val: string) => {
        const num = val.replace(/\D/g, '');
        setAmount(num);
    };

    /**
     * The row that is about to be written, said back in words before it is.
     *
     * Four controls stand between the top of this card and «Додати», and the
     * one that decides whose month the row counts into — the worker's card —
     * is the furthest from it: on a phone it is off the top of the screen by
     * the time the quantity is typed. Half the shop shares a surname, so the
     * card that was tapped and the card that was meant are told apart here,
     * before the write, rather than in the history at the end of the month
     * («Л-3»).
     *
     * Looked up rather than remembered from the tap: the list refetches, and a
     * battery that has been retired since must disable the button instead of
     * being refused by a toast after it.
     */
    const pickedWorker = safeWorkers.find((w) => w.id === workerId);
    const pickedBattery = dbBatteries.find((b) => b.id === batteryId);
    const readyToAdd = Boolean(pickedWorker && pickedBattery && taskType && amount);
    // One sentence per reason the button is off, in the order the card is
    // filled in — «Заповніть усі поля» named none of them.
    const readBack = !pickedWorker
        ? 'Оберіть працівника, щоб записати виробіток.'
        : !pickedBattery
          ? 'Оберіть батарею, щоб записати виробіток.'
          : !taskType
            ? 'Оберіть процес, щоб записати виробіток.'
            : !amount
              ? 'Вкажіть кількість, щоб записати виробіток.'
              : `Записуємо: ${pickedWorker.full_name} · ${pickedBattery.name} · ${taskType}`;

    return (
        <div className="flex flex-col gap-5 w-full animate-fade-in pb-12">
            <WorkLogHistoryModal
                aggLog={selectedAggLog}
                onClose={() => setSelectedAggLog(null)}
                onDelete={handleDelete}
                onAddDefect={handleAddDefect}
                defectOptions={defectOptions}
                isPending={addWorkLogMut.isPending || deleteWorkLogMut.isPending}
            />

            {/* TIME SWITCH */}
            <div className="grid grid-cols-3 gap-2 bg-surface p-1.5 rounded-lg border border-surface-hover">
                {TIME_PERIODS.map((p) => (
                    <Button
                        key={p.id}
                        variant={activePeriod === p.id ? 'primary' : 'ghost'}
                        onClick={() => setActivePeriod(p.id)}
                        size="md"
                    >
                        {p.label}
                    </Button>
                ))}
            </div>

            <div className="bg-surface p-5 sm:p-8 rounded-lg shadow-xl flex flex-col gap-8 border border-surface-hover">
                <WorkerPicker
                    workers={safeWorkers}
                    selectedId={workerId}
                    onSelect={selectWorker}
                    totals={workerDayTotals}
                />

                <BatteryPicker
                    batteries={dbBatteries}
                    selectedId={batteryId}
                    onSelect={setBatteryId}
                />

                {/* 3. QUANTITY AND ACTION */}
                <div className="flex flex-col gap-4 pt-2">
                    <span className="overline border-b border-surface-hover pb-2">
                        3 · Процес та кількість
                    </span>
                    {/* One column on a phone: «Зварювання» is eleven characters and
                        a third of 360px is not enough for it at `lg` sizing. */}
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                        {TASK_TYPES.map((t) => (
                            <Button
                                key={t}
                                variant={taskType === t ? 'primary' : 'secondary'}
                                onClick={() => setTaskType(t)}
                                size="lg"
                            >
                                {t}
                            </Button>
                        ))}
                    </div>

                    <div className="mt-2 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                        {/* The quantity is deliberately OUTSIDE the live
                            region: a region that re-announces «1», «12», «120»
                            is noise, and a digit changes neither who is being
                            recorded nor what for. */}
                        <span aria-live="polite" className="text-sm font-semibold text-ink-muted">
                            {readBack}
                        </span>
                        {readyToAdd && (
                            <span className="tnum shrink-0 text-sm font-semibold text-ink">
                                {amount} шт
                            </span>
                        )}
                    </div>

                    <div className="flex flex-col sm:flex-row gap-3 w-full">
                        <div className="flex-1 bg-canvas rounded-lg border border-surface-hover overflow-hidden flex items-center">
                            {/* The foreman's output field: the one number on
                                this screen, and it had no name at all. */}
                            <input
                                type="tel"
                                inputMode="numeric"
                                aria-label="Кількість виробітку, шт."
                                value={amount}
                                onChange={(e) => setInputAmount(e.target.value)}
                                className="tnum w-full h-[64px] bg-transparent text-center text-3xl font-semibold text-ink outline-none placeholder:text-ink-muted"
                                placeholder="0"
                            />
                        </div>
                        <Button
                            size="lg"
                            variant="primary"
                            onClick={handleAdd}
                            disabled={addWorkLogMut.isPending || !readyToAdd}
                            isLoading={addWorkLogMut.isPending}
                            className="w-full sm:w-[200px] text-xl h-[64px] rounded-lg"
                        >
                            Додати
                        </Button>
                    </div>
                </div>
            </div>

            <HistoryList logs={aggregatedLogs} onOpen={setSelectedAggLog} />
        </div>
    );
}
