import { useState, useMemo } from 'react';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';
import { useForemanStore } from '@/store/useForemanStore';

import AdvancedFiltersModal from '@/TabletApp/components/modals/AdvancedFiltersModal';
import WorkerInfoModal from '@/TabletApp/components/modals/WorkerInfoModal';

const ABSENCE_FILTERS = [
    { id: 'sick', label: 'Лікарняний', color: 'text-[#60a5fa]', bg: 'bg-[#60a5fa]/15' },
    { id: 'vacation', label: 'Відпустка', color: 'text-[#34c759]', bg: 'bg-[#34c759]/15' },
    { id: 'personal', label: 'За свій рах.', color: 'text-[#eab308]', bg: 'bg-[#eab308]/15' },
    { id: 'truancy', label: 'Прогул', color: 'text-[#ff3b30]', bg: 'bg-[#ff3b30]/15' }
];

const MACRO_CATS = [
    { key: 'MANAGEMENT', label: 'Керівництво', specs: ['director', 'super_admin', 'shift_supervisor', 'sub_admin', 'group_leader', 'hr'] },
    { key: 'SOLDERERS', label: 'Пайщики', specs: ['senior_solderer', 'solderer'] },
    { key: 'WELDERS', label: 'Сварщики', specs: ['senior_welder', 'welder'] },
    { key: 'WORKERS', label: 'Інші', specs: [] }
];

const getMacroCategory = (spec: string) => {
    for (const cat of MACRO_CATS) {
        if (cat.specs.includes(spec)) return cat.key;
    }
    return 'WORKERS';
};

