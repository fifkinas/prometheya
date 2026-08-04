import { useState, useMemo } from 'react';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';
import { createPortal } from 'react-dom';
import { useForemanStore } from '@/store/useForemanStore';
import { Input } from '@/components/ui/Input';
import { Button } from '@/components/ui/Button';

const ABSENCE_FILTERS = [
    { id: 'sick', label: 'Лікарняний', color: 'text-[#60a5fa]', border: 'border-[#60a5fa]/50', bg: 'bg-[#60a5fa]/10' },
    { id: 'vacation', label: 'Відпустка', color: 'text-[#10b981]', border: 'border-[#10b981]/50', bg: 'bg-[#10b981]/10' },
    { id: 'personal', label: 'За свій рах.', color: 'text-[#eab308]', border: 'border-[#eab308]/50', bg: 'bg-[#eab308]/10' },
    { id: 'truancy', label: 'Прогул', color: 'text-[#ef4444]', border: 'border-[#ef4444]/50', bg: 'bg-[#ef4444]/10' }
];

// Групування посад (Макро-фільтри)
const MACRO_CATS = {
    MANAGEMENT: ['director', 'super_admin', 'shift_supervisor', 'sub_admin', 'group_leader', 'hr'],
    SOLDERERS: ['senior_solderer', 'solderer'],
    WELDERS: ['senior_welder', 'welder']
};

const getMacroCategory = (spec: string) => {
    if (MACRO_CATS.MANAGEMENT.includes(spec)) return 'MANAGEMENT';
    if (MACRO_CATS.SOLDERERS.includes(spec)) return 'SOLDERERS';
    if (MACRO_CATS.WELDERS.includes(spec)) return 'WELDERS';
    return 'WORKERS'; // Всі інші автоматично йдуть сюди
};

