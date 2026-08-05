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
    { key: 'WORKERS', label: 'Інші', specs: [] } // Fallback
];

const getMacroCategory = (spec: string) => {
    for (const cat of MACRO_CATS) {
        if (cat.specs.includes(spec)) return cat.key;
    }
    return 'WORKERS';
};

export default function AttendanceTab({ attendance, filteredWorkers, availableSpecs, toggleAttendance, handleHoursChange, handleHoursBlur, handleMinutesChange, deleteWorker, onRequireAbsenceReason }: any) {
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
        <div className="w-full flex flex-col lg:flex-row gap-8 items-start animate-fade-in">

            <AdvancedFiltersModal isOpen={showAdvancedFilters} onClose={() => setShowAdvancedFilters(false)} availableSpecs={availableSpecs} activeFilters={activeFilters} toggleFilter={toggleFilter} />
            <WorkerInfoModal worker={infoModalWorker} onClose={() => setInfoModalWorker(null)} onDelete={(id) => { deleteWorker(id, true); setInfoModalWorker(null); }} />

            {/* ЛІВА КОЛОНКА (ФІЛЬТРИ) */}
            <div className="w-full lg:w-[300px] shrink-0 flex flex-col gap-5 lg:sticky lg:top-6">

                <div className="bg-[#1c1c1e] p-6 rounded-[32px] border border-white/5 shadow-xl">
                    <h3 className="text-[#8e8e93] text-[12px] font-black uppercase tracking-widest mb-4">Статус</h3>
                    <div className="flex gap-3">
                        <button onClick={() => setShowPresent(!showPresent)} className={`flex-1 py-4 rounded-[20px] font-bold text-[14px] transition-all border ${showPresent ? 'bg-[#34c759] border-[#34c759] text-black shadow-lg' : 'bg-transparent border-white/10 text-[#8e8e93]'}`}>
                            Присутні
                        </button>
                        <button onClick={() => setShowAbsent(!showAbsent)} className={`flex-1 py-4 rounded-[20px] font-bold text-[14px] transition-all border ${showAbsent ? 'bg-[#ff3b30] border-[#ff3b30] text-white shadow-lg' : 'bg-transparent border-white/10 text-[#8e8e93]'}`}>
                            Відсутні
                        </button>
                    </div>
                </div>

                <div className="bg-[#1c1c1e] p-6 rounded-[32px] border border-white/5 shadow-xl">
                    <h3 className="text-[#8e8e93] text-[12px] font-black uppercase tracking-widest mb-4">Групи посад</h3>
                    <div className="flex flex-row lg:flex-col gap-3 overflow-x-auto scrollbar-hide pb-2 lg:pb-0">
                        {MACRO_CATS.map(cat => {
                            const isActive = isCategoryActive(cat.key);
                            return (
                                <button key={cat.key} onClick={() => toggleCategory(cat.key)} className={`shrink-0 lg:w-full flex justify-between items-center px-5 py-4 rounded-[20px] border font-bold text-[15px] transition-all ${isActive ? 'bg-[#0a84ff]/10 border-[#0a84ff] text-[#0a84ff]' : 'bg-transparent border-white/10 text-[#8e8e93] hover:border-white/30 hover:text-white'}`}>
                                    <span>{cat.label}</span>
                                    {isActive && <span className="text-[#0a84ff]">✓</span>}
                                </button>
                            );
                        })}
                        <button onClick={() => setShowAdvancedFilters(true)} className="mt-2 w-full py-4 rounded-[20px] text-[#bf5af2] bg-[#bf5af2]/10 hover:bg-[#bf5af2]/20 font-black text-[14px] uppercase tracking-wider transition-colors border border-transparent">
                            ⚙️ Всі фільтри
                        </button>
                    </div>
                </div>
            </div>

            {/* ПРАВА КОЛОНКА (СПИСОК) */}
            <div className="flex-1 min-w-0 flex flex-col gap-6 w-full">

                <div className="sticky top-0 z-10 bg-black pt-2 pb-4 lg:py-0 lg:static">
                    <div className="relative">
                        <div className="absolute inset-y-0 left-0 pl-5 flex items-center pointer-events-none">
                            <span className="text-[#8e8e93] text-xl">🔍</span>
                        </div>
                        <input
                            placeholder="Пошук працівника..."
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            className="w-full bg-[#1c1c1e] border border-white/5 focus:border-[#0a84ff] rounded-[24px] pl-14 pr-6 py-5 text-[17px] text-white font-semibold outline-none transition-colors shadow-lg"
                        />
                    </div>
                </div>

                <div className="flex flex-col gap-4 pb-12">
                    {filteredWorkers.length === 0 && (
                        <div className="text-center py-12 text-[#71717a] font-bold uppercase tracking-widest text-sm bg-[#1c1c1e] rounded-[32px] border border-dashed border-white/10">
                            Співробітників не знайдено
                        </div>
                    )}

                    {filteredWorkers.map((w: WorkerInfo) => {
                        if (!w || !w.id) return null;
                        const att = attendance[w.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
                        const specLabel = getWorkerSpec(w);

                        let statusText = att.isPresent ? 'ПРИСУТНІЙ' : 'ВІДСУТНІЙ';
                        let customClasses = att.isPresent ? 'bg-[#34c759] text-black shadow-[0_0_20px_rgba(52,199,89,0.2)]' : 'bg-[#ff3b30] text-white shadow-[0_0_20px_rgba(255,59,48,0.2)]';

                        if (!att.isPresent) {
                            const reasonData = ABSENCE_FILTERS.find(f => f.id === (att.absence_reason || 'truancy'));
                            if (reasonData) {
                                statusText = reasonData.label.toUpperCase();
                                customClasses = `${reasonData.bg} ${reasonData.color}`;
                            }
                        }

                        return (
                            <div key={w.id} className={`flex flex-col sm:flex-row items-start sm:items-center justify-between p-5 sm:px-8 sm:py-6 rounded-[32px] transition-all duration-300 border border-white/5 shadow-xl ${att.isPresent ? 'bg-[#1c1c1e]' : 'bg-transparent border-[#ff3b30]/30'}`}>

                                <div className="flex flex-col min-w-0 flex-1 w-full sm:w-auto">
                                    <div className="flex justify-between items-center w-full">
                                        <span className={`text-[20px] font-black tracking-tight truncate ${att.isPresent ? 'text-white' : 'text-[#8e8e93]'}`}>
                                            {w.full_name}
                                        </span>
                                        <button onClick={() => setInfoModalWorker(w)} className="sm:hidden w-10 h-10 rounded-full bg-white/5 text-[#a1a1aa] flex items-center justify-center shrink-0 border-none">
                                            ℹ️
                                        </button>
                                    </div>
                                    <span className={`text-[14px] font-bold tracking-wide mt-1.5 ${att.isPresent ? 'text-[#8e8e93]' : 'text-[#52525b]'}`}>
                                        {specLabel}
                                    </span>
                                </div>

                                <div className="flex items-center justify-between sm:justify-end gap-4 w-full sm:w-auto shrink-0 mt-6 sm:mt-0">
                                    {att.isPresent && (
                                        <div className="flex items-center justify-center bg-black/50 rounded-[20px] px-4 h-[56px] border border-white/5 focus-within:border-[#34c759] transition-colors">
                                            <input type="text" inputMode="numeric" pattern="[0-9]*" value={att.hours} onChange={(e) => handleHoursChange(w.id, e.target.value)} onBlur={() => handleHoursBlur(w.id)} className="w-10 bg-transparent text-center text-[22px] font-black text-white outline-none" />
                                            <span className="text-[#8e8e93] font-black text-[20px] mx-1">:</span>
                                            <select value={att.minutes} onChange={(e) => handleMinutesChange(w.id, parseInt(e.target.value))} className="w-14 bg-transparent text-center text-[20px] font-black text-white outline-none appearance-none cursor-pointer">
                                                <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option>
                                            </select>
                                        </div>
                                    )}
                                    <button
                                        onClick={() => {
                                            if (att.isPresent && onRequireAbsenceReason) onRequireAbsenceReason(w);
                                            else toggleAttendance(w.id);
                                        }}
                                        className={`w-full sm:w-[150px] h-[56px] rounded-[20px] text-[15px] font-black tracking-widest uppercase transition-transform active:scale-95 border-none cursor-pointer ${customClasses}`}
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