import { useState, useMemo } from 'react';
import { Info, Search, SlidersHorizontal } from 'lucide-react';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/lib/roles';
import { useForemanStore } from '@/store/useForemanStore';
import { Button, Input, Select, Switch, Tabs } from '@/components/ui';

import AdvancedFiltersModal from '@/TabletApp/components/modals/AdvancedFiltersModal';
import WorkerInfoModal from '@/TabletApp/components/modals/WorkerInfoModal';

/**
 * Absence reasons and the chip each one paints.
 *
 * `chip` holds a COMPLETE class string, never an interpolated one. The old
 * code built the border from the text colour at render time —
 * `border-[${color.replace('text-','')}]` — which produced the invalid
 * `border-[[#60a5fa]]`, so the chips had no border at all. Tailwind also scans
 * source text at build time and never sees a class assembled at runtime, so
 * even a correct expression would have emitted nothing.
 */
const ABSENCE_CHIPS = [
    { id: 'sick', label: 'Лікарняний', chip: 'bg-info/15 text-info' },
    { id: 'vacation', label: 'Відпустка', chip: 'bg-success/15 text-success' },
    { id: 'personal', label: 'Відгул', chip: 'bg-accent/10 text-accent-text' },
    { id: 'truancy', label: 'Прогул', chip: 'bg-danger/15 text-danger' },
];

const PRESENCE_TABS = [
    { id: 'present', label: 'Присутні' },
    { id: 'absent', label: 'Відсутні' },
];

const MINUTE_OPTIONS = [
    { value: 0, label: '00' },
    { value: 15, label: '15' },
    { value: 30, label: '30' },
    { value: 45, label: '45' },
];

const MACRO_CATS = [
    {
        key: 'MANAGEMENT',
        label: 'Керівництво',
        specs: ['director', 'super_admin', 'shift_supervisor', 'sub_admin', 'group_leader', 'hr'],
    },
    { key: 'SOLDERERS', label: 'Паяльщики', specs: ['senior_solderer', 'solderer'] },
    { key: 'WELDERS', label: 'Зварники', specs: ['senior_welder', 'welder'] },
    { key: 'WORKERS', label: 'Інші', specs: [] },
];

const getMacroCategory = (spec: string) => {
    for (const cat of MACRO_CATS) {
        if (cat.specs.includes(spec)) return cat.key;
    }
    return 'WORKERS';
};

const chipBase =
    'shrink-0 cursor-pointer rounded-full border px-3 py-1.5 text-sm font-semibold transition-colors duration-100';
const chipSelected = 'border-accent/30 bg-accent/10 text-accent-text';
const chipIdle = 'border-line text-ink-muted hover:text-ink';

export interface AttendanceRecord {
    isPresent: boolean;
    hours: number | string; // A string is needed for when the user clears the input (an empty field)
    minutes: number;
    absence_reason: string | null;
}

interface AttendanceTabProps {
    attendance: Record<number, AttendanceRecord>;
    filteredWorkers: WorkerInfo[];
    availableSpecs: string[];
    toggleAttendance: (workerId: number) => void;
    handleHoursChange: (workerId: number, value: string) => void;
    handleHoursBlur: (workerId: number) => void;
    handleMinutesChange: (workerId: number, value: number) => void;
    deleteWorker: (workerId: number, confirmed?: boolean) => void;
    onRequireAbsenceReason?: (worker: WorkerInfo) => void;
}

