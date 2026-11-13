import { useMemo, useState } from 'react';
import { ShieldAlert } from 'lucide-react';

import { Button, Card, CardHeader, EmptyState, Input, Select, useToast } from '@/components/ui';
import {
    useCurrentShiftQuery,
    useDefectOptionsQuery,
    useWorkersQuery,
} from '@/features/foreman/api/foremanQueries';
import { useAddWorkLogMutation } from '@/features/foreman/api/foremanMutations';
import { compareWorkers } from '@/lib/roles';
import { useAuthStore } from '@/store/useAuthStore';
import { useWorkLogRemoval } from '@/TabletApp/components/tabs/worklogs/useWorkLogRemoval';
import {
    TIME_PERIODS,
    timePeriodLabel,
    type TaskType,
    type TimePeriod,
    type WorkLogItem,
} from '@/types';

/** One output row of the chosen phase: the thing a defect is written against. */
interface OutputRow {
    key: string;
    workerId: number;
    workerName: string;
    batteryName: string;
    taskType: TaskType;
    good: number;
    defect: number;
}

/** Today's defect entries of one person, for the list. */
interface PersonDefects {
    workerId: number;
    total: number;
    entries: WorkLogItem[];
}

/**
 * «Зміна › Брак» («Р-27d» 3d-2; P-105b, the row «Зміна»): the shift's scrap,
 * read and written in one place.
 *
 * Until this pass the form lived inside «Виробіток»'s history modal — a
 * foreman found it only by opening an output row, and nothing on the tablet
 * said how much scrap the shift had so far. The write is the same one the
 * modal made (`addWorkLog` with `is_defect`, onto a worker × battery ×
 * process row of a phase), so the reports, the merge in `core/output.py` and
 * the export read it exactly as before.
 *
 * A defect needs an output row to stand on: the server takes the battery and
 * the process from the foreman, and a defect without output would be a scrap
 * figure nobody made. So the form picks among the phase's output rows, and
 * says where to go when there are none.
 *
 * The number stays in the field until the server says it is written
 * (invariant 29): a refusal keeps it, and the toast says the server's words.
 */
