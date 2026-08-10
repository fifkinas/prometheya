import { useState, useMemo } from 'react';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';
import { useForemanStore } from '@/store/useForemanStore';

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
const ABSENCE_FILTERS = [
    { id: 'sick', label: 'Лікарняний', chip: 'border border-info text-info' },
    { id: 'vacation', label: 'Відпустка', chip: 'border border-success text-success' },
    { id: 'personal', label: 'За свій рах.', chip: 'border border-warning text-warning' },
    { id: 'truancy', label: 'Прогул', chip: 'border border-danger text-danger' },
];

const MACRO_CATS = [
    {
        key: 'MANAGEMENT',
        label: 'Керівництво',
        specs: ['director', 'super_admin', 'shift_supervisor', 'sub_admin', 'group_leader', 'hr'],
    },
    { key: 'SOLDERERS', label: 'Пайщики', specs: ['senior_solderer', 'solderer'] },
    { key: 'WELDERS', label: 'Сварщики', specs: ['senior_welder', 'welder'] },
    { key: 'WORKERS', label: 'Інші', specs: [] },
];

const getMacroCategory = (spec: string) => {
    for (const cat of MACRO_CATS) {
        if (cat.specs.includes(spec)) return cat.key;
    }
    return 'WORKERS';
};

// 🛡️ STRICT TYPING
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
        showAbsent,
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
                    <span className="text-ink-muted text-[11px] font-bold uppercase tracking-widest pl-1">
                        Статус
                    </span>
                    <div className="flex bg-canvas p-1.5 rounded-[16px] border border-line">
                        <button
                            aria-pressed={showPresent}
                            onClick={() => setShowPresent(!showPresent)}
                            className={`flex-1 py-3 rounded-[12px] text-[14px] font-semibold transition-all border-none cursor-pointer ${showPresent ? 'bg-success text-on-accent shadow-md' : 'bg-transparent text-ink-muted'}`}
                        >
                            Присутні
                        </button>
                        <button
                            aria-pressed={showAbsent}
                            onClick={() => setShowAbsent(!showAbsent)}
                            className={`flex-1 py-3 rounded-[12px] text-[14px] font-semibold transition-all border-none cursor-pointer ${showAbsent ? 'bg-danger-solid text-white shadow-md' : 'bg-transparent text-ink-muted'}`}
                        >
                            Відсутні
                        </button>
                    </div>
                </div>

                {/* Groups */}
                <div className="flex flex-col gap-2">
                    <span className="text-ink-muted text-[11px] font-bold uppercase tracking-widest pl-1">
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
                                    className={`shrink-0 flex items-center justify-between gap-2 px-4 py-2 rounded-full lg:rounded-[14px] font-semibold text-[13px] transition-all cursor-pointer border ${isActive ? 'bg-info/15 border-info/50 text-info' : 'bg-surface border-line text-ink-muted hover:text-ink'}`}
                                >
                                    <span>{cat.label}</span>
                                    {isActive && <span aria-hidden="true">✓</span>}
                                </button>
                            );
                        })}
                        <button
                            onClick={() => setShowAdvancedFilters(true)}
                            className="shrink-0 px-4 py-2 rounded-full lg:rounded-[14px] font-bold text-[12px] text-accent-text bg-accent/10 border border-accent/30 transition-colors cursor-pointer"
                        >
                            ⚙️ Всі фільтри
                        </button>
                    </div>
                </div>
            </div>

            {/* RIGHT COLUMN (LIST) */}
            <div className="flex-1 min-w-0 flex flex-col gap-4 w-full">
                {/* SEARCH */}
                <div className="sticky top-0 z-10 bg-canvas/90 backdrop-blur-md pt-1 pb-3 lg:py-0 lg:static">
                    <div className="relative">
                        <div className="absolute inset-y-0 left-4 flex items-center pointer-events-none">
                            <span aria-hidden="true" className="text-ink-muted text-[16px]">
                                🔍
                            </span>
                        </div>
                        <input
                            aria-label="Пошук працівника"
                            placeholder="Пошук працівника (напр. Іван)..."
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            className="w-full bg-surface border border-line focus:border-accent rounded-[16px] pl-11 pr-4 py-3.5 text-[15px] text-ink font-medium transition-colors shadow-sm"
                        />
                    </div>
                </div>

                {/* LIST */}
                <div className="flex flex-col gap-2.5 pb-12">
                    {filteredWorkers.length === 0 && (
                        <div className="text-center py-10 text-ink-subtle font-bold uppercase tracking-widest text-sm bg-surface rounded-[16px] border border-dashed border-line">
                            Співробітників не знайдено
                        </div>
                    )}

                    {filteredWorkers.map((w: WorkerInfo) => {
                        if (!w?.id) return null;
                        const att = attendance[w.id] || {
                            isPresent: true,
                            hours: 9,
                            minutes: 0,
                            absence_reason: null,
                        };
                        const specLabel = getWorkerSpec(w);

                        let statusText = att.isPresent ? 'ПРИСУТНІЙ' : 'ВІДСУТНІЙ';
                        let chipClasses = att.isPresent
                            ? 'bg-success text-on-accent'
                            : 'bg-transparent border border-danger text-danger';

                        if (!att.isPresent) {
                            const reasonData = ABSENCE_FILTERS.find(
                                (f) => f.id === (att.absence_reason || 'truancy'),
                            );
                            if (reasonData) {
                                statusText = reasonData.label.toUpperCase();
                                chipClasses = `bg-transparent ${reasonData.chip}`;
                            }
                        }

                        return (
                            <div
                                key={w.id}
                                className={`flex flex-col sm:flex-row items-start sm:items-center justify-between p-3.5 sm:px-4 rounded-[16px] transition-all duration-200 border shadow-sm ${att.isPresent ? 'bg-surface border-line' : 'bg-surface/40 border-danger/20'}`}
                            >
                                <div className="flex items-center gap-3 w-full sm:w-auto">
                                    <button
                                        aria-label={`Картка працівника: ${w.full_name}`}
                                        onClick={() => setInfoModalWorker(w)}
                                        className="w-8 h-8 rounded-full bg-surface-hover hover:bg-line text-ink-muted flex items-center justify-center shrink-0 border-none cursor-pointer transition-colors text-[13px]"
                                    >
                                        ℹ️
                                    </button>
                                    <div className="flex flex-col min-w-0">
                                        <span
                                            className={`text-[16px] font-semibold tracking-tight truncate ${att.isPresent ? 'text-ink' : 'text-ink-muted'}`}
                                        >
                                            {w.full_name}
                                        </span>
                                        <span className="text-[12px] font-medium text-ink-muted mt-0.5">
                                            {specLabel}
                                        </span>
                                    </div>
                                </div>

                                <div className="flex items-center justify-between sm:justify-end gap-3 w-full sm:w-auto shrink-0 mt-3 sm:mt-0 pl-11 sm:pl-0">
                                    {att.isPresent && (
                                        <div className="flex items-center justify-center bg-canvas rounded-[12px] px-2.5 h-[36px] border border-line focus-within:border-success transition-colors">
                                            <input
                                                aria-label={`Годин: ${w.full_name}`}
                                                type="text"
                                                inputMode="numeric"
                                                pattern="[0-9]*"
                                                value={att.hours}
                                                onChange={(e) =>
                                                    handleHoursChange(w.id, e.target.value)
                                                }
                                                onBlur={() => handleHoursBlur(w.id)}
                                                className="w-6 bg-transparent text-center text-[15px] font-semibold text-ink outline-none"
                                            />
                                            <span
                                                aria-hidden="true"
                                                className="text-ink-muted font-semibold text-[14px] mx-0.5"
                                            >
                                                :
                                            </span>
                                            <select
                                                aria-label={`Хвилин: ${w.full_name}`}
                                                value={att.minutes}
                                                onChange={(e) =>
                                                    handleMinutesChange(
                                                        w.id,
                                                        parseInt(e.target.value),
                                                    )
                                                }
                                                className="w-10 bg-transparent text-center text-[15px] font-semibold text-ink outline-none appearance-none cursor-pointer"
                                            >
                                                <option value={0}>00</option>
                                                <option value={15}>15</option>
                                                <option value={30}>30</option>
                                                <option value={45}>45</option>
                                            </select>
                                        </div>
                                    )}
                                    <button
                                        onClick={() => {
                                            if (att.isPresent && onRequireAbsenceReason)
                                                onRequireAbsenceReason(w);
                                            else toggleAttendance(w.id);
                                        }}
                                        className={`w-[110px] h-[36px] rounded-[12px] text-[12px] font-bold tracking-wider uppercase transition-transform active:scale-95 cursor-pointer ${chipClasses}`}
                                    >
                                        {statusText}
                                    </button>
                                </div>
                            </div>
                        );
                    })}
                </div>
            </div>
        </div>
    );
}