// 🛡️ СТРОГАЯ ТИПИЗАЦИЯ
export interface AttendanceRecord {
    isPresent: boolean;
    hours: number | string; // Строка нужна, когда пользователь стирает инпут (пустое поле)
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
                                          onRequireAbsenceReason
                                      }: AttendanceTabProps) {
    const { showPresent, setShowPresent, showAbsent, setShowAbsent, activeFilters, toggleFilter, setFiltersBatch, searchQuery, setSearchQuery, infoModalWorker, setInfoModalWorker } = useForemanStore();
    const [showAdvancedFilters, setShowAdvancedFilters] = useState(false);

    const categorySpecs = useMemo(() => {
        const cats: Record<string, string[]> = { MANAGEMENT: [], SOLDERERS: [], WELDERS: [], WORKERS: [] };
        availableSpecs.forEach((spec: string) => {
            cats[getMacroCategory(spec)].push(spec);
        });
        return cats;
    }, [availableSpecs]);

    const isCategoryActive = (catKey: string) => {
        const specs = categorySpecs[catKey];
        if (!specs || specs.length === 0) return false;
        return specs.some(s => activeFilters[s] !== false);
    };

    const toggleCategory = (catKey: string) => {
        const specs = categorySpecs[catKey];
        if (!specs || specs.length === 0) return;
        const currentlyActive = isCategoryActive(catKey);
        const updates: Record<string, boolean> = {};
        specs.forEach(s => { updates[s] = !currentlyActive; });
        setFiltersBatch(updates);
    };

    return (
        <div className="w-full flex flex-col lg:flex-row gap-6 items-start animate-fade-in">
            <AdvancedFiltersModal isOpen={showAdvancedFilters} onClose={() => setShowAdvancedFilters(false)} availableSpecs={availableSpecs} activeFilters={activeFilters} toggleFilter={toggleFilter} />
            <WorkerInfoModal worker={infoModalWorker} onClose={() => setInfoModalWorker(null)} onDelete={(id) => { deleteWorker(id, true); setInfoModalWorker(null); }} />

            {/* ЛІВА КОЛОНКА (ФІЛЬТРИ) */}
            <div className="w-full lg:w-[240px] shrink-0 flex flex-col gap-5 lg:sticky lg:top-6">
                {/* Статус */}
                <div className="flex flex-col gap-2">
                    <span className="text-[#8e8e93] text-[11px] font-bold uppercase tracking-widest pl-1">Статус</span>
                    <div className="flex bg-black/50 p-1.5 rounded-[16px] border border-white/5">
                        <button onClick={() => setShowPresent(!showPresent)} className={`flex-1 py-3 rounded-[12px] text-[14px] font-semibold transition-all border-none cursor-pointer ${showPresent ? 'bg-[#34c759] text-black shadow-md' : 'bg-transparent text-[#8e8e93]'}`}>
                            Присутні
                        </button>
                        <button onClick={() => setShowAbsent(!showAbsent)} className={`flex-1 py-3 rounded-[12px] text-[14px] font-semibold transition-all border-none cursor-pointer ${showAbsent ? 'bg-[#ff3b30] text-white shadow-md' : 'bg-transparent text-[#8e8e93]'}`}>
                            Відсутні
                        </button>
                    </div>
                </div>

                {/* Групи */}
                <div className="flex flex-col gap-2">
                    <span className="text-[#8e8e93] text-[11px] font-bold uppercase tracking-widest pl-1">Групи посад</span>
                    <div className="flex flex-row lg:flex-col gap-2 overflow-x-auto scrollbar-hide pb-1">
                        {MACRO_CATS.map(cat => {
                            const isActive = isCategoryActive(cat.key);
                            return (
                                <button key={cat.key} onClick={() => toggleCategory(cat.key)} className={`shrink-0 flex items-center justify-between gap-2 px-4 py-2 rounded-full lg:rounded-[14px] font-semibold text-[13px] transition-all cursor-pointer border ${isActive ? 'bg-[#0a84ff]/15 border-[#0a84ff]/50 text-[#0a84ff]' : 'bg-[#1c1c1e] border-white/5 text-[#8e8e93] hover:text-white'}`}>
                                    <span>{cat.label}</span>
                                    {isActive && <span>✓</span>}
                                </button>
                            );
                        })}
                        <button onClick={() => setShowAdvancedFilters(true)} className="shrink-0 px-4 py-2 rounded-full lg:rounded-[14px] font-bold text-[12px] text-[#bf5af2] bg-[#bf5af2]/10 border border-[#bf5af2]/30 transition-colors cursor-pointer">
                            ⚙️ Всі фільтри
                        </button>
                    </div>
                </div>
            </div>

            {/* ПРАВА КОЛОНКА (СПИСОК) */}
            <div className="flex-1 min-w-0 flex flex-col gap-4 w-full">
                {/* ПОШУК */}
                <div className="sticky top-0 z-10 bg-black/90 backdrop-blur-md pt-1 pb-3 lg:py-0 lg:static">
                    <div className="relative">
                        <div className="absolute inset-y-0 left-4 flex items-center pointer-events-none">
                            <span className="text-[#8e8e93] text-[16px]">🔍</span>
                        </div>
                        <input
                            placeholder="Пошук працівника (напр. Іван)..."
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            className="w-full bg-[#1c1c1e] border border-white/5 focus:border-[#0a84ff] rounded-[16px] pl-11 pr-4 py-3.5 text-[15px] text-white font-medium outline-none transition-colors shadow-sm"
                        />
                    </div>
                </div>

                {/* СПИСОК */}
                <div className="flex flex-col gap-2.5 pb-12">
                    {filteredWorkers.length === 0 && (
                        <div className="text-center py-10 text-[#71717a] font-bold uppercase tracking-widest text-sm bg-[#1c1c1e] rounded-[16px] border border-dashed border-white/10">
                            Співробітників не знайдено
                        </div>
                    )}

                    {filteredWorkers.map((w: WorkerInfo) => {
                        if (!w || !w.id) return null;
                        const att = attendance[w.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
                        const specLabel = getWorkerSpec(w);

                        let statusText = att.isPresent ? 'ПРИСУТНІЙ' : 'ВІДСУТНІЙ';
                        let customClasses = att.isPresent ? 'bg-[#34c759] text-black' : 'bg-transparent border border-[#ff3b30] text-[#ff3b30]';

                        if (!att.isPresent) {
                            const reasonData = ABSENCE_FILTERS.find(f => f.id === (att.absence_reason || 'truancy'));
                            if (reasonData) {
                                statusText = reasonData.label.toUpperCase();
                                customClasses = `bg-transparent border border-[${reasonData.color.replace('text-', '')}] ${reasonData.color}`;
                            }
                        }

                        return (
                            <div key={w.id} className={`flex flex-col sm:flex-row items-start sm:items-center justify-between p-3.5 sm:px-4 rounded-[16px] transition-all duration-200 border shadow-sm ${att.isPresent ? 'bg-[#1c1c1e] border-white/5' : 'bg-[#1c1c1e]/40 border-[#ff3b30]/20'}`}>
                                <div className="flex items-center gap-3 w-full sm:w-auto">
                                    <button onClick={() => setInfoModalWorker(w)} className="w-8 h-8 rounded-full bg-white/5 hover:bg-white/10 text-[#a1a1aa] flex items-center justify-center shrink-0 border-none cursor-pointer transition-colors text-[13px]">
                                        ℹ️
                                    </button>
                                    <div className="flex flex-col min-w-0">
                                        <span className={`text-[16px] font-semibold tracking-tight truncate ${att.isPresent ? 'text-white/90' : 'text-[#8e8e93]'}`}>
                                            {w.full_name}
                                        </span>
                                        <span className="text-[12px] font-medium text-[#8e8e93] mt-0.5">
                                            {specLabel}
                                        </span>
                                    </div>
                                </div>

                                <div className="flex items-center justify-between sm:justify-end gap-3 w-full sm:w-auto shrink-0 mt-3 sm:mt-0 pl-11 sm:pl-0">
                                    {att.isPresent && (
                                        <div className="flex items-center justify-center bg-black/40 rounded-[12px] px-2.5 h-[36px] border border-white/5 focus-within:border-[#34c759] transition-colors">
                                            <input type="text" inputMode="numeric" pattern="[0-9]*" value={att.hours} onChange={(e) => handleHoursChange(w.id, e.target.value)} onBlur={() => handleHoursBlur(w.id)} className="w-6 bg-transparent text-center text-[15px] font-semibold text-white outline-none" />
                                            <span className="text-[#8e8e93] font-semibold text-[14px] mx-0.5">:</span>
                                            <select value={att.minutes} onChange={(e) => handleMinutesChange(w.id, parseInt(e.target.value))} className="w-10 bg-transparent text-center text-[15px] font-semibold text-white outline-none appearance-none cursor-pointer">
                                                <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option>
                                            </select>
                                        </div>
                                    )}
                                    <button
                                        onClick={() => {
                                            if (att.isPresent && onRequireAbsenceReason) onRequireAbsenceReason(w);
                                            else toggleAttendance(w.id);
                                        }}
                                        className={`w-[110px] h-[36px] rounded-[12px] text-[12px] font-bold tracking-wider uppercase transition-transform active:scale-95 border-none cursor-pointer ${customClasses}`}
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