export default function AttendanceTab({ attendance, filteredWorkers, availableSpecs, toggleAttendance, handleHoursChange, handleHoursBlur, handleMinutesChange, deleteWorker, onRequireAbsenceReason }: any) {
    const { showPresent, setShowPresent, showAbsent, setShowAbsent, activeFilters, toggleFilter, setFiltersBatch, searchQuery, setSearchQuery, infoModalWorker, setInfoModalWorker } = useForemanStore();
    const [showAdvancedFilters, setShowAdvancedFilters] = useState(false);

    // Логіка визначення приналежності посад до макро-груп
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
        // Категорія вважається активною, якщо ХОЧА Б ОДНА посада в ній увімкнена
        return specs.some(s => activeFilters[s] !== false);
    };

    const toggleCategory = (catKey: string) => {
        const specs = categorySpecs[catKey];
        if (!specs || specs.length === 0) return;
        const currentlyActive = isCategoryActive(catKey);
        const updates: Record<string, boolean> = {};
        // Якщо увімкнено - вимикаємо ВСІ в групі. Якщо вимкнено - вмикаємо ВСІ.
        specs.forEach(s => { updates[s] = !currentlyActive; });
        setFiltersBatch(updates);
    };

    return (
        <div className="w-full flex flex-col lg:flex-row gap-6 items-start">

            {/* Filters Section */}
            <div className="w-full lg:w-[260px] shrink-0 flex flex-col gap-4 lg:sticky lg:top-6">

                <div className="flex flex-col gap-2 bg-[#1c1c1e] p-4 rounded-2xl border border-[#2c2c2e] shadow-lg">
                    <h3 className="text-[#8e8e93] text-[12px] font-bold uppercase tracking-wider mb-1 hidden lg:block">Статус</h3>
                    <div className="flex lg:flex-col gap-2">
                        <Button
                            variant={showPresent ? 'success' : 'secondary'}
                            size="md"
                            onClick={() => setShowPresent(!showPresent)}
                            className={`flex-1 lg:w-full font-bold tracking-wide ${!showPresent ? '!bg-[#2c2c2e] !text-[#8e8e93] border-transparent' : ''}`}
                        >
                            Присутні
                        </Button>
                        <Button
                            variant={showAbsent ? 'danger' : 'secondary'}
                            size="md"
                            onClick={() => setShowAbsent(!showAbsent)}
                            className={`flex-1 lg:w-full font-bold tracking-wide ${!showAbsent ? '!bg-[#2c2c2e] !text-[#8e8e93] border-transparent' : ''}`}
                        >
                            Відсутні
                        </Button>
                    </div>
                </div>

                <div className="bg-[#1c1c1e] p-4 rounded-2xl border border-[#2c2c2e] shadow-lg">
                    <h3 className="text-[#8e8e93] text-[12px] font-bold uppercase tracking-wider mb-3">Групи посад</h3>
                    <div className="flex flex-row lg:flex-col flex-nowrap gap-2 overflow-x-auto lg:overflow-visible pb-1 lg:pb-0 scrollbar-hide">
                        {[
                            { key: 'MANAGEMENT', label: 'Керівництво' },
                            { key: 'SOLDERERS', label: 'Пайщики' },
                            { key: 'WELDERS', label: 'Сварщики' },
                            { key: 'WORKERS', label: 'Різноробочі' }
                        ].map(cat => {
                            const isActive = isCategoryActive(cat.key);
                            return (
                                <Button
                                    key={cat.key}
                                    variant={isActive ? 'primary' : 'ghost'}
                                    size="md"
                                    onClick={() => toggleCategory(cat.key)}
                                    className={`justify-between text-left border tracking-wide whitespace-nowrap ${isActive ? '!bg-[#eab308]/10 !text-[#eab308] border-[#eab308]/40' : '!bg-[#2c2c2e] !text-[#8e8e93] border-transparent hover:!bg-[#3a3a3c] hover:!text-white'}`}
                                >
                                    <span>{cat.label}</span>
                                    {isActive && <span className="text-[#eab308]">✓</span>}
                                </Button>
                            );
                        })}

                        <Button
                            variant="secondary"
                            size="md"
                            onClick={() => setShowAdvancedFilters(true)}
                            className="mt-2 w-full text-[#0a84ff] border-[#0a84ff]/30 bg-[#0a84ff]/10 hover:bg-[#0a84ff]/20 font-bold whitespace-nowrap"
                        >
                            ⚙️ Розширені фільтри
                        </Button>
                    </div>
                </div>
            </div>

            {/* Workers List Area */}
            <div className="flex-1 min-w-0 flex flex-col gap-5 w-full">

                {/* Huge Search Input */}
                <div className="sticky top-0 z-10 bg-black py-2 lg:py-0 lg:static">
                    <Input
                        inputSize="xl"
                        placeholder="Пошук працівника..."
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        className="bg-[#1c1c1e] border-[#2c2c2e] focus:border-[#0a84ff] focus:bg-[#2c2c2e] rounded-2xl shadow-sm text-lg py-5 font-bold"
                    />
                </div>

                {/* Worker Cards */}
                <div className="flex flex-col gap-3 pb-10">
                    {filteredWorkers.map((w: WorkerInfo) => {
                        if (!w || !w.id) return null;
                        const att = attendance[w.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
                        const specLabel = getWorkerSpec(w);

                        let statusText = att.isPresent ? 'ПРИСУТНІЙ' : 'ВІДСУТНІЙ';
                        let customAbsenceClasses = '';

                        if (!att.isPresent) {
                            const reasonData = ABSENCE_FILTERS.find(f => f.id === (att.absence_reason || 'truancy'));
                            if (reasonData) {
                                statusText = reasonData.label.toUpperCase();
                                customAbsenceClasses = `!${reasonData.bg} !${reasonData.color} !border-transparent`;
                            }
                        }

                        return (
                            <div key={w.id} className={`flex flex-col sm:flex-row items-start sm:items-center justify-between p-3 sm:px-4 sm:py-3.5 rounded-2xl border transition-all ${att.isPresent ? 'bg-[#1c1c1e] border-[#2c2c2e]' : 'bg-[#1c1c1e]/40 border-red-500/20'}`}>

                                {/* Info Section (Додані масивні відступи pl-5) */}
                                <div className="flex flex-col min-w-0 flex-1 w-full sm:w-auto pl-4 sm:pl-5 border-l-4 border-[#3a3a3c]">
                                    <div className="flex justify-between items-center w-full">
                                        <span className={`text-[17px] font-black tracking-wide truncate ${att.isPresent ? 'text-white' : 'text-[#8e8e93]'}`}>{w.full_name}</span>
                                        {/* Mobile Info Button */}
                                        <Button
                                            variant="secondary"
                                            size="icon"
                                            onClick={() => setInfoModalWorker(w)}
                                            className="sm:hidden !w-8 !h-8 text-[#a1a1aa] ml-2 shrink-0 bg-[#2c2c2e]"
                                        >
                                            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4"></path><path d="M12 8h.01"></path></svg>
                                        </Button>
                                    </div>
                                    <span className={`text-[12px] font-black uppercase tracking-widest mt-1 ${att.isPresent ? 'text-[#eab308]' : 'text-[#52525b]'}`}>{specLabel}</span>
                                </div>

                                {/* Controls Section */}
                                <div className="flex items-center justify-between sm:justify-end gap-3 w-full sm:w-auto shrink-0 mt-4 sm:mt-0">
                                    {att.isPresent && (
                                        // Блок часу з масивним відступом зліва (ml-4 / ml-6)
                                        <div className="flex items-center justify-center bg-[#09090b] rounded-[14px] px-3 border border-[#3a3a3c] shadow-inner h-[48px] ml-4 sm:ml-6 mr-1 sm:mr-3">
                                            <input type="text" inputMode="numeric" pattern="[0-9]*" value={att.hours} onChange={(e) => handleHoursChange(w.id, e.target.value)} onBlur={() => handleHoursBlur(w.id)} className="w-10 h-full bg-transparent text-center text-[18px] font-black text-white outline-none" />
                                            <span className="text-[#8e8e93] font-black text-lg">:</span>
                                            <select value={att.minutes} onChange={(e) => handleMinutesChange(w.id, parseInt(e.target.value))} className="w-14 h-full bg-transparent text-center text-[18px] font-black text-white outline-none appearance-none cursor-pointer">
                                                <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option>
                                            </select>
                                        </div>
                                    )}

                                    {/* Desktop Info Button */}
                                    <Button
                                        variant="ghost"
                                        size="icon"
                                        onClick={() => setInfoModalWorker(w)}
                                        className="hidden sm:flex !w-12 !h-12 bg-transparent text-[#71717a] hover:!bg-[#2c2c2e] hover:!text-white shrink-0"
                                    >
                                        <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4"></path><path d="M12 8h.01"></path></svg>
                                    </Button>

                                    {/* Action Button */}
                                    <Button
                                        variant={att.isPresent ? 'success' : 'danger'}
                                        size="md"
                                        onClick={() => {
                                            if (att.isPresent && onRequireAbsenceReason) onRequireAbsenceReason(w);
                                            else toggleAttendance(w.id);
                                        }}
                                        className={`flex-1 sm:flex-none sm:w-[150px] !h-12 text-[13px] font-black tracking-widest ${customAbsenceClasses}`}
                                    >
                                        {statusText}
                                    </Button>
                                </div>
                            </div>
                        );
                    })}
                </div>
            </div>

            {/* Advanced Filters Modal */}
            {showAdvancedFilters && createPortal(
                <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-4" onClick={() => setShowAdvancedFilters(false)}>
                    <div className="bg-[#1c1c1e] p-6 sm:p-8 rounded-[24px] w-full max-w-[460px] border border-[#2c2c2e] shadow-2xl animate-fade-in" onClick={e => e.stopPropagation()}>
                        <h2 className="text-white mb-6 text-2xl font-black tracking-wide text-center">Розширені фільтри</h2>
                        <div className="flex flex-wrap gap-2.5 mb-8 max-h-[50vh] overflow-y-auto scrollbar-hide pr-2">
                            {availableSpecs.map((spec: string) => {
                                const isActive = activeFilters[spec] !== false;
                                const translatedSpec = getWorkerSpec({ specialization: spec });
                                return (
                                    <button
                                        key={spec}
                                        onClick={() => toggleFilter(spec)}
                                        className={`px-4 py-2.5 rounded-xl border text-[13px] font-bold tracking-wide transition-all ${isActive ? 'bg-[#eab308]/10 text-[#eab308] border-[#eab308]/40' : 'bg-[#2c2c2e] text-[#8e8e93] border-transparent hover:bg-[#3a3a3c] hover:text-white'}`}
                                    >
                                        {translatedSpec} {isActive && '✓'}
                                    </button>
                                );
                            })}
                        </div>
                        <Button variant="secondary" size="lg" onClick={() => setShowAdvancedFilters(false)} className="w-full text-white bg-[#2c2c2e] hover:bg-[#3a3a3c] border-transparent">
                            ГОТОВО
                        </Button>
                    </div>
                </div>, document.body
            )}

            {/* Info Worker Modal */}
            {infoModalWorker && createPortal(
                <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-4">
                    <div className="bg-[#1c1c1e] p-6 sm:p-8 rounded-[24px] w-full max-w-[360px] border border-[#2c2c2e] text-center shadow-2xl animate-fade-in">
                        <div className="text-6xl mb-4">👤</div>
                        <h2 className="text-white mb-2 text-xl font-black tracking-wide">{infoModalWorker.full_name}</h2>
                        <p className="text-[#eab308] text-sm mb-1 font-bold uppercase tracking-widest">{getWorkerSpec(infoModalWorker)}</p>
                        <p className="text-[#8e8e93] text-sm mb-8 font-medium">ID: {infoModalWorker.unique_code}</p>
                        <div className="flex flex-col gap-3">
                            <Button variant="secondary" size="lg" onClick={() => setInfoModalWorker(null)} className="w-full border-transparent bg-[#2c2c2e] hover:bg-[#3a3a3c]">
                                ЗАКРИТИ
                            </Button>
                            <Button
                                variant="danger"
                                size="lg"
                                onClick={() => { if(window.confirm(`Видалити працівника ${infoModalWorker.full_name}?`)) { deleteWorker(infoModalWorker.id, true); } }}
                                className="w-full !bg-red-500/10 !text-red-500 border-transparent hover:!bg-red-500/20"
                            >
                                ВИДАЛИТИ ПРАЦІВНИКА
                            </Button>
                        </div>
                    </div>
                </div>, document.body
            )}
        </div>
    );
}