export default function DefectsTab({ onOpenOutput }: { onOpenOutput?: () => void }) {
    const toast = useToast();
    const { workerCode: foremanCode } = useAuthStore();

    const { data: workersList = [] } = useWorkersQuery(foremanCode || '');
    const { data: shiftData } = useCurrentShiftQuery(foremanCode || '');
    const { data: defectOptions } = useDefectOptionsQuery();

    const addWorkLogMut = useAddWorkLogMutation();
    const currentShiftId = shiftData?.status === 'success' ? shiftData.shift_id : null;
    const removal = useWorkLogRemoval(currentShiftId);

    const workLogs = useMemo(
        () => (shiftData?.status === 'success' ? shiftData.work_logs || [] : []),
        [shiftData],
    );
    const workerById = useMemo(
        () => new Map((Array.isArray(workersList) ? workersList : []).map((w) => [w.id, w])),
        [workersList],
    );
    /** «посада → прізвище → id» (invariant 28), by the roster's own rank. */
    const byPerson = useMemo(
        () => (a: number, b: number) => {
            const left = workerById.get(a);
            const right = workerById.get(b);
            return compareWorkers(
                { id: a, full_name: left?.full_name, spec_order: left?.spec_order },
                { id: b, full_name: right?.full_name, spec_order: right?.spec_order },
            );
        },
        [workerById],
    );
    const nameOf = (id: number) => workerById.get(id)?.full_name ?? 'Невідомо';

    const [activePeriod, setActivePeriod] = useState<TimePeriod>('MORNING');
    const [rowKey, setRowKey] = useState<string>('');
    const [amount, setAmount] = useState('');
    const [reason, setReason] = useState('');
    const [stage, setStage] = useState('');
    // Collapsed by default, as it was in the modal: the amount is the one
    // thing a foreman must supply (owner decision, 18.08.2026).
    const [showDetails, setShowDetails] = useState(false);

    const rows = useMemo(() => {
        const result = new Map<string, OutputRow>();
        for (const log of workLogs) {
            if ((log.time_period || 'MORNING') !== activePeriod) continue;
            const key = `${log.worker_id}_${log.battery_name}_${log.task_type}`;
            const row = result.get(key) ?? {
                key,
                workerId: log.worker_id,
                workerName: workerById.get(log.worker_id)?.full_name ?? 'Невідомо',
                batteryName: log.battery_name,
                taskType: log.task_type,
                good: 0,
                defect: 0,
            };
            if (log.is_defect) row.defect += log.amount;
            else row.good += log.amount;
            result.set(key, row);
        }
        return [...result.values()].sort(
            (a, b) =>
                byPerson(a.workerId, b.workerId) ||
                a.batteryName.localeCompare(b.batteryName, 'uk') ||
                a.taskType.localeCompare(b.taskType, 'uk'),
        );
    }, [workLogs, activePeriod, workerById, byPerson]);

    const people = useMemo(() => {
        const result = new Map<number, PersonDefects>();
        for (const log of workLogs) {
            if (!log.is_defect) continue;
            const person = result.get(log.worker_id) ?? {
                workerId: log.worker_id,
                total: 0,
                entries: [],
            };
            person.total += log.amount;
            person.entries.push(log);
            result.set(log.worker_id, person);
        }
        return [...result.values()].sort((a, b) => byPerson(a.workerId, b.workerId));
    }, [workLogs, byPerson]);
    const dayTotal = people.reduce((sum, person) => sum + person.total, 0);

    // Looked up on every render: a phase switch or a refetch can take the row
    // away, and the button must go off rather than write against nothing.
    const picked = rows.find((row) => row.key === rowKey) ?? null;
    const entered = Number(amount);
    const ready = Boolean(picked && currentShiftId && amount && entered > 0);
    const phaseWord = timePeriodLabel(activePeriod);
    const readBack = !picked
        ? 'Оберіть рядок виробітку, щоб записати брак.'
        : !amount || entered <= 0
          ? 'Вкажіть кількість браку.'
          : `Записуємо брак: ${picked.workerName} · ${picked.batteryName} · ${picked.taskType} · ${phaseWord}`;

    const NOT_SPECIFIED = { value: '', label: 'Не вказано' };
    const reasonOptions = [
        NOT_SPECIFIED,
        ...(defectOptions?.reasons ?? []).map((r) => ({ value: r.code, label: r.code })),
    ];
    const stageOptions = [
        NOT_SPECIFIED,
        ...(defectOptions?.stages ?? []).map((s) => ({ value: s, label: s })),
    ];
    const hasDetails = (defectOptions?.reasons.length ?? 0) > 0;

    const handleAdd = () => {
        if (!picked || !currentShiftId || !Number.isFinite(entered) || entered <= 0) return;
        addWorkLogMut.mutate(
            {
                shiftId: currentShiftId,
                workerId: picked.workerId,
                orderId: null,
                batteryName: picked.batteryName,
                taskType: picked.taskType,
                amount: entered,
                timePeriod: activePeriod,
                isDefect: true,
                // Both optional by owner decision — an empty string means the
                // foreman did not say, and travels as null.
                defectReason: reason || null,
                defectStage: stage || null,
            },
            {
                // Emptied here and nowhere else (invariant 29). The row stays
                // picked: a second defect on the same bench is the usual next tap.
                onSuccess: () => {
                    setAmount('');
                    setReason('');
                    setStage('');
                    setShowDetails(false);
                    toast.success(`Брак зафіксовано: ${entered} шт`);
                },
                onError: (error: Error) =>
                    toast.error(error.message || 'Не вдалося зберегти брак', 6000),
            },
        );
    };

    return (
        <div className="flex w-full flex-col gap-5 pb-12">
            {/* The phase is a filter of the one form, not a tab: the object on
                screen stays the same (R1). */}
            <div
                role="group"
                aria-label="Частина дня"
                className="grid grid-cols-3 gap-2 rounded-lg border border-surface-hover bg-surface p-1.5"
            >
                {TIME_PERIODS.map((p) => (
                    <Button
                        key={p.id}
                        variant={activePeriod === p.id ? 'primary' : 'ghost'}
                        aria-pressed={activePeriod === p.id}
                        onClick={() => setActivePeriod(p.id)}
                        size="md"
                    >
                        {p.label}
                    </Button>
                ))}
            </div>

            <Card padding="lg">
                <CardHeader
                    title={
                        <span className="flex items-center gap-2">
                            <ShieldAlert size={16} aria-hidden="true" />
                            Зафіксувати брак
                        </span>
                    }
                    subtitle={`Брак записується до рядка виробітку: людина, батарея і процес. Частина дня: ${phaseWord}.`}
                />

                {rows.length === 0 ? (
                    <EmptyState
                        title="У цій частині дня виробітку ще немає"
                        description="Брак записується до рядка виробітку. Запишіть виробіток — і рядок з’явиться тут."
                        action={
                            onOpenOutput ? (
                                <Button variant="secondary" onClick={onOpenOutput}>
                                    Відкрити «Виробіток»
                                </Button>
                            ) : undefined
                        }
                    />
                ) : (
                    <div className="flex flex-col gap-5">
                        <div
                            role="group"
                            aria-label="Рядок виробітку"
                            className="flex flex-col gap-2"
                        >
                            {rows.map((row) => {
                                const on = row.key === rowKey;
                                return (
                                    <button
                                        key={row.key}
                                        type="button"
                                        aria-pressed={on}
                                        onClick={() => setRowKey(row.key)}
                                        className={`flex w-full min-w-0 cursor-pointer items-center justify-between gap-3 rounded-lg border p-4 text-left transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${
                                            on
                                                ? 'border-accent bg-accent/10'
                                                : 'border-surface-hover bg-canvas hover:border-accent'
                                        }`}
                                    >
                                        <span className="flex min-w-0 flex-col gap-1">
                                            {/* A name wraps, never cut: half
                                                the shop shares a surname. */}
                                            <span className="text-base font-semibold break-words text-ink">
                                                {row.workerName}
                                            </span>
                                            <span className="text-xs font-semibold break-words text-ink-muted">
                                                <span className="text-accent-text">
                                                    {row.batteryName}
                                                </span>{' '}
                                                • {row.taskType}
                                            </span>
                                        </span>
                                        <span className="flex shrink-0 items-center gap-2">
                                            {row.defect > 0 && (
                                                <span className="tnum rounded-md bg-danger/15 px-3 py-2 text-sm font-semibold text-danger">
                                                    −{row.defect} брак
                                                </span>
                                            )}
                                            <span className="tnum rounded-md bg-success/15 px-3 py-2 text-sm font-semibold text-success">
                                                {row.good} шт
                                            </span>
                                        </span>
                                    </button>
                                );
                            })}
                        </div>

                        <span aria-live="polite" className="text-sm font-semibold text-ink-muted">
                            {readBack}
                        </span>

                        <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
                            <Input
                                type="tel"
                                inputMode="numeric"
                                aria-label="Кількість браку, шт."
                                placeholder="Кількість…"
                                value={amount}
                                onChange={(e) => setAmount(e.target.value.replace(/\D/g, ''))}
                                className="tnum text-center text-lg font-semibold"
                            />
                            <Button
                                variant="danger"
                                size="lg"
                                onClick={handleAdd}
                                disabled={addWorkLogMut.isPending || !ready}
                                isLoading={addWorkLogMut.isPending}
                                className="w-full sm:w-[200px]"
                            >
                                Додати брак
                            </Button>
                        </div>

                        {hasDetails && (
                            <div>
                                <button
                                    type="button"
                                    aria-expanded={showDetails}
                                    onClick={() => setShowDetails((open) => !open)}
                                    className="text-sm font-semibold text-ink-subtle underline-offset-4 hover:underline"
                                >
                                    {showDetails ? '▴' : '▾'} Деталі (необов&apos;язково)
                                </button>
                                {showDetails && (
                                    <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                                        <Select
                                            label="Причина"
                                            selectSize="sm"
                                            options={reasonOptions}
                                            value={reason}
                                            onChange={(e) => setReason(e.target.value)}
                                        />
                                        <Select
                                            label="Де виявлено"
                                            selectSize="sm"
                                            options={stageOptions}
                                            value={stage}
                                            onChange={(e) => setStage(e.target.value)}
                                        />
                                    </div>
                                )}
                            </div>
                        )}
                    </div>
                )}
            </Card>

            <Card padding="lg">
                <CardHeader
                    title="Брак сьогодні"
                    subtitle="Усі частини дня. Видалений запис можна повернути одразу після видалення."
                    action={
                        dayTotal > 0 ? (
                            <span className="tnum text-sm font-semibold text-danger">
                                {dayTotal} шт
                            </span>
                        ) : undefined
                    }
                />
                {people.length === 0 ? (
                    <p className="text-sm text-ink-muted">Сьогодні брак не записано.</p>
                ) : (
                    <ul className="flex flex-col">
                        {people.map((person) => (
                            <li
                                key={person.workerId}
                                className="flex flex-col gap-2 border-t border-line py-3 first:border-t-0"
                            >
                                <div className="flex items-baseline justify-between gap-3">
                                    <span className="min-w-0 text-base font-semibold break-words text-ink">
                                        {nameOf(person.workerId)}
                                    </span>
                                    <span className="tnum shrink-0 text-sm font-semibold text-danger">
                                        {person.total} шт
                                    </span>
                                </div>
                                <ul className="flex flex-col gap-2">
                                    {person.entries.map((entry, index) => (
                                        <li
                                            key={entry.id ?? `${person.workerId}-${index}`}
                                            className="flex flex-col gap-2 rounded-md bg-canvas px-3 py-2 sm:flex-row sm:items-center sm:justify-between"
                                        >
                                            <span className="flex min-w-0 flex-col gap-0.5">
                                                <span className="text-sm break-words text-ink">
                                                    <span className="tnum font-semibold text-danger">
                                                        −{entry.amount} шт
                                                    </span>{' '}
                                                    · {entry.battery_name} · {entry.task_type} ·{' '}
                                                    {timePeriodLabel(entry.time_period)}
                                                </span>
                                                {(entry.defect_reason || entry.defect_stage) && (
                                                    <span className="text-xs break-words text-ink-subtle">
                                                        {[entry.defect_reason, entry.defect_stage]
                                                            .filter(Boolean)
                                                            .join(' · ')}
                                                    </span>
                                                )}
                                            </span>
                                            <Button
                                                variant="outline"
                                                size="md"
                                                disabled={
                                                    removal.isPending || entry.id === undefined
                                                }
                                                aria-label={`Видалити брак: ${nameOf(person.workerId)}, ${entry.amount} шт`}
                                                onClick={() =>
                                                    entry.id !== undefined &&
                                                    removal.remove(entry.id, entry)
                                                }
                                            >
                                                Видалити
                                            </Button>
                                        </li>
                                    ))}
                                </ul>
                            </li>
                        ))}
                    </ul>
                )}
            </Card>
        </div>
    );
}