export default function AttendanceTab({
    attendance,
    filteredWorkers,
    availableSpecs,
    toggleAttendance,
    handleHoursChange,
    handleHoursBlur,
    handleMinutesChange,
    deleteWorker,
    onRequireAbsenceReason,
}: AttendanceTabProps) {
    const {
        showPresent,
        setShowPresent,
        setShowAbsent,
        activeFilters,
        toggleFilter,
        setFiltersBatch,
        searchQuery,
        setSearchQuery,
        infoModalWorker,
        setInfoModalWorker,
    } = useForemanStore();
    const [showAdvancedFilters, setShowAdvancedFilters] = useState(false);

    const categorySpecs = useMemo(() => {
        const cats: Record<string, string[]> = {
            MANAGEMENT: [],
            SOLDERERS: [],
            WELDERS: [],
            WORKERS: [],
        };
        availableSpecs.forEach((spec: string) => {
            cats[getMacroCategory(spec)]?.push(spec);
        });
        return cats;
    }, [availableSpecs]);

    const isCategoryActive = (catKey: string) => {
        const specs = categorySpecs[catKey];
        if (!specs || specs.length === 0) return false;
        return specs.some((s) => activeFilters[s]);
    };

    const toggleCategory = (catKey: string) => {
        const specs = categorySpecs[catKey];
        if (!specs || specs.length === 0) return;
        const currentlyActive = isCategoryActive(catKey);
        const updates: Record<string, boolean> = {};
        specs.forEach((s) => {
            updates[s] = !currentlyActive;
        });
        setFiltersBatch(updates);
    };

    return (
        <div className="w-full flex flex-col lg:flex-row gap-6 items-start animate-fade-in">
            <AdvancedFiltersModal
                isOpen={showAdvancedFilters}
                onClose={() => setShowAdvancedFilters(false)}
                availableSpecs={availableSpecs}
                activeFilters={activeFilters}
                toggleFilter={toggleFilter}
            />
            <WorkerInfoModal
                worker={infoModalWorker}
                onClose={() => setInfoModalWorker(null)}
                onDelete={(id) => {
                    deleteWorker(id, true);
                    setInfoModalWorker(null);
                }}
            />

            {/* LEFT COLUMN (FILTERS) */}
            <div className="w-full lg:w-[240px] shrink-0 flex flex-col gap-5 lg:sticky lg:top-6">
                {/* Status */}
                <div className="flex flex-col gap-2">
                    <span className="overline pl-1">
                        Статус
                    </span>
                    <Tabs
                        tabs={PRESENCE_TABS}
                        active={showPresent ? 'present' : 'absent'}
                        onChange={(id) => {
                            setShowPresent(id === 'present');
                            setShowAbsent(id === 'absent');
                        }}
                    />
                </div>

                {/* Groups */}
                <div className="flex flex-col gap-2">
                    <span className="overline pl-1">
                        Групи посад
                    </span>
                    <div className="flex flex-row lg:flex-col gap-2 overflow-x-auto pb-1">
                        {MACRO_CATS.map((cat) => {
                            const isActive = isCategoryActive(cat.key);
                            return (
                                <button
                                    key={cat.key}
                                    aria-pressed={isActive}
                                    onClick={() => toggleCategory(cat.key)}
                                    className={`${chipBase} ${isActive ? chipSelected : chipIdle}`}
                                >
                                    {cat.label}
                                </button>
                            );
                        })}
                        <button
                            onClick={() => setShowAdvancedFilters(true)}
                            className={`${chipBase} ${chipIdle} inline-flex items-center gap-1.5`}
                        >
                            <SlidersHorizontal size={14} aria-hidden="true" />
                            Всі фільтри
                        </button>
                    </div>
                </div>
            </div>

            {/* RIGHT COLUMN (LIST) */}
            <div className="flex-1 min-w-0 flex flex-col gap-4 w-full">
                {/* SEARCH */}
                <div className="sticky top-0 z-10 bg-canvas/90 backdrop-blur-md pt-1 pb-3 lg:py-0 lg:static">
                    <div className="relative">
                        <div className="pointer-events-none absolute inset-y-0 left-4 flex items-center">
                            <Search size={16} aria-hidden="true" className="text-ink-muted" />
                        </div>
                        <Input
                            aria-label="Пошук працівника"
                            placeholder="Пошук працівника (напр. Іван)..."
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            className="pl-11"
                        />
                    </div>
                </div>

                {/* LIST */}
                <div className="flex flex-col gap-2.5 pb-12">
                    {filteredWorkers.length === 0 && (
                        <div className="text-center py-10 text-ink-subtle font-semibold text-sm bg-surface rounded-md border border-dashed border-line">
                            Співробітників не знайдено
                        </div>
                    )}

                    {filteredWorkers.map((w: WorkerInfo) => {
                        if (!w?.id) return null;
                        // Management gets no auto-created attendance row: a
                        // missing record means "nobody marked this person yet",
                        // not "present 9h". The row must say so — the first
                        // switch tap creates the record as present.
                        const record = attendance[w.id];
                        const isUnmarked = !record;
                        const att = record || {
                            isPresent: true,
                            hours: 9,
                            minutes: 0,
                            absence_reason: null,
                        };
                        const specLabel = getWorkerSpec(w);
                        const reason = ABSENCE_CHIPS.find(
                            (f) => f.id === (att.absence_reason || 'truancy'),
                        );

                        return (
                            <div
                                key={w.id}
                                className="flex min-h-[56px] items-center gap-3 rounded-md border border-line bg-surface px-3"
                            >
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Картка працівника: ${w.full_name}`}
                                    onClick={() => setInfoModalWorker(w)}
                                >
                                    <Info size={16} aria-hidden="true" />
                                </Button>

                                <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-0.5 py-2">
                                    <span className="truncate text-base font-semibold text-ink">
                                        {w.full_name}
                                    </span>
                                    <span className="rounded-full bg-surface-raised px-2 py-0.5 text-xs text-ink-muted">
                                        {specLabel}
                                    </span>
                                </div>

                                {isUnmarked ? (
                                    <span className="shrink-0 rounded-full bg-surface-raised px-2 py-0.5 text-xs font-semibold text-ink-subtle">
                                        Не відмічено
                                    </span>
                                ) : att.isPresent ? (
                                    <div className="flex shrink-0 items-center gap-1">
                                        <div className="w-16">
                                            <Input
                                                inputSize="sm"
                                                aria-label={`Годин: ${w.full_name}`}
                                                type="text"
                                                inputMode="numeric"
                                                pattern="[0-9]*"
                                                value={att.hours}
                                                onChange={(e) =>
                                                    handleHoursChange(w.id, e.target.value)
                                                }
                                                onBlur={() => handleHoursBlur(w.id)}
                                                className="tnum px-2 text-center"
                                            />
                                        </div>
                                        <span
                                            aria-hidden="true"
                                            className="text-sm font-semibold text-ink-muted"
                                        >
                                            :
                                        </span>
                                        <div className="w-[4.75rem]">
                                            <Select
                                                selectSize="sm"
                                                aria-label={`Хвилин: ${w.full_name}`}
                                                value={att.minutes}
                                                onChange={(e) =>
                                                    handleMinutesChange(
                                                        w.id,
                                                        parseInt(e.target.value),
                                                    )
                                                }
                                                options={MINUTE_OPTIONS}
                                                className="tnum pl-2 pr-7 text-center"
                                            />
                                        </div>
                                    </div>
                                ) : (
                                    <span
                                        className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold ${reason?.chip ?? 'bg-danger/15 text-danger'}`}
                                    >
                                        {reason?.label ?? 'Відсутній'}
                                    </span>
                                )}

                                <Switch
                                    className="shrink-0"
                                    label={
                                        <span className="sr-only">{`Присутність: ${w.full_name}`}</span>
                                    }
                                    checked={isUnmarked ? false : att.isPresent}
                                    onChange={() => {
                                        // Unmarked: first tap records presence — the
                                        // fallback `att` above is only a display
                                        // default, not a mark to flip into absence.
                                        if (isUnmarked) toggleAttendance(w.id);
                                        else if (att.isPresent && onRequireAbsenceReason)
                                            onRequireAbsenceReason(w);
                                        else toggleAttendance(w.id);
                                    }}
                                />
                            </div>
                        );
                    })}
                </div>
            </div>
        </div>
    );
}
